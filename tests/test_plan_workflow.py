"""The read-only mint workflow: frame, author, validate (proposal 163)."""

from __future__ import annotations

import ast
from dataclasses import fields
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.config import Config
from maestro.evolution_fuel import EvolutionFuel, GapContextInputs, parse_owner_id, render_gap_block
from maestro.flag_lifecycle import EXPERIMENTAL_FLAGS, OVERHAUL_FLAGS
from maestro.issues import Issue
from maestro.memory import EvolutionPlan
from maestro.planning import plan_workflow as pw
from maestro.planning.plan_edits import EDIT_MODES
from maestro.planning.plan_validity import Defect, ValidityVerdict
from maestro.planning.plan_workflow import (
    AUTHOR_OUTPUT_FORMAT,
    MINT_BUDGET_USD,
    MINT_FIX_DETAIL_CHARS,
    MINT_MAX_CALLS,
    ConcernFrame,
    MintParseError,
    MintVerdict,
    NoPlan,
    OptionsSeam,
    build_concern_frame,
    fix_detail,
    new_mint_run,
    operator_admitted_flags,
    parse_draft,
    run_mint,
)
from maestro.sdk import ErrorCategory, QueryResult, QueryUsage, SDKError
from maestro.taint import mark_untrusted
from maestro.tool_surface import TOOL_FREE, effective_surface
from maestro.types import ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS, ACCEPTANCE_CRITERIA_MAX_ITEMS
from maestro.workflows.engine import HaltReason, NodeOutcome, NodeStatus, WorkflowNode, _validate

SRC = Path(__file__).resolve().parent.parent / "maestro" / "planning" / "plan_workflow.py"
INPUTS = GapContextInputs()


def _fuel(
    title: str = "make Maestro more self-aware", body: str = "", *,
    trust: str = "operator", owner: str | None = None, fuel_class: int = 2,
) -> EvolutionFuel:
    return EvolutionFuel(
        issue=Issue(number=9, title=title, labels=["gap:maestro"], body=body, created_at="x"),
        owner=parse_owner_id(owner) if owner else None, label="gap:maestro",
        fuel_class=fuel_class, trust=trust,  # type: ignore[arg-type]
    )


LONG_BODY = (
    "The submission door `submit_for_review` should reuse `maestro plan-eval` "
    "and touch maestro/evolution.py plus maestro.toml; the [loop] refutable_standdown_enabled "
    "flag gates it."
)


# ── M1 frame ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("trust", ["operator", "operator_opened"])
def test_short_operator_gap_needs_human(trust: str) -> None:
    assert build_concern_frame(_fuel(trust=trust), INPUTS) == NoPlan("needs_human")


def test_short_rederived_or_red_gate_is_not_vague() -> None:
    detector = _fuel(trust="rederived", owner="maestro:gate", fuel_class=4)
    assert isinstance(build_concern_frame(detector, INPUTS), ConcernFrame)
    red = _fuel(trust="operator", owner="maestro:gate", fuel_class=1)
    assert red.bypasses_gates is True
    assert isinstance(build_concern_frame(red, INPUTS), ConcernFrame)


def test_frame_block_and_nouns() -> None:
    fuel = _fuel(body=LONG_BODY)
    frame = build_concern_frame(fuel, INPUTS)
    assert isinstance(frame, ConcernFrame)
    assert frame.issue_number == 9
    assert frame.block == render_gap_block(fuel, INPUTS)
    assert "source=gap_issue" in frame.block
    assert "submit_for_review" in frame.symbols
    assert frame.cli_tokens == ("plan-eval",)
    assert "maestro/evolution.py" in frame.paths
    assert "maestro.toml" in frame.paths
    assert "[loop] refutable_standdown_enabled" in frame.config_keys
    assert "refutable_standdown_enabled" in frame.flags


def test_prose_cli_token_and_caps() -> None:
    body = " ".join(f"`sym{i}` `sym{i}`" for i in range(12)) + " run maestro gate-check now"
    frame = build_concern_frame(_fuel(body=body), INPUTS)
    assert isinstance(frame, ConcernFrame)
    assert frame.symbols == tuple(f"sym{i}" for i in range(8))
    assert frame.cli_tokens == ("gate-check",)


