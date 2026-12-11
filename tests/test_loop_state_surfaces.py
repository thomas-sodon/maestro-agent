"""Read surfaces report the loop counters from ``loop_state.json`` (proposal 170)."""

from __future__ import annotations

import argparse
import importlib.util
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from httpx import ASGITransport, AsyncClient

from maestro.cli import cmd_status
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.loop_state import LoopState, LoopStateStore, PendingPRRequest
from tests.conftest import capture_stdout

FAKE_DIR = Path("/fake/surf")
_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "wtf.py"
_DATA = "/fake/wtfdata"


def _seed(mem_fs: dict[str, str], directory: Path = FAKE_DIR) -> None:
    def _fill(s: LoopState) -> None:
        s.evolution_count = 11
        s.awakened_at = "2025-02-02T00:00:00+00:00"
        s.pending_user_requests.append("u1")
        s.pending_pr_requests.append(PendingPRRequest("Remediate PR #1: x"))

    LoopStateStore(directory).mutate(_fill)


def _app(mem_fs: dict[str, str]) -> Any:
    from maestro.agent import MaestroAgent
    from maestro.dashboard.app import create_app
    from maestro.evolution import EvolutionEngine
    from maestro.executor import Executor
    from maestro.journal import Journal
    from maestro.memory import Memory
    from maestro.notifications.base import NullNotifier
    from maestro.planner import Planner

    config = Config(memory_dir=FAKE_DIR, workspace=FAKE_DIR)
    memory = Memory(FAKE_DIR)
    consciousness = Consciousness(FAKE_DIR)
    journal = Journal(FAKE_DIR)
    notifier = NullNotifier()
    evolution = EvolutionEngine(memory, consciousness, journal, notifier, config=config)
    agent = MaestroAgent(
        config=config, consciousness=consciousness, journal=journal,
        memory=memory, executor=Executor(), planner=Planner(),
        evolution=evolution, notifier=notifier,
    )
    return create_app(agent)


async def _get(app: Any, url: str) -> dict[str, Any]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        resp = await c.get(url)
    assert resp.status_code == 200
    data: dict[str, Any] = resp.json()
    return data


@pytest.mark.asyncio
async def test_public_identity_reads_loop_state_not_self_model(mem_fs: dict[str, str]) -> None:
    _seed(mem_fs)
    app = _app(mem_fs)
    with patch.object(Consciousness, "load_self_model") as load:
        data = await _get(app, "/api/public/identity")
    load.assert_not_called()
    assert data["evolution_count"] == 11
    assert data["awakened_at"] == "2025-02-02T00:00:00+00:00"


@pytest.mark.asyncio
async def test_status_and_metrics_read_loop_state(mem_fs: dict[str, str]) -> None:
    _seed(mem_fs)
    app = _app(mem_fs)
    status = await _get(app, "/api/status")
    metrics = await _get(app, "/api/metrics")
    assert status["evolution_count"] == 11
    assert status["awakened_at"] == "2025-02-02T00:00:00+00:00"
    assert metrics["evolution_count"] == 11


def _capture(fn: Any, config: Config) -> str:
    buf = io.StringIO()
    with redirect_stdout(buf):
        fn(argparse.Namespace(), config)
    return buf.getvalue()


def test_cmd_status_prints_loop_state(mem_fs: dict[str, str]) -> None:
    config = Config(memory_dir=FAKE_DIR, workspace=FAKE_DIR)
    _seed(mem_fs)
    out = _capture(cmd_status, config)
    assert "Evolutions: 11" in out
    assert "Alive since: 2025-02-02T00:00:00+00:00" in out


def test_cmd_status_creates_no_loop_state(mem_fs: dict[str, str]) -> None:
    config = Config(memory_dir=FAKE_DIR, workspace=FAKE_DIR)
    out = _capture(cmd_status, config)
    assert "Evolutions: 0" in out
    assert str(FAKE_DIR / "loop_state.json") not in mem_fs


