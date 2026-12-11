"""Unit tests for the no-escalation-bridge gate (``maestro.escalation_bridge``).

Covers :func:`deliver_handoff`
(exactly-once delivery, no-op on repeat, persisted ``pr_number`` standdown),
and the proposal-080 Phase 3 standdown helpers (:func:`has_standdown`,
:func:`clear_standdown`, :func:`prune_resolved_standdowns`, legacy-key
migration). All I/O runs through the ``mem_fs`` fixture — no real filesystem.
"""

from __future__ import annotations

import ast
import inspect
import json
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from maestro.escalation_bridge import (
    _HANDOFF_CAPABILITY_CAP,
    _HANDOFF_ID_PROBE_CAP,
    EscalationLedgerBackend,
    JsonEscalationLedger,
    RefutedReleaseOutcome,
    StanddownRecord,
    UnlandedCureHandoff,
    _fresh_handoff_message_id,
    _handoff_message,
    active_standdown_prs,
    clear_standdown,
    count_refutation_releases,
    deliver_handoff,
    deliver_retirement_disposition,
    deliver_unwinnable_race,
    has_standdown,
    load_all_escalation_standdowns,
    mark_comment_ids_serviced,
    prune_expired_standdowns,
    prune_refuted_standdowns,
    prune_resolved_standdowns,
    reconcile_serviced_comment_ids,
    unserviced_comment_ids,
)
from maestro.memory import EvolutionPlan
from maestro.messaging import Message, MessageStore
from maestro.pr_owed_act import OwedAct
from maestro.remediation_tracker import MERGE_BLOCK_NONE
from maestro.standdown_validity import StanddownClaim
from maestro.state_store import SqliteEscalationLedger, StateStore

_DIR = Path("/fake/eb")

#: The default JSON backend the corpus threads through the module functions —
#: it reads/writes ``_DIR/escalation_handoffs.json``, the same file the raw-JSON
#: ``_record_standdown`` / ``_ledger`` helpers touch, so the historical corpus
#: seeds and read-backs stay valid on the JSON side (proposal 106). It is
#: stateless (holds only the path), so one module-level instance is shared.
_BE = JsonEscalationLedger(_DIR)


def _record_standdown(
    mem_fs: dict[str, str],
    pr: int,
    *,
    head_sha: str = "",
    delivered_at: str = "2026-01-01T00:00:00+00:00",
    serviced: list[int] | None = None,
) -> None:
    """Write a ``pr_number``-keyed standdown record under ``_DIR``.

    Omitting *serviced* writes the legacy ``{head_sha, delivered_at}`` shape (no
    ``serviced_comment_ids`` field) so the loader's missing-field degrade path is
    exercised; passing a list seeds an explicit serviced set (#2798).
    """
    path = str(_DIR / "escalation_handoffs.json")
    existing = json.loads(mem_fs[path]) if mem_fs.get(path) else {}
    record: dict[str, object] = {
        "head_sha": head_sha, "delivered_at": delivered_at,
    }
    if serviced is not None:
        record["serviced_comment_ids"] = serviced
    existing[str(pr)] = record
    mem_fs[path] = json.dumps(existing)


def _remediation(
    pr: int,
    *,
    outcome: str = "success",
    head_sha: str = "",
) -> dict[str, object]:
    rec: dict[str, object] = {
        "task_id": f"t-{pr}",
        "goal": f"Remediate PR #{pr}: fix the thing",
        "outcome": outcome,
    }
    if head_sha:
        rec["pr_head_sha"] = head_sha
    return rec


def _never_merged(_pr: int) -> bool:
    return False


def _always_merged(_pr: int) -> bool:
    return True


def _messages(mem_fs: dict[str, str]) -> list[dict[str, object]]:
    raw = mem_fs.get(str(_DIR / "messages.jsonl"), "")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def _ledger(mem_fs: dict[str, str]) -> dict[str, object]:
    raw = mem_fs.get(str(_DIR / "escalation_handoffs.json"), "")
    return json.loads(raw) if raw else {}


# ---------------------------------------------------------------------------
# deliver_handoff
# ---------------------------------------------------------------------------


