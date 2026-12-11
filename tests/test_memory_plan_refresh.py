"""Proposal 163 step 2 — refresh vocabulary, plan fields and the two Memory doors."""

from __future__ import annotations

import dataclasses
import json
from unittest.mock import MagicMock, patch

import pytest

from maestro.memory import (
    EvolutionPlan,
    compute_curation_fingerprint,
    compute_plan_content_hash,
)
from maestro.planning.plan_status_history import load_plan_status_history
from maestro.types import REFRESH_TRIGGERS
from tests.test_memory import FAKE_DIR, _make_memory, _sample_plan

_PLANS = str(FAKE_DIR / "evolution_plans.jsonl")
_BASE_ROW = {
    "title": "t", "category": "capability", "rationale": "r",
    "proposed_changes": [], "files_affected": [], "expected_impact": "",
    "status": "pending_review", "created_at": "2025-01-01T00:00:00Z",
}


def _seeded(plan_id: str = "p", status: str = "pending_review") -> EvolutionPlan:
    plan = _sample_plan(plan_id)
    plan.status = status  # type: ignore[assignment]
    plan.plan_content_hash = "c" * 64
    plan.notified_content_hash = "n" * 64
    plan.refined_at = "2025-02-01T00:00:00+00:00"
    plan.last_curated_at = "2025-02-02T00:00:00+00:00"
    plan.curated_hash = "h" * 64
    return plan


def _write_rows(mem_fs: dict[str, str], rows: list[dict[str, object]]) -> None:
    mem_fs[_PLANS] = "".join(json.dumps(r) + "\n" for r in rows)


def test_refresh_triggers_vocabulary() -> None:
    assert frozenset({"overlap", "age", "promotion", "feedback", "critic"}) == REFRESH_TRIGGERS


def test_fields_round_trip(mem_fs: dict[str, str]) -> None:
    mem = _make_memory(mem_fs)
    plan = _sample_plan("p")
    plan.base_sha = "a" * 40
    plan.last_refreshed_at = "2026-01-01T00:00:00+00:00"
    plan.refresh_trigger = "age"
    mem.save_evolution_plan(plan)
    got = mem.get_plan("p")
    assert got is not None
    assert got.base_sha == "a" * 40
    assert got.last_refreshed_at == "2026-01-01T00:00:00+00:00"
    assert got.refresh_trigger == "age"


def test_legacy_and_bad_rows_normalise(mem_fs: dict[str, str]) -> None:
    mem = _make_memory(mem_fs)
    _write_rows(mem_fs, [
        {**_BASE_ROW, "plan_id": "legacy"},
        {**_BASE_ROW, "plan_id": "nonstr", "base_sha": 7, "last_refreshed_at": ["x"]},
        {**_BASE_ROW, "plan_id": "bogus", "refresh_trigger": "bogus"},
        {**_BASE_ROW, "plan_id": "int", "refresh_trigger": 3},
        {**_BASE_ROW, "plan_id": "none", "refresh_trigger": None},
    ])
    for pid in ("legacy", "nonstr", "bogus", "int", "none"):
        got = mem.get_plan(pid)
        assert got is not None
        assert got.base_sha is None
        assert got.last_refreshed_at is None
        assert got.refresh_trigger is None


def test_new_fields_leave_hashes_stable() -> None:
    plan = _sample_plan("p")
    content = compute_plan_content_hash(plan)
    curation = compute_curation_fingerprint(plan)
    stamped = dataclasses.replace(
        plan, base_sha="b" * 40, last_refreshed_at="2026-01-01T00:00:00+00:00",
        refresh_trigger="critic",
    )
    assert compute_plan_content_hash(stamped) == content
    assert compute_curation_fingerprint(stamped) == curation


