"""One objective plan-validity read surface (proposal 160 step 3).

:func:`build_plan_validity_report` composes the existing pure plan-quality
readers - :func:`~maestro.audit_checks.measure_dead_on_arrival_mints`,
:func:`~maestro.audit_checks.measure_rejection_classes` and
:func:`~maestro.audit_checks.measure_planning_grounding` - unchanged, and adds the headline figures none of them reported: accept rate (with a
Wilson 80% interval), plan premise accuracy, re-mint rate, $ per accepted plan,
refresh calls and decision counts.

Pure over injected inputs; ``maestro plan-validity`` is its one caller.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING

from maestro.audit_checks import (
    PLANNING_REFUSAL_TAGS,
    measure_dead_on_arrival_mints,
    measure_planning_grounding,
    measure_rejection_classes,
)
from maestro.cost_tracking import CALLER_GROUPS
from maestro.planning.plan_corpus import HOST_CLOSED_PREFIX, REMINT_REJECTION_RE
from maestro.planning.plan_replay import wilson_interval

if TYPE_CHECKING:
    from collections.abc import Sequence

    from maestro.cost_tracking import CostSample
    from maestro.memory import EvolutionPlan, RejectionRecord
    from maestro.planning.plan_status_history import PlanStatusChange

#: Coarse lexical re-mint proxy over a rejection reason - the corpus's tag C
#: vocabulary, read from its single owner.
_REMINT_REASON_RE = REMINT_REJECTION_RE
_REFRESH_CALLER = "curate_pending_plans"


@dataclass(frozen=True)
class PlanValidityReport:
    """Every plan-validity figure over one window."""

    since: str | None
    decided: int
    merged: int
    accept_rate: float | None
    accept_rate_interval: tuple[float, float]
    plan_premise_accuracy: float | None
    rejected: int
    remints: int
    remint_rate: float | None
    evolution_spend_usd: float
    usd_per_accepted_plan: float | None
    refresh_calls: dict[str, int]
    decisions: dict[str, dict[str, int]]
    dead_on_arrival: dict[str, object]
    rejection_classes: dict[str, object]
    planning_grounding: dict[str, object]


def build_plan_validity_report(
    *,
    plans: Sequence[EvolutionPlan],
    rejections: Sequence[RejectionRecord],
    cost_samples: Sequence[CostSample],
    history: Sequence[PlanStatusChange],
    since: str | None = None,
) -> PlanValidityReport:
    """Compose the folded readers and the headline figures over the window."""
    if since:
        window_plans = [p for p in plans if p.created_at and p.created_at >= since]
        window_rejections = [r for r in rejections if r.timestamp >= since]
        window_samples = [s for s in cost_samples if s.timestamp >= since]
        window_history = [h for h in history if h.timestamp >= since]
    else:
        window_plans = list(plans)
        window_rejections = list(rejections)
        window_samples = list(cost_samples)
        window_history = list(history)

    grounding = measure_planning_grounding(list(plans), since=since)
    decided: int = grounding["decided"]  # type: ignore[assignment]
    rejected_human: int = grounding["rejected"]  # type: ignore[assignment]
    tree_checkable: int = grounding["tree_checkable"]  # type: ignore[assignment]
    merged = decided - rejected_human

    rejected_plans = [
        p for p in window_plans
        if p.status == "rejected"
        and not (p.rejection_reason or "").startswith(HOST_CLOSED_PREFIX)
    ]
    remints = sum(
        1 for p in rejected_plans
        if _REMINT_REASON_RE.search(p.rejection_reason or "")
    )
    spend = sum(
        s.cost_usd for s in window_samples
        if CALLER_GROUPS.get(s.caller) == "Evolution"
    )
    curate_calls = sum(1 for s in window_samples if s.caller == _REFRESH_CALLER)
    refine_rows = sum(1 for h in window_history if h.kind == "refine")

    return PlanValidityReport(
        since=since,
        decided=decided,
        merged=merged,
        accept_rate=merged / decided if decided else None,
        accept_rate_interval=wilson_interval(merged, decided),
        plan_premise_accuracy=1 - tree_checkable / decided if decided else None,
        rejected=len(rejected_plans),
        remints=remints,
        remint_rate=remints / len(rejected_plans) if rejected_plans else None,
        evolution_spend_usd=spend,
        usd_per_accepted_plan=spend / merged if merged else None,
        refresh_calls={
            "curate_pending_plans": curate_calls,
            "refine": refine_rows,
            "total": curate_calls + refine_rows,
        },
        decisions={
            "by_status": dict(sorted(Counter(p.status for p in window_plans).items())),
            "history_by_kind": dict(
                sorted(Counter(h.kind for h in window_history).items())
            ),
        },
        dead_on_arrival=measure_dead_on_arrival_mints(window_plans, n=0),
        rejection_classes=measure_rejection_classes(window_rejections, n=0),
        planning_grounding=grounding,
    )


def report_payload(report: PlanValidityReport) -> dict[str, object]:
    """The ``--json`` form of *report*."""
    return {
        "since": report.since,
        "accept_rate": report.accept_rate,
        "accept_rate_interval": list(report.accept_rate_interval),
        "plan_premise_accuracy": report.plan_premise_accuracy,
        "remint_rate": report.remint_rate,
        "usd_per_accepted_plan": report.usd_per_accepted_plan,
        "refresh_calls": report.refresh_calls,
        "decisions": report.decisions,
        "folded": {
            "dead_on_arrival": report.dead_on_arrival,
            "rejection_classes": report.rejection_classes,
            "planning_grounding": report.planning_grounding,
        },
    }


def _pct(value: float | None) -> str:
    return f"{value:.1%}" if value is not None else "n/a"


def _render_headline(report: PlanValidityReport) -> list[str]:
    low, high = report.accept_rate_interval
    usd = report.usd_per_accepted_plan
    lines = ["Plan Validity", "=" * 40]
    if report.since:
        lines.append(f"Since:                 {report.since}")
    lines += [
        f"Accept rate:           {_pct(report.accept_rate)} "
        f"({report.merged}/{report.decided}; Wilson 80%: {low:.1%}-{high:.1%})",
        f"Plan premise accuracy: {_pct(report.plan_premise_accuracy)}",
        f"Re-mint rate:          {_pct(report.remint_rate)} "
        f"({report.remints}/{report.rejected}; coarse lexical proxy)",
        f"$ per accepted plan:   {f'${usd:.2f}' if usd is not None else 'n/a'} "
        f"(evolution spend ${report.evolution_spend_usd:.2f})",
        f"Refresh calls:         {report.refresh_calls['total']} "
        f"(curate_pending_plans={report.refresh_calls['curate_pending_plans']}, "
        f"refine={report.refresh_calls['refine']})",
        "Decisions by status:   " + (", ".join(
            f"{k}={v}" for k, v in report.decisions["by_status"].items()
        ) or "none"),
        "History rows by kind:  " + (", ".join(
            f"{k}={v}" for k, v in report.decisions["history_by_kind"].items()
        ) or "none"),
    ]
    return lines


def _render_dead_on_arrival(report: dict[str, object]) -> list[str]:
    total: int = report["total"]  # type: ignore[assignment]
    by_reason: dict[str, int] = report["by_reason"]  # type: ignore[assignment]
    if not by_reason:
        return [f"No dead-on-arrival plan mints (window total: {total})."]
    by_channel: dict[str, int] = report["by_channel"]  # type: ignore[assignment]
    fraction: float = report["doa_fraction"]  # type: ignore[assignment]
    content_fraction: float = report["content_fraction"]  # type: ignore[assignment]
    lines = [
        "Dead-on-Arrival Plan Mints",
        "=" * 40,
        "Dead on arrival = obsoleted at the backlog-saturation / admission gate.",
        f"Window plans:     {total}",
        f"Dead on arrival:  {report['dead_on_arrival']}",
        f"DOA fraction:     {fraction:.1%}",
        "",
    ]
    if by_channel:
        lines.append("By mint channel:")
        lines += [f"  {c}: {n}" for c, n in sorted(by_channel.items())]
        lines.append("")
    lines.append("By refusal reason (every door refusal):")
    lines += [f"  {r}: {n}" for r, n in sorted(by_reason.items())]
    lines.append(
        f"Content deaths (grounding + restatement): {report['content_dead']} "
        f"({content_fraction:.1%})"
    )
    return lines


def _render_rejection_classes(report: dict[str, object]) -> list[str]:
    if not report["total"]:
        return ["No rejections recorded."]
    by_class: dict[str, int] = report["by_class"]  # type: ignore[assignment]
    fraction: float = report["any_grounding_fraction"]  # type: ignore[assignment]
    return [
        "Rejection Classes",
        "=" * 40,
        "Coarse lexical proxy; classes overlap (rejections are compound).",
        f"Window rejections: {report['total']}",
        *(f"  {name}: {count}" for name, count in by_class.items()),
        f"Any grounding class: {report['any_grounding_class']} ({fraction:.1%})",
        f"Tree-checkable: {report['tree_checkable']}",
    ]


def _render_planning_grounding(report: dict[str, object], since: str | None) -> list[str]:
    fraction: float = report["tree_checkable_fraction"]  # type: ignore[assignment]
    by_tag: dict[str, int] = report["refusals_by_tag"]  # type: ignore[assignment]
    lines = ["Planning Grounding", "=" * 40]
    if since:
        lines.append(f"Since:                 {since}")
    lines += [
        f"Decided plans:         {report['decided']}",
        f"Rejected:              {report['rejected']}",
        f"Tree-checkable:        {report['tree_checkable']} ({fraction:.1%} of rejected)",
        f"Door refusals:         {report['door_refusals']}",
    ]
    door_tags = [t for t in PLANNING_REFUSAL_TAGS if t.startswith("ungrounded:")]
    other_tags = [t for t in PLANNING_REFUSAL_TAGS if t not in door_tags]
    lines += [f"  {tag + ':':<21}{by_tag[tag]}" for tag in door_tags if by_tag[tag]]
    if any(by_tag[tag] for tag in other_tags):
        lines.append("Other grounding refusals:")
        lines += [f"  {tag + ':':<21}{by_tag[tag]}" for tag in other_tags if by_tag[tag]]
    coverage = report["read_coverage"]
    lines += [
        f"Plans with reads:      {report['with_reads']}",
        f"No reads recorded:     {report['no_reads_recorded']}",
        f"Read coverage:         {coverage:.1%}" if isinstance(coverage, float)
        else "Read coverage:         no reads recorded",
    ]
    return lines


def render_report(report: PlanValidityReport) -> str:
    """The human form: headline, then each folded section in its old shape."""
    sections = [
        _render_headline(report),
        _render_dead_on_arrival(report.dead_on_arrival),
        _render_rejection_classes(report.rejection_classes),
        _render_planning_grounding(report.planning_grounding, report.since),
    ]
    return "\n\n".join("\n".join(lines) for lines in sections)
