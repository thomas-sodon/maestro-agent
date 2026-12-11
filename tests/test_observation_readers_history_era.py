"""``plan_validity`` readings over no-history plans and pre-history spend."""

from __future__ import annotations

from maestro.cost_tracking import CostSample
from maestro.memory import EvolutionPlan
from maestro.planning import observation_readers as obs
from maestro.planning.plan_status_history import PlanStatusChange

SEPT = "2026-09-15T00:00:00+00:00"
NOV = "2026-11-15T00:00:00+00:00"
AS_OF = "2026-12-06T00:00:00Z"


def _plan(plan_id: str, ts: str, status: str) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at=ts,
        status=status, reviewed_at=ts,
    )


def _sample(cost: float, ts: str) -> CostSample:
    return CostSample(
        timestamp=ts, cost_usd=cost, input_tokens=0, output_tokens=0,
        cache_read_tokens=0, cache_creation_tokens=0, caller="propose_plan",
        duration_ms=0,
    )


def _merge(plan_id: str, ts: str) -> PlanStatusChange:
    return PlanStatusChange(
        timestamp=ts, plan_id=plan_id, kind="status",
        from_status="approved", to_status="merged",
    )


def _usd(sources: obs.ReaderSources) -> obs.Reading | str:
    return obs.read_ledger_metric(
        "plan_validity", {"metric": "usd_per_accepted"}, sources, as_of=AS_OF,
    )


def test_pre_history_spend_excluded_from_usd_per_accepted() -> None:
    sources = obs.ReaderSources(
        plans=[_plan("a", SEPT, "merged"), _plan("b", SEPT, "merged"), _plan("c", NOV, "merged")],
        cost_samples=[_sample(10.0, SEPT), _sample(10.0, NOV)],
        history=[_merge("c", NOV)],
    )
    assert _usd(sources) == obs.Reading(10.0, 1, "usd")


def test_no_history_spend_and_merges_read_empty() -> None:
    sources = obs.ReaderSources(
        plans=[_plan("a", SEPT, "merged"), _plan("b", SEPT, "merged")],
        cost_samples=[_sample(10.0, SEPT)],
    )
    assert _usd(sources) == obs.Reading(None, 0, "usd")


def test_no_history_rejection_counts_for_remint_only() -> None:
    sources = obs.ReaderSources(plans=[_plan("r", SEPT, "rejected")])
    remint = obs.read_ledger_metric(
        "plan_validity", {"metric": "remint_rate"}, sources, as_of=AS_OF,
    )
    accept = obs.read_ledger_metric(
        "plan_validity", {"metric": "accept_rate"}, sources, as_of=AS_OF,
    )
    assert isinstance(remint, obs.Reading)
    assert remint.n == 1
    assert isinstance(accept, obs.Reading)
    assert accept.n == 0