def test_stamp_plan_refreshed_sets_fields_only(mem_fs: dict[str, str]) -> None:
    mem = _make_memory(mem_fs)
    plan = _seeded()
    plan.refresh_trigger = "age"
    mem.save_evolution_plan(plan)
    history_path = FAKE_DIR / "plan_status_history.jsonl"
    history_before = len(load_plan_status_history(history_path))
    before = mem.get_plan("p")
    assert before is not None
    assert mem.stamp_plan_refreshed("p", base_sha="f" * 40, refreshed_at="2026-03-01T00:00:00+00:00")
    got = mem.get_plan("p")
    assert got is not None
    assert got.base_sha == "f" * 40
    assert got.last_refreshed_at == "2026-03-01T00:00:00+00:00"
    assert got.refresh_trigger is None
    for name in ("plan_content_hash", "notified_content_hash", "refined_at",
                 "last_curated_at", "curated_hash", "status"):
        assert getattr(got, name) == getattr(before, name)
    assert len(load_plan_status_history(history_path)) == history_before


@pytest.mark.parametrize("status", ["approved", "obsolete", "rejected"])
def test_stamp_plan_refreshed_refuses_non_pending(mem_fs: dict[str, str], status: str) -> None:
    mem = _make_memory(mem_fs)
    mem.save_evolution_plan(_seeded(status=status))
    snapshot = mem_fs[_PLANS]
    assert mem.stamp_plan_refreshed("p", base_sha="f", refreshed_at="t") is False
    assert mem.stamp_plan_refreshed("missing", base_sha="f", refreshed_at="t") is False
    assert mem_fs[_PLANS] == snapshot


@pytest.mark.parametrize(("base_sha", "refreshed_at"), [(" ", "t"), ("f", "")])
def test_stamp_plan_refreshed_blank_raises_before_lock(
    mem_fs: dict[str, str], base_sha: str, refreshed_at: str,
) -> None:
    mem = _make_memory(mem_fs)
    lock = MagicMock()
    with patch("maestro.memory.file_lock", lock), pytest.raises(ValueError):
        mem.stamp_plan_refreshed("p", base_sha=base_sha, refreshed_at=refreshed_at)
    lock.assert_not_called()


def test_stamp_refresh_owed_keeps_first(mem_fs: dict[str, str]) -> None:
    mem = _make_memory(mem_fs)
    mem.save_evolution_plan(_seeded())
    before = mem.get_plan("p")
    assert before is not None
    assert mem.stamp_refresh_owed("p", "age") is True
    assert mem.stamp_refresh_owed("p", "feedback") is False
    got = mem.get_plan("p")
    assert got is not None
    assert got.refresh_trigger == "age"
    assert got.plan_content_hash == before.plan_content_hash
    assert got.curated_hash == before.curated_hash


@pytest.mark.parametrize("status", ["approved", "obsolete"])
def test_stamp_refresh_owed_refuses_non_pending(mem_fs: dict[str, str], status: str) -> None:
    mem = _make_memory(mem_fs)
    mem.save_evolution_plan(_seeded(status=status))
    snapshot = mem_fs[_PLANS]
    assert mem.stamp_refresh_owed("p", "age") is False
    assert mem.stamp_refresh_owed("missing", "age") is False
    assert mem_fs[_PLANS] == snapshot


def test_stamp_refresh_owed_rejects_unknown_trigger(mem_fs: dict[str, str]) -> None:
    mem = _make_memory(mem_fs)
    with pytest.raises(ValueError):
        mem.stamp_refresh_owed("p", "bogus")  # type: ignore[arg-type]


def test_refine_plan_clears_owed_trigger_keeps_base(mem_fs: dict[str, str]) -> None:
    mem = _make_memory(mem_fs)
    mem.save_evolution_plan(_seeded())
    assert mem.stamp_plan_refreshed("p", base_sha="b" * 40, refreshed_at="2025-03-01T00:00:00+00:00")
    assert mem.stamp_refresh_owed("p", "feedback") is True
    assert mem.refine_plan("p", rationale="rewritten") is True
    got = mem.get_plan("p")
    assert got is not None
    assert got.refresh_trigger is None
    assert got.base_sha == "b" * 40
