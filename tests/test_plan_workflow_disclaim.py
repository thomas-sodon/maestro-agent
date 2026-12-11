"""The mint workflow under ``[loop] plan_unaffected_sites_enabled`` (``allow_disclaim``)."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.planning import plan_workflow as pw
from maestro.planning.plan_validity import ValidityVerdict
from maestro.planning.plan_workflow import (
    AUTHOR_INSTRUCTIONS,
    AUTHOR_OUTPUT_FORMAT,
    AUTHOR_PROPOSAL_INSTRUCTIONS,
    AUTHOR_PROPOSAL_OUTPUT_FORMAT,
    FIX_CLOSING,
    FIX_CLOSING_DISCLAIM,
    REVIEW_CLOSING,
    REVIEW_CLOSING_DISCLAIM,
    SWEEP_HEADING,
    SWEEP_HEADING_DISCLAIM,
    MintVerdict,
    author_instructions,
    author_output_format,
    run_mint,
)
from maestro.tree_retrieval import TreeView
from tests._lineage_fixtures import lineage_evidence
from tests.test_plan_workflow import INPUTS, REFUSAL, FakeSeam, _fuel, _to_plan

ROOT = Path("/fake/disclaim")
FILES = {
    "maestro/mod.py": "class Owner:\n    gone: int = 0\n\n\ndef keep():\n    pass\n",
    "tests/test_mod.py": (
        "def test_a(o):\n    assert o.gone == 0\n\n\n"
        "def test_b(o):\n    assert o.gone == 1\n"
    ),
}
BODY = "The `maestro.mod.Owner.gone` field is dead weight carried by every Owner today."
DELETE = {"decision": "plan", "title": "t", "edits": [
    {"path": "maestro/mod.py", "symbol": "Owner.gone", "mode": "delete"},
]}
DISCLAIMED = {**DELETE, "unaffected_sites": [
    {"path": "tests/test_mod.py", "site": "test_a", "reason": "different symbol: Other.gone"},
]}

#: sha256 of each flag-off author surface; the disclaim flag must not change any of them.
PINNED = {
    "AUTHOR_OUTPUT_FORMAT": "c410ec53ea4d0f1190f04871e33790093b86e70ccc260b100efb462c10bf12c2",
    "AUTHOR_PROPOSAL_OUTPUT_FORMAT": "748aa543bddc148788b3c5e8210d43deae23f6162e5c329a13818152eda2f30e",
    "AUTHOR_INSTRUCTIONS": "2a1e2e6acba1cc3386969f7634f5ef358876f3284f23ebc72da8c777eafc0a9a",
    "AUTHOR_PROPOSAL_INSTRUCTIONS": "c6bc4070e2399945e8f8c24e827f14d870d13a767424a39b9185c8c7a874c957",
    "SWEEP_HEADING": "b568bcdbf3bf6864704f4bd1ddb20176498d19cdeab461f194946857059dc7e9",
}


def _sha(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    return hashlib.sha256(text.encode()).hexdigest()


@pytest.mark.parametrize("name", sorted(PINNED))
def test_flag_off_surfaces_are_byte_identical(name: str) -> None:
    assert _sha(getattr(pw, name)) == PINNED[name]


def test_flag_off_builders_equal_the_constants() -> None:
    assert author_output_format(proposal=False, disclaim=False) == AUTHOR_OUTPUT_FORMAT
    assert author_output_format(proposal=True, disclaim=False) == AUTHOR_PROPOSAL_OUTPUT_FORMAT
    assert author_instructions(proposal=False, disclaim=False) == AUTHOR_INSTRUCTIONS
    assert author_instructions(proposal=True, disclaim=False) == AUTHOR_PROPOSAL_INSTRUCTIONS
    assert REVIEW_CLOSING == (
        "Return the revised draft, or the same draft with evidence for each "
        "site it leaves alone, or no_plan."
    )
    assert FIX_CLOSING == "Return a corrected draft, or no_plan."


def test_flag_on_schema_adds_unaffected_sites_to_draft_and_slices() -> None:
    lone = author_output_format(proposal=False, disclaim=True)["schema"]["properties"]
    item = lone["unaffected_sites"]["items"]
    assert item["required"] == ["path", "reason"]
    assert set(item["properties"]) == {"path", "site", "reason"}
    assert lone["unaffected_sites"]["maxItems"] == pw.UNAFFECTED_SITES_MAX_ITEMS
    chain = author_output_format(proposal=True, disclaim=True)["schema"]["properties"]
    assert "unaffected_sites" in chain
    assert "unaffected_sites" in chain["slices"]["items"]["properties"]


def test_flag_on_instructions_carry_the_disclaim_bullet() -> None:
    lone = author_instructions(proposal=False, disclaim=True)
    assert lone.startswith(AUTHOR_INSTRUCTIONS)
    assert "- unaffected_sites: when a site shown for a deleted symbol" in lone
    assert '"different\n  symbol: QueryResult.untrusted_input"' in lone
    assert "a module-level line,\n  shown as the bare path, is covered only by an empty site" in lone
    chain = author_instructions(proposal=True, disclaim=True)
    assert chain.index("unaffected_sites") < chain.index('Answer decision "proposal"')
    assert "unaffected_sites" in SWEEP_HEADING_DISCLAIM
    assert "unaffected_sites" in REVIEW_CLOSING_DISCLAIM
    assert "unaffected_sites" in FIX_CLOSING_DISCLAIM


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset(FILES))


async def _run(
    seam: FakeSeam, tree: TreeView, verdicts: list[ValidityVerdict | None], *, disclaim: bool,
) -> Any:
    return await run_mint(
        _fuel(body=BODY), INPUTS, seam=seam, throttled=lambda: False,
        to_plan=_to_plan, validate=lambda _p: verdicts.pop(0),
        evidence=lineage_evidence(tree, [], gate=False), allow_disclaim=disclaim,
    )


@pytest.mark.asyncio
async def test_review_turn_under_the_flag_skips_disclaimed_sites(tree: TreeView) -> None:
    seam = FakeSeam(DISCLAIMED, DISCLAIMED)
    out = await _run(seam, tree, [None, None], disclaim=True)
    author, review = seam.nodes
    assert "unaffected_sites" in author.output_format["schema"]["properties"]
    assert "- unaffected_sites:" in author.prompt
    assert f"{SWEEP_HEADING_DISCLAIM}:\n" in review.prompt
    assert "tests/test_mod.py::test_b" in review.prompt
    assert "tests/test_mod.py::test_a (names" not in review.prompt
    assert review.prompt.endswith(REVIEW_CLOSING_DISCLAIM)
    assert out.verdict is MintVerdict.PLAN


@pytest.mark.asyncio
async def test_flag_off_ignores_a_draft_carrying_unaffected_sites(tree: TreeView) -> None:
    seam = FakeSeam(DISCLAIMED, DISCLAIMED)
    await _run(seam, tree, [None, None], disclaim=False)
    author, review = seam.nodes
    assert author.output_format is AUTHOR_OUTPUT_FORMAT
    assert "unaffected_sites" not in author.prompt
    assert f"{SWEEP_HEADING}:\n" in review.prompt
    assert "tests/test_mod.py::test_a (names gone; you delete it)" in review.prompt
    assert review.prompt.endswith(REVIEW_CLOSING)


@pytest.mark.asyncio
async def test_fix_turn_under_the_flag_uses_the_disclaim_closing(tree: TreeView) -> None:
    seam = FakeSeam(DISCLAIMED, DISCLAIMED)
    await _run(seam, tree, [REFUSAL, None], disclaim=True)
    fix = seam.nodes[1].prompt
    assert fix.endswith(FIX_CLOSING_DISCLAIM)
    assert f"{SWEEP_HEADING_DISCLAIM}:\n" in fix


@pytest.mark.asyncio
async def test_chain_disclaims_are_the_union_of_slices(tree: TreeView) -> None:
    chain = {
        "decision": "proposal", "proposal_title": "p", "proposal_goal": "g",
        "slices": [
            {**DISCLAIMED, "title": "one"},
            {**DELETE, "title": "two", "unaffected_sites": [
                {"path": "tests/test_mod.py", "site": "test_b", "reason": "different symbol: Other.gone"},
            ]},
        ],
    }
    sweep, block = await pw._sweep_block(tree, chain, allow_disclaim=True)
    assert [s.locator for s in sweep.sites] == []
    assert block == ""
