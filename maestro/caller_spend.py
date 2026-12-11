"""Per-caller spend over a trailing window, and the activity-anchored evidence window.

Folds the already-recorded per-call spend (``cost_samples.jsonl`` via
:class:`~maestro.cost_tracking.CostSampleBackend`) and an injected loop-iteration
count into one :class:`SpendReading`. Normalising per *iteration* (not per
wall-clock day) is deliberate: standby or throttle sleep lowers spend per day
without making any iteration cheaper. Every per-iteration figure is ``None`` —
unknown, never zero — when no iterations were counted.

Pure assembly over :func:`~maestro.cost_tracking.build_cost_rates`: unmetered
samples are excluded exactly as the throttle excludes them. The window never
outreaches the hot files: :func:`effective_window_days` clamps it to the
archive threshold, and the reading carries the requested span alongside it.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta

from maestro.cost_tracking import (
    CALLER_GROUPS,
    CostRateSnapshot,
    CostSampleBackend,
    UsageStamp,
    _as_utc,
    _zeroed_snapshot,
    build_cost_rates,
    cost_rates_from_samples,
)

#: Provenance of ``spend_usd``: the SDK-reported per-call ``total_cost_usd``
#: recorded in the cost-sample store, not a provider invoice.
SPEND_SOURCE = "sdk_reported_total_cost_usd"

@dataclass(frozen=True)
class CallerWindowSpend:
    """One caller's spend within the reading's window."""

    caller: str
    group: str
    cost_usd: float
    calls: int
    usd_per_iteration: float | None


@dataclass(frozen=True)
class SpendReading:
    """Spend over a trailing window, normalised per day and per iteration."""

    window_days: int
    requested_window_days: int
    iterations: int
    spend_usd: float
    spend_usd_per_day: float
    spend_usd_per_iteration: float | None
    by_caller: tuple[CallerWindowSpend, ...]
    spend_source: str = SPEND_SOURCE

    def to_dict(self) -> dict[str, object]:
        return {
            "window_days": self.window_days,
            "requested_window_days": self.requested_window_days,
            "iterations": self.iterations,
            "spend_usd": self.spend_usd,
            "spend_usd_per_day": self.spend_usd_per_day,
            "spend_usd_per_iteration": self.spend_usd_per_iteration,
            "by_caller": [asdict(spend) for spend in self.by_caller],
            "spend_source": self.spend_source,
        }


def _per_iteration(amount: float, iterations: int) -> float | None:
    return amount / iterations if iterations > 0 else None


def effective_window_days(requested_days: int, archive_threshold_days: int) -> int:
    """Clamp *requested_days* to what the hot files can still cover.

    ``archive_threshold_days`` of ``0`` means archival is disabled, so nothing
    is clamped; otherwise rows older than the threshold have been rotated cold.
    """
    if archive_threshold_days > 0:
        return min(requested_days, archive_threshold_days)
    return requested_days


def read_spend(
    backend: CostSampleBackend,
    *,
    window_days: int,
    iterations: int,
    requested_window_days: int | None = None,
) -> SpendReading:
    """Assemble the spend reading over the trailing *window_days*.

    ``by_caller`` is sorted by descending cost, caller name breaking ties.
    """
    snapshot = build_cost_rates(backend, window_hours=window_days * 24)
    return _reading(
        snapshot,
        window_days=window_days,
        iterations=iterations,
        requested_window_days=(
            window_days if requested_window_days is None else requested_window_days
        ),
    )


def _reading(
    snapshot: CostRateSnapshot,
    *,
    window_days: int,
    iterations: int,
    requested_window_days: int,
) -> SpendReading:
    callers = sorted(
        snapshot.by_caller.items(), key=lambda item: (-item[1].cost_usd, item[0]),
    )
    by_caller = tuple(
        CallerWindowSpend(
            caller=caller,
            group=CALLER_GROUPS.get(caller, "Other"),
            cost_usd=rate.cost_usd,
            calls=rate.calls,
            usd_per_iteration=_per_iteration(rate.cost_usd, iterations),
        )
        for caller, rate in callers
    )
    return SpendReading(
        window_days=window_days,
        requested_window_days=requested_window_days,
        iterations=iterations,
        spend_usd=snapshot.total_cost_usd,
        spend_usd_per_day=snapshot.cost_per_day,
        spend_usd_per_iteration=_per_iteration(snapshot.total_cost_usd, iterations),
        by_caller=by_caller,
    )


def read_window_spend(
    backend: CostSampleBackend,
    *,
    requested_days: int,
    archive_threshold_days: int,
    count_iterations: Callable[[datetime], int],
    now: datetime,
) -> SpendReading:
    """Read the clamped trailing window ending at *now*."""
    days = effective_window_days(requested_days, archive_threshold_days)
    return read_spend(
        backend,
        window_days=days,
        iterations=count_iterations(now - timedelta(days=days)),
        requested_window_days=requested_days,
    )


#: A silence between two activity stamps longer than this is downtime. A
#: paused loop counts too: a rate-limit extended-idle probe flushes no usage
#: row mid-iteration and books a cost sample only when a result arrived, and a
#: warning-hold wait stamps nothing, so either can open a gap this long. So
#: can a zero-SDK stretch inside a running iteration (``tend_evolution_prs``
#: running quality gates for many open PRs, a red-root gate run): those books
#: no usage row or cost sample until it ends. "Paused or down" is therefore a
#: documented over-approximation, and the pack's notes never say just "down".
DOWNTIME_GAP = timedelta(hours=2)
#: Below this share of the window spent up, the window is "mostly downtime".
MOSTLY_DOWNTIME_BELOW = 0.5


@dataclass(frozen=True)
class ActivityWindow:
    """The evidence window anchored on loop activity rather than a day count.

    It spans from the start of the oldest of the last N metered iterations to
    *end_at* (now), so a tail of silence after the last iteration is measured.
    ``start_iteration``/``start_at`` are ``None`` when no metered iteration
    was recorded within the hot-file horizon.
    """

    start_iteration: int | None
    start_at: datetime | None
    end_at: datetime
    iterations: int
    priced_calls: int
    uptime_seconds: float
    downtime_gaps: int
    gap_threshold_seconds: float

    @property
    def span_seconds(self) -> float:
        if self.start_at is None:
            return 0.0
        return max((self.end_at - self.start_at).total_seconds(), 0.0)

    @property
    def uptime_fraction(self) -> float | None:
        span = self.span_seconds
        return self.uptime_seconds / span if span > 0 else None

    @property
    def mostly_downtime(self) -> bool:
        fraction = self.uptime_fraction
        return fraction is not None and fraction < MOSTLY_DOWNTIME_BELOW


def anchor_window(
    stamps: Sequence[UsageStamp], last_iterations: int,
) -> tuple[UsageStamp | None, int]:
    """The oldest of the last *last_iterations* metered stamps, and how many
    metered stamps the window holds. An unmetered stamp never anchors."""
    metered = sorted((s for s in stamps if s.metered), key=lambda s: s.started_at)
    window = metered[-last_iterations:] if last_iterations > 0 else []
    if not window:
        return None, 0
    return window[0], len(window)


def measure_uptime(
    points: Sequence[datetime],
    *,
    gap: timedelta,
    busy: Sequence[tuple[datetime, datetime]] = (),
) -> tuple[float, int]:
    """Sum the intervals between consecutive *points* (sorted here) no longer
    than *gap*; each longer interval is one downtime gap unless a *busy*
    interval (a call in flight) covers it. Busy endpoints are added as points,
    so every step lies either wholly inside a busy interval or outside all of
    them. Returns ``(uptime_seconds, gap_count)``."""
    ordered = sorted([*points, *(t for span in busy for t in span)])
    limit = gap.total_seconds()
    uptime = 0.0
    gaps = 0
    for earlier, later in itertools.pairwise(ordered):
        step = (later - earlier).total_seconds()
        if step > limit and not any(b0 <= earlier and later <= b1 for b0, b1 in busy):
            gaps += 1
        else:
            uptime += step
    return uptime, gaps


def read_activity_window(
    backend: CostSampleBackend,
    *,
    usage_stamps: Sequence[UsageStamp],
    last_iterations: int,
    now: datetime,
) -> tuple[ActivityWindow, SpendReading]:
    """Anchor the window on the last *last_iterations* metered iterations and
    read uptime, priced calls and spend over it.

    Uptime points are the window start, every usage and cost-sample stamp in
    it (unmetered included: an unmetered call is still activity), and *now*.
    Each sample contributes its finish stamp, and its call duration (finish
    minus ``duration_ms``, clamped to the window start) counts as uptime. Priced calls and spend are
    aggregated from the same single sample read, so they cover exactly the
    samples uptime measured. The returned
    reading's ``window_days`` is calendar reach only and is never rendered.
    """
    # A row that started after *now* (appended between the caller's clock
    # read and the file read) is outside the window on every axis.
    usage_stamps = [s for s in usage_stamps if s.started_at <= now]
    anchor, iterations = anchor_window(usage_stamps, last_iterations)
    threshold = DOWNTIME_GAP.total_seconds()
    if anchor is None:
        empty = ActivityWindow(None, None, now, 0, 0, 0.0, 0, threshold)
        return empty, _reading(
            _zeroed_snapshot(), window_days=0, iterations=0, requested_window_days=0,
        )
    start = anchor.started_at
    span_hours = max((now - start).total_seconds(), 1.0) / 3600
    samples = [
        s for s in backend.samples_in_window(span_hours, now=now)
        if start <= _as_utc(s.timestamp) <= now
    ]
    points = [start, now]
    points.extend(s.started_at for s in usage_stamps if start <= s.started_at <= now)
    points.extend(_as_utc(s.timestamp) for s in samples)
    # A sample is stamped when its call finishes; the call's whole duration
    # (clamped to the window start) is activity, so one long call is never
    # read as a downtime gap.
    busy = [
        (max(_as_utc(s.timestamp) - timedelta(milliseconds=s.duration_ms), start),
         _as_utc(s.timestamp))
        for s in samples
    ]
    uptime, gaps = measure_uptime(points, gap=DOWNTIME_GAP, busy=busy)
    reading = _reading(
        cost_rates_from_samples(samples, span_hours),
        window_days=math.ceil(span_hours / 24),
        iterations=iterations,
        requested_window_days=math.ceil(span_hours / 24),
    )
    priced = sum(c.calls for c in reading.by_caller)
    window = ActivityWindow(
        start_iteration=anchor.iteration,
        start_at=start,
        end_at=now,
        iterations=iterations,
        priced_calls=priced,
        uptime_seconds=uptime,
        downtime_gaps=gaps,
        gap_threshold_seconds=threshold,
    )
    return window, reading
