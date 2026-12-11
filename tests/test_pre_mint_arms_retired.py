"""The superseded pre-mint arms are retired (proposal 165 step 2).

``admit_mint`` is the one zero-SDK door deciding reviewable WIP before any
priced mint. The proposal-120 pre-mint generation gate, the zero-SDK
backlog mirror, the submission door's admission and submit-block arms with
their ``exempt_saturation`` escape hatch, and the proposal-118 scope slicer
with its gap-pin helpers were deleted with their config keys, flag-registry
entries, overlay lines and structural guard. The scope gate keeps its one
in-place rewrite (``_replan_for_scope``); the near-restatement guards stay.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect
import logging
import pkgutil
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pydantic
import pytest

import maestro
from maestro import evolution_submission
from maestro import memory as memory_module
from maestro.agent import MaestroAgent
from maestro.config import Config
from maestro.config_settings import _LoopSettings, build_config_via_pydantic
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine, EvolutionProposal
from maestro.evolution_fuel import EvolutionFuel, FuelSelection
from maestro.evolution_submission import SUPERSEDED_BY_PROPOSAL_PREFIX, gap_plan_disposition
from maestro.flag_lifecycle import (
    CUTOVER_FLAGS,
    EXPERIMENTAL_FLAGS,
    PROD_ONLY_CANARIES,
    find_stage_violations,
)
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.loop import implementation, self_health
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from maestro.sdk import ErrorCategory, SDKError
from tests.structural_guards import (
    _PRE_MINT_SATURATION_ARMS,
    CHOKEPOINT_GUARDS,
    RETIRED_CONCEPTS,
    RETIRED_GUARDS,
    retired_concept_hits,
)
from tests.support.gap_fuel import make_fuel
from tests.support.structural_guard import (
    CoOccurrenceRequirement,
    assert_co_occurrence,
    call_in_set_detector,
    symbols_defined_in,
)

FAKE_DIR = Path("/fake/pre_mint_retired")
_REPO = Path(__file__).resolve().parent.parent

_DELETED_CONFIG = frozenset({
    "pre_mint_generation_gate_enabled",
    "generation_admission_enabled",
    "generation_admission_theme_fraction",
    "generation_admission_window",
    "loop_pending_plan_submit_block_threshold",
})
_DELETED_TOML = frozenset({
    "pre_mint_generation_gate_enabled",
    "generation_admission_enabled",
    "generation_admission_theme_fraction",
    "generation_admission_window",
    "pending_plan_submit_block_threshold",
})
_BUDGET = "maestro:source_budget:maestro/a.py"


def _plan(i: int, status: str = "pending_review", **over: Any) -> EvolutionPlan:
    # Disjoint vocabulary per plan so no restatement or cluster guard fires.
    words = " ".join(f"w{i}x{j}" for j in range(6))
    return EvolutionPlan(
        plan_id=f"p{i}", title=f"t{i} {words}", category="maintenance",
        rationale=f"r{i} {words}", proposed_changes=[f"c{i} {words}"],
        files_affected=[], expected_impact="e", status=status,
        created_at="2026-11-01T00:00:00Z", **over,
    )


def _engine() -> tuple[EvolutionEngine, Memory, AsyncMock]:
    c = Consciousness(FAKE_DIR)
    c.load_self_model()
    m = Memory(FAKE_DIR)
    e = EvolutionEngine(
        m, c, Journal(FAKE_DIR), NullNotifier(),
        issues=IssueTracker(github_repo=None), config=Config(),
    )
    notify = AsyncMock()
    e._notifier = MagicMock()
    e._notifier.notify_plan_for_review = notify
    return e, m, notify


# --- AC1: the deleted symbols ------------------------------------------------


def test_deleted_symbols_absent() -> None:
    # ``pkgutil`` over the package's own path, not ``find_spec``: an editable
    # install of a sibling checkout can resolve a module this tree deleted.
    assert "generation_gate" not in {m.name for m in pkgutil.iter_modules(maestro.__path__)}
    assert (_REPO / "maestro" / "generation_gate.py").exists() is False
    assert hasattr(MaestroAgent, "_pre_mint_generation_verdict") is False
    assert hasattr(MaestroAgent, "_slice_scope_rejected_plan") is False
    assert hasattr(implementation, "_slice_scope_rejected_plan") is False
    assert hasattr(self_health, "_live_backlog_saturated") is False
    assert hasattr(EvolutionEngine, "gap_issue_bypasses_gates") is False
    assert hasattr(EvolutionEngine, "is_open_gap_issue") is False
    assert callable(MaestroAgent._replan_for_scope)
    assert callable(implementation._replan_for_scope)


# --- AC2: config keys --------------------------------------------------------


def test_config_keys_deleted() -> None:
    assert {f.name for f in dataclasses.fields(Config)} & _DELETED_CONFIG == set()
    names = set(_LoopSettings.model_fields)
    aliases = {f.alias for f in _LoopSettings.model_fields.values() if f.alias}
    assert names & _DELETED_CONFIG == set()
    assert aliases & _DELETED_TOML == set()


# The shipped base, read at import (before ``mem_fs`` patches I/O), so the
# negative control differs from a valid config by the one stale key only.
_BASE_TOML = (_REPO / "maestro.toml").read_text(encoding="utf-8")


def test_stale_overlay_key_rejected(mem_fs: dict[str, str]) -> None:
    config_dir = Path("/fake/stale_overlay")
    mem_fs[str(config_dir / "maestro.toml")] = _BASE_TOML
    assert isinstance(build_config_via_pydantic(config_dir, env_name=None), Config)
    assert _BASE_TOML.count("\n[loop]\n") == 1
    mem_fs[str(config_dir / "maestro.toml")] = _BASE_TOML.replace(
        "\n[loop]\n", "\n[loop]\npre_mint_generation_gate_enabled = true\n",
    )
    with pytest.raises(pydantic.ValidationError) as exc:
        build_config_via_pydantic(config_dir, env_name=None)
    # A partial [loop] also fails on missing fields; pin the extra-key error.
    assert any(
        e["type"] == "extra_forbidden" and e["loc"] == ("pre_mint_generation_gate_enabled",)
        for e in exc.value.errors()
    )


# --- AC3: overlay parity -----------------------------------------------------


@pytest.mark.timeout(15)
def test_repo_overlays_carry_no_deleted_key() -> None:
    overlays = sorted(_REPO.glob("maestro*.toml"))
    names = {p.name for p in overlays}
    assert {"maestro.toml", "maestro.production.toml", "maestro.development.toml"} <= names
    for path in overlays:
        text = path.read_text(encoding="utf-8")
        loop = tomllib.loads(text).get("loop", {})
        assert set(loop) & _DELETED_TOML == set()
        for key in _DELETED_TOML:
            assert key not in text
    for env in ("production", "development"):
        assert isinstance(build_config_via_pydantic(_REPO, env_name=env), Config)


# --- AC4: flag registries ----------------------------------------------------


@pytest.mark.timeout(15)
def test_flag_registries_drop_retired_flags() -> None:
    retired = {"pre_mint_generation_gate_enabled", "generation_admission_enabled"}
    assert {f.flag for f in EXPERIMENTAL_FLAGS} & retired == set()
    assert {f.flag for f in PROD_ONLY_CANARIES} & retired == set()
    assert {f.flag for f in CUTOVER_FLAGS} & retired == set()
    defined = symbols_defined_in(_REPO / "maestro")
    assert find_stage_violations(CUTOVER_FLAGS, defined) == []


# --- AC5: the retired concept ------------------------------------------------


def test_retired_concept_registered() -> None:
    concept = _PRE_MINT_SATURATION_ARMS
    assert concept in RETIRED_CONCEPTS
    assert concept.name == "pre_mint_saturation_arms"
    assert concept.provenance == (
        "proposal 165 step 2 — admit_mint decides reviewable WIP pre-spend; the "
        "proposal-120 pre-mint gate, the proposal-116 admission arm, the "
        "submit-block, the red-gate saturation exemption and the proposal-118 "
        "scope-rejection slicer are deleted"
    )
    assert concept.identifiers == frozenset({
        "may_mint_plan", "GenerationVerdict", "_pre_mint_generation_verdict",
        "_slice_scope_rejected_plan", "_live_backlog_saturated",
        "gap_issue_bypasses_gates", "pre_mint_generation_gate_enabled",
        "generation_admission_enabled", "generation_admission_theme_fraction",
        "generation_admission_window", "loop_pending_plan_submit_block_threshold",
        "pending_plan_submit_block_threshold", "exempt_saturation",
    })
    assert set(concept.prose) == {
        *_DELETED_TOML, "_slice_scope_rejected_plan", "_pre_mint_generation_verdict",
    }
    assert concept.keyword_args == frozenset()
    assert concept.literals == frozenset()
    assert concept.exempt_modules == frozenset()
    assert concept.exempt_literal_sites == ()


@pytest.mark.parametrize(
    "snippet",
    [
        "async def f(ev, p):\n    await ev.submit_for_review(p, exempt_saturation=True)\n",
        "def f(agent):\n    return agent._pre_mint_generation_verdict()\n",
        "def f(cfg):\n    return cfg.loop_pending_plan_submit_block_threshold\n",
        "def f(c):\n    return c.pre_mint_generation_gate_enabled\n",
        "def f():\n    return may_mint_plan(pending_count=1)\n",
        "def f(c):\n    return g(pending_plan_submit_block_threshold=5)\n",
    ],
)
def test_seeded_retired_reference_is_flagged(snippet: str) -> None:
    assert retired_concept_hits(snippet, _PRE_MINT_SATURATION_ARMS, "x.py") != []


def test_clean_submit_is_not_flagged() -> None:
    snippet = "async def f(ev, p):\n    await ev.submit_for_review(p, self_initiated=True)\n"
    assert retired_concept_hits(snippet, _PRE_MINT_SATURATION_ARMS, "x.py") == []


# --- AC6: the retired guard and its restated clamps -------------------------


def test_generation_authority_retired() -> None:
    assert "generation_authority" not in {g.name for g in CHOKEPOINT_GUARDS}
    assert "generation_authority" in {g.name for g in RETIRED_GUARDS}


_ADMISSION_DOMINATES = CoOccurrenceRequirement(
    name="fuelled evolve is dominated by admit_mint",
    module="loop/self_health.py",
    trigger=call_in_set_detector(frozenset({"select_fuel"})),
    companion=call_in_set_detector(frozenset({"admit_mint"})),
    expected_scopes=frozenset({"admitted_evolution_fuel"}),
    allowlist=frozenset(),
    message="fuel selection must be followed by admit_mint in the same scope",
)

_EVOLVE_DOMINATED = CoOccurrenceRequirement(
    name="fuelled evolve is dominated by admission",
    module="agent.py",
    trigger=call_in_set_detector(frozenset({"_evolve_with_fuel", "evolve_with_fuel"})),
    companion=call_in_set_detector(frozenset({"_admitted_evolution_fuel"})),
    expected_scopes=frozenset({"evolve", "_phase_evolve", "_evolve_with_fuel"}),
    allowlist=frozenset({"_evolve_with_fuel"}),
    message="a fuelled evolve must be preceded by _admitted_evolution_fuel",
)

_PRICED_MINT_CALLS = call_in_set_detector(
    frozenset({"propose_plan", "propose_plan_chain", "mint_gap_plan"}),
)

_PRICED_MINTS = CoOccurrenceRequirement(
    name="priced mint sites are locked to evolve_with_fuel",
    module="loop/self_health.py",
    # Lock-only: trigger == companion, so only ``expected_scopes`` bites.
    trigger=_PRICED_MINT_CALLS,
    companion=_PRICED_MINT_CALLS,
    expected_scopes=frozenset({"evolve_with_fuel"}),
    allowlist=frozenset(),
    message="a priced mint outside evolve_with_fuel bypasses admit_mint",
)


def _admitted_evolve_seed(*, evolve_admits: bool = True) -> str:
    admit = "        selection = self._admitted_evolution_fuel(now)\n"
    evolve_admit = admit if evolve_admits else "        selection = None\n"
    return (
        "class A:\n"
        "    async def evolve(self, now):\n"
        + evolve_admit
        + "        await self._evolve_with_fuel(selection, None)\n"
        "    async def _phase_evolve(self, now):\n"
        + admit
        + "        await self._evolve_with_fuel(selection, None)\n"
        "    async def _evolve_with_fuel(self, selection, record):\n"
        "        await evolve_with_fuel(self, selection)\n"
    )


@pytest.mark.timeout(15)
def test_fuelled_evolve_dominated_by_admission() -> None:
    assert_co_occurrence(_EVOLVE_DOMINATED)
    clean = _admitted_evolve_seed()
    assert_co_occurrence(_EVOLVE_DOMINATED, sources={"agent.py": clean})
    sneak = clean + (
        "    async def sneak(self, selection):\n"
        "        await self._evolve_with_fuel(selection, None)\n"
    )
    with pytest.raises(AssertionError, match="curated set"):
        assert_co_occurrence(_EVOLVE_DOMINATED, sources={"agent.py": sneak})
    unadmitted = _admitted_evolve_seed(evolve_admits=False)
    with pytest.raises(AssertionError, match="never match the companion"):
        assert_co_occurrence(_EVOLVE_DOMINATED, sources={"agent.py": unadmitted})


@pytest.mark.timeout(15)
def test_fuel_selection_dominated_by_admit_mint() -> None:
    assert_co_occurrence(_ADMISSION_DOMINATES)
    bad = "def admitted_evolution_fuel(agent, now):\n    return select_fuel(agent, None, now)\n"
    with pytest.raises(AssertionError, match="never match the companion"):
        assert_co_occurrence(_ADMISSION_DOMINATES, sources={"loop/self_health.py": bad})


@pytest.mark.timeout(15)
def test_priced_mint_sites_locked() -> None:
    assert_co_occurrence(_PRICED_MINTS)
    bad = (
        "async def evolve_with_fuel(agent, fuel):\n"
        "    await agent.evolution.submit_for_review(await agent.evolution.propose_plan())\n"
        "async def sneak(agent):\n"
        "    await agent.evolution.propose_plan_chain('x')\n"
    )
    with pytest.raises(AssertionError, match="curated set"):
        assert_co_occurrence(_PRICED_MINTS, sources={"loop/self_health.py": bad})


def _priced_propose_calls(source: str) -> list[str]:
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            func = node.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
            if name in {"propose_plan", "propose_plan_chain"}:
                found.append(name)
    return found


def test_no_priced_propose_in_implementation() -> None:
    assert _priced_propose_calls(inspect.getsource(implementation)) == []
    seeded = "async def f(agent):\n    await agent.evolution.propose_plan_chain('x')\n"
    assert _priced_propose_calls(seeded) == ["propose_plan_chain"]


# --- AC7: the door has no saturation arm ------------------------------------


@pytest.mark.asyncio
async def test_door_has_no_saturation_arm(mem_fs: dict[str, str]) -> None:
    e, m, notify = _engine()
    statuses = ("pending_review", "approved", "implemented")
    for i in range(30):
        m.save_evolution_plan(_plan(i, status=statuses[i % 3]))
    candidate = _plan(99, status="pending_review")
    await evolution_submission.submit_for_review(e, candidate, self_initiated=True)
    got = m.get_plan("p99")
    assert got is not None
    assert got.status == "pending_review"
    notify.assert_awaited_once()
    assert [p for p in m.get_all_plans() if p.status == "obsolete"] == []
    written = "\n".join(mem_fs.values())
    assert "submit_block:" not in written
    assert "generation_admission:" not in written


def test_submit_signatures_drop_exempt_saturation() -> None:
    door = inspect.signature(evolution_submission.submit_for_review).parameters
    engine = inspect.signature(EvolutionEngine.submit_for_review).parameters
    chain = inspect.signature(EvolutionEngine.submit_proposal_chain).parameters
    assert "exempt_saturation" not in door
    assert "exempt_saturation" not in engine
    assert "exempt_saturation" not in chain
    assert door["self_initiated"].kind is inspect.Parameter.KEYWORD_ONLY
    assert engine["self_initiated"].kind is inspect.Parameter.KEYWORD_ONLY


# --- AC8: evolve admission ---------------------------------------------------


def _admit(agent: Any, monkeypatch: pytest.MonkeyPatch, fuel: EvolutionFuel) -> Any:
    monkeypatch.setattr(self_health, "run_evolve_prestep", MagicMock(return_value=None))
    monkeypatch.setattr(
        self_health, "select_fuel", MagicMock(return_value=FuelSelection(selected=fuel)),
    )
    agent.issues = MagicMock()
    agent.issues.label_actor.return_value = None
    return self_health.admitted_evolution_fuel(agent, datetime(2026, 12, 1, tzinfo=UTC))


def test_admission_ignores_backlog_depth(
    make_agent: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    agent = make_agent()
    agent.config.evolution_fuel_max_live_mints = 100
    agent._wip_owns_slot = MagicMock(return_value=False)
    for i in range(30):
        agent.memory.save_evolution_plan(_plan(i, issue_number=1000 + i))
    with caplog.at_level(logging.INFO):
        selection = _admit(agent, monkeypatch, make_fuel(43, _BUDGET))
    assert selection is not None
    assert "backlog saturated" not in caplog.text.lower()


def test_wip_primacy_still_refuses(make_agent: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = make_agent()
    agent._wip_owns_slot = MagicMock(return_value=True)
    agent._current_task_focus = MagicMock(return_value="pr")
    record = MagicMock()
    monkeypatch.setattr(self_health, "record_fuel_selection", record)
    assert _admit(agent, monkeypatch, make_fuel(43, _BUDGET)) is None
    assert record.call_args.kwargs["reason"] == "wip-primacy"
    assert record.call_args.kwargs["admitted"] is False


def test_red_gate_bypasses_wip(make_agent: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    agent = make_agent()
    agent._wip_owns_slot = MagicMock(return_value=True)
    assert _admit(agent, monkeypatch, make_fuel()) is not None


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["legacy", "plan_workflow", "chain"])
async def test_evolve_with_fuel_submit_kwargs(make_agent: Any, path: str) -> None:
    agent = make_agent()
    agent.config.plan_workflow_enabled = path == "plan_workflow"
    agent.config.multi_pr_proposals_enabled = path == "chain"
    ev = agent.evolution
    plan = _plan(1)
    ev.mint_gap_plan = AsyncMock(return_value=MintOutcome(MintVerdict.PLAN, plan=plan))
    ev.propose_plan = AsyncMock(return_value=plan)
    proposal = MagicMock(spec=EvolutionProposal)
    ev.propose_plan_chain = AsyncMock(return_value=(proposal, [plan]))
    ev.submit_for_review = AsyncMock()
    ev.submit_proposal_chain = AsyncMock()
    ev._gap_context_inputs = MagicMock(return_value=MagicMock())
    with patch.object(self_health, "render_gap_block", return_value="block"):
        await self_health.evolve_with_fuel(agent, FuelSelection(selected=make_fuel()), None)
    if path == "chain":
        ev.submit_for_review.assert_not_awaited()
        assert ev.submit_proposal_chain.call_args.kwargs == {}
        assert len(ev.submit_proposal_chain.call_args.args) == 2
    else:
        ev.submit_proposal_chain.assert_not_awaited()
        assert ev.submit_for_review.call_args.kwargs == {"self_initiated": True}


# --- AC9: the scope gate never slices ---------------------------------------


def _scope_plan() -> EvolutionPlan:
    return EvolutionPlan(
        plan_id="p-scope", title="Scope", category="capability", rationale="r",
        proposed_changes=["Modify maestro/foo.py", "Modify maestro/bar.py"],
        files_affected=["maestro/foo.py", "maestro/bar.py"], expected_impact="e",
        status="approved", created_at="2025-01-01T00:00:00Z",
    )


@pytest.mark.asyncio
async def test_scope_gate_replans_never_slices(make_agent: Any) -> None:
    agent = make_agent()
    agent.config.multi_pr_proposals_enabled = True
    agent.memory.save_evolution_plan(_scope_plan())
    replan = AsyncMock(return_value=None)
    chain = AsyncMock()
    submit_chain = AsyncMock()
    with (
        patch.object(implementation, "check_plan_scope_detailed", return_value=(False, "too big", [])),
        patch.object(agent, "_replan_for_scope", replan),
        patch.object(agent.evolution, "propose_plan_chain", chain),
        patch.object(agent.evolution, "submit_proposal_chain", submit_chain),
        patch.object(agent.evolution, "implement", AsyncMock()),
        patch.object(agent, "_notify_best_effort", AsyncMock()),
    ):
        await agent.implement_plan("p-scope")
    replan.assert_awaited_once()
    chain.assert_not_awaited()
    submit_chain.assert_not_awaited()


async def _replan_error(agent: Any, error: SDKError) -> None:
    agent.config.multi_pr_proposals_enabled = True
    agent.memory.save_evolution_plan(_scope_plan())
    with (
        patch.object(implementation, "check_plan_scope_detailed", return_value=(False, "too big", [])),
        patch.object(agent, "_replan_for_scope", AsyncMock(side_effect=error)),
        patch.object(agent.evolution, "implement", AsyncMock()),
        patch.object(agent, "_notify_best_effort", AsyncMock()),
        pytest.raises(SDKError),
    ):
        await agent.implement_plan("p-scope")


@pytest.mark.asyncio
async def test_scope_replan_auth_error_demotes(make_agent: Any) -> None:
    agent = make_agent()
    await _replan_error(agent, SDKError("denied", category=ErrorCategory.AUTH))
    got = agent.memory.get_plan("p-scope")
    assert got is not None
    assert got.status == "failed"
    assert got.last_failure_reason is not None
    assert got.last_failure_reason.startswith("Scope replan SDK call failed")


@pytest.mark.asyncio
async def test_scope_replan_transient_error_keeps_approval(make_agent: Any) -> None:
    agent = make_agent()
    await _replan_error(agent, SDKError("rl", category=ErrorCategory.RATE_LIMIT))
    got = agent.memory.get_plan("p-scope")
    assert got is not None
    assert got.status == "approved"
    assert got.failure_count == 0


@pytest.mark.asyncio
async def test_implement_approved_plans_ignores_backlog(make_agent: Any) -> None:
    agent = make_agent()
    agent.config.wip_primacy_enabled = False
    for i in range(30):
        agent.memory.save_evolution_plan(_plan(i))
    agent.memory.save_evolution_plan(_plan(99, status="approved"))
    agent._advance_slice_rollouts = AsyncMock()
    agent.implement_plan = AsyncMock()
    agent.notifier.resolve_plan = AsyncMock()
    await agent._implement_approved_plans()
    agent.implement_plan.assert_awaited_once()


# --- AC10: the restatement guards survive -----------------------------------


def test_restatement_guards_survive() -> None:
    assert hasattr(Memory, "find_theme_cluster_pending_plans")
    assert hasattr(Memory, "find_duplicate_pending_plan")
    assert callable(memory_module.find_pending_plan_cluster)
    assert evolution_submission.find_pending_plan_cluster is memory_module.find_pending_plan_cluster
    assert callable(Memory.sweep_clustered_pending_plans)
    assert callable(Memory.sweep_restatement_pending_plans)
    fields = {f.name for f in dataclasses.fields(Config)}
    assert {
        "loop_pending_cluster_threshold", "loop_pending_cluster_max",
        "loop_duplicate_pending_plan_threshold", "loop_pending_plan_cluster_threshold",
    } <= fields
    saturated = _plan(1, status="obsolete", issue_number=7)
    saturated.obsolete_reason = (
        "Live-work backlog saturated: 5 live plans in flight (>= 5 cap) — land or "
        "dispose existing plans before proposing more"
    )
    superseded = _plan(2, status="obsolete", issue_number=7)
    superseded.obsolete_reason = f"{SUPERSEDED_BY_PROPOSAL_PREFIX}prop-1 (chain)"
    assert gap_plan_disposition(saturated) == "deferred"
    assert gap_plan_disposition(superseded) == "deferred"


# --- AC12 / AC13: the docs name no retired concept --------------------------


_RETIRED_SPELLINGS = (
    *sorted(_DELETED_TOML),
    "_slice_scope_rejected_plan",
    "_pre_mint_generation_verdict",
    "exempt_saturation",
    "generation_gate.py",
)


@pytest.mark.timeout(15)
def test_claude_md_names_no_retired_concept() -> None:
    text = (_REPO / "CLAUDE.md").read_text(encoding="utf-8")
    for name in (*_PRE_MINT_SATURATION_ARMS.identifiers, *_PRE_MINT_SATURATION_ARMS.prose):
        assert name not in text


@pytest.mark.timeout(15)
def test_docs_name_no_retired_flag() -> None:
    for path in sorted((_REPO / "docs").glob("*.md")):
        text = path.read_text(encoding="utf-8")
        for name in _RETIRED_SPELLINGS:
            assert name not in text, f"{path.name} names {name}"
