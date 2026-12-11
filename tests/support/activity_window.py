"""A steady, gap-free :class:`ActivityWindow` for operational-review tests."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

from maestro.caller_spend import DOWNTIME_GAP, ActivityWindow

END = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def steady_activity(**over: Any) -> ActivityWindow:
    """Ten iterations over ten fully-up hours, no downtime gap."""
    base = ActivityWindow(
        start_iteration=90,
        start_at=END - timedelta(hours=10),
        end_at=END,
        iterations=10,
        priced_calls=4,
        uptime_seconds=36_000.0,
        downtime_gaps=0,
        gap_threshold_seconds=DOWNTIME_GAP.total_seconds(),
    )
    return replace(base, **over)
