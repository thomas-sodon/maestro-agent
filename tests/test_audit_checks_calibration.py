"""Premise accuracy, narration conversion, outcome predictions and data
sufficiency (``maestro/audit_checks_calibration.py``); split out of
``tests/test_audit_checks.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

from maestro.audit_checks_calibration import (
    predict_task_outcome,
    record_prediction,
)
from tests.test_audit_checks import (
    FAKE_DIR,
    _prediction_backend,
)

# ---------------------------------------------------------------------------
# Narration→action conversion sensor (proposal 090)
# ---------------------------------------------------------------------------


def _always_merged(_pr: int) -> bool:
    return True


def _never_merged(_pr: int) -> bool:
    return False


def _never_landed(_sha: str) -> bool:
    return False


# ---------------------------------------------------------------------------
# Outcome prediction tracker: predict_task_outcome
# ---------------------------------------------------------------------------


def test_predict_task_outcome_success_threshold() -> None:
    """Rate ≥ 0.70 predicts success."""
    # 7/10 = 0.70 — exactly at threshold
    tasks: list[dict[str, object]] = [
        {"goal": "measure audit rate", "outcome": "success"}
        for _ in range(7)
    ] + [
        {"goal": "measure audit rate", "outcome": "failure"}
        for _ in range(3)
    ]
    assert predict_task_outcome(tasks, "measure something") == "success"


def test_predict_task_outcome_partial_threshold() -> None:
    """Rate ≥ 0.40 but < 0.70 predicts partial."""
    # 4/10 = 0.40 — exactly at partial threshold
    tasks: list[dict[str, object]] = [
        {"goal": "measure audit rate", "outcome": "success"}
        for _ in range(4)
    ] + [
        {"goal": "measure audit rate", "outcome": "failure"}
        for _ in range(6)
    ]
    assert predict_task_outcome(tasks, "measure something") == "partial"


def test_predict_task_outcome_failure_threshold() -> None:
    """Rate < 0.40 predicts failure."""
    # 3/10 = 0.30 — below partial threshold
    tasks: list[dict[str, object]] = [
        {"goal": "measure audit rate", "outcome": "success"}
        for _ in range(3)
    ] + [
        {"goal": "measure audit rate", "outcome": "failure"}
        for _ in range(7)
    ]
    assert predict_task_outcome(tasks, "measure something") == "failure"


def test_predict_task_outcome_boundary_069() -> None:
    """Rate 0.69 (just below success threshold) predicts partial."""
    # Construct ~0.69 rate: 69/100 is cleanest
    tasks: list[dict[str, object]] = [
        {"goal": "measure x", "outcome": "success"}
        for _ in range(69)
    ] + [
        {"goal": "measure x", "outcome": "failure"}
        for _ in range(31)
    ]
    assert predict_task_outcome(tasks, "measure y") == "partial"


def test_predict_task_outcome_boundary_039() -> None:
    """Rate 0.39 (just below partial threshold) predicts failure."""
    # 39/100 = 0.39
    tasks: list[dict[str, object]] = [
        {"goal": "measure x", "outcome": "success"}
        for _ in range(39)
    ] + [
        {"goal": "measure x", "outcome": "failure"}
        for _ in range(61)
    ]
    assert predict_task_outcome(tasks, "measure y") == "failure"


def test_predict_task_outcome_empty_history() -> None:
    """Empty task history falls back to partial."""
    assert predict_task_outcome([], "fix #123") == "partial"


def test_predict_task_outcome_no_matching_shape() -> None:
    """No tasks matching the goal's shape falls back to partial."""
    tasks: list[dict[str, object]] = [
        {"goal": "fix #123", "outcome": "success"},  # github_issue shape
    ]
    # "measure audit" is measurement shape — no match with github_issue
    assert predict_task_outcome(tasks, "measure audit rate") == "partial"


