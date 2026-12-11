"""The pure ``operational_review`` workflow (proposal 170): pack, critic, run."""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.audit_checks import extract_issue_numbers
from maestro.caller_spend import CallerWindowSpend, SpendReading
from maestro.deed_ledger import Deed
from maestro.health_check import HealthSummary
from maestro.memory import VersionRecord
from maestro.pr_owed_act import OwedAct
from maestro.prompts.defaults import OBJECTIVE_PROMPT, select_objective_prompt
from maestro.prompts.operational_review import LENS_OUTPUT_FORMAT, SYNTH_OUTPUT_FORMAT
from maestro.reality_inventory import Problem
from maestro.sdk import _IDENTITY_SLAB_MARKER, ErrorCategory, SDKError
from maestro.taint import FENCE_OPEN, UNTRUSTED_DATA_RULE
from maestro.workflows import operational_review as ops
from maestro.workflows.engine import HaltReason, NodeOutcome, NodeStatus, WorkflowRun
from tests.support.activity_window import steady_activity
from tests.support.workflow_seam_fake import FakeWorkflowSeam, result

LENS_IDS = [
    "lens.spend_vs_outcome", "lens.impact", "lens.stuck_work", "lens.inward_drift",
]


def _spend(callers: int = 1) -> SpendReading:
    by_caller = [CallerWindowSpend("propose_plan", "Evolution", 1.5, 3, None)]
    by_caller += [
        CallerWindowSpend(f"c{i}", "Other", 0.01 * i, 1, None) for i in range(1, callers)
    ]
    return SpendReading(7, 7, 10, 2.0, 2.0 / 7, 0.2, tuple(by_caller))


def _health(conditions: int = 1) -> HealthSummary:
    return HealthSummary(0.8, 1, "stable", 2, None, False, [f"cond {i}" for i in range(conditions)])


def _version(i: int) -> VersionRecord:
    return VersionRecord(
        f"v{i}", f"p{i}", f"plan {i}", "sha", "2026-11-01", 4, 3, 1, 0.5, 9, 0.1, 0, 0, True,
    )


def _inputs(**over: Any) -> ops.EvidenceInputs:
    base: dict[str, Any] = {
        "spend": _spend(),
        "activity": steady_activity(),
        "gate_triggers": {"wip": 4},
        "deeds": [Deed("handoff_delivered", 4712, "handed off", "2026-11-10T00:00:00Z")],
        "deed_total": 5,
        "owed_acts": [(4712, "maestro/evolve/x", OwedAct.WAIT_CI)],
        "owed_acts_error": None,
        "versions": [_version(0)],
        "shipped_capabilities": frozenset({"cli:a", "cli:b"}),
        "measured_problems": [Problem("audit:x", "audit", "x broke", 3)],
        "health": _health(),
    }
    base.update(over)
    return ops.EvidenceInputs(**base)


def _finding(text: str, ids: list[str], derived: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"text": text, "figure_ids": ids, "derived": derived}


GOOD = _finding("propose_plan spent 1.5 USD of 2 USD.", ["caller.propose_plan.usd", "spend.total_usd"])
DERIVED = _finding(
    "propose_plan took 75% of spend.", [],
    {"op": "percent", "operands": ["caller.propose_plan.usd", "spend.total_usd"], "value": 75},
)


def _reply(*findings: dict[str, Any], cost: float = 0.0) -> Any:
    return result(json.dumps({"findings": list(findings)}), cost=cost)


def _run(budget: float = ops.BUDGET_USD, throttled: Any = None) -> WorkflowRun:
    return WorkflowRun(
        label="operational_review:test", budget_usd=budget, max_calls=ops.MAX_CALLS,
        throttled=throttled or (lambda: False),
    )


class _Post:
    def __init__(self) -> None:
        self.texts: list[str] = []

    def __call__(self, text: str) -> str:
        self.texts.append(text)
        return "operational-review-abc"


# ── Stage 0 ───────────────────────────────────────────────────────────


def test_pack_ids_are_unique_and_text_bounded() -> None:
    pack = ops.build_evidence_pack(_inputs())
    assert len(pack.figures) == len(ops._figures(_inputs()))
    assert "[spend.total_usd]" in pack.text
    assert "[owed.wait-ci.count]" in pack.text
    assert len(pack.text) <= ops.MAX_EVIDENCE_PACK_CHARS
    assert pack.entity_ids == frozenset({"4712"})
    assert extract_issue_numbers(pack.text) == set()


