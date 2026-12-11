"""Tests for the plan-validity read surface (proposal 160 step 3)."""

from __future__ import annotations

from maestro.audit_checks import (
    measure_dead_on_arrival_mints,
    measure_planning_grounding,
    measure_rejection_classes,
)
from maestro.cost_tracking import CostSample
from maestro.memory import EvolutionPlan, RejectionRecord
from maestro.planning.plan_replay import wilson_interval
from maestro.planning.plan_status_history import PlanStatusChange
from maestro.planning.plan_validity_report import (
    build_plan_validity_report,
    render_report,
    report_payload,
)


def _plan(plan_id: str, created_at: str, **overrides: object) -> EvolutionPlan:
    fields: dict[str, object] = dict(
        plan_id=plan_id, title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at=created_at,
    )
    fields.update(overrides)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


def _rej(plan_id: str, reason: str, ts: str) -> RejectionRecord:
    return RejectionRecord(
        plan_id=plan_id, title="t", category="capability", priority="capability",
        rejection_reason=reason, timestamp=ts,
    )


def _sample(caller: str, cost: float, ts: str) -> CostSample:
    return CostSample(
        timestamp=ts, cost_usd=cost, input_tokens=0, output_tokens=0,
        cache_read_tokens=0, cache_creation_tokens=0, caller=caller, duration_ms=0,
    )


def _history(kind: str, ts: str) -> PlanStatusChange:
    return PlanStatusChange(
        timestamp=ts, plan_id="x", kind=kind,  # type: ignore[arg-type]
        from_status="pending_review", to_status="pending_review",
    )


PLANS = [
    _plan("old", "2026-08-01T00:00:00", status="merged"),
    _plan("m1", "2026-09-02T00:00:00", status="merged", grounded_reads=["maestro/x.py"]),
    _plan("r1", "2026-09-03T00:00:00", status="rejected",
          rejection_reason="already exists"),
    _plan("r2", "2026-09-04T00:00:00", status="rejected",
          rejection_reason="re-mint of abcdef012345"),
    _plan("r3", "2026-09-05T00:00:00", status="rejected",
          rejection_reason="PR closed without merging"),
    _plan("d1", "2026-09-06T00:00:00", status="obsolete",
          obsolete_reason="Admission gate refused net-new mint: full"),
    _plan("d2", "2026-09-06T00:00:00", status="obsolete",
          obsolete_reason="[ungrounded:duplicate] x [planner-read]"),
    _plan("p", "2026-09-07T00:00:00"),
]
REJECTIONS = [
    _rej("old", "not needed", "2026-08-02T00:00:00"),
    _rej("r1", "already exists", "2026-09-03T00:00:00"),
    _rej("r2", "re-mint", "2026-09-04T00:00:00"),
]
SAMPLES = [
    _sample("propose_plan", 4.0, "2026-09-02T00:00:00"),
    _sample("curate_pending_plans", 1.0, "2026-09-03T00:00:00"),
    _sample("run_task", 100.0, "2026-09-03T00:00:00"),
    _sample("propose_plan", 50.0, "2026-08-02T00:00:00"),
]
HISTORY = [
    _history("refine", "2026-09-03T00:00:00"),
    _history("status", "2026-09-04T00:00:00"),
    _history("refine", "2026-08-03T00:00:00"),
]


def test_headline_figures_all_time(mem_fs: dict[str, str]) -> None:
    report = build_plan_validity_report(
        plans=PLANS, rejections=REJECTIONS,
        cost_samples=SAMPLES, history=HISTORY,
    )
    assert report.decided == 4
    assert report.merged == 2
    assert report.accept_rate == 0.5
    assert report.accept_rate_interval == wilson_interval(2, 4)
    assert report.plan_premise_accuracy == 0.75
    assert report.rejected == 2
    assert report.remints == 1
    assert report.remint_rate == 0.5
    assert report.evolution_spend_usd == 55.0
    assert report.usd_per_accepted_plan == 27.5
    assert report.refresh_calls == {"curate_pending_plans": 1, "refine": 2, "total": 3}
    assert report.decisions["by_status"] == {
        "merged": 2, "obsolete": 2, "pending_review": 1, "rejected": 3,
    }
    assert report.decisions["history_by_kind"] == {"refine": 2, "status": 1}


def test_since_filters_every_input(mem_fs: dict[str, str]) -> None:
    report = build_plan_validity_report(
        plans=PLANS, rejections=REJECTIONS,
        cost_samples=SAMPLES, history=HISTORY, since="2026-09-01",
    )
    window = [p for p in PLANS if p.created_at >= "2026-09-01"]
    assert report.decided == 3
    assert report.merged == 1
    assert report.dead_on_arrival == measure_dead_on_arrival_mints(window, n=0)
    assert report.rejection_classes == measure_rejection_classes(REJECTIONS[1:], n=0)
    assert report.evolution_spend_usd == 5.0
    assert report.usd_per_accepted_plan == 5.0
    assert report.refresh_calls["refine"] == 1
    assert "old" not in {p for p in report.decisions["by_status"]}
    assert report.decisions["by_status"]["merged"] == 1


def test_render_and_payload(mem_fs: dict[str, str]) -> None:
    report = build_plan_validity_report(
        plans=PLANS, rejections=REJECTIONS,
        cost_samples=SAMPLES, history=HISTORY, since="2026-08-01",
    )
    text = render_report(report)
    assert "Plan Validity" in text
    assert "Since:                 2026-08-01" in text
    assert "Accept rate:           50.0% (2/4;" in text
    assert "Dead-on-Arrival Plan Mints" in text
    assert "By mint channel:" in text
    assert "Rejection Classes" in text
    assert "  ungrounded:read:     1" in text
    assert "Read coverage:         100.0%" in text
    assert "Task premise accuracy" not in text
    payload = report_payload(report)
    assert set(payload["folded"]) == {  # type: ignore[call-overload]
        "dead_on_arrival", "rejection_classes", "planning_grounding",
    }
    assert payload["accept_rate"] == 0.5
    assert "premise_accuracy" not in payload


def test_render_other_grounding_refusals() -> None:
    from maestro.planning.plan_validity_report import _render_planning_grounding

    grounding = measure_planning_grounding([
        _plan("c", "2026-09-01", status="obsolete",
              obsolete_reason="Cites unshipped CLI evidence: maestro x"),
    ])
    lines = _render_planning_grounding(grounding, None)
    assert "Other grounding refusals:" in lines
    assert "  cli-evidence:        1" in lines


