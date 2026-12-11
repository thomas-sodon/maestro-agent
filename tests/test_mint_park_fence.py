"""A mint park is never repeated in its episode; L4 cites a bounded few sites (proposal 163)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.evolution_fuel import (
    NEEDS_DECISION_LABEL,
    FuelSelection,
    gap_parked_this_episode,
    park_abstained_gap,
)
from maestro.loop import self_health
from maestro.planning import lenses
from maestro.planning.lenses import LensClaim
from maestro.planning.plan_workflow import NO_PLAN_REASON_MAX_CHARS
from maestro.workflows.citations import CitationKind
from tests._mint_fixtures import SHIPPED_BODY
from tests._mint_fixtures import abstention as _abstention
from tests._mint_fixtures import mint_fuel as _fuel


def test_already_asked_only_relabels() -> None:
    tracker, journal = MagicMock(), MagicMock()
    tracker.add_label.return_value = True
    assert park_abstained_gap(
        5, "B1", "x", tracker=tracker, journal=journal, already_asked=True,
    ) is None
    tracker.add_label.assert_called_once_with(5, NEEDS_DECISION_LABEL)
    tracker.comment.assert_not_called()
    journal.record_event.assert_not_called()


def test_gap_parked_this_episode_wraps_already_tripped() -> None:
    journal, store = MagicMock(), MagicMock()
    with patch("maestro.evolution_fuel._already_tripped", return_value=True) as tripped:
        assert gap_parked_this_episode(journal, 7, store=store) is True
    tripped.assert_called_once_with(journal, 7, store=store, include_abstained=True)


def _agent(make_agent: Any) -> Any:
    agent = make_agent()
    agent.config.plan_workflow_enabled = True
    agent.evolution.mint_gap_plan = AsyncMock(return_value=_abstention())
    agent.evolution.submit_for_review = AsyncMock()
    agent.issues = MagicMock()
    agent.issues.add_label.return_value = True
    agent.issues.comment.return_value = True
    agent._pending_gap_asks = []
    return agent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("invited", "asks", "comments"),
    [(False, 0, 0), (True, 1, 1)],
)
async def test_repark_in_episode(
    make_agent: Any, invited: bool, asks: int, comments: int,
) -> None:
    agent = _agent(make_agent)
    agent.ask_thomas = AsyncMock(return_value="m1")
    store = MagicMock()
    with (
        patch.object(agent.config, "work_target") as target,
        patch.object(self_health, "build_gap_store", return_value=store),
        patch.object(self_health, "gap_parked_this_episode", return_value=True),
        patch.object(self_health, "_gap_invited", return_value=invited),
    ):
        target.return_value.github_repo = "o/r"
        await self_health.evolve_with_fuel(
            agent, FuelSelection(selected=_fuel(4, SHIPPED_BODY)), None,
        )
    agent.issues.add_label.assert_called_once_with(9, NEEDS_DECISION_LABEL)
    assert agent.issues.comment.call_count == comments
    # Delivered in the parking tick, so nothing is left queued in memory.
    assert agent.ask_thomas.await_count == asks
    assert agent._pending_gap_asks == []
    store.close.assert_called_once()


def test_l4_cites_at_most_a_few_sites() -> None:
    sites = [f"maestro/m{i}.py" for i in range(7)]
    frame = MagicMock(symbols=("logger",))
    [finding] = lenses._l4_owner(frame, MagicMock(), {"logger": sites})
    assert finding.claim is LensClaim.EXISTING_OWNER
    assert len(finding.citations) == lenses.L4_CITED_SITES
    assert all(c.kind is CitationKind.SYMBOL for c in finding.citations)
    assert "7 site(s)" in finding.text
    assert "[+4 more]" in finding.text


def test_long_no_plan_reason_park_stays_capped() -> None:
    tracker, journal = MagicMock(), MagicMock()
    tracker.add_label.return_value = True
    tracker.comment.return_value = True
    park_abstained_gap(
        5, "M3", "a" * NO_PLAN_REASON_MAX_CHARS, tracker=tracker, journal=journal,
    )
    capped = "a" * 300 + "[truncated: 900 chars]"
    comment = tracker.comment.call_args.args[1]
    assert capped in comment
    assert "a" * 301 not in comment
    observation = journal.record_event.call_args.args[0]
    assert observation == f"gap-abstained #5: abstained at M3 ({capped})"
