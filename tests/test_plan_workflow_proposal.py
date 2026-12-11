"""The mint workflow's ``proposal`` decision: a slice chain for a gap too large for one plan."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro import evolution as evolution_module
from maestro.memory import EvolutionPlan
from maestro.plan_review_message import VERIFY_REF_MAX_CHARS
from maestro.planning.plan_edits import EDIT_MODES
from maestro.planning.plan_validity import Defect, ValidityVerdict
from maestro.planning.plan_workflow import (
    AUTHOR_INSTRUCTIONS,
    AUTHOR_OUTPUT_FORMAT,
    AUTHOR_PROPOSAL_INSTRUCTIONS,
    AUTHOR_PROPOSAL_OUTPUT_FORMAT,
    MINT_DRAFT_STR_MAX_CHARS,
    NO_PLAN_REASON_MAX_CHARS,
    MintParseError,
    MintVerdict,
    parse_draft,
    run_mint,
)
from maestro.tree_retrieval import TreeView
from maestro.types import (
    ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS,
    ACCEPTANCE_CRITERIA_MAX_ITEMS,
    PROPOSAL_GOAL_MAX_CHARS,
    PROPOSAL_MAX_SLICES,
)
from tests._lineage_fixtures import lineage_evidence
from tests.test_plan_workflow import INPUTS, LONG_BODY, FakeSeam, _fuel, _outcome


def _slice(title: str, path: str = "maestro/mod.py", symbol: str = "lonely") -> dict[str, Any]:
    return {"title": title, "edits": [{"path": path, "symbol": symbol, "mode": "modify"}]}


def _proposal(*slices: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "decision": "proposal", "proposal_title": "Staged removal",
        "proposal_goal": "Remove the redundant field", "slices": list(slices), **extra,
    }


CHAIN = _proposal(_slice("one"), _slice("two"), _slice("three"))
LONE = {"decision": "plan", "title": "lone", "edits": []}
FILES_4 = ValidityVerdict((Defect("V5", "files", "4"),))


def _to_plan(draft: dict[str, Any]) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=uuid.uuid4().hex[:8], title=str(draft["title"]), category="maintenance",
        rationale="r", proposed_changes=[], files_affected=[], expected_impact="",
    )


class Validator:
    def __init__(self, *verdicts: ValidityVerdict | None) -> None:
        self.verdicts = list(verdicts)
        self.calls: list[tuple[str, list[str]]] = []

    def __call__(
        self, plan: EvolutionPlan, /, *, predecessors: tuple[EvolutionPlan, ...] = (),
    ) -> ValidityVerdict | None:
        self.calls.append((plan.title, [p.title for p in predecessors]))
        return self.verdicts.pop(0)


async def _mint(
    seam: FakeSeam, validator: Validator, *, allow: bool = True, evidence: Any = None,
    body: str = LONG_BODY,
) -> Any:
    return await run_mint(
        _fuel(body=body), INPUTS, seam=seam, throttled=lambda: False, to_plan=_to_plan,
        validate=validator, evidence=evidence, allow_proposal=allow,
    )


# ── The contract and flag-off byte identity ─────────────────────────────────


def test_author_output_format_unchanged_flag_off() -> None:
    bounded = {"type": "string", "maxLength": 400}
    snapshot = {
        "type": "json_schema",
        "schema": {
            "type": "object",
            "properties": {
                "decision": {"type": "string", "enum": ["plan", "no_plan"]},
                "title": bounded,
                "edits": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "path": bounded, "symbol": bounded,
                        "mode": {"type": "string", "enum": list(EDIT_MODES)},
                    },
                    "required": ["path", "mode"],
                }, "maxItems": 20},
                "existing_owner": {"type": ["string", "null"], "maxLength": 400},
                "answers_prior": {"type": "array", "items": bounded, "maxItems": 20},
                "acceptance_criteria": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "text": {"type": "string", "maxLength": ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS},
                        "verify_ref": {"type": ["string", "null"], "maxLength": VERIFY_REF_MAX_CHARS},
                    },
                    "required": ["text"],
                }, "maxItems": ACCEPTANCE_CRITERIA_MAX_ITEMS},
                "out_of_scope": {"type": "array", "items": bounded, "maxItems": 20},
                "no_plan_reason": {"type": "string", "maxLength": NO_PLAN_REASON_MAX_CHARS},
                "evidence": {"type": "array", "items": bounded, "maxItems": 20},
            },
            "required": ["decision"],
        },
    }
    assert snapshot == AUTHOR_OUTPUT_FORMAT
    assert list(AUTHOR_OUTPUT_FORMAT["schema"]["properties"]) == list(
        snapshot["schema"]["properties"],  # type: ignore[index]
    )


def test_proposal_schema_extends_the_draft() -> None:
    props = AUTHOR_PROPOSAL_OUTPUT_FORMAT["schema"]["properties"]
    assert props["decision"]["enum"] == ["plan", "no_plan", "proposal"]
    assert props["slices"]["maxItems"] == PROPOSAL_MAX_SLICES
    slice_props = props["slices"]["items"]["properties"]
    assert slice_props["edits"] == AUTHOR_OUTPUT_FORMAT["schema"]["properties"]["edits"]
    assert props["proposal_title"]["maxLength"] == MINT_DRAFT_STR_MAX_CHARS
    assert props["proposal_goal"]["maxLength"] == PROPOSAL_GOAL_MAX_CHARS
    assert AUTHOR_PROPOSAL_INSTRUCTIONS.startswith(AUTHOR_INSTRUCTIONS)
    assert 'decision "proposal"' in AUTHOR_PROPOSAL_INSTRUCTIONS


def test_proposal_instructions_state_title_and_goal_limits() -> None:
    assert AUTHOR_PROPOSAL_INSTRUCTIONS.startswith(AUTHOR_INSTRUCTIONS)
    assert f"proposal_title is at\nmost {MINT_DRAFT_STR_MAX_CHARS} characters" in AUTHOR_PROPOSAL_INSTRUCTIONS
    assert f"proposal_goal at most\n{PROPOSAL_GOAL_MAX_CHARS}" in AUTHOR_PROPOSAL_INSTRUCTIONS


def test_proposal_goal_cap_matches_persistence() -> None:
    from maestro.evolution import EvolutionEngine
    from maestro.memory import _PLAN_RATIONALE_MAX_CHARS

    assert PROPOSAL_GOAL_MAX_CHARS == _PLAN_RATIONALE_MAX_CHARS
    whole = EvolutionEngine._link_proposal_chain("t", "g" * 2000, [], default_goal="d")
    cut = EvolutionEngine._link_proposal_chain("t", "g" * 2001, [], default_goal="d")
    assert whole.goal == "g" * 2000
    assert cut.goal == "g" * 2000


@pytest.mark.asyncio
async def test_proposal_parse_rejected_when_flag_off() -> None:
    seam = FakeSeam(CHAIN)
    with pytest.raises(MintParseError):
        await _mint(seam, Validator(), allow=False)
    node = seam.nodes[0]
    assert node.output_format is AUTHOR_OUTPUT_FORMAT
    assert node.prompt.endswith(AUTHOR_INSTRUCTIONS)
    assert 'decision "proposal"' not in node.prompt


@pytest.mark.parametrize("slices", [None, "x", [1, {}]])
def test_proposal_slices_must_be_objects(slices: Any) -> None:
    import json

    text = json.dumps({"decision": "proposal", "slices": slices})
    with pytest.raises(MintParseError):
        parse_draft(_outcome(text), allow_proposal=True)


# ── Chain judging ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_proposal_reply_returns_linked_slices_in_order() -> None:
    seam = FakeSeam(CHAIN)
    validator = Validator(None, None, None)
    out = await _mint(seam, validator)
    assert out.verdict is MintVerdict.PROPOSAL
    assert [p.title for p in out.slices] == ["one", "two", "three"]
    assert out.plan is out.slices[0]
    assert out.proposal_title == "Staged removal"
    assert out.proposal_goal == "Remove the redundant field"
    assert out.proposal is None
    assert out.fix_turns == 0
    assert out.calls == 1
    assert validator.calls == [("one", []), ("two", ["one"]), ("three", ["one", "two"])]
    node = seam.nodes[0]
    assert node.output_format is AUTHOR_PROPOSAL_OUTPUT_FORMAT
    assert node.prompt.endswith(AUTHOR_PROPOSAL_INSTRUCTIONS)


@pytest.mark.asyncio
async def test_proposal_non_str_title_and_goal_are_empty() -> None:
    out = await _mint(
        FakeSeam({**CHAIN, "proposal_title": 3, "proposal_goal": None}),
        Validator(None, None, None),
    )
    assert out.proposal_title == ""
    assert out.proposal_goal == ""


@pytest.mark.asyncio
async def test_lone_plan_still_a_plan_with_the_flag_on() -> None:
    out = await _mint(FakeSeam(LONE), Validator(None))
    assert out.verdict is MintVerdict.PLAN
    assert out.slices == ()


@pytest.mark.asyncio
async def test_slice_over_max_code_files_gets_fix_turn_then_invalid() -> None:
    seam = FakeSeam(CHAIN, CHAIN)
    out = await _mint(seam, Validator(None, FILES_4, None, None, FILES_4, None))
    assert out.verdict is MintVerdict.INVALID
    assert out.fix_turns == 1
    assert out.calls == 2
    assert out.plan is not None
    assert out.plan.title == "two"
    assert out.plan.parent_plan_id is None
    assert out.refusal is not None
    assert [d.reason for d in out.refusal.defects] == ["[invalid:V5:files:s1:4]"]
    fix = seam.nodes[1].prompt
    assert "[invalid:V5:files:s1:4]" in fix
    assert seam.nodes[1].output_format is AUTHOR_PROPOSAL_OUTPUT_FORMAT


@pytest.mark.asyncio
async def test_refused_plan_fix_turn_may_answer_proposal() -> None:
    seam = FakeSeam(LONE, CHAIN)
    out = await _mint(seam, Validator(FILES_4, None, None, None))
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.fix_turns == 1
    assert [p.title for p in out.slices] == ["one", "two", "three"]


@pytest.mark.asyncio
async def test_fix_turn_chain_may_abstain() -> None:
    seam = FakeSeam(CHAIN, {"decision": "no_plan", "no_plan_reason": "too big"})
    out = await _mint(seam, Validator(FILES_4, None, None))
    assert out.verdict is MintVerdict.NO_PLAN
    assert out.no_plan_reason == "too big"


@pytest.mark.asyncio
async def test_proposal_with_one_slice_refused_v5_slices() -> None:
    one = _proposal(_slice("only"))
    validator = Validator()
    out = await _mint(FakeSeam(one, one), validator)
    assert out.verdict is MintVerdict.INVALID
    assert out.plan is not None
    assert out.plan.title == "only"
    assert out.refusal is not None
    assert [d.reason for d in out.refusal.defects] == ["[invalid:V5:slices:1]"]
    assert validator.calls == []


@pytest.mark.asyncio
async def test_proposal_with_no_slices_refuses_on_its_own_title() -> None:
    empty = _proposal(title="bare")
    out = await _mint(FakeSeam(empty, empty), Validator())
    assert out.verdict is MintVerdict.INVALID
    assert out.plan is not None
    assert out.plan.title == "bare"
    assert out.refusal is not None
    assert [d.reason for d in out.refusal.defects] == ["[invalid:V5:slices:0]"]


@pytest.mark.asyncio
async def test_proposal_over_slice_cap_refused() -> None:
    wide = _proposal(*(_slice(f"s{i}") for i in range(PROPOSAL_MAX_SLICES + 1)))
    seam = FakeSeam(wide, CHAIN)
    out = await _mint(seam, Validator(None, None, None))
    assert "[invalid:V5:slices:6]" in seam.nodes[1].prompt
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.fix_turns == 1


# ── The review turn sweeps every slice ──────────────────────────────────────

ROOT = Path("/fake/proposal")
FILES = {
    "maestro/mod.py": "def target_fn():\n    return 1\n\n\ndef lonely():\n    pass\n",
    "tests/test_mod.py": (
        "from maestro.mod import target_fn\n\n\n"
        "def test_target_round_trips():\n    assert target_fn() == 1\n"
    ),
}
BODY = "The `maestro.mod.target_fn` helper returns the wrong value for every caller today."


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset(FILES))


@pytest.mark.asyncio
async def test_accepted_chain_review_turn_sweeps_union_of_slice_edits(tree: TreeView) -> None:
    # Only the second slice touches target_fn: its site surfaces in the review.
    chain = _proposal(_slice("one"), _slice("two", symbol="target_fn"))
    seam = FakeSeam(chain, chain)
    out = await _mint(
        seam, Validator(None, None, FILES_4, None),
        evidence=lineage_evidence(tree, [], gate=False), body=BODY,
    )
    assert [n.node_id for n in seam.nodes] == ["author", "author_fix"]
    assert "tests/test_mod.py::test_target_round_trips" in seam.nodes[1].prompt
    assert seam.nodes[1].output_format is AUTHOR_PROPOSAL_OUTPUT_FORMAT
    # The revision was refused: the accepted chain stands on the author's reads.
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.fix_turns == 1
    assert out.grounding_nodes == ("author",)
    assert [p.title for p in out.slices] == ["one", "two"]


@pytest.mark.asyncio
async def test_review_revision_chain_replaces_the_chain(tree: TreeView) -> None:
    chain = _proposal(_slice("one"), _slice("two", symbol="target_fn"))
    revised = _proposal(_slice("one"), _slice("two"), _slice("three"))
    out = await _mint(
        FakeSeam(chain, revised), Validator(None, None, None, None, None),
        evidence=lineage_evidence(tree, [], gate=False), body=BODY,
    )
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.grounding_nodes is None
    assert [p.title for p in out.slices] == ["one", "two", "three"]


@pytest.mark.asyncio
async def test_chain_without_sites_stands_on_one_call(tree: TreeView) -> None:
    seam = FakeSeam(CHAIN)
    out = await _mint(
        seam, Validator(None, None, None),
        evidence=lineage_evidence(tree, [], gate=False), body=BODY,
    )
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.calls == 1


@pytest.mark.asyncio
async def test_lineage_gate_judges_each_slice(tree: TreeView) -> None:
    out = await _mint(
        FakeSeam(CHAIN), Validator(None, None, None),
        evidence=lineage_evidence(tree, [], gate=True), body=BODY,
    )
    assert out.verdict is MintVerdict.PROPOSAL


@pytest.mark.asyncio
async def test_lineage_gate_fix_turn_walks_every_slice(tree: TreeView) -> None:
    out = await _mint(
        FakeSeam(CHAIN, CHAIN), Validator(None, FILES_4, None, None, None, None),
        evidence=lineage_evidence(tree, [], gate=True), body=BODY,
    )
    assert out.verdict is MintVerdict.PROPOSAL
    assert out.fix_turns == 1


# ── The #4828 shape through the engine's validator ──────────────────────────

REPO_4828 = {
    "maestro/workflows/engine.py": (
        "class NodeOutcome:\n    untrusted_input: bool = False\n\n\n"
        "def fan_out(nodes, untrusted_input=False):\n    return nodes\n"
    ),
    "maestro/planning/plan_critics.py": (
        "from maestro.workflows.engine import NodeOutcome\n\n\n"
        "def critics(o: NodeOutcome):\n    return o.untrusted_input\n"
    ),
    "maestro/planning/plan_workflow.py": (
        "from maestro.workflows.engine import NodeOutcome\n\n\n"
        "def author(o: NodeOutcome):\n    return o.untrusted_input\n"
    ),
    "maestro/operational_review.py": (
        "from maestro.workflows.engine import NodeOutcome\n\n\n"
        "def review(o: NodeOutcome):\n    return o.untrusted_input\n"
    ),
    "tests/test_engine.py": (
        "def test_fan_out():\n    pass\n\n\ndef test_callers():\n    pass\n\n\n"
        "def test_field():\n    pass\n"
    ),
}
_CALLERS = (
    ("maestro/planning/plan_critics.py", "critics"),
    ("maestro/planning/plan_workflow.py", "author"),
    ("maestro/operational_review.py", "review"),
)


def _draft_4828(title: str, edits: list[tuple[str, str, str]]) -> dict[str, Any]:
    return {
        "title": title,
        "edits": [{"path": p, "symbol": s, "mode": m} for p, s, m in edits],
        "acceptance_criteria": [{
            "text": f"{title} keeps the engine suite green and a test asserts it",
            "verify_ref": "tests/test_engine.py::test_fan_out",
        }],
        "evidence": [title],
    }


SLICE_1 = _draft_4828("Default the kwarg", [("maestro/workflows/engine.py", "fan_out", "modify")])
SLICE_2 = _draft_4828("Drop the kwarg at callers", [(p, s, "modify") for p, s in _CALLERS])
SLICE_3 = _draft_4828("Delete the field", [
    ("maestro/workflows/engine.py", "NodeOutcome.untrusted_input", "delete"),
    ("maestro/workflows/engine.py", "fan_out", "modify"),
])
LONE_4828 = _draft_4828("All at once", [
    ("maestro/workflows/engine.py", "NodeOutcome.untrusted_input", "delete"),
    *[(p, s, "modify") for p, s in _CALLERS],
])


@pytest.fixture
def engine_4828(mem_fs: dict[str, str]) -> Iterator[Any]:
    from unittest.mock import MagicMock

    from maestro.config import Config
    from maestro.consciousness import Consciousness
    from maestro.evolution import EvolutionEngine
    from maestro.issues import IssueTracker
    from maestro.journal import Journal
    from maestro.memory import Memory
    from maestro.notifications.base import NullNotifier

    root = Path("/fake/m4828")
    for rel, text in REPO_4828.items():
        mem_fs[str(root / "repo" / rel)] = text
    vcs = MagicMock()
    vcs.tracked_paths.return_value = frozenset(REPO_4828)
    c = Consciousness(root / "mem")
    c.load_self_model()
    engine = EvolutionEngine(
        Memory(root / "mem"), c, Journal(root / "mem"), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="o/r",
        config=Config(memory_dir=root / "mem", workspace=root / "repo"), vcs=vcs,
    )
    with patch.object(evolution_module, "check_plan_scope", return_value=(True, "")):
        yield engine, root / "repo"


def _validate_4828(engine: Any, repo: Path, draft: dict[str, Any], *preds: dict[str, Any]) -> Any:
    from maestro.planning.plan_validity import VirtualTree

    fuel = _fuel(body=LONG_BODY)
    tree = VirtualTree(TreeView(repo, frozenset(REPO_4828)))
    check = engine._mint_validator(fuel, tree)
    plans = tuple(engine._mint_plan_from_draft(p, fuel) for p in preds)
    return check(engine._mint_plan_from_draft(draft, fuel), predecessors=plans)


def test_4828_staged_removal_chain_accepted(engine_4828: Any) -> None:
    engine, repo = engine_4828
    with patch.object(Path, "is_dir", lambda self: str(self) == str(repo)):
        lone = _validate_4828(engine, repo, LONE_4828)
        alone = _validate_4828(engine, repo, SLICE_3)
        s1 = _validate_4828(engine, repo, SLICE_1)
        s2 = _validate_4828(engine, repo, SLICE_2, SLICE_1)
        s3 = _validate_4828(engine, repo, SLICE_3, SLICE_1, SLICE_2)
    assert lone is not None
    assert "[invalid:V5:files:4]" in [d.reason for d in lone.defects]
    assert alone is not None
    assert [d.code for d in alone.defects] == ["unlisted-reference"]
    assert s1 is None
    assert s2 is None
    assert s3 is None


def test_4828_slice_with_production_criteria_passes_v6(engine_4828: Any) -> None:
    """The production #4828 criteria (vacuous to the legacy filter) reach V6 as authored."""
    engine, repo = engine_4828
    texts = [
        "run_operational_review no longer accepts untrusted_input and the trigger invokes it without that argument.",
        "plan_workflow's mint fan_out call omits untrusted_input and run_mint still produces a plan draft.",
        'The operational_review lens/synth and proposal-chain tests stay green with coverage at 100%.',
    ]
    refs = ["test_fan_out", "test_callers", "test_field"]
    criteria = [{"text": t, "verify_ref": f"tests/test_engine.py::{r}"} for t, r in zip(texts, refs, strict=True)]
    with patch.object(Path, "is_dir", lambda self: str(self) == str(repo)):
        s1 = _validate_4828(engine, repo, {**SLICE_1, "acceptance_criteria": criteria})
    assert s1 is None