def test_deliver_writes_message_exactly_once(mem_fs: dict[str, str]) -> None:
    handoff = UnlandedCureHandoff(
        pr_number=2579, head_sha="abc12345", stamp_count=4,
    )
    first = deliver_handoff(_DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00", claim=StanddownClaim.HANDOFF_READY)
    second = deliver_handoff(_DIR, handoff, backend=_BE, now="2026-06-12T01:00:00+00:00", claim=StanddownClaim.HANDOFF_READY)

    assert first is True
    assert second is False
    messages = _messages(mem_fs)
    assert len(messages) == 1
    assert messages[0]["sender"] == "maestro"
    assert messages[0]["message_type"] == "question"
    assert "#2579" in messages[0]["content"]
    # The first timestamp is preserved; the no-op never overwrites it.
    assert messages[0]["timestamp"] == "2026-06-12T00:00:00+00:00"


def test_deliver_persists_pr_keyed_standdown(mem_fs: dict[str, str]) -> None:
    handoff = UnlandedCureHandoff(
        pr_number=2579, head_sha="abc12345", stamp_count=4,
    )
    deliver_handoff(_DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00", claim=StanddownClaim.HANDOFF_READY)

    ledger = _ledger(mem_fs)
    # Keyed on pr_number alone; the head SHA is an informational field. The
    # serviced-comment-ids set is seeded empty at record time (#2798).
    assert "2579" in ledger
    assert ledger["2579"] == {
        "head_sha": "abc12345",
        "delivered_at": "2026-06-12T00:00:00+00:00",
        "serviced_comment_ids": [],
        "claim": "handoff-ready",
    }
    assert has_standdown(_BE, 2579) is True


def test_deliver_persists_the_callers_claim(mem_fs: dict[str, str]) -> None:
    """The record carries the premise its caller passed, not a fixed literal."""
    handoff = UnlandedCureHandoff(
        pr_number=4110, head_sha="abc12345", stamp_count=6,
    )
    deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00",
        claim=StanddownClaim.LAP_BUDGET_EXHAUSTED,
    )

    assert _ledger(mem_fs)["4110"]["claim"] == "lap-budget-exhausted"


def _deliver_handoff_call_sites() -> list[tuple[str, str, ast.Call]]:
    """Every production ``deliver_handoff*`` call under ``maestro/``.

    Each entry is ``(file:line, innermost enclosing function, call)``.
    """
    root = Path(__file__).resolve().parent.parent / "maestro"
    sites: list[tuple[str, str, ast.Call]] = []
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        enclosing: dict[int, str] = {}
        for scope in ast.walk(tree):
            if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
                # ``ast.walk`` is breadth-first, so an inner def overwrites its
                # outer def's entry: each node maps to its innermost function.
                for inner in ast.walk(scope):
                    enclosing[id(inner)] = scope.name
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = (
                func.attr if isinstance(func, ast.Attribute)
                else func.id if isinstance(func, ast.Name) else None
            )
            if name in ("deliver_handoff", "deliver_handoff_cfg"):
                sites.append((
                    f"{path.name}:{node.lineno}",
                    enclosing.get(id(node), "<module>"),
                    node,
                ))
    return sites


def test_every_production_handoff_site_passes_an_explicit_claim() -> None:
    """Each deliverer call names its premise via ``claim=`` (#4110).

    mypy already rejects a call omitting the required keyword; this backs it
    against a ``**kwargs`` passthrough that would hide the premise choice.
    """
    sites = _deliver_handoff_call_sites()
    assert len(sites) >= 6
    missing = [
        where for where, _, call in sites
        if not any(kw.arg == "claim" for kw in call.keywords)
    ]
    assert missing == []


# Innermost enclosing function of each production site -> the premise it must
# stamp. Readiness sites hand off a green PR; exhaustion sites hand off a PR
# whose lap / no-op budget ran out with owned work remaining.
_EXPECTED_SITE_CLAIMS: dict[tuple[str, str], str] = {
    ("pr_remediation.py", "_escalate_stuck_pr"): "StanddownClaim.LAP_BUDGET_EXHAUSTED",
    ("escalation_bridge.py", "deliver_handoff_cfg"): "claim",
    ("pr_remediation.py", "route_feedback"): "StanddownClaim.LAP_BUDGET_EXHAUSTED",
    ("pr_remediation.py", "_deliver"): "StanddownClaim.HANDOFF_READY",
    ("record_binds.py", "_deliver_merge_request"): "StanddownClaim.HANDOFF_READY",
    ("self_audit.py", "_deliver"): "StanddownClaim.HANDOFF_READY",
}


def test_each_production_handoff_site_stamps_its_premise() -> None:
    """Each site's ``claim=`` matches its premise, keyed by enclosing function.

    Flipping an exhaustion site back to ``HANDOFF_READY`` would let the refuted
    pruner release its latch while owned work remains (#4110).
    """
    observed: dict[tuple[str, str], str] = {}
    for where, scope, call in _deliver_handoff_call_sites():
        file_name = where.split(":")[0]
        claims = [ast.unparse(kw.value) for kw in call.keywords if kw.arg == "claim"]
        observed[(file_name, scope)] = claims[0]
    assert observed == _EXPECTED_SITE_CLAIMS


def test_deliver_empty_head_uses_nohead_id(mem_fs: dict[str, str]) -> None:
    handoff = UnlandedCureHandoff(
        pr_number=42, head_sha="", stamp_count=3,
    )
    assert deliver_handoff(_DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00", claim=StanddownClaim.HANDOFF_READY)
    messages = _messages(mem_fs)
    assert len(messages) == 1
    assert messages[0]["message_id"] == "handoff-42-nohead"
    assert "42" in _ledger(mem_fs)


def _capability_plan(
    *,
    title: str = "Owning plan title",
    acceptance_criteria: list[str] | None = None,
) -> EvolutionPlan:
    """A minimal owning plan for the capability-line enrichment tests.

    Only ``title`` and ``acceptance_criteria`` steer the capability line; the
    remaining fields are the dataclass's required scaffolding.
    """
    return EvolutionPlan(
        plan_id="ep-cap",
        title=title,
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["maestro/escalation_bridge.py"],
        expected_impact="x",
        acceptance_criteria=acceptance_criteria or [],
    )


def test_deliver_handoff_prepends_first_acceptance_criterion(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 1 — the owning plan's first acceptance_criteria entry renders as
    a bounded capability line prepended to the merge-or-close message."""
    handoff = UnlandedCureHandoff(
        pr_number=321, head_sha="abc12345", stamp_count=4,
    )
    plan = _capability_plan(
        title="unused-title",
        acceptance_criteria=[
            "The merge lands a legible merge-or-close ping",
            "second criterion (never used)",
        ],
    )
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00",
        plan_lookup=lambda _pr: plan,
        claim=StanddownClaim.HANDOFF_READY,
    )
    content = _messages(mem_fs)[0]["content"]
    assert content.startswith(
        "This merge would land: The merge lands a legible merge-or-close ping\n",
    )
    # The title is not used when a criterion is present.
    assert "unused-title" not in content
    # The generic merge-or-close body is left unchanged after the line.
    assert "please merge PR #321 or close/retire it" in content
    assert "is merge-ready and waiting on you" in content


def test_exhausted_claim_handoff_prepends_capability_line(
    mem_fs: dict[str, str],
) -> None:
    """The lap-exhaustion body takes the same capability line prefix."""
    handoff = UnlandedCureHandoff(pr_number=325, head_sha="", stamp_count=4)
    plan = _capability_plan(acceptance_criteria=["Lands the lap-budget ping"])
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00",
        plan_lookup=lambda _pr: plan,
        claim=StanddownClaim.LAP_BUDGET_EXHAUSTED,
    )
    content = _messages(mem_fs)[0]["content"]
    assert content.startswith("This merge would land: Lands the lap-budget ping\n")
    assert "4 unlanded remediation lap(s)" in content


def test_deliver_handoff_falls_back_to_title_without_criteria(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 1 — with no acceptance_criteria, the plan title supplies the
    capability line."""
    handoff = UnlandedCureHandoff(
        pr_number=322, head_sha="", stamp_count=3,
    )
    plan = _capability_plan(
        title="Carry the lead capability into the handoff",
        acceptance_criteria=[],
    )
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00",
        plan_lookup=lambda _pr: plan,
        claim=StanddownClaim.HANDOFF_READY,
    )
    content = _messages(mem_fs)[0]["content"]
    assert content.startswith(
        "This merge would land: Carry the lead capability into the handoff\n",
    )


def test_deliver_handoff_no_plan_is_byte_identical_to_generic(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 2 — when no plan resolves (no lookup, or a lookup returning
    ``None``), the emitted message is byte-identical to the generic text with no
    empty or dangling capability line."""
    # (a) No lookup supplied at all.
    handoff = UnlandedCureHandoff(
        pr_number=323, head_sha="dead0000", stamp_count=5,
    )
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00",
        claim=StanddownClaim.LAP_BUDGET_EXHAUSTED,
    )
    generic = _messages(mem_fs)[0]["content"]
    assert "This merge would land:" not in generic
    assert generic == _handoff_message(handoff)

    # (b) A lookup that resolves no plan → byte-identical generic body.
    handoff_b = UnlandedCureHandoff(
        pr_number=324, head_sha="dead0000", stamp_count=5,
    )
    assert deliver_handoff(
        _DIR, handoff_b, backend=_BE, now="2026-06-12T00:00:00+00:00",
        plan_lookup=lambda _pr: None,
        claim=StanddownClaim.LAP_BUDGET_EXHAUSTED,
    )
    resolved_none = next(
        m["content"] for m in _messages(mem_fs) if "#324" in str(m["content"])
    )
    assert "This merge would land:" not in resolved_none
    assert resolved_none == _handoff_message(handoff_b)


def test_deliver_handoff_resolved_plan_without_capability_is_generic(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 2 — a plan that *resolves* but names no capability (every
    acceptance criterion blank AND a blank title) yields ``None`` from
    ``_capability_line``, so ``_handoff_message`` falls through to the generic
    merge-or-close body with no empty or dangling capability line. Distinct from
    the ``plan is None`` path: here the lookup returns a real plan.

    Covers the ``_capability_line`` ``return None`` arm (blank criterion skipped
    in the loop, blank title falls through) and the ``line is None`` branch in
    ``_handoff_message``.
    """
    handoff = UnlandedCureHandoff(
        pr_number=326, head_sha="feed0000", stamp_count=6,
    )
    # A whitespace-only criterion is skipped by the loop; the blank title then
    # supplies nothing either, so no capability line is composable.
    plan = _capability_plan(title="   ", acceptance_criteria=["  "])
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00",
        plan_lookup=lambda _pr: plan,
        claim=StanddownClaim.LAP_BUDGET_EXHAUSTED,
    )
    content = _messages(mem_fs)[0]["content"]
    assert "This merge would land:" not in content
    # Byte-identical to the generic body — the resolved-but-empty plan adds nothing.
    assert content == _handoff_message(handoff)
    assert content == _handoff_message(handoff, plan)


def test_deliver_handoff_capability_line_truncated_to_cap(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 3 — a long acceptance criterion is truncated to the fixed cap so
    it cannot bloat the message."""
    long_criterion = "x" * 500
    handoff = UnlandedCureHandoff(
        pr_number=325, head_sha="", stamp_count=3,
    )
    plan = _capability_plan(acceptance_criteria=[long_criterion])
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00",
        plan_lookup=lambda _pr: plan,
        claim=StanddownClaim.HANDOFF_READY,
    )
    content = _messages(mem_fs)[0]["content"]
    first_line = content.splitlines()[0]
    prefix = "This merge would land: "
    assert first_line.startswith(prefix)
    capability = first_line[len(prefix):]
    # Truncated to exactly the cap (last char an ellipsis), never the full 500.
    assert len(capability) == _HANDOFF_CAPABILITY_CAP
    assert capability.endswith("…")
    assert long_criterion not in content


# ---------------------------------------------------------------------------
# Standdown helpers (proposal 080 Phase 3)
# ---------------------------------------------------------------------------


def test_has_standdown_false_when_absent(mem_fs: dict[str, str]) -> None:
    assert has_standdown(_BE, 100) is False
    _record_standdown(mem_fs, 100)
    assert has_standdown(_BE, 100) is True


def test_clear_standdown_removes_record(mem_fs: dict[str, str]) -> None:
    _record_standdown(mem_fs, 100)
    _record_standdown(mem_fs, 200)
    assert clear_standdown(_BE, 100) is True
    assert has_standdown(_BE, 100) is False
    # The sibling standdown is untouched.
    assert has_standdown(_BE, 200) is True
    # A second clear is a no-op.
    assert clear_standdown(_BE, 100) is False


def test_clear_standdown_noop_when_no_ledger(mem_fs: dict[str, str]) -> None:
    assert clear_standdown(_BE, 100) is False


def test_clear_standdown_honours_the_expected_delivery_stamp(
    mem_fs: dict[str, str],
) -> None:
    """``expected_delivered_at`` scopes the clear to one authored row.

    A caller releasing a suppression it delivered must not delete a foreign
    deliverer's row recorded under the same PR key after its own was cleared by
    a non-owner (#3630's green-handoff CI-RED release).
    """
    _record_standdown(mem_fs, 100, delivered_at="2026-02-02T00:00:00+00:00")
    # A stamp the live row does not carry clears nothing.
    assert clear_standdown(
        _BE, 100, expected_delivered_at="2026-01-01T00:00:00+00:00",
    ) is False
    assert has_standdown(_BE, 100) is True
    # The row's own stamp clears it.
    assert clear_standdown(
        _BE, 100, expected_delivered_at="2026-02-02T00:00:00+00:00",
    ) is True
    assert has_standdown(_BE, 100) is False


def test_active_standdown_prs_empty_when_no_ledger(
    mem_fs: dict[str, str],
) -> None:
    assert active_standdown_prs(_BE) == set()


def test_active_standdown_prs_returns_all_recorded(
    mem_fs: dict[str, str],
) -> None:
    _record_standdown(mem_fs, 100)
    _record_standdown(mem_fs, 2579)
    assert active_standdown_prs(_BE) == {100, 2579}
    # Clearing one drops it from the set.
    clear_standdown(_BE, 100)
    assert active_standdown_prs(_BE) == {2579}


def test_active_standdown_prs_includes_claimed_escalation_records(
    mem_fs: dict[str, str],
) -> None:
    """The PR-facing set (PR-LAPS / ``maestro pr-laps``) includes claimed-
    escalation records — the standdowns carrying ``expires_at`` — because rule 12
    keys overwhelmingly on real PR numbers, so a stood-down PR must still be
    annotated ``[stood-down]``; hiding a genuinely-suppressed PR is the worse
    failure. The per-number minting gate (:func:`has_standdown`) sees it too."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "2579": {
            "head_sha": "abc", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [],
        },
        "321": _expiring_record("2026-03-01T00:00:00+00:00"),  # claimed-escalation
    })
    # Both the plain-PR and the claimed-escalation record surface in the set...
    assert active_standdown_prs(_BE) == {2579, 321}
    # ...and the per-number minting gate still sees the claimed-escalation one.
    assert has_standdown(_BE, 321) is True


def test_prune_resolved_standdowns_clears_merged(
    mem_fs: dict[str, str],
) -> None:
    for pr in (10, 20, 30):
        _record_standdown(mem_fs, pr)
    cleared = prune_resolved_standdowns(_BE, lambda pr: pr == 20)
    assert cleared == [20]
    assert has_standdown(_BE, 10) is True
    assert has_standdown(_BE, 20) is False
    assert has_standdown(_BE, 30) is True


def test_prune_resolved_standdowns_empty_when_no_ledger(
    mem_fs: dict[str, str],
) -> None:
    assert prune_resolved_standdowns(_BE, _always_merged) == []


def test_prune_resolved_standdowns_empty_when_ledger_holds_none(
    mem_fs: dict[str, str],
) -> None:
    """A present-but-empty ledger prunes nothing without calling the oracle."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({})

    def _boom(_pr: int) -> bool:
        raise AssertionError("oracle must not be consulted for an empty ledger")

    assert prune_resolved_standdowns(_BE, _boom) == []


def test_load_tolerates_junk_entries(mem_fs: dict[str, str]) -> None:
    """Junk keys/values are skipped; only well-formed standdowns survive."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "not-a-number": {"head_sha": "x", "delivered_at": "t"},
        "11": {"head_sha": "x"},  # malformed dict (no delivered_at)
        "12": 99,  # non-dict / non-str value
        "13": {"head_sha": "ok", "delivered_at": "2026-01-01T00:00:00+00:00"},
    })
    assert has_standdown(_BE, 11) is False
    assert has_standdown(_BE, 12) is False
    assert has_standdown(_BE, 13) is True


