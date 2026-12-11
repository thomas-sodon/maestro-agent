"""The registered ``PLANNING_READ_ONLY`` surface and its critic callers (proposal 166)."""

from __future__ import annotations

import ast
import dataclasses
import inspect

import pytest

from maestro import call_policy, tool_surface
from maestro.planning.evidence_tools import EVIDENCE_SERVER_NAME
from maestro.sdk import QueryOptions
from maestro.tool_surface import (
    NAMED_SURFACES,
    PLANNING_READ_ONLY,
    RUNTIME_GROUNDED_SURFACES,
    TOOL_FREE,
    call_effective_surface,
    effective_surface,
    resolve_tool_options,
)
from maestro.tree_retrieval import TREE_SERVER_NAME
from maestro.workflows.engine import _READ_ONLY_MCP_SERVERS

_PROBE = "planning_probe"


def test_surface_shape_and_registration() -> None:
    assert PLANNING_READ_ONLY.builtins == frozenset()
    assert PLANNING_READ_ONLY.external_mcp is False
    assert EVIDENCE_SERVER_NAME == "evidence"
    assert PLANNING_READ_ONLY.mcp_servers == frozenset(
        {TREE_SERVER_NAME, EVIDENCE_SERVER_NAME},
    )
    assert NAMED_SURFACES["planning_read_only"] is PLANNING_READ_ONLY
    assert PLANNING_READ_ONLY in RUNTIME_GROUNDED_SURFACES
    assert PLANNING_READ_ONLY.mcp_servers <= _READ_ONLY_MCP_SERVERS
    assert resolve_tool_options(PLANNING_READ_ONLY, None).tools == []


@pytest.fixture
def probe_policies(monkeypatch: pytest.MonkeyPatch) -> None:
    policies = dict(call_policy.CALL_POLICIES)
    policies[_PROBE] = dataclasses.replace(
        policies["propose_plan"], surface=PLANNING_READ_ONLY,
    )
    monkeypatch.setattr(call_policy, "CALL_POLICIES", policies)


@pytest.mark.usefixtures("probe_policies")
def test_ungrounded_resolves_tool_free() -> None:
    assert effective_surface(_PROBE, grounded=False) is TOOL_FREE
    assert effective_surface(_PROBE, grounded=True) is PLANNING_READ_ONLY


@pytest.mark.usefixtures("probe_policies")
def test_call_grounding_follows_attachment() -> None:
    bare = QueryOptions(caller=_PROBE, mcp_servers={})
    attached = QueryOptions(caller=_PROBE, mcp_servers={TREE_SERVER_NAME: {}})
    assert call_effective_surface(_PROBE, bare) is TOOL_FREE
    assert call_effective_surface(_PROBE, attached) is PLANNING_READ_ONLY


def test_only_the_critics_declare_it() -> None:
    declaring = [
        tag for tag, policy in call_policy.CALL_POLICIES.items()
        if policy.surface is PLANNING_READ_ONLY
    ]
    assert sorted(declaring) == [
        "plan_critic_mechanism", "plan_critic_needed", "plan_critic_premise",
    ]


def test_tool_surface_imports_nothing_from_planning() -> None:
    tree = ast.parse(inspect.getsource(tool_surface))
    assert _planning_imports(tree, package="maestro") == []


def _planning_imports(tree: ast.Module, *, package: str) -> list[str]:
    """Every imported module path (aliases resolved) under ``maestro.planning``."""
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parent = package.rsplit(".", node.level - 1)[0]
                base = f"{parent}.{base}" if base else parent
            modules.append(base)
            modules.extend(f"{base}.{alias.name}" for alias in node.names)
        elif isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
    return [
        m for m in modules
        if m == "maestro.planning" or m.startswith("maestro.planning.")
    ]


@pytest.mark.parametrize("source", [
    "from maestro import planning",
    "from . import planning",
    "from .planning import evidence_tools",
    "from maestro.planning.evidence_tools import EVIDENCE_SERVER_NAME",
    "import maestro.planning.evidence_tools",
])
def test_planning_import_detector_catches_every_form(source: str) -> None:
    assert _planning_imports(ast.parse(source), package="maestro") != []


@pytest.mark.parametrize("source", [
    "from maestro import tool_surface",
    "from . import planning_extra",
    "import maestro.planningx",
])
def test_planning_import_detector_ignores_neighbours(source: str) -> None:
    assert _planning_imports(ast.parse(source), package="maestro") == []