def test_pack_caps_every_section() -> None:
    inputs = _inputs(
        spend=_spend(callers=40),
        gate_triggers={f"g{i}": i for i in range(40)},
        deeds=[Deed("d", i, "x", "2026-11-10") for i in range(60)],
        owed_acts=[(i, f"b{i}", OwedAct.CODE_OWED) for i in range(60)],
        versions=[_version(i) for i in range(40)],
        measured_problems=[Problem(f"audit:{i}", "audit", "s", i) for i in range(40)],
        health=_health(conditions=40),
    )
    pack = ops.build_evidence_pack(inputs)
    ids = list(pack.figures)
    assert sum(1 for i in ids if i.startswith("caller.") and i.endswith(".usd")) == ops.MAX_CALLERS
    assert sum(1 for i in ids if i.startswith("gate.")) == ops.MAX_GATE_TRIGGERS
    assert sum(1 for i in ids if i.startswith("version.") and i.endswith(".cost_usd")) == ops.MAX_VERSIONS
    assert sum(1 for i in ids if i.startswith("problem.")) == ops.MAX_PROBLEMS
    assert pack.text.count("- 2026-11-10 d") == ops.MAX_DEEDS
    assert pack.text.count(" code-owed [") == ops.MAX_OWED_ACTS
    assert pack.text.count("- cond ") == ops.MAX_HEALTH_CONDITIONS
    assert pack.figures["owed.code-owed.count"].value == 60
    assert len(pack.text) <= ops.MAX_EVIDENCE_PACK_CHARS


def test_pack_text_truncated_to_cap() -> None:
    with patch.object(ops, "MAX_EVIDENCE_PACK_CHARS", 50):
        pack = ops.build_evidence_pack(_inputs())
    assert len(pack.text) == 50


def test_pack_owed_acts_unavailable_section() -> None:
    pack = ops.build_evidence_pack(_inputs(owed_acts=None, owed_acts_error="gh 403"))
    assert "owed acts: unavailable (gh 403)" in pack.text
    assert not any(i.startswith("owed.") for i in pack.figures)
    bare = ops.build_evidence_pack(_inputs(owed_acts=None))
    assert "unavailable (unknown error)" in bare.text


def test_pack_deed_without_pr_and_fractional_figure() -> None:
    pack = ops.build_evidence_pack(_inputs(deeds=[Deed("prune", None, "pruned", "2026-11-09")]))
    assert "- 2026-11-09 prune: pruned" in pack.text
    assert "[spend.total_usd] spend in window (USD): 2\n" in pack.text
    assert "[health.success_rate] task success rate (fraction): 0.8000" in pack.text


def test_version_cost_note_rolling_not_own() -> None:
    pack = ops.build_evidence_pack(_inputs(versions=[_version(0), _version(1)]))
    assert ops.VERSION_COST_NOTE in pack.text
    assert pack.text.count(ops.VERSION_COST_NOTE) == 1
    assert "rolling SDK spend" in ops.VERSION_COST_NOTE
    assert "not each plan's own cost" in ops.VERSION_COST_NOTE


def test_gate_count_note_states_window() -> None:
    pack = ops.build_evidence_pack(_inputs())
    assert ops.GATE_COUNT_NOTE in pack.text
    assert pack.text.count(ops.GATE_COUNT_NOTE) == 1
    assert str(ops.GATE_TRIGGER_TAIL) in ops.GATE_COUNT_NOTE
    assert "not this evidence window" in ops.GATE_COUNT_NOTE


def test_long_version_title_both_figures_present() -> None:
    long = VersionRecord(
        "v0", "p0", "T" * 60, "sha", "2026-11-01", 4, 3, 1, 0.5, 9, 0.1, 0, 0, True,
    )
    pack = ops.build_evidence_pack(_inputs(versions=[long]))
    assert "version.0.cost_usd" in pack.figures
    assert "version.0.tasks_succeeded" in pack.figures
    for line in pack.text.splitlines():
        assert len(line) <= ops.MAX_LINE_CHARS


# ── Stage 2 critic ────────────────────────────────────────────────────