def test_prune_resolved_standdowns_empty_when_none_resolved(
    mem_fs: dict[str, str],
) -> None:
    _record_standdown(mem_fs, 10)
    assert prune_resolved_standdowns(_BE, _never_merged) == []
    assert has_standdown(_BE, 10) is True


def test_prune_does_not_swallow_predicate_error(
    mem_fs: dict[str, str],
) -> None:
    """A raising resolved-predicate propagates loudly (fail-loud)."""
    _record_standdown(mem_fs, 10)

    def _boom(_pr: int) -> bool:
        raise RuntimeError("host down")

    try:
        prune_resolved_standdowns(_BE, _boom)
    except RuntimeError as exc:
        assert "host down" in str(exc)
    else:
        raise AssertionError("expected the predicate error to propagate")


# ---------------------------------------------------------------------------
# Serviced-comment-ids helpers (#2798)
# ---------------------------------------------------------------------------


def test_serviced_round_trips_through_load_and_write(
    mem_fs: dict[str, str],
) -> None:
    """``mark_comment_ids_serviced`` persists ids that survive a reload."""
    _record_standdown(mem_fs, 100)
    mark_comment_ids_serviced(_BE, 100, {7, 3})
    # The on-disk record now carries the sorted serviced set.
    assert _ledger(mem_fs)["100"]["serviced_comment_ids"] == [3, 7]
    # And a reload subtracts exactly those from a candidate set.
    assert unserviced_comment_ids(_BE, 100, {3, 7, 9}) == {9}


def test_load_legacy_two_key_record_has_empty_serviced(
    mem_fs: dict[str, str],
) -> None:
    """A legacy ``{head_sha, delivered_at}`` record (no serviced field) loads
    with an empty serviced set, so every candidate id is unserviced."""
    _record_standdown(mem_fs, 100)  # no serviced field
    assert unserviced_comment_ids(_BE, 100, {1, 2}) == {1, 2}


def test_load_legacy_string_entry_has_empty_serviced(
    mem_fs: dict[str, str],
) -> None:
    """A pre-080 ``"<pr>@<head>"`` string entry loads with an empty serviced
    set (the carve-out treats every detected thread as un-serviced)."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps(
        {"100@oldhead": "2026-01-01T00:00:00+00:00"},
    )
    assert unserviced_comment_ids(_BE, 100, {5}) == {5}


def test_load_non_list_serviced_degrades_to_empty(
    mem_fs: dict[str, str],
) -> None:
    """A non-list ``serviced_comment_ids`` payload degrades to an empty set;
    non-int list elements are dropped."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "100": {
            "head_sha": "h", "delivered_at": "t",
            "serviced_comment_ids": "not-a-list",
        },
        "200": {
            "head_sha": "h", "delivered_at": "t",
            "serviced_comment_ids": [1, "x", 2],
        },
    })
    # Non-list → empty serviced, so every candidate is unserviced.
    assert unserviced_comment_ids(_BE, 100, {1, 2}) == {1, 2}
    # Mixed list → only the int elements count as serviced.
    assert unserviced_comment_ids(_BE, 200, {1, 2, 3}) == {3}


def test_unserviced_comment_ids_no_standdown_is_empty(
    mem_fs: dict[str, str],
) -> None:
    """With no standdown recorded the carve-out does not apply — empty set."""
    assert unserviced_comment_ids(_BE, 100, {1, 2, 3}) == set()


def test_mark_comment_ids_serviced_unions_across_calls(
    mem_fs: dict[str, str],
) -> None:
    """Successive marks union into one sorted serviced set."""
    _record_standdown(mem_fs, 100, serviced=[1])
    mark_comment_ids_serviced(_BE, 100, {2, 3})
    mark_comment_ids_serviced(_BE, 100, {3, 4})
    assert _ledger(mem_fs)["100"]["serviced_comment_ids"] == [1, 2, 3, 4]


def test_mark_comment_ids_serviced_noop_without_standdown(
    mem_fs: dict[str, str],
) -> None:
    """Marking ids for a PR with no standdown writes nothing (no-op)."""
    mark_comment_ids_serviced(_BE, 100, {1, 2})
    assert _ledger(mem_fs) == {}
    assert has_standdown(_BE, 100) is False


def test_clear_standdown_drops_serviced_set(mem_fs: dict[str, str]) -> None:
    """Clearing a standdown removes its serviced set with the record."""
    _record_standdown(mem_fs, 100, serviced=[1, 2])
    assert clear_standdown(_BE, 100) is True
    assert has_standdown(_BE, 100) is False
    # A fresh standdown on the same PR starts empty, so a re-detected thread
    # earns a new lap — the old serviced set died with the cleared record.
    _record_standdown(mem_fs, 100)
    assert unserviced_comment_ids(_BE, 100, {1, 2}) == {1, 2}


def test_reconcile_drops_falsely_serviced_ids(
    mem_fs: dict[str, str],
) -> None:
    """Ids in both the serviced set and the still-unanswered set are dropped;
    the returned set is exactly that intersection, and the surviving serviced
    set keeps only the genuinely-answered ids (proposal 091)."""
    _record_standdown(mem_fs, 100, serviced=[1, 2, 3])
    # 2 and 3 still show unanswered on GitHub → falsely serviced → dropped.
    dropped = reconcile_serviced_comment_ids(_BE, 100, {2, 3, 9})
    assert dropped == {2, 3}
    assert _ledger(mem_fs)["100"]["serviced_comment_ids"] == [1]


def test_reconcile_leaves_answered_ids_untouched(
    mem_fs: dict[str, str],
) -> None:
    """A serviced id absent from the still-unanswered set is genuinely
    answered — left in place, nothing dropped."""
    _record_standdown(mem_fs, 100, serviced=[1, 2])
    dropped = reconcile_serviced_comment_ids(_BE, 100, {7, 8})
    assert dropped == set()
    assert _ledger(mem_fs)["100"]["serviced_comment_ids"] == [1, 2]


def test_reconcile_noop_without_standdown(
    mem_fs: dict[str, str],
) -> None:
    """Reconciling a PR with no standdown returns an empty set and writes
    nothing, mirroring ``mark_comment_ids_serviced``."""
    dropped = reconcile_serviced_comment_ids(_BE, 100, {1, 2})
    assert dropped == set()
    assert _ledger(mem_fs) == {}
    assert has_standdown(_BE, 100) is False


def test_reconcile_reopens_valve_through_ledger(
    mem_fs: dict[str, str],
) -> None:
    """A falsely-serviced id re-enters the unserviced set after reconciliation,
    reopening the #2798 carve-out valve on the next read (round-trip)."""
    _record_standdown(mem_fs, 100, serviced=[5])
    # Before: 5 is (falsely) serviced, so it is not unserviced.
    assert unserviced_comment_ids(_BE, 100, {5}) == set()
    # Reconcile against GitHub still showing 5 unanswered drops it.
    assert reconcile_serviced_comment_ids(_BE, 100, {5}) == {5}
    # After: 5 re-enters the unserviced set — the loop will answer it.
    assert unserviced_comment_ids(_BE, 100, {5}) == {5}


def test_reconcile_empty_candidates_short_circuits(
    mem_fs: dict[str, str],
) -> None:
    """No still-unanswered ids → nothing can be dropped, so the call returns an
    empty set and leaves the serviced set untouched (the no-I/O fast path)."""
    _record_standdown(mem_fs, 100, serviced=[1, 2])
    assert reconcile_serviced_comment_ids(_BE, 100, set()) == set()
    # The serviced set is unchanged.
    assert _ledger(mem_fs)["100"]["serviced_comment_ids"] == [1, 2]


def test_prune_drops_serviced_set(mem_fs: dict[str, str]) -> None:
    """A merged/closed verdict prunes the record and its serviced set."""
    _record_standdown(mem_fs, 100, serviced=[1, 2])
    assert prune_resolved_standdowns(_BE, _always_merged) == [100]
    assert has_standdown(_BE, 100) is False
    # Re-recorded fresh after a reopen → serviced set starts empty.
    _record_standdown(mem_fs, 100)
    assert unserviced_comment_ids(_BE, 100, {1, 2}) == {1, 2}


# ---------------------------------------------------------------------------
# Legacy claimed-escalation expiry pruning (proposal 090)
# ---------------------------------------------------------------------------


def _expiring_record(
    expires_at: str, *, delivered_at: str = "2026-01-01T00:00:00+00:00",
) -> dict[str, object]:
    """A legacy issue-keyed claimed-escalation standdown carrying *expires_at*.

    Its writer was retired (proposal 169 step 7); rows already on disk are
    seeded directly and still age out through :func:`prune_expired_standdowns`.
    """
    return {
        "head_sha": "",
        "delivered_at": delivered_at,
        "serviced_comment_ids": [],
        "expires_at": expires_at,
    }


def test_prune_expired_clears_expired_leaves_unexpired_and_expiryless(
    mem_fs: dict[str, str],
) -> None:
    """Expiry pruning clears every ``expires_at <= now`` record (inclusive of
    the boundary), leaves an unexpired one, and never touches an
    ``expires_at``-less PR/reality-refutation record."""
    now = "2026-02-15T00:00:00+00:00"
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _expiring_record("2026-01-31T00:00:00+00:00"),  # past → clear
        "6": _expiring_record("2026-03-01T00:00:00+00:00"),  # future → keep
        "8": _expiring_record(now),  # exactly now → clear (<= is inclusive)
        # A PR handoff without expires_at is never age-expired.
        "7": {"head_sha": "abc", "delivered_at": now, "serviced_comment_ids": []},
    })
    cleared = prune_expired_standdowns(_BE, now=now)
    assert cleared == [5, 8]
    assert has_standdown(_BE, 5) is False
    assert has_standdown(_BE, 8) is False
    assert has_standdown(_BE, 6) is True
    assert has_standdown(_BE, 7) is True


def test_prune_expired_empty_when_no_ledger(mem_fs: dict[str, str]) -> None:
    assert prune_expired_standdowns(_BE, now="2026-02-15T00:00:00+00:00") == []


