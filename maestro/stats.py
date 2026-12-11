"""Iteration health summary — backward-compatible shim re-exporting health helpers.

The canonical implementations of ``success_rate``, ``failure_streak``, and
``outcome_trend`` now live in :mod:`maestro.health_check`.  This module
re-exports them under their original private names (``_success_rate``, etc.)
so existing call-sites and tests continue to work.

``is_health_noteworthy`` and ``summarize_iteration_health`` delegate to
:func:`~maestro.health_check.summarize_health`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from maestro.diagnostics import DiagnosticSnapshot
from maestro.health_check import failure_streak as _failure_streak  # noqa: F401
from maestro.health_check import outcome_trend as _outcome_trend  # noqa: F401
from maestro.health_check import success_rate as _success_rate  # noqa: F401
from maestro.health_check import summarize_health
from maestro.memory import (
    TaskRecord,
)
from maestro.remediation_tracker import (
    pr_number_from_remediation_goal,
)


def is_health_noteworthy(
    tasks: list[TaskRecord],
    snapshot: DiagnosticSnapshot,
) -> bool:
    """Return True when iteration health crosses a threshold worth reporting.

    Delegates to :func:`~maestro.health_check.summarize_health` and returns
    the ``is_noteworthy`` flag.  Kept for backward compatibility.

    Triggers on any of:
    - Task success rate below 70% (with at least 3 tasks)
    - Failure streak of 3 or more consecutive non-success outcomes
    - Recent error count of 5 or more in the diagnostic snapshot
    - Cost trend classified as 'spiking'
    - Cost trend 'rising' with a recent iteration cost above $0.05
    """
    return summarize_health(tasks, snapshot).is_noteworthy


def summarize_iteration_health(
    tasks: list[TaskRecord],
    snapshot: DiagnosticSnapshot,
) -> str:
    """Build a compact pipe-delimited health summary string.

    Delegates to :func:`~maestro.health_check.summarize_health` and formats
    the result.  Kept for backward compatibility.
    """
    s = summarize_health(tasks, snapshot)
    cost = s.cost_trend or "unknown"

    base = (
        f"success_rate={s.success_rate:.0%} | "
        f"failure_streak={s.failure_streak} | "
        f"outcome_trend={s.outcome_trend} | "
        f"errors={s.error_count} | "
        f"cost_trend={cost}"
    )
    for condition in s.conditions:
        base = f"{base}\n{condition}"
    return base


# ---------------------------------------------------------------------------
# Per-PR remediation-lap ledger — a read-only instrument that quantifies the
# treadmill per owned PR lineage. ``cost-report`` is global and ``cost-per-task``
# is per-task; neither aggregates every remediation lap against the *one PR* the
# laps re-remediate. This ledger groups the ``Remediate PR #<n>:`` lineage so a
# per-PR empty target (many laps, much time, OWNED-NET-DELTA still zero) is
# visible in numbers before the next expensive lap is staked. It measures only —
# no gate, no disposal, no stand-down; structurally incapable of "giving up".
# ---------------------------------------------------------------------------

# Matches a leading bracketed state tag in a remediation ``result_summary``
# (e.g. ``[stood-down]``, ``[merged]``, ``[ci-pending-hold]``, ``[fetch-missing]``)
# — the honest per-lap blocker label when the row carries no explicit ``blocker``
# field.
_BRACKET_TAG_PATTERN = re.compile(r"\[([^\]]+)\]")


@dataclass(frozen=True)
class PRLapLedgerRow:
    """One PR lineage's aggregated remediation-lap waste.

    Attributes
    ----------
    pr_number:
        The PR the grouped laps re-remediated.
    lap_count:
        Sum of the grouped rows' ``lap_count`` (each row defaults to one lap).
    total_duration_seconds:
        Sum of the grouped rows' durations (``duration_seconds`` /
        ``duration_secs``).
    blocker_labels:
        The distinct blocker labels seen across the lineage, sorted.
    latest_outcome:
        The outcome of the chronologically latest grouped row (input order is
        append order == chronological), ``""`` when none carried an outcome.
    """

    pr_number: int
    lap_count: int
    total_duration_seconds: float
    blocker_labels: tuple[str, ...]
    latest_outcome: str


def _ledger_pr_number(row: Mapping[str, object]) -> int | None:
    """Extract the PR number from a task row's goal/title/description.

    Tries each field in turn, matching the unified ``Remediate PR #<n>:`` header
    via :func:`~maestro.remediation_tracker.pr_number_from_remediation_goal`
    (start-anchored, so a stray ``#1234`` in a summary never misattributes).
    Returns ``None`` when no field yields a remediation-lineage PR number.
    """
    for key in ("goal", "title", "description"):
        value = row.get(key)
        if isinstance(value, str) and value:
            pr = pr_number_from_remediation_goal(value)
            if pr is not None:
                return pr
    return None


def _ledger_lap_count(row: Mapping[str, object]) -> int:
    """Return the row's ``lap_count`` (positive int), defaulting to one lap.

    A remediation task row is itself one lap, so a row lacking an explicit
    ``lap_count`` — the norm for real ``TaskRecord`` data — contributes exactly
    one lap. A non-positive or non-int value also falls back to one.
    """
    raw = row.get("lap_count", 1)
    if isinstance(raw, bool):
        return 1
    if isinstance(raw, int) and raw > 0:
        return raw
    return 1


def _ledger_duration_seconds(row: Mapping[str, object]) -> float:
    """Return the row's duration in seconds from either duration field.

    Prefers ``duration_seconds`` (the plan's field name) then falls back to
    ``duration_secs`` (the real :class:`~maestro.memory.TaskRecord` field);
    a missing or non-numeric value contributes zero.
    """
    for key in ("duration_seconds", "duration_secs"):
        raw = row.get(key)
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return float(raw)
    return 0.0


def _ledger_blocker_label(row: Mapping[str, object]) -> str | None:
    """Return the row's blocker label, or ``None`` when none is present.

    Prefers an explicit non-empty ``blocker`` field; otherwise falls back to
    the leading bracketed state tag in ``result_summary`` (e.g. ``[stood-down]``
    → ``stood-down``), the honest per-lap label real remediation rows carry.
    """
    raw = row.get("blocker")
    if isinstance(raw, str) and raw.strip():
        return raw.strip()
    summary = row.get("result_summary")
    if isinstance(summary, str):
        match = _BRACKET_TAG_PATTERN.search(summary)
        if match:
            return match.group(1).strip()
    return None


def aggregate_pr_lap_ledger(
    tasks: list[dict[str, object]],
) -> list[PRLapLedgerRow]:
    """Aggregate remediation-lap waste per PR lineage from task-history rows.

    Groups *tasks* by the PR number extracted from each row's
    ``Remediate PR #<n>:`` goal/title/description (see :func:`_ledger_pr_number`)
    and, per PR, sums ``lap_count`` (each row defaults to one lap) and duration
    seconds, collects the set of distinct blocker labels, and keeps the latest
    row's outcome. Rows with no extractable PR number are **dropped** — never
    attributed to another PR. Returns one :class:`PRLapLedgerRow` per distinct
    PR, sorted ascending by ``pr_number``.

    Pure over its input, zero SDK cost; **measurement-only** — no gate,
    actuator, disposal, or stand-down. It reads a narrative and returns a ledger
    so a per-PR empty target is visible in numbers before the next lap is staked.
    """
    lap_counts: dict[int, int] = {}
    durations: dict[int, float] = {}
    blockers: dict[int, set[str]] = {}
    outcomes: dict[int, str] = {}
    for row in tasks:
        if not isinstance(row, Mapping):
            continue
        pr = _ledger_pr_number(row)
        if pr is None:
            continue
        if pr not in lap_counts:
            lap_counts[pr] = 0
            durations[pr] = 0.0
            blockers[pr] = set()
            outcomes[pr] = ""
        lap_counts[pr] += _ledger_lap_count(row)
        durations[pr] += _ledger_duration_seconds(row)
        label = _ledger_blocker_label(row)
        if label:
            blockers[pr].add(label)
        outcome = row.get("outcome")
        if isinstance(outcome, str) and outcome:
            outcomes[pr] = outcome
    return [
        PRLapLedgerRow(
            pr_number=pr,
            lap_count=lap_counts[pr],
            total_duration_seconds=durations[pr],
            blocker_labels=tuple(sorted(blockers[pr])),
            latest_outcome=outcomes[pr],
        )
        for pr in sorted(lap_counts)
    ]
