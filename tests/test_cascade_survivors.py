"""Live branches of sensors that outlived the self-directed generation cascade.

Proposal 169 step 4 (lane r3) deleted the task-generation prompt and with it
the tests that happened to exercise these surviving readers' fallback arms.
Most of these readers still have live callers (the progress-aware lap
budget, the ``PR-LAPS`` read surface, the false-success measure), so their
guard and fallback branches stay pinned here. ``JsonlPrProvenanceLedger.recent``
is the exception: it has no maestro/ caller since the readmission sensor died,
and is kept deliberately for a future read surface and migration parity.
"""

from __future__ import annotations

import json
from pathlib import Path

from maestro.audit_checks import measure_false_success_recurrence
from maestro.remediation_tracker import (
    format_pr_lap_summary,
    measure_no_progress_laps,
)

_DATA = Path("/fake/cascade-survivors")


def _history(mem_fs: dict[str, str], *rows: dict[str, object]) -> None:
    mem_fs[str(_DATA / "task_history.jsonl")] = "".join(
        json.dumps(row) + "\n" for row in rows
    )


def _lap(**fields: object) -> dict[str, object]:
    row: dict[str, object] = {
        "task_id": "t", "plan": [], "outcome": "partial", "result_summary": "",
        "errors": [], "duration_secs": 1.0,
        "timestamp": "2026-11-01T00:00:00+00:00",
    }
    row.update(fields)
    return row


def test_no_progress_laps_non_positive_window_is_empty(
    mem_fs: dict[str, str],
) -> None:
    assert measure_no_progress_laps(_DATA, 0) == {}


def test_no_progress_laps_falls_back_to_title_and_skips_unkeyed_rows(
    mem_fs: dict[str, str],
) -> None:
    stuck = {
        "ready_and_waiting": False, "unresolved_threads": 2,
        "unaddressed_overflow": 0, "ci_state": "GREEN",
        "branch_behind": False, "branch_conflicting": False,
    }
    _history(
        mem_fs,
        _lap(goal="", title="Remediate PR #5: fix", pr_readiness_snapshot=stuck),
        _lap(goal="", title=""),
        _lap(goal="Write docs", pr_readiness_snapshot=stuck),
        _lap(goal="Remediate PR #5: fix", pr_readiness_snapshot="not-a-dict"),
        _lap(goal="Remediate PR #5: fix", pr_readiness_snapshot=stuck),
    )
    assert measure_no_progress_laps(_DATA, 10) == {5: 2}


def test_no_progress_laps_resets_on_ready_and_waiting(
    mem_fs: dict[str, str],
) -> None:
    stuck = {
        "ready_and_waiting": False, "unresolved_threads": 2,
        "unaddressed_overflow": 0, "ci_state": "GREEN",
        "branch_behind": False, "branch_conflicting": False,
    }
    _history(
        mem_fs,
        _lap(goal="Remediate PR #9: fix", pr_readiness_snapshot=stuck),
        _lap(goal="Remediate PR #9: fix", pr_readiness_snapshot={"ready_and_waiting": True}),
    )
    assert measure_no_progress_laps(_DATA, 10) == {}


def test_pr_lap_summary_is_dark_when_off_or_below_half_budget() -> None:
    assert format_pr_lap_summary({7: 9}, set(), 0) == ""
    assert format_pr_lap_summary({7: 1}, set(), 6) == ""


def test_pr_lap_summary_names_pileups_and_standdowns() -> None:
    line = format_pr_lap_summary({7: 3, 8: 1}, {11}, 6)
    assert line.startswith("PR-LAPS: ")
    assert "#7 (3/6 laps)" in line
    assert "#8" not in line
    assert "#11 (0/6 laps) [stood-down]" in line


def test_false_success_recurrence_reads_title_when_goal_missing() -> None:
    history: list[dict[str, object]] = [
        {"title": "Remediate PR #4", "outcome": "success"},
        {"goal": "", "title": "Remediate PR #4", "outcome": "success"},
        {"goal": None},
        {"goal": "Unrelated work", "outcome": "success"},
        {"goal": "Remediate PR #4", "outcome": "failure"},
    ]
    assert measure_false_success_recurrence(history, 0) == {
        "count": 1, "by_pr": {4: 2},
    }


def test_pr_provenance_recent_tolerates_corrupt_rows(mem_fs: dict[str, str]) -> None:
    from maestro.remediation_tracker import JsonlPrProvenanceLedger

    ledger = JsonlPrProvenanceLedger(_DATA)
    assert ledger.recent(5) == []
    mem_fs[str(_DATA / "pending_pr_provenance.jsonl")] = (
        '{"pr_number": 3, "channel": "tend_route"}\n'
        "\n"
        "not json\n"
        "[1]\n"
        '{"pr_number": "x"}\n'
        '{"pr_number": true}\n'
        '{"pr_number": 0}\n'
        '{"pr_number": 4, "channel": 7}\n'
    )
    assert [(r.pr_number, r.channel) for r in ledger.recent(5)] == [
        (4, ""), (3, "tend_route"),
    ]


def test_pr_provenance_recent_fails_open_on_read_error(
    mem_fs: dict[str, str],
) -> None:
    from unittest.mock import patch

    from maestro.remediation_tracker import JsonlPrProvenanceLedger

    mem_fs[str(_DATA / "pending_pr_provenance.jsonl")] = '{"pr_number": 3}\n'
    with patch("builtins.open", side_effect=OSError("boom")):
        assert JsonlPrProvenanceLedger(_DATA).recent(5) == []


def test_sqlite_stand_down_recorded_timestamps() -> None:
    from maestro.remediation_tracker import StandDownRow
    from maestro.state_store import SqliteStandDownVerdictLedger, StateStore

    ledger = SqliteStandDownVerdictLedger(StateStore(":memory:"))
    ledger.append_verdict(
        StandDownRow(pr=5, head_sha="abc", recorded_at="2026-11-01T00:00:00+00:00"),
    )
    assert ledger.recorded_timestamps() == ["2026-11-01T00:00:00+00:00"]