def test_prune_expired_empty_when_ledger_holds_none(
    mem_fs: dict[str, str],
) -> None:
    """A present-but-empty ledger prunes nothing."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({})
    assert prune_expired_standdowns(_BE, now="2026-02-15T00:00:00+00:00") == []


def test_prune_expired_empty_when_none_expired(mem_fs: dict[str, str]) -> None:
    """Only unexpired + expires_at-less records → nothing cleared, all kept."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "6": _expiring_record("2026-03-01T00:00:00+00:00"),
        "7": {
            "head_sha": "abc", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [],
        },
    })
    assert prune_expired_standdowns(_BE, now="2026-02-15T00:00:00+00:00") == []
    assert has_standdown(_BE, 6) is True
    assert has_standdown(_BE, 7) is True


def test_load_round_trips_expires_at_through_write(
    mem_fs: dict[str, str],
) -> None:
    """A string ``expires_at`` survives a load+write cycle (here a serviced
    mark), proving ``_load_standdowns`` carries it and ``_write_standdowns``
    round-trips it."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps(
        {"5": _expiring_record("2026-02-01T00:00:00+00:00")},
    )
    mark_comment_ids_serviced(_BE, 5, {9})
    rec = _ledger(mem_fs)["5"]
    assert rec["expires_at"] == "2026-02-01T00:00:00+00:00"
    assert rec["serviced_comment_ids"] == [9]


def test_load_ignores_non_string_expires_at(mem_fs: dict[str, str]) -> None:
    """A non-string ``expires_at`` is dropped on load, so the record has no
    deadline and expiry pruning never clears it."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": {
            "head_sha": "", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [], "expires_at": 123,
        },
    })
    assert prune_expired_standdowns(_BE, now="2999-01-01T00:00:00+00:00") == []
    assert has_standdown(_BE, 5) is True


def test_load_ignores_malformed_string_expires_at(
    mem_fs: dict[str, str],
) -> None:
    """A string ``expires_at`` that is not a valid ISO timestamp is dropped on
    load, so the every-tend-pass prune does not raise on corrupted on-disk data.

    ``prune_expired_standdowns`` calls ``datetime.fromisoformat`` on any carried
    deadline; carrying an unparseable string would crash every tend pass. The
    loader guards the format so the record keeps its standdown but no deadline —
    the same graceful degradation a non-string deadline gets."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": {
            "head_sha": "", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [], "expires_at": "",
        },
        "7": {
            "head_sha": "", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [], "expires_at": "not-a-timestamp",
        },
    })
    # The prune runs cleanly (no ValueError) and, with both deadlines dropped,
    # clears nothing even at a far-future ``now`` — the standdowns survive.
    assert prune_expired_standdowns(_BE, now="2999-01-01T00:00:00+00:00") == []
    assert has_standdown(_BE, 5) is True
    assert has_standdown(_BE, 7) is True


def test_load_ignores_naive_string_expires_at(
    mem_fs: dict[str, str],
) -> None:
    """A timezone-naive-yet-valid ISO ``expires_at`` is dropped on load, so the
    every-tend-pass prune does not raise ``TypeError`` on corrupted on-disk data.

    ``prune_expired_standdowns`` compares each carried deadline against a
    tz-aware ``now`` (``datetime.now(UTC)``); a naive deadline parses cleanly but
    the comparison raises ``TypeError: can't compare offset-naive and
    offset-aware datetimes``, wedging every tend pass. The loader guards
    tz-awareness so the record keeps its standdown but no deadline — the same
    graceful degradation an unparseable deadline gets."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": {
            "head_sha": "", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [], "expires_at": "2026-01-01",
        },
        "7": {
            "head_sha": "", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [], "expires_at": "2026-01-01T00:00:00",
        },
    })
    # The prune runs cleanly (no TypeError against a tz-aware ``now``) and, with
    # both naive deadlines dropped, clears nothing — the standdowns survive.
    assert prune_expired_standdowns(_BE, now="2999-01-01T00:00:00+00:00") == []
    assert has_standdown(_BE, 5) is True
    assert has_standdown(_BE, 7) is True


def test_prune_expired_rejects_naive_now(mem_fs: dict[str, str]) -> None:
    """A tz-naive ``now`` fails at the top of the pruner with a ``ValueError``
    naming the parameter, not a ``TypeError`` from the aware/naive comparison
    buried inside ``_apply``."""
    _record_standdown(mem_fs, 6, serviced=[])
    with pytest.raises(ValueError, match="now must be timezone-aware"):
        prune_expired_standdowns(_BE, now="2026-02-15T00:00:00")


def test_prune_expired_rejects_malformed_now(mem_fs: dict[str, str]) -> None:
    """An unparseable ``now`` raises a ``ValueError`` naming the parameter."""
    _record_standdown(mem_fs, 6, serviced=[])
    with pytest.raises(ValueError, match="now must be an ISO timestamp"):
        prune_expired_standdowns(_BE, now="not-a-timestamp")


def test_prune_expired_empty_ledger_fast_path_precedes_now_check(
    mem_fs: dict[str, str],
) -> None:
    """The zero-cost empty-ledger no-op runs ahead of the ``now`` validation, so
    an absent ledger returns ``[]`` even for a naive ``now``."""
    assert prune_expired_standdowns(_BE, now="2026-02-15T00:00:00") == []


# ---------------------------------------------------------------------------
# deliver_retirement_disposition (proposal 091)
# ---------------------------------------------------------------------------


class _RecordingPoster:
    """A ``comment_poster`` stub capturing calls and returning a fixed result."""

    def __init__(self, *, result: bool = True) -> None:
        self.result = result
        self.calls: list[tuple[int, str]] = []

    def __call__(self, number: int, body: str) -> bool:
        self.calls.append((number, body))
        return self.result


def test_deliver_retirement_disposition_posts_messages_and_records(
    mem_fs: dict[str, str],
) -> None:
    """A first delivery posts the PR comment, messages Thomas, records the standdown."""
    poster = _RecordingPoster()
    delivered = deliver_retirement_disposition(
        _DIR,
        321,
        backend=_BE, plan_title="Retire the treadmill",
        pr_url="https://github.com/o/r/pull/321",
        comment_poster=poster,
        now="2026-06-21T00:00:00+00:00",
    )
    assert delivered is True
    # The PR comment posted exactly once, to the right number, close-or-keep.
    assert len(poster.calls) == 1
    assert poster.calls[0][0] == 321
    assert "close PR #321" in poster.calls[0][1]
    # Exactly one Thomas-addressed close-or-keep message, with the distinct
    # ``disposition-<pr>`` id and the PR link in the body.
    messages = _messages(mem_fs)
    assert len(messages) == 1
    assert messages[0]["sender"] == "maestro"
    assert messages[0]["message_type"] == "question"
    assert messages[0]["message_id"] == "disposition-321"
    assert "#321" in messages[0]["content"]
    assert "https://github.com/o/r/pull/321" in messages[0]["content"]
    # A pr_number-keyed standdown with no expiry (merge/close-only release).
    ledger = _ledger(mem_fs)
    assert "321" in ledger
    assert "expires_at" not in ledger["321"]
    assert has_standdown(_BE, 321) is True


def test_deliver_retirement_disposition_idempotent(
    mem_fs: dict[str, str],
) -> None:
    """A second call after a delivered disposition returns True and re-posts nothing."""
    poster = _RecordingPoster()
    first = deliver_retirement_disposition(
        _DIR,
        321,
        backend=_BE, plan_title="Retire the treadmill",
        pr_url="https://github.com/o/r/pull/321",
        comment_poster=poster,
        now="2026-06-21T00:00:00+00:00",
    )
    assert first is True
    second = deliver_retirement_disposition(
        _DIR,
        321,
        backend=_BE, plan_title="Retire the treadmill",
        pr_url="https://github.com/o/r/pull/321",
        comment_poster=poster,
        now="2026-06-21T00:00:00+00:00",
    )
    assert second is True
    # Idempotent on the ``disposition-<pr>`` message: the PR comment posted
    # exactly once and only one message was written across both calls.
    assert len(poster.calls) == 1
    assert len(_messages(mem_fs)) == 1


def test_deliver_retirement_disposition_posts_comment_over_prior_standdown(
    mem_fs: dict[str, str],
) -> None:
    """A prior deliverer's standdown does not suppress the retirement PR comment.

    A handoff/reality-refutation standdown is on record (they post no on-PR
    comment). Retirement must still land the close-or-keep PR breadcrumb exactly
    once (proposal 091 r1 fix), and it must preserve the prior standdown record
    rather than clobbering its serviced set / head.
    """
    _record_standdown(mem_fs, 321, head_sha="abc12345", serviced=[7])
    poster = _RecordingPoster()
    delivered = deliver_retirement_disposition(
        _DIR,
        321,
        backend=_BE, plan_title="Retire the treadmill",
        pr_url="https://github.com/o/r/pull/321",
        comment_poster=poster,
        now="2026-06-21T00:00:00+00:00",
    )
    assert delivered is True
    # The on-PR comment landed despite the pre-existing standdown, and the
    # retirement message carries the distinct ``disposition-<pr>`` id.
    assert len(poster.calls) == 1
    assert poster.calls[0][0] == 321
    messages = _messages(mem_fs)
    assert len(messages) == 1
    assert messages[0]["message_id"] == "disposition-321"
    # The prior deliverer's standdown record is preserved, not clobbered.
    ledger = _ledger(mem_fs)
    assert ledger["321"]["head_sha"] == "abc12345"
    assert ledger["321"]["serviced_comment_ids"] == [7]


def test_deliver_retirement_disposition_fail_closed(
    mem_fs: dict[str, str],
) -> None:
    """A failed PR comment post yields False and writes neither message nor standdown."""
    poster = _RecordingPoster(result=False)
    delivered = deliver_retirement_disposition(
        _DIR,
        321,
        backend=_BE, plan_title="Retire the treadmill",
        pr_url="https://github.com/o/r/pull/321",
        comment_poster=poster,
        now="2026-06-21T00:00:00+00:00",
    )
    assert delivered is False
    # Fail-closed: the comment was attempted but nothing durable was written.
    assert len(poster.calls) == 1
    assert _messages(mem_fs) == []
    assert _ledger(mem_fs) == {}
    assert has_standdown(_BE, 321) is False


