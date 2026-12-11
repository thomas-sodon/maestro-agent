"""Fuel ranked by who vouches for a gap, plus ``operator_opened`` trust (proposal 162)."""

from __future__ import annotations

import ast
import inspect
import textwrap
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

from maestro.audit_checks import DEFERRED_COOLDOWN_TAG
from maestro.evolution_fuel import (
    ADMITTED_GAP_TRUSTS,
    GapContextInputs,
    _admit_with_trust,
    classify_gap_trust,
    render_gap_block,
    select_evolution_fuel,
)
from maestro.issues import Issue
from maestro.memory import EvolutionPlan
from maestro.taint import FENCE_OPEN
from maestro.vcs import IssueClosure

NOW = datetime(2026, 10, 14, tzinfo=UTC)
OP = "thomas-sodon"
BOT = "maestro-bot"
GATE = "maestro:gate — the main quality gate is red"
BUDGET = "maestro:source_budget:maestro/agent.py — a source file is at its split-due size"
CAPABILITY = "a capability Maestro needs is missing"


def _issue(
    number: int, title: str, labels: list[str] | None = None,
    created: str = "2026-10-01", author: str = "",
) -> Issue:
    return Issue(number, title, labels or ["gap:maestro"], f"body {number}", created, author)


def _store(rows: set[int] | None = None) -> MagicMock:
    rows = rows or set()

    def execute(sql: str, params: tuple[Any, ...] = ()) -> MagicMock:
        result = MagicMock()
        if "owner_id = ? AND issue_number = ?" in sql:
            result.fetchone.return_value = (1,) if params[1] in rows else None
        else:
            result.fetchone.return_value = None
            result.fetchall.return_value = []
        return result

    store = MagicMock()
    store.connection.execute.side_effect = execute
    return store


def _tracker(issues: list[Issue], actors: dict[int, str | None]) -> MagicMock:
    tracker = MagicMock()
    tracker.list_open_or_none.side_effect = lambda labels, page_size: [
        i for i in issues if labels[0] in i.labels
    ]
    tracker.label_actor.side_effect = lambda number, label: actors.get(number)
    tracker.closure.return_value = IssueClosure(BOT, via_commit=False, closed=False)
    tracker.label_removed_at.return_value = None
    return tracker


def _journal() -> MagicMock:
    journal = MagicMock()
    journal.read_events_by_type.return_value = []
    return journal


def _plan(plan_id: str, status: str, issue: int, **over: object) -> EvolutionPlan:
    fields: dict[str, object] = {
        "plan_id": plan_id, "title": plan_id, "category": "maintenance",
        "rationale": "r", "proposed_changes": ["c"], "files_affected": [],
        "expected_impact": "e", "status": status, "issue_number": issue,
        "created_at": "2026-10-02T00:00:00+00:00",
    }
    fields.update(over)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


def _select(
    issues: list[Issue], actors: dict[int, str | None], rows: set[int] | None = None,
    plans: list[EvolutionPlan] | None = None, journal: MagicMock | None = None,
    excerpt: str = "",
) -> tuple[Any, MagicMock]:
    tracker = _tracker(issues, actors)
    selection = select_evolution_fuel(
        NOW, tracker=tracker, store=_store(rows), operator_logins=[OP],
        journal=journal or _journal(), plans=plans or [], max_attempts=2,
        failed_excerpt=excerpt, own_login=BOT,
    )
    return selection, tracker


def _trust(issue: Issue, actors: dict[int, str | None], own: str = BOT) -> str:
    return classify_gap_trust(
        issue, tracker=_tracker([issue], actors), store=_store(),
        operator_logins=[OP], own_login=own,
    )


# --- AC2: class per fixture ---------------------------------------------------


def test_gate_with_row_and_bot_label_is_class_one() -> None:
    sel, _ = _select([_issue(1, GATE)], {1: BOT}, rows={1}, excerpt="red: ruff")
    fuel = sel.selected
    assert fuel.fuel_class == 1
    assert fuel.bypasses_gates is True
    assert fuel.failed_excerpt == "red: ruff"


def test_free_title_operator_labelled_is_class_two() -> None:
    sel, _ = _select([_issue(4, "need an income provider")], {4: OP})
    assert sel.selected.fuel_class == 2
    assert sel.selected.trust == "operator"


def test_rederived_budget_with_bot_label_is_class_four() -> None:
    sel, _ = _select([_issue(2, BUDGET)], {2: BOT}, rows={2})
    assert sel.selected.fuel_class == 4
    assert sel.selected.trust == "rederived"


