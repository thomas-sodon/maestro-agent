"""A history row stamped after ``as_of`` cannot change a ``plan_validity`` reading."""

from __future__ import annotations

from maestro.memory import EvolutionPlan
from maestro.planning import observation_readers as obs
from maestro.planning.plan_status_history import PlanStatusChange

SEPT = "2026-09-15T00:00:00+00:00"
AS_OF = "2026-10-01T00:00:00Z"
LATER = "2026-11-20T00:00:00+00:00"


def _plan(plan_id: str, status: str) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at=SEPT, status=status, reviewed_at=SEPT,
    )


def _accept(history: list[PlanStatusChange]) -> obs.Reading | str:
    sources = obs.ReaderSources(
        plans=[_plan("m", "merged"), _plan("r", "rejected")], history=history,
    )
    return obs.read_ledger_metric(
        "plan_validity", {"metric": "accept_rate"}, sources, as_of=AS_OF,
    )


def test_future_history_row_does_not_change_accept_rate() -> None:
    future = PlanStatusChange(
        timestamp=LATER, plan_id="r", kind="status",
        from_status="rejected", to_status="obsolete",
    )
    without = _accept([])
    with_future = _accept([future])
    assert with_future == without
    assert isinstance(with_future, obs.Reading)
    assert with_future.n == 0
