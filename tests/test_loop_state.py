"""Tests for ``maestro/loop_state.py`` and its ``ensure_schema`` carry (proposal 170)."""

from __future__ import annotations

import ast
import dataclasses
import json
import logging
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

import maestro.consciousness as consciousness_module
import maestro.loop_state as loop_state_module
import maestro.migration as migration_module
from maestro.consciousness import DEFAULT_LIMITATIONS, SelfModel
from maestro.loop_state import (
    LEGACY_LOOP_STATE_KEYS,
    DequeuedUserRequest,
    LoopState,
    LoopStateStore,
    PendingPRRequest,
    UserRequestSource,
    carry_legacy_loop_state,
    truncate_user_request,
)
from maestro.migration import ensure_schema

D = Path("/fake/ls")
MODEL = str(D / "self_model.json")
LOOP = str(D / "loop_state.json")
_REPO = Path(__file__).resolve().parent.parent


def _legacy_model() -> dict[str, Any]:
    return {
        "identity_statements": ["I am"],
        "open_questions": ["q?"],
        "surprise_count": 2,
        "future_key": {"nested": [1, 2]},
        # The production shape: every catalog limitation already seeded, so
        # ``_seed_self_model`` performs no re-save of its own.
        "seeded_limitations": [key for key, _ in DEFAULT_LIMITATIONS],
        "pending_user_requests": ["do a", "do b"],
        "enqueued_instruction_ids": ["m1", "m2"],
        "pending_pr_requests": [
            "Remediate PR #1: v1",
            {"directive": "Remediate PR #2: v2", "pr_branch": "feat/x"},
        ],
        "evolution_count": 7,
        "awakened_at": "2025-01-01T00:00:00+00:00",
    }


def _raw(mem_fs: dict[str, str], key: str) -> dict[str, Any]:
    return json.loads(mem_fs[key])


# --- carry and ensure_schema -------------------------------------------------


def test_ensure_schema_carries_legacy_keys_and_strips_them(mem_fs: dict[str, str]) -> None:
    legacy = _legacy_model()
    mem_fs[MODEL] = json.dumps(legacy)
    ensure_schema(D)
    state = LoopStateStore(D).load()
    assert state.pending_user_requests == ["do a", "do b"]
    assert state.enqueued_instruction_ids == ["m1", "m2"]
    assert state.pending_pr_requests == [
        PendingPRRequest("Remediate PR #1: v1"),
        PendingPRRequest("Remediate PR #2: v2", "feat/x"),
    ]
    assert state.evolution_count == 7
    assert state.awakened_at == "2025-01-01T00:00:00+00:00"
    expected = {k: v for k, v in legacy.items() if k not in LEGACY_LOOP_STATE_KEYS}
    assert _raw(mem_fs, MODEL) == expected


def test_carry_keeps_every_other_raw_key(mem_fs: dict[str, str]) -> None:
    legacy = _legacy_model()
    mem_fs[MODEL] = json.dumps(legacy)
    assert carry_legacy_loop_state(D) is True
    expected = {k: v for k, v in legacy.items() if k not in LEGACY_LOOP_STATE_KEYS}
    assert _raw(mem_fs, MODEL) == expected


def test_second_ensure_schema_writes_neither_file(mem_fs: dict[str, str]) -> None:
    mem_fs[MODEL] = json.dumps(_legacy_model())
    ensure_schema(D)
    before = (mem_fs[MODEL], mem_fs[LOOP])
    written: list[Path] = []

    def _record(path: Path, content: str) -> None:
        written.append(Path(path))

    with (
        patch.object(loop_state_module, "atomic_write", side_effect=_record),
        patch.object(consciousness_module, "atomic_write", side_effect=_record),
        patch.object(migration_module, "atomic_write", side_effect=_record),
    ):
        ensure_schema(D)
    targets = {Path(MODEL), Path(LOOP)}
    assert [p for p in written if p in targets] == []
    assert (mem_fs[MODEL], mem_fs[LOOP]) == before


def test_crash_between_writes_rerun_merges_equal_then_strips(mem_fs: dict[str, str]) -> None:
    legacy = _legacy_model()
    mem_fs[MODEL] = json.dumps(legacy)
    mem_fs[LOOP] = json.dumps({
        "pending_user_requests": ["do a", "do b"],
        "enqueued_instruction_ids": ["m1", "m2"],
        "pending_pr_requests": [
            {"directive": "Remediate PR #1: v1", "pr_branch": None},
            {"directive": "Remediate PR #2: v2", "pr_branch": "feat/x"},
        ],
        "evolution_count": 3,
        "awakened_at": "2026-01-01T00:00:00+00:00",
    })
    ensure_schema(D)
    state = LoopStateStore(D).load()
    assert state.pending_user_requests == ["do a", "do b"]
    assert len(state.pending_pr_requests) == 2
    assert state.evolution_count == 7
    assert state.awakened_at == "2025-01-01T00:00:00+00:00"
    assert "pending_user_requests" not in _raw(mem_fs, MODEL)


