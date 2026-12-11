"""Tests for the append-only plan status history (proposal 160 step 2)."""

from __future__ import annotations

import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from maestro import fileutil
from maestro import memory as memory_mod
from maestro.memory import EvolutionPlan, Memory, compute_plan_content_hash
from maestro.planning import plan_status_history as psh
from maestro.planning.plan_status_history import (
    PLAN_STATUS_HISTORY_FILENAME,
    PlanStatusChange,
    archive_history,
    load_plan_status_history,
    record_plan_status_change,
    status_as_of,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

MEM = Path("/fake/mem")
HISTORY = MEM / PLAN_STATUS_HISTORY_FILENAME


def _plan(plan_id: str = "p1", **overrides: object) -> EvolutionPlan:
    fields: dict[str, object] = dict(
        plan_id=plan_id,
        title=f"Plan {plan_id}",
        category="capability",
        rationale="because",
        proposed_changes=["change"],
        files_affected=["maestro/x.py"],
        expected_impact="impact",
        acceptance_criteria=["adds x"],
        created_at=datetime.now(UTC).isoformat(),
    )
    fields.update(overrides)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


def _memory_with(*plans: EvolutionPlan) -> Memory:
    memory = Memory(MEM)
    for plan in plans:
        memory.save_evolution_plan(plan)
    return memory


def _rows() -> list[PlanStatusChange]:
    return load_plan_status_history(HISTORY)


def test_update_plan_status_appends_one_status_row(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan())
    assert memory.update_plan_status("p1", "approved")
    rows = _rows()
    assert len(rows) == 1
    assert rows[0].kind == "status"
    assert rows[0].from_status == "pending_review"
    assert rows[0].to_status == "approved"
    assert rows[0].reason is None
    assert rows[0].content_hash == compute_plan_content_hash(memory.get_plan("p1"))  # type: ignore[arg-type]


def test_rejection_row_carries_the_reason(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan())
    assert memory.update_plan_status("p1", "rejected", rejection_reason="nope")
    row = _rows()[0]
    assert row.to_status == "rejected"
    assert row.reason == "nope"
    assert row.reviewed_at is not None


def test_same_status_rewrite_still_appends(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan(status="approved"))
    assert memory.update_plan_status("p1", "approved", failure_count=1)
    rows = _rows()
    assert len(rows) == 1
    assert rows[0].from_status == rows[0].to_status


def test_refused_or_missing_status_write_appends_nothing(
    mem_fs: dict[str, str],
) -> None:
    memory = _memory_with(_plan())
    assert not memory.update_plan_status("p1", "approved", expect_status="approved")
    assert not memory.update_plan_status("p1", "approved", expect_content_hash="bad")
    assert not memory.update_plan_status("missing", "approved")
    assert _rows() == []


def test_refine_appends_one_refine_row(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan())
    assert memory.refine_plan("p1", rationale="sharper")
    rows = _rows()
    assert len(rows) == 1
    assert rows[0].kind == "refine"
    assert rows[0].from_status == "pending_review"
    assert rows[0].to_status == "pending_review"
    assert rows[0].content_hash == memory.get_plan("p1").plan_content_hash  # type: ignore[union-attr]


def test_non_pending_refine_appends_nothing(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan(status="approved"))
    assert not memory.refine_plan("p1", rationale="x")
    assert not memory.refine_plan("missing", rationale="x")
    assert _rows() == []


def test_obsolete_appends_one_obsolete_row(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan(status="approved"))
    assert memory.mark_plan_obsolete(
        "p1", "Near-duplicate of q", allow_approved=True,
    )
    rows = _rows()
    assert len(rows) == 1
    assert rows[0].kind == "obsolete"
    assert rows[0].from_status == "approved"
    assert rows[0].to_status == "obsolete"
    assert rows[0].reason == "Near-duplicate of q"
    assert rows[0].refused_at_submission is False


def test_not_accepted_obsolete_appends_nothing(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan(status="merged"))
    assert not memory.mark_plan_obsolete("p1", "gone")
    assert not memory.mark_plan_obsolete("missing", "gone")
    assert _rows() == []


def test_history_never_lands_in_events(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan())
    memory.update_plan_status("p1", "approved")
    assert str(HISTORY) in mem_fs
    assert not any(key.endswith("events.jsonl") for key in mem_fs)


def test_history_append_runs_inside_the_plans_lock(mem_fs: dict[str, str]) -> None:
    memory = _memory_with(_plan())
    events: list[str] = []
    original = fileutil.file_lock

    @contextmanager
    def spy(path: Path) -> Iterator[None]:
        events.append(f"enter:{path.name}")
        with original(path):
            yield
        events.append(f"exit:{path.name}")

    with patch.object(memory_mod, "file_lock", spy), \
         patch.object(fileutil, "file_lock", spy):
        memory.update_plan_status("p1", "approved")
    plans_enter = events.index("enter:evolution_plans.jsonl")
    history_enter = events.index(f"enter:{PLAN_STATUS_HISTORY_FILENAME}")
    plans_exit = events.index("exit:evolution_plans.jsonl")
    assert plans_enter < history_enter < plans_exit


def test_load_skips_malformed_rows(mem_fs: dict[str, str]) -> None:
    good = PlanStatusChange(
        timestamp="2026-09-01T00:00:00+00:00", plan_id="p1", kind="status",
        from_status="pending_review", to_status="approved",
    )
    record_plan_status_change(HISTORY, good)
    mem_fs[str(HISTORY)] += (
        "not json\n[1]\n{\"plan_id\": \"p\"}\n"
        + json.dumps({**good.__dict__, "kind": "weird"}) + "\n"
        + json.dumps({**good.__dict__, "plan_id": 3}) + "\n\n"
    )
    assert load_plan_status_history(HISTORY) == [good]


def test_load_logs_only_a_bounded_number_of_malformed_rows(
    mem_fs: dict[str, str],
) -> None:
    mem_fs[str(HISTORY)] = "x\n" * (psh._MALFORMED_LOG_LIMIT + 5)
    with patch.object(psh.logger, "debug") as debug:
        assert load_plan_status_history(HISTORY) == []
    assert debug.call_count == psh._MALFORMED_LOG_LIMIT


def test_load_missing_file_is_empty(mem_fs: dict[str, str]) -> None:
    assert load_plan_status_history(HISTORY) == []


def _change(plan_id: str, ts: str, to_status: str) -> PlanStatusChange:
    return PlanStatusChange(
        timestamp=ts, plan_id=plan_id, kind="status",
        from_status="pending_review", to_status=to_status,
    )


def test_status_as_of_before_and_after_a_transition() -> None:
    plan = _plan(status="rejected", reviewed_at="2026-09-05T00:00:00")
    rows = [
        _change("p1", "2026-09-02T00:00:00", "approved"),
        _change("p1", "2026-09-05T00:00:00", "rejected"),
        _change("other", "2026-09-01T00:00:00", "merged"),
    ]
    assert status_as_of(plan, rows, "2026-09-01T00:00:00") == "pending_review"
    assert status_as_of(plan, rows, "2026-09-03T00:00:00") == "approved"
    assert status_as_of(plan, rows, "2026-09-05T00:00:00") == "rejected"


def test_status_as_of_before_first_row_reads_its_from_status() -> None:
    plan = _plan(status="merged", reviewed_at="2026-09-01T00:00:00")
    rows = [
        PlanStatusChange(timestamp="2026-09-09T00:00:00", plan_id="p1",
                         kind="status", from_status="approved", to_status="merged"),
        PlanStatusChange(timestamp="2026-09-07T00:00:00", plan_id="p1",
                         kind="status", from_status="approved",
                         to_status="implemented"),
    ]
    assert status_as_of(plan, rows, "2026-09-05T00:00:00") == "approved"
    assert status_as_of(plan, rows, "2026-09-08T00:00:00") == "implemented"


def test_load_skips_unknown_fields_instead_of_the_row(mem_fs: dict[str, str]) -> None:
    mem_fs[str(HISTORY)] = json.dumps({
        "timestamp": "2026-09-01", "plan_id": "p1", "kind": "status",
        "from_status": "pending_review", "to_status": "approved",
        "future_field": 1,
    }) + "\n"
    rows = load_plan_status_history(HISTORY)
    assert [row.to_status for row in rows] == ["approved"]


def test_status_as_of_no_history_falls_back_to_reviewed_at() -> None:
    plan = _plan(status="merged", reviewed_at="2026-09-05T00:00:00")
    assert status_as_of(plan, [], "2026-09-06") == "approved"
    assert status_as_of(plan, [], "2026-09-04") == "pending_review"
    rejected = _plan(status="rejected", reviewed_at="2026-09-05T00:00:00")
    assert status_as_of(rejected, [], "2026-09-06") == "rejected"
    obsolete = _plan(status="obsolete", reviewed_at="2026-09-05T00:00:00")
    assert status_as_of(obsolete, [], "2026-09-06") == "pending_review"
    unreviewed = _plan(status="pending_review", reviewed_at=None)
    assert status_as_of(unreviewed, [], "2026-09-06") == "pending_review"


def test_archive_history_rotates_rows_of_cold_plans(mem_fs: dict[str, str]) -> None:
    record_plan_status_change(HISTORY, _change("hot", "2026-09-01", "approved"))
    record_plan_status_change(HISTORY, _change("cold", "2026-09-01", "merged"))
    mem_fs[str(HISTORY)] += "corrupt\n[2]\n\n"
    archive_history(HISTORY, {"hot"})
    hot = mem_fs[str(HISTORY)].splitlines()
    assert [json.loads(line)["plan_id"] for line in hot[:1]] == ["hot"]
    assert hot[1:] == ["corrupt", "[2]"]
    cold = mem_fs[str(HISTORY) + ".archive.jsonl"].splitlines()
    assert [json.loads(line)["plan_id"] for line in cold] == ["cold"]


def test_archive_history_noop_when_nothing_rotates(mem_fs: dict[str, str]) -> None:
    archive_history(HISTORY, set())
    assert str(HISTORY) not in mem_fs
    record_plan_status_change(HISTORY, _change("hot", "2026-09-01", "approved"))
    before = mem_fs[str(HISTORY)]
    archive_history(HISTORY, {"hot"})
    assert mem_fs[str(HISTORY)] == before
    assert str(HISTORY) + ".archive.jsonl" not in mem_fs


def test_memory_archive_rotates_history_with_its_plan(mem_fs: dict[str, str]) -> None:
    old = (datetime.now(UTC) - timedelta(days=90)).isoformat()
    memory = _memory_with(
        _plan("cold", created_at=old, status="pending_review"),
        _plan("hot"),
    )
    memory.update_plan_status("cold", "merged")
    memory.update_plan_status("hot", "approved")
    mem_fs[str(MEM / "evolution_plans.jsonl")] += "garbage\n[1]\n"
    memory.archive(30)
    hot_ids = [r.plan_id for r in _rows()]
    assert hot_ids == ["hot"]
    cold = mem_fs[str(HISTORY) + ".archive.jsonl"].splitlines()
    assert [json.loads(line)["plan_id"] for line in cold] == ["cold"]


def test_memory_archive_history_pass_runs_under_the_plans_lock(
    mem_fs: dict[str, str],
) -> None:
    old = (datetime.now(UTC) - timedelta(days=90)).isoformat()
    memory = _memory_with(_plan("cold", created_at=old, status="pending_review"))
    memory.update_plan_status("cold", "merged")
    held: set[str] = set()
    seen_held: list[bool] = []
    real_lock = memory_mod.file_lock
    real_archive = psh.archive_history

    @contextmanager
    def tracking_lock(path: Path) -> Iterator[None]:
        with real_lock(path):
            held.add(Path(path).name)
            try:
                yield
            finally:
                held.discard(Path(path).name)

    def spy(path: Path, hot_ids: set[str]) -> None:
        seen_held.append("evolution_plans.jsonl" in held)
        real_archive(path, hot_ids)

    with patch.object(memory_mod, "file_lock", tracking_lock), \
         patch.object(memory_mod, "archive_history", spy):
        memory.archive(30)
    assert seen_held == [True]
    assert [r.plan_id for r in _rows()] == []
