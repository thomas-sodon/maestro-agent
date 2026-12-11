"""``plan-validity`` / ``plan-eval`` warn when rotated cold plans exist."""

from __future__ import annotations

import pytest

from maestro.cli import _COLD_PLANS_FILENAME, _warn_cold_plans
from tests.test_cli import _make_config


def test_warns_when_cold_sibling_exists(
    mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    config = _make_config()
    config.ensure_dirs()
    mem_fs[str(config.memory_dir / _COLD_PLANS_FILENAME)] = "{}\n"
    _warn_cold_plans(config)
    captured = capsys.readouterr()
    assert "archived (cold) plans are not included" in captured.err
    assert captured.out == ""


def test_silent_without_cold_sibling(
    mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    config = _make_config()
    config.ensure_dirs()
    _warn_cold_plans(config)
    assert capsys.readouterr().err == ""
