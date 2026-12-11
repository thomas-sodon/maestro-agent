"""The planner and critics are framed by ``OBJECTIVE_PROMPT`` alone (proposal 162 step 2).

``maestro/planning/framing.py`` owns the scoped exception to "identity context
in every call": the planner and critic callers carry no identity slab. These
tests pin the owner, the wiring at every call site (an AST walker over
``maestro/**``), the provenance stamp, and the outward prompt wording.
"""

from __future__ import annotations

import ast
import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import tree_retrieval
from maestro.call_policy import evolution_slot_system
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.planning import framing
from maestro.planning.framing import PLANNER_FRAMED_CALLERS, planner_system
from maestro.prompts.defaults import (
    _OBJECTIVE_DISCIPLINE,
    IDENTITY_SLAB,
    OBJECTIVE_PROMPT,
    claude_md_guidance,
)
from maestro.prompts.plan_critic import CRITIC_LENSES
from maestro.sdk import _IDENTITY_SLAB_MARKER, _call_provenance
from tests.conftest import MockQueryResult
from tests.live.scenario_pack import objective_only_framing
from tests.support.gap_fuel import GAP

FAKE_DIR = Path("/fake/planner_framing")
_REPO = Path("/repo-framing")
_MAESTRO_ROOT = Path(__file__).resolve().parent.parent / "maestro"

_PLAN_JSON = json.dumps({
    "multi_pr": False,
    "title": "One focused change",
    "category": "capability",
    "priority": "capability",
    "rationale": "Fits one PR",
    "proposed_changes": ["Edit maestro/foo.py and add a test to verify it"],
    "acceptance_criteria": ["foo() returns 1"],
    "files_affected": ["maestro/foo.py"],
    "expected_impact": "Forward",
})


def _engine(config: Config | None = None) -> EvolutionEngine:
    c = Consciousness(FAKE_DIR)
    c.load_self_model()
    return EvolutionEngine(
        Memory(FAKE_DIR), c, Journal(FAKE_DIR), NullNotifier(),
        issues=IssueTracker(github_repo=None),
        github_repo="owner/repo",
        config=config or Config(),
    )


@dataclass
class _Seam:
    create: AsyncMock
    turn: AsyncMock


@pytest.fixture
def seam() -> Iterator[_Seam]:
    """Patch the ``call_policy`` session seam every single-use call goes through."""
    result = MockQueryResult(response=_PLAN_JSON)
    s = _Seam(
        create=AsyncMock(return_value=MagicMock(name="single_use_session")),
        turn=AsyncMock(return_value=result),
    )
    with patch("maestro.call_policy.create_session", s.create), patch(
        "maestro.call_policy.query_on_session", s.turn,
    ), patch("maestro.call_policy.disconnect_session", AsyncMock()):
        yield s


def _sent_prompt(s: _Seam) -> str:
    return str(s.turn.call_args.args[1])


# --- AC1: the systems the planner sends --------------------------------------


@pytest.mark.asyncio
async def test_propose_plan_sends_objective_prompt_only(
    mem_fs: dict[str, str], seam: _Seam,
) -> None:
    await _engine().propose_plan(gap=GAP)
    system = seam.create.call_args.kwargs["system"]
    assert system == OBJECTIVE_PROMPT
    assert _IDENTITY_SLAB_MARKER not in system


@pytest.mark.asyncio
@pytest.mark.parametrize("gap_pinned", [True, False])
async def test_propose_plan_chain_sends_objective_prompt_only(
    mem_fs: dict[str, str], seam: _Seam, gap_pinned: bool,
) -> None:
    await _engine().propose_plan_chain("an intent", gap_pinned=gap_pinned)
    system = seam.create.call_args.kwargs["system"]
    assert system == OBJECTIVE_PROMPT
    assert _IDENTITY_SLAB_MARKER not in system


@pytest.mark.asyncio
async def test_grounded_reread_both_calls_send_objective_prompt(
    mem_fs: dict[str, str], seam: _Seam,
) -> None:
    """The grounded re-read re-prompt carries the same framing as the first call."""
    mem_fs[str(_REPO / "maestro/foo.py")] = "def foo():\n    return 1\n"
    e = _engine(Config(grounded_planning_enabled=True, workspace=_REPO))
    e._vcs = MagicMock()
    e._vcs.tracked_paths.return_value = frozenset({"maestro/foo.py"})
    receipt = tree_retrieval.TreeReadReceipt()
    real_build = tree_retrieval.build_bounded_tree_tool_set

    def _spy(view: tree_retrieval.TreeView, **kwargs: object) -> object:
        registry, _ = real_build(view, **kwargs)  # type: ignore[arg-type]
        return registry, receipt

    with patch.object(tree_retrieval, "build_bounded_tree_tool_set", _spy):
        await e.propose_plan(gap=GAP, tree_reads=True)
    assert seam.create.await_count == 2
    systems = [call.kwargs["system"] for call in seam.create.await_args_list]
    assert systems == [OBJECTIVE_PROMPT, OBJECTIVE_PROMPT]


