"""Tests for the rejection-phase session (``maestro/loop/rejection_sessions.py``).

Rejection learning makes one classifier call per plan, so the phase opens a
single ``effort="low"`` classifier session (proposal 169 Step 8).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.loop.rejection_sessions import rejection_sessions
from maestro.memory import EvolutionPlan


@pytest.mark.asyncio
async def test_rejection_sessions_opens_one_low_effort_session() -> None:
    """Enabled: one low-effort tool-free classifier session, disconnected after."""
    classifier = MagicMock(name="classifier")

    with patch(
        "maestro.loop.rejection_sessions.create_session",
        new_callable=AsyncMock, return_value=classifier,
    ) as mock_create, patch(
        "maestro.loop.rejection_sessions.disconnect_session",
        new_callable=AsyncMock,
    ) as mock_disconnect:
        async with rejection_sessions(
            enabled=True, identity=lambda: "identity",
        ) as got:
            assert got is classifier
            assert mock_disconnect.await_count == 0

    assert mock_create.await_count == 1
    call = mock_create.call_args
    assert call.kwargs["options"].effort == "low"
    assert call.kwargs["options"].caller == "rejection_session"
    assert call.kwargs["options"].tools == []
    assert call.kwargs["system"] == "identity"
    assert call.kwargs["phase"] == "rejection"
    mock_disconnect.assert_awaited_once_with(classifier)


@pytest.mark.asyncio
async def test_rejection_sessions_disabled_opens_nothing() -> None:
    """Disabled: ``None``, no session is opened, and the identity system
    prompt is not even built."""
    identity_calls: list[int] = []

    def _identity() -> str:
        identity_calls.append(1)
        return "identity"

    with patch(
        "maestro.loop.rejection_sessions.create_session",
        new_callable=AsyncMock,
    ) as mock_create, patch(
        "maestro.loop.rejection_sessions.disconnect_session",
        new_callable=AsyncMock,
    ) as mock_disconnect:
        async with rejection_sessions(
            enabled=False, identity=_identity,
        ) as classifier:
            assert classifier is None

    mock_create.assert_not_called()
    mock_disconnect.assert_not_called()
    assert identity_calls == []


@pytest.mark.asyncio
async def test_rejection_sessions_teardown_swallows_disconnect_failure() -> None:
    """A failing disconnect is debug-swallowed; the body's own exception
    still propagates."""
    classifier = MagicMock(name="classifier")
    disconnect = AsyncMock(side_effect=RuntimeError("dc boom"))

    with patch(
        "maestro.loop.rejection_sessions.create_session",
        new_callable=AsyncMock, return_value=classifier,
    ), patch(
        "maestro.loop.rejection_sessions.disconnect_session", disconnect,
    ), pytest.raises(ValueError, match="body boom"):
        async with rejection_sessions(
            enabled=True, identity=lambda: "identity",
        ):
            raise ValueError("body boom")

    disconnect.assert_awaited_once_with(classifier)


def _rejected_plan(plan_id: str) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title="r",
        category="capability", rationale="test",
        proposed_changes=[], files_affected=[], expected_impact="",
        status="rejected", rejection_reason="why",
        created_at="2025-01-01T00:00:00Z",
    )


@pytest.mark.asyncio
async def test_process_rejected_plans_threads_classifier_session(make_agent) -> None:  # type: ignore[no-untyped-def]
    """The classifier session is forwarded to every ``learn_from_rejection``."""
    agent = make_agent()
    agent.memory.save_evolution_plan(_rejected_plan("rej_sm"))
    agent.evolution.learn_from_rejection = AsyncMock()

    classifier_session = MagicMock(name="rejection_session")
    await agent._process_rejected_plans(session=classifier_session)

    call = agent.evolution.learn_from_rejection.call_args
    assert call.kwargs == {"session": classifier_session}


@pytest.mark.asyncio
async def test_phase_process_rejected_plans_opens_one_session(make_agent) -> None:  # type: ignore[no-untyped-def]
    """With a pending rejection and session reuse on, the phase opens the
    one classifier session and hands it down."""
    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent.memory.save_evolution_plan(_rejected_plan("rej_phase"))
    agent._process_rejected_plans = AsyncMock()

    classifier_session = MagicMock(name="rejection_session")
    with patch(
        "maestro.loop.rejection_sessions.create_session",
        new_callable=AsyncMock, return_value=classifier_session,
    ) as mock_create, patch(
        "maestro.loop.rejection_sessions.disconnect_session",
        new_callable=AsyncMock,
    ):
        await agent._phase_process_rejected_plans(iteration=1)

    efforts = [c.kwargs["options"].effort for c in mock_create.call_args_list]
    assert efforts == ["low"]
    agent._process_rejected_plans.assert_awaited_once_with(
        session=classifier_session,
    )