def test_operator_admitted_flags() -> None:
    assert operator_admitted_flags(_fuel(body=LONG_BODY)) == {"refutable_standdown_enabled"}
    assert operator_admitted_flags(_fuel(body=LONG_BODY, fuel_class=4)) == frozenset()


# ── M3 schema and parse ──────────────────────────────────────────────────────


def test_author_schema_shape() -> None:
    schema = AUTHOR_OUTPUT_FORMAT["schema"]
    props = schema["properties"]
    assert set(props) == {
        "decision", "title", "edits", "existing_owner", "answers_prior",
        "acceptance_criteria", "out_of_scope", "no_plan_reason", "evidence",
    }
    assert props["decision"]["enum"] == ["plan", "no_plan"]
    assert props["edits"]["items"]["properties"]["mode"]["enum"] == list(EDIT_MODES)
    assert props["acceptance_criteria"]["maxItems"] == ACCEPTANCE_CRITERIA_MAX_ITEMS
    assert schema["required"] == ["decision"]


def _outcome(text: str | None) -> NodeOutcome:
    output = None if text is None else mark_untrusted("workflow_node", "author", text)
    return NodeOutcome("author", NodeStatus.DONE, output, untrusted_input=True)


@pytest.mark.parametrize("text", ["not json", "[1, 2]", '{"decision": "maybe"}', None])
def test_parse_draft_refuses(text: str | None) -> None:
    with pytest.raises(MintParseError):
        parse_draft(_outcome(text))


# ── run_mint ─────────────────────────────────────────────────────────────────

PLAN_DRAFT = {"decision": "plan", "title": "t", "edits": [
    {"path": "maestro/nope.py", "symbol": "", "mode": "modify"},
    {"path": "maestro/memory.py", "symbol": "submit_for_review", "mode": "modify"},
]}
NO_PLAN_DRAFT = {"decision": "no_plan", "no_plan_reason": "already shipped"}
REFUSAL = ValidityVerdict(tuple(Defect("V4", "path-missing", str(i) * 400) for i in range(5)))


class FakeSeam:
    def __init__(self, *replies: Any, cost: float | None = None) -> None:
        self.replies = list(replies)
        self.nodes: list[WorkflowNode] = []
        self.cost = cost

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.nodes.append(node)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        return QueryResult(
            response="", structured_output=reply, usage=QueryUsage(total_cost_usd=self.cost),
        )


def _to_plan(draft: dict[str, Any]) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id="p", title=str(draft["title"]), category="maintenance", rationale="r",
        proposed_changes=[], files_affected=[], expected_impact="",
    )


async def _mint(seam: FakeSeam, verdicts: list[ValidityVerdict | None], **kw: Any) -> Any:
    fuel = kw.pop("fuel", _fuel(body=LONG_BODY))
    return await run_mint(
        fuel, INPUTS, seam=seam, throttled=kw.pop("throttled", lambda: False),
        to_plan=_to_plan, validate=lambda _p: verdicts.pop(0),
    )


@pytest.mark.asyncio
async def test_vague_makes_no_call() -> None:
    seam = FakeSeam()
    out = await _mint(seam, [], fuel=_fuel())
    assert out.verdict is MintVerdict.NO_PLAN
    assert out.abstention == "needs_human"
    assert out.calls == 0
    assert seam.nodes == []


@pytest.mark.asyncio
async def test_no_plan_keeps_reason() -> None:
    seam = FakeSeam(NO_PLAN_DRAFT)
    out = await _mint(seam, [])
    assert out.verdict is MintVerdict.NO_PLAN
    assert out.abstention == "no_plan"
    assert out.no_plan_reason == "already shipped"
    assert out.calls == 1


@pytest.mark.asyncio
async def test_no_plan_keeps_long_reason() -> None:
    reason = "g" * 459
    out = await _mint(FakeSeam({"decision": "no_plan", "no_plan_reason": reason}), [])
    assert out.verdict is MintVerdict.NO_PLAN
    assert out.no_plan_reason == reason