@pytest.mark.asyncio
async def test_curate_keeps_identity_slab(mem_fs: dict[str, str]) -> None:
    """Inverse control: curate is not planner-framed and keeps its slab."""
    target = EvolutionPlan(
        plan_id="cur-1", title="Old plan",
        category="capability", rationale="why", proposed_changes=["c"],
        files_affected=["maestro/agent.py"], expected_impact="x",
        priority="capability", status="pending_review",
        created_at="2026-01-01T00:00:00Z",
    )
    create = AsyncMock(return_value=MagicMock(name="single_use_session"))
    turn = AsyncMock(return_value=MockQueryResult(response=json.dumps({"action": "keep"})))
    with patch("maestro.call_policy.create_session", create), patch(
        "maestro.call_policy.query_on_session", turn,
    ), patch("maestro.call_policy.disconnect_session", AsyncMock()), patch(
        "maestro.evolution.select_curation_target", return_value=target,
    ):
        await _engine().curate_pending_plans()
    system = create.call_args.kwargs["system"]
    assert system == evolution_slot_system(IDENTITY_SLAB)
    assert _IDENTITY_SLAB_MARKER in system


# --- AC2: the framing owner --------------------------------------------------


def test_planner_framed_callers_membership() -> None:
    expected = frozenset({"propose_plan", "propose_plan_chain", "plan_author"}) | frozenset(
        lens.caller for lens in CRITIC_LENSES
    )
    assert expected == PLANNER_FRAMED_CALLERS


@pytest.mark.parametrize("caller", sorted(PLANNER_FRAMED_CALLERS))
def test_planner_system_returns_objective_prompt(caller: str) -> None:
    assert planner_system(caller) == OBJECTIVE_PROMPT


@pytest.mark.parametrize("caller", ["curate_pending_plans", "execute_step"])
def test_planner_system_refuses_other_callers(caller: str) -> None:
    with pytest.raises(ValueError, match="not planner-framed"):
        planner_system(caller)