def _crit(*raw: dict[str, Any], inputs: ops.EvidenceInputs | None = None,
          pack: ops.EvidencePack | None = None) -> tuple[list[ops.Finding], list[ops.Dropped]]:
    inputs = inputs or _inputs()
    pack = pack or ops.build_evidence_pack(inputs)
    findings, bad = ops.parse_findings("lens.x", {"findings": list(raw)})
    assert bad == []
    return ops.critique(findings, inputs, pack)


def test_critic_keeps_backed_finding_unchanged() -> None:
    kept, dropped = _crit(GOOD, DERIVED)
    assert dropped == []
    assert [k.text for k in kept] == [GOOD["text"], DERIVED["text"]]


def test_critic_drops_unknown_figure() -> None:
    _, dropped = _crit(_finding("x", ["nope.id"]))
    assert [d.reason for d in dropped] == ["unknown_figure"]


def test_value_mismatch_reachable_from_untampered_derived_value() -> None:
    # No tampering: the pack and recompute both derive from the same inputs, so
    # value_mismatch can only come from a model-supplied derived.value that
    # disagrees with _apply over the recomputed operands.
    wrong = _finding(
        "x", [], {"op": "sum", "operands": ["spend.total_usd", "deeds.total"], "value": 999.0}
    )
    _, dropped = _crit(wrong)
    assert [d.reason for d in dropped] == ["value_mismatch"]


def test_critic_drops_wrong_derived_value_and_zero_divisor() -> None:
    wrong = _finding("x", [], {"op": "ratio", "operands": ["spend.total_usd", "deeds.total"], "value": 9})
    zero = _finding("x", [], {"op": "ratio", "operands": ["spend.total_usd", "gate.wip.count"], "value": 1})
    arity = _finding("x", [], {"op": "difference", "operands": ["spend.total_usd"], "value": 1})
    inputs = _inputs(gate_triggers={"wip": 0})
    _, dropped = _crit(wrong, zero, arity, inputs=inputs)
    assert [d.reason for d in dropped] == ["value_mismatch"] * 3


def test_critic_derived_sum_and_difference_kept() -> None:
    s = _finding("total 7", [], {"op": "sum", "operands": ["spend.total_usd", "deeds.total"], "value": 7})
    d = _finding("gap 3", [], {"op": "difference", "operands": ["deeds.total", "spend.total_usd"], "value": 3})
    r = _finding("ratio 0.4", [], {"op": "ratio", "operands": ["spend.total_usd", "deeds.total"], "value": 0.4})
    kept, dropped = _crit(s, d, r)
    assert dropped == []
    assert len(kept) == 3


def test_judge_finding_drops_cross_version_cost_combo() -> None:
    inputs = _inputs(versions=[_version(0), _version(1)])
    ops_list = ["sum", "difference", "ratio", "percent"]
    values = {"sum": 1.0, "difference": 0.0, "ratio": 1.0, "percent": 100.0}
    findings = [
        _finding(
            f"versions cost {op}",
            [],
            {"op": op, "operands": ["version.0.cost_usd", "version.1.cost_usd"], "value": values[op]},
        )
        for op in ops_list
    ]
    _, dropped = _crit(*findings, inputs=inputs)
    assert [d.reason for d in dropped] == ["cross_version_cost"] * 4
    assert "cross_version_cost" in ops.DROP_REASONS
    assert set(ops_list) == ops.ALLOWED_OPS


_NARY = ["caller.propose_plan.usd", "caller.c1.usd", "spend.total_usd"]


def _two_material() -> SpendReading:
    # 0.6 + 0.8 = 1.4 over 2.0: share 70% (first-operand share would be 30%),
    # and the numerator sum 1.4 is within tolerance of no single figure.
    return SpendReading(7, 7, 10, 2.0, 2.0 / 7, 0.2, (
        CallerWindowSpend("propose_plan", "Evolution", 0.6, 3, None),
        CallerWindowSpend("c1", "Other", 0.8, 1, None),
    ))


def test_critic_nary_percent_kept() -> None:
    f = _finding("propose_plan and c1 took 70% of spend.", [], {"op": "percent", "operands": _NARY, "value": 70.0})
    kept, dropped = _crit(f, inputs=_inputs(spend=_two_material()))
    assert dropped == []
    assert len(kept) == 1


def test_critic_nary_ratio_mismatch_dropped() -> None:
    f = _finding("x", [], {"op": "ratio", "operands": _NARY, "value": 0.5})
    _, dropped = _crit(f, inputs=_inputs(spend=_spend(callers=2)))
    assert [d.reason for d in dropped] == ["value_mismatch"]


