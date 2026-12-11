"""Static pins: the project command docs cite no retired concept and carry the lane contract.

The skills under ``.claude/commands/`` outlived several retired subsystems — the
staged-awakening progression, the purpose hypothesis, the income proposal
category, and a long-renumbered "CLAUDE.md rule" — and kept telling agents to
check them. They are also now driven by parallel overhaul lanes, which need a
shared argument contract, one gate wrapper, caller-supplied trailers, and
CLAUDE.md edits routed to ``doc_debt`` outside invariant lanes.

This module pins both halves:

* no command doc mentions a retired-concept token, except the docs a later
  lane owns (``_PENDING_OWNER``) — each of which must still carry a hit, so the
  entry self-extinguishes once that lane strips it;
* the lane-mode flags, the gate wrapper, the trailer source, the ``doc_debt``
  routing and the ``events.jsonl`` pointer are spelled in the docs that own them.

Static text only: reads the command docs, no ``mem_fs``/subprocess/network.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_COMMANDS_DIR = Path(__file__).resolve().parent.parent / ".claude" / "commands"

#: Retired-concept tokens, matched case-insensitively.
_RETIRED_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"stage model",
        r"\bawakening\b",
        r"purpose_found",
        r"purpose[ _]hypothesis",
        r"\bp\.stage\b",
        r"\bincome/",
        r"`income`",
        r"service offering",
        r"paying engagement",
        r"\brule 11\b",
        r"_EVOLUTIONARY_STAGE",
        r"_PURPOSE_HYPOTHESIS",
        r"_REFLECT_CALL",
    )
)

#: Docs still citing a retired concept, keyed to the lane that strips it.
_PENDING_OWNER: dict[str, str] = {}

_LANE_DOCS = (
    "plan-proposal.md",
    "impl.md",
    "review-changes.md",
    "polish.md",
    "process-comments.md",
)
_LANE_FLAGS = (
    "--plan",
    "--no-session",
    "--lane",
    "--owned",
    "--steps",
    "--no-reconcile",
)
_GATE_DOCS = (
    "impl.md",
    "polish.md",
    "process-comments.md",
    "review-changes.md",
    "merge-main.md",
    "quality-gates.md",
)
_GATE_WRAPPER = "${GATE:-scripts/gate-slot.sh} scripts/quality-gates.sh"
_TRAILER_DOCS = (
    "commit-push.md",
    "create-pr.md",
    "quality-gates.md",
    "process-comments.md",
)
_DOC_DEBT_DOCS = ("impl.md", "polish.md", "review-changes.md")


def _read(name: str) -> str:
    return (_COMMANDS_DIR / name).read_text(encoding="utf-8")


def _retired_hits(text: str) -> list[str]:
    return [match.group(0) for pattern in _RETIRED_PATTERNS for match in pattern.finditer(text)]


def _command_docs() -> list[Path]:
    return sorted(_COMMANDS_DIR.glob("*.md"))


def test_commands_dir_non_vacuous() -> None:
    assert len(_command_docs()) >= 20


def test_no_command_doc_cites_a_retired_concept() -> None:
    offenders = {
        doc.name: hits
        for doc in _command_docs()
        if doc.name not in _PENDING_OWNER
        if (hits := _retired_hits(doc.read_text(encoding="utf-8")))
    }
    assert offenders == {}


@pytest.mark.parametrize("doc_name", sorted(_PENDING_OWNER))
def test_pending_entries_still_carry_a_hit(doc_name: str) -> None:
    """Self-extinguishing: drop the entry once its owning lane strips the doc."""
    hits = _retired_hits(_read(doc_name))
    assert hits != [], (
        f"{doc_name} no longer cites a retired concept; remove it from "
        f"_PENDING_OWNER (owner lane {_PENDING_OWNER[doc_name]})."
    )


@pytest.mark.parametrize(
    "seeded",
    [
        "check the Stage Model",
        "the awakening progression",
        "reach purpose_found",
        "Purpose hypothesis ≤500",
        "p.stage",
        "docs/proposals/income/",
        "the `income` category",
        "per CLAUDE.md rule 11",
        "_EVOLUTIONARY_STAGE",
        "_PURPOSE_HYPOTHESIS",
        "_REFLECT_CALL",
    ],
)
def test_patterns_detect_seeded_tokens(seeded: str) -> None:
    assert _retired_hits(seeded) != []


def test_patterns_ignore_clean_text() -> None:
    assert _retired_hits("Evolution Protocol: failing test first; events.jsonl") == []


@pytest.mark.parametrize("doc_name", ["rca.md", "propose.md"])
def test_rca_and_propose_cite_events_jsonl(doc_name: str) -> None:
    doc = _read(doc_name)
    assert "events.jsonl" in doc
    assert "journal.jsonl" not in doc


@pytest.mark.parametrize("doc_name", ["bug-fix.md", "rca.md", "quality-gates.md"])
def test_failing_test_first_replaces_rule_11(doc_name: str) -> None:
    assert "failing test first" in _read(doc_name)


@pytest.mark.parametrize("doc_name", _LANE_DOCS)
def test_lane_mode_flags_documented(doc_name: str) -> None:
    doc = _read(doc_name)
    start = doc.index("## Lane mode")
    section = doc[start : doc.index("\n## ", start + 1)]
    missing = [flag for flag in _LANE_FLAGS if f"`{flag}" not in section]
    assert missing == []
    assert "40 KB" in section
    assert "error=invalid_argument" in section
    assert "Never use the global newest plan" in section


@pytest.mark.parametrize("doc_name", _GATE_DOCS)
def test_gate_docs_use_wrapper(doc_name: str) -> None:
    doc = _read(doc_name)
    assert _GATE_WRAPPER in doc
    assert "600000" not in doc


@pytest.mark.parametrize("doc_name", (*_GATE_DOCS, "plan-proposal.md", "bug-fix.md"))
def test_gate_docs_lint_scripts(doc_name: str) -> None:
    doc = _read(doc_name)
    assert "ruff check maestro/ tests/\n" not in doc
    assert "`ruff check maestro/ tests/`" not in doc
    assert "mypy maestro/\n" not in doc
    assert "`mypy maestro/`" not in doc


@pytest.mark.parametrize("doc_name", _TRAILER_DOCS)
def test_no_hard_coded_trailer(doc_name: str) -> None:
    doc = _read(doc_name)
    assert "Co-Authored-By: Claude" not in doc
    assert "--trailers-file=<path>" in doc
    assert "never invent" in doc


@pytest.mark.parametrize("doc_name", _DOC_DEBT_DOCS)
def test_claude_md_edit_routes_to_doc_debt(doc_name: str) -> None:
    doc = _read(doc_name)
    assert "doc_debt: <line>" in doc
    assert "invariant_lane: true" in doc
    assert "append-only" in doc
