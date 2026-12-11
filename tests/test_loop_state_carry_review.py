"""Carry multiset merge, crash-between-writes rerun, and on-disk save normalisation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

import maestro.loop_state as loop_state_module
from maestro.consciousness import DEFAULT_LIMITATIONS
from maestro.loop_state import LoopState, LoopStateStore, carry_legacy_loop_state
from maestro.migration import ensure_schema

D = Path("/fake/lsr")
MODEL = str(D / "self_model.json")
LOOP = str(D / "loop_state.json")


def _model(**extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "identity_statements": ["I am"],
        "seeded_limitations": [key for key, _ in DEFAULT_LIMITATIONS],
    }
    base.update(extra)
    return base


def test_carry_keeps_non_adjacent_legacy_duplicates(mem_fs: dict[str, str]) -> None:
    mem_fs[MODEL] = json.dumps(_model(pending_user_requests=["a", "b", "a"]))
    assert carry_legacy_loop_state(D) is True
    assert json.loads(mem_fs[LOOP])["pending_user_requests"] == ["a", "b", "a"]


def test_carry_dedups_legacy_against_live_as_multiset(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({"pending_user_requests": ["a"], "awakened_at": "t"})
    mem_fs[MODEL] = json.dumps(_model(pending_user_requests=["a", "b", "a"]))
    carry_legacy_loop_state(D)
    assert json.loads(mem_fs[LOOP])["pending_user_requests"] == ["a", "b", "a"]


def test_real_crash_between_writes_then_rerun(mem_fs: dict[str, str]) -> None:
    legacy = _model(
        pending_user_requests=["x", "y", "x"],
        enqueued_instruction_ids=["m1"],
        pending_pr_requests=[{"directive": "Remediate PR #2: v", "pr_branch": "b"}],
        evolution_count=5,
        awakened_at="2025-01-01T00:00:00+00:00",
    )
    mem_fs[MODEL] = json.dumps(legacy)
    real_write = loop_state_module.atomic_write

    def _crash_on_model(path: Path, content: str) -> None:
        if str(path) == MODEL:
            raise OSError("crash")
        real_write(path, content)

    with (
        patch.object(loop_state_module, "atomic_write", side_effect=_crash_on_model),
        pytest.raises(OSError, match="crash"),
    ):
        carry_legacy_loop_state(D)
    first = mem_fs[LOOP]
    state = json.loads(first)
    assert state["pending_user_requests"] == ["x", "y", "x"]
    assert state["evolution_count"] == 5
    assert "pending_user_requests" in json.loads(mem_fs[MODEL])

    ensure_schema(D)
    assert mem_fs[LOOP] == first
    model = json.loads(mem_fs[MODEL])
    for key in loop_state_module.LEGACY_LOOP_STATE_KEYS:
        assert key not in model


def test_mutate_normalises_on_disk(mem_fs: dict[str, str]) -> None:
    def _fill(state: LoopState) -> None:
        state.pending_user_requests.extend(f"r{i}" for i in range(12))
        state.pending_user_requests[0] = "z" * 300
        state.enqueued_instruction_ids.extend(f"m{i}" for i in range(12))

    LoopStateStore(D).mutate(_fill)
    raw = json.loads(mem_fs[LOOP])
    assert len(raw["pending_user_requests"]) == 10
    assert len(raw["pending_user_requests"][0]) == 200
    assert raw["pending_user_requests"][9] == "r9"
    assert raw["enqueued_instruction_ids"] == [f"m{i}" for i in range(2, 12)]


def test_carry_preserves_live_user_request_sources(mem_fs: dict[str, str]) -> None:
    mem_fs[LOOP] = json.dumps({
        "pending_user_requests": ["a"],
        "user_request_sources": [{"request": "a", "message_id": "m1"}],
        "awakened_at": "t",
    })
    mem_fs[MODEL] = json.dumps(_model(pending_user_requests=["b"]))
    carry_legacy_loop_state(D)
    data = json.loads(mem_fs[LOOP])
    assert data["pending_user_requests"] == ["a", "b"]
    assert data["user_request_sources"] == [{"request": "a", "message_id": "m1"}]
