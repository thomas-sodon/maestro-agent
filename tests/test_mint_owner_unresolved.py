"""An unresolved own login reads as an unread invitation: no blind re-park (proposal 163)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.evolution_fuel import FuelSelection
from maestro.loop import self_health
from tests._mint_fixtures import SHIPPED_BODY, abstention, mint_fuel


def _agent(make_agent: Any) -> Any:
    agent = make_agent()
    agent.config.plan_workflow_enabled = True
    agent.evolution.mint_gap_plan = AsyncMock(return_value=abstention())
    agent.evolution.submit_for_review = AsyncMock()
    agent.evolution.code_host.resolve_owner = MagicMock(return_value="")
    agent.issues = MagicMock()
    agent._pending_gap_asks = []
    return agent


def test_unresolved_own_login_is_unread(make_agent: Any) -> None:
    agent = _agent(make_agent)
    with patch.object(self_health, "gap_invited_this_episode") as invited:
        assert self_health._gap_invited(agent, 9) == "unread"
    invited.assert_not_called()


@pytest.mark.asyncio
async def test_parked_gap_with_unresolved_login_mints_without_relabel(make_agent: Any) -> None:
    """A parked gap whose own login does not resolve reads as unread: it mints, never relabels."""
    agent = _agent(make_agent)
    with (
        patch.object(self_health, "build_gap_store", return_value=MagicMock()),
        patch.object(self_health, "gap_parked_this_episode", return_value=True),
    ):
        await self_health.evolve_with_fuel(
            agent, FuelSelection(selected=mint_fuel(4, SHIPPED_BODY)), None,
        )
    agent.evolution.mint_gap_plan.assert_awaited_once()
    agent.issues.add_label.assert_not_called()
    agent.issues.comment.assert_not_called()
    assert agent._pending_gap_asks == []


@pytest.mark.asyncio
async def test_unparked_gap_mints_despite_unresolved_login(make_agent: Any) -> None:
    agent = _agent(make_agent)
    with (
        patch.object(self_health, "build_gap_store", return_value=MagicMock()),
        patch.object(self_health, "gap_parked_this_episode", return_value=False),
        patch.object(self_health, "park_abstained_gap", return_value=None) as park,
    ):
        await self_health.evolve_with_fuel(
            agent, FuelSelection(selected=mint_fuel(4, SHIPPED_BODY)), None,
        )
    agent.evolution.mint_gap_plan.assert_awaited_once()
    assert park.call_args.kwargs["already_asked"] is False
