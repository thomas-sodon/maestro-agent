"""Tests for ``maestro plan-validity`` (proposal 160 step 3)."""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from maestro import cli
from maestro.cli import _hours_since, cmd_plan_validity, main
from maestro.cost_tracking import CostSample, JsonlCostSampleStore
from maestro.memory import EvolutionPlan, Memory
from tests.conftest import capture_stdout
from tests.test_cli import _make_config


def _args(**overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {"since": None, "json": False}
    values.update(overrides)
    return argparse.Namespace(**values)


def _seed(config: object) -> None:
    memory = Memory(config.memory_dir)  # type: ignore[attr-defined]
    now = datetime.now(UTC)
    for plan_id, status, reason in [
        ("m", "merged", None), ("r", "rejected", "already exists"),
    ]:
        memory.save_evolution_plan(EvolutionPlan(
            plan_id=plan_id, title=plan_id, category="capability", rationale="r",
            proposed_changes=["c"], files_affected=["maestro/x.py"],
            expected_impact="i", status=status,  # type: ignore[arg-type]
            rejection_reason=reason,
            created_at=(now - timedelta(days=2)).isoformat(),
        ))
    JsonlCostSampleStore(config.cost_samples_path).append(CostSample(  # type: ignore[attr-defined]
        timestamp=(now - timedelta(hours=1)).isoformat(), cost_usd=3.0,
        input_tokens=0, output_tokens=0, cache_read_tokens=0,
        cache_creation_tokens=0, caller="propose_plan", duration_ms=0,
    ))


@pytest.mark.parametrize("argv", [["plan-validity"], ["plan-validity", "--since", "2026-09-01", "--json"]])
def test_main_routes_plan_validity(mem_fs: dict[str, str], argv: list[str]) -> None:
    with patch("sys.argv", ["maestro", *argv]), \
         patch("maestro.cli.cmd_plan_validity") as mock_cmd:
        main()
    mock_cmd.assert_called_once()


def test_bad_since_is_a_usage_error(mem_fs: dict[str, str]) -> None:
    with patch("sys.argv", ["maestro", "plan-validity", "--since", "09/01"]), \
         patch("maestro.cli.cmd_plan_validity") as mock_cmd, \
         pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    mock_cmd.assert_not_called()


@pytest.mark.parametrize("name", [
    "measure-dead-on-arrival-mints", "measure-planning-grounding",
    "measure-rejection-classes", "measure-premise-accuracy",
])
def test_retired_subcommands_are_rejected(mem_fs: dict[str, str], name: str) -> None:
    with patch("sys.argv", ["maestro", name]), pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_human_output(mem_fs: dict[str, str]) -> None:
    config = _make_config()
    config.ensure_dirs()
    _seed(config)
    output = capture_stdout(cmd_plan_validity, _args(), config)
    assert "Plan Validity" in output
    assert "Accept rate:           50.0% (1/2;" in output
    assert "$ per accepted plan:   $3.00" in output
    assert "Premise Accuracy Report (last 100 records)" not in output


def test_json_output_and_read_only(mem_fs: dict[str, str]) -> None:
    config = _make_config()
    config.ensure_dirs()
    _seed(config)
    before = dict(mem_fs)
    output = capture_stdout(cmd_plan_validity, _args(json=True), config)
    data = json.loads(output)
    assert data["accept_rate"] == 0.5
    assert data["usd_per_accepted_plan"] == 3.0
    assert set(data["folded"]) == {
        "dead_on_arrival", "rejection_classes", "planning_grounding",
    }
    assert mem_fs == before


def test_since_bounds_the_cost_window(mem_fs: dict[str, str]) -> None:
    config = _make_config()
    config.ensure_dirs()
    with patch.object(cli, "_build_cost_sample_backend") as build:
        build.return_value.samples_in_window.return_value = []
        capture_stdout(cmd_plan_validity, _args(since="2026-09-01", json=True), config)
    hours = build.return_value.samples_in_window.call_args.args[0]
    assert hours > 24


def test_empty_ledger_skips_the_cost_read(mem_fs: dict[str, str]) -> None:
    config = _make_config()
    config.ensure_dirs()
    with patch.object(cli, "_build_cost_sample_backend") as build:
        output = capture_stdout(cmd_plan_validity, _args(json=True), config)
    build.return_value.samples_in_window.assert_not_called()
    assert json.loads(output)["accept_rate"] is None


def test_hours_since() -> None:
    assert _hours_since(None) == 0.0
    assert _hours_since("garbage") == 0.0
    recent = (datetime.now(UTC) - timedelta(hours=10)).isoformat()
    assert 33.9 < _hours_since(recent) < 34.1
    naive = (datetime.now(UTC) - timedelta(hours=10)).replace(tzinfo=None).isoformat()
    assert 33.9 < _hours_since(naive) < 34.1
    future = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    assert _hours_since(future) == 24.0
