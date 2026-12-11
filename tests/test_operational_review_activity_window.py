"""The ops-review evidence window is framed in activity, never in days (#4756)."""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import pytest

from maestro import caller_spend
from maestro.caller_spend import (
    DOWNTIME_GAP,
    ActivityWindow,
    anchor_window,
    measure_uptime,
    read_activity_window,
)
from maestro.cost_tracking import CostSample, CostSampleBackend, UsageStamp, read_usage_stamps
from maestro.workflows import operational_review as ops
from tests.support.activity_window import END, steady_activity
from tests.test_operational_review import _inputs

_DAYS = re.compile(r"\bdays?\b")


def _window_section(text: str) -> str:
    return text.split("\n\n")[0]


def _gappy(span: timedelta, uptime: timedelta, gaps: int) -> ActivityWindow:
    return steady_activity(
        start_at=END - span, uptime_seconds=uptime.total_seconds(), downtime_gaps=gaps,
    )


# ── the pack ──────────────────────────────────────────────────────────


def test_pack_discloses_downtime_gap_in_window() -> None:
    win = _gappy(timedelta(days=40), timedelta(hours=3), 1)
    pack = ops.build_evidence_pack(_inputs(activity=win))
    section = _window_section(pack.text)
    assert section.startswith("## window\n" + ops.MOSTLY_DOWNTIME_NOTE + "\nwindow since ")
    assert "window since 2026-10-11 12:00 UTC" in section
    assert "[window.uptime_hours] uptime in window (hours): 3" in section
    assert "[window.span_hours] window span (hours): 960" in section
    assert "[window.downtime_gaps] downtime gaps in window: 1" in section
    assert _DAYS.search(pack.text) is None


def test_pack_with_one_gap_but_mostly_active_still_says_so() -> None:
    win = _gappy(timedelta(hours=10), timedelta(hours=8), 1)
    section = _window_section(ops.build_evidence_pack(_inputs(activity=win)).text)
    assert ops.DOWNTIME_NOTE in section
    assert ops.MOSTLY_DOWNTIME_NOTE not in section


def test_pack_without_gaps_states_window_in_activity_terms() -> None:
    pack = ops.build_evidence_pack(_inputs())
    section = _window_section(pack.text)
    assert ops.DOWNTIME_NOTE not in section
    assert ops.MOSTLY_DOWNTIME_NOTE not in section
    assert "[window.start_iteration] window start iteration: 90" in section
    assert "[window.iterations] metered iteration rows in window: 10" in section
    assert "[window.priced_calls] priced calls in window: 4" in section
    assert "[window.uptime_fraction] uptime share of window (fraction): 1" in section
    assert "spend.window_days" not in pack.figures
    assert "spend.iterations" not in pack.figures
    assert _DAYS.search(pack.text) is None


def test_empty_window_says_no_metered_iterations() -> None:
    win = ActivityWindow(None, None, END, 0, 0, 0.0, 0, DOWNTIME_GAP.total_seconds())
    pack = ops.build_evidence_pack(_inputs(activity=win))
    section = _window_section(pack.text)
    assert section.startswith("## window\n" + ops.NO_ACTIVITY_NOTE)
    assert "window.start_iteration" not in pack.figures
    assert "window.uptime_fraction" not in pack.figures
    assert pack.figures["window.span_hours"].value == 0.0


def test_notes_carry_no_digits() -> None:
    for note in (ops.NO_ACTIVITY_NOTE, ops.DOWNTIME_NOTE, ops.MOSTLY_DOWNTIME_NOTE):
        assert re.search(r"\d", note) is None
        assert len(note) <= ops.MAX_LINE_CHARS


def test_window_section_never_truncates_disclosure() -> None:
    win = _gappy(timedelta(days=40), timedelta(hours=3), 1)
    pack = ops.build_evidence_pack(_inputs(activity=win))
    section = _window_section(pack.text)
    assert "truncated" not in section
    assert len(section) <= ops.SECTION_BUDGETS["window"]
    budget = sum(ops.SECTION_BUDGETS.values()) + 2 * (len(ops.SECTION_BUDGETS) - 1)
    assert budget <= ops.MAX_EVIDENCE_PACK_CHARS


# ── the critic ────────────────────────────────────────────────────────


def _judge(text: str, ids: list[str], inputs: ops.EvidenceInputs,
           derived: ops.Derived | None = None,
           pack: ops.EvidencePack | None = None) -> str | None:
    built = pack if pack is not None else ops.build_evidence_pack(inputs)
    finding = ops.Finding(text, tuple(ids), derived)
    return ops.judge_finding(finding, ops.recompute_figures(inputs), built)


