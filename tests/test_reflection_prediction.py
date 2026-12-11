"""Tests for the prediction ledger readers that survive the reflection retirement.

Proposal 169 step 2 deleted the priced-reflection bet ledger; the task-outcome
prediction readers stay, and they skip any legacy ``reflection`` rows a prior
build left in ``predictions.jsonl``.
"""

from __future__ import annotations

import json
from pathlib import Path

from maestro.audit_checks_calibration import (
    PREDICTIONS_FILENAME,
    _read_prediction_rows,
)


def test_read_prediction_rows_skips_blank_malformed_and_nondict(
    mem_fs: dict[str, str],
) -> None:
    """Blank, non-JSON, and non-dict lines are skipped; dict rows kept."""
    d = Path("/fake/measure")
    path = d / PREDICTIONS_FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n")  # blank
        f.write("not valid json\n")  # malformed
        f.write("123\n")  # valid JSON but not a dict
        f.write(json.dumps({"source": "reflection", "ok": True}) + "\n")

    rows = _read_prediction_rows(path)
    assert len(rows) == 1
    assert rows[0]["ok"] is True


def test_read_prediction_rows_missing_file_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """A missing predictions file yields an empty list."""
    assert _read_prediction_rows(Path("/fake/missing") / PREDICTIONS_FILENAME) == []


