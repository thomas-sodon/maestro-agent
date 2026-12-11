"""The retired ``pending_gap_plan`` fuel skip (proposal 165): admission bounds WIP now."""

from __future__ import annotations

import ast
import inspect
import textwrap
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock

from maestro.evolution_fuel import select_evolution_fuel
from maestro.issues import Issue
from maestro.memory import EvolutionPlan
from maestro.vcs import IssueClosure

NOW = datetime(2026, 10, 14, tzinfo=UTC)
OPERATOR = "thomas"
BOT = "maestro-bot"


def _budget(number: int, path: str) -> Issue:
    return Issue(
        number=number,
        title=f"maestro:source_budget:{path} — a source file is at its split-due size",
        labels=["gap:maestro"], body="b", created_at=f"2026-10-0{number}",
    )


def _plan(plan_id: str, status: str, issue: int) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title=plan_id, category="maintenance", rationale="r",
        proposed_changes=["c"], files_affected=[], expected_impact="e",
        status=status, issue_number=issue, created_at="2026-10-02T00:00:00+00:00",
    )


def test_pending_review_on_one_gap_leaves_the_other_eligible() -> None:
    tracker = MagicMock()
    tracker.list_open_or_none.return_value = [
        _budget(2, "maestro/agent.py"), _budget(3, "maestro/cli.py"),
    ]
    # Gaps 2 and 3 are detector fuel (class 4): a non-operator label, re-derived by a
    # ``gap_opens`` row.
    tracker.label_actor.return_value = BOT
    tracker.label_removed_at.return_value = None
    tracker.closure.return_value = IssueClosure(BOT, via_commit=False, closed=False)

    def execute(sql: str, params: tuple[Any, ...] = ()) -> MagicMock:
        result = MagicMock()
        hit = "owner_id = ? AND issue_number = ?" in sql and params[1] in {2, 3}
        result.fetchone.return_value = (1,) if hit else None
        result.fetchall.return_value = []
        return result

    store = MagicMock()
    store.connection.execute.side_effect = execute
    journal = MagicMock()
    journal.read_events_by_type.return_value = []
    selection = select_evolution_fuel(
        NOW, tracker=tracker, store=store, operator_logins=[OPERATOR],
        journal=journal, plans=[_plan("p", "pending_review", 3)], max_attempts=2,
        failed_excerpt="", own_login=BOT,
    )
    assert selection.selected is not None
    assert selection.selected.issue.number == 2
    assert selection.selected.fuel_class == 4
    assert selection.skipped == ((3, "live-plan"),)


def test_no_pending_skip_left_in_the_selector() -> None:
    tree = ast.parse(textwrap.dedent(inspect.getsource(select_evolution_fuel)))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    strings = {
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    }
    assert "pending_gap_plan" not in names
    assert "pending-review" not in strings
