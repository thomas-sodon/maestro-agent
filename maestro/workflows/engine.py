"""Read-only workflow engine: bounded fan-out of model calls (proposal 161).

:func:`fan_out` runs a set of :class:`WorkflowNode` calls under a run-local
width bound, books each result against a :class:`WorkflowRun`'s budget, call
cap and operator throttle, and joins in two passes so every sibling's spend is
booked before a non-transient error propagates. A halt is typed
(:class:`HaltReason`), never a silent skip.

The engine never mutates: every node's caller must be a registered
``SINGLE_USE`` policy whose surface carries no built-in tool and no external
MCP server and whose phase is not action-gated, checked before any session
opens. Node output is re-fenced as ``workflow_node`` taint. Nothing here binds
``sdk.query`` or reaches ``executor`` / ``tool_gating``
(``WORKFLOW_IMPORT_PURITY`` in ``tests/structural_guards.py``).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from maestro.call_policy import CALL_POLICIES, SessionScope, single_use_call
from maestro.sdk import (
    _STRUCTURED_UNSET,
    TRANSIENT_SDK_CATEGORIES,
    ErrorCategory,
    QueryResult,
    SDKError,
    run_label_scope,
)
from maestro.taint import UntrustedText, derive_taint, mark_untrusted
from maestro.tool_surface import action_gated_phases, effective_surface


class HaltReason(StrEnum):
    """Why a run stopped admitting calls."""

    BUDGET = "budget"
    CALLS = "calls"
    THROTTLE = "throttle"


class NodeStatus(StrEnum):
    """How one node ended."""

    DONE = "done"
    TRANSIENT_FAILED = "transient_failed"
    HALTED = "halted"


@dataclass(frozen=True)
class WorkflowNode:
    """One read-only model call in a fan-out."""

    node_id: str
    caller: str
    prompt: str
    system: str | None = None
    output_format: dict[str, Any] | None = None


@dataclass(frozen=True)
class NodeOutcome:
    """The result of one node; ``untrusted_input`` has no default by design."""

    node_id: str
    status: NodeStatus
    output: UntrustedText | None
    untrusted_input: bool
    cost_usd: float = 0.0
    halt: HaltReason | None = None
    error_category: ErrorCategory | None = None


def _node_text(result: QueryResult) -> str:
    """The node's reply: its validated structured value as JSON, else the text.

    A node with ``output_format`` gets its value in ``structured_output``;
    the final assistant text can then be empty or prose, so the value would
    be lost if only ``response`` were fenced.
    """
    if result.structured_output is not _STRUCTURED_UNSET:
        return json.dumps(result.structured_output)
    return result.response


class WorkflowSeam(Protocol):
    """The one door a node call goes through."""

    async def call(self, node: WorkflowNode) -> QueryResult:
        """Run *node* and return its result."""
        ...


class SingleUseSeam:
    """Production seam: a session-attached single-use call per node."""

    async def call(self, node: WorkflowNode) -> QueryResult:
        return await single_use_call(
            node.caller,
            node.prompt,
            system=node.system,
            output_format=node.output_format,
        )


@dataclass
class WorkflowRun:
    """Budget, call cap and throttle shared by every node of one run.

    The budget is checked at :meth:`admit`, before the call, while
    :meth:`book` adds the cost only after it returns. Under ``fan_out`` with
    ``width > 1`` every in-flight node is admitted before any is booked, so a
    run can overshoot ``budget_usd`` by up to ``width - 1`` calls; the call
    cap (reserved at admit) is exact. A node that fails with a transient
    :class:`SDKError` after streaming is never booked here (the error carries
    no usage), though the SDK seam may still book its spend to
    ``cost_samples``, so ``spent_usd`` can undercount real spend and a
    ``BUDGET`` halt fire late.
    """

    label: str
    budget_usd: float
    max_calls: int
    throttled: Callable[[], bool]
    spent_usd: float = 0.0
    calls: int = 0
    halt: HaltReason | None = field(default=None)

    def admit(self) -> HaltReason | None:
        """Reserve one call, or return the (sticky) reason the run halted."""
        if self.halt is None:
            if self.throttled():
                self.halt = HaltReason.THROTTLE
            elif self.calls >= self.max_calls:
                self.halt = HaltReason.CALLS
            elif self.spent_usd >= self.budget_usd:
                self.halt = HaltReason.BUDGET
        if self.halt is not None:
            return self.halt
        self.calls += 1
        return None

    def book(self, result: QueryResult) -> float:
        """Add *result*'s cost to the run and return it (``None`` books 0)."""
        cost = result.usage.total_cost_usd or 0.0
        self.spent_usd += cost
        return cost


