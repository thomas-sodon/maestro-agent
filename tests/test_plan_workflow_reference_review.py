"""The mint's reference sweep: the review turn and the fix-turn sites block."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.planning import plan_workflow as pw
from maestro.planning.plan_validity import Defect, ValidityVerdict
from maestro.planning.plan_workflow import SWEEP_HEADING, MintVerdict, run_mint
from maestro.sdk import ErrorCategory, SDKError
from maestro.tree_retrieval import TreeView
from tests._lineage_fixtures import lineage_evidence
from tests.test_plan_workflow import INPUTS, LONG_BODY, PLAN_DRAFT, REFUSAL, FakeSeam, _fuel, _mint, _to_plan

ROOT = Path("/fake/review")
FILES = {
    "maestro/mod.py": "def target_fn():\n    return 1\n\n\ndef lonely():\n    pass\n",
    "tests/test_mod.py": (
        "from maestro.mod import target_fn\n\n\n"
        "def test_target_round_trips():\n    assert target_fn() == 1\n"
    ),
}
BODY = "The `maestro.mod.target_fn` helper returns the wrong value for every caller today."
SITE = "tests/test_mod.py::test_target_round_trips"
MODIFY = {"decision": "plan", "title": "t", "edits": [
    {"path": "maestro/mod.py", "symbol": "target_fn", "mode": "modify"},
]}
REVISED = {"decision": "plan", "title": "revised", "edits": [
    {"path": "maestro/mod.py", "symbol": "target_fn", "mode": "modify"},
    {"path": "tests/test_mod.py", "symbol": "test_target_round_trips", "mode": "modify"},
]}
NO_SITES = {"decision": "plan", "title": "t", "edits": [
    {"path": "maestro/mod.py", "symbol": "lonely", "mode": "modify"},
]}


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset(FILES))


async def _run(seam: FakeSeam, tree: TreeView, verdicts: list[ValidityVerdict | None]) -> Any:
    return await run_mint(
        _fuel(body=BODY), INPUTS, seam=seam, throttled=lambda: False,
        to_plan=_to_plan, validate=lambda _p: verdicts.pop(0),
        evidence=lineage_evidence(tree, [], gate=False),
    )


def _block(prompt: str) -> str:
    return prompt.split(f"{SWEEP_HEADING}:\n", 1)[1]


@pytest.mark.asyncio
async def test_accepted_draft_with_sites_gets_one_review_turn(tree: TreeView) -> None:
    seam = FakeSeam(MODIFY, REVISED)
    out = await _run(seam, tree, [None, None])
    assert [n.node_id for n in seam.nodes] == ["author", "author_fix"]
    review = seam.nodes[1].prompt
    assert SWEEP_HEADING not in seam.nodes[0].prompt
    assert "It passed validation" in review
    block = _block(review)
    assert "source=workflow_node ref=reference_sweep" in block.split("\n", 1)[0]
    assert f"- {SITE} (names target_fn; you modify it)" in block
    assert out.verdict is MintVerdict.PLAN
    assert out.plan.title == "revised"
    assert out.fix_turns == 1
    assert out.calls == 2


@pytest.mark.asyncio
async def test_accepted_draft_without_sites_makes_one_call(tree: TreeView) -> None:
    seam = FakeSeam(NO_SITES)
    out = await _run(seam, tree, [None])
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 0
    assert out.calls == 1
    assert len(seam.nodes) == 1


@pytest.mark.asyncio
async def test_refused_revision_keeps_first_draft(
    tree: TreeView, caplog: pytest.LogCaptureFixture,
) -> None:
    refusal = ValidityVerdict((Defect("V4", "path-missing", "tests/nope.py"),))
    seam = FakeSeam(MODIFY, {**REVISED, "title": "bad"})
    with caplog.at_level(logging.INFO, logger=pw.__name__):
        out = await _run(seam, tree, [None, refusal])
    assert out.verdict is MintVerdict.PLAN
    assert out.plan.title == "t"
    assert out.refusal is None
    assert out.fix_turns == 1
    assert out.calls == 2
    assert "revision refused ([invalid:V4:path-missing:tests/nope.py])" in caplog.text


@pytest.mark.asyncio
async def test_review_may_abstain(tree: TreeView) -> None:
    seam = FakeSeam(MODIFY, {"decision": "no_plan", "no_plan_reason": "already pinned"})
    out = await _run(seam, tree, [None])
    assert out.verdict is MintVerdict.NO_PLAN
    assert out.no_plan_reason == "already pinned"
    assert out.fix_turns == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(("reply", "logged"), [
    (SDKError("stall", category=ErrorCategory.STREAM_STALL), "review node halted"),
    (SDKError("bad", category=ErrorCategory.STRUCTURED_OUTPUT_INVALID), "rejected by the schema validator"),
    (["not", "a", "draft"], "revision unparseable"),
    ({"decision": "maybe"}, "revision unparseable"),
])
async def test_unusable_review_keeps_first_draft(
    tree: TreeView, caplog: pytest.LogCaptureFixture, reply: Any, logged: str,
) -> None:
    seam = FakeSeam(MODIFY, reply)
    with caplog.at_level(logging.INFO, logger=pw.__name__):
        out = await _run(seam, tree, [None])
    assert out.verdict is MintVerdict.PLAN
    assert out.plan.title == "t"
    assert out.fix_turns == 1
    assert out.halt is None
    assert out.error_category is None
    assert out.grounding_nodes == ("author",)
    assert logged in caplog.text
    assert "keeping the accepted first draft" in caplog.text


@pytest.mark.asyncio
async def test_budget_halted_review_keeps_first_draft(tree: TreeView) -> None:
    seam = FakeSeam(MODIFY, REVISED, cost=pw.MINT_BUDGET_USD)
    out = await _run(seam, tree, [None])
    assert out.verdict is MintVerdict.PLAN
    assert out.plan.title == "t"
    assert out.calls == 1
    assert len(seam.nodes) == 1


@pytest.mark.asyncio
async def test_other_sdk_error_on_review_propagates(tree: TreeView) -> None:
    seam = FakeSeam(MODIFY, SDKError("auth", category=ErrorCategory.AUTH))
    with pytest.raises(SDKError) as caught:
        await _run(seam, tree, [None])
    assert caught.value.category is ErrorCategory.AUTH


@pytest.mark.asyncio
async def test_accepted_revision_credits_every_node(tree: TreeView) -> None:
    out = await _run(FakeSeam(MODIFY, REVISED), tree, [None, None])
    assert out.grounding_nodes is None


@pytest.mark.asyncio
async def test_refusal_fix_turn_carries_sweep_block(tree: TreeView) -> None:
    draft = {"decision": "plan", "title": "t", "edits": [
        {"path": "maestro/mod.py", "symbol": "target_fn", "mode": "delete"},
        {"path": "maestro/new.py", "symbol": "", "mode": "create"},
    ]}
    refusal = ValidityVerdict((Defect("V4", "unlisted-reference", "target_fn@tests/test_mod.py"),))
    seam = FakeSeam(draft, {**draft, "title": "fixed"})
    out = await _run(seam, tree, [refusal, None])
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 1
    fix = seam.nodes[1].prompt
    assert "It was refused" in fix
    block = _block(fix)
    assert "source=workflow_node ref=reference_sweep" in block.split("\n", 1)[0]
    # V4 counts the home-module import line, so its bare-path site is shown
    # beside the def site: only a whole-file disclaim clears it.
    assert "- tests/test_mod.py (names target_fn; you delete it)" in block
    assert f"- {SITE} (names target_fn; you delete it)" in block
    assert "maestro/new.py" not in block.split("Return a corrected draft")[0]


@pytest.mark.asyncio
async def test_refusal_fix_turn_without_sites_has_no_block(tree: TreeView) -> None:
    seam = FakeSeam(NO_SITES, NO_SITES)
    await _run(seam, tree, [REFUSAL, None])
    assert SWEEP_HEADING not in seam.nodes[1].prompt


@pytest.mark.asyncio
async def test_no_evidence_no_sweep() -> None:
    seam = FakeSeam(PLAN_DRAFT, PLAN_DRAFT)
    with patch.object(pw, "sweep_references", side_effect=AssertionError("no sweep")):
        first = await _mint(FakeSeam(PLAN_DRAFT), [None], fuel=_fuel(body=LONG_BODY))
        fixed = await _mint(seam, [REFUSAL, None], fuel=_fuel(body=LONG_BODY))
    assert first.calls == 1
    assert fixed.fix_turns == 1
    assert all(SWEEP_HEADING not in n.prompt for n in seam.nodes)
