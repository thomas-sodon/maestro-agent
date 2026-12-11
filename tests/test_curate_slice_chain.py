"""The curator judges a slice of a live multi-PR proposal as a chain step.

A non-final slice's bare ``obsolete`` would abandon the whole chain through
``_advance_slice_rollouts`` (the cd267b452960 incident), so it is refused
unless the verdict carries ``"abandon_proposal": true``.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from maestro.evolution import EvolutionEngine
from maestro.memory import EvolutionPlan, EvolutionProposal, Memory
from maestro.pr_facts import MergeTruth
from maestro.prompts.curate_plan import (
    _CHAIN_TITLE_MAX_CHARS,
    SliceChainContext,
    build_slice_chain_context,
    render_curate_prompt,
)
from maestro.taint import FENCE_CLOSE, FENCE_OPEN, UNTRUSTED_DATA_RULE
from maestro.types import PROPOSAL_GOAL_MAX_CHARS, PROPOSAL_MAX_SLICES, PlanStatus
from tests.conftest import MockQueryResult
from tests.support.single_use import patch_evolution_calls
from tests.test_evolution import _make_curate_engine, _seed_pending_plan

_PID = "cd267b452960"
_INCIDENT_TITLE = (
    "Default NodeOutcome.untrusted_input and fan_out's untrusted_input "
    "keyword (backward-compatible)"
)
_INCIDENT_REASON = (
    "Self-admitted no-op: the field is unread and the default changes no "
    "behaviour, so the plan closes no gap and only adds churn plus two tests "
    "pinning a cosmetic default."
)
_LATER = (
    "Stop callers passing untrusted_input",
    "Remove run_operational_review's untrusted_input parameter",
    "Delete the NodeOutcome.untrusted_input field",
)


def _proposal(status: str = "rolling_out") -> EvolutionProposal:
    return EvolutionProposal(
        proposal_id=_PID, title="Carry untrusted_input through workflow nodes",
        goal="Every workflow node outcome records whether its prompt was tainted.",
        status=status,  # type: ignore[arg-type]
        created_at="2026-12-10T00:00:00Z",
    )


def _slice(idx: int, status: PlanStatus, title: str) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=f"s{idx}", title=title, category="capability",
        rationale="slice work", proposed_changes=["change"],
        files_affected=["maestro/workflows/engine.py"], expected_impact="",
        acceptance_criteria=["a test"], status=status,
        parent_plan_id=_PID, phase_index=idx,
        created_at="2026-05-01T00:00:00+00:00",
    )


def _seed_chain(
    m: Memory, *, pending: int = 0, proposal_status: str = "rolling_out",
) -> None:
    m.write_evolution_proposal(_proposal(proposal_status))
    titles = (_INCIDENT_TITLE, *_LATER)
    for i, title in enumerate(titles):
        status: PlanStatus = "pending_review" if i == pending else (
            "implemented" if i < pending else "sliced"
        )
        m.save_evolution_plan(_slice(i, status, title))


def _reply(payload: dict[str, Any]) -> AsyncMock:
    return AsyncMock(return_value=MockQueryResult(response=json.dumps(payload)))


def _engine(mem_fs: dict[str, str], *, flag: bool = True) -> tuple[EvolutionEngine, Memory]:
    e, m, _n = _make_curate_engine(mem_fs)
    e._config.multi_pr_proposals_enabled = flag
    e._journal.record_event = MagicMock()  # type: ignore[method-assign]
    return e, m


def _status(m: Memory, pid: str) -> str:
    plan = m.get_plan(pid)
    assert plan is not None
    return str(plan.status)


@pytest.mark.asyncio
async def test_curate_refuses_noop_prune_of_non_final_slice(
    mem_fs: dict[str, str],
) -> None:
    e, m = _engine(mem_fs)
    _seed_chain(m)
    with patch_evolution_calls(_reply({"action": "obsolete", "reason": _INCIDENT_REASON})):
        assert await e.curate_pending_plans() is False
    s0 = m.get_plan("s0")
    assert s0 is not None
    assert s0.status == "pending_review"
    assert s0.last_curated_at is not None
    e._journal.record_event.assert_called_once()  # type: ignore[attr-defined]
    kwargs = e._journal.record_event.call_args.kwargs  # type: ignore[attr-defined]
    assert kwargs["triggered_by"] == "curate_slice_guard:s0"
    assert _INCIDENT_REASON in kwargs["content"]
    assert "slice 1 of 4" in kwargs["content"]
    (proposal,) = m.get_evolution_proposals()
    assert proposal.status == "rolling_out"


@pytest.mark.asyncio
async def test_curate_slice_guard_ignores_non_bool_abandon_flag(
    mem_fs: dict[str, str],
) -> None:
    e, m = _engine(mem_fs)
    _seed_chain(m)
    reply = {"action": "obsolete", "reason": "x", "abandon_proposal": "yes"}
    with patch_evolution_calls(_reply(reply)):
        assert await e.curate_pending_plans() is False
    assert _status(m, "s0") == "pending_review"


@pytest.mark.asyncio
async def test_curate_regression_cd267b452960_chain_survives(
    make_agent: Any,
) -> None:
    agent = make_agent()
    agent.config.multi_pr_proposals_enabled = True
    agent.evolution._config.multi_pr_proposals_enabled = True
    agent.is_pr_settled = MagicMock(return_value=MergeTruth(
        pr_number=100, settled=False, state="OPEN", branch_landed=False,
        source="host_api", observed_at=0.0,
    ))
    _seed_chain(agent.memory)
    with patch_evolution_calls(_reply({"action": "obsolete", "reason": _INCIDENT_REASON})):
        assert await agent.evolution.curate_pending_plans() is False
    await agent._advance_slice_rollouts()
    (proposal,) = agent.memory.get_evolution_proposals()
    assert proposal.status == "rolling_out"
    for pid in ("s1", "s2", "s3"):
        assert _status(agent.memory, pid) == "sliced"


@pytest.mark.asyncio
async def test_curate_abandon_proposal_prune_applied_and_named_in_abandon(
    make_agent: Any,
) -> None:
    agent = make_agent()
    agent.config.multi_pr_proposals_enabled = True
    agent.evolution._config.multi_pr_proposals_enabled = True
    _seed_chain(agent.memory)
    reason = "Goal already shipped on main by #4870."
    reply = {"action": "obsolete", "reason": reason, "abandon_proposal": True}
    agent.journal.record_event = MagicMock()
    with patch_evolution_calls(_reply(reply)):
        assert await agent.evolution.curate_pending_plans() is True
    assert _status(agent.memory, "s0") == "obsolete"
    content = agent.journal.record_event.call_args.kwargs["content"]
    assert f"Abandons proposal {_PID} (slice 1 of 4)" in content

    await agent._advance_slice_rollouts()
    (proposal,) = agent.memory.get_evolution_proposals()
    assert proposal.status == "abandoned"
    milestone = agent.journal.record_event.call_args.kwargs["content"]
    assert reason in milestone
    s1 = agent.memory.get_plan("s1")
    assert s1.status == "obsolete"
    assert s1.obsolete_reason.startswith(f"proposal {_PID} abandoned: slice s0")
    assert reason in s1.obsolete_reason


@pytest.mark.asyncio
async def test_curate_prompt_for_slice_carries_chain_context(
    mem_fs: dict[str, str],
) -> None:
    e, m = _engine(mem_fs)
    _seed_chain(m)
    mock = _reply({"action": "keep"})
    with patch_evolution_calls(mock):
        await e.curate_pending_plans()
    prompt = mock.call_args.kwargs["prompt"]
    assert "slice 1 of 4" in prompt
    fenced = prompt[prompt.index(FENCE_OPEN):prompt.index(FENCE_CLOSE)]
    assert "source=plan_ledger" in fenced
    assert "Carry untrusted_input through workflow nodes" in fenced
    assert "Every workflow node outcome records" in fenced
    for title in _LATER:
        assert title in fenced
    assert UNTRUSTED_DATA_RULE in prompt
    assert "abandon_proposal" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [True, False])
async def test_curate_lone_plan_prompt_byte_identical(
    mem_fs: dict[str, str], flag: bool,
) -> None:
    e, m = _engine(mem_fs, flag=flag)
    plan = _seed_pending_plan(m)
    mock = _reply({"action": "obsolete", "reason": "stale"})
    with patch_evolution_calls(mock):
        assert await e.curate_pending_plans() is True
    assert mock.call_args.kwargs["prompt"] == render_curate_prompt(plan)
    assert render_curate_prompt(plan) == render_curate_prompt(plan, chain=None)
    assert _status(m, plan.plan_id) == "obsolete"
    content = e._journal.record_event.call_args.kwargs["content"]  # type: ignore[attr-defined]
    assert "Abandons" not in content


@pytest.mark.asyncio
async def test_curate_final_slice_obsolete_applied(
    mem_fs: dict[str, str],
) -> None:
    e, m = _engine(mem_fs)
    _seed_chain(m, pending=3)
    mock = _reply({"action": "obsolete", "reason": "stale"})
    with patch_evolution_calls(mock):
        assert await e.curate_pending_plans() is True
    assert _status(m, "s3") == "obsolete"
    prompt = mock.call_args.kwargs["prompt"]
    assert "slice 4 of 4" in prompt
    assert "This is the final slice" in prompt
    content = e._journal.record_event.call_args.kwargs["content"]  # type: ignore[attr-defined]
    assert "Abandons" not in content


@pytest.mark.asyncio
async def test_curate_slice_flag_off_behaves_as_lone(
    mem_fs: dict[str, str],
) -> None:
    e, m = _engine(mem_fs, flag=False)
    _seed_chain(m)
    mock = _reply({"action": "obsolete", "reason": "stale"})
    with patch_evolution_calls(mock):
        assert await e.curate_pending_plans() is True
    assert FENCE_OPEN not in mock.call_args.kwargs["prompt"]
    assert _status(m, "s0") == "obsolete"


@pytest.mark.asyncio
@pytest.mark.parametrize("proposal_status", ["paused", "abandoned", None])
async def test_curate_slice_of_non_live_proposal_behaves_as_lone(
    mem_fs: dict[str, str], proposal_status: str | None,
) -> None:
    e, m = _engine(mem_fs)
    if proposal_status is None:
        m.save_evolution_plan(_slice(0, "pending_review", "orphan slice"))
    else:
        _seed_chain(m, proposal_status=proposal_status)
    mock = _reply({"action": "obsolete", "reason": "stale"})
    with patch_evolution_calls(mock):
        assert await e.curate_pending_plans() is True
    assert FENCE_OPEN not in mock.call_args.kwargs["prompt"]


def test_slice_chain_context_none_when_proposal_has_no_slices(
    mem_fs: dict[str, str],
) -> None:
    e, m = _engine(mem_fs)
    m.write_evolution_proposal(_proposal())
    plan = _slice(0, "pending_review", "t")
    assert e._slice_chain_context(plan) is None


def test_build_slice_chain_context_caps_and_finality() -> None:
    long = "x" * (_CHAIN_TITLE_MAX_CHARS + 50)
    proposal = EvolutionProposal(
        proposal_id=_PID, title=long, goal="g" * (PROPOSAL_GOAL_MAX_CHARS + 9),
    )
    slices = [_slice(i, "sliced", long) for i in range(PROPOSAL_MAX_SLICES + 3)]
    ctx = build_slice_chain_context(slices[0], proposal, slices)
    assert len(ctx.proposal_title) == _CHAIN_TITLE_MAX_CHARS
    assert len(ctx.proposal_goal) == PROPOSAL_GOAL_MAX_CHARS
    assert len(ctx.later_titles) == PROPOSAL_MAX_SLICES
    assert all(len(t) == _CHAIN_TITLE_MAX_CHARS for t in ctx.later_titles)
    assert ctx.position == 1
    assert ctx.is_final is False
    # A gap in the indices: the max phase_index decides finality and count.
    gapped = [_slice(0, "sliced", "a"), _slice(4, "sliced", "b")]
    tail = build_slice_chain_context(gapped[1], proposal, gapped)
    assert tail.is_final is True
    assert tail.slice_count == 5
    assert tail.later_titles == ()


def test_render_slice_chain_section_final_has_no_later_titles() -> None:
    plan = _slice(0, "pending_review", "t")
    ctx = SliceChainContext(
        proposal_id=_PID, proposal_title="T", proposal_goal="G", position=1,
        slice_count=1, later_titles=(), is_final=True,
    )
    prompt = render_curate_prompt(plan, ctx)
    assert "later slices:\n(none)" in prompt
    assert "This is the final slice" in prompt


def test_render_slice_chain_section_off_pattern_proposal_id_degrades() -> None:
    plan = _slice(0, "pending_review", "t")
    ctx = SliceChainContext(
        proposal_id="bad id with spaces!", proposal_title="T", proposal_goal="G",
        position=1, slice_count=2, later_titles=("next",), is_final=False,
    )
    prompt = render_curate_prompt(plan, ctx)
    assert "proposal title: T" in prompt
    assert '"abandon_proposal": true}' in prompt
