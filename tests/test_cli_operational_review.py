"""``maestro operational-review`` — the thin CLI adapter (proposal 170)."""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from maestro import cli, sdk
from maestro.loop.operational_review_trigger import Refusal
from maestro.workflows.engine import HaltReason
from maestro.workflows.operational_review import Dropped, Finding, ReviewOutcome
from tests.conftest import _sdk_runtime_scope
from tests.test_cli import _make_config
from tests.test_cost_surface_golden import _parser, _subparsers


def _outcome(halt: HaltReason | None = None) -> ReviewOutcome:
    return ReviewOutcome(
        "operational-review-abc", (Finding("t", (), None),),
        (Dropped("lens.x", "bad_op", "x"), Dropped("lens.y", "bad_op", "y")), halt, "text",
    )


def _invoke(result: Any, *, json_out: bool = False, warnings: list[str] | None = None,
            throttled: bool = False) -> tuple[str, str, MagicMock]:
    config = _make_config()
    runtime = MagicMock()
    runtime.budget_throttle_active = throttled
    seen: dict[str, Any] = {}

    async def fake_run(cfg: Any, **kw: Any) -> Any:
        seen.update(kw)
        assert kw["throttled"]() is throttled
        return result

    run = MagicMock(side_effect=fake_run)
    out, err = io.StringIO(), io.StringIO()
    with patch("maestro.dashboard.routes.read_loop_runtime", return_value=runtime), \
            patch("maestro.loop.operational_review_trigger.run_cli_review", run), \
            patch.object(type(config), "check_secrets", return_value=warnings or []), \
            patch.object(cli, "_build_agent", side_effect=AssertionError("agent built")), \
            patch("maestro.cli.Executor", side_effect=AssertionError("executor built")), \
            contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        cli.cmd_operational_review(argparse.Namespace(json=json_out), config)
    return out.getvalue(), err.getvalue(), run


def test_parser_and_handler_registered() -> None:
    sub = _subparsers(_parser())["operational-review"]
    assert sub.parse_args(["--json"]).json is True
    assert sub.parse_args([]).json is False
    assert "operational-review" in cli._SDK_RUNNING_COMMANDS


def test_success_prints_id_and_counts(mem_fs: dict[str, str]) -> None:
    out, err, run = _invoke(_outcome(), warnings=["no telegram"])
    assert "posted operational-review-abc: kept 1, dropped 2" in out
    assert "halted" not in out
    assert "warning: no telegram" in err
    assert run.call_count == 1


def test_success_names_halt(mem_fs: dict[str, str]) -> None:
    out, _, _ = _invoke(_outcome(HaltReason.BUDGET))
    assert "run halted: budget" in out


def test_json_output(mem_fs: dict[str, str]) -> None:
    out, _, _ = _invoke(_outcome(HaltReason.CALLS), json_out=True)
    assert json.loads(out) == {
        "message_id": "operational-review-abc", "kept": 1, "dropped": 2, "halt": "calls",
    }
    out, _, _ = _invoke(_outcome(), json_out=True)
    assert json.loads(out)["halt"] is None


@pytest.mark.parametrize("reason", ["the budget throttle is active", "one ran in the last 24h"])
def test_refusal_exits_1(mem_fs: dict[str, str], reason: str) -> None:
    with pytest.raises(SystemExit) as exc:
        _invoke(Refusal(reason), throttled="throttle" in reason)
    assert exc.value.code == 1


def test_refusal_message_on_stderr_and_self_model_untouched(mem_fs: dict[str, str]) -> None:
    config = _make_config()
    sm = str(config.memory_dir / "self_model.json")
    mem_fs[sm] = '{"seed": 1}'
    err = io.StringIO()
    with patch("maestro.dashboard.routes.read_loop_runtime", return_value=MagicMock()), \
            patch("maestro.loop.operational_review_trigger.run_cli_review",
                  MagicMock(side_effect=_async(Refusal("the budget throttle is active")))), \
            patch.object(type(config), "check_secrets", return_value=[]), \
            contextlib.redirect_stderr(err), pytest.raises(SystemExit):
        cli.cmd_operational_review(argparse.Namespace(json=False), config)
    assert "operational review refused: the budget throttle is active" in err.getvalue()
    assert mem_fs[sm] == '{"seed": 1}'


def _async(value: Any) -> Any:
    async def run(*_a: Any, **_k: Any) -> Any:
        return value
    return run


def test_main_scope_contains_operational_review_leak(mem_fs: dict[str, str]) -> None:
    before_backend = sdk._cost_sample_backend
    before_log_dir = sdk._sdk_log_dir
    with _sdk_runtime_scope():
        with patch("sys.argv", ["maestro", "operational-review"]), \
                patch("maestro.cli.cmd_operational_review"):
            cli.main()
        assert sdk._cost_sample_backend is not None
        assert sdk._sdk_log_dir is not None
    assert sdk._cost_sample_backend is before_backend
    assert sdk._sdk_log_dir == before_log_dir