def test_default_loop_state_plus_legacy_keeps_legacy(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps(dataclasses.asdict(LoopState(
        pending_user_requests=["live"], evolution_count=2, awakened_at="2026-05-05",
    )))
    mem_fs[MODEL] = json.dumps(_legacy_model())
    carry_legacy_loop_state(D)
    state = LoopStateStore(D).load()
    assert state.pending_user_requests == ["live", "do a", "do b"]
    assert state.evolution_count == 7
    assert state.awakened_at == "2025-01-01T00:00:00+00:00"


def test_live_awakened_kept_when_legacy_blank(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({"awakened_at": "2026-05-05"})
    mem_fs[MODEL] = json.dumps({"evolution_count": 1, "awakened_at": ""})
    carry_legacy_loop_state(D)
    assert LoopStateStore(D).load().awakened_at == "2026-05-05"


def test_fresh_dir_carry_seeds_but_reports_nothing_carried(mem_fs: dict[str, str]) -> None:
    assert carry_legacy_loop_state(D) is False
    assert LoopStateStore(D).load().awakened_at != ""


def test_fresh_dir_seeds_awakened_at_once(mem_fs: dict[str, str]) -> None:
    ensure_schema(D)
    first = LoopStateStore(D).load().awakened_at
    assert first != ""
    ensure_schema(D)
    assert LoopStateStore(D).load().awakened_at == first
    assert LoopStateStore(D).load().awakened_at == first


def test_carry_runs_before_backfill_and_seed(mem_fs: dict[str, str]) -> None:
    import maestro.migration as migration

    order = MagicMock()
    with (
        patch.object(migration, "carry_legacy_loop_state", order.carry),
        patch.object(migration, "migrate_backfill_hashes", order.backfill),
        patch.object(migration, "_seed_self_model", order.seed),
    ):
        order.carry.return_value = True
        ensure_schema(D)
    names = [c[0] for c in order.mock_calls]
    assert names[:3] == ["carry", "backfill", "seed"]


@pytest.mark.parametrize("target", [MODEL, LOOP])
@pytest.mark.parametrize("content", ["{not json", "[1, 2]"])
def test_corrupt_input_raises_and_leaves_files_unchanged(
    mem_fs: dict[str, str], target: str, content: str,
) -> None:
    mem_fs[MODEL] = json.dumps(_legacy_model())
    mem_fs[LOOP] = json.dumps({"evolution_count": 1})
    mem_fs[target] = content
    before = (mem_fs[MODEL], mem_fs[LOOP])
    with pytest.raises((json.JSONDecodeError, ValueError)):
        ensure_schema(D)
    assert (mem_fs[MODEL], mem_fs[LOOP]) == before


def test_carry_has_no_broad_except() -> None:
    tree = ast.parse((_REPO / "maestro" / "loop_state.py").read_text(encoding="utf-8"))
    handlers = [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]
    names = [ast.unparse(h.type) for h in handlers if h.type is not None]
    assert names == ["FileNotFoundError"]


# --- LoopStateStore ----------------------------------------------------------


def test_load_absent_returns_defaults_and_writes_nothing(mem_fs: dict[str, str]) -> None:
    assert LoopStateStore(D).load() == LoopState()
    assert LOOP not in mem_fs


@pytest.mark.parametrize("content", ["{oops", "\"str\""])
def test_load_corrupt_raises(mem_fs: dict[str, str], content: str) -> None:
    mem_fs[LOOP] = content
    with pytest.raises((json.JSONDecodeError, ValueError)):
        LoopStateStore(D).load()


def test_mutate_rereads_live_file_under_lock(mem_fs: dict[str, str]) -> None:
    store = LoopStateStore(D)
    store.mutate(lambda s: s.pending_user_requests.append("a"))
    snapshot = store.load()
    mem_fs[LOOP] = json.dumps({"pending_user_requests": ["a", "concurrent"]})
    locked: list[Path] = []
    written: list[Path] = []
    real_lock = loop_state_module.file_lock
    real_write = loop_state_module.atomic_write

    def _lock(p: Path) -> Any:
        locked.append(p)
        return real_lock(p)

    def _write(p: Path, c: str) -> None:
        written.append(p)
        real_write(p, c)

    with (
        patch.object(loop_state_module, "file_lock", _lock),
        patch.object(loop_state_module, "atomic_write", _write),
    ):
        store.mutate(lambda s: s.pending_user_requests.append("b"))
    assert snapshot.pending_user_requests == ["a"]
    assert store.load().pending_user_requests == ["a", "concurrent", "b"]
    assert locked == [store.path]
    assert written == [store.path]


def test_dequeue_user_request(mem_fs: dict[str, str]) -> None:
    store = LoopStateStore(D)
    assert store.dequeue_user_request() is None
    store.mutate(lambda s: s.pending_user_requests.extend(["x", "y"]))
    assert store.dequeue_user_request() == DequeuedUserRequest("x", None)
    assert store.load().pending_user_requests == ["y"]


def test_dequeue_pr_request_revalidates(mem_fs: dict[str, str]) -> None:
    store = LoopStateStore(D)
    entry = PendingPRRequest("Remediate PR #5: x", "b")
    assert store.dequeue_pr_request(entry) is None
    store.mutate(lambda s: s.pending_pr_requests.extend(
        [PendingPRRequest("other"), entry],
    ))
    assert store.dequeue_pr_request(PendingPRRequest("vanished")) is None
    assert store.dequeue_pr_request(entry) == entry
    assert store.load().pending_pr_requests == [PendingPRRequest("other")]


def test_increment_evolution_is_one_mutate(mem_fs: dict[str, str]) -> None:
    store = LoopStateStore(D)
    with patch.object(store, "mutate", wraps=store.mutate) as spy:
        result = store.increment_evolution()
    assert spy.call_count == 1
    assert result.evolution_count == 1
    assert store.load().evolution_count == 1


# --- normalisation -----------------------------------------------------------


def test_queue_head_keeps_ten_with_warning(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    mem_fs[LOOP] = json.dumps({"pending_user_requests": [f"r{i}" for i in range(12)]})
    with caplog.at_level(logging.WARNING, logger="maestro.loop_state"):
        state = LoopStateStore(D).load()
    assert state.pending_user_requests == [f"r{i}" for i in range(10)]
    assert "dropped 2 entries" in caplog.text


def test_single_drop_warning_wording(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    mem_fs[LOOP] = json.dumps({"pending_pr_requests": [f"p{i}" for i in range(11)]})
    with caplog.at_level(logging.WARNING, logger="maestro.loop_state"):
        state = LoopStateStore(D).load()
    assert len(state.pending_pr_requests) == 10
    assert "dropped 1 entry" in caplog.text


def test_user_item_truncated_to_200(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({"pending_user_requests": ["x" * 300]})
    item = LoopStateStore(D).load().pending_user_requests[0]
    assert len(item) == 200
    assert item == truncate_user_request("x" * 300)


def test_scalar_user_request_becomes_list(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({"pending_user_requests": "solo"})
    assert LoopStateStore(D).load().pending_user_requests == ["solo"]


def test_pr_directive_untruncated(mem_fs: dict[str, str]) -> None:
    long = "Remediate PR #9: " + "y" * 5000
    mem_fs[LOOP] = json.dumps({"pending_pr_requests": [{"directive": long}]})
    assert LoopStateStore(D).load().pending_pr_requests[0].directive == long


def test_blank_and_invalid_entries_dropped(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({
        "pending_user_requests": ["", "  ", 3, None, "ok"],
        "pending_pr_requests": [
            "", 5, {"directive": " "}, {"directive": 3},
            {"directive": "d", "pr_branch": 7},
        ],
        "enqueued_instruction_ids": "not-a-list",
    })
    state = LoopStateStore(D).load()
    assert state.pending_user_requests == ["ok"]
    assert state.pending_pr_requests == [PendingPRRequest("d", None)]
    assert state.enqueued_instruction_ids == []


def test_non_list_queue_becomes_empty(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({"pending_user_requests": 5, "pending_pr_requests": {}})
    state = LoopStateStore(D).load()
    assert state.pending_user_requests == []
    assert state.pending_pr_requests == []


def test_ids_tail_keep_ten(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({"enqueued_instruction_ids": [f"m{i}" for i in range(12)] + [4]})
    assert LoopStateStore(D).load().enqueued_instruction_ids == [f"m{i}" for i in range(2, 12)]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(3.0, 3), (-1, 0), (True, 0), ("5", 0), (4, 4)],
)
def test_count_coercion(mem_fs: dict[str, str], raw: Any, expected: int) -> None:
    mem_fs[LOOP] = json.dumps({"evolution_count": raw, "awakened_at": 9})
    state = LoopStateStore(D).load()
    assert state.evolution_count == expected
    assert state.awakened_at == ""


def test_unknown_keys_dropped(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({"surprise": 1, "evolution_count": 2})
    assert LoopStateStore(D).load() == LoopState(evolution_count=2)


# --- structure ---------------------------------------------------------------


def test_selfmodel_lacks_loop_fields() -> None:
    names = {f.name for f in dataclasses.fields(SelfModel)}
    for key in LEGACY_LOOP_STATE_KEYS:
        assert key not in names
    assert "surprise_count" not in names


def test_pending_pr_request_defined_only_in_loop_state() -> None:
    owners = []
    for path in sorted((_REPO / "maestro").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "class PendingPRRequest" not in text:
            continue
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.ClassDef) and node.name == "PendingPRRequest":
                owners.append(path.relative_to(_REPO).as_posix())
    assert owners == ["maestro/loop_state.py"]


@pytest.mark.parametrize(
    "name",
    ["PendingPRRequest", "dequeue_user_request", "dequeue_pr_request", "increment_evolution"],
)
def test_consciousness_lacks_moved_attributes(name: str) -> None:
    assert not hasattr(consciousness_module, name)
    assert not hasattr(consciousness_module.Consciousness, name)


def test_loop_state_imports_stdlib_and_fileutil_only() -> None:
    tree = ast.parse((_REPO / "maestro" / "loop_state.py").read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    non_stdlib = {
        m for m in modules
        if m.split(".")[0] not in sys.stdlib_module_names and m != "__future__"
    }
    assert non_stdlib == {"maestro.fileutil"}


def test_user_request_sources_round_trip_and_fifo_pop(mem_fs: dict[str, str]) -> None:
    store = LoopStateStore(D)

    def _seed(s: LoopState) -> None:
        s.pending_user_requests.extend(["x", "y", "x"])
        s.user_request_sources.extend([
            UserRequestSource("x", "m1"), UserRequestSource("y", "m2"),
            UserRequestSource("x", "m3"),
        ])

    store.mutate(_seed)
    assert store.load().user_request_sources == [
        UserRequestSource("x", "m1"), UserRequestSource("y", "m2"),
        UserRequestSource("x", "m3"),
    ]
    assert store.dequeue_user_request() == DequeuedUserRequest("x", "m1")
    assert store.dequeue_user_request() == DequeuedUserRequest("y", "m2")
    assert store.dequeue_user_request() == DequeuedUserRequest("x", "m3")
    assert store.load().user_request_sources == []


def test_legacy_loop_state_without_sources_loads_unthreaded(mem_fs: dict[str, str]) -> None:
    mem_fs[str(D / "loop_state.json")] = json.dumps({"pending_user_requests": ["old"]})
    store = LoopStateStore(D)
    assert store.load().user_request_sources == []
    assert store.dequeue_user_request() == DequeuedUserRequest("old", None)


def test_normalise_prunes_orphan_and_malformed_sources(mem_fs: dict[str, str]) -> None:
    mem_fs[str(D / "loop_state.json")] = json.dumps({
        "pending_user_requests": ["a"],
        "user_request_sources": [
            {"request": "a", "message_id": "old"},
            {"request": "gone", "message_id": "m9"},
            {"request": "a", "message_id": ""},
            {"request": 3, "message_id": "m8"},
            "junk",
            {"request": "a", "message_id": "new"},
        ],
    })
    assert LoopStateStore(D).load().user_request_sources == [
        UserRequestSource("a", "old"),
    ]
    mem_fs[str(D / "loop_state.json")] = json.dumps({
        "pending_user_requests": ["a"], "user_request_sources": "bad",
    })
    assert LoopStateStore(D).load().user_request_sources == []


def test_head_keep_drops_sources_of_dropped_entries(mem_fs: dict[str, str]) -> None:
    texts = [f"t{i}" for i in range(12)]
    mem_fs[str(D / "loop_state.json")] = json.dumps({
        "pending_user_requests": texts,
        "user_request_sources": [
            {"request": t, "message_id": f"m{i}"} for i, t in enumerate(texts)
        ],
    })
    sources = LoopStateStore(D).load().user_request_sources
    assert [s.message_id for s in sources] == [f"m{i}" for i in range(10)]


def test_prune_keeps_oldest_source_when_cap_drops_duplicate(mem_fs: dict[str, str]) -> None:
    queue = ["X"] + [f"t{i}" for i in range(9)] + ["X"]
    mem_fs[str(D / "loop_state.json")] = json.dumps({
        "pending_user_requests": queue,
        "user_request_sources": [
            {"request": "X", "message_id": "m1"},
            {"request": "X", "message_id": "m11"},
        ],
    })
    store = LoopStateStore(D)
    assert store.load().user_request_sources == [UserRequestSource("X", "m1")]
    assert store.dequeue_user_request() == DequeuedUserRequest("X", "m1")
