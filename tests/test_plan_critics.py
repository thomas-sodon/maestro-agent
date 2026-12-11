"""The K1-K3 plan critics module (proposal 166, shadow increment)."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from maestro.call_policy import CALL_POLICIES, SessionScope, tier_effort
from maestro.cost_tracking import CALLER_GROUPS
from maestro.memory import EvolutionPlan
from maestro.planning import plan_critics as pc
from maestro.planning.plan_critics import (
    CriticDecision,
    CriticPass,
    LensVerdict,
    count_refutations,
    decide,
    draft_text,
    needs_mechanism,
    needs_premise,
    parse_lens,
    render_draft,
    run_plan_critics,
    select_lenses,
    shadow_detail,
)
from maestro.planning.plan_edits import ForcedCallsite, PlanEdit, UnaffectedSite, format_edit
from maestro.prompts.plan_critic import CRITIC_LENSES
from maestro.sdk import ErrorCategory, QueryResult, SDKError
from maestro.setting_sources import CALLER_SETTING_SOURCES, PROJECT_SOURCES
from maestro.taint import mark_untrusted
from maestro.tool_surface import PLANNING_READ_ONLY
from maestro.workflows.citations import (
    Citation,
    CitationContext,
    CitationKind,
    CitationVerifierError,
)
from maestro.workflows.engine import NodeOutcome, NodeStatus, WorkflowNode

K1, K2, K3 = CRITIC_LENSES
_TAGS = (pc.NEEDED_CALLER, pc.PREMISE_CALLER, pc.MECHANISM_CALLER)


def _plan(**over: Any) -> EvolutionPlan:
    base: dict[str, Any] = {
        "plan_id": "p1", "title": "Tidy helper", "category": "maintenance",
        "rationale": "the helper is duplicated in two modules",
        "proposed_changes": ["merge the helper"], "files_affected": [],
        "expected_impact": "",
        "acceptance_criteria": ["one helper remains"],
        "verify_refs": ["tests/test_x.py::test_one"],
        "edits": [PlanEdit("maestro/x.py", "helper", "modify")],
    }
    base.update(over)
    return EvolutionPlan(**base)


class _Plans:
    def __init__(self, *, raises: bool = False) -> None:
        self.raises = raises

    def get_plan(self, plan_id: str) -> Any:
        if self.raises:
            raise OSError("disk")
        return _plan() if plan_id == "known" else None


def _ctx(*, raises: bool = False) -> CitationContext:
    tree = MagicMock()
    tree.root = MagicMock(is_dir=MagicMock(return_value=False))
    return CitationContext(tree=tree, plans=_Plans(raises=raises), commits=MagicMock())


def _done(reply: Any) -> NodeOutcome:
    return NodeOutcome(
        "n", NodeStatus.DONE, mark_untrusted("workflow_node", "n", json.dumps(reply)),
        untrusted_input=True, cost_usd=0.1,
    )


_KNOWN = {"kind": "plan", "target": "known"}
_UNKNOWN = {"kind": "plan", "target": "missing"}


# ── registry pins ────────────────────────────────────────────────────────────


def test_node_constants_match_rubric() -> None:
    assert K1.caller == pc.NEEDED_CALLER
    assert K2.caller == pc.PREMISE_CALLER
    assert K3.caller == pc.MECHANISM_CALLER


@pytest.mark.parametrize("tag", _TAGS)
def test_policy_pins(tag: str) -> None:
    policy = CALL_POLICIES[tag]
    assert policy.scope is SessionScope.SINGLE_USE
    assert policy.phase == "evolution"
    assert policy.surface is PLANNING_READ_ONLY
    assert CALLER_GROUPS[tag] == "Evolution"
    assert CALLER_SETTING_SOURCES[tag] == PROJECT_SOURCES


def test_tier_efforts() -> None:
    assert tier_effort(pc.NEEDED_CALLER) == "medium"
    assert tier_effort(pc.PREMISE_CALLER) == "high"
    assert tier_effort(pc.MECHANISM_CALLER) == "high"


# ── triggers ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("text", [
    "set [loop] foo_bar to 3", "the accept_rate is low", "refusals rose 37%",
])
def test_premise_fires(text: str) -> None:
    assert needs_premise(text) is True


@pytest.mark.parametrize("text", [
    "merge two helpers into one",
    "- modify maestro/planning/plan_validity.py::check_targets",
    "pytest passes at 100% coverage",
])
def test_premise_quiet(text: str) -> None:
    assert needs_premise(text) is False


@pytest.mark.parametrize("plan,text", [
    (_plan(), "gate on plan_lineage_enabled"),
    (_plan(), "honour trust_forwarded_for here"),
    (_plan(), "toggle widget_enabled"),
    (_plan(edits=[PlanEdit("tests/structural_guards.py")]), "plain"),
    (_plan(edits=[PlanEdit("docs/proposals/core/1-x.md")]), "plain"),
    (_plan(), "keeps the invariant"),
    (_plan(), "see docs/proposals/ readme"),
    (_plan(parent_plan_id="prop-1"), "plain"),
])
def test_mechanism_fires(plan: EvolutionPlan, text: str) -> None:
    assert needs_mechanism(plan, text) is True


def test_mechanism_quiet_on_plain_change() -> None:
    assert needs_mechanism(_plan(), "merge two helpers") is False


def test_select_lenses() -> None:
    assert select_lenses(_plan(), "plain") == (K1,)
    assert select_lenses(_plan(), "[loop] x_y invariant") == (K1, K2, K3)


# ── draft ────────────────────────────────────────────────────────────────────


def test_draft_carries_evidence_and_refs_and_is_capped() -> None:
    text = draft_text(_plan(verify_refs=None, existing_owner="m.py::f"))
    assert "verify: none" in text
    assert "m.py::f" in text
    assert "duplicated" in text
    long = draft_text(_plan(rationale="x" * 10_000))
    assert len(long) == pc.CRITIC_DRAFT_MAX_CHARS
    assert long.endswith("[truncated]")


def test_draft_puts_evidence_first_and_skips_repeated_changes() -> None:
    edit = PlanEdit("maestro/a.py", "f")
    plan = _plan(edits=[edit], proposed_changes=[format_edit(edit), "other"])
    text = draft_text(plan)
    assert text.count(format_edit(edit)) == 1
    assert "- other" in text
    assert text.index("Evidence:") < text.index("Edits:")
    assert not text.endswith("[truncated]")


def test_draft_lists_unaffected_sites_only_when_non_null() -> None:
    plain = draft_text(_plan())
    assert "Unaffected sites:" not in plain
    site = UnaffectedSite("tests/a.py", "", "different symbol: Q.x")
    text = draft_text(_plan(unaffected_sites=[site]))
    assert text.startswith(plain)
    assert text.endswith("\nUnaffected sites:\n- tests/a.py (every site) \u2014 different symbol: Q.x")


def test_draft_lists_forced_callsites_only_when_non_null() -> None:
    plain = draft_text(_plan())
    assert "Forced call sites:" not in plain
    fc = ForcedCallsite("maestro/c.py", "maestro/a.py::f", "delete")
    text = draft_text(_plan(forced_callsites=[fc]))
    assert text.startswith(plain)
    assert text.endswith("\nForced call sites:\n- maestro/c.py \u2014 call sites of maestro/a.py::f (delete)")


def test_prompt_names_citation_contract() -> None:
    prompt = pc.critic_prompt(K1, render_draft(_plan()))
    for reader in ("read_source", "grep_source", "find_definition", "list_cli_surface"):
        assert reader in prompt
    assert "7-40" in prompt
    assert render_draft(_plan()).source_kind == "workflow_node"


# ── parsing and counting ─────────────────────────────────────────────────────


def test_parse_non_done_is_incomplete() -> None:
    halted = NodeOutcome("n", NodeStatus.HALTED, None, untrusted_input=True)
    assert parse_lens(K1, halted).verdict == pc.INCOMPLETE


@pytest.mark.parametrize("text", ["not json", "[1]", '{"verdict": "MAYBE"}'])
def test_parse_unusable_is_incomplete(text: str) -> None:
    out = NodeOutcome(
        "n", NodeStatus.DONE, mark_untrusted("workflow_node", "n", text), untrusted_input=True,
    )
    assert parse_lens(K1, out).verdict == pc.INCOMPLETE


@pytest.mark.parametrize("raw", [
    "oops", {"kind": "plan"}, {"kind": "bogus", "target": "x"},
    {"kind": "plan", "target": "x", "quote": 3}, {"kind": "plan", "target": "x", "args": []},
])
def test_parse_malformed_citation(raw: Any) -> None:
    v = parse_lens(K1, _done({"verdict": "REJECT", "class": "A", "citations": [raw]}))
    assert v.malformed is True


def test_parse_single_citation_and_bad_class() -> None:
    v = parse_lens(K1, _done({"verdict": "REJECT", "class": "Z", "citations": _KNOWN}))
    assert v.cls is None
    assert v.citations == (Citation(CitationKind.PLAN, "known"),)


def _verdict(reply: dict[str, Any], lens: Any = K1) -> LensVerdict:
    return parse_lens(lens, _done(reply))


def test_reject_without_citation_is_uncounted() -> None:
    [v] = count_refutations([_verdict({"verdict": "REJECT", "class": "A"})], _ctx())
    assert v.counted is False


def test_one_unverified_citation_uncounts() -> None:
    reply = {"verdict": "REJECT", "class": "A", "citations": [_KNOWN, _UNKNOWN]}
    [v] = count_refutations([_verdict(reply)], _ctx())
    assert v.counted is False


def test_malformed_citation_uncounts() -> None:
    reply = {"verdict": "REJECT", "class": "A", "citations": [_KNOWN, "bad"]}
    [v] = count_refutations([_verdict(reply)], _ctx())
    assert v.counted is False


def test_all_verified_counts() -> None:
    keep = _verdict({"verdict": "KEEP"})
    reply = {"verdict": "REJECT", "class": "A", "citations": [_KNOWN]}
    out = count_refutations([keep, _verdict(reply, K2)], _ctx())
    assert [v.counted for v in out] == [False, True]


def test_verifier_error_raises() -> None:
    reply = {"verdict": "REJECT", "class": "A", "citations": [_KNOWN]}
    with pytest.raises(CitationVerifierError):
        count_refutations([_verdict(reply)], _ctx(raises=True))


# ── B2 ───────────────────────────────────────────────────────────────────────


def _lv(key: str, verdict: str, cls: str | None = None, counted: bool = False) -> LensVerdict:
    return LensVerdict(key, verdict, cls, counted=counted)


def test_in_class_reject_obsoletes() -> None:
    out = decide([_lv("K1", "KEEP"), _lv("K2", "REJECT", "B", counted=True)])
    assert out.decision is CriticDecision.WOULD_OBSOLETE
    assert out.reason == "[invalid:V8:K2]"


def test_out_of_class_reject_keeps() -> None:
    assert decide([_lv("K2", "REJECT", "A", counted=True)]).decision is CriticDecision.KEEP


def test_uncounted_reject_keeps() -> None:
    assert decide([_lv("K1", "REJECT", "A")]).decision is CriticDecision.KEEP


def test_counted_request_changes_revises() -> None:
    out = decide([_lv("K1", "REQUEST_CHANGES", counted=True)])
    assert out.decision is CriticDecision.WOULD_REVISE


def test_incomplete() -> None:
    assert decide([_lv("K1", pc.INCOMPLETE)]).decision is CriticDecision.INCOMPLETE


def test_obsolete_beats_incomplete() -> None:
    out = decide([_lv("K1", pc.INCOMPLETE), _lv("K3", "REJECT", "G", counted=True)])
    assert out.decision is CriticDecision.WOULD_OBSOLETE


def test_incomplete_beats_revise() -> None:
    out = decide([_lv("K1", "REQUEST_CHANGES", counted=True), _lv("K2", pc.INCOMPLETE)])
    assert out.decision is CriticDecision.INCOMPLETE


@pytest.mark.parametrize("status", [NodeStatus.HALTED, NodeStatus.TRANSIENT_FAILED])
def test_failed_nodes_incomplete(status: NodeStatus) -> None:
    v = parse_lens(K1, NodeOutcome("n", status, None, untrusted_input=True))
    assert decide([v]).decision is CriticDecision.INCOMPLETE


# ── the run ──────────────────────────────────────────────────────────────────


class _Seam:
    def __init__(self, reply: Any) -> None:
        self.reply = reply
        self.nodes: list[WorkflowNode] = []

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.nodes.append(node)
        return QueryResult(response="", structured_output=self.reply)


@pytest.mark.asyncio
async def test_run_records_bounds_and_prompts() -> None:
    plan = _plan(rationale="evidence: [loop] foo_bar is 2; keeps the invariant")
    seam = _Seam({"verdict": "KEEP"})
    captured: dict[str, Any] = {}
    real = pc.fan_out

    async def _spy(nodes: Any, width: int, **kw: Any) -> Any:
        captured.update(width=width, run=kw["run"], untrusted=kw["untrusted_input"])
        return await real(nodes, width, **kw)

    throttled = lambda: False  # noqa: E731
    with patch.object(pc, "fan_out", _spy):
        result = await run_plan_critics(plan, ctx=_ctx(), seam=seam, throttled=throttled)
    assert captured["width"] == 2
    assert captured["untrusted"] is True
    run = captured["run"]
    assert run.label == "plan_critic:p1"
    assert run.budget_usd == 4.0
    assert run.max_calls == 10
    assert run.throttled is throttled
    assert [n.caller for n in seam.nodes] == list(_TAGS)
    for node in seam.nodes:
        assert "keeps the invariant" in node.prompt
        assert "tests/test_x.py::test_one" in node.prompt
        assert node.output_format is pc.CRITIC_OUTPUT_FORMAT
    assert result.decision is CriticDecision.KEEP
    assert result.untrusted_input is True
    assert result.calls == 3


@pytest.mark.asyncio
async def test_throttled_run_is_incomplete() -> None:
    seam = _Seam({"verdict": "KEEP"})
    result = await run_plan_critics(_plan(), ctx=_ctx(), seam=seam, throttled=lambda: True)
    assert seam.nodes == []
    assert result.decision is CriticDecision.INCOMPLETE


class _MixedSeam:
    """K1 fails schema validation; K2 returns *reply*; K3 keeps."""

    def __init__(self, reply: Any, category: Any = None) -> None:
        self.reply = reply
        self.category = category

    async def call(self, node: WorkflowNode) -> QueryResult:
        if node.caller == pc.NEEDED_CALLER:
            raise SDKError("bad", category=self.category or ErrorCategory.STRUCTURED_OUTPUT_INVALID)
        if node.caller == pc.PREMISE_CALLER:
            return QueryResult(response="", structured_output=self.reply)
        return QueryResult(response="", structured_output={"verdict": "KEEP"})


@pytest.mark.asyncio
async def test_schema_invalid_lens_is_incomplete_not_whole_panel() -> None:
    reply = {"verdict": "REJECT", "class": "B", "citations": []}
    with patch.object(pc, "count_refutations", lambda vs, ctx: tuple(
        replace(v, counted=v.verdict == "REJECT") for v in vs
    )):
        result = await run_plan_critics(
            _plan(rationale="evidence: [loop] foo_bar is 2; keeps the invariant"),
            ctx=_ctx(), seam=_MixedSeam(reply), throttled=lambda: False,
        )
    by_key = {v.key: v.verdict for v in result.verdicts}
    assert by_key["K1"] == pc.INCOMPLETE
    assert by_key["K2"] == "REJECT"
    assert result.decision is CriticDecision.WOULD_OBSOLETE
    assert result.reason == "[invalid:V8:K2]"


@pytest.mark.asyncio
async def test_lens_seam_reraises_other_errors() -> None:
    with pytest.raises(SDKError) as info:
        await run_plan_critics(
            _plan(rationale="evidence: [loop] foo_bar is 2; keeps the invariant"),
            ctx=_ctx(), seam=_MixedSeam({"verdict": "KEEP"}, ErrorCategory.AUTH),
            throttled=lambda: False,
        )
    assert info.value.category is ErrorCategory.AUTH


def test_shadow_detail_bounded() -> None:
    critic = CriticPass(
        decision=CriticDecision.KEEP, reason="",
        verdicts=(
            _lv("K1", "REQUEST_CHANGES", counted=True),
            _lv("K2", "REJECT", "B", counted=True),
            _lv("K3", pc.INCOMPLETE),
        ),
        usd=123.456, calls=3, untrusted_input=True,
    )
    detail = shadow_detail("p" * 500, "abcdef0123456789", critic)
    assert len(detail) <= 200
    assert "hash:abcdef012345 " in detail
    assert "K1:REQUEST_CHANGES*" in detail
    assert "K2:REJECT*:B" in detail
    assert "K3:INCOMPLETE" in detail
    assert detail.endswith("usd:123.46")
