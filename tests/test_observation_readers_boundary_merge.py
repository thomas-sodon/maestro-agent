"""``usd_per_accepted`` counts a merge whose plan predates the history start."""

from __future__ import annotations

from maestro.cost_tracking import CostSample
from maestro.memory import EvolutionPlan
from maestro.planning import observation_readers as obs
from maestro.planning.plan_status_history import PlanStatusChange

AS_OF = "2026-12-01T00:00:00Z"


def _plan(plan_id: str, ts: str) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at=ts, status="merged", reviewed_at=ts,
    )


def _row(plan_id: str, ts: str, before: str, after: str) -> PlanStatusChange:
    return PlanStatusChange(
        timestamp=ts, plan_id=plan_id, kind="status",
        from_status=before, to_status=after,
    )


def _sample(cost: float, ts: str) -> CostSample:
    return CostSample(
        timestamp=ts, cost_usd=cost, input_tokens=0, output_tokens=0,
        cache_read_tokens=0, cache_creation_tokens=0, caller="propose_plan",
        duration_ms=0,
    )


def _sources() -> obs.ReaderSources:
    return obs.ReaderSources(
        plans=[
            _plan("a", "2026-10-20T00:00:00+00:00"),
            _plan("b", "2026-11-05T00:00:00+00:00"),
        ],
        history=[
            _row("x", "2026-10-28T00:00:00+00:00", "pending_review", "approved"),
            _row("a", "2026-11-10T00:00:00+00:00", "approved", "merged"),
            _row("b", "2026-11-12T00:00:00+00:00", "approved", "merged"),
        ],
        cost_samples=[
            _sample(10.0, "2026-11-09T00:00:00+00:00"),
            _sample(10.0, "2026-11-11T00:00:00+00:00"),
        ],
    )


def test_boundary_merge_counts_in_usd_per_accepted() -> None:
    reading = obs.read_ledger_metric(
        "plan_validity", {"metric": "usd_per_accepted"}, sources=_sources(), as_of=AS_OF,
    )
    assert isinstance(reading, obs.Reading)
    assert reading.n == 2
    assert reading.value == 10.0


def test_boundary_merge_still_withheld_from_accept_rate() -> None:
    reading = obs.read_ledger_metric(
        "plan_validity", {"metric": "accept_rate"}, sources=_sources(), as_of=AS_OF,
    )
    assert isinstance(reading, obs.Reading)
    assert reading.n == 1
