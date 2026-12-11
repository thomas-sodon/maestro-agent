"""``status_as_of`` before a plan's first history row maps that row's
``from_status`` through the ``reviewed_at`` rule (proposal 160, AC4)."""

from __future__ import annotations

from maestro.memory import EvolutionPlan
from maestro.planning.plan_status_history import PlanStatusChange, status_as_of


def _plan(status: str, reviewed_at: str | None) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id="p1", title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", acceptance_criteria=["a"],
        status=status,  # type: ignore[arg-type]
        created_at="2026-09-01T00:00:00", reviewed_at=reviewed_at,
    )


def _row(from_status: str, to_status: str) -> PlanStatusChange:
    return PlanStatusChange(timestamp="2026-10-29T00:00:00", plan_id="p1",
                            kind="status", from_status=from_status,
                            to_status=to_status)


def test_from_status_reached_after_the_cutoff_reads_pending_review() -> None:
    plan = _plan("merged", "2026-09-05T00:00:00")
    rows = [_row("approved", "merged")]
    assert status_as_of(plan, rows, "2026-09-03T00:00:00") == "pending_review"
    assert status_as_of(plan, rows, "2026-09-06T00:00:00") == "approved"


def test_implemented_from_status_maps_to_approved() -> None:
    plan = _plan("merged", "2026-09-05T00:00:00")
    rows = [_row("implemented", "merged")]
    assert status_as_of(plan, rows, "2026-09-06T00:00:00") == "approved"


def test_rejected_from_status_needs_reviewed_at() -> None:
    rows = [_row("rejected", "rejected")]
    assert status_as_of(_plan("rejected", None), rows,
                        "2026-09-06T00:00:00") == "pending_review"
    assert status_as_of(_plan("rejected", "2026-09-05T00:00:00"), rows,
                        "2026-09-06T00:00:00") == "rejected"
