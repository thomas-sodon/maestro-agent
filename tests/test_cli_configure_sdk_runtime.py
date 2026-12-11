"""``cli.configure_sdk_runtime`` — the one shared SDK runtime owner (proposal 160)."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

from maestro import cli
from maestro.config import Config

_SEAMS = (
    "configure_sdk_logging",
    "configure_sdk_transcripts",
    "configure_sdk_model",
    "configure_tool_surface_config",
    "configure_sdk_fallback_model",
    "configure_sdk_task_budget",
    "configure_sdk_pricing",
    "configure_cost_tracking",
    "assert_fts5_available",
    "configure_sdk_warning_throttle",
    "configure_sdk_concurrency",
    "configure_sdk_stream_idle_timeout",
)


def _config(**overrides: object) -> Config:
    return replace(Config(memory_dir=Path("/fake/runtime_mem")), **overrides)  # type: ignore[arg-type]


def _run(config: Config, **kwargs: object) -> tuple[MagicMock, MagicMock]:
    parent = MagicMock(unsafe=True)
    builder = MagicMock(return_value="built")
    with ExitStack() as stack:
        for name in _SEAMS:
            module = "maestro.search" if name == "assert_fts5_available" else "maestro.sdk"
            stack.enter_context(patch(f"{module}.{name}", getattr(parent, name)))
        stack.enter_context(patch("maestro.cli._build_cost_sample_backend", builder))
        cli.configure_sdk_runtime(config, **kwargs)  # type: ignore[arg-type]
    return parent, builder


def test_seams_called_in_original_order() -> None:
    parent, _builder = _run(_config())
    assert [c[0] for c in parent.mock_calls] == list(_SEAMS)


def test_values_passed_from_config() -> None:
    config = _config(sdk_model="m", sdk_max_concurrent_queries=3, sdk_stream_idle_timeout_seconds=7)
    parent, _builder = _run(config)
    parent.configure_sdk_logging.assert_called_once_with(config.sdk_log_dir)
    parent.configure_sdk_model.assert_called_once_with("m")
    parent.configure_sdk_concurrency.assert_called_once_with(3)
    parent.configure_sdk_stream_idle_timeout.assert_called_once_with(7)


def test_default_builds_cost_backend() -> None:
    parent, builder = _run(_config())
    builder.assert_called_once()
    assert parent.configure_cost_tracking.call_args.args == ("built",)


def test_explicit_cost_backend_passed_through() -> None:
    backend = MagicMock()
    parent, builder = _run(_config(), cost_backend=backend)
    builder.assert_not_called()
    assert parent.configure_cost_tracking.call_args.args == (backend,)


def test_zero_stream_idle_gives_none() -> None:
    parent, _builder = _run(_config(sdk_stream_idle_timeout_seconds=0))
    parent.configure_sdk_stream_idle_timeout.assert_called_once_with(None)


def test_main_delegates(mem_fs: dict[str, str]) -> None:
    with patch("sys.argv", ["maestro", "run", "g"]), \
         patch("maestro.cli.cmd_run"), \
         patch("maestro.cli.configure_sdk_runtime") as runtime, \
         patch("logging.handlers.RotatingFileHandler", return_value=MagicMock()):
        cli.main()
    runtime.assert_called_once()
