"""Structured health summary — consolidates task-level and diagnostic signals.

Canonical home for health-metric helpers (``success_rate``, ``failure_streak``,
``outcome_trend``) and the :class:`HealthSummary` dataclass that bundles them
into a single object with a computed ``is_noteworthy`` flag.

These helpers were originally private functions in :mod:`maestro.stats`; they
now live here to eliminate a circular dependency (health_check → stats → health_check).
:mod:`maestro.stats` re-exports them under their old private names for backward
compatibility.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from maestro import host_capacity
from maestro.audit_checks import is_no_op_task
from maestro.diagnostics import DiagnosticSnapshot, is_rising_high_cost
from maestro.memory import TaskRecord

# ``_ensure_utc`` (UTC-normalizing a datetime) is imported from
# :mod:`maestro.journal` rather than redefined here — the two were
# byte-identical. ``journal`` is a leaf dependency (it imports only
# ``search``/``types``), so importing it introduces no cycle.

# ---------------------------------------------------------------------------
# Public health-metric helpers
# ---------------------------------------------------------------------------


def success_rate(tasks: list[TaskRecord]) -> float:
    """Return the fraction of tasks with outcome 'success', or 1.0 if empty."""
    if not tasks:
        return 1.0
    successes = sum(1 for t in tasks if t.outcome == "success")
    return successes / len(tasks)


def failure_streak(tasks: list[TaskRecord]) -> int:
    """Count consecutive non-success outcomes from the most recent task backward."""
    streak = 0
    for task in reversed(tasks):
        if task.outcome != "success":
            streak += 1
        else:
            break
    return streak


def outcome_trend(tasks: list[TaskRecord]) -> str:
    """Classify the recent outcome pattern as 'improving', 'declining', or 'stable'.

    Compares the success rate of the newer half against the older half.
    Requires at least 4 tasks for a meaningful split; returns 'stable' otherwise.
    """
    if len(tasks) < 4:
        return "stable"
    mid = len(tasks) // 2
    older = tasks[:mid]
    newer = tasks[mid:]
    rate_old = success_rate(older)
    rate_new = success_rate(newer)
    delta = rate_new - rate_old
    if delta >= 0.2:
        return "improving"
    if delta <= -0.2:
        return "declining"
    return "stable"


# ---------------------------------------------------------------------------
# HealthSummary
# ---------------------------------------------------------------------------

# No-op task rate threshold — when more than 30% of the recent-task window
# are classified as no-op (confirmed existing state without changes), a
# health condition is surfaced. Zero SDK cost, deterministic substring
# classification via :func:`~maestro.audit_checks.is_no_op_task`.
_NO_OP_RATE_THRESHOLD = 0.3

# Window size for the no-op rate check (number of most-recent tasks).
_NO_OP_RATE_WINDOW = 10

@dataclass
class HealthSummary:
    """Snapshot of iteration health signals with a noteworthy gate."""

    success_rate: float
    failure_streak: int
    outcome_trend: str
    error_count: int
    cost_trend: str | None
    is_noteworthy: bool
    conditions: list[str] = field(default_factory=list)


def summarize_health(
    tasks: list[TaskRecord],
    snapshot: DiagnosticSnapshot,
) -> HealthSummary:
    """Build a :class:`HealthSummary` from recent tasks and a diagnostic snapshot.

    The ``is_noteworthy`` flag is the single, canonical definition of the
    iteration-health threshold rule
    (:func:`~maestro.stats.is_health_noteworthy` is a backward-compatible
    shim that delegates here). It fires when any of:

    - Task success rate below 70 % (with at least 3 tasks)
    - Failure streak of 3 or more consecutive non-success outcomes
    - Recent error count of 5 or more
    - Cost trend classified as ``'spiking'``
    - Cost trend ``'rising'`` with a recent iteration cost above $0.05

    Additionally, ``conditions`` collects human-readable strings for
    structural health signals:

    - **No-op task rate** — when > 30 % of the last 10 tasks confirmed
      existing state without producing changes (deterministic substring
      classification, zero SDK cost).
    - **Host-capacity saturation** — one entry per saturated resource (load
      per core, memory, swap, free disk on the Docker root) in the snapshot's
      optional host-capacity reading (proposal 125); nothing when the sensor is
      off or the snapshot carries no reading.
    """
    rate = success_rate(tasks)
    streak = failure_streak(tasks)
    trend = outcome_trend(tasks)
    error_count = snapshot.recent_error_count
    cost_trend = snapshot.cost_trend

    conditions: list[str] = []

    # No-op task rate condition — single-pass scan avoids the duplicate
    # classification that previously called compute_no_op_rate() and then
    # re-walked the same window to count no-op tasks.
    window_slice = tasks[-_NO_OP_RATE_WINDOW:]
    if window_slice:
        no_op_count = sum(
            1 for t in window_slice if is_no_op_task(t.result_summary)
        )
        no_op_rate = no_op_count / len(window_slice)
        if no_op_rate > _NO_OP_RATE_THRESHOLD:
            conditions.append(
                f"No-op task rate {round(no_op_rate * 100)}% "
                f"({no_op_count}/{len(window_slice)} recent tasks confirmed "
                f"existing state without producing changes)"
            )

    # Host-capacity saturation (proposal 125) — each saturated resource in the
    # snapshot's reading (load per core, memory, swap, free disk on the Docker
    # root) adds one condition, flipping is_noteworthy via the bool(conditions)
    # OR below. The reading rides the snapshot the function already takes, so a
    # None reading — the sensor off, or a snapshot carrying none — extends
    # ``conditions`` by nothing and leaves the output byte-identical to today.
    conditions.extend(host_capacity.saturation_conditions(snapshot.host_capacity))

    # A sustained cost climb now reads as "rising" (not "spiking"), so mirror
    # the diagnostics.is_noteworthy parity via the shared predicate: a "rising"
    # trend whose most recent iteration cost is high in absolute terms is still
    # worth surfacing.  Without this, reclassifying sustained increases would
    # silently drop the health-summary alert the old "spiking" label provided.
    noteworthy = (
        (len(tasks) >= 3 and rate < 0.70)
        or streak >= 3
        or error_count >= 5
        or cost_trend == "spiking"
        or is_rising_high_cost(snapshot)
        or bool(conditions)
    )

    return HealthSummary(
        success_rate=rate,
        failure_streak=streak,
        outcome_trend=trend,
        error_count=error_count,
        cost_trend=cost_trend,
        is_noteworthy=noteworthy,
        conditions=conditions,
    )
