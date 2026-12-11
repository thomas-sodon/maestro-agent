"""Per-caller filesystem ``setting_sources`` (proposal 162 step 3).

Pins the owner registry in :mod:`maestro.setting_sources` against
``CALL_POLICIES`` and ``SESSION_LINEAGES``, the AST isolation proof for the
``NO_SOURCES`` probes, the SDK seam stamp, ``_build_sdk_options`` forwarding,
call provenance, the ``cli_paced`` refusal, the tracked ``.claude/settings.json``
shape, and sole ownership of the ``setting_sources=`` keyword.
"""

from __future__ import annotations

import ast
import functools
import hashlib
import json
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import MappingProxyType
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from claude_agent_sdk import ResultMessage

from maestro import sdk as sdk_mod
from maestro import setting_sources, transcript
from maestro.call_policy import CALL_POLICIES, SESSION_LINEAGES
from maestro.config import SDK_PHASE_NAMES, Config
from maestro.config_settings import build_config_via_pydantic
from maestro.providers import cli_paced
from maestro.providers.anthropic import AnthropicProvider
from maestro.providers.base import Capabilities
from maestro.providers.capability_gate import required_capabilities_for_phase
from maestro.sdk import QueryOptions, QueryResult
from maestro.setting_sources import (
    CALLER_SETTING_SOURCES,
    NO_SOURCES,
    PROJECT_SOURCES,
    resolve_setting_sources,
)
from maestro.source_budget import SPLIT_DUE, encoded_tool_result_size
from maestro.tool_surface import effective_surface

_REPO_ROOT = Path(__file__).resolve().parent.parent
_MAESTRO = _REPO_ROOT / "maestro"
_OWNER = _MAESTRO / "setting_sources.py"
_SDK_DIR = Path("/fake/sdk_setting_sources")



@functools.cache
def _maestro_trees() -> tuple[tuple[Path, ast.Module], ...]:
    """Every ``maestro/**.py`` parsed once (read-only) for the AST scans."""
    return tuple(
        (path, ast.parse(path.read_text(encoding="utf-8")))
        for path in sorted(_MAESTRO.rglob("*.py"))
    )


_ISOLATED = frozenset({
    "startup_probe", "rate_limit_idle_probe", "warning_hold_probe", "smoke_probe",
})
_REPO_MUTATING = frozenset({
    "implementation_session", "implement_plan", "auto_fix", "self_review",
    "execute_step",
})
_AUTHOR_CRITIC = frozenset({
    "propose_plan", "propose_plan_chain", "plan_author", "curate_pending_plans",
    "plan_critic_needed", "plan_critic_premise", "plan_critic_mechanism",
})
_REPO_REASONING = frozenset({
    "planner", "replan", "replan_for_scope", "run_session",
    "rejection_classifier", "rejection_session", "respond_to_messages",
    "respond_session", "evolution_session", "curate_session",
    "ops_review_lens", "ops_review_synth",
})


# ── completeness (AC1) ───────────────────────────────────────────────────


def _registry_mismatches(
    policies: Mapping[str, object], sources: Mapping[str, object],
) -> list[str]:
    """Tags registered on exactly one side, sorted."""
    return sorted(set(policies) ^ set(sources))


def test_registry_matches_call_policies() -> None:
    assert _registry_mismatches(CALL_POLICIES, CALLER_SETTING_SOURCES) == []


def test_every_value_is_a_declared_tuple() -> None:
    for value in CALLER_SETTING_SOURCES.values():
        assert value in (PROJECT_SOURCES, NO_SOURCES)


def test_registry_is_read_only() -> None:
    assert isinstance(CALLER_SETTING_SOURCES, MappingProxyType)


def test_constants() -> None:
    assert PROJECT_SOURCES == ("project",)
    assert NO_SOURCES == ()


def test_completeness_names_extra_policy() -> None:
    extra = dict(CALL_POLICIES) | {"x": CALL_POLICIES["planner"]}
    assert _registry_mismatches(extra, CALLER_SETTING_SOURCES) == ["x"]


