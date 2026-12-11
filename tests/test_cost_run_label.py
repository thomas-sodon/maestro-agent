"""Cost samples carry run_label / TTL split / floor; run-label grouping (proposal 161 step 3)."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from maestro.cli import cmd_cost_report
from maestro.cost_tracking import (
    UNLABELLED_RUN,
    CostSample,
    _cost_sample_from_dict,
    aggregate_by_run_label,
    is_cold_write,
)
from tests.conftest import capture_stdout
from tests.test_cli import _make_config

_NOW = datetime.now(UTC).isoformat()


def _sample(
    cost: float, *, label: str | None = None, create: int = 0, read: int = 0,
    one_hour: int = 0, floor: bool = False, unmetered: bool = False, estimated: bool = False,
) -> CostSample:
    return CostSample(
        _NOW, cost, 1, 1, read, create, "c", 1,
        estimated=estimated, unmetered=unmetered, run_label=label,
        cache_creation_1h_tokens=one_hour, output_floor_applied=floor,
    )


def _raw(**extra: object) -> dict[str, object]:
    return {
        "timestamp": _NOW, "cost_usd": 1.0, "input_tokens": 1, "output_tokens": 1,
        "cache_read_tokens": 0, "cache_creation_tokens": 0, "caller": "c",
        "duration_ms": 1, **extra,
    }


def test_round_trip_new_fields() -> None:
    raw = _raw(run_label="r1", cache_creation_1h_tokens=7, output_floor_applied=True)
    sample = _cost_sample_from_dict(raw, Path("x"))
    assert sample is not None
    assert sample.run_label == "r1"
    assert sample.cache_creation_1h_tokens == 7
    assert sample.output_floor_applied is True


def test_legacy_row_reads_defaults() -> None:
    sample = _cost_sample_from_dict(_raw(), Path("x"))
    assert sample is not None
    assert sample.run_label is None
    assert sample.cache_creation_1h_tokens == 0
    assert sample.output_floor_applied is False


def test_bad_types_fall_back() -> None:
    raw = _raw(run_label=3, cache_creation_1h_tokens=True, output_floor_applied="yes")
    sample = _cost_sample_from_dict(raw, Path("x"))
    assert sample is not None
    assert sample.run_label is None
    assert sample.cache_creation_1h_tokens == 0
    assert sample.output_floor_applied is False


def test_cold_write() -> None:
    assert is_cold_write(_sample(0, create=5)) is True
    assert is_cold_write(_sample(0, create=5, read=1)) is False
    assert is_cold_write(_sample(0)) is False


def test_aggregate_by_run_label() -> None:
    rows = aggregate_by_run_label([
        _sample(1.0, label="a", create=10, one_hour=4, floor=True),
        _sample(2.0, label="a", create=10, read=3, estimated=True),
        _sample(5.0, label="b"),
        _sample(9.0, label="a", create=100, unmetered=True),
        _sample(0.5),
    ])
    assert [r.run_label for r in rows] == ["b", "a", UNLABELLED_RUN]
    a = rows[1]
    assert a.calls == 3
    assert a.cost_usd == pytest.approx(3.0)
    assert a.estimated_calls == 1
    assert a.floor_applied_calls == 1
    assert a.cold_writes == 1
    assert a.cache_creation_5m_tokens == 16
    assert a.cache_creation_1h_tokens == 4


def test_aggregate_empty() -> None:
    assert aggregate_by_run_label([]) == []


class _Backend:
    def __init__(self, samples: list[CostSample]) -> None:
        self.samples = samples
        self.windows: list[float] = []

    def samples_in_window(self, window_hours: float, *, now: datetime | None = None) -> list[CostSample]:
        self.windows.append(window_hours)
        return list(self.samples)


def _args(*, as_json: bool) -> argparse.Namespace:
    return argparse.Namespace(days=2, json=as_json, by_caller=False, by_run_label=True)


def test_cost_report_by_run_label_text(mem_fs: dict[str, str]) -> None:
    backend = _Backend([_sample(1.25, label="plan:mint", create=10, one_hour=3)])
    with patch("maestro.cli._build_cost_sample_backend", return_value=backend):
        output = capture_stdout(cmd_cost_report, _args(as_json=False), _make_config())
    assert backend.windows == [48]
    assert "Spend by run label — last 2 days" in output
    assert "plan:mint: $1.2500 over 1 calls, cold writes 1, floor-applied 0, cache writes 5m 7 / 1h 3" in output


def test_cost_report_by_run_label_text_empty(mem_fs: dict[str, str]) -> None:
    with patch("maestro.cli._build_cost_sample_backend", return_value=_Backend([])):
        output = capture_stdout(cmd_cost_report, _args(as_json=False), _make_config())
    assert "No calls in the window." in output


def test_cost_report_by_run_label_json(mem_fs: dict[str, str]) -> None:
    backend = _Backend([_sample(2.0, label="r"), _sample(1.0)])
    with patch("maestro.cli._build_cost_sample_backend", return_value=backend):
        output = capture_stdout(cmd_cost_report, _args(as_json=True), _make_config())
    rows = json.loads(output)["run_label_spend"]
    assert [row["run_label"] for row in rows] == ["r", UNLABELLED_RUN]
    assert rows[0]["cost_usd"] == pytest.approx(2.0)


def test_cost_report_by_run_label_flag_parses(mem_fs: dict[str, str]) -> None:
    from maestro.cli import main

    with patch("sys.argv", ["maestro", "cost-report", "--by-run-label"]), \
         patch("maestro.cli.cmd_cost_report") as mock_cmd:
        main()
    assert mock_cmd.call_args.args[0].by_run_label is True