def test_framing_module_imports_only_prompt_modules() -> None:
    tree = ast.parse(Path(framing.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            assert node.module is not None
            for alias in node.names:
                imported.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
    assert imported == {
        "maestro.prompts.plan_critic", "maestro.prompts.defaults.OBJECTIVE_PROMPT",
    }


# --- AC3: the provenance stamp -----------------------------------------------


def test_call_provenance_objective_prompt_has_no_slab() -> None:
    sha = hashlib.sha256(OBJECTIVE_PROMPT.encode("utf-8")).hexdigest()
    assert _call_provenance(OBJECTIVE_PROMPT, None) == (sha, False, None)


def test_call_provenance_slot_system_has_slab() -> None:
    assert _call_provenance(evolution_slot_system(IDENTITY_SLAB), None)[1] is True


# --- AC4: every planner-framed call site binds planner_system ----------------

_CALL_NAMES = frozenset({"single_use_call", "query", "create_session"})


def _func_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _str_value(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _keyword(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _options_caller(call: ast.Call) -> str | None:
    """A ``QueryOptions(caller=...)`` literal anywhere in *call*'s arguments."""
    for arg in [*call.args, *(k.value for k in call.keywords)]:
        for sub in ast.walk(arg):
            if (
                isinstance(sub, ast.Call)
                and _func_name(sub.func) == "QueryOptions"
                and _str_value(_keyword(sub, "caller")) is not None
            ):
                return _str_value(_keyword(sub, "caller"))
    return None


def _site_caller_and_system(call: ast.Call) -> tuple[str | None, ast.expr | None] | None:
    name = _func_name(call.func)
    if name == "WorkflowNode":
        caller = _str_value(_keyword(call, "caller"))
        if caller is None and len(call.args) > 1:
            caller = _str_value(call.args[1])
        system = _keyword(call, "system")
        if system is None and len(call.args) > 3:
            system = call.args[3]
        return caller, system
    if name in _CALL_NAMES:
        # ``query`` / ``create_session`` take the prompt first, so a literal
        # prompt must not hide a planner caller: test every candidate.
        candidates = [
            _str_value(call.args[0]) if call.args else None,
            _str_value(_keyword(call, "caller")),
            _options_caller(call),
        ]
        planner = [c for c in candidates if c in PLANNER_FRAMED_CALLERS]
        caller = planner[0] if planner else next((c for c in candidates if c), None)
        return caller, _keyword(call, "system")
    return None


def _planner_system_violations(source: str) -> tuple[int, list[str]]:
    """``(planner-framed sites, violations)`` for one module's *source*."""
    sites = 0
    violations: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        found = _site_caller_and_system(node)
        if found is None or found[0] not in PLANNER_FRAMED_CALLERS:
            continue
        sites += 1
        system = found[1]
        if not (isinstance(system, ast.Call) and _func_name(system.func) == "planner_system"):
            violations.append(f"line {node.lineno}: {found[0]}")
    return sites, violations


def test_every_planner_framed_site_uses_planner_system() -> None:
    sites = 0
    violations: list[str] = []
    for path in sorted(_MAESTRO_ROOT.rglob("*.py")):
        n, v = _planner_system_violations(path.read_text(encoding="utf-8"))
        sites += n
        violations.extend(f"{path.name} {item}" for item in v)
    assert violations == []
    assert sites >= 3


@pytest.mark.parametrize(
    "source",
    [
        "async def f(identity):\n"
        "    await single_use_call('propose_plan', 'p', system=evolution_slot_system(identity))\n",
        "node = WorkflowNode('n1', 'plan_critic_premise', 'p', system=OBJECTIVE_PROMPT)\n",
        'node = WorkflowNode("n", "plan_critic_needed", "p", system=OBJECTIVE_PROMPT + slab)\n',
        "async def f():\n"
        "    await query('Reply OK', options=QueryOptions(caller='propose_plan'), system=X)\n",
    ],
    ids=["single_use_call", "workflow_node", "workflow_node_binop", "query_literal_prompt"],
)
def test_planner_system_walker_negative_controls(source: str) -> None:
    sites, violations = _planner_system_violations(source)
    assert sites == 1
    assert len(violations) == 1


def test_planner_system_walker_accepts_options_caller() -> None:
    source = (
        "async def f():\n"
        "    await create_session(options=QueryOptions(caller='propose_plan'),\n"
        "                         system=planner_system('propose_plan'))\n"
        "    await query('p', options=QueryOptions(caller='other'))\n"
        "    WorkflowNode(node_id='n', caller='plan_critic_needed', prompt='p',\n"
        "                 system=planner_system('plan_critic_needed'))\n"
        "    other.run()\n"
        "    (lambda: 1)()\n"
    )
    assert _planner_system_violations(source) == (2, [])


# --- AC5: the objective prompt -----------------------------------------------


@pytest.mark.parametrize(
    "phrase",
    ["Only declare limitations", "self-directed task", "identity-prompt budget", "metaphysical"],
)
def test_objective_prompt_drops_limitations_paragraph(phrase: str) -> None:
    assert phrase not in OBJECTIVE_PROMPT


@pytest.mark.parametrize(
    "phrase",
    [
        "Before you mint an evolution proposal, first name the specific shipped",
        "You are Maestro",
        "under human approval",
        "Thomas for approval",
    ],
)
def test_objective_prompt_keeps_its_anchors(phrase: str) -> None:
    assert phrase in OBJECTIVE_PROMPT


def test_objective_discipline_is_collision_naming_only() -> None:
    assert _OBJECTIVE_DISCIPLINE.startswith("Before you mint")
    assert OBJECTIVE_PROMPT.endswith(_OBJECTIVE_DISCIPLINE)


# --- AC6: outward prompt wording ---------------------------------------------


@pytest.mark.asyncio
async def test_propose_plan_prompt_is_outward(mem_fs: dict[str, str], seam: _Seam) -> None:
    await _engine().propose_plan(gap=GAP)
    prompt = _sent_prompt(seam)
    assert "your own code" not in prompt
    assert "self-improvement" not in prompt


@pytest.mark.asyncio
async def test_propose_plan_chain_prompt_is_outward(
    mem_fs: dict[str, str], seam: _Seam,
) -> None:
    await _engine().propose_plan_chain("an intent")
    assert "Propose your next self-improvement" not in _sent_prompt(seam)


def test_claude_md_mandate_is_outward() -> None:
    text = claude_md_guidance(True)
    assert "your self-documentation" not in text
    assert "what you are" not in text
    assert "MUST update CLAUDE.md" in text
    assert "Core Modules table" in text


# --- AC15: the live oracle ---------------------------------------------------

_OBJECTIVE_SHA = hashlib.sha256(OBJECTIVE_PROMPT.encode("utf-8")).hexdigest()


def test_objective_only_framing_missing_record() -> None:
    assert objective_only_framing(None) is False


def test_objective_only_framing_slab_present() -> None:
    record = SimpleNamespace(identity_slab_present=True, system_sha256=_OBJECTIVE_SHA)
    assert objective_only_framing(record) is False


def test_objective_only_framing_wrong_sha() -> None:
    record = SimpleNamespace(identity_slab_present=False, system_sha256="0" * 64)
    assert objective_only_framing(record) is False


def test_objective_only_framing_matches() -> None:
    record: Any = SimpleNamespace(identity_slab_present=False, system_sha256=_OBJECTIVE_SHA)
    assert objective_only_framing(record) is True