def test_completeness_names_missing_source() -> None:
    missing = {k: v for k, v in CALLER_SETTING_SOURCES.items() if k != "planner"}
    assert _registry_mismatches(CALL_POLICIES, missing) == ["planner"]


# ── pinned groups (AC2) ──────────────────────────────────────────────────


def test_isolated_set_is_pinned() -> None:
    isolated = {c for c, v in CALLER_SETTING_SOURCES.items() if v == NO_SOURCES}
    assert isolated == _ISOLATED


def test_repo_mutating_group_is_derived() -> None:
    derived = {
        c for c in CALL_POLICIES if effective_surface(c, grounded=False).builtins
    }
    assert derived == _REPO_MUTATING


@pytest.mark.parametrize("group", [_REPO_MUTATING, _AUTHOR_CRITIC, _REPO_REASONING])
def test_project_groups_keep_project(group: frozenset[str]) -> None:
    for caller in group:
        assert CALLER_SETTING_SOURCES[caller] == PROJECT_SOURCES


def test_groups_cover_every_caller() -> None:
    project = _REPO_MUTATING | _AUTHOR_CRITIC | _REPO_REASONING
    assert project | _ISOLATED == set(CALL_POLICIES)
    assert len(project) == 24


# ── lineage agreement (AC3) ──────────────────────────────────────────────


def _lineage_violations(
    lineages: Mapping[str, frozenset[str]], sources: Mapping[str, tuple[str, ...]],
) -> list[tuple[str, str]]:
    return sorted(
        (opener, member)
        for opener, members in lineages.items()
        for member in members
        if sources[member] != sources[opener]
    )


def test_lineages_agree() -> None:
    assert _lineage_violations(SESSION_LINEAGES, CALLER_SETTING_SOURCES) == []


def test_lineage_violation_is_named() -> None:
    swapped = dict(CALLER_SETTING_SOURCES) | {"auto_fix": NO_SOURCES}
    assert _lineage_violations(SESSION_LINEAGES, swapped) == [
        ("implementation_session", "auto_fix"),
    ]


# ── isolation proof (AC4) ────────────────────────────────────────────────

_PROBE_PROMPT = "Reply with OK."
_SDK_CALLEES = frozenset({"query", "query_on_session", "create_session"})


def _callee(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _kw(node: ast.Call, name: str) -> ast.expr | None:
    for keyword in node.keywords:
        if keyword.arg == name:
            return keyword.value
    return None


def _tag_constant(value: ast.expr | None) -> ast.Constant | None:
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return value
    return None


def _options_caller(value: ast.expr | None) -> ast.Constant | None:
    if isinstance(value, ast.Call) and _callee(value) == "QueryOptions":
        return _tag_constant(_kw(value, "caller"))
    return None


def _single_assign(func: ast.AST, name: str) -> ast.expr | None:
    """The value of *name*'s one (annotated) assignment in *func*, else None."""
    values: list[ast.expr | None] = []
    for node in ast.walk(func):
        if (
            isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name
        ) or (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name) and node.target.id == name
        ):
            values.append(node.value)
        elif isinstance(node, (ast.AugAssign, ast.NamedExpr)) and isinstance(
            node.target, ast.Name,
        ) and node.target.id == name:
            values.append(None)
    return values[0] if len(values) == 1 else None


def _resolve_caller(node: ast.Call, func: ast.AST | None) -> ast.Constant | None:
    caller = _tag_constant(_kw(node, "caller"))
    if caller is not None:
        return caller
    options = _kw(node, "options")
    if isinstance(options, ast.Name) and func is not None:
        return _options_caller(_single_assign(func, options.id))
    return _options_caller(options)


def _prompt(node: ast.Call, callee: str) -> ast.expr | None:
    index = 1 if callee == "query_on_session" else 0
    if len(node.args) > index:
        return node.args[index]
    return _kw(node, "prompt")