def test_deliver_retirement_disposition_injected_store(
    mem_fs: dict[str, str],
) -> None:
    """An injected MessageStore receives the close-or-keep message (test seam)."""
    store = MessageStore(_DIR)
    poster = _RecordingPoster()
    assert deliver_retirement_disposition(
        _DIR,
        9,
        backend=_BE, plan_title="t",
        pr_url="https://github.com/o/r/pull/9",
        comment_poster=poster,
        message_store=store,
        now="2026-06-21T00:00:00+00:00",
    )
    delivered = store.get_recent()
    assert len(delivered) == 1
    assert "#9" in delivered[0].content


def test_deliver_retirement_disposition_released_by_prune(
    mem_fs: dict[str, str],
) -> None:
    """A merged/closed verdict clears the disposition standdown via the shared prune."""
    poster = _RecordingPoster()
    assert deliver_retirement_disposition(
        _DIR,
        321,
        backend=_BE, plan_title="t",
        pr_url="https://github.com/o/r/pull/321",
        comment_poster=poster,
        now="2026-06-21T00:00:00+00:00",
    )
    cleared = prune_resolved_standdowns(_BE, _always_merged)
    assert cleared == [321]
    assert has_standdown(_BE, 321) is False


def test_deliver_retirement_disposition_backfills_missing_standdown(
    mem_fs: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Re-entry self-heals a half-delivered disposition (#2971).

    Drive a first delivery whose ledger persist fails after the
    ``disposition-<pr>`` message is durably appended (a ``_write_standdowns``
    ``OSError``): the message lands on disk, the standdown does not, and the
    call raises loudly. On the next cycle the message-keyed idempotence early
    return fires — but instead of assuming the second leg landed, it backfills
    the missing standdown (carrying the message's own delivery timestamp),
    without re-posting the PR comment or duplicating the message.
    """
    poster = _RecordingPoster()

    def _boom(_path: Path, _standdowns: dict[int, object]) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("maestro.escalation_bridge._write_standdowns", _boom)
    with pytest.raises(OSError):
        deliver_retirement_disposition(
            _DIR,
            555,
            backend=_BE, plan_title="Retire the treadmill",
            pr_url="https://github.com/o/r/pull/555",
            comment_poster=poster,
            now="2026-06-21T00:00:00+00:00",
        )
    # Half-delivered: the PR comment posted, the message is durably on disk, but
    # the ledger write failed so no standdown exists.
    assert len(poster.calls) == 1
    assert len(_messages(mem_fs)) == 1
    assert _ledger(mem_fs) == {}

    # Next cycle: the real writer is restored; the same PR re-enters.
    monkeypatch.undo()
    delivered = deliver_retirement_disposition(
        _DIR,
        555,
        backend=_BE, plan_title="Retire the treadmill",
        pr_url="https://github.com/o/r/pull/555",
        comment_poster=poster,
        now="2026-06-22T00:00:00+00:00",
    )
    assert delivered is True
    # The backfill re-posts nothing and duplicates no message.
    assert len(poster.calls) == 1
    assert len(_messages(mem_fs)) == 1
    # The standdown is now on record: empty serviced set, no expiry, and the
    # ``delivered_at`` is the *original* delivery time from the message in hand,
    # not the repair-cycle ``now``.
    ledger = _ledger(mem_fs)
    assert "555" in ledger
    assert ledger["555"]["serviced_comment_ids"] == []
    assert "expires_at" not in ledger["555"]
    assert ledger["555"]["delivered_at"] == "2026-06-21T00:00:00+00:00"
    assert has_standdown(_BE, 555) is True


class _DroppedWriteLedger:
    """A backend whose ``mutate`` runs the closure and returns its result but
    whose ``read`` never reflects the write — models a silently-dropped ledger
    persist, to prove the post-write re-read bind reports non-delivery."""

    def read(self) -> dict[int, object]:
        return {}

    def mutate(self, fn: Callable[[dict[int, object]], bool]) -> bool:
        return fn({})


def test_deliver_retirement_disposition_row_missing_on_dropped_write(
    mem_fs: dict[str, str],
) -> None:
    """A silently-dropped ledger write yields False, not a phantom True (#2971).

    The post-write re-read bind confirms a ``pr_number`` row is present before
    returning ``True``. When the backend's ``mutate`` claims success but its
    ``read`` never reflects the standdown, the delivery is reported
    not-delivered (fail-closed: the sweep leaves the plan ``implemented``).
    """
    poster = _RecordingPoster()
    delivered = deliver_retirement_disposition(
        _DIR,
        777,
        backend=_DroppedWriteLedger(), plan_title="Retire the treadmill",
        pr_url="https://github.com/o/r/pull/777",
        comment_poster=poster,
        now="2026-06-21T00:00:00+00:00",
    )
    assert delivered is False
    # The comment post was attempted (the closure ran) — the failure is the
    # re-read bind catching the dropped standdown, not a refused post.
    assert len(poster.calls) == 1


# ---------------------------------------------------------------------------
# deliver_unwinnable_race — proposal 099 step 8: a message-only, NO-standdown
# heads-up. Idempotency lives entirely in the message thread; the PR is never
# muted, so it stays fully tend-eligible and routable.
# ---------------------------------------------------------------------------


def test_deliver_unwinnable_race_writes_message_exactly_once(
    mem_fs: dict[str, str],
) -> None:
    """First call delivers one message (delivered=True, empty reason); a second
    call is the idempotent ``[already-delivered]`` no-op keyed on the thread,
    leaving the message count unchanged."""
    first = deliver_unwinnable_race(
        _DIR, 3112, 4, backend=_BE, now="2026-07-19T00:00:00+00:00",
    )
    second = deliver_unwinnable_race(
        _DIR, 3112, 5, backend=_BE, now="2026-07-19T01:00:00+00:00",
    )
    assert first == (True, "")
    assert second.delivered is False
    assert second.reason == "[already-delivered]"
    messages = _messages(mem_fs)
    assert len(messages) == 1
    assert messages[0]["sender"] == "maestro"
    assert messages[0]["message_type"] == "question"
    assert messages[0]["message_id"] == "unwinnable-race-3112"


def test_deliver_unwinnable_race_records_no_standdown(
    mem_fs: dict[str, str],
) -> None:
    """The defining property: unlike every sibling deliverer this writes NO
    stand-down, so the PR is never muted — ``has_standdown`` stays False and the
    ``escalation_handoffs.json`` ledger stays empty (PR remains routable)."""
    result = deliver_unwinnable_race(
        _DIR, 3112, 3, backend=_BE, now="2026-07-19T00:00:00+00:00",
    )
    assert result.delivered is True
    assert has_standdown(_BE, 3112) is False
    assert _ledger(mem_fs) == {}


def test_deliver_unwinnable_race_message_states_pr_count_and_no_standdown(
    mem_fs: dict[str, str],
) -> None:
    """The heads-up names the PR (so ``extract_issue_numbers`` recovers it), the
    re-entry count, and — unlike a give-up — that the loop is NOT standing
    down."""
    from maestro.audit_checks import extract_issue_numbers

    deliver_unwinnable_race(_DIR, 3112, 7, backend=_BE, now="2026-07-19T00:00:00+00:00")
    content = _messages(mem_fs)[0]["content"]
    assert 3112 in extract_issue_numbers(content)
    assert "7 times" in content
    assert "not** standing down" in content or "not standing down" in content


def test_deliver_unwinnable_race_present_thread_on_reread_delivered(
    mem_fs: dict[str, str],
) -> None:
    """(a) When the post-write re-read finds the thread, delivered=True with an
    empty reason — the delivery-truth bind confirms the durable thread, not
    merely the save-call return."""
    result = deliver_unwinnable_race(
        _DIR, 404, 3, backend=_BE, now="2026-07-19T00:00:00+00:00",
    )
    assert result.delivered is True
    assert result.reason == ""


def test_deliver_unwinnable_race_message_missing_on_reread_not_delivered(
    mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """(b) A simulated message-write failure leaving no persisted thread yields
    delivered=False with a '[message-missing]' reason — never a silent success —
    and still writes no stand-down."""
    # Suppress the message write so the thread never persists, simulating a
    # failed/lost write while the send path still runs.
    monkeypatch.setattr(MessageStore, "save_message", lambda self, msg: None)
    result = deliver_unwinnable_race(
        _DIR, 555, 3, backend=_BE, now="2026-07-19T00:00:00+00:00",
    )
    assert result.delivered is False
    assert "[message-missing]" in result.reason
    assert _messages(mem_fs) == []
    assert has_standdown(_BE, 555) is False


def test_deliver_unwinnable_race_injected_store(mem_fs: dict[str, str]) -> None:
    """An injected store is used verbatim (the tests' seam), and the delivery
    still records no stand-down."""
    store = MessageStore(_DIR)
    result = deliver_unwinnable_race(
        _DIR, 909, 3, backend=_BE, message_store=store, now="2026-07-19T00:00:00+00:00",
    )
    assert result.delivered is True
    assert len(store.get_thread("unwinnable-race-909")) == 1
    assert has_standdown(_BE, 909) is False


# ---------------------------------------------------------------------------
# EscalationLedgerBackend seam (proposal 106) — the JSON adapter, the SQLite
# adapter, object parity across substrates, and the load-all seed source.
# ---------------------------------------------------------------------------


class TestJsonEscalationLedgerBackend:
    def test_satisfies_backend_protocol(self, mem_fs: dict[str, str]) -> None:
        assert isinstance(
            JsonEscalationLedger(Path("/data")), EscalationLedgerBackend,
        )

    def test_read_empty_on_missing_file(self, mem_fs: dict[str, str]) -> None:
        assert JsonEscalationLedger(Path("/data")).read() == {}

    def test_read_tolerates_corruption(self, mem_fs: dict[str, str]) -> None:
        mem_fs["/data/escalation_handoffs.json"] = "not-json"
        assert JsonEscalationLedger(Path("/data")).read() == {}

    def test_mutate_persists_a_change_and_returns_result(
        self, mem_fs: dict[str, str],
    ) -> None:
        backend = JsonEscalationLedger(Path("/data"))

        def _add(m: dict[int, object]) -> int:
            m[5] = {
                "head_sha": "h5", "delivered_at": "t", "serviced_comment_ids": [],
            }
            return len(m)

        assert backend.mutate(_add) == 1
        assert backend.read()[5]["head_sha"] == "h5"

    def test_mutate_noop_writes_nothing(self, mem_fs: dict[str, str]) -> None:
        """A closure that leaves the map unchanged never creates the file — the
        "quiet no-op writes nothing" contract (proposal 106)."""
        backend = JsonEscalationLedger(Path("/data"))
        assert backend.mutate(lambda m: "untouched") == "untouched"
        assert "/data/escalation_handoffs.json" not in mem_fs


class TestEscalationLedgerOverSqliteBackend:
    def test_sqlite_backend_satisfies_protocol(self) -> None:
        assert isinstance(
            SqliteEscalationLedger(StateStore(":memory:")),
            EscalationLedgerBackend,
        )

    def test_full_lifecycle_through_sqlite(self, mem_fs: dict[str, str]) -> None:
        """The module functions drive their whole standdown op set through an
        injected SqliteEscalationLedger over an in-memory StateStore — deliver,
        read, service, unserviced carve-out, and clear all round-trip."""
        data_dir = Path("/fake/eb_sql")
        backend = SqliteEscalationLedger(StateStore(":memory:"))
        assert (
            deliver_handoff(
                data_dir,
                UnlandedCureHandoff(pr_number=7, head_sha="s7", stamp_count=3),
                backend=backend,
                now="2026-06-12T00:00:00+00:00",
                claim=StanddownClaim.HANDOFF_READY,
            )
            is True
        )
        assert has_standdown(backend, 7) is True
        assert active_standdown_prs(backend) == {7}
        assert unserviced_comment_ids(backend, 7, {1, 2}) == {1, 2}
        mark_comment_ids_serviced(backend, 7, {1})
        assert unserviced_comment_ids(backend, 7, {1, 2}) == {2}
        assert clear_standdown(backend, 7) is True
        assert has_standdown(backend, 7) is False

    def test_sqlite_mutate_noop_leaves_store_empty(self) -> None:
        """A no-op clear over an empty SQLite-backed ledger writes no row."""
        store = StateStore(":memory:")
        backend = SqliteEscalationLedger(store)
        assert clear_standdown(backend, 99) is False
        assert store.load_escalation_standdowns() == {}


def test_escalation_json_and_sqlite_backends_are_object_parity(
    mem_fs: dict[str, str],
) -> None:
    """The same op sequence yields identical reads through both backends.

    Drives ``deliver_handoff`` (+ idempotent repeat) → ``mark_comment_ids_serviced``
    → a seeded legacy claimed-escalation row (expiry) → ``deliver_unwinnable_race`` (no
    standdown) → ``prune_expired_standdowns`` → ``prune_resolved_standdowns``
    through a JSON-backed and a SQLite-backed set of module functions, asserting
    ``active_standdown_prs`` / ``has_standdown`` / ``unserviced_comment_ids`` agree
    after every step. The SQLite side uses ``StateStore(":memory:")``; each side
    keeps its own ``data_dir`` for the message store. A fixed ``now`` keeps the
    recorded timestamps identical across substrates.
    """
    now = "2026-06-12T00:00:00+00:00"
    json_be = JsonEscalationLedger(Path("/fake/eb_j"))
    sqlite_be = SqliteEscalationLedger(StateStore(":memory:"))
    pairs = [(json_be, Path("/fake/eb_j")), (sqlite_be, Path("/fake/eb_s"))]

    def _assert_parity() -> None:
        assert active_standdown_prs(json_be) == active_standdown_prs(sqlite_be)
        for pr in (100, 321, 909):
            assert has_standdown(json_be, pr) == has_standdown(sqlite_be, pr)
            assert unserviced_comment_ids(
                json_be, pr, {1, 2, 3},
            ) == unserviced_comment_ids(sqlite_be, pr, {1, 2, 3})

    _assert_parity()  # both empty

    for be, d in pairs:
        handoff = UnlandedCureHandoff(pr_number=100, head_sha="h", stamp_count=4)
        assert deliver_handoff(d, handoff, backend=be, now=now, claim=StanddownClaim.HANDOFF_READY) is True
        # Idempotent repeat is a no-op on either substrate.
        assert deliver_handoff(d, handoff, backend=be, now=now, claim=StanddownClaim.HANDOFF_READY) is False
    _assert_parity()

    for be, _d in pairs:
        mark_comment_ids_serviced(be, 100, {1})
    _assert_parity()  # #100 now excludes 1 from the unserviced carve-out

    for be, _d in pairs:
        # A legacy issue-keyed claimed-escalation row (its writer was retired in
        # proposal 169 step 7) seeded directly through the backend seam.
        def _seed(records: dict[int, StanddownRecord]) -> None:
            records[321] = {
                "head_sha": "",
                "delivered_at": now,
                "serviced_comment_ids": [],
                "expires_at": "2026-07-12T00:00:00+00:00",
                "claim": "escalation-claimed",
            }
        be.mutate(_seed)
    _assert_parity()

    for be, d in pairs:
        race = deliver_unwinnable_race(d, 909, 3, backend=be, now=now)
        assert race.delivered is True
        # Unwinnable-race records NO standdown on either substrate.
        assert has_standdown(be, 909) is False
    _assert_parity()

    for be, _d in pairs:
        # #321's issue-keyed claimed-escalation record carries expires_at.
        assert prune_expired_standdowns(
            be, now="2099-01-01T00:00:00+00:00",
        ) == [321]
    _assert_parity()

    for be, _d in pairs:
        assert prune_resolved_standdowns(be, _always_merged) == [100]
    _assert_parity()  # both empty again


class TestLoadAllEscalationStanddowns:
    def test_absent_file_is_empty(self, mem_fs: dict[str, str]) -> None:
        assert load_all_escalation_standdowns(Path("/fake/missing")) == {}

    def test_array_root_is_empty(self, mem_fs: dict[str, str]) -> None:
        mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps([1, 2, 3])
        assert load_all_escalation_standdowns(_DIR) == {}

    def test_corrupt_file_is_empty(self, mem_fs: dict[str, str]) -> None:
        mem_fs[str(_DIR / "escalation_handoffs.json")] = "not-json"
        assert load_all_escalation_standdowns(_DIR) == {}

    def test_migrates_legacy_pr_at_head_key(self, mem_fs: dict[str, str]) -> None:
        """A pre-080 ``"<pr>@<head>": "<iso>"`` entry collapses to a canonical
        ``number`` key with the head recovered from the key suffix."""
        mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps(
            {"100@abc12345": "2026-01-01T00:00:00+00:00"},
        )
        loaded = load_all_escalation_standdowns(_DIR)
        assert set(loaded) == {100}
        assert loaded[100]["head_sha"] == "abc12345"
        assert loaded[100]["serviced_comment_ids"] == []

    def test_returns_canonical_records(self, mem_fs: dict[str, str]) -> None:
        _record_standdown(mem_fs, 42, head_sha="h42", serviced=[7])
        loaded = load_all_escalation_standdowns(_DIR)
        assert loaded[42]["head_sha"] == "h42"
        assert loaded[42]["serviced_comment_ids"] == [7]


# ---------------------------------------------------------------------------
# claim stamping (135)
# ---------------------------------------------------------------------------


class TestStanddownClaims:
    """Each writer stamps the fact it asserts; the claim round-trips both stores."""

    def test_deliver_handoff_stamps_handoff_ready(
        self, mem_fs: dict[str, str],
    ) -> None:
        handoff = UnlandedCureHandoff(
            pr_number=2579, head_sha="abc12345", stamp_count=4,
        )
        deliver_handoff(_DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00", claim=StanddownClaim.HANDOFF_READY)
        assert _ledger(mem_fs)["2579"]["claim"] == "handoff-ready"


    def test_deliver_retirement_disposition_stamps_retirement_pending(
        self, mem_fs: dict[str, str],
    ) -> None:
        deliver_retirement_disposition(
            _DIR,
            321,
            backend=_BE,
            plan_title="Retire the treadmill",
            pr_url="https://github.com/o/r/pull/321",
            comment_poster=_RecordingPoster(),
            now="2026-06-21T00:00:00+00:00",
        )
        assert _ledger(mem_fs)["321"]["claim"] == "retirement-pending"

    def test_retirement_backfill_stamps_its_claim_too(
        self, mem_fs: dict[str, str],
    ) -> None:
        """The self-heal arm writes the same seed the fresh path writes.

        A prior cycle durably posted the disposition message but lost its ledger
        persist; the backfill must not leave a claim-less row behind, or the
        validity oracle would read a retirement record as unclaimed.
        """
        poster = _RecordingPoster()
        deliver_retirement_disposition(
            _DIR,
            77,
            backend=_BE,
            plan_title="Retire",
            pr_url="https://github.com/o/r/pull/77",
            comment_poster=poster,
            now="2026-06-21T00:00:00+00:00",
        )
        # Drop the ledger row, leaving only the durable disposition message.
        _BE.mutate(lambda m: m.pop(77, None))
        assert has_standdown(_BE, 77) is False
        assert deliver_retirement_disposition(
            _DIR,
            77,
            backend=_BE,
            plan_title="Retire",
            pr_url="https://github.com/o/r/pull/77",
            comment_poster=poster,
            now="2026-06-22T00:00:00+00:00",
        ) is True
        assert _ledger(mem_fs)["77"]["claim"] == "retirement-pending"

    def test_claim_round_trips_through_the_json_hydration(
        self, mem_fs: dict[str, str],
    ) -> None:
        handoff = UnlandedCureHandoff(
            pr_number=2579, head_sha="abc12345", stamp_count=4,
        )
        deliver_handoff(_DIR, handoff, backend=_BE, now="2026-06-12T00:00:00+00:00", claim=StanddownClaim.HANDOFF_READY)
        assert _BE.read()[2579]["claim"] == "handoff-ready"

    def test_claim_round_trips_through_the_sqlite_substrate(
        self, mem_fs: dict[str, str],
    ) -> None:
        """The SQLite store rebuilds a fresh literal, so the key must survive it."""
        backend = SqliteEscalationLedger(StateStore(":memory:"))
        deliver_handoff(
            Path("/fake/eb_claims"),
            UnlandedCureHandoff(pr_number=99, head_sha="h", stamp_count=4),
            backend=backend,
            now="2026-06-12T00:00:00+00:00",
            claim=StanddownClaim.HANDOFF_READY,
        )
        assert backend.read()[99]["claim"] == "handoff-ready"

    def test_legacy_row_without_a_claim_loads_unclaimed(
        self, mem_fs: dict[str, str],
    ) -> None:
        """A pre-135 row keeps no claim — never defaulted to handoff-ready.

        Defaulting would mis-attribute a retirement-disposition or
        reality-refutation record, letting a live reading "refute" a claim that
        record never made. The ledger file is not rewritten on upgrade either.
        """
        _record_standdown(mem_fs, 555, head_sha="old", serviced=[1])
        before = _ledger(mem_fs)
        assert "claim" not in _BE.read()[555]
        assert _ledger(mem_fs) == before

    def test_non_string_claim_degrades_to_unclaimed(
        self, mem_fs: dict[str, str],
    ) -> None:
        """A corrupt claim value is dropped, in the ``expires_at`` style."""
        mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps(
            {
                "606": {
                    "head_sha": "h",
                    "delivered_at": "2026-06-12T00:00:00+00:00",
                    "serviced_comment_ids": [],
                    "claim": 17,
                },
            },
        )
        assert "claim" not in _BE.read()[606]


# ---------------------------------------------------------------------------
# prune_refuted_standdowns (proposal 135) — the third release path
# ---------------------------------------------------------------------------


def _claimed_record(claim: str, *, expires_at: str = "") -> dict[str, object]:
    """A standdown record carrying *claim* (and optionally an ``expires_at``)."""
    rec: dict[str, object] = {
        "head_sha": "abc",
        "delivered_at": "2026-01-01T00:00:00+00:00",
        "serviced_comment_ids": [],
        "claim": claim,
    }
    if expires_at:
        rec["expires_at"] = expires_at
    return rec


def _owed(acts: dict[int, OwedAct]) -> Callable[[int], OwedAct | None]:
    """A ``live_owed_act`` predicate reading from a fixed map."""
    return lambda pr: acts.get(pr)


def test_prune_refuted_releases_handoff_claim_on_code_owed(
    mem_fs: dict[str, str],
) -> None:
    """The one refuting pair: a ``handoff-ready`` latch read ``CODE_OWED``.

    The regression this whole path exists for — a sibling merge turns the
    handed-off PR ``CONFLICTING``, so the owed act flips back to *write code*
    while the latch is still suppressing the remediation that would clear it.
    """
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    outcome = prune_refuted_standdowns(_BE, _owed({5: OwedAct.CODE_OWED}))
    assert outcome == ([5], [])
    assert has_standdown(_BE, 5) is False


@pytest.mark.parametrize(
    "act",
    [OwedAct.HANDOFF_READY, OwedAct.WAIT_CI, OwedAct.EXTERNAL_BLOCKED],
)
def test_prune_refuted_retains_handoff_claim_on_non_refuting_act(
    mem_fs: dict[str, str], act: OwedAct,
) -> None:
    """Still green-and-waiting, still on the CI clock, or externally gated —
    none contradicts "only Thomas can act", so the latch holds."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    assert prune_refuted_standdowns(_BE, _owed({5: act})) == ([], [])
    assert has_standdown(_BE, 5) is True


def test_prune_refuted_retains_claimed_escalation_on_real_code_owed_pr(
    mem_fs: dict[str, str],
) -> None:
    """Selection keys on the **claim**, never on the absence of ``expires_at``.

    An ``expires_at``-bearing claimed-escalation record is routinely keyed on a
    real PR number; its claim asserts something the owed-act oracle does not
    answer, so it survives even when that very PR reads ``CODE_OWED`` — and keeps
    its age-based release via ``prune_expired_standdowns``.
    """
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record(
            "escalation-claimed", expires_at="2026-03-01T00:00:00+00:00",
        ),
    })
    assert prune_refuted_standdowns(
        _BE, _owed({5: OwedAct.CODE_OWED}),
    ) == ([], [])
    assert has_standdown(_BE, 5) is True


@pytest.mark.parametrize(
    "claim", ["reality-refuted", "retirement-pending", "not-a-known-claim"],
)
def test_prune_refuted_retains_non_handoff_and_unparseable_claims(
    mem_fs: dict[str, str], claim: str,
) -> None:
    """A non-handoff claim — or an unrecognised one — is never refutable."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record(claim),
    })
    assert prune_refuted_standdowns(
        _BE, _owed({5: OwedAct.CODE_OWED}),
    ) == ([], [])
    assert has_standdown(_BE, 5) is True


def test_prune_refuted_retains_unclaimed_legacy_row(
    mem_fs: dict[str, str],
) -> None:
    """A row written before the ``claim`` key existed made no claim to refute."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": {
            "head_sha": "abc", "delivered_at": "2026-01-01T00:00:00+00:00",
            "serviced_comment_ids": [],
        },
    })
    assert prune_refuted_standdowns(
        _BE, _owed({5: OwedAct.CODE_OWED}),
    ) == ([], [])
    assert has_standdown(_BE, 5) is True


def test_prune_refuted_retains_unmeasured_pr(mem_fs: dict[str, str]) -> None:
    """A ``None`` reading (the walk did not measure this PR) keeps the latch."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    assert prune_refuted_standdowns(_BE, _owed({})) == ([], [])
    assert has_standdown(_BE, 5) is True


def test_prune_refuted_releases_sorted_subset(mem_fs: dict[str, str]) -> None:
    """Mixed ledger: only the refuted keys drop, returned sorted."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "9": _claimed_record("handoff-ready"),
        "5": _claimed_record("handoff-ready"),
        "7": _claimed_record("handoff-ready"),
    })
    outcome = prune_refuted_standdowns(
        _BE,
        _owed({
            9: OwedAct.CODE_OWED,
            5: OwedAct.CODE_OWED,
            7: OwedAct.WAIT_CI,
        }),
    )
    assert outcome.released == [5, 9]
    assert has_standdown(_BE, 7) is True


