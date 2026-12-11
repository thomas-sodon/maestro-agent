"""Minted criteria keep their verify_refs through persistence and curation."""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock

import pytest

from maestro.evolution import _ref_plan_criteria_refine_violation
from maestro.evolution_fuel import EvolutionFuel
from maestro.issues import Issue
from maestro.memory import EvolutionPlan, Memory
from maestro.sdk import QueryResult
from maestro.types import ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS
from tests.support.single_use import patch_evolution_calls
from tests.test_evolution import _make_curate_engine

REF = "tests/test_memory.py::test_refine"
CRIT = "A test asserts the cache hit path returns the stored fragment"


def _verdict(**data: Any) -> QueryResult:
    return QueryResult(response=json.dumps(data))


def _seed(m: Memory, *, refs: list[str | None] | None) -> EvolutionPlan:
    plan = EvolutionPlan(
        plan_id="cp1", title="Cache prompt fragments", category="capability",
        rationale="Repeated fragments recompute every call.",
        proposed_changes=["Hash fragments"], files_affected=[], expected_impact="",
        acceptance_criteria=[CRIT], created_at="2026-05-01T00:00:00+00:00",
    )
    plan.verify_refs = refs
    m.save_evolution_plan(plan)
    stored = m.get_plan("cp1")
    assert stored is not None
    return stored


async def _curate(e: Any, result: QueryResult) -> tuple[bool, AsyncMock]:
    mock_q = AsyncMock(return_value=result)
    with patch_evolution_calls(mock_q):
        outcome = await e.curate_pending_plans()
    return outcome, mock_q


def test_fitting_mint_plan_persists_verify_refs(mem_fs: dict[str, str]) -> None:
    e, m, _n = _make_curate_engine(mem_fs)
    words = "A test asserts Memory.refine_plan returns an unchanged plan_content_hash "
    text = (words * 4)[: ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS - 1] + "."
    assert len(text) == ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS
    fuel = EvolutionFuel(
        issue=Issue(number=31, title="refine drift", labels=["gap:maestro"], body="b", created_at="x"),
        owner=None, label="gap:maestro", fuel_class=2, trust="operator",
    )
    draft = {
        "decision": "plan", "title": "Tighten refine",
        "edits": [{"path": "maestro/memory.py", "symbol": "Memory.refine_plan", "mode": "modify"}],
        "acceptance_criteria": [{"text": text, "verify_ref": REF}],
    }
    plan = e._mint_plan_from_draft(draft, fuel)
    m.save_evolution_plan(plan)
    stored = m.get_plan(plan.plan_id)
    assert stored is not None
    assert stored.acceptance_criteria == [text]
    assert stored.verify_refs == [REF]


def test_same_text_criteria_keep_their_own_refs(mem_fs: dict[str, str]) -> None:
    """Two criteria sharing text but naming different refs each keep their
    own ref, so V6 never sees a collapsed ``verify-ref-duplicate``."""
    e, _m, _n = _make_curate_engine(mem_fs)
    text = "A test asserts Memory.refine_plan returns an unchanged plan_content_hash."
    other = "tests/test_memory.py::test_other_ref"
    fuel = EvolutionFuel(
        issue=Issue(number=32, title="refine drift", labels=["gap:maestro"], body="b", created_at="x"),
        owner=None, label="gap:maestro", fuel_class=2, trust="operator",
    )
    draft = {
        "decision": "plan", "title": "Tighten refine",
        "edits": [{"path": "maestro/memory.py", "symbol": "Memory.refine_plan", "mode": "modify"}],
        "acceptance_criteria": [
            {"text": text, "verify_ref": REF}, {"text": text, "verify_ref": other},
        ],
    }
    plan = e._mint_plan_from_draft(draft, fuel)
    assert plan.acceptance_criteria == [text, text]
    assert plan.verify_refs == [REF, other]