def test_critic_recomputes_window_figures() -> None:
    inputs = _inputs(activity=_gappy(timedelta(hours=40), timedelta(hours=4), 2))
    cited = "Over 10 iterations and 4 priced calls the loop was up 4 hours."
    ids = ["window.iterations", "window.priced_calls", "window.uptime_hours"]
    assert _judge(cited, ids, inputs) is None
    share = ops.Derived("percent", ("window.uptime_hours", "window.span_hours"), 10.0)
    assert _judge("Uptime was 10% of the window.", [], inputs, share) is None
    wrong_share = ops.Derived("percent", ("window.uptime_hours", "window.span_hours"), 99.0)
    assert _judge("Uptime was 99% of the window.", [], inputs, wrong_share) == "value_mismatch"
    assert _judge("Spend over 7 days.", [], inputs) == "unbacked_numeral"


def test_quoted_window_start_date_is_not_an_unbacked_numeral() -> None:
    inputs = _inputs()
    assert _judge("The window opens 2026-11-20 02:00 UTC.", [], inputs) is None
    assert _judge("The window opens 2026-11-20.", [], inputs) is None
    assert _judge("The window opens 2026-11-21.", [], inputs) == "unbacked_numeral"


# ── measure_uptime / anchor_window ───────────────────────────────────


_T0 = datetime(2026, 11, 1, tzinfo=UTC)


def _at(hours: float) -> datetime:
    return _T0 + timedelta(hours=hours)


def test_measure_uptime_no_gap() -> None:
    assert measure_uptime([_at(0), _at(1), _at(2)], gap=DOWNTIME_GAP) == (7200.0, 0)


def test_measure_uptime_one_gap() -> None:
    assert measure_uptime([_at(0), _at(1), _at(10)], gap=DOWNTIME_GAP) == (3600.0, 1)


def test_measure_uptime_gap_exactly_at_threshold_is_uptime() -> None:
    assert measure_uptime([_at(0), _at(2)], gap=DOWNTIME_GAP) == (7200.0, 0)


def test_measure_uptime_sorts_points() -> None:
    assert measure_uptime([_at(10), _at(0), _at(1)], gap=DOWNTIME_GAP) == (3600.0, 1)


def _stamp(i: int, metered: bool = True) -> UsageStamp:
    return UsageStamp(i, _at(i), metered)


def test_anchor_window_more_than_n_rows() -> None:
    assert anchor_window([_stamp(i) for i in range(5)], 3) == (_stamp(2), 3)


def test_anchor_window_fewer_than_n_rows() -> None:
    assert anchor_window([_stamp(1), _stamp(0)], 3) == (_stamp(0), 2)


def test_anchor_window_none() -> None:
    assert anchor_window([], 3) == (None, 0)
    assert anchor_window([_stamp(0)], 0) == (None, 0)


def test_anchor_window_unmetered_row_never_anchors() -> None:
    stamps = [_stamp(0, metered=False), _stamp(1), _stamp(2)]
    assert anchor_window(stamps, 3) == (_stamp(1), 2)


# ── read_activity_window ─────────────────────────────────────────────


def _sample(at: datetime, caller: str, cost: float, unmetered: bool = False) -> CostSample:
    return CostSample(at.isoformat(), cost, 1, 1, 0, 0, caller, 10, unmetered=unmetered)


class _Backend:
    def __init__(self, samples: list[CostSample]) -> None:
        self.samples = samples
        self.calls: list[tuple[float, datetime | None]] = []

    def samples_in_window(self, window_hours: float, *, now: datetime | None = None) -> list[CostSample]:
        self.calls.append((window_hours, now))
        return list(self.samples)


def test_read_activity_window_counts_priced_and_uptime() -> None:
    now = _at(10)
    samples = [
        _sample(_at(-5), "old", 9.0),
        _sample(_at(0.5), "propose_plan", 1.0),
        _sample(_at(1), "planner", 0.5),
        _sample(_at(1.5), "planner", 0.5, unmetered=True),
    ]
    backend = _Backend(samples)
    stamps = [_stamp(0), _stamp(1, metered=False)]
    win, reading = read_activity_window(
        cast(CostSampleBackend, backend), usage_stamps=stamps, last_iterations=100, now=now,
    )
    assert backend.calls == [(10.0, now)]
    assert win.start_iteration == 0
    assert win.start_at == _at(0)
    assert win.end_at == now
    assert win.iterations == 1
    assert reading.iterations == win.iterations
    assert win.priced_calls == 2
    # points 0, 0.5, 1, 1.5 (unmetered still activity), then a tail gap to 10.
    assert win.uptime_seconds == 5400.0
    assert win.downtime_gaps == 1
    assert win.mostly_downtime is True
    assert reading.window_days == 1
    assert reading.spend_usd == 1.5
    assert {c.caller for c in reading.by_caller} == {"propose_plan", "planner"}


