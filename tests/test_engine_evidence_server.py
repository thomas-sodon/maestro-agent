"""The workflow engine admits the read-only ``evidence`` server (proposal 163)."""

from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from maestro.call_policy import CallPolicy, SessionScope
from maestro.planning.evidence_tools import EVIDENCE_SERVER_NAME
from maestro.sdk import QueryResult
from maestro.tool_surface import TOOL_FREE
from maestro.workflows import engine
from maestro.workflows.engine import (
    _READ_ONLY_MCP_SERVERS,
    NodeStatus,
    WorkflowNode,
    WorkflowRun,
    _validate,
    fan_out,
)

ENGINE = Path(__file__).resolve().parent.parent / "maestro" / "workflows" / "engine.py"


def test_read_only_servers() -> None:
    assert frozenset({"tree", "evidence"}) == _READ_ONLY_MCP_SERVERS
    assert EVIDENCE_SERVER_NAME in _READ_ONLY_MCP_SERVERS


def test_engine_imports_nothing_from_planning() -> None:
    tree = ast.parse(ENGINE.read_text(encoding="utf-8"))
    modules = {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
    } | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert [m for m in modules if m.startswith("maestro.planning")] == []


def _check(servers: set[str], builtins: frozenset[str] = frozenset(), external: bool = False) -> None:
    policy = CallPolicy("medium", TOOL_FREE, "evolution", SessionScope.SINGLE_USE)

    def surface(_caller: str, *, grounded: bool) -> Any:
        return SimpleNamespace(
            builtins=builtins, external_mcp=external,
            mcp_servers=frozenset(servers) if grounded else frozenset(),
        )

    with (
        patch.object(engine, "CALL_POLICIES", {"probe": policy}),
        patch.object(engine, "effective_surface", surface),
    ):
        _validate([WorkflowNode("n", "probe", "p")], 1)


def test_tree_and_evidence_surface_admitted() -> None:
    _check({"tree", "evidence"})


def test_outward_server_refused() -> None:
    with pytest.raises(ValueError, match=r"non-read-only servers \['maestro_telegram'\]"):
        _check({"evidence", "maestro_telegram"})


@pytest.mark.parametrize(
    ("builtins", "external"), [(frozenset({"Read"}), False), (frozenset(), True)],
)
def test_mutating_surface_refused(builtins: frozenset[str], external: bool) -> None:
    with pytest.raises(ValueError, match="has a mutating surface"):
        _check({"evidence"}, builtins, external)


class _Seam:
    def __init__(self) -> None:
        self.nodes: list[WorkflowNode] = []

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.nodes.append(node)
        return QueryResult(response="ok")


@pytest.mark.asyncio
async def test_fan_out_starts_a_tree_and_evidence_node() -> None:
    """AC12 through fan_out: a SINGLE_USE {'tree','evidence'} surface starts its node."""
    policy = CallPolicy("medium", TOOL_FREE, "evolution", SessionScope.SINGLE_USE)

    def surface(_caller: str, *, grounded: bool) -> Any:
        return SimpleNamespace(
            builtins=frozenset(), external_mcp=False,
            mcp_servers=frozenset({"tree", "evidence"}) if grounded else frozenset(),
        )

    seam = _Seam()
    run = WorkflowRun("probe", budget_usd=1.0, max_calls=1, throttled=lambda: False)
    with (
        patch.object(engine, "CALL_POLICIES", {"probe": policy}),
        patch.object(engine, "effective_surface", surface),
    ):
        outcomes = await fan_out(
            [WorkflowNode("n", "probe", "p")], 1, run=run, seam=seam, untrusted_input=False,
        )
    assert [o.status for o in outcomes] == [NodeStatus.DONE]
    assert [n.node_id for n in seam.nodes] == ["n"]
