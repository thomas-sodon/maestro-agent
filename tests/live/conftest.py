"""Live-suite fixtures: same-name fence overrides plus isolation (proposal 160).

Agents never run this suite; ``scripts/live-check.sh`` is a human act. The
default ``addopts`` deselects it by marker; the runtime opt-in below is the
second fence. Everything here instantiates only for an item under this dir.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from collections.abc import Iterator, Mapping
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from dotenv import dotenv_values

from maestro import cli
from maestro.config import Config
from maestro.cost_tracking import JsonlCostSampleStore
from tests._live_state_fence import extend_fence_roots, installed_fence, parse_extra_roots
from tests.live import policy
from tests.live.budget import BudgetedCostSampleStore
from tests.live.harness import CONFIG_DIR, build_fixture_repo, build_live_agent, build_live_config
from tests.live.scenario_pack import load_scenarios

_LIVE_DIR = Path(__file__).resolve().parent
_LIVE_TIMEOUT_SECONDS = 900

# Captured at import, before any function fixture runs ``_fake_auth``.
_CREDENTIAL = policy.capture_credential(
    os.environ, lambda: dotenv_values(CONFIG_DIR / ".env"),
)


def _in_live_dir(item: pytest.Item) -> bool:
    return Path(str(item.path)).resolve().is_relative_to(_LIVE_DIR)


def item_timeout_seconds(k: int, env: Mapping[str, str]) -> int:
    """900 s per attempt, times 2 for one transient retry per sample, times 2 for
    the one k-batch re-run, times the effective k."""
    k_eff = int(env.get("MAESTRO_LIVE_K") or k)
    return _LIVE_TIMEOUT_SECONDS * 2 * 2 * max(k_eff, 1)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if _in_live_dir(item):
            callspec = getattr(item, "callspec", None)
            scenario = callspec.params.get("scenario") if callspec is not None else None
            k = int(getattr(scenario, "k", 1))
            item.add_marker(pytest.mark.live)
            item.add_marker(pytest.mark.timeout(
                item_timeout_seconds(k, os.environ), method="signal",
            ))


@dataclass
class LiveSession:
    config: Config
    store: BudgetedCostSampleStore
    report_dir: Path
    connects: int = 0
    # Stamped by ``make_agent`` after ``_fake_auth`` restored the captured
    # credential, so it names the credential the run actually used.
    billing: str | None = None
    scenarios: dict[str, Any] = field(default_factory=dict)


_SESSION: list[LiveSession] = []


def pytest_runtest_setup(item: pytest.Item) -> None:
    if not _in_live_dir(item):
        return
    verdict = policy.opt_in_verdict(os.environ, _CREDENTIAL)
    if verdict is policy.LiveOptIn.SKIP_NOT_OPTED:
        pytest.skip("live suite: set MAESTRO_LIVE_LLM=1 (human-run only)")
    if verdict is not policy.LiveOptIn.RUN:
        pytest.exit(f"live suite refused: {verdict.value}", returncode=pytest.ExitCode.USAGE_ERROR)
    # Only the session-wide cap gates setup; a test's own ``live_cost``
    # ceiling bounds its own spend, enforced per sample by the test. A budget
    # stop fails (never skips) and is recorded, so the run cannot exit 0 with
    # an incomplete report.
    if _SESSION and _SESSION[0].store.exhausted(policy.budget_usd(os.environ)):
        session = _SESSION[0]
        name = getattr(item, "callspec", None)
        key = name.id if name is not None else item.name
        session.scenarios[key] = policy.budget_stop_record(
            name.params if name is not None else {})
        pytest.fail(
            f"live suite: session budget ${policy.budget_usd(os.environ):.2f} exhausted before {key}",
            pytrace=False,
        )


def _snapshot(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {"exists": False, "size": 0, "sha256": None}
    body = path.read_text(encoding="utf-8").encode("utf-8")
    return {"exists": True, "size": len(body), "sha256": hashlib.sha256(body).hexdigest()}


def _sample_key(row: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("timestamp"), row.get("caller"),
        row.get("input_tokens"), row.get("output_tokens"),
    )


def _production_cost_verdict(
    path: Path, before: Mapping[str, Any], store: BudgetedCostSampleStore,
) -> dict[str, Any]:
    """Whether a row this run wrote reached production ``cost_samples.jsonl``.

    The in-process path is already refused by the extended fence, so a change
    here may be the production loop on the same host appending its own rows.
    Only rows that are new since the snapshot are inspected (the appended tail
    when the old content is a byte prefix, else the whole file after a
    rewrite), and only a row matching one of this run's samples fails.
    """
    if not path.exists():
        # A file deleted since the snapshot carries none of this run's rows:
        # that is a foreign change, not a leak.
        return {"production_cost_unchanged": True, "leaked_rows": 0,
                "foreign_change": bool(before["exists"])}
    body = path.read_text(encoding="utf-8").encode("utf-8")
    prefix = body[: before["size"]]
    appended = (
        before["exists"] and hashlib.sha256(prefix).hexdigest() == before["sha256"]
    ) or not before["exists"]
    fresh = body[before["size"]:] if appended else body
    ours = {_sample_key(asdict(s)) for s in store.samples}
    leaked = 0
    for line in fresh.decode("utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and _sample_key(row) in ours:
            leaked += 1
    return {
        "production_cost_unchanged": leaked == 0,
        "leaked_rows": leaked,
        "foreign_change": hashlib.sha256(body).hexdigest() != before["sha256"],
    }


@pytest.fixture(autouse=True)
def _block_real_sdk_transport() -> Iterator[None]:
    """Override: the real transport is the point; connects are counted instead."""
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    original = SubprocessCLITransport.connect

    async def _counting(self: Any) -> None:
        if _SESSION:
            _SESSION[0].connects += 1
        await original(self)

    mp = pytest.MonkeyPatch()
    mp.setattr(SubprocessCLITransport, "connect", _counting)
    yield
    mp.undo()


@pytest.fixture(autouse=True)
def _fake_auth(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Override: restore the captured credential and strip every other reach."""
    for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in _CREDENTIAL.items():
        monkeypatch.setenv(name, value)
    for name in list(os.environ):
        if name.startswith(("TELEGRAM_", "MAESTRO_EMAIL_")) or name in {
            "GITHUB_TOKEN", "GH_TOKEN", "MAESTRO_DASHBOARD_TOKEN",
        }:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    config_dir = tmp_path / "claude-config"
    config_dir.mkdir()
    assert config_dir.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config_dir))


