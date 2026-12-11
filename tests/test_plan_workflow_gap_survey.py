"""The mint author surfaces under ``[loop] plan_gap_survey_enabled``."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.planning import plan_workflow as pw
from maestro.planning.plan_validity import ValidityVerdict
from maestro.planning.plan_workflow import (
    AUTHOR_INSTRUCTIONS,
    AUTHOR_PROPOSAL_INSTRUCTIONS,
    NAMED_NOUNS_HEADING,
    NAMED_NOUNS_HEADING_SURVEY,
    MintVerdict,
    author_instructions,
    build_concern_frame,
    run_mint,
)
from maestro.tree_retrieval import TreeView
from tests._lineage_fixtures import lineage_evidence
from tests._mint_fixtures import INCIDENT_REASON
from tests.test_plan_workflow import INPUTS, REFUSAL, FakeSeam, _fuel, _to_plan
from tests.test_plan_workflow_disclaim import BODY, DELETE, FILES, PINNED, _sha

ROOT = Path("/fake/survey")
ANCHORS = (
    "filer's survey, not a boundary", "say why in evidence", "not an honest answer",
    "Acceptance", "never widen the goal", "explicit exclusion the gap states",
)
COMBOS = [(p, d, f) for p in (False, True) for d in (False, True) for f in (False, True)]


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_flag_off_builders_equal_the_constants() -> None:
    assert author_instructions(proposal=False, disclaim=False, forced=False) == AUTHOR_INSTRUCTIONS
    assert author_instructions(proposal=True, disclaim=False, forced=False) == AUTHOR_PROPOSAL_INSTRUCTIONS
    assert _sha(AUTHOR_INSTRUCTIONS) == PINNED["AUTHOR_INSTRUCTIONS"]
    assert _sha(AUTHOR_PROPOSAL_INSTRUCTIONS) == PINNED["AUTHOR_PROPOSAL_INSTRUCTIONS"]


@pytest.mark.parametrize(("proposal", "disclaim", "forced"), COMBOS)
def test_flag_off_carries_no_survey_bullet(proposal: bool, disclaim: bool, forced: bool) -> None:
    text = author_instructions(proposal=proposal, disclaim=disclaim, forced=forced)
    assert "filer's survey" not in text


@pytest.mark.parametrize(("proposal", "disclaim", "forced"), COMBOS)
def test_flag_on_instructions_carry_the_survey_bullet(proposal: bool, disclaim: bool, forced: bool) -> None:
    text = author_instructions(proposal=proposal, disclaim=disclaim, forced=forced, survey=True)
    assert text.startswith(AUTHOR_INSTRUCTIONS)
    flat = _flat(text)
    for anchor in ANCHORS:
        assert anchor in flat
    at = text.index("- the gap's file list")
    for earlier in ("- forced_callsites:", "- unaffected_sites:"):
        if earlier in text:
            assert text.index(earlier) < at
    if proposal:
        assert at < text.index('Answer decision "proposal"')


def test_named_nouns_heading_under_the_flag() -> None:
    frame = build_concern_frame(_fuel(body=BODY), INPUTS)
    assert isinstance(frame, pw.ConcernFrame)
    off = pw._named_nouns(frame)
    on = pw._named_nouns(frame, survey=True)
    assert off.startswith(f"\n\n{NAMED_NOUNS_HEADING}:\n")
    assert NAMED_NOUNS_HEADING == "Named in the gap (anchor edits and verify_refs to these)"
    assert on.startswith(f"\n\n{NAMED_NOUNS_HEADING_SURVEY}:\n")
    assert on.removeprefix(f"\n\n{NAMED_NOUNS_HEADING_SURVEY}:\n") == off.removeprefix(
        f"\n\n{NAMED_NOUNS_HEADING}:\n",
    )
    assert "UNTRUSTED" in on


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset(FILES))


async def _run(
    seam: FakeSeam, tree: TreeView, verdicts: list[ValidityVerdict | None], *, survey: bool,
) -> Any:
    return await run_mint(
        _fuel(body=BODY), INPUTS, seam=seam, throttled=lambda: False,
        to_plan=_to_plan, validate=lambda _p: verdicts.pop(0),
        evidence=lineage_evidence(tree, [], gate=False), allow_gap_survey=survey,
    )


def _carries_survey(prompt: str) -> bool:
    return "filer's survey, not a" in prompt and NAMED_NOUNS_HEADING_SURVEY in prompt


@pytest.mark.asyncio
async def test_run_mint_survey_reaches_every_turn(tree: TreeView) -> None:
    seam = FakeSeam(DELETE, DELETE)
    await _run(seam, tree, [REFUSAL, None], survey=True)
    author, fix = seam.nodes
    assert _carries_survey(author.prompt)
    assert fix.node_id == "author_fix"
    assert _carries_survey(fix.prompt)
    seam = FakeSeam(DELETE, DELETE)
    await _run(seam, tree, [None, None], survey=True)
    _author, review = seam.nodes
    assert "It passed validation" in review.prompt
    assert _carries_survey(review.prompt)


@pytest.mark.asyncio
async def test_run_mint_flag_off_prompt_is_unchanged(tree: TreeView) -> None:
    seam = FakeSeam({"decision": "no_plan", "no_plan_reason": "x"})
    with patch.object(pw, "_author_prompt", wraps=pw._author_prompt) as built:
        await _run(seam, tree, [], survey=False)
    [author] = seam.nodes
    frame, brief, priors, closure, instructions = built.call_args.args
    assert built.call_args.kwargs == {"survey": False}
    assert instructions == AUTHOR_INSTRUCTIONS
    assert "Evidence brief:" in brief
    assert author.prompt == pw._author_prompt(frame, brief, priors, closure, AUTHOR_INSTRUCTIONS)
    assert "filer's survey" not in author.prompt
    assert NAMED_NOUNS_HEADING_SURVEY not in author.prompt


@pytest.mark.asyncio
async def test_scope_ground_no_plan_still_abstains_with_its_reason(tree: TreeView) -> None:
    seam = FakeSeam({"decision": "no_plan", "no_plan_reason": INCIDENT_REASON})
    out = await _run(seam, tree, [], survey=True)
    assert out.verdict is MintVerdict.NO_PLAN
    assert out.abstention == "no_plan"
    assert out.no_plan_reason == INCIDENT_REASON
