"""Lane r2a review fixes: the digest's status label carries no resolution
keyword, and a failing reply/smoke turn's error survives a failing
disconnect."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.loop.task_record import distill_task_findings
from maestro.memory import PlanStep
from maestro.narration_cues import RESOLUTION_RE
from maestro.sdk import ErrorCategory, SDKError


def test_done_step_renders_without_resolution_keyword() -> None:
    step = PlanStep(step_id="s1", description="Investigate", status="done")
    step.result = "infra flake"
    digest = distill_task_findings(steps=[step])
    assert digest == "- [completed] Investigate: infra flake"
    assert RESOLUTION_RE.search(digest) is None


def test_other_statuses_render_verbatim() -> None:
    step = PlanStep(step_id="s1", description="Probe", status="failed")
    assert distill_task_findings(steps=[step]) == "- [failed] Probe:"


@pytest.mark.asyncio
async def test_smoke_turn_error_survives_failing_disconnect(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    turn = SDKError("stall", category=ErrorCategory.STREAM_STALL)
    disc = OSError("pty reader")
    with (
        patch("maestro.agent.create_session", AsyncMock(return_value=MagicMock())),
        patch("maestro.agent.query_on_session", AsyncMock(side_effect=turn)),
        patch("maestro.agent.disconnect_session", AsyncMock(side_effect=disc)),
        pytest.raises(SDKError) as info,
    ):
        await agent._run_smoke_probe()
    assert info.value is turn
    assert info.value.__cause__ is None
    assert info.value.__notes__ == [
        f"disconnect after the failed turn also failed: {disc!r}"
    ]


@pytest.mark.asyncio
async def test_smoke_turn_error_with_clean_disconnect(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    turn = SDKError("stall", category=ErrorCategory.STREAM_STALL)
    disconnect = AsyncMock()
    with (
        patch("maestro.agent.create_session", AsyncMock(return_value=MagicMock())),
        patch("maestro.agent.query_on_session", AsyncMock(side_effect=turn)),
        patch("maestro.agent.disconnect_session", disconnect),
        pytest.raises(SDKError) as info,
    ):
        await agent._run_smoke_probe()
    assert info.value is turn
    disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_reply_turn_error_survives_failing_disconnect(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent._iter_reply_context = "hello"
    turn = SDKError("crash", category=ErrorCategory.CLI_CRASH)
    disc = OSError("pty reader")
    agent._respond_to_messages = AsyncMock(side_effect=turn)  # type: ignore[method-assign]
    with (
        patch("maestro.agent.create_session", AsyncMock(return_value=MagicMock())),
        patch("maestro.agent.disconnect_session", AsyncMock(side_effect=disc)),
        pytest.raises(SDKError) as info,
    ):
        await agent._phase_respond_to_messages(iteration=1)
    assert info.value is turn
    assert info.value.__cause__ is None
    assert info.value.__notes__ == [
        f"disconnect after the failed turn also failed: {disc!r}"
    ]


@pytest.mark.asyncio
async def test_reply_turn_error_without_session(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.config.enable_session_reuse = False
    agent._iter_reply_context = "hello"
    turn = SDKError("crash", category=ErrorCategory.CLI_CRASH)
    agent._respond_to_messages = AsyncMock(side_effect=turn)  # type: ignore[method-assign]
    disconnect = AsyncMock()
    with (
        patch("maestro.agent.disconnect_session", disconnect),
        pytest.raises(SDKError) as info,
    ):
        await agent._phase_respond_to_messages(iteration=1)
    assert info.value is turn
    disconnect.assert_not_awaited()


@pytest.mark.asyncio
async def test_turn_error_keeps_its_root_cause_on_failing_disconnect(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    root = ValueError("ProcessError: exit 1")
    turn = SDKError("crash", category=ErrorCategory.CLI_CRASH)
    turn.__cause__ = root
    disc = OSError("pty reader")
    with (
        patch("maestro.agent.create_session", AsyncMock(return_value=MagicMock())),
        patch("maestro.agent.query_on_session", AsyncMock(side_effect=turn)),
        patch("maestro.agent.disconnect_session", AsyncMock(side_effect=disc)),
        pytest.raises(SDKError) as info,
    ):
        await agent._run_smoke_probe()
    assert info.value is turn
    assert info.value.__cause__ is root
    assert len(info.value.__notes__) == 1
