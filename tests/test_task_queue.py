"""Tests for ``maestro/task_queue.py``."""

from __future__ import annotations

import json
import logging
from dataclasses import fields
from pathlib import Path
from unittest.mock import patch

import pytest

from maestro.task_queue import (
    QueuedTask,
    TaskQueue,
    normalize_task,
)


@pytest.fixture
def queue_path(mem_fs: dict[str, str]) -> Path:
    return Path("/fake/agent/task_queue.json")


def test_load_returns_empty_when_file_missing(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    queue = TaskQueue(queue_path)
    assert queue.load() == []


def test_save_then_load_roundtrips(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    queue = TaskQueue(queue_path)
    items = [
        QueuedTask(
            task_id="abc123def456",
            goal="probe limitation",
            linked_question="What am I?",
            rationale="anchored",
            created_at="2025-01-01T00:00:00+00:00",
            last_touched_at="2025-01-01T00:00:00+00:00",
        ),
        QueuedTask(
            task_id="ghi789jkl012",
            goal="measure something",
            linked_question=None,
            rationale=None,
            created_at="2025-01-02T00:00:00+00:00",
            last_touched_at="2025-01-02T00:00:00+00:00",
        ),
    ]
    queue.save(items)
    loaded = queue.load()
    assert [q.task_id for q in loaded] == ["abc123def456", "ghi789jkl012"]
    assert loaded[0].goal == "probe limitation"
    assert loaded[0].linked_question == "What am I?"
    assert loaded[1].linked_question is None


def test_save_is_atomic_via_atomic_write(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    queue = TaskQueue(queue_path)
    queue.save([QueuedTask(task_id="abcd", goal="x")])
    # ``atomic_write`` writes to a temp file then renames; the post-rename
    # path is the only one that should appear in the in-memory fs.
    assert str(queue_path) in mem_fs


def test_head_returns_first_item_without_popping(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    queue = TaskQueue(queue_path)
    queue.save([
        QueuedTask(task_id="first", goal="a"),
        QueuedTask(task_id="second", goal="b"),
    ])
    head = queue.head()
    assert head is not None
    assert head.task_id == "first"
    # Still two items on disk.
    assert len(queue.load()) == 2


def test_pop_head_removes_first_item(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    queue = TaskQueue(queue_path)
    queue.save([
        QueuedTask(task_id="first", goal="a"),
        QueuedTask(task_id="second", goal="b"),
    ])
    head = queue.pop_head()
    assert head is not None
    assert head.task_id == "first"
    remaining = queue.load()
    assert [q.task_id for q in remaining] == ["second"]


def test_pop_head_on_empty_returns_none(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    queue = TaskQueue(queue_path)
    assert queue.pop_head() is None


def test_load_skips_malformed_entries(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    raw = json.dumps([
        {"task_id": "good", "goal": "do the thing"},
        "not a dict",
        {"task_id": "no-goal"},
        {"task_id": "", "goal": "blank id gets fresh one"},
        {"goal": "missing id gets fresh one"},
    ])
    mem_fs[str(queue_path)] = raw
    queue = TaskQueue(queue_path)
    loaded = queue.load()
    goals = [q.goal for q in loaded]
    assert "do the thing" in goals
    assert "blank id gets fresh one" in goals
    assert "missing id gets fresh one" in goals
    assert len(loaded) == 3
    for q in loaded:
        assert isinstance(q.task_id, str) and q.task_id


def test_load_returns_empty_on_corrupt_json(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    mem_fs[str(queue_path)] = "{not json"
    queue = TaskQueue(queue_path)
    assert queue.load() == []


def test_load_returns_empty_on_non_utf8_bytes(
    mem_fs: dict[str, str], queue_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    mem_fs[str(queue_path)] = "[]"
    queue = TaskQueue(queue_path)
    err = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    with caplog.at_level(logging.WARNING, logger="maestro"), \
            patch.object(Path, "read_text", side_effect=err):
        assert queue.load() == []
        assert queue.head() is None
        assert queue.pop_head() is None
    assert "Failed to load task_queue.json; treating as empty" in caplog.text


def test_load_returns_empty_on_non_list_payload(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    mem_fs[str(queue_path)] = json.dumps({"task_id": "x", "goal": "y"})
    queue = TaskQueue(queue_path)
    assert queue.load() == []


def test_load_coerces_non_string_optional_fields_to_none(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    mem_fs[str(queue_path)] = json.dumps([
        {
            "task_id": "abc",
            "goal": "g",
            "linked_question": 42,
            "rationale": ["not", "a", "string"],
        },
    ])
    queue = TaskQueue(queue_path)
    loaded = queue.load()
    assert len(loaded) == 1
    assert loaded[0].linked_question is None
    assert loaded[0].rationale is None


def test_save_persists_all_fields_in_predictable_order(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    queue = TaskQueue(queue_path)
    queue.save([
        QueuedTask(
            task_id="abc",
            goal="g",
            linked_question="q",
            rationale="r",
            created_at="ts1",
            last_touched_at="ts2",
        ),
    ])
    raw = mem_fs[str(queue_path)]
    payload = json.loads(raw)
    assert payload == [
        {
            "task_id": "abc",
            "goal": "g",
            "linked_question": "q",
            "rationale": "r",
            "created_at": "ts1",
            "last_touched_at": "ts2",
        },
    ]


def test_load_drops_stale_requeue_count_key(
    mem_fs: dict[str, str], queue_path: Path,
) -> None:
    """A pre-084 entry carrying the retired ``requeue_count`` key still loads:
    ``TaskQueue.load`` builds each task from a known-field allowlist, so the
    unknown key is dropped and the field removal needs no migration."""
    mem_fs[str(queue_path)] = json.dumps([
        {"task_id": "a", "goal": "g", "requeue_count": 3},
    ])
    queue = TaskQueue(queue_path)
    loaded = queue.load()
    assert len(loaded) == 1
    assert loaded[0].task_id == "a"
    assert not hasattr(loaded[0], "requeue_count")


def test_schema_fingerprint_includes_queued_task() -> None:
    from maestro import migration
    schema = {
        c.__name__: [f.name for f in fields(c)]
        for c in migration._TRACKED_CLASSES
    }
    assert "QueuedTask" in schema
    assert "goal" in schema["QueuedTask"]
    assert "linked_question" in schema["QueuedTask"]


# ---------------------------------------------------------------------------
# Shared defensive cleaning: normalize_task
# ---------------------------------------------------------------------------


def test_normalize_task_keeps_clean_task_unchanged() -> None:
    task = QueuedTask(
        task_id="t1",
        goal="real goal",
        linked_question="q",
        rationale="r",
    )
    assert normalize_task(task) == task


def test_normalize_task_drops_blank_goal() -> None:
    assert normalize_task(QueuedTask(task_id="t1", goal="   ")) is None


def test_normalize_task_regenerates_blank_task_id() -> None:
    normalized = normalize_task(QueuedTask(task_id="", goal="real"))
    assert normalized is not None
    assert normalized.task_id  # regenerated, non-empty
    assert normalized.goal == "real"


def test_normalize_task_coerces_non_string_optionals_to_none() -> None:
    task = QueuedTask(
        task_id="t1",
        goal="real",
        linked_question=123,  # type: ignore[arg-type]
        rationale=456,  # type: ignore[arg-type]
    )
    normalized = normalize_task(task)
    assert normalized is not None
    assert normalized.linked_question is None
    assert normalized.rationale is None