def test_prune_refuted_empty_when_no_ledger(mem_fs: dict[str, str]) -> None:
    """The lock-free empty-ledger fast path — no ``mutate``, no predicate call."""
    calls: list[int] = []

    def _probe(pr: int) -> OwedAct | None:
        calls.append(pr)
        return OwedAct.CODE_OWED

    assert prune_refuted_standdowns(_BE, _probe) == ([], [])
    assert calls == []


def test_prune_refuted_empty_when_ledger_holds_none(
    mem_fs: dict[str, str],
) -> None:
    """A present-but-empty ledger short-circuits the same way."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({})
    assert prune_refuted_standdowns(_BE, _owed({})) == ([], [])


def test_prune_refuted_raising_predicate_propagates(
    mem_fs: dict[str, str],
) -> None:
    """Fail-loud, matching both siblings: a raising reading is never swallowed
    into "nothing refuted" — that would silently leave a refuted latch live."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })

    def _boom(_pr: int) -> OwedAct | None:
        raise RuntimeError("owed-act reading failed")

    with pytest.raises(RuntimeError, match="owed-act reading failed"):
        prune_refuted_standdowns(_BE, _boom)
    assert has_standdown(_BE, 5) is True


def test_prune_refuted_works_on_the_sqlite_backend(
    mem_fs: dict[str, str],
) -> None:
    """The release runs through the ``EscalationLedgerBackend`` seam, so the
    ``state.db`` substrate releases identically to the JSON one."""
    backend: EscalationLedgerBackend = SqliteEscalationLedger(
        StateStore(":memory:"),
    )
    deliver_handoff(
        _DIR,
        UnlandedCureHandoff(pr_number=5, head_sha="abc", stamp_count=7),
        backend=backend,
        claim=StanddownClaim.HANDOFF_READY,
    )
    assert has_standdown(backend, 5) is True
    assert prune_refuted_standdowns(
        backend, _owed({5: OwedAct.CODE_OWED}),
    ) == ([5], [])
    assert has_standdown(backend, 5) is False


