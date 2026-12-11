"""Tests for the merge-readiness check at task completion.

Covers ``contributions.check_merge_clean`` (the zero-side-effect
``git merge-tree`` probe) and its wiring into ``MaestroAgent.run`` —
the ``merge_clean`` task-history field. A cleanly-mergeable branch writes no
self-model state.
"""

from __future__ import annotations

import json
import subprocess
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.contributions import check_merge_clean
from tests.conftest import MockQueryResult

# ── check_merge_clean — return-path coverage ──────────────────────────


def test_clean_merge_returns_true() -> None:
    """exit 0 → clean merge → True."""
    completed = MagicMock(returncode=0)
    with patch(
        "maestro.contributions.subprocess.run", return_value=completed,
    ) as run:
        result = check_merge_clean("maestro/task/abc")
    assert result is True
    # The probe is the side-effect-free write-tree form against origin/main.
    args = run.call_args.args[0]
    assert args == [
        "git", "merge-tree", "--write-tree", "origin/main", "maestro/task/abc",
    ]


def test_conflict_returns_false() -> None:
    """exit 1 → merge conflicts → False."""
    completed = MagicMock(returncode=1)
    with patch(
        "maestro.contributions.subprocess.run", return_value=completed,
    ):
        result = check_merge_clean("maestro/task/abc")
    assert result is False


def test_timeout_returns_none() -> None:
    """TimeoutExpired → unknown → None."""
    with patch(
        "maestro.contributions.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="git", timeout=30),
    ):
        result = check_merge_clean("maestro/task/abc")
    assert result is None


def test_os_error_returns_none() -> None:
    """OSError (e.g. git missing) → unknown → None."""
    with patch(
        "maestro.contributions.subprocess.run",
        side_effect=OSError("no git"),
    ):
        result = check_merge_clean("maestro/task/abc")
    assert result is None


def test_unexpected_exit_returns_none() -> None:
    """Any other exit code (e.g. 128 — bad ref) → unknown → None."""
    completed = MagicMock(returncode=128)
    with patch(
        "maestro.contributions.subprocess.run", return_value=completed,
    ):
        result = check_merge_clean("maestro/task/abc", target="origin/dev")
    assert result is None


def test_probe_runs_in_configured_workspace() -> None:
    """🐛 #2640: the probe must scope git to the caller's workspace.

    Without a ``cwd`` argument, ``git merge-tree`` runs in the process's
    launch directory, not ``config.workspace``. When the two differ (a
    supported TOML configuration) the probe runs against the wrong dir /
    a non-repo → exit 128 → ``None`` → no branch is ever flagged clean
    and the whole promotion feature silently no-ops. The probe must
    accept a ``cwd`` and forward it to ``subprocess.run``.
    """
    completed = MagicMock(returncode=0)
    with patch(
        "maestro.contributions.subprocess.run", return_value=completed,
    ) as run:
        result = check_merge_clean("maestro/task/abc", cwd="/configured/workspace")
    assert result is True
    assert run.call_args.kwargs["cwd"] == "/configured/workspace"


def test_unicode_decode_error_returns_none() -> None:
    """💡 #2640: UnicodeDecodeError must be swallowed as unknown → None.

    ``subprocess.run(..., text=True)`` decodes git output with the locale
    encoding and can raise ``UnicodeDecodeError`` (a subclass of
    ``ValueError``, NOT ``OSError``) — e.g. a non-ASCII conflicting path,
    or any non-ASCII bytes under a POSIX/ASCII locale. The docstring
    promises the probe returns ``None`` for every failure mode and never
    lets an error escape; today this exception slips past
    ``except (TimeoutExpired, OSError)`` and propagates out of ``run()``,
    skipping the task record and crashing the iteration.
    """
    with patch(
        "maestro.contributions.subprocess.run",
        side_effect=UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid"),
    ):
        result = check_merge_clean("maestro/task/abc")
    assert result is None


# ── agent.run wiring ──────────────────────────────────────────────────


def _patch_queries():  # type: ignore[no-untyped-def]
    """Patch planner/executor/agent SDK calls for a one-step success run."""
    plan_response = json.dumps([{"description": "Step 1"}])
    plan = patch("maestro.planner.query", new_callable=AsyncMock)
    exec_ = patch("maestro.executor.query", new_callable=AsyncMock)
    agent_q = patch("maestro.agent.query", new_callable=AsyncMock)
    return plan_response, plan, exec_, agent_q


@pytest.mark.asyncio
async def test_merge_clean_field_in_task_history(make_agent) -> None:  # type: ignore[no-untyped-def]
    """A successful kept-branch run records the mocked merge_clean verdict."""
    agent = make_agent()
    agent._vcs.has_changes.return_value = True
    plan_response, plan, exec_, agent_q = _patch_queries()

    with plan as mock_plan, exec_ as mock_exec, agent_q, patch(
        "maestro.loop.task_delivery.check_merge_clean", return_value=True,
    ) as mock_check:
        mock_plan.return_value = MockQueryResult(response=plan_response)
        mock_exec.return_value = MockQueryResult(response="Step done")
        record = await agent.run("goal with branch")

    assert record.outcome == "success"
    assert record.branch is not None
    # Scoped to the configured workspace, not the process launch dir (#2640).
    mock_check.assert_called_once_with(
        record.branch, cwd=str(agent.config.workspace),
    )
    assert record.merge_clean is True
    # And the field round-trips through task_history.jsonl.
    persisted = agent.memory.get_task_record(record.task_id)
    assert persisted is not None
    assert persisted.merge_clean is True


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", [True, False, None])
async def test_merge_clean_verdict_writes_no_self_model(  # type: ignore[no-untyped-def]
    make_agent, verdict,
) -> None:
    """Any merge-clean verdict is stamped on the record and writes no self-model."""
    agent = make_agent()
    agent._vcs.has_changes.return_value = True
    # Materialise the self-model first so the missing-file seed inside
    # ``load_self_model`` cannot account for a ``save_self_model`` call.
    agent.consciousness.load_self_model()
    agent.consciousness.save_self_model = MagicMock()  # type: ignore[method-assign]
    agent.consciousness.mutate_self_model = MagicMock()  # type: ignore[method-assign]
    plan_response, plan, exec_, agent_q = _patch_queries()

    with plan as mock_plan, exec_ as mock_exec, agent_q, patch(
        "maestro.loop.task_delivery.check_merge_clean", return_value=verdict,
    ):
        mock_plan.return_value = MockQueryResult(response=plan_response)
        mock_exec.return_value = MockQueryResult(response="Step done")
        record = await agent.run("goal with branch")

    assert record.merge_clean is verdict
    agent.consciousness.mutate_self_model.assert_not_called()
    agent.consciousness.save_self_model.assert_not_called()
