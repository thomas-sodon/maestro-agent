"""Behaviour of ``scripts/deploy_retry.py`` (inconclusive deploy smoke deferral), via mem_fs."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

from maestro.cli import format_smoke_inconclusive_marker

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "deploy_retry.py"
_STATE = "/fake/tmp/maestro-deploy-defer.json"
_OUTPUT = "/fake/tmp/maestro-smoke-output.txt"
_NOW = 1_800_000_000
_HOUR = 3600


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("deploy_retry", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def retry() -> Any:
    return _load()


# --- parse_smoke_marker -------------------------------------------------------


def test_marker_present(retry: Any) -> None:
    text = "booting\nMAESTRO_SMOKE_OUTCOME=inconclusive reason=rate_limited resets_at=1743890400\n"
    assert retry.parse_smoke_marker(text) == 1743890400


def test_marker_absent(retry: Any) -> None:
    assert retry.parse_smoke_marker("Maestro stopped.\n") is retry.NO_MARKER


def test_marker_unknown_reset(retry: Any) -> None:
    text = "MAESTRO_SMOKE_OUTCOME=inconclusive reason=rate_limited resets_at=unknown\r\n"
    assert retry.parse_smoke_marker(text) is None


def test_marker_last_wins(retry: Any) -> None:
    text = (
        "MAESTRO_SMOKE_OUTCOME=inconclusive reason=rate_limited resets_at=100\n"
        "noise\n"
        "MAESTRO_SMOKE_OUTCOME=inconclusive reason=rate_limited resets_at=200\n"
    )
    assert retry.parse_smoke_marker(text) == 200


def test_marker_rejects_malformed_reset(retry: Any) -> None:
    text = "MAESTRO_SMOKE_OUTCOME=inconclusive reason=rate_limited resets_at=soon\n"
    assert retry.parse_smoke_marker(text) is retry.NO_MARKER


def test_no_marker_repr(retry: Any) -> None:
    assert repr(retry.NO_MARKER) == "NO_MARKER"


@pytest.mark.parametrize("resets_at", [1743890400, None])
def test_producer_marker_round_trips(retry: Any, resets_at: int | None) -> None:
    """The CLI's marker and the deploy-side parser cannot drift apart."""
    text = f"Maestro stopped.\n{format_smoke_inconclusive_marker(resets_at)}\n"
    assert retry.parse_smoke_marker(text) == resets_at


# --- compute_retry_after ------------------------------------------------------


def test_retry_after_known_reset_adds_margin(retry: Any) -> None:
    assert retry.compute_retry_after(_NOW + _HOUR, _NOW, 1) == _NOW + _HOUR + 120


def test_retry_after_clamped_to_floor(retry: Any) -> None:
    assert retry.compute_retry_after(_NOW - 10, _NOW, 1) == _NOW + 300


def test_retry_after_clamped_to_cap(retry: Any) -> None:
    assert retry.compute_retry_after(_NOW + 48 * _HOUR, _NOW, 1) == _NOW + 6 * _HOUR


def test_retry_after_unknown_reset_backs_off(retry: Any) -> None:
    assert retry.compute_retry_after(None, _NOW, 1) == _NOW + 1800
    assert retry.compute_retry_after(None, _NOW, 2) == _NOW + 3600
    assert retry.compute_retry_after(None, _NOW, 3) == _NOW + 7200
    assert retry.compute_retry_after(None, _NOW, 6) == _NOW + 6 * _HOUR


# --- record_deferral / defer --------------------------------------------------


def _defer(retry: Any, deployment_id: str, resets_at: str, now: int = _NOW) -> int:
    argv = ["defer", "--state", _STATE, "--deployment-id", deployment_id, "--resets-at", resets_at]
    return int(retry.main([*argv, "--now", str(now)]))