def _is_truth_test(node: ast.AST | None, parents: dict[ast.AST, ast.AST]) -> bool:
    """*node*'s value is consumed only as a boolean (``not``, a test, ``bool``)."""
    if node is None:
        return False
    parent = parents.get(node)
    if isinstance(parent, ast.UnaryOp) and isinstance(parent.op, ast.Not):
        return True
    if isinstance(parent, (ast.If, ast.While, ast.IfExp, ast.Assert)):
        return parent.test is node
    return (
        isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name)
        and parent.func.id == "bool" and parent.args == [node]
    )


def _only_emptiness_reads(func: ast.AST, name: str, parents: dict[ast.AST, ast.AST]) -> bool:
    """Every Load of *name* is a truth test of ``str(<name>.response).strip()``.

    A *name* the function declares ``global`` / ``nonlocal`` escapes its scope,
    so its reads cannot be bounded here: fail closed.
    """
    for node in ast.walk(func):
        if isinstance(node, (ast.Global, ast.Nonlocal)) and name in node.names:
            return False
    for node in ast.walk(func):
        if not (isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Load)):
            continue
        attr = parents.get(node)
        call = parents.get(attr) if attr is not None else None
        strip = parents.get(call) if call is not None else None
        strip_call = parents.get(strip) if strip is not None else None
        ok = (
            isinstance(attr, ast.Attribute) and attr.attr == "response"
            and isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == "str" and call.args == [attr]
            and isinstance(strip, ast.Attribute) and strip.attr == "strip"
            and isinstance(strip_call, ast.Call) and strip_call.func is strip
            and not strip_call.args and _is_truth_test(strip_call, parents)
        )
        if not ok:
            return False
    return True


