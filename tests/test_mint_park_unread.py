"""An unreadable invitation parks nothing; park text is defanged; L1/L4 share one scan (proposal 163)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.evolution_fuel import (
    FuelSelection,
    gap_invited_this_episode,
    park_abstained_gap,
)
from maestro.loop import self_health
from maestro.planning import lenses
from maestro.planning.lenses import FrameNouns, LensClaim
from maestro.vcs import LabelRemoval
from tests._mint_fixtures import SHIPPED_BODY, abstention, mint_fuel


def test_invitation_unread_when_label_events_unreadable() -> None:
    tracker = MagicMock()
    tracker.label_removed_at.return_value = LabelRemoval(at="", readable=False)
    with patch("maestro.evolution_fuel._already_tripped", return_value=True):
        result = gap_invited_this_episode(
            MagicMock(), 9, store=MagicMock(), tracker=tracker,
            operator_logins=("thomas",), own_login="maestro-bot",
        )
    assert result == "unread"


def _agent(make_agent: Any) -> Any:
    agent = make_agent()
    agent.config.plan_workflow_enabled = True
    agent.evolution.mint_gap_plan = AsyncMock(return_value=abstention())
    agent.evolution.submit_for_review = AsyncMock()
    agent.issues = MagicMock()
    agent._pending_gap_asks = []
    return agent


@pytest.mark.asyncio
async def test_unread_repark_writes_nothing(make_agent: Any) -> None:
    agent = _agent(make_agent)
    with (
        patch.object(self_health, "build_gap_store", return_value=MagicMock()),
        patch.object(self_health, "gap_parked_this_episode", return_value=True),
        patch.object(self_health, "_gap_invited", return_value="unread") as read,
    ):
        await self_health.evolve_with_fuel(
            agent, FuelSelection(selected=mint_fuel(4, SHIPPED_BODY)), None,
        )
        invited = agent.evolution.mint_gap_plan.await_args.kwargs["invited"]
        assert invited() is False
    agent.issues.add_label.assert_not_called()
    agent.issues.comment.assert_not_called()
    assert agent._pending_gap_asks == []
    read.assert_called_once()


def test_park_comment_defangs_mentions_and_links() -> None:
    tracker, journal = MagicMock(), MagicMock()
    tracker.add_label.return_value = True
    tracker.comment.return_value = True
    park_abstained_gap(
        5, "M3", "ping @thomas see [here](https://evil.example/x)",
        tracker=tracker, journal=journal,
    )
    body = tracker.comment.call_args.args[1]
    assert "@thomas" not in body
    assert "@‍thomas" in body
    assert "https://evil.example" not in body
    assert "see here" in body


def test_l1_and_l4_reuse_one_site_map() -> None:
    frame = MagicMock(spec=FrameNouns, symbols=("a", "a", "b"), cli_tokens=())
    with patch.object(lenses, "_definitions", side_effect=lambda _t, s: [f"maestro/{s}.py"]) as scan:
        sites = lenses._definition_map(frame, MagicMock())
    assert sites == {"a": ["maestro/a.py"], "b": ["maestro/b.py"]}
    assert scan.call_count == 2
    with patch.object(lenses, "_definitions") as rescan:
        resolved = lenses._resolve_nouns(frame, MagicMock(), sites)
        owners = lenses._l4_owner(MagicMock(symbols=("a", "b")), MagicMock(), sites)
    rescan.assert_not_called()
    assert resolved is not None
    assert [r[1] for r in resolved] == ["maestro/a.py", "maestro/b.py"]
    assert [f.claim for f in owners] == [LensClaim.EXISTING_OWNER, LensClaim.EXISTING_OWNER]