def test_critic_nary_numerator_sum_backs_numeral() -> None:
    f = _finding("together 1.4 USD, 70% of spend.", [], {"op": "percent", "operands": _NARY, "value": 70.0})
    kept, dropped = _crit(f, inputs=_inputs(spend=_two_material()))
    assert dropped == []
    assert len(kept) == 1


def test_critic_nary_first_operand_share_mismatch() -> None:
    f = _finding("x", [], {"op": "percent", "operands": _NARY, "value": 30.0})
    _, dropped = _crit(f, inputs=_inputs(spend=_two_material()))
    assert [d.reason for d in dropped] == ["value_mismatch"]


def test_critic_share_with_repeated_operand_dropped() -> None:
    ids = ["caller.propose_plan.usd", "caller.propose_plan.usd", "spend.total_usd"]
    f = _finding("propose_plan took 60% of spend.", [], {"op": "percent", "operands": ids, "value": 60.0})
    _, dropped = _crit(f, inputs=_inputs(spend=_two_material()))
    assert [d.reason for d in dropped] == ["bad_op"]


def test_critic_nary_unrelated_numeral_still_dropped() -> None:
    f = _finding("75.5% of spend over 42 runs.", [], {"op": "percent", "operands": _NARY, "value": 75.5})
    _, dropped = _crit(f, inputs=_inputs(spend=_spend(callers=2)))
    assert [d.reason for d in dropped] == ["unbacked_numeral"]


def test_critic_nary_zero_denominator_dropped() -> None:
    ops_ids = ["spend.total_usd", "deeds.total", "gate.wip.count"]
    f = _finding("x", [], {"op": "ratio", "operands": ops_ids, "value": 1})
    _, dropped = _crit(f, inputs=_inputs(gate_triggers={"wip": 0}))
    assert [d.reason for d in dropped] == ["value_mismatch"]


def test_critic_difference_stays_binary() -> None:
    f = _finding("x", [], {"op": "difference", "operands": _NARY, "value": -0.49})
    _, dropped = _crit(f, inputs=_inputs(spend=_spend(callers=2)))
    assert [d.reason for d in dropped] == ["value_mismatch"]


def test_critic_drops_bad_op() -> None:
    _, dropped = _crit(_finding("x", [], {"op": "median", "operands": ["spend.total_usd"], "value": 2}))
    assert [d.reason for d in dropped] == ["bad_op"]


def test_critic_drops_unbacked_numeral() -> None:
    _, dropped = _crit(_finding("spend was 2 USD over 42 days", ["spend.total_usd"]))
    assert [d.reason for d in dropped] == ["unbacked_numeral"]


def test_critic_entity_id_backs_numeral() -> None:
    kept, _ = _crit(_finding("PR 4712 waits on CI", ["owed.wait-ci.count"]))
    assert len(kept) == 1


def test_parse_findings_rejects_bad_shapes() -> None:
    _, bad = ops.parse_findings("n", [1])
    assert [d.reason for d in bad] == ["malformed"]
    shapes: list[Any] = [
        "str",
        {"text": 1, "figure_ids": []},
        {"text": "t", "figure_ids": [1]},
        {"text": "t", "figure_ids": [], "derived": "x"},
        {"text": "t", "figure_ids": [], "derived": {"op": 1, "operands": [], "value": 1}},
        {"text": "t", "figure_ids": [], "derived": {"op": "sum", "operands": [1], "value": 1}},
        {"text": "t", "figure_ids": [], "derived": {"op": "sum", "operands": [], "value": True}},
    ]
    kept, bad = ops.parse_findings("n", {"findings": shapes})
    assert kept == []
    assert len(bad) == len(shapes)


def test_rewrite_hash_refs() -> None:
    assert ops.rewrite_hash_refs("fix #4712 and #1") == "fix PR 4712 and PR 1"


def test_post_bounded() -> None:
    long = [ops.Finding("x" * 5000, (), None)]
    text = ops.render_findings("T", long, 0, HaltReason.CALLS)
    assert len(text) == ops.MAX_POST_CHARS
    assert text.endswith("Run halted: calls.")


# ── Stage 1 nodes ─────────────────────────────────────────────────────


