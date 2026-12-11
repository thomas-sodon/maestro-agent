"""``accept_rate`` withholds plans decided before plan-status history began."""

from __future__ import annotations

from maestro.memory import EvolutionPlan
from maestro.planning import observation_readers as obs
from maestro.planning.plan_status_history import PlanStatusChange

SEPT = "2026-09-15T00:00:00+00:00"
OCT = "2026-10-20T00:00:00+00:00"
NOV = "2026-11-20T00:00:00+00:00"
AS_OF = "2026-12-01T00:00:00Z"


def _plan(plan_id: str, ts: str, status: str) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at=ts, status=status, reviewed_at=ts,
    )


def _row(plan_id: str, ts: str, before: str, after: str) -> PlanStatusChange:
    return PlanStatusChange(
        timestamp=ts, plan_id=plan_id, kind="status",
        from_status=before, to_status=after,
    )


def _reading(sources: obs.ReaderSources, metric: str) -> obs.Reading | str:
    return obs.read_ledger_metric(
        "plan_validity", {"metric": metric}, sources=sources, as_of=AS_OF,
    )


def _sources() -> obs.ReaderSources:
    return obs.ReaderSources(
        plans=[_plan("m", SEPT, "merged"), _plan("r", SEPT, "rejected")],
        history=[_row("m", NOV, "approved", "merged")],
    )


def test_pre_history_merge_and_rejection_both_withheld() -> None:
    reading = _reading(_sources(), "accept_rate")
    assert isinstance(reading, obs.Reading)
    assert reading.n == 0
    assert reading.value is None


def test_pre_history_rejection_kept_for_remint_rate() -> None:
    reading = _reading(_sources(), "remint_rate")
    assert isinstance(reading, obs.Reading)
    assert reading.n == 1


def test_plans_minted_after_history_start_still_decide() -> None:
    sources = obs.ReaderSources(
        plans=[_plan("m", NOV, "merged"), _plan("r", NOV, "rejected")],
        history=[
            _row("x", OCT, "pending_review", "approved"),
            _row("m", NOV, "approved", "merged"),
            _row("r", NOV, "pending_review", "rejected"),
        ],
    )
    reading = _reading(sources, "accept_rate")
    assert isinstance(reading, obs.Reading)
    assert reading.n == 2
    assert reading.value == 0.5


def test_post_start_rejection_without_its_own_row_withheld() -> None:
    sources = obs.ReaderSources(
        plans=[_plan("r", NOV, "rejected")],
        history=[_row("x", OCT, "pending_review", "approved")],
    )
    reading = _reading(sources, "accept_rate")
    assert isinstance(reading, obs.Reading)
    assert reading.n == 0
