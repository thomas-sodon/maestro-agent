"""Regression: review-plan.md ships robust curl snippets and a documented scope.

`.claude/commands/review-plan.md` is the one plan-review command: by default it
reviews the single *oldest* pending `EvolutionPlan`, with ``--all`` every one,
or the ids named. It embeds executable snippets an LLM runs verbatim, so these
tests pin their correctness properties:

1. **Reject payload quoting.** The reject body must be built with a real JSON
   encoder (``json.dumps``) and streamed via ``--data @…`` — never interpolated
   into a single-quoted ``-d '{"content_hash":…}'`` literal, since a rejection
   reason is prose that almost always contains an apostrophe or double quote.

2. **Status capture.** The bootstrap pending-queue fetch must capture
   ``%{http_code}`` so the documented 401/403-vs-unreachable branching can key
   on it — ``curl`` (no ``-f``) exits 0 on HTTP errors without it.

3. **Change-request verdict.** A sound plan with a fixable body defect gets a
   ``REQUEST_CHANGES`` verdict POSTed to the feedback endpoint, encoder-safe,
   at the route the dashboard actually registers.

4. **Scope.** The default scope is the single oldest plan (minimum
   ``created_at``); ``--all`` and explicit ids are documented.

5. **Schema-proof fallback.** The offline JSONL fallback serialises
   ``asdict(p)`` and reads no hard-coded plan attribute that
   ``EvolutionPlan`` lacks.
"""

from __future__ import annotations

import re
from dataclasses import fields
from pathlib import Path

from maestro.memory import EvolutionPlan
from tests.support.command_docs import line_containing

_REPO_ROOT = Path(__file__).resolve().parent.parent
_REVIEW_PLAN_DOC = (
    _REPO_ROOT
    / ".claude"
    / "commands"
    / "review-plan.md"
)


def test_reject_payload_uses_safe_json_encoder() -> None:
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")

    assert "-d '{\"content_hash\"" not in doc, (
        "The reject call must not interpolate the LLM-composed reason into a "
        "single-quoted `-d '{\"content_hash\":…}'` shell literal — an apostrophe "
        "or double quote in the reason breaks the shell string or emits invalid "
        "JSON. Build the body with a real encoder and stream it via `--data @-`."
    )
    assert 'json.dumps({"content_hash"' in doc, (
        "The reject payload must be built with a real JSON encoder "
        "(`json.dumps`) so apostrophes/quotes/newlines in the reason are safely "
        "escaped."
    )
    assert "--data @/tmp/reject-body.json" in doc, (
        "The encoded body must be streamed to curl via `--data @…` rather than "
        "interpolated into the command line."
    )


def test_reject_reason_passed_out_of_band_of_shell_parsing() -> None:
    """The reason must reach the encoder without further shell parsing.

    Passing the prose reason through a quoted heredoc (``<<'REASON'``) means no
    shell expansion or word-splitting touches it, so apostrophes, double quotes,
    and newlines survive verbatim into ``json.dumps``.
    """
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")
    assert "<<'REASON'" in doc, (
        "The rejection reason must be fed to the JSON encoder via a quoted "
        "heredoc (<<'REASON') so no shell expansion mangles it."
    )


def test_pending_fetch_captures_http_status() -> None:
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")

    fetch = line_containing(doc, "-o /tmp/pending.json")
    assert "-w '%{http_code}'" in fetch, (
        "The bootstrap pending-queue fetch must capture the HTTP status "
        "(`-w '%{http_code}'`) so the 401/403-vs-unreachable branching can key "
        f"on it — curl exits 0 on HTTP errors without it. Line:\n{fetch}"
    )
    # The branching must actually consume the captured status.
    assert "If `$CODE` is 401 or 403" in doc, (
        "The fetch step must branch on the captured `$CODE` (401/403 → "
        "dashboard_auth), not on curl's exit code alone."
    )


def test_default_scope_is_single_oldest_plan() -> None:
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")

    assert "minimum `created_at`" in doc
    assert "single oldest" in doc


def test_all_and_explicit_ids_documented() -> None:
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")

    assert "`--all`" in doc
    assert "`<plan_id> …`" in doc
    assert "error=invalid_argument" in doc


def test_fallback_reads_no_hard_coded_plan_fields() -> None:
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")
    start = doc.index("for p in mem.get_pending_plans():")
    snippet = doc[start : doc.index("PY", start)]

    assert "asdict(p)" in snippet
    known = {field.name for field in fields(EvolutionPlan)}
    unknown = sorted(set(re.findall(r"\bp\.(\w+)", snippet)) - known)
    assert unknown == []


def test_feedback_payload_uses_safe_json_encoder() -> None:
    """The change-request text is prose too, so it gets the reject rule."""
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")

    encoder = line_containing(doc, 'json.dumps({"content_hash": sys.argv[1], "text"')
    assert "sys.stdin.read()" in encoder, (
        "The feedback body must be built with `json.dumps` over the text read "
        f"from stdin. Line:\n{encoder}"
    )
    assert "--data @/tmp/feedback-body.json" in doc, (
        "The encoded feedback body must be streamed to curl via `--data @…`."
    )
    assert "<<'FEEDBACK'" in doc, (
        "The change-request text must reach the encoder through a quoted "
        "heredoc (<<'FEEDBACK') so no shell expansion mangles it."
    )
    assert "-d '{\"content_hash\"" not in doc


def test_request_changes_verdict_documented() -> None:
    doc = _REVIEW_PLAN_DOC.read_text(encoding="utf-8")

    assert "REQUEST_CHANGES" in doc, (
        "The doc must offer the REQUEST_CHANGES verdict for a sound plan with "
        "a fixable body defect."
    )
    assert "/api/plans/<plan_id>/feedback" in doc, (
        "The change request must POST to the dashboard feedback endpoint."
    )


def test_feedback_endpoint_matches_dashboard_route() -> None:
    """A renamed route must fail here, not leave the command posting to a 404."""
    routes = (_REPO_ROOT / "maestro" / "dashboard" / "routes.py").read_text(
        encoding="utf-8",
    )

    assert '"/api/plans/{plan_id}/feedback"' in routes
