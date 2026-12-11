"""Proposal 167 — an inconsistent chain (closed-unlanded before landed) pauses.

A chain promoted under the old merged-or-closed reading can hold a
``CLOSED_UNLANDED`` slice ahead of a ``LANDED`` one; the oracle names no slice
there, so the rollout driver must pause rather than stall silently."""

from __future__ import annotations

from typing import Any

import pytest

from tests.test_slice_settlement import _PR0, _PR1, CLOSED, MERGED, _agent, _plan, _seed


@pytest.mark.asyncio
async def test_closed_before_landed_pauses(make_agent: Any) -> None:
    agent = _agent(make_agent, {100: CLOSED, 101: MERGED})
    _seed(agent)
    agent.memory.save_evolution_plan(
        _plan("s0", phase_index=0, status="implemented", pr_url=_PR0),
    )
    agent.memory.save_evolution_plan(
        _plan("s1", phase_index=1, status="implemented", pr_url=_PR1),
    )

    await agent._advance_slice_rollouts()

    assert agent.memory.get_evolution_proposals()[0].status == "paused"
    agent.evolution.promote_slice.assert_not_awaited()
    kwargs = agent.journal.record_event.call_args.kwargs
    assert kwargs["triggered_by"] == "slice_rollout_paused"
    assert "s0" in kwargs["content"]
