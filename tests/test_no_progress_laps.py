"""Tests for the consecutive-no-progress lap sensor (proposal 089 step 4).

``pr_readiness_improved`` and ``measure_no_progress_laps`` define a *productive*
remediation lap — one that cleared a freshly-arrived blocker — and count the
current run of laps that cleared nothing, so a PR churning *with* progress (the
healthy churn of a fast main) never accumulates while a genuinely stuck one does.
``mem_fs`` only — no real filesystem, per Testing Principles.
"""

from __future__ import annotations

import json
from pathlib import Path

from maestro.remediation_tracker import (
    measure_no_progress_laps,
    pr_readiness_improved,
)

_DIR = Path("/fake/np")


def _snap(
    *,
    ready: bool = False,
    threads: int = 0,
    overflow: int = 0,
    ci: str = "GREEN",
    behind: bool = False,
    conflicting: bool = False,
) -> dict[str, object]:
    return {
        "ready_and_waiting": ready,
        "unresolved_threads": threads,
        "unaddressed_overflow": overflow,
        "ci_state": ci,
        "branch_behind": behind,
        "branch_conflicting": conflicting,
    }


def _seed(mem_fs: dict[str, str], records: list[dict[str, object]]) -> None:
    path = str(_DIR / "task_history.jsonl")
    mem_fs[path] = "".join(json.dumps(r) + "\n" for r in records)


def _lap(
    pr: int, snapshot: dict[str, object] | None, *, head: str = "h0",
) -> dict[str, object]:
    rec: dict[str, object] = {
        "task_id": f"t-{pr}-{head}",
        "goal": f"Remediate PR #{pr}: fix the thing",
        "outcome": "partial",
        "pr_head_sha": head,
    }
    if snapshot is not None:
        rec["pr_readiness_snapshot"] = snapshot
    return rec


# --- pr_readiness_improved ---------------------------------------------------


def test_improved_on_ready_and_waiting() -> None:
    assert pr_readiness_improved(_snap(threads=2), _snap(ready=True)) is True


def test_improved_on_fewer_threads() -> None:
    assert pr_readiness_improved(_snap(threads=3), _snap(threads=1)) is True


def test_improved_on_fewer_overflow() -> None:
    assert pr_readiness_improved(_snap(overflow=2), _snap(overflow=0)) is True


def test_improved_on_ci_advancing_to_green() -> None:
    assert pr_readiness_improved(
        _snap(ci="FAILING"), _snap(ci="GREEN"),
    ) is True


def test_improved_on_conflict_resolved() -> None:
    assert pr_readiness_improved(
        _snap(conflicting=True), _snap(conflicting=False),
    ) is True


def test_improved_on_behind_resolved() -> None:
    assert pr_readiness_improved(
        _snap(behind=True), _snap(behind=False),
    ) is True


def test_not_improved_on_identical_snapshots() -> None:
    assert pr_readiness_improved(_snap(threads=2), _snap(threads=2)) is False


def test_not_improved_when_blocker_grows() -> None:
    assert pr_readiness_improved(_snap(threads=1), _snap(threads=2)) is False


def test_improved_defensive_on_missing_keys() -> None:
    # A malformed snapshot defaults to the no-blocker reading and never falsely
    # claims progress.
    assert pr_readiness_improved({}, {}) is False


# --- measure_no_progress_laps ------------------------------------------------


def test_no_cycles_returns_empty(mem_fs: dict[str, str]) -> None:
    _seed(mem_fs, [_lap(7, _snap(threads=1))])
    assert measure_no_progress_laps(_DIR, 0) == {}


def test_identical_laps_accumulate(mem_fs: dict[str, str]) -> None:
    _seed(mem_fs, [_lap(7, _snap(threads=1)) for _ in range(4)])
    assert measure_no_progress_laps(_DIR, 50) == {7: 4}


def test_clearing_a_blocker_each_lap_never_accumulates(
    mem_fs: dict[str, str],
) -> None:
    # threads 3 -> 2 -> 1 -> 0: every lap clears one, so the run never grows.
    _seed(
        mem_fs,
        [
            _lap(7, _snap(threads=3)),
            _lap(7, _snap(threads=2)),
            _lap(7, _snap(threads=1)),
            _lap(7, _snap(threads=0, ci="GREEN")),
        ],
    )
    assert measure_no_progress_laps(_DIR, 50) == {}


def test_ready_and_waiting_lap_resets_run(mem_fs: dict[str, str]) -> None:
    _seed(
        mem_fs,
        [
            _lap(7, _snap(threads=1)),
            _lap(7, _snap(threads=1)),
            _lap(7, _snap(ready=True)),
        ],
    )
    assert measure_no_progress_laps(_DIR, 50) == {}


def test_head_advance_alone_does_not_reset(mem_fs: dict[str, str]) -> None:
    # Three identical no-progress laps, the last on a fresh head (h1). ``run()``
    # self-pushes a commit per lap, so a new ``pr_head_sha`` proves nothing about
    # readiness — the run keeps accumulating across the head change (#2895).
    _seed(
        mem_fs,
        [
            _lap(7, _snap(threads=1), head="h0"),
            _lap(7, _snap(threads=1), head="h0"),
            _lap(7, _snap(threads=1), head="h1"),
        ],
    )
    assert measure_no_progress_laps(_DIR, 50) == {7: 3}


def test_head_advance_without_readiness_progress_accumulates(
    mem_fs: dict[str, str],
) -> None:
    # A self-pushed treadmill: a fresh head SHA every lap but an identical,
    # non-improving snapshot. The count must climb to the lap total, not
    # oscillate at 1 — otherwise the progress-aware budget could never fire on
    # exactly the SHA-advancing-but-unlanded treadmill it targets (#2895).
    _seed(
        mem_fs,
        [
            _lap(7, _snap(threads=1), head="h0"),
            _lap(7, _snap(threads=1), head="h1"),
            _lap(7, _snap(threads=1), head="h2"),
            _lap(7, _snap(threads=1), head="h3"),
        ],
    )
    assert measure_no_progress_laps(_DIR, 50) == {7: 4}


def test_readiness_progress_resets_across_head_advance(
    mem_fs: dict[str, str],
) -> None:
    # Head advances every lap *and* readiness improves (threads 3 -> 2 -> 1 -> 0):
    # it is the readiness progress, not the head movement, that resets — so the
    # healthy churn of a fast main never accumulates (acceptance criterion 2).
    _seed(
        mem_fs,
        [
            _lap(7, _snap(threads=3), head="h0"),
            _lap(7, _snap(threads=2), head="h1"),
            _lap(7, _snap(threads=1), head="h2"),
            _lap(7, _snap(threads=0, ci="GREEN"), head="h3"),
        ],
    )
    assert measure_no_progress_laps(_DIR, 50) == {}


def test_laps_without_snapshot_are_skipped(mem_fs: dict[str, str]) -> None:
    _seed(
        mem_fs,
        [
            _lap(7, _snap(threads=1)),
            _lap(7, None),  # legacy record — no snapshot
            _lap(7, _snap(threads=1)),
        ],
    )
    # The two snapshot-bearing laps are identical (no progress) → run of 2.
    assert measure_no_progress_laps(_DIR, 50) == {7: 2}


def test_multiple_prs_independent(mem_fs: dict[str, str]) -> None:
    _seed(
        mem_fs,
        [
            _lap(7, _snap(threads=1)),
            _lap(8, _snap(threads=2)),
            _lap(7, _snap(threads=1)),
            _lap(8, _snap(threads=1)),  # PR 8 improved -> resets
        ],
    )
    assert measure_no_progress_laps(_DIR, 50) == {7: 2}