def test_rederived_budget_operator_labelled_is_class_two() -> None:
    sel, _ = _select([_issue(2, BUDGET)], {2: OP}, rows={2})
    assert sel.selected.fuel_class == 2
    assert sel.selected.trust == "rederived"
    block = render_gap_block(sel.selected, GapContextInputs())
    assert "\nEvidence:\n" in block


def test_capability_bot_label_is_not_admitted() -> None:
    """With the capability owner-id grammar retired, a gap:capability issue
    with only a bot label can no longer be rederived, so it is not fuel."""
    sel, _ = _select([_issue(3, CAPABILITY, ["gap:capability"])], {3: BOT}, rows={3})
    assert sel.selected is None


def test_operator_capability_label_admitted() -> None:
    """AC4: an operator-labelled gap:capability issue is still operator trust."""
    assert _trust(_issue(3, CAPABILITY, ["gap:capability"]), {3: OP}) == "operator"
    sel, _ = _select([_issue(3, CAPABILITY, ["gap:capability"])], {3: OP})
    assert sel.selected.trust == "operator"
    assert sel.selected.fuel_class == 2


# --- AC3: untrusted logins ----------------------------------------------------


def test_mallory_is_not_admitted_and_recorded_once() -> None:
    journal = _journal()
    sel, _ = _select([_issue(7, "x", author="mallory")], {7: "mallory"}, journal=journal)
    assert sel.selected is None
    heads = [c.args[0] for c in journal.record_event.call_args_list]
    assert len([h for h in heads if h.startswith("gap-unverified #7")]) == 1


def test_rederived_mallory_issue_is_class_four() -> None:
    sel, _ = _select([_issue(2, BUDGET, author="mallory")], {2: "mallory"}, rows={2})
    assert sel.selected.fuel_class == 4


def test_empty_author_never_matches() -> None:
    assert _trust(_issue(5, "x", author=""), {5: "someone"}) == "unverified"


# --- AC4 / AC13 / AC14: operator_opened ---------------------------------------


def test_operator_opened_with_third_party_label() -> None:
    assert _trust(_issue(5, "x", author=OP), {5: "carol"}) == "operator_opened"


def test_operator_opened_fails_closed_without_own_login() -> None:
    assert _trust(_issue(5, "x", author=OP), {5: "carol"}, own="") == "unverified"


def test_operator_opened_fails_closed_on_unreadable_actor() -> None:
    assert _trust(_issue(5, "x", author=OP), {5: None}) == "unverified"


def test_operator_label_outranks_authorship() -> None:
    assert _trust(_issue(5, "x", author=OP), {5: OP}) == "operator"


def test_bot_label_on_operator_issue_is_not_admitted() -> None:
    assert _trust(_issue(5, "x", author=OP), {5: "Maestro-Bot"}) == "unverified"
    sel, _ = _select([_issue(5, "x", author=OP)], {5: BOT})
    assert sel.selected is None
    gate, _ = _select([_issue(6, GATE, author=OP)], {6: BOT})
    assert gate.selected is None


def test_operator_author_and_actor_is_class_two() -> None:
    sel, _ = _select([_issue(5, "x", author=OP)], {5: OP})
    assert sel.selected.trust == "operator"
    assert sel.selected.fuel_class == 2


def test_operator_opened_gate_title_never_bypasses() -> None:
    sel, _ = _select([_issue(6, GATE, author=OP)], {6: "carol"}, excerpt="red")
    assert sel.selected.trust == "operator_opened"
    assert sel.selected.fuel_class == 2
    assert sel.selected.bypasses_gates is False
    assert sel.selected.failed_excerpt == ""


def test_operator_opened_is_class_two_and_fenced() -> None:
    sel, _ = _select([_issue(5, "need a thing", author=OP)], {5: "carol"})
    fuel = sel.selected
    assert fuel.trust == "operator_opened"
    assert fuel.fuel_class == 2
    block = render_gap_block(fuel, GapContextInputs())
    assert block.split("\n", 1)[0].count(FENCE_OPEN) == 1
    assert "Issue body:" in block
    assert block.count(FENCE_OPEN) >= 2


def test_admitted_trusts() -> None:
    assert frozenset({"operator", "operator_opened", "rederived"}) == ADMITTED_GAP_TRUSTS


def _body_tree(fn: Any) -> ast.AST:
    return ast.parse(textwrap.dedent(inspect.getsource(fn)))


def test_admission_sites_test_the_set() -> None:
    for fn in (_admit_with_trust,):
        tree = _body_tree(fn)
        tuples = [
            n for n in ast.walk(tree) if isinstance(n, ast.Tuple)
            and {getattr(e, "value", None) for e in n.elts} == {"operator", "rederived"}
        ]
        assert tuples == []
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert "ADMITTED_GAP_TRUSTS" in names


