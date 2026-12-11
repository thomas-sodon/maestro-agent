"""Proposal 167 — slice settlement by merge truth.

A slice PR closed without merging must read ``CLOSED_UNLANDED`` and pause its
proposal rather than promote the successor; only ``LANDED`` advances or
completes a chain."""

from __future__ import annotations

from typing import Any, get_args
from unittest.mock import AsyncMock, MagicMock

import pytest

import maestro.loop.implementation as implementation
from maestro.agent import MaestroAgent
from maestro.memory import (
    ARCHIVABLE_PLAN_STATUSES,
    FINISHED_PROPOSAL_STATUSES,
    EvolutionPlan,
    EvolutionProposal,
    Memory,
)
from maestro.planning.slice_settlement import SliceSettlement, slice_settlement
from maestro.pr_facts import LIVE_STATUSES, MergeTruth
from maestro.types import EvolutionProposalStatus, PlanStatus

_PR0 = "https://github.com/o/r/pull/100"
_PR1 = "https://github.com/o/r/pull/101"


def _truth(n: int, *, settled: bool, landed: bool, state: str) -> MergeTruth:
    return MergeTruth(
        pr_number=n, settled=settled, state=state, branch_landed=landed,
        source="host_api", observed_at=0.0,
    )


MERGED = _truth(0, settled=True, landed=True, state="MERGED")
CLOSED = _truth(0, settled=True, landed=False, state="CLOSED")
OPEN = _truth(0, settled=False, landed=False, state="OPEN")


def _plan(
    plan_id: str,
    *,
    phase_index: int = 0,
    status: PlanStatus = "sliced",
    pr_url: str | None = None,
    created_at: str = "2025-01-01T00:00:00Z",
) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title=f"Slice {phase_index}", category="capability",
        rationale="slice work", proposed_changes=["change"],
        files_affected=["file.py"], expected_impact="better", status=status,
        parent_plan_id="prop", phase_index=phase_index, pr_url=pr_url,
        created_at=created_at,
    )


def _seed(agent: Any, status: EvolutionProposalStatus = "rolling_out") -> None:
    agent.memory.write_evolution_proposal(EvolutionProposal(
        proposal_id="prop", title="Multi-slice", goal="Land it",
        status=status, created_at="2025-01-01T00:00:00Z",
    ))


def _parse(url: str) -> int:
    if "/pull/" not in url:
        raise ValueError(url)
    return int(url.rsplit("/", 1)[1])


# --- slice_settlement table ---------------------------------------------------


@pytest.mark.parametrize("url", [None, "not-a-url"])
def test_no_pr_without_merge_read(url: str | None) -> None:
    door = MagicMock()
    verdict = slice_settlement(
        _plan("a", pr_url=url), pr_number_from_url=_parse, is_pr_settled=door,
    )
    assert verdict is SliceSettlement.NO_PR
    door.assert_not_called()


@pytest.mark.parametrize(
    ("truth", "expected"),
    [
        (MERGED, SliceSettlement.LANDED),
        (CLOSED, SliceSettlement.CLOSED_UNLANDED),
        (OPEN, SliceSettlement.OPEN),
    ],
)
def test_verdict_from_merge_truth(truth: MergeTruth, expected: SliceSettlement) -> None:
    door = MagicMock(return_value=truth)
    verdict = slice_settlement(
        _plan("a", pr_url=_PR0), pr_number_from_url=_parse, is_pr_settled=door,
    )
    assert verdict is expected
    door.assert_called_once_with(100)


# --- rollout driver -------------------------------------------------------------


def _agent(make_agent: Any, truths: dict[int, MergeTruth]) -> Any:
    agent = make_agent()
    agent.config.multi_pr_proposals_enabled = True
    agent.is_pr_settled = MagicMock(side_effect=lambda n: truths[n])
    agent.journal.record_event = MagicMock()
    agent.evolution.promote_slice = AsyncMock()
    return agent


@pytest.mark.asyncio
async def test_closed_unlanded_pauses_instead_of_promoting(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: CLOSED})
    _seed(agent)
    agent.memory.save_evolution_plan(
        _plan("s0", phase_index=0, status="implemented", pr_url=_PR0),
    )
    agent.memory.save_evolution_plan(_plan("s1", phase_index=1))

    await agent._advance_slice_rollouts()

    assert agent.memory.get_plan("s1").status == "sliced"
    agent.evolution.promote_slice.assert_not_awaited()
    assert agent.memory.get_evolution_proposals()[0].status == "paused"
    kwargs = agent.journal.record_event.call_args.kwargs
    assert kwargs["triggered_by"] == "slice_rollout_paused"
    assert "s0" in kwargs["content"]

    agent.is_pr_settled.reset_mock()
    await agent._advance_slice_rollouts()
    agent.is_pr_settled.assert_not_called()
    agent.evolution.promote_slice.assert_not_awaited()