@pytest.mark.asyncio
async def test_curate_refine_of_ref_plan_criteria_is_refused(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    e, m, notifier = _make_curate_engine(mem_fs)
    before = _seed(m, refs=[REF])
    out, _q = await _curate(e, _verdict(action="refine", acceptance_criteria=["A new criterion"]))
    assert out is False
    after = m.get_plan("cp1")
    assert after is not None
    assert after.status == "pending_review"
    assert after.acceptance_criteria == [CRIT]
    assert after.verify_refs == [REF]
    assert after.plan_content_hash == before.plan_content_hash
    assert after.last_curated_at is not None
    assert "would drop the plan's verify_refs" in caplog.text
    notifier.notify_plan_refined.assert_not_awaited()


@pytest.mark.asyncio
async def test_curate_refine_of_ref_plan_rationale_still_lands(mem_fs: dict[str, str]) -> None:
    e, m, _n = _make_curate_engine(mem_fs)
    _seed(m, refs=[REF])
    out, _q = await _curate(e, _verdict(action="refine", rationale="Sharper rationale."))
    assert out is True
    after = m.get_plan("cp1")
    assert after is not None
    assert after.rationale == "Sharper rationale."
    assert after.verify_refs == [REF]


@pytest.mark.asyncio
async def test_curate_refine_of_refless_plan_criteria_lands(mem_fs: dict[str, str]) -> None:
    e, m, _n = _make_curate_engine(mem_fs)
    _seed(m, refs=None)
    out, _q = await _curate(e, _verdict(action="refine", acceptance_criteria=["A new criterion"]))
    assert out is True
    after = m.get_plan("cp1")
    assert after is not None
    assert after.acceptance_criteria == ["A new criterion"]


@pytest.mark.asyncio
async def test_curate_refine_identical_criteria_on_ref_plan_not_refused(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    e, m, _n = _make_curate_engine(mem_fs)
    _seed(m, refs=[REF])
    out, _q = await _curate(
        e, _verdict(action="refine", acceptance_criteria=[CRIT], rationale="Sharper rationale."),
    )
    assert out is True
    assert "would drop the plan's verify_refs" not in caplog.text
    after = m.get_plan("cp1")
    assert after is not None
    assert after.acceptance_criteria == [CRIT]
    assert after.rationale == "Sharper rationale."
    assert after.verify_refs == [REF]


@pytest.mark.asyncio
async def test_curate_refine_only_identical_criteria_is_no_writable_skip(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    e, m, _n = _make_curate_engine(mem_fs)
    before = _seed(m, refs=[REF])
    out, _q = await _curate(e, _verdict(action="refine", acceptance_criteria=[CRIT]))
    assert out is False
    assert "carried no writable fields" in caplog.text
    after = m.get_plan("cp1")
    assert after is not None
    assert after.verify_refs == [REF]
    assert after.plan_content_hash == before.plan_content_hash
    assert after.last_curated_at is not None


def test_wrong_typed_criteria_left_to_refine_plan(mem_fs: dict[str, str]) -> None:
    _e, m, _n = _make_curate_engine(mem_fs)
    plan = _seed(m, refs=[REF])
    changed: dict[str, Any] = {"acceptance_criteria": [CRIT, 3]}
    assert _ref_plan_criteria_refine_violation(plan, changed, reviewer_requested=False) is None
    changed = {"acceptance_criteria": "one string"}
    assert _ref_plan_criteria_refine_violation(plan, changed, reviewer_requested=False) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("text", "lands"), [("A test asserts the narrowed hit path", True), ("TBD", False)])
async def test_feedback_criteria_refine_on_ref_plan_validated(
    mem_fs: dict[str, str], text: str, lands: bool,
) -> None:
    e, m, _n = _make_curate_engine(mem_fs)
    e._config.loop_plan_feedback_enabled = True
    plan = _seed(m, refs=[REF])
    assert m.add_plan_feedback(
        "cp1", "tighten the criteria", source="dashboard",
        content_hash_seen=plan.plan_content_hash,
    )
    out, _q = await _curate(e, _verdict(
        action="refine", acceptance_criteria=[text], response="Tightened.",
    ))
    assert out is lands
    after = m.get_plan("cp1")
    assert after is not None
    entry = after.reviewer_feedback[0]
    if lands:
        assert after.acceptance_criteria == [text]
        assert after.verify_refs is None
        assert entry.addressed_at is not None
    else:
        assert after.acceptance_criteria == [CRIT]
        assert after.verify_refs == [REF]
        assert entry.curate_attempts == 1


@pytest.mark.asyncio
async def test_ref_plan_criteria_refusal_recorded(mem_fs: dict[str, str]) -> None:
    e, m, _n = _make_curate_engine(mem_fs)
    e._config.loop_plan_feedback_enabled = True
    plan = _seed(m, refs=[REF])
    assert m.add_plan_feedback(
        "cp1", "tighten the criteria", source="dashboard",
        content_hash_seen=plan.plan_content_hash,
    )
    expected = _ref_plan_criteria_refine_violation(
        plan, {"acceptance_criteria": ["TBD"]}, reviewer_requested=True,
    )
    assert expected is not None
    out, _q = await _curate(e, _verdict(
        action="refine", acceptance_criteria=["TBD"], response="Tightened.",
    ))
    assert out is False
    after = m.get_plan("cp1")
    assert after is not None
    assert after.reviewer_feedback[0].last_refusal == expected