@pytest.mark.asyncio
async def test_no_plan_non_str_reason() -> None:
    out = await _mint(FakeSeam({"decision": "no_plan", "no_plan_reason": 3}), [])
    assert out.no_plan_reason == ""


@pytest.mark.asyncio
async def test_first_draft_passes() -> None:
    seam = FakeSeam(PLAN_DRAFT)
    out = await _mint(seam, [None])
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 0
    assert out.calls == 1
    assert out.plan is not None
    node = seam.nodes[0]
    assert node.caller == "plan_author"
    assert node.output_format is AUTHOR_OUTPUT_FORMAT
    assert node.prompt.startswith("Close this capability gap.\n")


@pytest.mark.asyncio
async def test_fix_turn_then_plan() -> None:
    seam = FakeSeam(PLAN_DRAFT, {**PLAN_DRAFT, "title": "fixed"})
    out = await _mint(seam, [REFUSAL, None])
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 1
    assert out.calls == 2
    assert out.plan is not None
    assert out.plan.title == "fixed"
    assert [n.node_id for n in seam.nodes] == ["author", "author_fix"]
    fix = seam.nodes[1].prompt
    assert "source=workflow_node ref=author" in fix
    detail = " ".join(d.reason for d in REFUSAL.defects)
    assert detail in fix


def test_fix_detail_keeps_whole_reasons_and_counts_dropped() -> None:
    defects = [Defect("V4", "path-missing", str(i) * 400) for i in range(20)]
    detail = fix_detail(defects)
    assert len(detail) <= MINT_FIX_DETAIL_CHARS
    kept = detail.rpartition(" (+")[0].split(" ")
    assert kept == [d.reason for d in defects[: len(kept)]]
    assert detail.endswith(f" (+{20 - len(kept)} more)")


def test_fix_detail_none_fit_is_only_the_count() -> None:
    huge = Defect("V4", "path-missing", "x")
    with patch("maestro.planning.plan_workflow.MINT_FIX_DETAIL_CHARS", 5):
        assert fix_detail([huge]) == "(+1 more)"


def test_fix_detail_all_fit_has_no_suffix() -> None:
    defects = [Defect("V6", "verify-ref", "a"), Defect("V6", "verify-ref", "b")]
    assert fix_detail(defects) == "[invalid:V6:verify-ref:a] [invalid:V6:verify-ref:b]"


@pytest.mark.asyncio
async def test_both_refused_is_invalid_with_two_calls() -> None:
    second = ValidityVerdict((Defect("V6", "verify-ref"),))
    seam = FakeSeam(PLAN_DRAFT, {**PLAN_DRAFT, "title": "again"})
    out = await _mint(seam, [REFUSAL, second])
    assert out.verdict is MintVerdict.INVALID
    assert out.refusal == second
    assert out.plan is not None
    assert out.plan.title == "again"
    assert len(seam.nodes) == 2


@pytest.mark.asyncio
async def test_empty_validator_verdict_is_not_a_refusal() -> None:
    seam = FakeSeam(PLAN_DRAFT)
    out = await _mint(seam, [ValidityVerdict(())])
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 0


def _crit_draft(*texts: Any) -> dict[str, Any]:
    return {**PLAN_DRAFT, "acceptance_criteria": [
        {"text": t, "verify_ref": None} if isinstance(t, str) else t for t in texts
    ]}


@pytest.mark.asyncio
async def test_over_cap_criterion_earns_fix_turn() -> None:
    cap = ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS
    seam = FakeSeam(_crit_draft("a" * (cap + 1), "short"), _crit_draft("a" * cap))
    out = await _mint(seam, [None, None])
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 1
    assert out.calls == 2
    assert f"criterion-length:0:{cap + 1}>{cap}" in seam.nodes[1].prompt