#: In-process MCP servers a workflow node may carry: retrieval only. The
#: ``evidence`` name is spelled here (no ``maestro.planning`` import); it is
#: ``maestro.planning.evidence_tools.EVIDENCE_SERVER_NAME``.
_READ_ONLY_MCP_SERVERS: frozenset[str] = frozenset({"tree", "evidence"})


def _validate(nodes: Sequence[WorkflowNode], width: int) -> None:
    if width < 1:
        raise ValueError(f"fan-out width must be >= 1, got {width}")
    seen: set[str] = set()
    gated = action_gated_phases()
    for node in nodes:
        if node.node_id in seen:
            raise ValueError(f"duplicate node id: {node.node_id!r}")
        seen.add(node.node_id)
        # The id becomes the taint ref; refuse it now, before any call.
        mark_untrusted("workflow_node", node.node_id, "")
        policy = CALL_POLICIES.get(node.caller)
        if policy is None:
            raise ValueError(f"unregistered caller: {node.caller!r}")
        if policy.scope is not SessionScope.SINGLE_USE:
            raise ValueError(f"caller {node.caller!r} is not single-use")
        surface = effective_surface(node.caller, grounded=False)
        if surface.builtins or surface.external_mcp:
            raise ValueError(f"caller {node.caller!r} has a mutating surface")
        # In-process servers can act outward (telegram, email, messaging);
        # only the read-only ones are admitted, judged at the widest view.
        servers = effective_surface(node.caller, grounded=True).mcp_servers
        if not servers <= _READ_ONLY_MCP_SERVERS:
            raise ValueError(
                f"caller {node.caller!r} attaches non-read-only servers "
                f"{sorted(servers - _READ_ONLY_MCP_SERVERS)}"
            )
        if policy.phase in gated:
            raise ValueError(
                f"caller {node.caller!r} runs in action-gated phase {policy.phase!r}"
            )


async def fan_out(
    nodes: Sequence[WorkflowNode],
    width: int,
    *,
    run: WorkflowRun,
    seam: WorkflowSeam,
    untrusted_input: bool,
) -> list[NodeOutcome]:
    """Run *nodes* at most *width* at a time; return outcomes in node order.

    A transient ``SDKError`` yields ``TRANSIENT_FAILED``; any other exception
    is re-raised once every sibling has finished, with the remaining failures
    attached as notes. Raises ``ValueError`` before any call for a bad width,
    a duplicate or invalid node id, or a node whose caller could mutate.
    """
    _validate(nodes, width)
    semaphore = asyncio.Semaphore(width)

    async def _one(node: WorkflowNode) -> NodeOutcome:
        async with semaphore:
            halt = run.admit()
            if halt is not None:
                return NodeOutcome(
                    node.node_id, NodeStatus.HALTED, None,
                    untrusted_input=untrusted_input, halt=halt,
                )
            result = await seam.call(node)
            cost = run.book(result)
        return NodeOutcome(
            node.node_id,
            NodeStatus.DONE,
            mark_untrusted("workflow_node", node.node_id, _node_text(result)),
            untrusted_input=derive_taint(result.untrusted_input, untrusted_input),
            cost_usd=cost,
        )

    with run_label_scope(run.label):
        tasks = [asyncio.create_task(_one(node)) for node in nodes]
    if not tasks:
        return []
    try:
        await asyncio.wait(tasks)
    finally:
        pending = [t for t in tasks if not t.done()]
        for task in pending:
            task.cancel()
        if pending:
            await asyncio.wait(pending)
    outcomes: list[NodeOutcome] = []
    errors: list[tuple[str, BaseException]] = []
    for node, task in zip(nodes, tasks, strict=True):
        if task.cancelled():
            # fan_out's own cancellation raises out of the wait above, so a
            # task cancelled here is a stray cancel from inside the node (an
            # SDK teardown orphan): a node failure, not a shutdown.
            errors.append((node.node_id, RuntimeError(f"workflow node {node.node_id!r} was cancelled")))
            continue
        exc = task.exception()
        if exc is None:
            outcomes.append(task.result())
        elif isinstance(exc, SDKError) and exc.category in TRANSIENT_SDK_CATEGORIES:
            outcomes.append(NodeOutcome(
                node.node_id, NodeStatus.TRANSIENT_FAILED, None,
                untrusted_input=untrusted_input, error_category=exc.category,
            ))
        else:
            errors.append((node.node_id, exc))
    if errors:
        first_id, first = errors[0]
        first.add_note(f"workflow node {first_id!r} failed")
        for node_id, other in errors[1:]:
            first.add_note(f"also failed: node {node_id!r}: {other!r}")
        raise first
    return outcomes