def _enclosing_function(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> ast.AST | None:
    current = parents.get(node)
    while current is not None:
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return current
        current = parents.get(current)
    return None


def _isolation_violations(
    tree: ast.AST, isolated: frozenset[str], *, check_strays: bool = True,
) -> tuple[list[str], set[str]]:
    """Violations of the probe isolation proof, plus the tags seen at sites.

    Fails closed: with *check_strays*, every isolated-tag string Constant that
    is not the resolved caller of an SDK call site (a ``phase=`` label aside)
    is itself a violation, so a shape the resolver cannot follow (an
    annotated or re-assigned options Name, ``replace(...)``, a module-level
    constant) is reported rather than skipped.
    """
    parents: dict[ast.AST, ast.AST] = {}
    calls: list[ast.Call] = []
    tags: list[ast.Constant] = []
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            parents[child] = node
        if isinstance(node, ast.Call) and _callee(node) in _SDK_CALLEES:
            calls.append(node)
        elif isinstance(node, ast.Constant) and node.value in isolated:
            tags.append(node)
    violations: list[str] = []
    seen: set[str] = set()
    resolved: set[int] = set()
    for node in calls:
        callee = _callee(node)
        func = _enclosing_function(node, parents)
        constant = _resolve_caller(node, func)
        if constant is None or constant.value not in isolated:
            continue
        caller = constant.value
        resolved.add(id(constant))
        seen.add(caller)
        where = f"{caller}@{node.lineno}"
        if callee == "create_session":
            if node.args or _kw(node, "initial_prompt") is not None:
                violations.append(f"{where}: initial prompt")
            continue
        prompt = _prompt(node, callee or "")
        if not (isinstance(prompt, ast.Constant) and prompt.value == _PROBE_PROMPT):
            violations.append(f"{where}: prompt")
        awaited = parents.get(node)
        holder = parents.get(awaited) if isinstance(awaited, ast.Await) else None
        if isinstance(holder, ast.Expr):
            continue
        if (
            isinstance(holder, ast.Assign) and len(holder.targets) == 1
            and isinstance(holder.targets[0], ast.Name) and func is not None
            and _only_emptiness_reads(func, holder.targets[0].id, parents)
        ):
            continue
        violations.append(f"{where}: reads response")
    if check_strays:
        for constant in tags:
            if id(constant) in resolved:
                continue
            holder = parents.get(constant)
            if isinstance(holder, ast.keyword) and holder.arg == "phase":
                continue
            violations.append(f"{constant.value}@{constant.lineno}: unresolved tag")
    return violations, seen


# Registries that name every caller as data, never at an SDK call site.
_TAG_REGISTRIES = frozenset({
    _OWNER, _MAESTRO / "call_policy.py", _MAESTRO / "cost_tracking.py",
})


def test_isolation_proof_over_maestro() -> None:
    violations: list[str] = []
    seen: set[str] = set()
    for path, tree in _maestro_trees():
        found, tags = _isolation_violations(
            tree, _ISOLATED, check_strays=path not in _TAG_REGISTRIES,
        )
        violations += [f"{path.name}:{v}" for v in found]
        seen |= tags
    assert violations == []
    assert seen == set(_ISOLATED)


def _scan(src: str) -> tuple[list[str], set[str]]:
    return _isolation_violations(ast.parse(src), _ISOLATED)


def test_isolation_fires_on_parsed_response() -> None:
    src = (
        "async def f():\n"
        "    result = await query('Reply with OK.', caller='smoke_probe')\n"
        "    return json.loads(result.response)\n"
    )
    violations, _ = _scan(src)
    assert violations == ["smoke_probe@2: reads response"]


@pytest.mark.parametrize(
    ("src", "line"),
    [
        (
            "async def outer():\n"
            "    r = None\n"
            "    async def inner():\n"
            "        nonlocal r\n"
            "        r = await query('Reply with OK.', caller='smoke_probe')\n"
            "    return json.loads(r.response)\n",
            5,
        ),
        (
            "R = None\n"
            "async def inner():\n"
            "    global R\n"
            "    R = await query('Reply with OK.', caller='smoke_probe')\n"
            "def reader():\n"
            "    return json.loads(R.response)\n",
            4,
        ),
    ],
)
def test_isolation_fires_on_escaping_result_name(src: str, line: int) -> None:
    violations, _ = _scan(src)
    assert violations == [f"smoke_probe@{line}: reads response"]


def test_isolation_fires_on_other_prompt() -> None:
    src = (
        "async def f():\n"
        "    await query('Summarise', options=QueryOptions(caller='startup_probe'))\n"
    )
    violations, _ = _scan(src)
    assert violations == ["startup_probe@2: prompt"]


def test_isolation_fires_through_options_name() -> None:
    src = (
        "async def f():\n"
        "    opts = QueryOptions(caller='warning_hold_probe')\n"
        "    result = await query('Reply with OK.', options=opts)\n"
        "    log(result.response)\n"
    )
    violations, seen = _scan(src)
    assert violations == ["warning_hold_probe@3: reads response"]
    assert seen == {"warning_hold_probe"}


def test_isolation_fires_on_session_initial_prompt() -> None:
    src = "async def f():\n    await create_session('hi', caller='smoke_probe')\n"
    violations, _ = _scan(src)
    assert violations == ["smoke_probe@2: initial prompt"]


def test_isolation_accepts_emptiness_check() -> None:
    src = (
        "async def f(session):\n"
        "    result = await query_on_session(session, 'Reply with OK.', caller='smoke_probe')\n"
        "    if not str(result.response).strip():\n"
        "        raise E\n"
        "    assert bool(str(result.response).strip())\n"
        "    opts: QueryOptions = QueryOptions(caller='startup_probe')\n"
        "    await query('Reply with OK.', options=opts)\n"
        "    enter(phase='startup_probe')\n"
    )
    violations, seen = _scan(src)
    assert violations == []
    assert seen == {"smoke_probe", "startup_probe"}


def test_isolation_fires_on_twice_assigned_name() -> None:
    src = (
        "async def f():\n"
        "    opts = QueryOptions(caller='startup_probe')\n"
        "    opts = QueryOptions(caller='startup_probe')\n"
        "    r = await query('Summarise', options=opts)\n"
        "    return json.loads(r.response)\n"
    )
    violations, seen = _scan(src)
    assert violations == [
        "startup_probe@2: unresolved tag", "startup_probe@3: unresolved tag",
    ]
    assert seen == set()


@pytest.mark.parametrize(
    ("src", "expected"),
    [
        (
            "async def f(base):\n"
            "    r = await query('Summarise', options=replace(base, caller='smoke_probe'))\n"
            "    return r.response\n",
            ["smoke_probe@2: unresolved tag"],
        ),
        (
            "_C = 'smoke_probe'\n"
            "async def f():\n"
            "    r = await query('Summarise', caller=_C)\n"
            "    return r.response\n",
            ["smoke_probe@1: unresolved tag"],
        ),
        (
            "async def f():\n"
            "    opts = QueryOptions(caller='smoke_probe')\n"
            "    opts += 1\n"
            "    await query('Summarise', options=opts)\n",
            ["smoke_probe@2: unresolved tag"],
        ),
        (
            "async def f():\n"
            "    opts: QueryOptions = QueryOptions(caller='startup_probe')\n"
            "    r = await query('Summarise', options=opts)\n"
            "    return r.response\n",
            ["startup_probe@3: prompt", "startup_probe@3: reads response"],
        ),
    ],
    ids=["replace", "module-constant", "augmented-name", "annotated-name"],
)
def test_isolation_fails_closed(src: str, expected: list[str]) -> None:
    violations, _ = _scan(src)
    assert violations == expected


def test_isolation_fires_on_strip_value_used() -> None:
    src = (
        "async def f():\n"
        "    result = await query('Reply with OK.', caller='smoke_probe')\n"
        "    return json.loads(str(result.response).strip())\n"
    )
    violations, _ = _scan(src)
    assert violations == ["smoke_probe@2: reads response"]


def test_isolation_strays_unchecked_for_registries_and_non_sdk_calls() -> None:
    src = (
        "opts = QueryOptions(caller='startup_probe')\n"
        "query('x', options=opts)\n"
        "other('x', caller='startup_probe')\n"
        "(lambda: 0)()\n"
    )
    violations, seen = _isolation_violations(
        ast.parse(src), _ISOLATED, check_strays=False,
    )
    assert violations == []
    assert seen == set()


def test_is_truth_test_rejects_none() -> None:
    assert _is_truth_test(None, {}) is False


# ── seam (AC5) ───────────────────────────────────────────────────────────


class _Session:
    """A session double whose ``__dict__`` takes provenance tags."""


def _mock_provider(capabilities: Any) -> MagicMock:
    mock = MagicMock()
    mock.capabilities = capabilities
    mock.query = AsyncMock(return_value=QueryResult(response="ok"))
    mock.create_session = AsyncMock(side_effect=lambda *a, **k: _Session())
    return mock


@pytest.fixture(autouse=True)
def _tool_surface_config() -> None:
    sdk_mod.configure_tool_surface_config(Config())


@pytest.fixture
def anthropic_provider() -> Iterator[MagicMock]:
    mock = _mock_provider(AnthropicProvider.capabilities)
    with patch("maestro.providers.registry.get_phase_provider", return_value=mock):
        yield mock


def _sent(mock: AsyncMock) -> QueryOptions:
    options: QueryOptions = mock.await_args.kwargs["options"]
    return options


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("caller", "expected"),
    [("planner", ["project"]), ("propose_plan", ["project"]), ("startup_probe", [])],
)
async def test_query_seam_stamps_declared(
    anthropic_provider: MagicMock, caller: str, expected: list[str],
) -> None:
    await sdk_mod.query("p", options=QueryOptions(caller=caller))
    assert _sent(anthropic_provider.query).setting_sources == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("caller", "expected"),
    [("run_session", ["project"]), ("propose_plan", ["project"]), ("smoke_probe", [])],
)
async def test_create_session_seam_stamps_declared(
    anthropic_provider: MagicMock, caller: str, expected: list[str],
) -> None:
    await sdk_mod.create_session(options=QueryOptions(tools=[], caller=caller))
    assert _sent(anthropic_provider.create_session).setting_sources == expected