@pytest.mark.asyncio
async def test_over_cap_criterion_twice_is_invalid() -> None:
    cap = ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS
    rest = Defect("V6", "verify-ref")
    seam = FakeSeam(_crit_draft("a" * (cap + 1)), _crit_draft("ok", "b" * (cap + 5)))
    out = await _mint(seam, [None, ValidityVerdict((rest,))])
    assert out.verdict is MintVerdict.INVALID
    assert out.refusal is not None
    assert out.refusal.defects == (
        Defect("V6", "criterion-length", f"1:{cap + 5}>{cap}"), rest,
    )


@pytest.mark.asyncio
async def test_criterion_at_cap_passes_first_turn() -> None:
    seam = FakeSeam(_crit_draft("a" * ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS, "not a dict", {"text": 3}))
    out = await _mint(seam, [None])
    assert out.verdict is MintVerdict.PLAN
    assert out.calls == 1


@pytest.mark.asyncio
async def test_fix_turn_may_abstain() -> None:
    out = await _mint(FakeSeam(PLAN_DRAFT, NO_PLAN_DRAFT), [REFUSAL])
    assert out.verdict is MintVerdict.NO_PLAN
    assert out.fix_turns == 1


@pytest.mark.asyncio
async def test_halts_on_throttle() -> None:
    seam = FakeSeam()
    out = await _mint(seam, [], throttled=lambda: True)
    assert out.verdict is MintVerdict.HALTED
    assert out.halt is HaltReason.THROTTLE
    assert seam.nodes == []


@pytest.mark.asyncio
async def test_halts_on_budget_before_fix() -> None:
    seam = FakeSeam(PLAN_DRAFT, cost=MINT_BUDGET_USD)
    out = await _mint(seam, [REFUSAL])
    assert out.verdict is MintVerdict.HALTED
    assert out.halt is HaltReason.BUDGET
    assert out.fix_turns == 1
    assert len(seam.nodes) == 1


@pytest.mark.asyncio
async def test_halts_on_call_cap() -> None:
    real = pw.new_mint_run

    def full(label: str, throttled: Any) -> Any:
        run = real(label, throttled)
        run.calls = MINT_MAX_CALLS
        return run

    with patch.object(pw, "new_mint_run", full):
        out = await _mint(FakeSeam(), [])
    assert out.halt is HaltReason.CALLS


@pytest.mark.asyncio
async def test_transient_failure_halts() -> None:
    err = SDKError("stall", category=ErrorCategory.STREAM_STALL)
    out = await _mint(FakeSeam(err), [])
    assert out.verdict is MintVerdict.HALTED
    assert out.halt is None


@pytest.mark.asyncio
async def test_structured_output_error_propagates() -> None:
    err = SDKError("bad", category=ErrorCategory.STRUCTURED_OUTPUT_INVALID)
    with pytest.raises(SDKError):
        await _mint(FakeSeam(err), [])


def test_new_mint_run_bounds() -> None:
    run = new_mint_run("x", lambda: False)
    assert run.max_calls == MINT_MAX_CALLS == 2
    assert run.budget_usd == MINT_BUDGET_USD


# ── OptionsSeam and the engine's admission ───────────────────────────────────


@pytest.mark.asyncio
async def test_options_seam_resolves_per_node() -> None:
    call = AsyncMock(return_value="r")
    per_node = {"author": MagicMock(name="a"), "author_fix": None}
    options_for = MagicMock(side_effect=per_node.__getitem__)
    seam = OptionsSeam(options_for)
    with patch.object(pw, "single_use_call", call):
        for node_id in ("author", "author_fix"):
            node = WorkflowNode(node_id, "plan_author", "p", system="s", output_format={"a": 1})
            assert await seam.call(node) == "r"
    assert [c.args for c in options_for.call_args_list] == [("author",), ("author_fix",)]
    assert [c.kwargs for c in call.await_args_list] == [
        {"system": "s", "output_format": {"a": 1}, "options": per_node["author"]},
        {"system": "s", "output_format": {"a": 1}, "options": None},
    ]


# ── Reference closure in the author and fix prompts ──────────────────────────

CLOSURE_ROOT = Path("/fake/closure")
CLOSURE_FILES = {
    "maestro/mod.py": "def target_fn():\n    return 1\n\ndef helper():\n    pass\n",
    "tests/test_mod.py": "from maestro.mod import target_fn, helper\n",
    "docs/mod.md": "`target_fn` documented\n",
}
CLOSURE_BODY = "The `maestro.mod.target_fn` helper is obsolete and its callers should stop using it."