def test_predict_task_outcome_github_issue_shape() -> None:
    """GitHub issue shape uses only issue-shaped history."""
    tasks: list[dict[str, object]] = [
        {"goal": "fix #100", "outcome": "success"},
        {"goal": "fix #101", "outcome": "success"},
        {"goal": "fix #102", "outcome": "success"},
        {"goal": "fix #103", "outcome": "success"},
        {"goal": "fix #104", "outcome": "success"},
        {"goal": "fix #105", "outcome": "success"},
        {"goal": "fix #106", "outcome": "success"},
        # measurement tasks should not count
        {"goal": "measure something", "outcome": "failure"},
        {"goal": "measure audit", "outcome": "failure"},
        {"goal": "measure gate", "outcome": "failure"},
    ]
    assert predict_task_outcome(tasks, "fix #200") == "success"


def test_predict_task_outcome_branch_promotion_shape() -> None:
    """Branch promotion shape classification works."""
    tasks: list[dict[str, object]] = [
        {"goal": "branch promotion of task_123", "outcome": "failure"},
        {"goal": "branch promotion of task_456", "outcome": "failure"},
        {"goal": "branch promotion of task_789", "outcome": "failure"},
    ]
    assert predict_task_outcome(tasks, "branch promotion of task_abc") == "failure"


# ---------------------------------------------------------------------------
# Outcome prediction tracker: record_prediction
# ---------------------------------------------------------------------------


def test_record_prediction_single_write(
    mem_fs: dict[str, str],
) -> None:
    """Single prediction write creates valid JSONL."""

    d = Path("/fake/pred")
    record_prediction(_prediction_backend(d), "task_001", "success")
    path_str = str(d / "predictions.jsonl")
    assert path_str in mem_fs
    lines = mem_fs[path_str].strip().splitlines()
    assert len(lines) == 1
    record = json.loads(lines[0])
    assert record["task_id"] == "task_001"
    assert record["predicted_outcome"] == "success"
    assert "timestamp" in record


def test_record_prediction_multiple_writes(
    mem_fs: dict[str, str],
) -> None:
    """Multiple prediction writes append separate JSONL lines."""

    d = Path("/fake/pred")
    record_prediction(_prediction_backend(d), "task_001", "success")
    record_prediction(_prediction_backend(d), "task_002", "partial")
    record_prediction(_prediction_backend(d), "task_003", "failure")
    path_str = str(d / "predictions.jsonl")
    lines = mem_fs[path_str].strip().splitlines()
    assert len(lines) == 3
    records = [json.loads(line) for line in lines]
    assert records[0]["task_id"] == "task_001"
    assert records[1]["predicted_outcome"] == "partial"
    assert records[2]["predicted_outcome"] == "failure"


# ---------------------------------------------------------------------------
# Prediction backend — JSONL round-trip and JSONL↔SQLite parity (proposal 106)
# ---------------------------------------------------------------------------


def _prediction_corpus() -> list[dict[str, object]]:
    """One row of each of the three heterogeneous prediction shapes."""
    return [
        {
            "task_id": "t1",
            "predicted_outcome": "success",
            "timestamp": "2026-04-26T00:00:00+00:00",
        },
        {
            "source": "reflection",
            "prediction_id": "reflection-1",
            "prediction": "I will land PR #9",
            "loss_condition": "PR #9 stays open",
            "verdict": "unscored",
            "timestamp": "2026-04-26T00:01:00+00:00",
        },
        {
            "source": "reflection_verdict",
            "prediction_id": "reflection-1",
            "verdict": "correct",
            "timestamp": "2026-04-26T00:02:00+00:00",
        },
    ]


def test_jsonl_prediction_ledger_round_trip(mem_fs: dict[str, str]) -> None:
    """The JSONL adapter appends and reads back all three shapes verbatim."""
    backend = _prediction_backend(FAKE_DIR)
    corpus = _prediction_corpus()
    for row in corpus:
        backend.append(row)
    assert backend.read_all() == corpus
