"""Review-fix pins for the mint workflow (proposal 163): ref survival, refine realignment, schema bounds."""

from __future__ import annotations

from pathlib import Path

import pytest

from maestro.memory import EvolutionPlan, Memory, compute_plan_content_hash
from maestro.plan_review_message import REVIEW_MSG_ITEM_CHARS, VERIFY_REF_MAX_CHARS, compose_review_message
from maestro.planning.plan_edits import (
    ForcedCallsite,
    PlanEdit,
    UnaffectedSite,
    coerce_edits,
    is_edit_mode,
)
from maestro.planning.plan_workflow import (
    AUTHOR_OUTPUT_FORMAT,
    MINT_DRAFT_LIST_MAX_ITEMS,
    MINT_DRAFT_STR_MAX_CHARS,
    NO_PLAN_REASON_MAX_CHARS,
)
from maestro.types import ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS

MEM = Path("/fake/mintfix/mem")
REF = "tests/test_x.py::test_y"


def _plan(**overrides: object) -> EvolutionPlan:
    fields: dict[str, object] = {
        "plan_id": "p1", "title": "Add X", "category": "capability",
        "rationale": "why", "proposed_changes": ["modify c.py"],
        "files_affected": ["c.py"], "expected_impact": "medium",
        "priority": "capability", "acceptance_criteria": ["X works"],
        "status": "pending_review",
    }
    fields.update(overrides)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


def test_long_criterion_keeps_its_verify_ref() -> None:
    long_text = "c" * 195
    body = compose_review_message(_plan(acceptance_criteria=[long_text], verify_refs=[REF]))
    line = next(ln for ln in body.splitlines() if REF in ln)
    assert line.endswith(f" (verify: {REF})")
    assert len(line) == len("  - ") + REVIEW_MSG_ITEM_CHARS


def test_short_criterion_ref_is_untruncated() -> None:
    body = compose_review_message(_plan(verify_refs=[REF]))
    assert f"  - X works (verify: {REF})" in body


def test_refine_criteria_clears_verify_refs(mem_fs: dict[str, str]) -> None:
    mem = Memory(MEM)
    mem.save_evolution_plan(_plan(verify_refs=[REF], edits=[PlanEdit("c.py")]))
    assert mem.refine_plan("p1", acceptance_criteria=["Y works"]) is True
    refined = mem.get_plan("p1")
    assert refined is not None
    assert refined.verify_refs is None
    assert refined.edits == [PlanEdit("c.py")]
    assert refined.plan_content_hash == compute_plan_content_hash(refined)


@pytest.mark.parametrize("field", ["files_affected", "proposed_changes"])
def test_refine_scope_clears_edits(mem_fs: dict[str, str], field: str) -> None:
    mem = Memory(MEM)
    mem.save_evolution_plan(_plan(verify_refs=[REF], edits=[PlanEdit("c.py")]))
    assert mem.refine_plan("p1", **{field: ["d.py"]}) is True
    refined = mem.get_plan("p1")
    assert refined is not None
    assert refined.edits is None
    assert refined.verify_refs == [REF]


@pytest.mark.parametrize("field", ["files_affected", "proposed_changes"])
def test_refine_scope_clears_disclaims(mem_fs: dict[str, str], field: str) -> None:
    mem = Memory(MEM)
    plan = _plan(edits=[PlanEdit("c.py")])
    plan.unaffected_sites = [UnaffectedSite("c.py", "", "other symbol")]
    mem.save_evolution_plan(plan)
    assert mem.refine_plan("p1", **{field: ["d.py"]}) is True
    refined = mem.get_plan("p1")
    assert refined is not None
    assert refined.unaffected_sites is None
    assert refined.plan_content_hash == compute_plan_content_hash(refined)


@pytest.mark.parametrize("field", ["files_affected", "proposed_changes"])
def test_refine_scope_clears_forced_callsites(mem_fs: dict[str, str], field: str) -> None:
    mem = Memory(MEM)
    plan = _plan(edits=[PlanEdit("c.py")])
    plan.forced_callsites = [ForcedCallsite("c.py", "b.py::f", "delete")]
    mem.save_evolution_plan(plan)
    assert mem.refine_plan("p1", **{field: ["d.py"]}) is True
    refined = mem.get_plan("p1")
    assert refined is not None
    assert refined.forced_callsites is None
    assert refined.plan_content_hash == compute_plan_content_hash(refined)


def test_refine_rationale_keeps_disclaims(mem_fs: dict[str, str]) -> None:
    mem = Memory(MEM)
    plan = _plan(edits=[PlanEdit("c.py")])
    plan.unaffected_sites = [UnaffectedSite("c.py", "", "other symbol")]
    mem.save_evolution_plan(plan)
    assert mem.refine_plan("p1", rationale="sharper") is True
    refined = mem.get_plan("p1")
    assert refined is not None
    assert refined.unaffected_sites == [UnaffectedSite("c.py", "", "other symbol")]


def test_refine_rationale_keeps_both(mem_fs: dict[str, str]) -> None:
    mem = Memory(MEM)
    mem.save_evolution_plan(_plan(verify_refs=[REF], edits=[PlanEdit("c.py")]))
    assert mem.refine_plan("p1", rationale="sharper") is True
    refined = mem.get_plan("p1")
    assert refined is not None
    assert refined.edits == [PlanEdit("c.py")]
    assert refined.verify_refs == [REF]


def test_edit_mode_vocabulary_has_one_owner() -> None:
    assert is_edit_mode("create") is True
    assert is_edit_mode("rename") is False
    assert coerce_edits([{"path": "a.py", "mode": "rename"}]) == []


def test_author_schema_bounds_every_free_list_and_string() -> None:
    props = AUTHOR_OUTPUT_FORMAT["schema"]["properties"]
    for name in ("edits", "answers_prior", "out_of_scope", "evidence"):
        assert props[name]["maxItems"] == MINT_DRAFT_LIST_MAX_ITEMS
    for name in ("title", "existing_owner"):
        assert props[name]["maxLength"] == MINT_DRAFT_STR_MAX_CHARS
    assert props["no_plan_reason"]["maxLength"] == NO_PLAN_REASON_MAX_CHARS
    assert props["edits"]["items"]["properties"]["path"]["maxLength"] == MINT_DRAFT_STR_MAX_CHARS
    crit = props["acceptance_criteria"]["items"]["properties"]
    assert crit["verify_ref"]["maxLength"] == VERIFY_REF_MAX_CHARS
    assert crit["text"]["maxLength"] == ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS
