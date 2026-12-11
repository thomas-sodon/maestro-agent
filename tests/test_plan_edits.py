"""Edit coercion, the minted plan fields and their hash appends (proposal 163)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from maestro.memory import EvolutionPlan, Memory, compute_plan_content_hash
from maestro.planning.plan_edits import (
    FORCED_CALLSITES_MAX_ITEMS,
    ForcedCallsite,
    PlanEdit,
    UnaffectedSite,
    coerce_edits,
    coerce_forced_callsites,
    coerce_unaffected_sites,
    format_edit,
    format_forced_callsite,
    format_unaffected_site,
)

FAKE_DIR = Path("/fake/plan_edits")


def _plan(**kw: Any) -> EvolutionPlan:
    base = EvolutionPlan(
        plan_id="p1", title=" T ", category="maintenance", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/a.py"],
        expected_impact="e", acceptance_criteria=["x holds"],
    )
    return replace(base, **kw)


# ── coerce_edits / format_edit ───────────────────────────────────────────────


@pytest.mark.parametrize("raw", [None, "maestro/a.py", {"path": "a"}, 3])
def test_coerce_non_list_is_none(raw: object) -> None:
    assert coerce_edits(raw) is None


def test_coerce_keeps_good_items_and_drops_bad() -> None:
    raw = [
        {"path": "maestro/a.py", "symbol": "f", "mode": "create"},
        {"path": "maestro/b.py"},
        {"path": "maestro/c.py", "mode": "rename"},
        {"symbol": "f"},
        {"path": ""},
        {"path": "maestro/d.py", "symbol": 3},
        "maestro/e.py",
        {"path": "maestro/f.py", "symbol": "g", "mode": "delete"},
    ]
    assert coerce_edits(raw) == [
        PlanEdit("maestro/a.py", "f", "create"),
        PlanEdit("maestro/b.py", "", "modify"),
        PlanEdit("maestro/f.py", "g", "delete"),
    ]


def test_coerce_empty_list() -> None:
    assert coerce_edits([]) == []


def test_format_edit_shapes() -> None:
    assert format_edit(PlanEdit("maestro/a.py", "f", "modify")) == "modify maestro/a.py::f"
    assert format_edit(PlanEdit("maestro/a.py", "", "create")) == "create maestro/a.py"


# ── _parse_plan_line ─────────────────────────────────────────────────────────


def _parsed(**extra: object) -> EvolutionPlan:
    row = {"plan_id": "p1", "title": "t", "category": "maintenance", "rationale": "r",
           "proposed_changes": ["c"], "files_affected": [], "expected_impact": "e", **extra}
    plan = Memory._parse_plan_line(json.dumps(row))
    assert plan is not None
    return plan


def test_parse_missing_fields_stay_none() -> None:
    plan = _parsed()
    assert plan.edits is None
    assert plan.verify_refs is None
    assert plan.existing_owner is None


@pytest.mark.parametrize("value", [None, "x", 3, {"a": 1}])
def test_parse_non_list_collapses_to_none(value: object) -> None:
    plan = _parsed(edits=value, verify_refs=value, existing_owner=3)
    assert plan.edits is None
    assert plan.verify_refs is None
    assert plan.existing_owner is None


def test_parse_drops_malformed_items() -> None:
    plan = _parsed(
        edits=[{"path": "maestro/a.py", "symbol": "f", "mode": "modify"}, {"mode": "x"}],
        verify_refs=["tests/test_x.py::test_a", None, 3],
        existing_owner="Memory.refine_plan",
    )
    assert plan.edits == [PlanEdit("maestro/a.py", "f", "modify")]
    assert plan.verify_refs == ["tests/test_x.py::test_a", None, None]
    assert plan.existing_owner == "Memory.refine_plan"


def test_save_load_round_trip(mem_fs: dict[str, str]) -> None:
    memory = Memory(FAKE_DIR)
    plan = _plan(
        edits=[PlanEdit("maestro/a.py", "f", "modify")],
        verify_refs=["tests/test_a.py::test_f"],
        existing_owner="f",
    )
    memory.save_evolution_plan(plan)
    loaded = memory.get_plan("p1")
    assert loaded is not None
    assert loaded.edits == [PlanEdit("maestro/a.py", "f", "modify")]
    assert isinstance(loaded.edits[0], PlanEdit)
    assert loaded.verify_refs == ["tests/test_a.py::test_f"]
    assert loaded.existing_owner == "f"


# ── compute_plan_content_hash ────────────────────────────────────────────────


def _legacy_hash(plan: EvolutionPlan) -> str:
    fields_ = [
        plan.title.strip(), plan.rationale.strip(), list(plan.proposed_changes),
        list(plan.files_affected), list(plan.acceptance_criteria),
        plan.expected_impact.strip(), plan.category, plan.priority,
    ]
    canonical = json.dumps(fields_, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("plan", [
    _plan(),
    _plan(title="other", acceptance_criteria=[]),
    _plan(existing_owner="owner"),
])
def test_legacy_hash_unchanged(plan: EvolutionPlan) -> None:
    assert compute_plan_content_hash(plan) == _legacy_hash(plan)


def test_edit_order_does_not_move_hash() -> None:
    a, b = PlanEdit("maestro/a.py", "f"), PlanEdit("maestro/b.py", "g", "create")
    one = compute_plan_content_hash(_plan(edits=[a, b]))
    two = compute_plan_content_hash(_plan(edits=[b, a, b]))
    assert one == two
    assert one != compute_plan_content_hash(_plan())


def test_verify_refs_move_hash_and_owner_does_not() -> None:
    base = compute_plan_content_hash(_plan())
    with_ref = compute_plan_content_hash(_plan(verify_refs=["tests/test_x.py::test_y"]))
    assert with_ref != base
    owned = compute_plan_content_hash(
        _plan(verify_refs=["tests/test_x.py::test_y"], existing_owner="o"),
    )
    assert owned == with_ref


# ── UnaffectedSite ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", [None, "tests/a.py", {"path": "a"}, 3])
def test_coerce_unaffected_non_list_is_none(raw: object) -> None:
    assert coerce_unaffected_sites(raw) is None


def test_coerce_unaffected_keeps_good_items_and_drops_bad() -> None:
    raw = [
        {"path": "tests/a.py", "site": "test_x", "reason": "different symbol: Q.x"},
        {"path": "tests/b.py"},
        {"path": "", "reason": "r"},
        {"path": "tests/c.py", "site": 3, "reason": "r"},
        {"path": "tests/d.py", "reason": None},
        "tests/e.py",
    ]
    assert coerce_unaffected_sites(raw) == [
        UnaffectedSite("tests/a.py", "test_x", "different symbol: Q.x"),
        UnaffectedSite("tests/b.py", "", ""),
    ]


def test_format_unaffected_site() -> None:
    assert format_unaffected_site(UnaffectedSite("tests/a.py", "T.x", "why")) == "tests/a.py::T.x — why"
    assert format_unaffected_site(UnaffectedSite("tests/a.py", "", "why")) == "tests/a.py (every site) — why"


def test_unaffected_sites_move_hash_only_when_non_null() -> None:
    base = compute_plan_content_hash(_plan())
    assert compute_plan_content_hash(_plan(unaffected_sites=None)) == base
    empty = compute_plan_content_hash(_plan(unaffected_sites=[]))
    assert empty != base
    a, b = UnaffectedSite("tests/a.py", "x", "r"), UnaffectedSite("tests/b.py", "", "r")
    one = compute_plan_content_hash(_plan(unaffected_sites=[a, b]))
    assert one == compute_plan_content_hash(_plan(unaffected_sites=[b, a, b]))
    assert one != empty
    reworded = compute_plan_content_hash(_plan(unaffected_sites=[replace(a, reason="other"), b]))
    assert reworded != one


def test_unaffected_sites_round_trip(mem_fs: dict[str, str]) -> None:
    memory = Memory(FAKE_DIR)
    memory.save_evolution_plan(_plan(unaffected_sites=[UnaffectedSite("tests/a.py", "x", "r")]))
    loaded = memory.get_plan("p1")
    assert loaded is not None
    assert loaded.unaffected_sites == [UnaffectedSite("tests/a.py", "x", "r")]
    assert isinstance(loaded.unaffected_sites[0], UnaffectedSite)


# ── ForcedCallsite ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", [None, "maestro/a.py", {"path": "a"}, 3])
def test_coerce_forced_non_list_is_none(raw: object) -> None:
    assert coerce_forced_callsites(raw) is None


def test_coerce_forced_keeps_good_items_and_drops_bad() -> None:
    raw = [
        {"path": "maestro/a.py", "forced_by": "maestro/b.py::f", "change": "remove-parameter"},
        {"path": "maestro/c.py", "forced_by": "maestro/b.py::g", "change": "rename"},
        {"path": "maestro/d.py", "forced_by": "maestro/b.py::f", "change": "modify"},
        {"path": "", "forced_by": "maestro/b.py::f", "change": "delete"},
        {"path": "maestro/e.py", "forced_by": "", "change": "delete"},
        {"path": "maestro/f.py", "change": "delete"},
        {"path": 3, "forced_by": "x", "change": "delete"},
        "maestro/g.py",
    ]
    assert coerce_forced_callsites(raw) == [
        ForcedCallsite("maestro/a.py", "maestro/b.py::f", "remove-parameter"),
        ForcedCallsite("maestro/c.py", "maestro/b.py::g", "rename"),
    ]


def test_coerce_forced_caps_items() -> None:
    raw = [
        {"path": f"maestro/m{i}.py", "forced_by": "maestro/b.py::f", "change": "delete"}
        for i in range(FORCED_CALLSITES_MAX_ITEMS + 2)
    ]
    coerced = coerce_forced_callsites(raw)
    assert coerced is not None
    assert len(coerced) == FORCED_CALLSITES_MAX_ITEMS


def test_coerce_forced_dedupes_in_first_order() -> None:
    a = {"path": "maestro/a.py", "forced_by": "maestro/b.py::f", "change": "delete"}
    c = {"path": "maestro/c.py", "forced_by": "maestro/b.py::f", "change": "delete"}
    assert coerce_forced_callsites([a, c, dict(a)]) == [
        ForcedCallsite("maestro/a.py", "maestro/b.py::f", "delete"),
        ForcedCallsite("maestro/c.py", "maestro/b.py::f", "delete"),
    ]


def test_format_forced_callsite() -> None:
    fc = ForcedCallsite("maestro/a.py", "maestro/b.py::f", "remove-parameter")
    assert format_forced_callsite(fc) == "maestro/a.py — call sites of maestro/b.py::f (remove-parameter)"


def test_forced_callsites_move_hash_only_when_non_null() -> None:
    base = compute_plan_content_hash(_plan())
    assert compute_plan_content_hash(_plan(forced_callsites=None)) == base
    empty = compute_plan_content_hash(_plan(forced_callsites=[]))
    assert empty != base
    a = ForcedCallsite("maestro/a.py", "maestro/b.py::f", "delete")
    b = ForcedCallsite("maestro/c.py", "maestro/b.py::f", "rename")
    one = compute_plan_content_hash(_plan(forced_callsites=[a, b]))
    assert one == compute_plan_content_hash(_plan(forced_callsites=[b, a, b]))
    assert one != empty
    changed = compute_plan_content_hash(_plan(forced_callsites=[replace(a, change="rename"), b]))
    assert changed != one


def test_forced_callsites_round_trip(mem_fs: dict[str, str]) -> None:
    memory = Memory(FAKE_DIR)
    fc = ForcedCallsite("maestro/a.py", "maestro/b.py::f", "remove-parameter")
    memory.save_evolution_plan(_plan(forced_callsites=[fc]))
    loaded = memory.get_plan("p1")
    assert loaded is not None
    assert loaded.forced_callsites == [fc]
    assert isinstance(loaded.forced_callsites[0], ForcedCallsite)
