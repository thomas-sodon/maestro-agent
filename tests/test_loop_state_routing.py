"""Queue writers append to ``loop_state.json`` atomically (proposal 170)."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import patch

import pytest

from maestro.evolution_tend import TendPRsResult
from maestro.loop_state import LoopState, PendingPRRequest
from maestro.messaging import Message, MessageStore
from tests.test_pr_feedback_routing import _head, _plant_plan


def _instruction(mid: str, content: str) -> Message:
    return Message(
        message_id=mid, timestamp="2026-01-01T00:00:00",
        sender="thomas", content=content, message_type="instruction",
    )


@pytest.mark.asyncio
async def test_process_messages_appends_both_lists_in_one_mutate(make_agent: Any) -> None:
    agent = make_agent()
    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.message_store.save_message(_instruction("m1", "do A"))
    agent.message_store.save_message(_instruction("m2", "do B"))
    with patch.object(agent.loop_state, "mutate", wraps=agent.loop_state.mutate) as spy:
        await agent._process_messages()
    assert spy.call_count == 1
    state = agent.loop_state.load()
    assert state.pending_user_requests == ["do A", "do B"]
    assert state.enqueued_instruction_ids == ["m1", "m2"]


@pytest.mark.asyncio
async def test_redrain_before_mark_read_does_not_reenqueue(make_agent: Any) -> None:
    agent = make_agent()
    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.message_store.save_message(_instruction("m1", "do A"))
    with patch.object(agent.message_store, "mark_read_many"):
        await agent._process_messages()
    agent.loop_state.dequeue_user_request()
    await agent._process_messages()
    assert agent.loop_state.load().pending_user_requests == []


@pytest.mark.asyncio
async def test_corrupt_loop_state_raises_and_leaves_message_unread(
    make_agent: Any, mem_fs: dict[str, str],
) -> None:
    agent = make_agent()
    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.message_store.save_message(_instruction("m1", "do A"))
    mem_fs[str(agent.loop_state.path)] = "{broken"
    with pytest.raises(json.JSONDecodeError):
        await agent._process_messages()
    assert [m.message_id for m in agent.message_store.get_unread()] == ["m1"]


def _route(agent: Any) -> None:
    _plant_plan(agent, plan_id="ep7")
    result = TendPRsResult(
        changes_requested_prs=[
            (7, "Refactor planner", "ep7", "PR body here",
             "https://github.com/x/y/pull/7", _head("ep7")),
        ],
    )
    agent._route_pr_feedback_to_pending_requests(result)


def test_route_feedback_appends_to_loop_state(make_agent: Any) -> None:
    agent = make_agent()
    _route(agent)
    queue = agent.loop_state.load().pending_pr_requests
    assert len(queue) == 1
    assert queue[0].pr_branch == _head("ep7")


def test_route_feedback_redups_against_live_queue(make_agent: Any) -> None:
    agent = make_agent()
    rival = PendingPRRequest("Remediate PR #7: rival", "b")
    real_mutate = agent.loop_state.mutate

    def _mutate_after_rival(fn: Any) -> Any:
        real_mutate(lambda s: s.pending_pr_requests.append(rival))
        return real_mutate(fn)

    with patch.object(agent.loop_state, "mutate", side_effect=_mutate_after_rival):
        _route(agent)
    assert agent.loop_state.load().pending_pr_requests == [rival]


def test_blind_stale_self_model_save_leaves_queued_entry(make_agent: Any) -> None:
    agent = make_agent()
    stale = agent.consciousness.load_self_model()
    _route(agent)
    stale.open_questions = ["blind"]
    agent.consciousness.save_self_model(stale)
    assert len(agent.loop_state.load().pending_pr_requests) == 1
    assert isinstance(agent.loop_state.load(), LoopState)
