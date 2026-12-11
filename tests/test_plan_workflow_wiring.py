"""``EvolutionEngine.mint_gap_plan`` and its loop wiring (proposal 163)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.audit_checks import load_all_gate_activations
from maestro.call_policy import CALL_POLICIES, EFFORT_TIERS, CallPolicy, EffortTier, SessionScope, tier_effort
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.cost_tracking import CALLER_GROUPS
from maestro.evolution import EvolutionEngine, ProposalParseError
from maestro.evolution_fuel import EvolutionFuel, FuelSelection, parse_owner_id
from maestro.evolution_submission import count_gap_attempts
from maestro.issues import Issue, IssueTracker
from maestro.journal import Journal
from maestro.loop import self_health
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.planning import plan_workflow as pw
from maestro.planning.framing import PLANNER_FRAMED_CALLERS, planner_system
from maestro.planning.plan_validity import VirtualTree
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from maestro.prompts.defaults import OBJECTIVE_PROMPT
from maestro.sdk import ErrorCategory, QueryResult, SDKError
from maestro.setting_sources import CALLER_SETTING_SOURCES, PROJECT_SOURCES
from maestro.tool_surface import TREE_READ_ONLY
from maestro.tree_retrieval import TreeView
from maestro.workflows.engine import WorkflowNode

ROOT = Path("/fake/mint")
MEM = ROOT / "mem"
REPO = ROOT / "repo"
FILES = {
    "maestro/memory.py": "class Memory:\n    def refine_plan(self):\n        pass\n",
    "maestro/config.py": "class Config:\n    refutable_standdown_enabled: bool = False\n",
    "maestro.toml": "[loop]\nrefutable_standdown_enabled = false\n",
    "tests/test_memory.py": "def test_refine():\n    pass\n",
}
GOOD_CRITERIA = [
    {"text": "refine_plan returns an unchanged plan_content_hash and a test asserts it", "verify_ref": "tests/test_memory.py::test_refine"},
]
GOOD = {
    "decision": "plan", "title": "Tighten refine",
    "edits": [{"path": "maestro/memory.py", "symbol": "Memory.refine_plan", "mode": "modify"}],
    "acceptance_criteria": GOOD_CRITERIA,
    "existing_owner": "maestro/memory.py::Memory.refine_plan",
    "evidence": ["refine_plan drifts"],
}
# The t_design A5 fixture: one nonexistent path and one symbol in the wrong file.
BAD = {**GOOD, "edits": [
    {"path": "maestro/nope.py", "symbol": "", "mode": "modify"},
    {"path": "maestro/config.py", "symbol": "Memory.refine_plan", "mode": "modify"},
]}
LONG_BODY = "Please change how refine_plan keeps the content hash stable across edits"


def _fuel(*, body: str = LONG_BODY, fuel_class: int = 2, title: str = "refine drift") -> EvolutionFuel:
    return EvolutionFuel(
        issue=Issue(number=31, title=title, labels=["gap:maestro"], body=body, created_at="x"),
        owner=None, label="gap:maestro", fuel_class=fuel_class,  # type: ignore[arg-type]
        trust="operator",
    )


def _detector_fuel(body: str) -> EvolutionFuel:
    return EvolutionFuel(
        issue=Issue(number=31, title="maestro:gate — x", labels=["gap:maestro"], body=body,
                    created_at="x"),
        owner=parse_owner_id("maestro:gate"), label="gap:maestro", fuel_class=4,
        trust="rederived",
    )


@pytest.fixture
def engine(mem_fs: dict[str, str]) -> EvolutionEngine:
    for rel, text in FILES.items():
        mem_fs[str(REPO / rel)] = text
    vcs = MagicMock()
    vcs.tracked_paths.return_value = frozenset(FILES)
    c = Consciousness(MEM)
    c.load_self_model()
    return EvolutionEngine(
        Memory(MEM), c, Journal(MEM), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="o/r",
        config=Config(memory_dir=MEM, workspace=REPO), vcs=vcs,
    )


def _reply(draft: Any) -> QueryResult:
    return QueryResult(response="", structured_output=draft)


def _seam(*replies: Any) -> AsyncMock:
    return AsyncMock(side_effect=[
        r if isinstance(r, BaseException) else _reply(r) for r in replies
    ])


async def _mint(engine: EvolutionEngine, call: AsyncMock, fuel: EvolutionFuel | None = None,
                tree_reads: bool = False) -> MintOutcome:
    with patch.object(pw, "single_use_call", call):
        return await engine.mint_gap_plan(
            fuel or _fuel(), tree_reads=tree_reads, throttled=lambda: False,
        )


def _events(mem_fs: dict[str, str]) -> list[dict[str, Any]]:
    text = mem_fs.get(str(MEM / "events.jsonl"), "")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


# ── AC3: abstention ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_no_plan_writes_gate_row_and_event_only(
    engine: EvolutionEngine, mem_fs: dict[str, str],
) -> None:
    engine._memory.save_evolution_plan = MagicMock()  # type: ignore[method-assign]
    out = await _mint(engine, _seam({"decision": "no_plan", "no_plan_reason": "already shipped"}))
    assert out.verdict is MintVerdict.NO_PLAN
    engine._memory.save_evolution_plan.assert_not_called()
    rows = load_all_gate_activations(MEM)
    assert [(r.gate, r.action) for r in rows] == [("plan_workflow", "no_plan")]
    assert rows[0].detail.startswith("issue:31")
    events = _events(mem_fs)
    assert [e["triggered_by"] for e in events] == ["plan_workflow:no_plan:31"]
    assert events[0]["entry_type"] == "evolution_note"


@pytest.mark.asyncio
async def test_long_no_plan_reason_gate_detail_capped(engine: EvolutionEngine) -> None:
    reason = "z" * pw.NO_PLAN_REASON_MAX_CHARS
    out = await _mint(engine, _seam({"decision": "no_plan", "no_plan_reason": reason}))
    assert out.no_plan_reason == reason
    [row] = load_all_gate_activations(MEM)
    assert len(row.detail) <= 200


@pytest.mark.asyncio
async def test_needs_human_makes_no_call(engine: EvolutionEngine, mem_fs: dict[str, str]) -> None:
    call = _seam()
    out = await _mint(engine, call, _fuel(body="", title="be smarter"))
    assert out.abstention == "needs_human"
    call.assert_not_awaited()
    rows = load_all_gate_activations(MEM)
    assert [(r.gate, r.action) for r in rows] == [("plan_workflow", "needs_human")]
    assert engine._memory.get_all_plans() == []


# ── AC4: invalid and halted ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_two_refusals_retire_one_plan(engine: EvolutionEngine) -> None:
    out = await _mint(engine, _seam(BAD, BAD))
    assert out.verdict is MintVerdict.INVALID
    [plan] = engine._memory.get_all_plans()
    assert plan.status == "obsolete"
    assert (plan.obsolete_reason or "").startswith("[invalid:V4:")
    assert plan.refused_at_submission is True
    assert plan.issue_number == 31
    assert plan.category == "maintenance"
    rows = load_all_gate_activations(MEM)
    assert [r.gate for r in rows] == ["plan_validity"]
    assert count_gap_attempts([plan], 31) == 1
    assert out.refusal is not None
    v4 = [(d.criterion, d.code, d.subject) for d in out.refusal.defects if d.criterion == "V4"]
    assert ("V4", "path-missing", "maestro/nope.py") in v4
    assert [c for c in v4 if c[1] == "symbol"] != []


@pytest.mark.asyncio
async def test_transient_halt_reraises_for_loop_backoff(engine: EvolutionEngine) -> None:
    err = SDKError("stall", category=ErrorCategory.STREAM_STALL)
    with pytest.raises(SDKError) as caught:
        await _mint(engine, _seam(err))
    assert caught.value.category is ErrorCategory.STREAM_STALL
    assert engine._memory.get_all_plans() == []
    assert load_all_gate_activations(MEM) == []


@pytest.mark.asyncio
async def test_throttled_halt_logs_one_gate_row(engine: EvolutionEngine) -> None:
    call = _seam()
    with patch.object(pw, "single_use_call", call):
        out = await engine.mint_gap_plan(_fuel(), tree_reads=False, throttled=lambda: True)
    assert out.verdict is MintVerdict.HALTED
    call.assert_not_awaited()
    assert engine._memory.get_all_plans() == []
    rows = load_all_gate_activations(MEM)
    assert [(r.gate, r.action) for r in rows] == [("plan_workflow", "halted")]
    assert rows[0].detail == f"issue:{_fuel().issue.number} halt:throttle"


@pytest.mark.asyncio
async def test_empty_tracked_set_halts_before_any_call(engine: EvolutionEngine) -> None:
    engine._vcs.tracked_paths.return_value = frozenset()  # type: ignore[attr-defined]
    call = _seam()
    out = await _mint(engine, call)
    assert out.verdict is MintVerdict.HALTED
    call.assert_not_awaited()
    assert engine._memory.get_all_plans() == []
    rows = load_all_gate_activations(MEM)
    assert [(r.gate, r.action) for r in rows] == [("plan_workflow", "halted")]
    assert rows[0].detail == f"issue:{_fuel().issue.number} halt:no_tracked_paths"


# ── AC5: the validator ───────────────────────────────────────────────────────


def _tree() -> VirtualTree:
    return VirtualTree(TreeView(REPO, frozenset(FILES)))


def _flag_plan(engine: EvolutionEngine, fuel: EvolutionFuel) -> EvolutionPlan:
    draft = {**GOOD, "edits": [
        {"path": "maestro.toml", "symbol": "refutable_standdown_enabled", "mode": "modify"},
    ]}
    return engine._mint_plan_from_draft(draft, fuel)


def test_operator_named_flag_passes_v5(engine: EvolutionEngine) -> None:
    fuel = _fuel(body=LONG_BODY + " via refutable_standdown_enabled")
    assert engine._mint_validator(fuel, _tree())(_flag_plan(engine, fuel)) is None


def test_detector_flag_refused_v5(engine: EvolutionEngine) -> None:
    fuel = _detector_fuel("refutable_standdown_enabled should flip")
    verdict = engine._mint_validator(fuel, _tree())(_flag_plan(engine, fuel))
    assert verdict is not None
    assert [d.reason for d in verdict.defects] == ["[invalid:V5:flag:refutable_standdown_enabled]"]


def test_scope_check_called_once_per_validation(engine: EvolutionEngine) -> None:
    fuel = _fuel()
    plan = engine._mint_plan_from_draft(GOOD, fuel)
    with patch.object(evolution_module, "check_plan_scope", return_value=(True, "")) as spy:
        assert engine._mint_validator(fuel, _tree())(plan) is None
    spy.assert_called_once()


# ── AC2: parse translation ───────────────────────────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("reply", [["not", "a", "dict"], {"decision": "maybe"}])
async def test_bad_draft_raises_proposal_parse_error(engine: EvolutionEngine, reply: Any) -> None:
    with pytest.raises(ProposalParseError):
        await _mint(engine, _seam(reply))


@pytest.mark.asyncio
async def test_structured_output_exhaustion_is_parse_error(engine: EvolutionEngine) -> None:
    err = SDKError("x", category=ErrorCategory.STRUCTURED_OUTPUT_INVALID)
    with pytest.raises(ProposalParseError):
        await _mint(engine, _seam(err))


@pytest.mark.asyncio
async def test_fix_turn_structured_output_exhaustion_is_parse_error(
    engine: EvolutionEngine,
) -> None:
    err = SDKError("x", category=ErrorCategory.STRUCTURED_OUTPUT_INVALID)
    call = _seam(BAD, err)
    with pytest.raises(ProposalParseError):
        await _mint(engine, call)
    assert call.await_count == 2


@pytest.mark.asyncio
async def test_other_sdk_error_reraises(engine: EvolutionEngine) -> None:
    err = SDKError("x", category=ErrorCategory.AUTH)
    with pytest.raises(SDKError) as info:
        await _mint(engine, _seam(err))
    assert info.value is err


# ── The draft → plan normaliser ──────────────────────────────────────────────


def test_plan_from_draft_fields(engine: EvolutionEngine) -> None:
    draft = {
        "decision": "plan", "title": "T",
        "edits": [
            {"path": "maestro/memory.py", "symbol": "Memory.refine_plan", "mode": "modify"},
            {"path": "maestro/memory.py", "symbol": "Memory", "mode": "modify"},
            {"path": "tests/test_memory.py", "symbol": "", "mode": "modify"},
        ],
        "acceptance_criteria": [
            {"text": "TBD", "verify_ref": "tests/test_memory.py::test_drop"},
            {"text": "   ", "verify_ref": "tests/test_memory.py::test_blank"},
            {"text": "refine_plan keeps hashes", "verify_ref": None},
            {"text": "Memory loads", "verify_ref": "tests/test_memory.py::test_refine"},
            "not a dict",
        ],
        "existing_owner": "Memory",
    }
    plan = engine._mint_plan_from_draft(draft, _fuel())
    assert plan.files_affected == ["maestro/memory.py", "tests/test_memory.py"]
    assert plan.proposed_changes == [
        "modify maestro/memory.py::Memory.refine_plan", "modify maestro/memory.py::Memory",
        "modify tests/test_memory.py",
    ]
    # "TBD" is kept for V6's placeholder check; the blank item is dropped and
    # the in-order walk skips its ref.
    assert plan.acceptance_criteria == ["TBD", "refine_plan keeps hashes", "Memory loads"]
    assert plan.verify_refs == [
        "tests/test_memory.py::test_drop", None, "tests/test_memory.py::test_refine",
    ]
    assert plan.existing_owner == "Memory"
    assert plan.rationale == "Close gap issue #31"
    assert plan.issue_number == 31


#: The three production #4828 slice criteria, verbatim: the legacy vacuity
#: filter empties this batch (step 4), which V6 then read as zero criteria.
CRITERIA_4828 = [
    {"text": "run_operational_review no longer accepts untrusted_input and the trigger invokes it without that argument.",
     "verify_ref": "tests/test_workflow_engine.py::test_default"},
    {"text": "plan_workflow's mint fan_out call omits untrusted_input and run_mint still produces a plan draft.",
     "verify_ref": "tests/test_workflow_engine.py::test_callers"},
    {"text": 'The operational_review lens/synth and proposal-chain tests stay green with coverage at 100%.',
     "verify_ref": "tests/test_workflow_engine.py::test_field"},
]


def test_4828_criteria_are_vacuous_to_the_legacy_filter() -> None:
    texts = [c["text"] for c in CRITERIA_4828]
    assert EvolutionEngine.validate_success_criteria(texts) == []


def test_mint_plan_keeps_4828_criteria(engine: EvolutionEngine) -> None:
    plan = engine._mint_plan_from_draft({**GOOD, "acceptance_criteria": CRITERIA_4828}, _fuel())
    assert plan.acceptance_criteria == [c["text"] for c in CRITERIA_4828]
    assert plan.verify_refs == [c["verify_ref"] for c in CRITERIA_4828]


def test_mint_plan_keeps_marker_free_criteria_with_refs(engine: EvolutionEngine) -> None:
    criteria = [{"text": "the refine path stays idempotent across two calls",
                 "verify_ref": "tests/test_memory.py::test_refine"}]
    plan = engine._mint_plan_from_draft({**GOOD, "acceptance_criteria": criteria}, _fuel())
    assert plan.acceptance_criteria == ["the refine path stays idempotent across two calls"]
    assert plan.verify_refs == ["tests/test_memory.py::test_refine"]


def test_mint_plan_never_runs_vacuity_filter(engine: EvolutionEngine) -> None:
    vet = MagicMock(return_value=[])
    with patch.object(engine, "validate_success_criteria", vet):
        plan = engine._mint_plan_from_draft(GOOD, _fuel())
    vet.assert_not_called()
    assert plan.acceptance_criteria == [GOOD_CRITERIA[0]["text"]]


def test_plan_from_draft_defaults(engine: EvolutionEngine) -> None:
    plan = engine._mint_plan_from_draft(
        {"decision": "plan", "title": 3, "edits": "x", "acceptance_criteria": "x",
         "evidence": ["why", 4], "existing_owner": 5},
        _fuel(),
    )
    assert plan.edits is None
    assert plan.verify_refs == []
    assert plan.existing_owner is None
    assert plan.rationale == "why"


# ── AC8: the tree grant ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_grounded_mint_grants_each_node_fresh(engine: EvolutionEngine) -> None:
    first, second = MagicMock(name="o1"), MagicMock(name="o2")
    r1, r2 = MagicMock(), MagicMock()
    r1.read_paths.return_value = ["maestro/memory.py", "maestro/config.py"]
    r2.read_paths.return_value = ["maestro/config.py", "tests/test_memory.py"]
    build = MagicMock(side_effect=[(first, r1), (second, r2)])
    with patch.object(engine, "_build_tree_read_options", build):
        out = await _mint(engine, call := _seam(BAD, GOOD), tree_reads=True)
    assert [c.args for c in build.call_args_list] == [("plan_author",), ("plan_author",)]
    assert [c.kwargs["options"] for c in call.await_args_list] == [first, second]
    assert out.plan is not None
    assert out.plan.grounded_reads == [
        "maestro/memory.py", "maestro/config.py", "tests/test_memory.py",
    ]


@pytest.mark.asyncio
async def test_kept_first_draft_credits_only_author_reads(engine: EvolutionEngine) -> None:
    r1, r2 = MagicMock(), MagicMock()
    r1.read_paths.return_value = ["maestro/memory.py"]
    r2.read_paths.return_value = ["tests/test_memory.py"]
    build = MagicMock(side_effect=[(MagicMock(), r1), (MagicMock(), r2)])
    plan = EvolutionPlan(
        plan_id="p", title="t", category="maintenance", rationale="r",
        proposed_changes=[], files_affected=[], expected_impact="",
    )

    async def _fake_run_mint(*_a: Any, seam: Any, **_k: Any) -> MintOutcome:
        await seam.call(WorkflowNode("author", "plan_author", "p"))
        await seam.call(WorkflowNode("author_fix", "plan_author", "p"))
        return MintOutcome(
            MintVerdict.PLAN, plan=plan, fix_turns=1, calls=2, grounding_nodes=("author",),
        )

    with (
        patch.object(engine, "_build_tree_read_options", build),
        patch.object(evolution_module, "run_mint", _fake_run_mint),
    ):
        out = await _mint(engine, _seam(GOOD, GOOD), tree_reads=True)
    assert build.call_count == 2
    assert out.plan is plan
    assert plan.grounded_reads == ["maestro/memory.py"]


@pytest.mark.asyncio
async def test_grounded_mint_without_tracked_paths_runs_tool_free(engine: EvolutionEngine) -> None:
    build = MagicMock(return_value=None)
    with patch.object(engine, "_build_tree_read_options", build):
        out = await _mint(engine, call := _seam(GOOD), tree_reads=True)
    assert call.await_args.kwargs["options"] is None
    assert out.plan is not None
    assert out.plan.grounded_reads is None


@pytest.mark.asyncio
async def test_fix_turn_tree_read_is_served(engine: EvolutionEngine) -> None:
    from maestro import tree_retrieval

    registries: list[Any] = []
    real_build = tree_retrieval.build_bounded_tree_tool_set

    def _spy(*a: Any, **k: Any) -> Any:
        built = real_build(*a, **k)
        registries.append(built[0])
        return built

    results: list[list[dict[str, Any]]] = []

    async def _call(*_a: Any, **_k: Any) -> QueryResult:
        [read] = [t for t in registries[-1]["tree"] if t.name == "read_source"]
        turn = len(results)
        path = "maestro/memory.py" if turn == 0 else "tests/test_memory.py"
        spend = tree_retrieval.MAX_TREE_TOOL_CALLS if turn == 0 else 1
        results.append([await read.handler({"path": path}) for _ in range(spend)])
        return _reply(BAD if turn == 0 else GOOD)

    with (
        patch.object(tree_retrieval, "build_bounded_tree_tool_set", _spy),
        patch.object(engine, "_rejection_corpus", return_value=None),
    ):
        out = await _mint(engine, AsyncMock(side_effect=_call), tree_reads=True)
    assert len(registries) == 2
    assert results[1][0].get("is_error") is None
    assert "def test_refine" in results[1][0]["text"]
    assert out.plan is not None
    assert out.plan.grounded_reads == ["maestro/memory.py", "tests/test_memory.py"]


@pytest.mark.asyncio
async def test_ungrounded_mint_passes_no_options(engine: EvolutionEngine) -> None:
    call = _seam(GOOD)
    out = await _mint(engine, call)
    assert out.verdict is MintVerdict.PLAN
    assert call.await_args.kwargs["options"] is None
    assert out.plan is not None
    assert out.plan.grounded_reads is None
    assert engine._memory.get_all_plans() == []


# ── AC6: loop routing ────────────────────────────────────────────────────────


def _agent(make_agent: Any, outcome: MintOutcome, *, multi: bool = False) -> Any:
    agent = make_agent()
    agent.config.plan_workflow_enabled = True
    agent.config.multi_pr_proposals_enabled = multi
    ev = agent.evolution
    ev.mint_gap_plan = AsyncMock(return_value=outcome)
    ev.propose_plan = AsyncMock()
    ev.propose_plan_chain = AsyncMock()
    ev.submit_for_review = AsyncMock()
    ev.submit_proposal_chain = AsyncMock()
    return agent


@pytest.mark.asyncio
@pytest.mark.parametrize("multi", [False, True])
async def test_flag_on_routes_to_mint_and_submits_plan(make_agent: Any, multi: bool) -> None:
    plan = EvolutionPlan(plan_id="p", title="t", category="maintenance", rationale="r",
                         proposed_changes=[], files_affected=[], expected_impact="")
    agent = _agent(make_agent, MintOutcome(MintVerdict.PLAN, plan=plan), multi=multi)
    fuel = _fuel()
    with patch.object(agent.evolution, "tree_reads_for", wraps=agent.evolution.tree_reads_for) as tr:
        await self_health.evolve_with_fuel(agent, FuelSelection(selected=fuel), None)
    tr.assert_called_once_with("propose_plan", throttled=agent.budget_throttle_active)
    ev = agent.evolution
    ev.mint_gap_plan.assert_awaited_once()
    assert ev.mint_gap_plan.await_args.kwargs["throttled"]() is agent.budget_throttle_active
    ev.propose_plan.assert_not_awaited()
    ev.propose_plan_chain.assert_not_awaited()
    ev.submit_for_review.assert_awaited_once_with(plan, self_initiated=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("verdict", [
    MintVerdict.NO_PLAN, MintVerdict.INVALID, MintVerdict.HALTED, MintVerdict.PROPOSAL,
])
async def test_non_plan_outcomes_never_submit(make_agent: Any, verdict: MintVerdict) -> None:
    # A PROPOSAL outcome carrying no linked proposal submits nothing either.
    agent = _agent(make_agent, MintOutcome(verdict))
    await self_health.evolve_with_fuel(agent, FuelSelection(selected=_fuel()), None)
    agent.evolution.submit_for_review.assert_not_awaited()
    agent.evolution.submit_proposal_chain.assert_not_awaited()


@pytest.mark.asyncio
async def test_mint_parse_error_records_skip(make_agent: Any) -> None:
    agent = _agent(make_agent, MintOutcome(MintVerdict.HALTED))
    agent.evolution.mint_gap_plan = AsyncMock(side_effect=ProposalParseError("bad"))
    await self_health.evolve_with_fuel(agent, FuelSelection(selected=_fuel()), None)
    skips = agent.journal.read_events_by_type("evolution_note")
    assert [e.triggered_by for e in skips] == ["evolution_skip"]


@pytest.mark.asyncio
async def test_flag_off_keeps_propose_plan(make_agent: Any) -> None:
    agent = _agent(make_agent, MintOutcome(MintVerdict.HALTED))
    agent.config.plan_workflow_enabled = False
    agent.evolution.propose_plan = AsyncMock(return_value=EvolutionPlan(
        plan_id="p", title="t", category="capability", rationale="r",
        proposed_changes=[], files_affected=[], expected_impact="",
    ))
    await self_health.evolve_with_fuel(agent, FuelSelection(selected=_fuel()), None)
    agent.evolution.propose_plan.assert_awaited_once()
    agent.evolution.mint_gap_plan.assert_not_awaited()


# ── AC9: caller registration ─────────────────────────────────────────────────


def test_plan_author_registered() -> None:
    assert CALL_POLICIES["plan_author"] == CallPolicy(
        "medium", TREE_READ_ONLY, "evolution", SessionScope.SINGLE_USE,
    )
    assert "plan_author" in EFFORT_TIERS[EffortTier.PLANNING]
    assert tier_effort("plan_author") == "medium"
    assert CALLER_GROUPS["plan_author"] == "Evolution"
    assert CALLER_SETTING_SOURCES["plan_author"] == PROJECT_SOURCES
    assert "plan_author" in PLANNER_FRAMED_CALLERS
    assert planner_system("plan_author") == OBJECTIVE_PROMPT


# ── The proposal decision (multi_pr_proposals_enabled) ──────────────────────

SLICE_A = {k: v for k, v in GOOD.items() if k != "decision"}
SLICE_B = {**SLICE_A, "title": "Tighten refine again"}
CHAIN = {
    "decision": "proposal", "proposal_title": "Refine in two steps",
    "proposal_goal": "Stabilise the content hash", "slices": [SLICE_A, SLICE_B],
}


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [False, True])
async def test_mint_gap_plan_passes_allow_proposal_from_flag(
    engine: EvolutionEngine, flag: bool,
) -> None:
    engine._config.multi_pr_proposals_enabled = flag
    run = AsyncMock(return_value=MintOutcome(MintVerdict.HALTED))
    with patch.object(evolution_module, "run_mint", run):
        await _mint(engine, _seam())
    assert run.await_args.kwargs["allow_proposal"] is flag


@pytest.mark.asyncio
async def test_proposal_outcome_links_proposal_and_slices(engine: EvolutionEngine) -> None:
    engine._config.multi_pr_proposals_enabled = True
    engine._memory.save_evolution_plan = MagicMock()  # type: ignore[method-assign]
    out = await _mint(engine, _seam(CHAIN))
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.proposal is not None
    assert out.proposal.title == "Refine in two steps"
    assert out.proposal.goal == "Stabilise the content hash"
    assert out.proposal.status == "rolling_out"
    assert [p.title for p in out.slices] == ["Tighten refine", "Tighten refine again"]
    assert [p.status for p in out.slices] == ["pending_review", "sliced"]
    assert [p.phase_index for p in out.slices] == [0, 1]
    assert {p.parent_plan_id for p in out.slices} == {out.proposal.proposal_id}
    assert [p.issue_number for p in out.slices] == [31, 31]
    assert out.plan is out.slices[0]
    engine._memory.save_evolution_plan.assert_not_called()


@pytest.mark.asyncio
async def test_proposal_slices_share_grounded_reads(engine: EvolutionEngine) -> None:
    engine._config.multi_pr_proposals_enabled = True
    receipt = MagicMock()
    receipt.read_paths.return_value = ["maestro/memory.py"]
    build = MagicMock(return_value=(MagicMock(), receipt))
    with patch.object(engine, "_build_tree_read_options", build):
        out = await _mint(engine, _seam(CHAIN), tree_reads=True)
    assert [p.grounded_reads for p in out.slices] == [["maestro/memory.py"]] * 2


def test_link_proposal_chain_defaults() -> None:
    plans = [
        EvolutionPlan(plan_id=f"p{i}", title="t", category="maintenance", rationale="r",
                      proposed_changes=[], files_affected=[], expected_impact="")
        for i in range(3)
    ]
    proposal = EvolutionEngine._link_proposal_chain("", "", plans, default_goal="the gap")
    assert proposal.title == "Multi-PR evolution proposal"
    assert proposal.goal == "the gap"
    assert [p.status for p in plans] == ["pending_review", "sliced", "sliced"]


@pytest.mark.asyncio
async def test_evolve_with_fuel_submits_proposal_chain(make_agent: Any) -> None:
    from maestro.memory import EvolutionProposal

    slices = tuple(
        EvolutionPlan(plan_id=f"p{i}", title="t", category="maintenance", rationale="r",
                      proposed_changes=[], files_affected=[], expected_impact="")
        for i in range(2)
    )
    proposal = EvolutionProposal(proposal_id="x", title="t", goal="g", status="rolling_out",
                                 created_at="now")
    agent = _agent(make_agent, MintOutcome(
        MintVerdict.PROPOSAL, plan=slices[0], slices=slices, proposal=proposal,
    ), multi=True)
    await self_health.evolve_with_fuel(agent, FuelSelection(selected=_fuel()), None)
    agent.evolution.submit_proposal_chain.assert_awaited_once_with(proposal, list(slices))
    agent.evolution.submit_for_review.assert_not_awaited()
    agent.evolution.propose_plan_chain.assert_not_awaited()


@pytest.mark.asyncio
async def test_proposal_chain_issue_link_verbs(engine: EvolutionEngine) -> None:
    engine._config.multi_pr_proposals_enabled = True
    out = await _mint(engine, _seam(CHAIN))
    for plan in out.slices:
        engine._memory.save_evolution_plan(plan)
    assert [engine._issue_link_verb(p) for p in out.slices] == ["Refs", "Closes"]


@pytest.mark.asyncio
async def test_minted_chain_persisted_by_submit_proposal_chain_links_and_counts_once(
    engine: EvolutionEngine,
) -> None:
    """mint_gap_plan -> the real submit_proposal_chain (head through
    submit_for_review, the rest dormant) yields Refs/Closes and one attempt."""
    from maestro.evolution_submission import count_gap_attempts

    engine._config.multi_pr_proposals_enabled = True
    out = await _mint(engine, _seam(CHAIN))
    assert out.proposal is not None
    assert await engine.submit_proposal_chain(out.proposal, list(out.slices)) is True
    stored = [engine._memory.get_plan(p.plan_id) for p in out.slices]
    assert [p.status if p else None for p in stored] == ["pending_review", "sliced"]
    persisted = [p for p in stored if p is not None]
    assert [engine._issue_link_verb(p) for p in persisted] == ["Refs", "Closes"]
    issue = _fuel().issue.number
    for plan in persisted:
        plan.status = "rejected"
    assert count_gap_attempts(persisted, issue) == 1


@pytest.mark.asyncio
async def test_plan_critic_shadow_runs_on_head_slice_only(engine: EvolutionEngine) -> None:
    engine._config.multi_pr_proposals_enabled = True
    engine._config.plan_critic_enabled = True
    shadow = AsyncMock()
    with patch.object(engine, "_shadow_plan_critics", shadow):
        out = await _mint(engine, _seam(CHAIN))
    shadow.assert_awaited_once()
    assert shadow.await_args.args[0] is out.slices[0]


@pytest.mark.asyncio
async def test_minted_chain_persists_marker_free_slice_criteria(engine: EvolutionEngine) -> None:
    engine._config.multi_pr_proposals_enabled = True
    ref = "tests/test_memory.py::test_refine"
    texts = ["refine_plan stays idempotent across two calls",
             "refine_plan keeps its signature for every caller"]
    assert EvolutionEngine.validate_success_criteria(texts[:1]) == []
    assert EvolutionEngine.validate_success_criteria(texts[1:]) == []
    chain = {**CHAIN, "slices": [
        {**SLICE_A, "acceptance_criteria": [{"text": texts[0], "verify_ref": ref}]},
        {**SLICE_B, "acceptance_criteria": [{"text": texts[1], "verify_ref": ref}]},
    ]}
    out = await _mint(engine, _seam(chain))
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.proposal is not None
    assert await engine.submit_proposal_chain(out.proposal, list(out.slices)) is True
    stored = [engine._memory.get_plan(p.plan_id) for p in out.slices]
    persisted = [p for p in stored if p is not None]
    assert [p.acceptance_criteria for p in persisted] == [texts[:1], texts[1:]]
    assert [p.verify_refs for p in persisted] == [[ref], [ref]]


def test_proposal_slice_cap_has_one_owner() -> None:
    from maestro.types import PROPOSAL_MAX_SLICES

    assert evolution_module._MAX_PROPOSAL_SLICES is PROPOSAL_MAX_SLICES