@pytest.fixture(autouse=True)
def _measure_fd_leak() -> Iterator[None]:
    """Override: a real CLI subprocess legitimately holds descriptors."""
    yield


def selected_ids(env: Mapping[str, str]) -> list[str] | None:
    """The sorted scenario ids a ``MAESTRO_LIVE_ONLY`` run loaded, else ``None``."""
    only = env.get("MAESTRO_LIVE_ONLY")
    if not only or not only.strip():
        return None
    return sorted(s.id for s in load_scenarios(env.get("MAESTRO_LIVE_TIER", "all"), only=only))


def _write_report(session: LiveSession, production: Mapping[str, Any]) -> Path:
    report: dict[str, Any] = {
        "git_sha": os.environ.get("MAESTRO_LIVE_GIT_SHA", ""),
        "config_fingerprint": policy.config_fingerprint(session.config),
        "model": session.config.sdk_model,
        "cli_version": os.environ.get("MAESTRO_LIVE_CLI_VERSION", ""),
        "billing": session.billing,
        "tokens": dict(session.store.tokens),
        "usd": session.store.spent_usd,
        "connects": session.connects,
        "scenarios": session.scenarios,
        "git_dirty": os.environ.get("MAESTRO_LIVE_GIT_DIRTY", ""),
        "production_cost": dict(production),
        "selected": selected_ids(os.environ),
    }
    report["report_sha256"] = policy.report_sha256(report)
    session.report_dir.mkdir(parents=True, exist_ok=True)
    path = session.report_dir / "report.json"
    body = json.dumps(report, sort_keys=True, indent=2, default=str)
    path.write_text(body + "\n", encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    (session.report_dir / "report.json.sha256").write_text(
        f"{digest}  report.json\n", encoding="utf-8",
    )
    return path


def _copy_sidecars(sdk_log_dir: Path, dest: Path) -> None:
    """Keep the sidecars with the report; pytest rotates the tmp basetemp."""
    if sdk_log_dir.is_dir():
        shutil.copytree(sdk_log_dir, dest, dirs_exist_ok=True)


@pytest.fixture(scope="session")
def live_session(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveSession]:
    production = os.environ.get("MAESTRO_LIVE_PRODUCTION_DATA", "")
    if not production:
        pytest.exit(
            "live suite refused: MAESTRO_LIVE_PRODUCTION_DATA is unset",
            returncode=pytest.ExitCode.USAGE_ERROR,
        )
    fence = installed_fence()
    assert fence is not None, "live-state fence is not installed"
    extend_fence_roots(
        fence, (*parse_extra_roots(os.environ.get("MAESTRO_LIVE_EXTRA_FENCE_ROOTS")), production),
    )
    cost_file = Path(production) / "cost_samples.jsonl"
    before = _snapshot(cost_file)
    root = tmp_path_factory.mktemp("live")
    memory_dir = root / "memory"
    memory_dir.mkdir()
    workspace = build_fixture_repo(root / "fixture")
    config = build_live_config(memory_dir, workspace)
    store = BudgetedCostSampleStore(JsonlCostSampleStore(memory_dir / "cost_samples.jsonl"))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    report_dir = Path(
        os.environ.get("MAESTRO_LIVE_REPORT_DIR") or CONFIG_DIR / "artifacts" / "live" / stamp,
    )
    session = LiveSession(config=config, store=store, report_dir=report_dir)
    _SESSION.append(session)
    try:
        yield session
    finally:
        _SESSION.clear()
        _copy_sidecars(config.sdk_log_dir, report_dir / "sdk")
        verdict = _production_cost_verdict(cost_file, before, store)
        _write_report(session, verdict)
        if not verdict["production_cost_unchanged"]:
            pytest.fail(
                f"live suite: {verdict['leaked_rows']} live-run row(s) reached production "
                "cost_samples.jsonl", pytrace=False,
            )


@pytest.fixture
def make_agent(live_session: LiveSession) -> Any:
    """``(agent, code_host, vcs, notifier)`` over the live session's tmp state.

    ``configure_sdk_runtime`` runs per test because ``_own_sdk_runtime``
    restores the SDK globals around every test.
    """
    cli.configure_sdk_runtime(live_session.config, cost_backend=live_session.store)
    live_session.billing = Config.detect_billing_auth()
    return build_live_agent(live_session.config)