@pytest.mark.asyncio
async def test_fix_turn_renders_one_merged_priors_block_for_a_chain(tree: TreeView) -> None:
    """Slices sharing a lineage show its priors once; a bare V3 marker carries ``s<i>``."""
    from maestro.planning import plan_lineage as pl
    from maestro.planning.plan_edits import PlanEdit
    from tests._lineage_fixtures import plan_row

    prior = plan_row("p1prior", edits=[PlanEdit("maestro/mod.py", "lonely", "modify")], issue=None)
    chain = _proposal(_slice("one"), _slice("two"))
    answered = _proposal(
        {**_slice("one"), "answers_prior": ["p1prior: fixed"]},
        {**_slice("two"), "answers_prior": ["p1prior: fixed"]},
    )
    seam = FakeSeam(chain, answered)
    out = await _mint(
        seam, Validator(None, None, None, None),
        evidence=lineage_evidence(tree, [prior]), body=BODY,
    )
    fix = seam.nodes[1].prompt
    assert fix.count(pl.LINEAGE_PRIORS_MARKER) == 1
    assert fix.count("p1prior: (rejected)") == 1
    assert "[invalid:V3:answers_prior:s0]" in fix
    assert "[invalid:V3:answers_prior:s0:]" not in fix
    assert out.verdict is MintVerdict.PROPOSAL
