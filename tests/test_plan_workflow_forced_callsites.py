"""The mint author surfaces under ``[loop] plan_forced_callsites_enabled``."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.planning import plan_workflow as pw
from maestro.planning.plan_edits import SIGNATURE_CHANGES
from maestro.planning.plan_validity import ValidityVerdict
from maestro.planning.plan_workflow import (
    AUTHOR_INSTRUCTIONS,
    AUTHOR_OUTPUT_FORMAT,
    AUTHOR_PROPOSAL_INSTRUCTIONS,
    AUTHOR_PROPOSAL_OUTPUT_FORMAT,
    MintVerdict,
    author_instructions,
    author_output_format,
    run_mint,
)
from maestro.tree_retrieval import TreeView
from tests._lineage_fixtures import lineage_evidence
from tests.test_plan_workflow import INPUTS, FakeSeam, _fuel, _to_plan
from tests.test_plan_workflow_disclaim import BODY, DELETE, FILES

ROOT = Path("/fake/forced")
FORCED = {**DELETE, "forced_callsites": [
    {"path": "maestro/mod.py", "forced_by": "maestro/x.py::f", "change": "remove-parameter"},
]}


def test_flag_off_builders_equal_the_constants() -> None:
    assert author_output_format(proposal=False, disclaim=False, forced=False) == AUTHOR_OUTPUT_FORMAT
    assert author_output_format(proposal=True, disclaim=False, forced=False) == AUTHOR_PROPOSAL_OUTPUT_FORMAT
    assert author_instructions(proposal=False, disclaim=False, forced=False) == AUTHOR_INSTRUCTIONS
    assert author_instructions(proposal=True, disclaim=False, forced=False) == AUTHOR_PROPOSAL_INSTRUCTIONS
    assert pw._output_format(proposal=False, disclaim=False, forced=False) is AUTHOR_OUTPUT_FORMAT
    assert pw._output_format(proposal=True, disclaim=False, forced=False) is AUTHOR_PROPOSAL_OUTPUT_FORMAT


@pytest.mark.parametrize("disclaim", [False, True])
def test_flag_on_schema_adds_forced_callsites_to_draft_and_slices(disclaim: bool) -> None:
    lone = pw._output_format(proposal=False, disclaim=disclaim, forced=True)["schema"]["properties"]
    field = lone["forced_callsites"]
    assert field["maxItems"] == pw.FORCED_CALLSITES_MAX_ITEMS
    item = field["items"]
    assert item["required"] == ["path", "forced_by", "change"]
    assert item["properties"]["change"]["enum"] == list(SIGNATURE_CHANGES)
    assert ("unaffected_sites" in lone) is disclaim
    chain = author_output_format(proposal=True, disclaim=disclaim, forced=True)["schema"]["properties"]
    assert "forced_callsites" in chain
    assert "forced_callsites" in chain["slices"]["items"]["properties"]


def test_flag_on_instructions_carry_the_forced_bullet() -> None:
    lone = author_instructions(proposal=False, disclaim=False, forced=True)
    assert lone.startswith(AUTHOR_INSTRUCTIONS)
    assert "- forced_callsites:" in lone
    assert f"up to {pw.MAX_FORCED_CALLSITE_FILES} caller" in lone
    assert "required-parameter removal is one plan, never split across slices" in lone
    assert "signature change forces another file stays counted; never\n  list it." in lone
    chain = author_instructions(proposal=True, disclaim=True, forced=True)
    assert chain.index("- unaffected_sites:") < chain.index("- forced_callsites:")
    assert chain.index("- forced_callsites:") < chain.index('Answer decision "proposal"')


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset(FILES))


async def _run(
    seam: FakeSeam, tree: TreeView, verdicts: list[ValidityVerdict | None], *, forced: bool,
) -> Any:
    return await run_mint(
        _fuel(body=BODY), INPUTS, seam=seam, throttled=lambda: False,
        to_plan=_to_plan, validate=lambda _p: verdicts.pop(0),
        evidence=lineage_evidence(tree, [], gate=False), allow_forced_callsites=forced,
    )


@pytest.mark.asyncio
async def test_run_mint_sends_forced_surfaces_only_under_the_flag(tree: TreeView) -> None:
    seam = FakeSeam(FORCED, FORCED)
    out = await _run(seam, tree, [None, None], forced=True)
    author, review = seam.nodes
    assert "forced_callsites" in author.output_format["schema"]["properties"]
    assert "forced_callsites" in review.output_format["schema"]["properties"]
    assert "- forced_callsites:" in author.prompt
    assert out.verdict is MintVerdict.PLAN


@pytest.mark.asyncio
async def test_run_mint_flag_off_sends_the_constants(tree: TreeView) -> None:
    seam = FakeSeam(FORCED, FORCED)
    await _run(seam, tree, [None, None], forced=False)
    author, review = seam.nodes
    assert author.output_format is AUTHOR_OUTPUT_FORMAT
    assert review.output_format is AUTHOR_OUTPUT_FORMAT
    assert "forced_callsites" not in author.prompt