# ---------------------------------------------------------------------------
# prune_refuted_standdowns — the spoken withdrawal and the release budget (135)
# ---------------------------------------------------------------------------


def _refute(
    mem_fs: dict[str, str],
    *,
    pr: int = 5,
    cap: int = 2,
    blocker: str = "CONFLICTING",
    backend: EscalationLedgerBackend | None = None,
) -> RefutedReleaseOutcome:
    """Run one budgeted refuted-release pass over *pr*'s ``handoff-ready`` latch."""
    return prune_refuted_standdowns(
        backend if backend is not None else _BE,
        _owed({pr: OwedAct.CODE_OWED}),
        data_dir=_DIR,
        blockers={pr: blocker},
        release_cap=cap,
        now="2026-02-02T00:00:00+00:00",
    )


def test_refuted_release_appends_exactly_one_withdrawal_message(
    mem_fs: dict[str, str],
) -> None:
    """The released claim is taken back out loud, naming the PR and the blocker.

    The handoff told Thomas only he could land this PR; the release has measured
    that false, so deleting the ledger row without retracting the announcement
    would leave a known-false claim standing in his inbox.
    """
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    outcome = _refute(mem_fs)
    assert outcome == ([5], [])
    assert has_standdown(_BE, 5) is False
    sent = _messages(mem_fs)
    assert len(sent) == 1
    assert sent[0]["message_id"] == "standdown-withdrawn-5-1"
    assert sent[0]["sender"] == "maestro"
    assert sent[0]["message_type"] == "question"
    content = sent[0]["content"]
    assert isinstance(content, str)
    assert "#5" in content
    assert "CONFLICTING" in content
    assert "code-owed" in content


def test_refuted_release_thread_refutation_omits_the_none_sentinel(
    mem_fs: dict[str, str],
) -> None:
    """A thread-refuted latch reads the generic reason, never ``"NONE"``.

    ``_observe_owed_act`` reports an unresolved review thread as ``code-owed``
    carrying the ``MERGE_BLOCK_NONE`` sentinel — "no deterministic merge
    blocker", not a reason. Rendering it verbatim would tell Thomas the live
    reading "shows NONE", defeating the message's promise to name the concrete
    reason the claim no longer holds.
    """
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    outcome = _refute(mem_fs, blocker=MERGE_BLOCK_NONE)
    assert outcome == ([5], [])
    content = _messages(mem_fs)[0]["content"]
    assert isinstance(content, str)
    assert "NONE" not in content
    assert "a newly measured blocker" in content
    assert "#5" in content
    assert "code-owed" in content


