"""Fixture repo, production-posture config and agent wiring for the live suite."""

from __future__ import annotations

import subprocess
import tarfile
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

from maestro import config_settings, model_profiles
from maestro.agent import MaestroAgent
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.contributions import ContributionTracker
from maestro.evolution import EvolutionEngine
from maestro.executor import Executor
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import Memory
from maestro.messaging import MessageStore
from maestro.planner import Planner
from tests.component.mock_vcs import MockCodeHost
from tests.live.fakes import FullMockVCS, RecordingNotifier

CONFIG_DIR = Path(__file__).resolve().parent.parent.parent
_GIT_ENV_ARGS = ("-c", "user.email=live@example.invalid", "-c", "user.name=live")


def build_fixture_repo(tmp: Path) -> Path:
    """``git archive HEAD`` of the checkout, extracted and re-initialised under *tmp*.

    Every git call runs with ``cwd`` under *tmp*, inside the ``/tmp``
    allowance of ``_block_external_commands``.
    """
    tmp.mkdir(parents=True, exist_ok=True)
    archive = tmp / "head.tar"
    subprocess.run(
        ["git", f"--git-dir={CONFIG_DIR / '.git'}", "archive", "-o", str(archive), "HEAD"],
        cwd=str(tmp), check=True,
    )
    repo = tmp / "repo"
    repo.mkdir()
    with tarfile.open(archive) as tar:
        tar.extractall(repo, filter="data")
    archive.unlink()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=str(repo), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    subprocess.run(
        ["git", *_GIT_ENV_ARGS, "commit", "-q", "-m", "live fixture"],
        cwd=str(repo), check=True,
    )
    return repo


def run_git(cwd: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", *_GIT_ENV_ARGS, *args], cwd=str(cwd), check=True,
        capture_output=True, text=True,
    )
    return out.stdout.strip()


def _fetch_into(src: Path, repo: Path, ref: str) -> str:
    """``git init`` *repo* and fetch *src*'s HEAD into *ref*: no remote is configured."""
    repo.mkdir(parents=True, exist_ok=True)
    run_git(repo, "init", "-q", "-b", "main")
    run_git(repo, "fetch", "-q", "--no-tags", str(src), f"HEAD:{ref}")
    run_git(repo, "checkout", "-q", "-B", "main", ref)
    head = run_git(repo, "rev-parse", "HEAD")
    fetched = run_git(repo, "rev-parse", ref)
    if head != fetched:
        raise RuntimeError(f"history repo: HEAD {head} is not the fetched {ref} {fetched}")
    return head


def build_history_repo(tmp: Path) -> Path:
    """A full-history local fetch of the checkout's HEAD, as ``origin/main``.

    The mint lenses read ``git log -S`` on ``origin/main`` after a gap's
    ``episode_since``, so they need real history; a fresh ``git init`` filled by
    a local-path fetch keeps every remote unset, so nothing can push.
    """
    repo = tmp / "history"
    _fetch_into(CONFIG_DIR, repo, "refs/remotes/origin/main")
    return repo


def clone_fixture_repo(src: Path, dest: Path) -> Path:
    """A remote-free copy of *src*'s HEAD at *dest*, for one refresh sample."""
    _fetch_into(src, dest, "refs/heads/live-base")
    return dest


def build_live_config(memory_dir: Path, workspace: Path) -> Config:
    """The shipped production posture, redirected to tmp state and stripped of reach.

    ``sdk_log_dir`` derives from *memory_dir*, so transcripts land in tmp too;
    the ``live_session`` teardown copies them to ``<report dir>/sdk``.
    """
    base = config_settings.build_config_authoritative(CONFIG_DIR, "production")
    config = replace(
        base,
        memory_dir=memory_dir,
        workspace=workspace,
        github_repo="test-owner/test-repo",
        # Blank every env-sourced secret: the live run reaches none of them,
        # and the config is fingerprinted into the report.
        telegram_bot_token="",
        telegram_chat_id="",
        dashboard_token=None,
        email_address=None,
        email_password=None,
        context7_mcp_enabled=False,
        serena_mcp_enabled=False,
        enable_session_reuse=False,
    )
    assert config.sdk_model == model_profiles.DEFAULT_MODEL, config.sdk_model
    return config


def build_live_agent(
    config: Config,
) -> tuple[MaestroAgent, MockCodeHost, FullMockVCS, RecordingNotifier]:
    """Mirror the component ``make_agent`` wiring; never ``cli._build_agent``."""
    code_host = MockCodeHost()
    vcs = FullMockVCS(workspace=config.workspace)
    notifier = RecordingNotifier()
    memory = Memory(config.memory_dir)
    consciousness = Consciousness(config.memory_dir)
    journal = Journal(config.memory_dir)
    issues = IssueTracker(github_repo="test-owner/test-repo", code_host=code_host)
    evolution = EvolutionEngine(
        memory, consciousness, journal, notifier,
        issues=issues, github_repo="test-owner/test-repo",
        config=config, vcs=vcs, code_host=code_host,
    )
    contributions = ContributionTracker(config.workspace, config.memory_dir, vcs=vcs)
    agent = MaestroAgent(
        config=config, consciousness=consciousness, journal=journal,
        memory=memory, executor=Executor(), planner=Planner(),
        evolution=evolution, notifier=notifier, contributions=contributions,
        message_store=MessageStore(config.memory_dir),
        # The same recording VCS, so a push from ``run()`` lands in
        # ``vcs.pushes``; without it the agent builds its own real VCS.
        vcs=vcs,
    )
    agent._probe_rate_limit = AsyncMock()  # type: ignore[method-assign]
    return agent, code_host, vcs, notifier