@pytest.mark.asyncio
async def test_landed_then_open_stays_rolling_out(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: MERGED, 101: OPEN})
    _seed(agent)
    agent.memory.save_evolution_plan(
        _plan("s0", phase_index=0, status="implemented", pr_url=_PR0),
    )
    agent.memory.save_evolution_plan(
        _plan("s1", phase_index=1, status="implemented", pr_url=_PR1),
    )
    await agent._advance_slice_rollouts()
    agent.evolution.promote_slice.assert_not_awaited()
    assert agent.memory.get_evolution_proposals()[0].status == "rolling_out"


@pytest.mark.asyncio
async def test_last_slice_closed_unlanded_pauses_not_completes(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: MERGED, 101: CLOSED})
    _seed(agent)
    agent.memory.save_evolution_plan(
        _plan("s0", phase_index=0, status="implemented", pr_url=_PR0),
    )
    agent.memory.save_evolution_plan(
        _plan("s1", phase_index=1, status="implemented", pr_url=_PR1),
    )
    await agent._advance_slice_rollouts()
    assert agent.memory.get_evolution_proposals()[0].status == "paused"


@pytest.mark.asyncio
async def test_open_predecessor_promotes_nothing(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: OPEN})
    _seed(agent)
    agent.memory.save_evolution_plan(
        _plan("s0", phase_index=0, status="implemented", pr_url=_PR0),
    )
    agent.memory.save_evolution_plan(_plan("s1", phase_index=1))
    await agent._advance_slice_rollouts()
    agent.evolution.promote_slice.assert_not_awaited()
    assert agent.memory.get_evolution_proposals()[0].status == "rolling_out"


@pytest.mark.asyncio
async def test_flag_off_reads_no_settlement(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: CLOSED})
    agent.config.multi_pr_proposals_enabled = False
    _seed(agent)
    agent.memory.save_evolution_plan(
        _plan("s0", phase_index=0, status="implemented", pr_url=_PR0),
    )
    await agent._advance_slice_rollouts()
    agent.is_pr_settled.assert_not_called()
    assert agent.memory.get_evolution_proposals()[0].status == "rolling_out"


# --- implementation-time ordering gate -----------------------------------------


def test_successor_defers_behind_closed_unlanded(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: CLOSED})
    _seed(agent)
    s0 = _plan("s0", phase_index=0, status="implemented", pr_url=_PR0)
    s1 = _plan("s1", phase_index=1, status="approved")
    agent.memory.save_evolution_plan(s0)
    agent.memory.save_evolution_plan(s1)
    assert agent._slice_defers_implementation(s1) is True


def test_successor_released_behind_landed(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: MERGED})
    _seed(agent)
    s0 = _plan("s0", phase_index=0, status="implemented", pr_url=_PR0)
    s1 = _plan("s1", phase_index=1, status="approved")
    agent.memory.save_evolution_plan(s0)
    agent.memory.save_evolution_plan(s1)
    assert agent._slice_defers_implementation(s1) is False


def test_paused_parent_defers_every_slice(make_agent: Any) -> None:
    agent = _agent(make_agent, {})
    _seed(agent, status="paused")
    s0 = _plan("s0", phase_index=0, status="approved")
    agent.memory.save_evolution_plan(s0)
    assert agent._slice_defers_implementation(s0) is True
    proposal = agent.memory.get_evolution_proposals()[0]
    assert implementation.next_eligible_slice(
        proposal, [s0], is_settled=lambda _s: False,
    ) is None


# --- literals, allowlists, deletion ---------------------------------------------


def test_status_literals_and_allowlists() -> None:
    assert "paused" in get_args(EvolutionProposalStatus)
    assert "observing" in get_args(PlanStatus)
    assert "observing" not in LIVE_STATUSES
    assert "observing" not in ARCHIVABLE_PLAN_STATUSES
    assert "paused" not in FINISHED_PROPOSAL_STATUSES


def test_archive_keeps_old_observing_plan_hot(mem_fs: dict[str, str]) -> None:
    from pathlib import Path

    mem = Memory(Path("/mem"))
    mem.save_evolution_plan(_plan("obs", status="observing"))
    mem.archive(threshold_days=7)
    assert mem.get_plan("obs") is not None


def test_slice_pr_settled_deleted() -> None:
    assert not hasattr(implementation, "_slice_pr_settled")
    assert not hasattr(MaestroAgent, "_slice_pr_settled")