@pytest.mark.asyncio
async def test_seam_overwrites_caller_value(anthropic_provider: MagicMock) -> None:
    await sdk_mod.query(
        "p", options=QueryOptions(caller="planner", setting_sources=["user"]),
    )
    assert _sent(anthropic_provider.query).setting_sources == ["project"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "capabilities",
    [cli_paced.CliPacedProvider.capabilities, MagicMock()],
    ids=["incapable", "bare-mock"],
)
async def test_seam_sends_none_to_non_capable(capabilities: Any) -> None:
    mock = _mock_provider(capabilities)
    with patch("maestro.providers.registry.get_phase_provider", return_value=mock):
        await sdk_mod.query("p", options=QueryOptions(caller="planner"))
    assert _sent(mock.query).setting_sources is None


@pytest.mark.asyncio
async def test_unregistered_caller_refused_by_policy_first(
    anthropic_provider: MagicMock,
) -> None:
    with pytest.raises(ValueError, match="call_policy:"):
        await sdk_mod.query("p", options=QueryOptions(caller="nope"))
    anthropic_provider.query.assert_not_awaited()


@pytest.mark.asyncio
async def test_undeclared_caller_raises_value_error(
    anthropic_provider: MagicMock,
) -> None:
    trimmed = {k: v for k, v in CALLER_SETTING_SOURCES.items() if k != "planner"}
    with (
        patch.object(setting_sources, "CALLER_SETTING_SOURCES", trimmed),
        pytest.raises(ValueError, match="setting_sources: caller 'planner'"),
    ):
        await sdk_mod.query("p", options=QueryOptions(caller="planner"))
    anthropic_provider.query.assert_not_awaited()