# --- AC5: ranking -------------------------------------------------------------


def test_operator_gap_beats_older_rederived_budget() -> None:
    issues = [_issue(2, BUDGET, created="2026-09-01"), _issue(4, "x", created="2026-10-10")]
    sel, _ = _select(issues, {2: BOT, 4: OP}, rows={2})
    assert sel.selected.issue.number == 4


def test_gate_beats_operator_gap() -> None:
    issues = [_issue(4, "x", created="2026-09-01"), _issue(1, GATE, created="2026-10-10")]
    sel, _ = _select(issues, {1: OP, 4: OP})
    assert sel.selected.issue.number == 1


def test_two_class_two_oldest_first() -> None:
    issues = [_issue(4, "x", created="2026-10-10"), _issue(5, "y", created="2026-09-10")]
    sel, _ = _select(issues, {4: OP, 5: OP})
    assert sel.selected.issue.number == 5


def test_pending_review_on_another_gap_skips_nothing() -> None:
    """Proposal 165: a pending_review plan on gap 4 no longer skips gap 2."""
    issues = [_issue(1, GATE), _issue(4, "x"), _issue(2, BUDGET)]
    sel, _ = _select(issues, {1: OP, 4: OP, 2: BOT}, rows={2},
                     plans=[_plan("p", "pending_review", 4)])
    assert sel.selected.issue.number == 1
    assert set(sel.skipped) == {(4, "live-plan")}


def test_operator_opened_gate_selected_past_pending_review() -> None:
    issues = [_issue(6, GATE, author=OP), _issue(4, "x", created="2026-10-02")]
    sel, _ = _select(issues, {6: "carol", 4: OP}, plans=[_plan("p", "pending_review", 4)])
    assert sel.selected.issue.number == 6
    assert sel.selected.fuel_class == 2  # operator-opened, not a red gate
    assert sel.skipped == ((4, "live-plan"),)


# --- AC6: the bounded post-skip read ------------------------------------------


def test_label_read_only_for_the_eligible_rederived_gap() -> None:
    cooled = _issue(8, BUDGET.replace("agent.py", "cli.py"))
    eligible = _issue(2, BUDGET)
    plans = [
        _plan("r", "rejected", 8, reviewed_at="2026-10-12T00:00:00+00:00"),
        _plan("d", "obsolete", 8, obsolete_reason=f"{DEFERRED_COOLDOWN_TAG}r] x"),
    ]
    sel, tracker = _select([cooled, eligible], {8: BOT, 2: BOT}, rows={2, 8}, plans=plans)
    assert (8, "cooldown") in sel.skipped
    assert sel.selected.issue.number == 2
    assert tracker.label_actor.call_count == 1


def test_no_label_read_for_the_gate_past_pending_review() -> None:
    """The gate takes no label read; only the eligible re-derived gap is read."""
    issues = [_issue(1, GATE), _issue(2, BUDGET)]
    sel, tracker = _select(issues, {1: BOT, 2: BOT}, rows={1, 2},
                           plans=[_plan("p", "pending_review", 9)])
    assert sel.selected.issue.number == 1
    assert tracker.label_actor.call_count == 1
    assert tracker.label_actor.call_args.args[0] == 2


def test_no_label_read_for_needs_decision_or_live_plan() -> None:
    parked = _issue(8, BUDGET.replace("agent.py", "cli.py"), ["gap:maestro", "needs-decision"])
    live = _issue(2, BUDGET)
    sel, tracker = _select([parked, live], {8: BOT, 2: BOT}, rows={2, 8},
                           plans=[_plan("a", "approved", 2)])
    assert sel.selected is None
    assert tracker.label_actor.call_count == 0


def test_operator_trust_adds_no_post_skip_read() -> None:
    sel, tracker = _select([_issue(4, "x")], {4: OP})
    assert sel.selected.fuel_class == 2
    assert tracker.label_actor.call_count == 1  # the classify read alone


def test_unreadable_actor_on_rederived_is_class_four() -> None:
    sel, tracker = _select([_issue(2, BUDGET, ["gap:maestro", "gap:capability"])],
                           {2: None}, rows={2})
    assert sel.selected.fuel_class == 4
    assert tracker.label_actor.call_count == 2


def test_non_gap_label_is_not_read() -> None:
    sel, tracker = _select([_issue(2, BUDGET, ["gap:maestro", "bug"])], {2: BOT}, rows={2})
    assert sel.selected.fuel_class == 4
    assert tracker.label_actor.call_count == 1