def test_defer_prints_retry_time_and_writes_state(
    retry: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _defer(retry, "42", str(_NOW + _HOUR)) == 0
    retry_after = _NOW + _HOUR + 120
    assert capsys.readouterr().out.strip() == f"{retry_after} {retry.iso_utc(retry_after)}"
    state = json.loads(mem_fs[_STATE])
    assert state == {"deployment_id": "42", "count": 1, "retry_after": retry_after, "resets_at": _NOW + _HOUR}
    assert f"{_STATE}.tmp" not in mem_fs


def test_defer_count_increments_for_same_id(retry: Any, mem_fs: dict[str, str]) -> None:
    assert _defer(retry, "42", "unknown") == 0
    assert _defer(retry, "42", "unknown") == 0
    state = json.loads(mem_fs[_STATE])
    assert state["count"] == 2
    assert state["retry_after"] == _NOW + 3600
    assert state["resets_at"] is None


def test_defer_count_resets_for_new_id(retry: Any, mem_fs: dict[str, str]) -> None:
    assert _defer(retry, "42", "unknown") == 0
    assert _defer(retry, "42", "unknown") == 0
    assert _defer(retry, "43", "unknown") == 0
    state = json.loads(mem_fs[_STATE])
    assert state["deployment_id"] == "43"
    assert state["count"] == 1


def test_defer_budget_exhausted_exits_3(
    retry: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    for _ in range(retry.MAX_DEFERRALS):
        assert _defer(retry, "42", "unknown") == 0
    before = mem_fs[_STATE]
    assert _defer(retry, "42", "unknown") == 3
    assert mem_fs[_STATE] == before
    assert "deferral budget spent" in capsys.readouterr().err


def test_defer_rejects_bad_resets_at(retry: Any, mem_fs: dict[str, str]) -> None:
    with pytest.raises(SystemExit) as exc_info:
        _defer(retry, "42", "soon")
    assert exc_info.value.code == 2


# --- gate ---------------------------------------------------------------------


def _gate(retry: Any, deployment_id: str, now: int) -> int:
    return int(retry.main(["gate", "--state", _STATE, "--deployment-id", deployment_id, "--now", str(now)]))


def test_gate_drives_without_state(retry: Any, mem_fs: dict[str, str]) -> None:
    assert _gate(retry, "42", _NOW) == 0


def test_gate_deferred_before_retry_after(
    retry: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert _defer(retry, "42", str(_NOW + _HOUR)) == 0
    capsys.readouterr()
    assert _gate(retry, "42", _NOW + _HOUR) == 3
    assert capsys.readouterr().out.strip() == retry.iso_utc(_NOW + _HOUR + 120)


def test_gate_drives_after_retry_after(retry: Any, mem_fs: dict[str, str]) -> None:
    assert _defer(retry, "42", str(_NOW + _HOUR)) == 0
    assert _gate(retry, "42", _NOW + _HOUR + 120) == 0


def test_gate_drives_a_different_id(retry: Any, mem_fs: dict[str, str]) -> None:
    assert _defer(retry, "42", str(_NOW + _HOUR)) == 0
    assert _gate(retry, "43", _NOW) == 0


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        json.dumps({"deployment_id": "42", "count": "1", "retry_after": 1, "resets_at": None}),
        json.dumps({"deployment_id": "", "count": 1, "retry_after": 1, "resets_at": None}),
        json.dumps({"deployment_id": "42", "count": True, "retry_after": 1, "resets_at": None}),
        json.dumps({"deployment_id": "42", "count": 1, "retry_after": 1, "resets_at": "x"}),
    ],
)
def test_gate_malformed_state_exits_2(
    retry: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str], content: str
) -> None:
    mem_fs[_STATE] = content
    assert _gate(retry, "42", _NOW) == 2
    assert "deploy-retry:" in capsys.readouterr().err


# --- smoke-marker -------------------------------------------------------------


def test_smoke_marker_cli_present(
    retry: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    mem_fs[_OUTPUT] = format_smoke_inconclusive_marker(1743890400) + "\n"
    assert retry.main(["smoke-marker", _OUTPUT]) == 0
    assert capsys.readouterr().out.strip() == "1743890400"


def test_smoke_marker_cli_unknown(
    retry: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    mem_fs[_OUTPUT] = format_smoke_inconclusive_marker(None) + "\n"
    assert retry.main(["smoke-marker", _OUTPUT]) == 0
    assert capsys.readouterr().out.strip() == "unknown"


def test_smoke_marker_cli_absent(
    retry: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str]
) -> None:
    mem_fs[_OUTPUT] = "Maestro stopped.\n"
    assert retry.main(["smoke-marker", _OUTPUT]) == 1
    assert capsys.readouterr().out == ""


def test_smoke_marker_cli_missing_file_exits_2(retry: Any, mem_fs: dict[str, str]) -> None:
    assert retry.main(["smoke-marker", "/fake/tmp/definitely-missing-smoke-output"]) == 2