def test_resolver_refuses_none_caller() -> None:
    with pytest.raises(ValueError, match="setting_sources: caller None"):
        resolve_setting_sources(QueryOptions(), AnthropicProvider.capabilities)


# ── forwarding (AC6) ─────────────────────────────────────────────────────


@pytest.mark.parametrize("value", [["project"], []])
def test_build_sdk_options_forwards(value: list[str]) -> None:
    sdk_opts, _ = sdk_mod._build_sdk_options(QueryOptions(setting_sources=value), None)
    assert sdk_opts["setting_sources"] == value


def test_build_sdk_options_omits_none() -> None:
    sdk_opts, _ = sdk_mod._build_sdk_options(QueryOptions(), None)
    assert "setting_sources" not in sdk_opts


# ── provenance (AC7) ─────────────────────────────────────────────────────


def _result_msg(result: str) -> ResultMessage:
    return ResultMessage(
        subtype="success", duration_ms=1, duration_api_ms=1, is_error=False,
        num_turns=1, session_id="s", total_cost_usd=0.0, usage={}, result=result,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("caller", "expected", "header"),
    [("startup_probe", [], "setting_sources=none"),
     ("planner", ["project"], "setting_sources=project")],
)
async def test_query_provenance_carries_declared(
    mem_fs: dict[str, str], caller: str, expected: list[str], header: str,
) -> None:
    sdk_mod.configure_sdk_logging(_SDK_DIR)
    sdk_mod.configure_sdk_transcripts(True)

    async def gen(**kwargs: Any) -> Any:
        yield _result_msg("ok")

    with patch("maestro.sdk._query", side_effect=gen):
        await sdk_mod.query("Reply with OK.", options=QueryOptions(caller=caller))
    records = [
        transcript.parse(text) for key, text in mem_fs.items()
        if key.startswith(str(_SDK_DIR)) and key.endswith(".jsonl")
    ]
    assert len(records) == 1
    record = records[0]
    assert record is not None
    assert record.setting_sources == expected
    logs_text = "".join(v for k, v in mem_fs.items() if k.endswith(".log"))
    assert header in logs_text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("caller", "expected"), [("run_session", ["project"]), ("smoke_probe", [])],
)
async def test_create_session_provenance_tag(caller: str, expected: list[str]) -> None:
    client = MagicMock()
    client.connect = AsyncMock()
    with patch("maestro.sdk.ClaudeSDKClient", side_effect=lambda **_: client):
        await sdk_mod.create_session(
            system="sys", options=QueryOptions(tools=[], caller=caller),
        )
    tag = client.__dict__[sdk_mod._SESSION_PROVENANCE_ATTR]
    assert tag[0] == hashlib.sha256(b"sys").hexdigest()
    assert tag[2] == expected