def test_refuted_release_reads_the_owed_act_once_per_key(
    mem_fs: dict[str, str],
) -> None:
    """The withdrawal names the *selection* reading, not a second probe.

    ``live_owed_act`` is documented as arbitrary and fail-loud, so re-invoking it
    to render the message could name an act that did not motivate the release.
    A predicate that answers ``CODE_OWED`` once and then flips proves the act is
    carried forward: exactly one call, and the first answer in the prose.
    """
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    calls: list[int] = []

    def _flipping(pr: int) -> OwedAct | None:
        calls.append(pr)
        return OwedAct.CODE_OWED if len(calls) == 1 else OwedAct.WAIT_CI

    outcome = prune_refuted_standdowns(
        _BE, _flipping, data_dir=_DIR, blockers={5: "CONFLICTING"},
        release_cap=2, now="2026-02-02T00:00:00+00:00",
    )
    assert outcome == ([5], [])
    assert calls == [5]
    content = _messages(mem_fs)[0]["content"]
    assert isinstance(content, str)
    assert "code-owed" in content
    assert "wait-ci" not in content


def test_refuted_release_second_cycle_sends_the_second_withdrawal(
    mem_fs: dict[str, str],
) -> None:
    """A second handoff→refutation cycle on the same PR earns its own id.

    The release index is folded into the id so a re-release cannot collide with
    the prior row — a collision would conflate ``get_thread`` and let
    ``mark_read_many`` flip both rows together.
    """
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    assert _refute(mem_fs).released == [5]
    # Thomas's PR went green again, the loop handed it off afresh, and a sibling
    # merge turned it CONFLICTING a second time.
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    assert _refute(mem_fs).released == [5]
    ids = [m["message_id"] for m in _messages(mem_fs)]
    assert ids == ["standdown-withdrawn-5-1", "standdown-withdrawn-5-2"]


def test_refuted_release_at_cap_keeps_the_latch_and_says_so_once(
    mem_fs: dict[str, str],
) -> None:
    """A third refutation under a cap of 2 is terminal: the latch stays.

    Unbounded, a PR flapping between merge-ready and CONFLICTING would cycle
    handoff → refutation → handoff forever — a message storm rather than the
    silent deadlock it replaced. Repeated passes over the capped PR are a
    complete no-op: ``messages.jsonl`` grows by exactly one terminal row across
    all of them.
    """
    for _ in range(2):
        mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
            "5": _claimed_record("handoff-ready"),
        })
        assert _refute(mem_fs).released == [5]
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    assert _refute(mem_fs) == ([], [5])
    assert has_standdown(_BE, 5) is True
    for _ in range(2):
        assert _refute(mem_fs) == ([], [])
        assert has_standdown(_BE, 5) is True
    terminal = [
        m for m in _messages(mem_fs)
        if m["message_id"] == "standdown-refutation-capped-5"
    ]
    assert len(terminal) == 1
    content = terminal[0]["content"]
    assert isinstance(content, str)
    assert "#5" in content
    assert "2 time(s)" in content


def test_refuted_release_holding_claim_writes_nothing(
    mem_fs: dict[str, str],
) -> None:
    """A ``HOLDS`` record under the budgeted path still sends no message."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    outcome = prune_refuted_standdowns(
        _BE,
        _owed({5: OwedAct.WAIT_CI}),
        data_dir=_DIR,
        blockers={},
        release_cap=2,
    )
    assert outcome == ([], [])
    assert has_standdown(_BE, 5) is True
    assert _messages(mem_fs) == []


def test_refuted_release_without_measured_blocker_degrades_prose(
    mem_fs: dict[str, str],
) -> None:
    """A PR missing from the blockers map still withdraws, in generic prose —
    an unmeasured reason must not suppress the retraction itself."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    assert _refute(mem_fs, blocker="").released == [5]
    content = _messages(mem_fs)[0]["content"]
    assert isinstance(content, str)
    assert "a newly measured blocker" in content


def test_refuted_release_keeps_latch_when_withdrawal_does_not_land(
    mem_fs: dict[str, str],
) -> None:
    """Delivery-truth bind: a lost withdrawal write is never a silent release.

    Mirrors ``deliver_unwinnable_race`` — the thread is re-read after the write
    rather than trusting ``save_message``, and a record whose retraction did not
    land keeps its latch so the next pass retries.
    """
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    store = MessageStore(_DIR)
    # A write that silently does nothing — the post-write re-read is what makes
    # the loss visible.
    store.save_message = lambda _msg: None  # type: ignore[method-assign]
    outcome = prune_refuted_standdowns(
        _BE,
        _owed({5: OwedAct.CODE_OWED}),
        blockers={5: "CONFLICTING"},
        release_cap=2,
        message_store=store,
    )
    assert outcome == ([], [])
    assert has_standdown(_BE, 5) is True


def test_refuted_release_requires_a_message_root_when_budgeted(
    mem_fs: dict[str, str],
) -> None:
    """Budgeting without a store or a root is a programming error, not a
    silently unspoken release."""
    mem_fs[str(_DIR / "escalation_handoffs.json")] = json.dumps({
        "5": _claimed_record("handoff-ready"),
    })
    with pytest.raises(ValueError, match="data_dir or message_store"):
        prune_refuted_standdowns(_BE, _owed({}), release_cap=2)


def test_refuted_release_budgeted_path_on_the_sqlite_backend(
    mem_fs: dict[str, str],
) -> None:
    """The withdrawal + cap run through the ``EscalationLedgerBackend`` seam, so
    the ``state.db`` substrate behaves identically to the JSON one."""
    backend: EscalationLedgerBackend = SqliteEscalationLedger(
        StateStore(":memory:"),
    )
    for index in (1, 2):
        deliver_handoff(
            _DIR,
            UnlandedCureHandoff(pr_number=5, head_sha="abc", stamp_count=7),
            backend=backend,
            claim=StanddownClaim.HANDOFF_READY,
        )
        assert _refute(mem_fs, cap=2, backend=backend).released == [5]
        assert f"standdown-withdrawn-5-{index}" in [
            m["message_id"] for m in _messages(mem_fs)
        ]
    deliver_handoff(
        _DIR,
        UnlandedCureHandoff(pr_number=5, head_sha="abc", stamp_count=7),
        backend=backend,
        claim=StanddownClaim.HANDOFF_READY,
    )
    assert _refute(mem_fs, cap=2, backend=backend) == ([], [5])
    assert has_standdown(backend, 5) is True


def test_count_refutation_releases_stops_at_the_first_gap(
    mem_fs: dict[str, str],
) -> None:
    """The durable message ledger is the counter, and the probe is bounded by
    the cap — a non-contiguous id set cannot inflate the count."""
    store = MessageStore(_DIR)
    for message_id in ("standdown-withdrawn-5-1", "standdown-withdrawn-5-3"):
        store.save_message(Message(
            message_id=message_id,
            timestamp="2026-02-02T00:00:00+00:00",
            sender="maestro",
            content="x",
            message_type="question",
        ))
    assert count_refutation_releases(store, 5, cap=5) == 1
    assert count_refutation_releases(store, 6, cap=5) == 0


def test_deliver_handoff_omits_the_projection_when_unbudgeted(
    mem_fs: dict[str, str],
) -> None:
    """``deliver_handoff`` takes no ``release_cap`` and writes no projection.

    The write-only ``refutation_releases`` key was retired (proposal 135): the
    delivered record carries no such field, and the signature no longer accepts
    a budget argument.
    """
    assert "release_cap" not in inspect.signature(deliver_handoff).parameters
    deliver_handoff(
        _DIR,
        UnlandedCureHandoff(pr_number=5, head_sha="abc", stamp_count=7),
        backend=_BE,
        claim=StanddownClaim.HANDOFF_READY,
    )
    record = _ledger(mem_fs)["5"]
    assert isinstance(record, dict)
    assert "refutation_releases" not in record


def test_ready_claim_handoff_states_readiness_not_lap_exhaustion(
    mem_fs: dict[str, str],
) -> None:
    """A HANDOFF_READY handoff states readiness, not a lap count (#4390)."""
    handoff = UnlandedCureHandoff(pr_number=4400, head_sha="", stamp_count=1)
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-10-03T00:00:00+00:00",
        claim=StanddownClaim.HANDOFF_READY,
    )
    content = _messages(mem_fs)[0]["content"]
    assert "unlanded remediation lap" not in content
    assert "#4400" in content
    assert "is merge-ready and waiting on you" in content


def test_exhausted_claim_handoff_keeps_lap_text(mem_fs: dict[str, str]) -> None:
    handoff = UnlandedCureHandoff(pr_number=4400, head_sha="", stamp_count=4)
    assert deliver_handoff(
        _DIR, handoff, backend=_BE, now="2026-10-03T00:00:00+00:00",
        claim=StanddownClaim.LAP_BUDGET_EXHAUSTED,
    )
    content = _messages(mem_fs)[0]["content"]
    assert "4 unlanded remediation lap(s)" in content
    assert "merge-ready" not in content


def test_rehandoff_after_release_gets_distinct_message_id(
    mem_fs: dict[str, str],
) -> None:
    """A repeat handoff after a release must not reuse the first id (#4390)."""
    handoff = UnlandedCureHandoff(pr_number=4400, head_sha="", stamp_count=1)
    for round_ in range(3):
        assert deliver_handoff(
            _DIR, handoff, backend=_BE, now=f"2026-10-03T00:0{round_}:00+00:00",
            claim=StanddownClaim.HANDOFF_READY,
        )
        _BE.mutate(lambda standdowns: standdowns.pop(4400))
    ids = [m["message_id"] for m in _messages(mem_fs)]
    assert ids == ["handoff-4400-nohead", "handoff-4400-nohead-2", "handoff-4400-nohead-3"]
    assert len(MessageStore(_DIR).get_thread(ids[0])) == 1


def test_fresh_handoff_id_probe_is_bounded(
    caplog: pytest.LogCaptureFixture,
) -> None:
    store = MagicMock()
    store.get_thread.return_value = [object()]
    assert _fresh_handoff_message_id(store, 7, "") == (
        f"handoff-7-nohead-{_HANDOFF_ID_PROBE_CAP + 1}"
    )
    assert store.get_thread.call_count == _HANDOFF_ID_PROBE_CAP
    assert "handoff id probe for PR #7 exhausted" in caplog.text
