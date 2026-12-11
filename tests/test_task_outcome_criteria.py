"""Step-derived task outcome, API-error outcome guard and task-phase outcome
recording (``maestro/loop/task_outcome.py``); split out of
``tests/test_agent_lifecycle.py``.
"""

from __future__ import annotations

import json
from typing import get_args
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.loop_state import PendingPRRequest
from maestro.memory import TaskRecord
from maestro.types import TaskOutcome
from tests.conftest import MockQueryResult
from tests.test_loop_state_helpers import save_loop_state

# ──────────────────────────────────────────────────────────────────────
# API-error outcome guard tests
# ──────────────────────────────────────────────────────────────────────


class TestApiErrorOutcomeGuard:
    """Tests for _is_api_error_finding() and its wiring in the outcome path."""

    def test_api_error_500_forces_failure(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "API Error: 500 Internal server error. This is a server-side issue..."
        assert _is_api_error_finding(finding) is True

    def test_error_prefix_forces_failure(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "Error: connection reset by peer"
        assert _is_api_error_finding(finding) is True

    def test_successful_output_not_flagged(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "Successfully refactored module X with 3 files changed"
        assert _is_api_error_finding(finding) is False

    def test_midtext_mention_not_flagged(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "Analysis found that API Error: 500 occurs in production logs when..."
        assert _is_api_error_finding(finding) is False

    def test_http_error_prefix(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "HTTPError: 503 Service Unavailable"
        assert _is_api_error_finding(finding) is True

    def test_connection_error_prefix(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "ConnectionError: failed to establish connection to host"
        assert _is_api_error_finding(finding) is True

    def test_timeout_error_prefix(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "TimeoutError: read timed out after 30s"
        assert _is_api_error_finding(finding) is True

    def test_whitespace_stripped_before_check(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "  \n  API Error: 429 Rate limited"
        assert _is_api_error_finding(finding) is True

    def test_empty_string_not_flagged(self) -> None:
        from maestro.loop.task_outcome import _is_api_error_finding

        assert _is_api_error_finding("") is False

    def test_multiline_error_prefix_not_flagged(self) -> None:
        """Multi-line step output starting with 'Error:' is legitimate
        narrative analysis — the bare prefix must not force a downgrade."""
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = (
            "Error: file not found while parsing config — adding default "
            "and continuing.\n"
            "Then proceeded to validate the remaining inputs and "
            "successfully completed the step."
        )
        assert _is_api_error_finding(finding) is False

    def test_long_singleline_error_prefix_not_flagged(self) -> None:
        """A long single-line output that begins with 'Error:' but is
        clearly narrative (above the length cap) is not an error
        silhouette and must not force a downgrade."""
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "Error: " + "x " * 200
        assert _is_api_error_finding(finding) is False

    def test_short_singleline_error_prefix_still_flagged(self) -> None:
        """A short, single-line output starting with 'Error:' remains
        the canonical error silhouette and is still flagged."""
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "Error: stale lock detected"
        assert _is_api_error_finding(finding) is True

    def test_specific_prefixes_still_flagged_when_multiline(self) -> None:
        """The narrow transport-shaped prefixes (API Error:, HTTPError: …)
        remain unconditional — multi-line content does not relax them."""
        from maestro.loop.task_outcome import _is_api_error_finding

        finding = "API Error: 500 Internal server error\nRetry suggested."
        assert _is_api_error_finding(finding) is True


@pytest.mark.asyncio
async def test_api_error_in_step_output_forces_failure(make_agent):  # type: ignore[no-untyped-def]
    """Integration: when a 'successful' step's output starts with an
    API/transport error prefix, the run-level outcome is forced to
    'failure', overriding the step-derived verdict.

    Exercises the wiring at agent.py:_API_ERROR_PREFIXES guard path
    (the warning-log + outcome assignment + break block)."""
    agent = make_agent()
    agent.config.enable_session_reuse = False  # explicit pin: prod default True; see make_agent fixture

    plan_response = json.dumps([{"description": "Step 1"}])
    error_output = "API Error: 500 Internal server error"

    with patch("maestro.planner.query", new_callable=AsyncMock) as mock_plan, \
         patch("maestro.executor.query", new_callable=AsyncMock) as mock_exec, \
         patch("maestro.agent.query", new_callable=AsyncMock) as mock_q, \
         patch(
             "maestro.agent.query_on_session", new_callable=AsyncMock,
         ) as mock_qs:
        mock_plan.return_value = MockQueryResult(response=plan_response)
        mock_exec.return_value = MockQueryResult(response=error_output)
        mock_q.return_value = MockQueryResult(response="Key findings here")
        mock_qs.return_value = MockQueryResult(response="Key findings here")

        record = await agent.run("Test goal")

    # Even though step succeeded (step-based outcome = success), the API
    # error prefix in the output forces the outcome to failure.
    assert record.outcome == "failure"


# ──────────────────────────────────────────────────────────────────────
# Remediation repetition gate — outcome recording in _run_task_phase
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_task_phase_records_noop_outcome(
    make_agent, mem_fs,
):  # type: ignore[no-untyped-def]
    """When a PR remediation task completes with a no-op summary, the
    tracker records it so future re-routes are gated."""
    agent = make_agent()

    # Plant a PR remediation request
    model = agent.loop_state.load()
    model.pending_pr_requests = [
        PendingPRRequest(
            directive="Remediate PR #42: Fix lint",
            pr_branch="feat/branch",
        ),
    ]
    save_loop_state(agent.loop_state, model)

    # Mock run() to return a TaskRecord with a no-op summary
    noop_record = TaskRecord(
        task_id="abc123",
        goal="Remediate PR #42: Fix lint",
        plan=[],
        outcome="success",
        result_summary="Quality gates already pass on this branch",
        errors="",
        duration_secs=10.0,
        timestamp="2025-01-01T00:00:00Z",
        source="external",
    )
    # The escalation that fires once the gate trips makes its own VCS/notify
    # calls — neutralise it so this test stays focused on tracker recording.
    agent._escalate_stuck_pr = AsyncMock()  # type: ignore[method-assign]
    with patch.object(agent, "run", AsyncMock(return_value=noop_record)):
        await agent._run_task_phase()

    # Verify the tracker recorded a no-op
    assert agent.remediation_tracker.should_reroute(42) is True  # 1 noop, threshold 2

    # Record a second no-op by running again
    model = agent.loop_state.load()
    model.pending_pr_requests = [
        PendingPRRequest(
            directive="Remediate PR #42: Fix lint again",
            pr_branch="feat/branch",
        ),
    ]
    save_loop_state(agent.loop_state, model)
    with patch.object(agent, "run", AsyncMock(return_value=noop_record)):
        await agent._run_task_phase()

    # Now the gate should block, and the stuck PR is escalated. No items
    # context this lap → ``items_remaining=None`` (git merge-block CTA) (#2744).
    assert agent.remediation_tracker.should_reroute(42) is False
    agent._escalate_stuck_pr.assert_awaited_once_with(
        42, "feat/branch", items_remaining=None,
    )


@pytest.mark.asyncio
async def test_run_task_phase_records_productive_outcome(
    make_agent, mem_fs,
):  # type: ignore[no-untyped-def]
    """A productive remediation does not block future re-routes."""
    agent = make_agent()

    model = agent.loop_state.load()
    model.pending_pr_requests = [
        PendingPRRequest(
            directive="Remediate PR #99: Fix mypy",
            pr_branch="feat/branch",
        ),
    ]
    save_loop_state(agent.loop_state, model)

    productive_record = TaskRecord(
        task_id="def456",
        goal="Remediate PR #99: Fix mypy",
        plan=[],
        outcome="success",
        result_summary="Fixed 3 mypy errors in agent.py",
        errors="",
        duration_secs=15.0,
        timestamp="2025-01-01T00:00:00Z",
        source="external",
    )
    # The pre-execution merge-block and stand-down gates are exercised
    # separately; neutralise them so their head-resolution does not consume the
    # ``rev_parse`` side_effect sized for the post-run HEAD-advance check.
    agent._gate_pr_remediation_merge_block = (  # type: ignore[method-assign]
        AsyncMock(return_value=False)
    )
    agent._gate_pr_remediation_stood_down = (  # type: ignore[method-assign]
        AsyncMock(return_value=False)
    )
    # Three ``rev_parse`` consumers in order: the owned-relap divert's head
    # resolution (#2864; discarded here — an empty history diverts nothing), then
    # the post-run HEAD-advance check's before/after pair. The branch HEAD
    # advances between the latter two — a real commit was made — so the outcome
    # is a non-no-op even before the free-text classifier sees the summary.
    agent._vcs.rev_parse = MagicMock(
        side_effect=["origin-head", "before", "after"],
    )
    with patch.object(agent, "run", AsyncMock(return_value=productive_record)):
        await agent._run_task_phase()

    # Productive outcome should not block
    assert agent.remediation_tracker.should_reroute(99) is True
    assert agent.remediation_tracker._data["99"] == [False]


@pytest.mark.asyncio
async def test_run_task_phase_non_pr_task_no_tracking(
    make_agent, mem_fs,
):  # type: ignore[no-untyped-def]
    """Non-PR tasks (from queue) do not record remediation outcomes."""
    agent = make_agent()

    # Plant a normal queued task (not a PR remediation)
    from maestro.task_queue import QueuedTask
    agent.task_queue.save([QueuedTask(goal="Refactor planner module")])

    normal_record = TaskRecord(
        task_id="ghi789",
        goal="Refactor planner module",
        plan=[],
        outcome="success",
        result_summary="Refactored successfully",
        errors="",
        duration_secs=20.0,
        timestamp="2025-01-01T00:00:00Z",
        source="self_directed",
    )
    with patch.object(agent, "run", AsyncMock(return_value=normal_record)):
        await agent._run_task_phase()

    # No remediation tracking should happen — tracker stays empty
    assert agent.remediation_tracker._data == {}


# ──────────────────────────────────────────────────────────────────────
# Outcome prediction tracker — _run_task_phase wiring
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_task_phase_records_prediction(
    make_agent, mem_fs,
):  # type: ignore[no-untyped-def]
    """_run_task_phase records a prediction for queued tasks."""
    agent = make_agent()

    from maestro.task_queue import QueuedTask
    agent.task_queue.save([QueuedTask(goal="Measure audit rate")])

    record = TaskRecord(
        task_id="pred_001",
        goal="Measure audit rate",
        plan=[],
        outcome="success",
        result_summary="Measured successfully",
        errors="",
        duration_secs=10.0,
        timestamp="2025-01-01T00:00:00Z",
        source="self_directed",
    )
    with patch.object(agent, "run", AsyncMock(return_value=record)):
        await agent._run_task_phase()

    # Verify predictions.jsonl contains the record
    pred_path = str(agent.config.memory_dir / "predictions.jsonl")
    assert pred_path in mem_fs
    lines = mem_fs[pred_path].strip().splitlines()
    assert len(lines) == 1
    pred = json.loads(lines[0])
    assert pred["task_id"] == "pred_001"
    assert pred["predicted_outcome"] in get_args(TaskOutcome)