# ── capabilities and cli_paced (AC8, AC9) ────────────────────────────────


def test_provider_declarations() -> None:
    assert AnthropicProvider.capabilities.setting_sources is True
    assert cli_paced.CliPacedProvider.capabilities.setting_sources is False


@pytest.mark.parametrize("env_name", [None, "production"])
def test_setting_sources_never_a_phase_requirement(env_name: str | None) -> None:
    configs = [Config()] if env_name is None else [
        build_config_via_pydantic(_REPO_ROOT, env_name=env_name),
    ]
    for cfg in configs:
        for phase in SDK_PHASE_NAMES:
            assert "setting_sources" not in required_capabilities_for_phase(phase, cfg)


@pytest.mark.parametrize("value", [["project"], []])
def test_cli_paced_refuses_setting_sources(value: list[str]) -> None:
    with pytest.raises(NotImplementedError, match="setting_sources"):
        cli_paced._reject_unsupported_options(QueryOptions(setting_sources=value))


def test_cli_paced_passes_none() -> None:
    assert cli_paced._reject_unsupported_options(QueryOptions(caller="planner")) is None


def test_cli_command_has_no_setting_sources_token() -> None:
    command = cli_paced._build_cli_command(QueryOptions(caller="planner"))
    assert not any("--setting-sources" in token for token in command)


def test_capabilities_fields_default_required() -> None:
    with pytest.raises(TypeError):
        Capabilities(  # type: ignore[call-arg]
            sessions=True, in_process_tools=True, remote_mcp=True,
            extended_thinking=True, long_context=True, structured_output=True,
            usage_metering=True, streaming=True,
        )


# ── tracked settings pin (AC10) ──────────────────────────────────────────


def _settings_violations(obj: object) -> list[str]:
    if not isinstance(obj, dict):
        return ["not an object"]
    return sorted(key for key in ("hooks", "permissions") if key in obj)


def test_tracked_settings_carry_no_hooks_or_permissions() -> None:
    text = (_REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8")
    assert _settings_violations(json.loads(text)) == []


@pytest.mark.parametrize(
    ("obj", "expected"),
    [({"hooks": {}}, ["hooks"]),
     ({"permissions": {"allow": []}}, ["permissions"]),
     ([], ["not an object"])],
)
def test_settings_predicate_fires(obj: object, expected: list[str]) -> None:
    assert _settings_violations(obj) == expected


# ── sole owner (AC11) ────────────────────────────────────────────────────


def _setting_sources_keyword_sites(tree: ast.AST) -> list[int]:
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and _callee(node) in {"QueryOptions", "replace"}
        and _kw(node, "setting_sources") is not None
    ]


def test_sole_owner_of_setting_sources_keyword() -> None:
    offenders = [
        f"{path.relative_to(_REPO_ROOT)}:{line}"
        for path, tree in _maestro_trees()
        if path != _OWNER
        for line in _setting_sources_keyword_sites(tree)
    ]
    assert offenders == []
    [owner_tree] = [tree for path, tree in _maestro_trees() if path == _OWNER]
    owner_sites = _setting_sources_keyword_sites(owner_tree)
    assert len(owner_sites) == 1


@pytest.mark.parametrize(
    "src",
    ["QueryOptions(caller='planner', setting_sources=[])",
     "replace(options, setting_sources=['user'])",
     "dataclasses.replace(options, setting_sources=['user'])"],
)
def test_sole_owner_scan_fires(src: str) -> None:
    assert _setting_sources_keyword_sites(ast.parse(src)) == [1]


# ── source budget (AC12) ─────────────────────────────────────────────────


def test_sdk_stays_under_split_due() -> None:
    assert encoded_tool_result_size(_MAESTRO / "sdk.py") < SPLIT_DUE