def test_lens_nodes_shape() -> None:
    nodes = ops.build_lens_nodes(ops.build_evidence_pack(_inputs()))
    assert [n.node_id for n in nodes] == LENS_IDS
    for node in nodes:
        assert node.caller == ops.LENS_CALLER
        assert node.system == select_objective_prompt() == OBJECTIVE_PROMPT
        assert _IDENTITY_SLAB_MARKER not in (node.system or "")
        assert node.output_format is LENS_OUTPUT_FORMAT


def test_synth_node_refences_lens_findings() -> None:
    pack = ops.build_evidence_pack(_inputs())
    node = ops.build_synth_node(pack, {"lens.impact": [
        ops.Finding("t", ("a",), None),
        ops.Finding("d", (), ops.Derived("sum", ("a", "b"), 3.0)),
    ]})
    assert '"op": "sum"' in node.prompt
    assert node.caller == ops.SYNTH_CALLER
    assert FENCE_OPEN in node.prompt
    assert "ref=lens.impact" in node.prompt
    assert UNTRUSTED_DATA_RULE in node.prompt
    assert node.output_format is SYNTH_OUTPUT_FORMAT
    assert node.system == OBJECTIVE_PROMPT


# ── Full run ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_happy_path_synth_after_lenses() -> None:
    script = {i: _reply(GOOD) for i in LENS_IDS}
    script["synth"] = _reply(DERIVED, _finding("nope 77", ["spend.total_usd"]))
    seam = FakeWorkflowSeam(script)
    run = _run()
    post = _Post()
    with patch.object(ops, "fan_out", wraps=ops.fan_out) as spy:
        outcome = await ops.run_operational_review(
            _inputs(), seam=seam, run=run, post=post, untrusted_input=False,
        )
    assert seam.peak <= ops.LENS_WIDTH
    assert seam.started[-1] == "synth"
    assert sorted(seam.started[:-1]) == sorted(LENS_IDS)
    assert all(label == "operational_review:test" for label in seam.labels)
    assert run.calls == 5
    assert [c.kwargs["untrusted_input"] for c in spy.call_args_list] == [False, True]
    assert post.texts == [outcome.posted_text]
    assert outcome.message_id == "operational-review-abc"
    assert [k.text for k in outcome.kept] == [DERIVED["text"]]
    assert [d.reason for d in outcome.dropped] == ["unbacked_numeral"]
    assert outcome.posted_text.startswith("Operational review\n")
    assert outcome.halt is None


@pytest.mark.asyncio
async def test_budget_clamp_halts_waiting_lenses_and_synth() -> None:
    script = {i: _reply(GOOD, cost=2.0) for i in LENS_IDS}
    seam = FakeWorkflowSeam(script)
    post = _Post()
    outcome = await ops.run_operational_review(
        _inputs(), seam=seam, run=_run(), post=post, untrusted_input=False,
    )
    assert "synth" not in seam.started
    assert len(seam.started) == 2
    assert outcome.halt is HaltReason.BUDGET
    assert "Run halted: budget." in post.texts[0]
    assert post.texts[0].startswith("Operational review (lens findings, unsynthesised)")


@pytest.mark.asyncio
async def test_throttle_flip_mid_run_named_in_post() -> None:
    flag = {"on": False}

    def flip(_: Any) -> None:
        flag["on"] = True

    seam = FakeWorkflowSeam({i: _reply(GOOD) for i in LENS_IDS}, on_call=flip)
    post = _Post()
    outcome = await ops.run_operational_review(
        _inputs(), seam=seam, run=_run(throttled=lambda: flag["on"]), post=post,
        untrusted_input=False,
    )
    assert outcome.halt is HaltReason.THROTTLE
    assert "Run halted: throttle." in post.texts[0]


@pytest.mark.asyncio
async def test_synth_transient_and_empty_fall_back_to_mechanical() -> None:
    for synth in (
        SDKError("stall", category=ErrorCategory.STREAM_STALL),
        _reply(),
        result("not json"),
    ):
        script: dict[str, Any] = {i: _reply(GOOD) for i in LENS_IDS}
        script["synth"] = synth
        post = _Post()
        outcome = await ops.run_operational_review(
            _inputs(), seam=FakeWorkflowSeam(script), run=_run(), post=post,
            untrusted_input=False,
        )
        assert post.texts[0].startswith("Operational review (lens findings, unsynthesised)")
        assert len(outcome.kept) == 4