@pytest.fixture
def closure_tree(mem_fs: dict[str, str]) -> Any:
    from maestro.tree_retrieval import TreeView

    for rel, text in CLOSURE_FILES.items():
        mem_fs[str(CLOSURE_ROOT / rel)] = text
    with patch.object(Path, "is_dir", lambda self: str(self) == str(CLOSURE_ROOT)):
        yield TreeView(root=CLOSURE_ROOT, tracked=frozenset(CLOSURE_FILES))


async def _closure_mint(
    seam: FakeSeam, tree: Any, verdicts: list[ValidityVerdict | None],
) -> Any:
    from tests._lineage_fixtures import lineage_evidence

    return await run_mint(
        _fuel(body=CLOSURE_BODY), INPUTS, seam=seam, throttled=lambda: False,
        to_plan=_to_plan, validate=lambda _p: verdicts.pop(0),
        evidence=lineage_evidence(tree, [], gate=False),
    )


@pytest.mark.asyncio
async def test_author_prompt_carries_frame_closure(closure_tree: Any) -> None:
    seam = FakeSeam({"decision": "plan", "title": "t"})
    out = await _closure_mint(seam, closure_tree, [None])
    assert out.verdict is MintVerdict.PLAN
    prompt = seam.nodes[0].prompt
    head = "Files that reference the symbols the gap names:"
    assert head in prompt
    block = prompt.split(head, 1)[1]
    assert "source=gap_issue ref=issue:9" in block.split("\n", 2)[1]
    assert "target_fn (2 files): maestro/mod.py, tests/test_mod.py; docs (1): docs/mod.md" in block


@pytest.mark.asyncio
async def test_v4_first_refusal_fix_edit_new_prior_not_invalid(closure_tree: Any) -> None:
    from maestro.planning import plan_lineage as pl
    from maestro.planning.plan_edits import PlanEdit
    from tests._lineage_fixtures import lineage_evidence, plan_row

    # Two rejected priors reached only through edited symbols, not gap #9.
    p1 = plan_row("p1prior", edits=[PlanEdit("maestro/mod.py", "target_fn", "modify")], issue=None)
    p2 = plan_row("p2prior", edits=[PlanEdit("maestro/mod.py", "helper", "modify")], issue=None)
    # First draft reaches p1 and answers it, so its refusal is V4-only,
    # carrying no answers_prior defect.
    first = {"decision": "plan", "title": "t", "answers_prior": ["p1prior: fixed"], "edits": [
        {"path": "maestro/mod.py", "symbol": "target_fn", "mode": "modify"},
    ]}
    # The fix draft answers the now-shown p1 but its new edit reaches the
    # never-shown p2, which it does not answer.
    fixed = {"decision": "plan", "title": "fixed", "answers_prior": ["p1prior: fixed"], "edits": [
        {"path": "maestro/mod.py", "symbol": "target_fn", "mode": "modify"},
        {"path": "maestro/mod.py", "symbol": "helper", "mode": "modify"},
    ]}
    seam = FakeSeam(first, fixed)
    verdicts: list[ValidityVerdict | None] = [
        ValidityVerdict((Defect("V4", "path-missing", "x"),)), None,
    ]
    out = await run_mint(
        _fuel(body=CLOSURE_BODY), INPUTS, seam=seam, throttled=lambda: False,
        to_plan=_to_plan, validate=lambda _p: verdicts.pop(0),
        evidence=lineage_evidence(closure_tree, [p1, p2]),
    )
    # A prior reached only through the fix-turn edit is not a terminal V3 refusal.
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 1
    # Criterion 2: the fix-turn priors block renders on the open first draft
    # despite the V4-only first refusal.
    assert pl.LINEAGE_PRIORS_MARKER in seam.nodes[1].prompt
    assert "p1prior" in seam.nodes[1].prompt