def test_read_activity_window_long_call_is_not_downtime() -> None:
    now = _at(3)
    three_hours = 3 * 3600 * 1000
    long_call = CostSample(now.isoformat(), 2.0, 1, 1, 0, 0, "impl", three_hours)
    win, _ = read_activity_window(
        cast(CostSampleBackend, _Backend([long_call])),
        usage_stamps=[_stamp(0)], last_iterations=100, now=now,
    )
    assert win.downtime_gaps == 0
    assert win.uptime_seconds == 10800.0
    clamped = CostSample(now.isoformat(), 2.0, 1, 1, 0, 0, "impl", three_hours * 2)
    win2, _ = read_activity_window(
        cast(CostSampleBackend, _Backend([clamped])),
        usage_stamps=[_stamp(0)], last_iterations=100, now=now,
    )
    assert win2.downtime_gaps == 0
    assert win2.uptime_seconds == 10800.0


def test_read_activity_window_drops_samples_after_now() -> None:
    now = _at(2)
    late = _sample(_at(5), "late", 7.0)
    win, reading = read_activity_window(
        cast(CostSampleBackend, _Backend([_sample(_at(1), "planner", 1.0), late])),
        usage_stamps=[_stamp(0)], last_iterations=100, now=now,
    )
    assert win.priced_calls == 1
    assert win.uptime_seconds == 7200.0
    assert reading.spend_usd == 1.0


def test_read_activity_window_drops_usage_stamps_after_now() -> None:
    now = _at(2)
    win, reading = read_activity_window(
        cast(CostSampleBackend, _Backend([])),
        usage_stamps=[_stamp(0), _stamp(1), _stamp(5)], last_iterations=2, now=now,
    )
    assert win.iterations == 2
    assert reading.iterations == 2
    assert win.start_iteration == 0


def test_measure_uptime_busy_covers_long_step() -> None:
    assert measure_uptime([_at(0), _at(3)], gap=DOWNTIME_GAP, busy=[(_at(0), _at(3))]) == (10800.0, 0)
    assert measure_uptime([_at(0), _at(9)], gap=DOWNTIME_GAP, busy=[(_at(5), _at(9))]) == (14400.0, 1)


def test_read_activity_window_empty() -> None:
    backend = _Backend([])
    win, reading = read_activity_window(
        cast(CostSampleBackend, backend), usage_stamps=[], last_iterations=100, now=_at(0),
    )
    assert win.start_at is None
    assert win.span_seconds == 0.0
    assert win.uptime_fraction is None
    assert win.mostly_downtime is False
    assert reading.iterations == 0
    assert reading.by_caller == ()
    assert backend.calls == []


def test_span_never_negative() -> None:
    win = steady_activity(start_at=END + timedelta(hours=1))
    assert win.span_seconds == 0.0


# ── read_usage_stamps ────────────────────────────────────────────────


def test_read_usage_stamps_filters_rows(mem_fs: dict[str, str]) -> None:
    path = Path("/fake/memory/usage.jsonl")
    rows = [
        {"iteration": 1, "started_at": "2026-10-01T00:00:00+00:00"},
        {"iteration": 2, "started_at": "2026-11-02T00:00:00+00:00"},
        {"iteration": "x", "started_at": "2026-11-03T00:00:00+00:00", "unmetered": True},
        {"iteration": True, "started_at": "2026-11-03T01:00:00+00:00"},
        {"iteration": 4, "started_at": "2026-11-04T00:00:00"},
        {"iteration": 5},
    ]
    mem_fs[str(path)] = "".join(json.dumps(r) + "\n" for r in rows)
    stamps = read_usage_stamps(path, datetime(2026, 11, 1, tzinfo=UTC))
    assert stamps == [
        UsageStamp(2, datetime(2026, 11, 2, tzinfo=UTC), True),
        UsageStamp(None, datetime(2026, 11, 3, tzinfo=UTC), False),
        UsageStamp(None, datetime(2026, 11, 3, 1, tzinfo=UTC), True),
    ]


def test_read_usage_stamps_missing_log(mem_fs: dict[str, str]) -> None:
    assert read_usage_stamps(Path("/fake/memory/none.jsonl"), _T0) == []


@pytest.mark.parametrize("fraction", [0.49, 0.5])
def test_mostly_downtime_threshold(fraction: float) -> None:
    win = dataclasses.replace(steady_activity(), uptime_seconds=36_000.0 * fraction)
    assert win.mostly_downtime is (fraction < caller_spend.MOSTLY_DOWNTIME_BELOW)