@pytest.mark.asyncio
async def test_nothing_recomputable_names_dropped_count_and_skips_synth() -> None:
    script: dict[str, Any] = {i: _reply(_finding("x", ["bad.id"])) for i in LENS_IDS}
    script["lens.impact"] = result("{not json")
    seam = FakeWorkflowSeam(script)
    post = _Post()
    outcome = await ops.run_operational_review(
        _inputs(), seam=seam, run=_run(), post=post, untrusted_input=True,
    )
    assert "synth" not in seam.started
    assert "nothing recomputable" in post.texts[0]
    assert "All 4 findings were dropped" in post.texts[0]
    assert sorted(d.reason for d in outcome.dropped) == ["malformed"] + ["unknown_figure"] * 3


@pytest.mark.asyncio
async def test_hash_refs_rewritten_in_post() -> None:
    seeded = _finding("PR #4712 waits on CI.", ["owed.wait-ci.count"])
    script: dict[str, Any] = {i: _reply(seeded) for i in LENS_IDS}
    script["synth"] = _reply(seeded)
    post = _Post()
    await ops.run_operational_review(
        _inputs(), seam=FakeWorkflowSeam(script), run=_run(), post=post, untrusted_input=False,
    )
    assert extract_issue_numbers(post.texts[0]) == set()
    assert "PR 4712" in post.texts[0]


@pytest.mark.asyncio
async def test_non_transient_error_propagates_without_post() -> None:
    post = _Post()
    seam = FakeWorkflowSeam({"lens.impact": RuntimeError("boom")})
    with pytest.raises(RuntimeError, match="boom"):
        await ops.run_operational_review(
            _inputs(), seam=seam, run=_run(), post=post, untrusted_input=False,
        )
    assert post.texts == []


def test_halted_outcome_reads_nothing() -> None:
    out = NodeOutcome("lens.x", NodeStatus.HALTED, None, untrusted_input=False)
    pack = ops.build_evidence_pack(_inputs())
    assert ops._read_outcome(out, _inputs(), pack) == ([], [])


# ── Module purity ─────────────────────────────────────────────────────

_SOURCE = Path(ops.__file__)
_BANNED = {
    "maestro.consciousness", "maestro.loop_state", "maestro.evolution_fuel",
    "maestro.gap_store", "maestro.memory", "maestro.health_check",
    "maestro.reality_inventory", "maestro.audit_checks", "maestro.cli", "maestro.agent",
}


def _eager_imports(tree: ast.Module) -> set[str]:
    out: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
    return out


def test_workflow_module_eager_imports_exclude_state_owners() -> None:
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    assert _eager_imports(tree) & _BANNED == set()
    guarded = [
        n for n in tree.body
        if isinstance(n, ast.If) and isinstance(n.test, ast.Name) and n.test.id == "TYPE_CHECKING"
    ]
    typed = {s.module for g in guarded for s in g.body if isinstance(s, ast.ImportFrom)}
    assert {"maestro.memory", "maestro.health_check", "maestro.deed_ledger"} <= typed


def test_workflow_module_writes_no_file() -> None:
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    called = {
        (n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", ""))
        for n in ast.walk(tree) if isinstance(n, ast.Call)
    }
    assert called & {"open", "write_text", "atomic_write", "append_jsonl_row"} == set()


def test_eager_import_probe_fires_on_seeded_fault() -> None:
    seeded = ast.parse("import maestro.memory\nfrom maestro.agent import X\n")
    assert _eager_imports(seeded) & _BANNED == {"maestro.memory", "maestro.agent"}


def test_drop_reasons_cover_every_emitted_reason() -> None:
    # Scope: string literals passed to ``Dropped`` (positional or ``reason=``)
    # and literal returns of ``judge_finding``/``_judge*``; a reason routed
    # through another helper must be added to that helper's name filter here.
    tree = ast.parse(inspect.getsource(ops))
    emitted: set[str] = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "Dropped" and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str)):
            emitted.add(node.args[1].value)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Dropped":
            emitted.update(kw.value.value for kw in node.keywords
                           if kw.arg == "reason" and isinstance(kw.value, ast.Constant)
                           and isinstance(kw.value.value, str))
        if isinstance(node, ast.FunctionDef) and (node.name == "judge_finding" or node.name.startswith("_judge")):
            for ret in ast.walk(node):
                if (isinstance(ret, ast.Return) and isinstance(ret.value, ast.Constant)
                        and isinstance(ret.value.value, str)):
                    emitted.add(ret.value.value)
    assert emitted == ops.DROP_REASONS
