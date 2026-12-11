"""Guards for the quality-pipeline split out of ``maestro/evolution.py`` (proposal 147)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution_quality
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine, QualityGateResult
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.vcs import evolution_branch


def test_run_quality_gates_is_bound_to_the_module_function() -> None:
    # Bound by assignment (not a forwarding def), so the engine attribute *is*
    # the module function and an instance call passes the engine as ``engine``.
    assert EvolutionEngine.run_quality_gates is evolution_quality.run_quality_gates


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("name", "args", "kwargs"),
    [
        ("converge_to_green", ("plan", "session"), {"ceiling": 3, "base_hash": "abc"}),
        ("self_review", ("plan", "abc", "session"), {}),
        (
            "auto_fix",
            ("plan", "review", "session"),
            {
                "round_n": 1, "max_rounds": 2, "long_context": True,
                "bypass_warning_throttle": True, "attribution": None,
            },
        ),
    ],
)
async def test_async_delegators_forward_to_module(
    name: str, args: tuple[Any, ...], kwargs: dict[str, Any],
) -> None:
    engine = MagicMock(spec=EvolutionEngine)
    with patch.object(evolution_quality, name, new_callable=AsyncMock) as spy:
        await getattr(EvolutionEngine, name)(engine, *args, **kwargs)
    spy.assert_awaited_once_with(engine, *args, **kwargs)


def test_find_uncalled_symbols_delegates_to_module() -> None:
    engine = MagicMock(spec=EvolutionEngine)
    with patch.object(evolution_quality, "_find_uncalled_symbols", return_value=["x"]) as spy:
        assert EvolutionEngine._find_uncalled_symbols(engine, "diff") == ["x"]
    spy.assert_called_once_with(engine, "diff")


def test_static_progress_delegators_stay_callable_on_the_class() -> None:
    review = QualityGateResult(
        passed=False, ruff_ok=False, mypy_ok=True, tests_ok=True, raw_output="ruff failed",
    )
    assert EvolutionEngine._progress_signals(review) == evolution_quality._progress_signals(review)
    assert EvolutionEngine._progress_counts(review) == evolution_quality._progress_counts(review)


# ---------------------------------------------------------------------------
# Self-committed fix counts as progress (not a stuck no-change)
# ---------------------------------------------------------------------------

_FAKE_DIR = Path("/fake/evoquality")
_PLAN_ID = "abc123"
_BRANCH = evolution_branch(_PLAN_ID)


def _make_engine(mem_fs: dict[str, str], vcs: MagicMock) -> EvolutionEngine:
    return EvolutionEngine(
        Memory(_FAKE_DIR),
        Consciousness(_FAKE_DIR),
        Journal(_FAKE_DIR),
        NullNotifier(),
        issues=IssueTracker(github_repo=None),
        github_repo="owner/repo",
        config=Config(self_review_max_rounds=0),
        vcs=vcs,
        code_host=MagicMock(),
    )


def _plan() -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=_PLAN_ID,
        title="Test evolution",
        category="capability",
        rationale="For testing",
        proposed_changes=["Change X"],
        files_affected=["maestro/agent.py"],
        expected_impact="Improvement",
        priority="capability",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )


def _red_review() -> QualityGateResult:
    return QualityGateResult(
        passed=False, ruff_ok=False, mypy_ok=True, tests_ok=True,
        raw_output="ruff failed",
    )


def _green_review() -> QualityGateResult:
    return QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )


async def _run_auto_fix_query(
    engine: EvolutionEngine,
) -> bool:
    # ``origin/main...HEAD`` diff is read via subprocess; stub it so no real
    # git runs, and stub the single-use effort override + the SDK call so the
    # function reaches its tree/HEAD progress check without touching externals.
    completed = subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")
    with (
        patch.object(evolution_quality.subprocess, "run", return_value=completed),
        patch.object(evolution_quality, "_note_session_effort_override"),
        patch.object(evolution_quality, "query_on_session", new=AsyncMock()),
    ):
        return await evolution_quality._run_auto_fix_query(
            engine, _plan(), _red_review(), session=object(),
            round_n=1, max_rounds=3,
        )


@pytest.mark.asyncio
async def test_auto_fix_self_commit_counts_as_progress(
    mem_fs: dict[str, str],
) -> None:
    # Criterion 1: the fix agent self-committed its work — the tree is clean
    # but HEAD advanced on the plan's own evolve branch. That must read as
    # progress, not a stuck no-change.
    vcs = MagicMock()
    vcs.has_changes.return_value = False
    vcs.get_head_hash.side_effect = ["old000", "new111"]
    vcs.get_current_branch.return_value = _BRANCH
    vcs.is_ancestor.return_value = True
    engine = _make_engine(mem_fs, vcs)
    assert await _run_auto_fix_query(engine) is True
    vcs.is_ancestor.assert_called_once_with("old000", "new111")


@pytest.mark.asyncio
async def test_auto_fix_clean_self_commit_not_amended(
    mem_fs: dict[str, str],
) -> None:
    # Criterion 2: a clean tree after a self-commit is accepted as-is —
    # ``auto_fix`` must not stage/amend an empty change set.
    vcs = MagicMock()
    vcs.has_changes.return_value = False
    engine = _make_engine(mem_fs, vcs)
    with patch.object(
        engine, "_run_auto_fix_query", new=AsyncMock(return_value=True),
    ):
        assert await engine.auto_fix(
            _plan(), _red_review(), object(), round_n=1, max_rounds=3,
        ) is True
    vcs.stage_all.assert_not_called()
    vcs.amend_commit.assert_not_called()


@pytest.mark.asyncio
async def test_auto_fix_dirty_tree_is_amended(
    mem_fs: dict[str, str],
) -> None:
    # The dirty-tree arm is unchanged: a working-tree edit is staged + amended.
    vcs = MagicMock()
    vcs.has_changes.return_value = True
    engine = _make_engine(mem_fs, vcs)
    with patch.object(
        engine, "_run_auto_fix_query", new=AsyncMock(return_value=True),
    ):
        assert await engine.auto_fix(
            _plan(), _red_review(), object(), round_n=1, max_rounds=3,
        ) is True
    vcs.stage_all.assert_called_once_with()
    vcs.amend_commit.assert_called_once_with()


@pytest.mark.asyncio
async def test_converge_continues_after_self_commit(
    mem_fs: dict[str, str],
) -> None:
    # Criterion 3: a fix agent that self-commits a partial fix lets
    # ``converge_to_green`` continue past round 0 (here to a green terminal)
    # rather than return stuck at ``rounds_used=0``.
    vcs = MagicMock()
    vcs.has_changes.return_value = False
    engine = _make_engine(mem_fs, vcs)
    engine.run_quality_gates = MagicMock(  # type: ignore[method-assign]
        side_effect=[_red_review(), _green_review()],
    )
    with patch.object(
        engine, "_run_auto_fix_query", new=AsyncMock(return_value=True),
    ):
        result = await engine.converge_to_green(
            _plan(), None, ceiling=3, base_hash=None,
        )
    assert result.outcome == "green"
    assert result.rounds_used == 1


@pytest.mark.asyncio
async def test_auto_fix_no_change_still_stuck(
    mem_fs: dict[str, str],
) -> None:
    # Criterion 4: no tree change and no HEAD change — ``_run_auto_fix_query``
    # returns False and ``converge_to_green`` returns stuck at round 0.
    vcs = MagicMock()
    vcs.has_changes.return_value = False
    vcs.get_head_hash.return_value = "old000"
    vcs.get_current_branch.return_value = _BRANCH
    engine = _make_engine(mem_fs, vcs)
    assert await _run_auto_fix_query(engine) is False

    engine.run_quality_gates = MagicMock(  # type: ignore[method-assign]
        return_value=_red_review(),
    )
    with patch.object(
        engine, "_run_auto_fix_query", new=AsyncMock(return_value=False),
    ):
        result = await engine.converge_to_green(
            _plan(), None, ceiling=3, base_hash=None,
        )
    assert result.outcome == "stuck"
    assert result.rounds_used == 0


@pytest.mark.asyncio
async def test_auto_fix_backward_or_off_branch_not_progress(
    mem_fs: dict[str, str],
) -> None:
    # Criterion 5: a HEAD that moved backwards (non-ancestor) or lands off the
    # plan's evolve branch — a reset or ``git checkout main`` the action gate
    # permits — is not progress. Both read False and converge ends stuck.
    backward = MagicMock()
    backward.has_changes.return_value = False
    backward.get_head_hash.side_effect = ["old000", "reset999"]
    backward.get_current_branch.return_value = _BRANCH
    backward.is_ancestor.return_value = False
    assert await _run_auto_fix_query(_make_engine(mem_fs, backward)) is False

    off_branch = MagicMock()
    off_branch.has_changes.return_value = False
    off_branch.get_head_hash.return_value = "old000"
    off_branch.get_current_branch.return_value = "main"
    assert await _run_auto_fix_query(_make_engine(mem_fs, off_branch)) is False
    # A branch switch short-circuits before any ancestry read.
    off_branch.is_ancestor.assert_not_called()

    vcs = MagicMock()
    vcs.has_changes.return_value = False
    engine = _make_engine(mem_fs, vcs)
    engine.run_quality_gates = MagicMock(  # type: ignore[method-assign]
        return_value=_red_review(),
    )
    with patch.object(
        engine, "_run_auto_fix_query", new=AsyncMock(return_value=False),
    ):
        result = await engine.converge_to_green(
            _plan(), None, ceiling=3, base_hash=None,
        )
    assert result.outcome == "stuck"
    assert result.rounds_used == 0
