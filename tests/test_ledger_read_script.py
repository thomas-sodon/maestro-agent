"""Tests for ``scripts/ledger_read.py``, the read-only CLI runner over live ledgers.

It backs ``/wtf`` and ``/quality-gates plan-eval``: this checkout's report code
runs against the live loop's data directory, so the guard that matters is that
nothing outside the read-only report subcommands, and no ``--record``, gets
through.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ledger_read.py"
_DATA = "/fake/data"


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("ledger_read_script", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def lr(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(Path, "is_dir", lambda self: str(self) == _DATA)
    monkeypatch.delenv("MAESTRO_DATA_DIR", raising=False)
    return _load()


def test_read_only_commands_are_the_four_reports(lr: Any) -> None:
    assert {"audit-flags", "cost-report", "plan-eval", "plan-validity"} == lr.READ_ONLY_COMMANDS


def test_parse_takes_data_dir_as_a_separate_value(lr: Any) -> None:
    assert lr.parse(["--data-dir", _DATA, "plan-validity", "--json"]) == (
        Path(_DATA), ["plan-validity", "--json"])


def test_parse_takes_data_dir_with_equals(lr: Any) -> None:
    assert lr.parse([f"--data-dir={_DATA}", "audit-flags"]) == (Path(_DATA), ["audit-flags"])


def test_parse_defaults_to_the_environment(lr: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAESTRO_DATA_DIR", _DATA)
    assert lr.parse(["cost-report"]) == (Path(_DATA), ["cost-report"])


def test_parse_defaults_to_the_live_data_dir(lr: Any) -> None:
    with pytest.raises(lr.Refused, match="/home/maestro/maestro/data does not exist"):
        lr.parse(["cost-report"])


@pytest.mark.parametrize(("argv", "message"), [
    (["--data-dir"], "needs a value"),
    (["--data-dir", _DATA], "no subcommand"),
    (["--data-dir", _DATA, "status"], "'status' is not a read-only report"),
    (["--data-dir", _DATA, "run", "goal"], "'run' is not a read-only report"),
    (["--data-dir", _DATA, "plan-eval", "--record"], "--record writes"),
    (["--data-dir", _DATA, "plan-eval", "--record=1"], "--record writes"),
    (["--data-dir", "/missing", "plan-eval"], "/missing does not exist"),
])
def test_parse_refuses(lr: Any, argv: list[str], message: str) -> None:
    with pytest.raises(lr.Refused, match=message):
        lr.parse(argv)


@pytest.mark.parametrize("flag", ["--rec", "--r", "--reco=1", "--recor"])
def test_parse_refuses_an_abbreviated_record_flag(lr: Any, flag: str) -> None:
    """argparse expands an unambiguous prefix, so ``--rec`` would mean ``--record``."""
    with pytest.raises(lr.Refused, match="writes to the ledgers"):
        lr.parse(["--data-dir", _DATA, "plan-eval", flag])


@pytest.mark.parametrize("argv", [
    ["plan-eval", "--cutoff", "reviewed_at", "--json"],
    ["plan-eval", "--", "--json"],
    ["plan-validity", "--since", "2026-09-01"],
])
def test_parse_admits_flags_that_are_not_record_prefixes(lr: Any, argv: list[str]) -> None:
    assert lr.parse(["--data-dir", _DATA, *argv]) == (Path(_DATA), argv)


def _fake_from_env(seen: dict[str, Any], **overrides: Any) -> Any:
    from maestro.config import Config

    def fake(*_args: object, **kwargs: object) -> Config:
        seen["kwargs"] = kwargs
        return dataclasses.replace(Config(), **overrides)

    return staticmethod(fake)


def test_run_pins_memory_dir_and_restores_state(
    lr: Any, monkeypatch: pytest.MonkeyPatch, mem_fs: dict[str, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    from maestro import cli
    from maestro.config import Config

    seen: dict[str, Any] = {}

    def fake_main() -> None:
        seen["argv"] = list(sys.argv)
        seen["config"] = Config.from_env()

    monkeypatch.setattr(Config, "from_env", _fake_from_env(seen))
    monkeypatch.setattr(cli, "main", fake_main)
    saved_argv = list(sys.argv)
    patched = Config.__dict__["from_env"]

    lr.run(Path(_DATA), ["plan-validity", "--json"])

    assert seen["argv"] == ["maestro", "plan-validity", "--json"]
    assert seen["config"].memory_dir == Path(_DATA)
    assert seen["config"].workspace == lr.REPO_ROOT
    assert seen["kwargs"] == {"env_file": lr.REPO_ROOT / ".env", "config_dir": lr.REPO_ROOT}
    assert Config.__dict__["from_env"] is patched
    assert sys.argv == saved_argv
    assert "sqlite_state_enabled=false" in capsys.readouterr().err


def test_run_restores_state_when_the_command_raises(
    lr: Any, monkeypatch: pytest.MonkeyPatch, mem_fs: dict[str, str],
) -> None:
    from maestro import cli
    from maestro.config import Config

    def boom() -> None:
        raise SystemExit(1)

    monkeypatch.setattr(Config, "from_env", _fake_from_env({}))
    monkeypatch.setattr(cli, "main", boom)
    before = Config.__dict__["from_env"]
    saved_argv = list(sys.argv)
    with pytest.raises(SystemExit):
        lr.run(Path(_DATA), ["audit-flags"])
    assert Config.__dict__["from_env"] is before
    assert sys.argv == saved_argv


def test_run_refuses_when_this_checkout_enables_sqlite(
    lr: Any, monkeypatch: pytest.MonkeyPatch, mem_fs: dict[str, str],
) -> None:
    from maestro import cli
    from maestro.config import Config

    ran: list[bool] = []
    monkeypatch.setattr(Config, "from_env", _fake_from_env({}, sqlite_state_enabled=True))
    monkeypatch.setattr(cli, "main", lambda: ran.append(True))
    with pytest.raises(lr.Refused, match="on in this checkout"):
        lr.run(Path(_DATA), ["audit-flags"])
    assert ran == []


def test_live_sqlite_flag_reads_base_then_overlay(
    lr: Any, monkeypatch: pytest.MonkeyPatch, mem_fs: dict[str, str],
) -> None:
    monkeypatch.setattr(Path, "is_file", lambda self: str(self) in mem_fs)
    monkeypatch.delenv("MAESTRO_ENV", raising=False)
    assert lr.live_sqlite_flag(Path(_DATA)) is False
    mem_fs["/fake/maestro.toml"] = "[paths]\nsqlite_state_enabled = false\n"
    mem_fs["/fake/maestro.production.toml"] = "[paths]\nsqlite_state_enabled = true\n"
    assert lr.live_sqlite_flag(Path(_DATA)) is True
    monkeypatch.setenv("MAESTRO_ENV", "development")
    assert lr.live_sqlite_flag(Path(_DATA)) is False


def test_check_refuses_the_live_sqlite_posture(
    lr: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lr, "live_sqlite_flag", lambda data: True)
    with pytest.raises(lr.Refused, match="on for /fake"):
        lr.check_jsonl_posture(Path(_DATA), False)


def test_check_refuses_an_existing_state_db(
    lr: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(lr, "live_sqlite_flag", lambda data: False)
    monkeypatch.setattr(Path, "exists", lambda self: str(self) == f"{_DATA}/state.db")
    with pytest.raises(lr.Refused, match=r"state\.db exists"):
        lr.check_jsonl_posture(Path(_DATA), False)


def test_main_returns_2_when_run_refuses(
    lr: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(data: Path, command: list[str]) -> None:
        raise lr.Refused("state.db exists")

    monkeypatch.setattr(lr, "run", refuse)
    assert lr.main(["--data-dir", _DATA, "audit-flags"]) == 2
    assert capsys.readouterr().err == "ledger_read: state.db exists\n"


def test_main_returns_2_on_refusal(lr: Any, capsys: pytest.CaptureFixture[str]) -> None:
    assert lr.main(["--data-dir", _DATA, "status"]) == 2
    assert capsys.readouterr().err.startswith("ledger_read: 'status' is not a read-only report")


def test_main_runs_an_admitted_command(lr: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[Path, list[str]]] = []
    monkeypatch.setattr(lr, "run", lambda data, command: calls.append((data, command)))
    monkeypatch.setattr(sys, "argv", ["ledger_read.py", "--data-dir", _DATA, "audit-flags"])
    assert lr.main() == 0
    assert calls == [(Path(_DATA), ["audit-flags"])]


_COMMANDS = Path(__file__).resolve().parent.parent / ".claude" / "commands"


@pytest.mark.parametrize("doc", ["wtf.md", "quality-gates.md"])
def test_skill_docs_name_only_admitted_subcommands(lr: Any, doc: str) -> None:
    """Every `ledger_read.py <subcommand>` a skill runs is one the runner admits."""
    import re

    text = (_COMMANDS / doc).read_text(encoding="utf-8")
    named = set(re.findall(r"scripts/ledger_read\.py (?:--data-dir <dir> )?([a-z][a-z-]*)", text))
    named.discard("subcommand")
    assert named
    assert named <= lr.READ_ONLY_COMMANDS


def test_wtf_composes_the_three_report_jsons() -> None:
    text = (_COMMANDS / "wtf.md").read_text(encoding="utf-8")
    for command in ("cost-report --json", "plan-validity --json", "audit-flags --json"):
        assert f"python3.14 scripts/ledger_read.py {command}" in text
