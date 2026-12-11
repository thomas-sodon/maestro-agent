"""Tests for the read-only workflow engine (proposal 161 step 1)."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from maestro.call_policy import CALL_POLICIES, CallPolicy, SessionScope
from maestro.sdk import ErrorCategory, SDKError, current_run_label
from maestro.taint import UntrustedText
from maestro.tool_surface import REPO_MUTATING, TOOL_FREE, ToolSurface
from maestro.workflows import engine
from maestro.workflows.engine import (
    HaltReason,
    NodeStatus,
    SingleUseSeam,
    WorkflowNode,
    WorkflowRun,
    fan_out,
)
from tests.support.single_use import single_use_adapter
from tests.support.workflow_seam_fake import FakeWorkflowSeam, result

pytestmark = pytest.mark.asyncio

_CALLER = "propose_plan"


def _nodes(n: int) -> list[WorkflowNode]:
    return [WorkflowNode(f"n{i}", _CALLER, f"prompt {i}") for i in range(n)]


def _run(
    *, budget: float = 100.0, max_calls: int = 100, throttled: bool = False,
    label: str = "run-1",
) -> WorkflowRun:
    return WorkflowRun(label, budget, max_calls, lambda: throttled)


async def test_fan_out_never_exceeds_width() -> None:
    gate = asyncio.Event()
    seam = FakeWorkflowSeam(gate=gate)
    task = asyncio.create_task(
        fan_out(_nodes(6), 2, run=_run(), seam=seam, untrusted_input=False),
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert seam.in_flight == 2
    gate.set()
    outcomes = await task
    assert seam.peak == 2
    assert [o.status for o in outcomes] == [NodeStatus.DONE] * 6
    assert [o.node_id for o in outcomes] == [f"n{i}" for i in range(6)]


async def test_empty_fan_out_returns_empty() -> None:
    assert await fan_out([], 1, run=_run(), seam=FakeWorkflowSeam(), untrusted_input=False) == []


@pytest.mark.parametrize("width", [0, -1])
async def test_bad_width_refused(width: int) -> None:
    seam = FakeWorkflowSeam()
    with pytest.raises(ValueError, match="width"):
        await fan_out(_nodes(1), width, run=_run(), seam=seam, untrusted_input=False)
    assert seam.started == []


async def test_duplicate_node_id_refused() -> None:
    nodes = [WorkflowNode("a", _CALLER, "p"), WorkflowNode("a", _CALLER, "q")]
    with pytest.raises(ValueError, match="duplicate"):
        await fan_out(nodes, 1, run=_run(), seam=FakeWorkflowSeam(), untrusted_input=False)


@pytest.mark.parametrize("node_id", ["", "has space", "x" * 81])
async def test_invalid_node_id_refused(node_id: str) -> None:
    with pytest.raises(ValueError, match="ref"):
        await fan_out(
            [WorkflowNode(node_id, _CALLER, "p")], 1,
            run=_run(), seam=FakeWorkflowSeam(), untrusted_input=False,
        )


@pytest.mark.parametrize(
    ("caller", "match"),
    [
        ("self_review", "mutating surface"),
        ("planner", "not single-use"),
        ("no_such_caller", "unregistered"),
    ],
)
async def test_unsafe_caller_refused_before_any_call(caller: str, match: str) -> None:
    seam = FakeWorkflowSeam()
    with pytest.raises(ValueError, match=match):
        await fan_out(
            [WorkflowNode("n", caller, "p")], 1,
            run=_run(), seam=seam, untrusted_input=False,
        )
    assert seam.started == []


async def test_external_mcp_surface_refused() -> None:
    surface = ToolSurface(frozenset(), frozenset(), external_mcp=True)
    policies = {"x": CallPolicy(None, surface, None, SessionScope.SINGLE_USE)}
    with (
        patch.object(engine, "CALL_POLICIES", policies),
        patch.object(engine, "effective_surface", return_value=surface),
        pytest.raises(ValueError, match="mutating surface"),
    ):
        await fan_out(
            [WorkflowNode("n", "x", "p")], 1,
            run=_run(), seam=FakeWorkflowSeam(), untrusted_input=False,
        )


async def test_action_gated_phase_refused() -> None:
    policies = {"x": CallPolicy(None, TOOL_FREE, "implementation", SessionScope.SINGLE_USE)}
    with (
        patch.object(engine, "CALL_POLICIES", policies),
        patch.object(engine, "effective_surface", return_value=TOOL_FREE),
        pytest.raises(ValueError, match="action-gated"),
    ):
        await fan_out(
            [WorkflowNode("n", "x", "p")], 1,
            run=_run(), seam=FakeWorkflowSeam(), untrusted_input=False,
        )


async def test_self_review_is_repo_mutating() -> None:
    assert CALL_POLICIES["self_review"].surface == REPO_MUTATING


async def test_transient_error_marks_node_and_siblings_complete() -> None:
    err = SDKError("stall", category=ErrorCategory.STREAM_STALL)
    seam = FakeWorkflowSeam({"n1": err})
    outcomes = await fan_out(_nodes(3), 3, run=_run(), seam=seam, untrusted_input=False)
    assert outcomes[1].status == NodeStatus.TRANSIENT_FAILED
    assert outcomes[1].error_category == ErrorCategory.STREAM_STALL
    assert outcomes[1].output is None
    assert outcomes[0].status == NodeStatus.DONE
    assert outcomes[2].status == NodeStatus.DONE


async def test_non_transient_error_raised_after_all_siblings() -> None:
    finished: list[str] = []
    gate = asyncio.Event()
    gate.set()
    first = SDKError("auth", category=ErrorCategory.AUTH)
    second = RuntimeError("boom")
    seam = FakeWorkflowSeam(
        {"n0": first, "n2": second},
        gate=gate,
        on_call=lambda node: finished.append(node.node_id),
    )
    run = _run()
    with pytest.raises(SDKError) as info:
        await fan_out(_nodes(4), 4, run=run, seam=seam, untrusted_input=False)
    assert finished == ["n0", "n1", "n2", "n3"]
    notes = info.value.__notes__
    assert "workflow node 'n0' failed" in notes
    assert any("'n2'" in note and "boom" in note for note in notes)


async def test_runtime_error_crashes() -> None:
    seam = FakeWorkflowSeam({"n0": RuntimeError("bad")})
    with pytest.raises(RuntimeError, match="bad"):
        await fan_out(_nodes(1), 1, run=_run(), seam=seam, untrusted_input=False)


async def test_throttle_halts_every_node() -> None:
    seam = FakeWorkflowSeam()
    outcomes = await fan_out(
        _nodes(3), 2, run=_run(throttled=True), seam=seam, untrusted_input=False,
    )
    assert [o.halt for o in outcomes] == [HaltReason.THROTTLE] * 3
    assert [o.status for o in outcomes] == [NodeStatus.HALTED] * 3
    assert seam.started == []


async def test_call_cap_halts_remaining_nodes() -> None:
    run = _run(max_calls=2)
    outcomes = await fan_out(_nodes(4), 1, run=run, seam=FakeWorkflowSeam(), untrusted_input=False)
    assert [o.status for o in outcomes[:2]] == [NodeStatus.DONE] * 2
    assert [o.halt for o in outcomes[2:]] == [HaltReason.CALLS] * 2
    assert run.calls == 2
    assert run.halt == HaltReason.CALLS


async def test_budget_halts_after_spend() -> None:
    seam = FakeWorkflowSeam({"n0": result(cost=5.0)})
    run = _run(budget=5.0)
    outcomes = await fan_out(_nodes(3), 1, run=run, seam=seam, untrusted_input=False)
    assert outcomes[0].cost_usd == 5.0
    assert [o.halt for o in outcomes[1:]] == [HaltReason.BUDGET] * 2
    assert run.spent_usd == 5.0


async def test_none_cost_books_zero() -> None:
    run = _run()
    await fan_out(
        _nodes(1), 1, run=run,
        seam=FakeWorkflowSeam({"n0": result(cost=None)}), untrusted_input=False,
    )
    assert run.spent_usd == 0.0


async def test_halt_is_sticky_and_throttle_takes_precedence() -> None:
    state = {"throttled": False}
    run = WorkflowRun("r", 0.0, 0, lambda: state["throttled"])
    state["throttled"] = True
    assert run.admit() == HaltReason.THROTTLE
    state["throttled"] = False
    assert run.admit() == HaltReason.THROTTLE
    run2 = WorkflowRun("r", 0.0, 0, lambda: False)
    assert run2.admit() == HaltReason.CALLS
    run3 = WorkflowRun("r", 0.0, 5, lambda: False)
    assert run3.admit() == HaltReason.BUDGET


async def test_output_is_workflow_node_taint() -> None:
    seam = FakeWorkflowSeam({"n0": result("hello")})
    outcomes = await fan_out(_nodes(1), 1, run=_run(), seam=seam, untrusted_input=False)
    output = outcomes[0].output
    assert isinstance(output, UntrustedText)
    assert output.source_kind == "workflow_node"
    assert output.ref == "n0"
    assert "hello" in str(output)


@pytest.mark.parametrize(
    ("seam_taint", "caller_taint", "expected"),
    [(False, False, False), (True, False, True), (False, True, True), (True, True, True)],
)
async def test_untrusted_input_derives_from_both_parents(
    seam_taint: bool, caller_taint: bool, expected: bool,
) -> None:
    seam = FakeWorkflowSeam({"n0": result(tainted=seam_taint)})
    outcomes = await fan_out(_nodes(1), 1, run=_run(), seam=seam, untrusted_input=caller_taint)
    assert outcomes[0].untrusted_input is expected


async def test_run_label_scoped_to_fan_out() -> None:
    seam = FakeWorkflowSeam()
    await fan_out(_nodes(2), 2, run=_run(label="plan:mint"), seam=seam, untrusted_input=False)
    assert seam.labels == ["plan:mint", "plan:mint"]
    assert current_run_label() is None


async def test_outer_cancellation_cancels_pending_nodes() -> None:
    gate = asyncio.Event()
    seam = FakeWorkflowSeam(gate=gate)
    task = asyncio.create_task(
        fan_out(_nodes(3), 3, run=_run(), seam=seam, untrusted_input=False),
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert seam.in_flight == 3
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert seam.in_flight == 0


async def test_single_use_seam_forwards_to_single_use_call() -> None:
    mock_q = AsyncMock(return_value=result("seamed"))
    node = WorkflowNode("n", _CALLER, "the prompt", system="sys", output_format={"type": "json"})
    with patch.object(engine, "single_use_call", side_effect=single_use_adapter(mock_q)):
        out = await SingleUseSeam().call(node)
    assert out.response == "seamed"
    kwargs = mock_q.call_args.kwargs
    assert kwargs["prompt"] == "the prompt"
    assert kwargs["system"] == "sys"
    assert kwargs["options"].caller == _CALLER
    assert kwargs["options"].output_format == {"type": "json"}


async def test_structured_output_reaches_the_outcome() -> None:
    # A node with output_format gets its validated value in structured_output
    # while the final assistant text may be empty; the value must survive.
    structured = result("")
    structured.structured_output = {"verdict": "keep", "ids": [1, 2]}
    seam = FakeWorkflowSeam({"n0": structured})
    [outcome] = await fan_out(_nodes(1), 1, run=_run(), seam=seam, untrusted_input=False)
    assert outcome.output is not None
    assert outcome.output._raw == '{"verdict": "keep", "ids": [1, 2]}'


async def test_structured_null_is_kept_as_json_null() -> None:
    structured = result("prose")
    structured.structured_output = None
    seam = FakeWorkflowSeam({"n0": structured})
    [outcome] = await fan_out(_nodes(1), 1, run=_run(), seam=seam, untrusted_input=False)
    assert outcome.output is not None
    assert outcome.output._raw == "null"


async def test_plain_node_keeps_its_text() -> None:
    seam = FakeWorkflowSeam({"n0": result("plain reply")})
    [outcome] = await fan_out(_nodes(1), 1, run=_run(), seam=seam, untrusted_input=False)
    assert outcome.output is not None
    assert outcome.output._raw == "plain reply"


async def test_stray_node_cancel_fails_loud_and_keeps_siblings_booked() -> None:
    # A node coroutine that raises CancelledError (an SDK teardown orphan) is
    # a node failure: fan_out was not cancelled, so it must not look like one.
    finished: list[str] = []
    seam = FakeWorkflowSeam(
        {"n1": asyncio.CancelledError()},
        on_call=lambda node: finished.append(node.node_id),
    )
    with pytest.raises(RuntimeError, match="'n1' was cancelled") as info:
        await fan_out(_nodes(3), 3, run=_run(), seam=seam, untrusted_input=False)
    assert finished == ["n0", "n1", "n2"]
    assert "workflow node 'n1' failed" in info.value.__notes__


async def test_fan_out_cancelled_by_caller_still_propagates() -> None:
    gate = asyncio.Event()
    seam = FakeWorkflowSeam(gate=gate)
    task = asyncio.create_task(
        fan_out(_nodes(2), 2, run=_run(), seam=seam, untrusted_input=False),
    )
    for _ in range(3):
        await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
