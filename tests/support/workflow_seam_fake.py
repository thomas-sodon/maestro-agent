"""A scripted :class:`~maestro.workflows.engine.WorkflowSeam` for engine tests."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping

from maestro.sdk import QueryResult, QueryUsage, current_run_label
from maestro.workflows.engine import WorkflowNode

Script = QueryResult | BaseException


def result(text: str = "ok", *, cost: float | None = 0.0, tainted: bool = False) -> QueryResult:
    """Build a seam result; *tainted* sets the seam-stamped ``untrusted_input``."""
    out = QueryResult(response=text, usage=QueryUsage(total_cost_usd=cost))
    out.untrusted_input = tainted
    return out


class FakeWorkflowSeam:
    """Return or raise a scripted value per node id, optionally behind a gate.

    Records the peak in-flight count, the start order and the run label each
    call observed.
    """

    def __init__(
        self,
        script: Mapping[str, Script] | None = None,
        *,
        gate: asyncio.Event | None = None,
        on_call: Callable[[WorkflowNode], None] | None = None,
    ) -> None:
        self._script = dict(script or {})
        self._gate = gate
        self._on_call = on_call
        self.in_flight = 0
        self.peak = 0
        self.started: list[str] = []
        self.labels: list[str | None] = []

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.in_flight += 1
        self.peak = max(self.peak, self.in_flight)
        self.started.append(node.node_id)
        self.labels.append(current_run_label())
        if self._on_call is not None:
            self._on_call(node)
        try:
            if self._gate is not None:
                await self._gate.wait()
            scripted = self._script.get(node.node_id, result())
            if isinstance(scripted, BaseException):
                raise scripted
            return scripted
        finally:
            self.in_flight -= 1
