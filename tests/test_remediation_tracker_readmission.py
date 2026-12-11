"""Unlanded remediations, PR-lap summary, provenance and readmission sensors;
split out of ``tests/test_remediation_tracker.py``.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from maestro.remediation_tracker import (
    PR_ADMISSION_CHANNEL_TEND,
    JsonlPrProvenanceLedger,
    ProvenanceRecord,
    _read_recent_task_tail,
    load_all_provenance_records,
    log_pending_pr_provenance,
    measure_unlanded_remediations,
    pr_number_from_remediation_goal,
)
from maestro.state_store import (
    SqlitePrProvenanceLedger,
    StateStore,
)
from tests.test_remediation_tracker import (
    _seed_history,
)


def _merged_oracle(*merged_prs: int) -> Callable[[int], bool]:
    """Return a git-merge-truth stand-in: True only for *merged_prs*.

    Mirrors :func:`maestro.audit_checks_phantom._git_pr_merged_default` without the git
    subprocess, so tests assert the sensor's behaviour purely from the oracle's
    verdict (no ``version_archive.jsonl`` involved any more).
    """
    merged = frozenset(merged_prs)
    return lambda pr: pr in merged


# An oracle reporting that nothing is merged — every remediation stamp surfaces.
_NONE_MERGED: Callable[[int], bool] = _merged_oracle()


class TestMeasureUnlandedRemediations:
    """Ground-truth detection of remediations that never reached main."""

    def test_merged_in_git_not_archived_not_flagged(
        self, mem_fs: dict[str, str],
    ) -> None:
        # The exact false-flag class #2504 fixed: git-merge-truth shows PR #100
        # merged into main, yet no version_archive.jsonl exists at all. The
        # old version_archive-anchored sensor flagged this; the git-anchored
        # one must NOT, because git is the authority on what reached main.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #100: Improve foo", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_merged_oracle(100),
        )
        assert result == {}

    def test_genuinely_unmerged_surfaces(
        self, mem_fs: dict[str, str],
    ) -> None:
        # A remediation whose PR git shows is NOT merged still surfaces
        # UNLANDED-REMEDIATION — the sensor keeps its real signal.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {200: 1}

    def test_git_oracle_failure_propagates_loudly(
        self, mem_fs: dict[str, str],
    ) -> None:
        # When the oracle raises, the sensor must degrade loudly — propagate
        # the error rather than silently treating the PR as not-merged (which
        # would mass-flag every lineage and hide the broken sensor).
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])

        def _raising(_pr: int) -> bool:
            raise RuntimeError("git exploded")

        with pytest.raises(RuntimeError, match="git exploded"):
            measure_unlanded_remediations(
                data_dir, 50, is_pr_merged=_raising,
            )

    def test_default_oracle_is_git_pr_merged_default(
        self, mem_fs: dict[str, str],
    ) -> None:
        # With no injected predicate, the sensor lazy-imports and consults
        # ``audit_checks_phantom._git_pr_merged_default`` — the same git-merge-truth
        # oracle the PR-keyed audit rules use.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        with patch(
            "maestro.audit_checks_phantom._git_pr_merged_default",
            return_value=False,
        ) as oracle:
            result = measure_unlanded_remediations(data_dir, 50)
        assert result == {200: 1}
        oracle.assert_called_once_with(200)

    def test_oracle_cached_per_pr(
        self, mem_fs: dict[str, str],
    ) -> None:
        # Two stamps for the same PR query the oracle once (per-PR cache).
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "partial"},
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        calls: list[int] = []

        def _counting(pr: int) -> bool:
            calls.append(pr)
            return False

        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_counting,
        )
        assert result == {200: 2}
        assert calls == [200]

    def test_partial_outcome_counts_as_stamp(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "partial"},
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {200: 2}

    def test_injected_oracle_filters_per_pr_selectively(
        self, mem_fs: dict[str, str],
    ) -> None:
        # Merged and unmerged remediations coexist in the same window. The
        # injected oracle differentiates by PR number (#100 merged, #200 not),
        # so only the unmerged lineage surfaces — exercising both the
        # merged (continue) and unmerged (count) branches of the per-PR check
        # in a single scan, which the uniform-oracle cases above do not.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #100: Improve foo", "outcome": "success"},
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        assert measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=lambda n: n == 100,
        ) == {200: 1}

    def test_results_sorted_ascending_by_pr_number(
        self, mem_fs: dict[str, str],
    ) -> None:
        # PRs encountered out of order in history are returned sorted ascending
        # by PR number (the ``sorted(stamps.items())`` contract), so the
        # rendered UNLANDED-REMEDIATION line is deterministic regardless of the
        # order remediation tasks happened to run.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #300: Fix baz", "outcome": "success"},
            {"goal": "Remediate PR #150: Fix qux", "outcome": "partial"},
            {"goal": "Remediate PR #220: Fix quux", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=lambda n: False,
        )
        assert list(result.keys()) == [150, 220, 300]
        assert result == {150: 1, 220: 1, 300: 1}

    def test_unlanded_beyond_window_not_detected(
        self, mem_fs: dict[str, str],
    ) -> None:
        # The remediation exists but sits older than the n_cycles tail,
        # so the bounded scan never reaches it.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #300: Fix baz", "outcome": "success"},
            {"goal": "Refactor module A", "outcome": "success"},
            {"goal": "Refactor module B", "outcome": "success"},
        ])
        # Only the last 2 records are scanned; the remediation is the first.
        result = measure_unlanded_remediations(
            data_dir, 2, is_pr_merged=_NONE_MERGED,
        )
        assert result == {}

    def test_failed_remediation_not_counted(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "failed"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {}

    def test_non_remediation_tasks_ignored(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Investigate #200 throughput", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {}

    def test_non_positive_cycles_returns_empty(
        self, mem_fs: dict[str, str],
    ) -> None:
        # A non-positive window short-circuits before the oracle is consulted.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])

        def _never(_pr: int) -> bool:
            raise AssertionError("oracle must not be called")

        assert measure_unlanded_remediations(
            data_dir, 0, is_pr_merged=_never,
        ) == {}

    def test_missing_files_return_empty(
        self, mem_fs: dict[str, str],
    ) -> None:
        # No task_history.jsonl seeded at all.
        data_dir = Path("/fake/data")
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {}

    def test_corrupt_lines_skipped(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        mem_fs[str(data_dir / "task_history.jsonl")] = (
            "not json {\n"
            + json.dumps(
                {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
            )
            + "\n"
        )
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {200: 1}

    def test_blank_lines_skipped(self, mem_fs: dict[str, str]) -> None:
        data_dir = Path("/fake/data")
        mem_fs[str(data_dir / "task_history.jsonl")] = (
            "\n"
            + json.dumps(
                {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
            )
            + "\n\n"
        )
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {200: 1}

    def test_non_dict_records_skipped(self, mem_fs: dict[str, str]) -> None:
        # A valid-JSON but non-dict line is ignored, not crashed.
        data_dir = Path("/fake/data")
        mem_fs[str(data_dir / "task_history.jsonl")] = (
            "[1, 2, 3]\n"
            + json.dumps(
                {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
            )
            + "\n"
        )
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {200: 1}

    def test_title_fallback_when_goal_absent(
        self, mem_fs: dict[str, str],
    ) -> None:
        # A record carrying only ``title`` (no ``goal``) still classifies.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"title": "Remediate PR #205: Some fix", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {205: 1}

    def test_record_without_goal_or_title_skipped(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"outcome": "success"},
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {200: 1}

    def test_empty_title_still_flagged_when_unmerged(
        self, mem_fs: dict[str, str],
    ) -> None:
        # ``Remediate PR #210:`` with no title after the colon still matches
        # the goal shape; landing is now decided purely by git-merge-truth, so
        # an unmerged PR surfaces regardless of the (empty) title.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #210:", "outcome": "success"},
        ])
        result = measure_unlanded_remediations(
            data_dir, 50, is_pr_merged=_NONE_MERGED,
        )
        assert result == {210: 1}

    def test_oserror_on_read_returns_empty(
        self, mem_fs: dict[str, str],
    ) -> None:
        # The file exists (path.exists() is True) but open() raises: the
        # reader fails open to empty rather than crashing.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        with patch("builtins.open", side_effect=OSError("disk error")):
            result = measure_unlanded_remediations(
                data_dir, 50, is_pr_merged=_NONE_MERGED,
            )
        assert result == {}

    def test_read_recent_task_tail_non_positive_n(
        self, mem_fs: dict[str, str],
    ) -> None:
        # The standalone reader guards a non-positive window defensively even
        # though ``measure_unlanded_remediations`` already short-circuits.
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"goal": "Remediate PR #200: Fix bar", "outcome": "success"},
        ])
        assert _read_recent_task_tail(data_dir, 0) == []


# ──────────────────────────────────────────────────────────────────────
# Pending-PR admission provenance — readmission-channel sensor
# ──────────────────────────────────────────────────────────────────────


class TestPrNumberFromRemediationGoal:
    """The directive→PR-number recovery helper."""

    def test_extracts_pr_number(self) -> None:
        goal = "Remediate PR #2457: Fix the conflict resolver"
        assert pr_number_from_remediation_goal(goal) == 2457

    def test_empty_goal_returns_none(self) -> None:
        assert pr_number_from_remediation_goal("") is None

    def test_non_remediation_goal_returns_none(self) -> None:
        assert pr_number_from_remediation_goal("Investigate the loop") is None


class TestLogPendingPrProvenance:
    """The append-only writer for the admission provenance log."""

    def test_appends_one_record_per_call(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        log_pending_pr_provenance(data_dir, 100, PR_ADMISSION_CHANNEL_TEND)
        log_pending_pr_provenance(
            data_dir, 100, PR_ADMISSION_CHANNEL_TEND,
        )
        raw = mem_fs[str(data_dir / "pending_pr_provenance.jsonl")]
        lines = [json.loads(line) for line in raw.splitlines()]
        assert lines == [
            {"pr_number": 100, "channel": PR_ADMISSION_CHANNEL_TEND},
            {"pr_number": 100, "channel": PR_ADMISSION_CHANNEL_TEND},
        ]

    def test_non_positive_pr_number_is_ignored(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        log_pending_pr_provenance(data_dir, 0, PR_ADMISSION_CHANNEL_TEND)
        log_pending_pr_provenance(data_dir, -5, PR_ADMISSION_CHANNEL_TEND)
        assert str(data_dir / "pending_pr_provenance.jsonl") not in mem_fs


# ──────────────────────────────────────────────────────────────────────
# ProvenanceRecord backend seam — JSONL adapter, SQLite parity, seed source
# ──────────────────────────────────────────────────────────────────────


class TestJsonlPrProvenanceLedger:
    """The default flag-off backend wrapping the JSONL write/read core."""

    def test_record_appends_via_log_writer(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/jsonl")
        ledger = JsonlPrProvenanceLedger(data_dir)
        ledger.record(100, PR_ADMISSION_CHANNEL_TEND)
        ledger.record(200, PR_ADMISSION_CHANNEL_TEND)
        raw = mem_fs[str(data_dir / "pending_pr_provenance.jsonl")]
        lines = [json.loads(line) for line in raw.splitlines()]
        assert lines == [
            {"pr_number": 100, "channel": PR_ADMISSION_CHANNEL_TEND},
            {"pr_number": 200, "channel": PR_ADMISSION_CHANNEL_TEND},
        ]

    def test_record_drops_non_positive_pr_number(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/jsonl-guard")
        ledger = JsonlPrProvenanceLedger(data_dir)
        ledger.record(0, PR_ADMISSION_CHANNEL_TEND)
        ledger.record(-5, PR_ADMISSION_CHANNEL_TEND)
        # The shared JSONL writer's guard drops phantom admissions entirely.
        assert str(data_dir / "pending_pr_provenance.jsonl") not in mem_fs
        assert ledger.recent(10) == []

    def test_recent_is_newest_first_within_window(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/jsonl-window")
        ledger = JsonlPrProvenanceLedger(data_dir)
        for pr_number in (1, 2, 3):
            ledger.record(pr_number, PR_ADMISSION_CHANNEL_TEND)
        got = ledger.recent(2)
        assert got == [
            ProvenanceRecord(pr_number=3, channel=PR_ADMISSION_CHANNEL_TEND),
            ProvenanceRecord(pr_number=2, channel=PR_ADMISSION_CHANNEL_TEND),
        ]

    def test_recent_non_positive_returns_empty(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/jsonl-nonpos")
        ledger = JsonlPrProvenanceLedger(data_dir)
        ledger.record(1, PR_ADMISSION_CHANNEL_TEND)
        assert ledger.recent(0) == []
        assert ledger.recent(-1) == []

    def test_recent_absent_file_returns_empty(
        self, mem_fs: dict[str, str],
    ) -> None:
        ledger = JsonlPrProvenanceLedger(Path("/fake/jsonl-absent"))
        assert ledger.recent(10) == []


def test_load_all_provenance_records_is_oldest_first(
    mem_fs: dict[str, str],
) -> None:
    """The SQLite seed source returns records in append (oldest-first) order."""
    data_dir = Path("/fake/loadall")
    log_pending_pr_provenance(data_dir, 1, "a")
    log_pending_pr_provenance(data_dir, 2, "b")
    log_pending_pr_provenance(data_dir, 3, "c")
    assert load_all_provenance_records(data_dir) == [
        ProvenanceRecord(pr_number=1, channel="a"),
        ProvenanceRecord(pr_number=2, channel="b"),
        ProvenanceRecord(pr_number=3, channel="c"),
    ]


def test_load_all_provenance_records_absent_file_is_empty() -> None:
    assert load_all_provenance_records(Path("/fake/loadall-absent")) == []


def test_jsonl_and_sqlite_agree_on_recent_with_malformed_lines(
    mem_fs: dict[str, str],
) -> None:
    """A malformed JSONL line does not diverge the two backends' windows.

    Regression for the trailing-window parity gap (proposal 106 review): the
    JSONL ``recent(n)`` takes the last *n* **valid** records, not the last *n*
    raw lines, so a corrupted line inside the window never shrinks its result
    below the SQLite backend's "last n valid rows". Seeds a malformed line among
    the valid admissions, mirrors the valid rows into SQLite via the one-time
    seed source, and asserts both windows match — with the requested window
    reaching past the corrupted line rather than stopping short at it.
    """
    data_dir = Path("/fake/parity-malformed")
    path = str(data_dir / "pending_pr_provenance.jsonl")
    mem_fs[path] = "\n".join([
        json.dumps({"pr_number": 100, "channel": PR_ADMISSION_CHANNEL_TEND}),
        "not-json",  # corrupted line inside the requested window
        json.dumps({"pr_number": 200, "channel": PR_ADMISSION_CHANNEL_TEND}),
        json.dumps({"pr_number": 300, "channel": PR_ADMISSION_CHANNEL_TEND}),
    ]) + "\n"
    jsonl = JsonlPrProvenanceLedger(data_dir)
    # The SQLite adapter seeds from the same legacy JSONL, dropping the malformed
    # line via load_all_provenance_records.
    sqlite = SqlitePrProvenanceLedger(
        StateStore(":memory:"), legacy_jsonl_dir=data_dir,
    )
    # A window of 3 returns all three VALID records on both backends — the
    # malformed line neither counts toward nor caps the window at 2.
    expected = [
        ProvenanceRecord(pr_number=300, channel=PR_ADMISSION_CHANNEL_TEND),
        ProvenanceRecord(pr_number=200, channel=PR_ADMISSION_CHANNEL_TEND),
        ProvenanceRecord(pr_number=100, channel=PR_ADMISSION_CHANNEL_TEND),
    ]
    assert jsonl.recent(3) == expected
    assert jsonl.recent(3) == sqlite.recent(3)