def _wtf() -> Any:
    spec = importlib.util.spec_from_file_location("wtf_surfaces", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_wtf(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> str:
    wtf = _wtf()
    monkeypatch.setattr(Path, "is_dir", lambda self: str(self) == _DATA)
    monkeypatch.setattr(sys, "argv", ["wtf.py", "all", "--data-dir", _DATA])
    assert int(wtf.main()) == 0
    return capsys.readouterr().out


def test_wtf_reads_loop_state(
    mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mem_fs[f"{_DATA}/self_model.json"] = json.dumps({
        "evolution_count": 1, "open_questions": ["q?"],
    })
    _seed(mem_fs, Path(_DATA))
    out = _run_wtf(monkeypatch, capsys)
    assert "  evolutions: 11" in out
    assert "pending_user_requests: 1" in out
    assert "pending_pr_requests: 1" in out
    assert "open_questions: 1" in out


def test_wtf_falls_back_to_legacy_self_model(
    mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mem_fs[f"{_DATA}/self_model.json"] = json.dumps({
        "evolution_count": 4, "pending_user_requests": ["a", "b"],
    })
    out = _run_wtf(monkeypatch, capsys)
    assert "  evolutions: 4" in out
    assert "pending_user_requests: 2" in out


def _preflight_config() -> Config:
    return Config(
        memory_dir=FAKE_DIR, workspace=FAKE_DIR,
        enable_session_reuse=False,
    )


def test_cmd_preflight_with_matching_schema_creates_no_loop_state(
    mem_fs: dict[str, str],
) -> None:
    from maestro.cli import cmd_preflight
    from maestro.migration import _write_fingerprint

    config = _preflight_config()
    config.ensure_dirs()
    _write_fingerprint(FAKE_DIR)
    out = capture_stdout(cmd_preflight, argparse.Namespace(), config)
    assert "schema: ok" in out
    assert "loop_state: evolutions=0" in out
    assert str(FAKE_DIR / "loop_state.json") not in mem_fs


def test_cmd_preflight_corrupt_loop_state_names_loop_state(
    mem_fs: dict[str, str],
) -> None:
    from maestro.cli import cmd_preflight
    from maestro.migration import _write_fingerprint

    config = _preflight_config()
    config.ensure_dirs()
    _write_fingerprint(FAKE_DIR)
    mem_fs[str(FAKE_DIR / "loop_state.json")] = "{not json"
    out = capture_stdout(cmd_preflight, argparse.Namespace(), config)
    assert "FAIL: Cannot load loop state" in out
    assert "Cannot load self model" not in out


def test_self_model_import_carries_legacy_keys_first(mem_fs: dict[str, str]) -> None:
    from maestro.cli import cmd_self_model

    config = Config(memory_dir=FAKE_DIR, workspace=FAKE_DIR)
    mem_fs[str(FAKE_DIR / "self_model.json")] = json.dumps({
        "identity_statements": ["I am"],
        "pending_user_requests": ["keep me"],
        "evolution_count": 9,
        "awakened_at": "2025-03-03T00:00:00+00:00",
    })
    mem_fs["/fake/import.json"] = json.dumps({"identity_statements": ["new"]})
    args = argparse.Namespace(
        self_model_command="import", file="/fake/import.json", dry_run=False,
    )
    capture_stdout(cmd_self_model, args, config)
    state = LoopStateStore(FAKE_DIR).load()
    assert state.pending_user_requests == ["keep me"]
    assert state.evolution_count == 9
    assert state.awakened_at == "2025-03-03T00:00:00+00:00"
    model = json.loads(mem_fs[str(FAKE_DIR / "self_model.json")])
    assert model["identity_statements"] == ["new"]
    assert "pending_user_requests" not in model


def test_self_model_import_exits_friendly_on_corrupt_loop_state(mem_fs: dict[str, str]) -> None:
    from maestro.cli import cmd_self_model

    config = Config(memory_dir=FAKE_DIR, workspace=FAKE_DIR)
    mem_fs[str(FAKE_DIR / "self_model.json")] = json.dumps({"pending_user_requests": ["x"]})
    mem_fs[str(FAKE_DIR / "loop_state.json")] = "{not json"
    mem_fs["/fake/import.json"] = json.dumps({"identity_statements": ["new"]})
    args = argparse.Namespace(self_model_command="import", file="/fake/import.json", dry_run=False)
    buf = io.StringIO()
    with redirect_stdout(buf), pytest.raises(SystemExit) as exc:
        cmd_self_model(args, config)
    assert exc.value.code == 1
    assert "Cannot import" in buf.getvalue()
    assert json.loads(mem_fs[str(FAKE_DIR / "self_model.json")]) == {"pending_user_requests": ["x"]}