@pytest.mark.asyncio
async def test_frame_closure_without_hits_has_no_block(closure_tree: Any) -> None:
    seam = FakeSeam({"decision": "plan", "title": "t"})
    body = "The `absent_name` helper is obsolete and its callers should stop using it."
    from tests._lineage_fixtures import lineage_evidence

    out = await run_mint(
        _fuel(body=body), INPUTS, seam=seam, throttled=lambda: False,
        to_plan=_to_plan, validate=lambda _p: None,
        evidence=lineage_evidence(closure_tree, [], gate=False),
    )
    assert out.calls == 1
    assert "Files that reference" not in seam.nodes[0].prompt


def test_frame_closure_words_drop_file_extensions() -> None:
    assert pw._frame_closure_words(["evolution.py", "maestro.toml", "maestro.mod.target_fn"]) == [
        "target_fn",
    ]


def test_closure_row_over_cap_and_docs_tail() -> None:
    from maestro.tree_retrieval import ReferenceHits

    assert pw._closure_row(ReferenceHits("py", ("a.py",), 728)) == "py (728 files): too common to list"
    docs = tuple(f"docs/d{i}.md" for i in range(2))
    row = pw._closure_row(ReferenceHits("w", ("tests/t.py",), 1, docs, 9))
    assert row == "w (1 files): tests/t.py; docs (9): docs/d0.md, docs/d1.md, +7 more"
    docs_only = pw._closure_row(ReferenceHits("w", (), 0, ("docs/a.md",), 1))
    assert docs_only == "w: docs (1): docs/a.md"


@pytest.mark.asyncio
async def test_no_evidence_no_closure_block() -> None:
    seam = FakeSeam(PLAN_DRAFT, PLAN_DRAFT)
    with patch.object(pw, "reference_closure", side_effect=AssertionError("no scan")):
        out = await _mint(seam, [REFUSAL, None], fuel=_fuel(body=CLOSURE_BODY))
    assert out.verdict is MintVerdict.PLAN
    assert all("Files that reference" not in n.prompt for n in seam.nodes)


def test_engine_admits_plan_author() -> None:
    _validate([WorkflowNode("author", "plan_author", "p")], 1)
    assert effective_surface("plan_author", grounded=False) is TOOL_FREE
    assert effective_surface("plan_author", grounded=True).mcp_servers <= {"tree"}


# ── AST pins ─────────────────────────────────────────────────────────────────

_TREE = ast.parse(SRC.read_text(encoding="utf-8"))


def test_module_never_writes() -> None:
    forbidden = {
        "save_evolution_plan", "mark_plan_obsolete", "refine_plan", "update_plan_status",
        "log_gate_activation", "record_invalid", "record_event", "submit_for_review",
    }
    called = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(_TREE) if isinstance(n, ast.Call)
    }
    assert not (called & forbidden)


def test_module_imports_no_writer() -> None:
    forbidden = {
        "maestro.evolution", "maestro.evolution_submission",
        "maestro.planner", "maestro.evolution_quality",
    }
    imported = {
        n.module for n in ast.walk(_TREE) if isinstance(n, ast.ImportFrom) and n.module
    } | {a.name for n in ast.walk(_TREE) if isinstance(n, ast.Import) for a in n.names}
    assert not (imported & forbidden)


def test_module_spells_no_gap_label() -> None:
    constants = [
        n.value for n in ast.walk(_TREE)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert not [c for c in constants if "gap:" in c]


def test_no_defaulted_untrusted_input() -> None:
    for node in ast.walk(_TREE):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            names = [a.arg for a in [*node.args.args, *node.args.kwonlyargs]]
            assert "untrusted_input" not in names


def test_overhaul_flags_are_experimental_config_fields() -> None:
    assert {f.flag for f in EXPERIMENTAL_FLAGS} >= OVERHAUL_FLAGS
    assert {f.name for f in fields(Config)} >= OVERHAUL_FLAGS


@pytest.mark.parametrize("raw", [5, True, "one string", None])
def test_criterion_length_defects_tolerates_non_list_criteria(raw: Any) -> None:
    assert pw.criterion_length_defects({"acceptance_criteria": raw}) == ()
