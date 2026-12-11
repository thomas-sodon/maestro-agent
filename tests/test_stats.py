"""Tests for maestro/stats.py — pure function health summary and noteworthy gate."""

from __future__ import annotations

from pathlib import Path

import pytest

from maestro.audit_checks import (
    classify_settled_relap,
    measure_relap_rate,
)
from maestro.diagnostics import DiagnosticSnapshot
from maestro.memory import (
    EvolutionPlan,
    EvolutionProposal,
    Memory,
    TaskRecord,
)
from maestro.stats import (
    _failure_streak,
    _outcome_trend,
    _success_rate,
    is_health_noteworthy,
    summarize_iteration_health,
)

_RELAP_DIR = Path("/fake/relap")


def _task(outcome: str = "success") -> TaskRecord:
    """Build a minimal TaskRecord stub with a given outcome."""
    return TaskRecord(
        task_id="t",
        goal="g",
        plan=[],
        outcome=outcome,  # type: ignore[arg-type]
        result_summary="",
        errors=[],
        duration_secs=1.0,
        timestamp="2026-01-01T00:00:00",
    )


def _snapshot(
    error_count: int = 0,
    cost_trend: str | None = None,
) -> DiagnosticSnapshot:
    return DiagnosticSnapshot(
        recent_error_count=error_count,
        has_quota_warning=False,
        has_rate_limit=False,
        consecutive_failures=0,
        summary="test",
        cost_trend=cost_trend,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# _success_rate
# ---------------------------------------------------------------------------


class TestSuccessRate:
    def test_empty_returns_one(self) -> None:
        assert _success_rate([]) == 1.0

    def test_all_success(self) -> None:
        assert _success_rate([_task("success")] * 5) == 1.0

    def test_all_failure(self) -> None:
        assert _success_rate([_task("failure")] * 4) == 0.0

    def test_mixed(self) -> None:
        tasks = [_task("success"), _task("failure"), _task("success"), _task("partial")]
        assert _success_rate(tasks) == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# _failure_streak
# ---------------------------------------------------------------------------


class TestFailureStreak:
    def test_empty(self) -> None:
        assert _failure_streak([]) == 0

    def test_no_failures(self) -> None:
        assert _failure_streak([_task("success")] * 3) == 0

    def test_all_failures(self) -> None:
        assert _failure_streak([_task("failure")] * 4) == 4

    def test_trailing_failures(self) -> None:
        tasks = [_task("success"), _task("failure"), _task("failure")]
        assert _failure_streak(tasks) == 2

    def test_success_breaks_streak(self) -> None:
        tasks = [_task("failure"), _task("success"), _task("failure")]
        assert _failure_streak(tasks) == 1

    def test_partial_counts_as_non_success(self) -> None:
        tasks = [_task("success"), _task("partial")]
        assert _failure_streak(tasks) == 1


# ---------------------------------------------------------------------------
# _outcome_trend
# ---------------------------------------------------------------------------


class TestOutcomeTrend:
    def test_too_few_tasks_returns_stable(self) -> None:
        assert _outcome_trend([_task()] * 3) == "stable"

    def test_stable_when_equal(self) -> None:
        tasks = [_task("success")] * 6
        assert _outcome_trend(tasks) == "stable"

    def test_improving(self) -> None:
        # Older half: all fail. Newer half: all succeed.
        tasks = [_task("failure")] * 3 + [_task("success")] * 3
        assert _outcome_trend(tasks) == "improving"

    def test_declining(self) -> None:
        # Older half: all succeed. Newer half: all fail.
        tasks = [_task("success")] * 3 + [_task("failure")] * 3
        assert _outcome_trend(tasks) == "declining"

    def test_small_delta_stays_stable(self) -> None:
        # 4 tasks: [success, failure, success, failure] -> 50% / 50%
        tasks = [_task("success"), _task("failure"), _task("success"), _task("failure")]
        assert _outcome_trend(tasks) == "stable"


# ---------------------------------------------------------------------------
# is_health_noteworthy
# ---------------------------------------------------------------------------


class TestIsHealthNoteworthy:
    def test_normal_health_not_noteworthy(self) -> None:
        tasks = [_task("success")] * 5
        assert is_health_noteworthy(tasks, _snapshot()) is False

    def test_low_success_rate_noteworthy(self) -> None:
        tasks = [_task("success"), _task("failure"), _task("failure")]
        assert is_health_noteworthy(tasks, _snapshot()) is True

    def test_low_success_rate_with_few_tasks_not_noteworthy(self) -> None:
        """Fewer than 3 tasks does not trigger the success-rate check."""
        tasks = [_task("failure"), _task("failure")]
        assert is_health_noteworthy(tasks, _snapshot()) is False

    def test_failure_streak_noteworthy(self) -> None:
        # 7 success + 3 failure = 70% success rate (not < 70%), but streak == 3
        tasks = [_task("success")] * 7 + [_task("failure")] * 3
        assert is_health_noteworthy(tasks, _snapshot()) is True

    def test_high_error_count_noteworthy(self) -> None:
        assert is_health_noteworthy([], _snapshot(error_count=5)) is True

    def test_moderate_error_count_not_noteworthy(self) -> None:
        assert is_health_noteworthy([], _snapshot(error_count=4)) is False

    def test_cost_spiking_noteworthy(self) -> None:
        assert is_health_noteworthy([], _snapshot(cost_trend="spiking")) is True

    def test_cost_rising_not_noteworthy(self) -> None:
        assert is_health_noteworthy([], _snapshot(cost_trend="rising")) is False

    def test_cost_flat_not_noteworthy(self) -> None:
        tasks = [_task("success")] * 5
        assert is_health_noteworthy(tasks, _snapshot(cost_trend="flat")) is False

    def test_empty_tasks_and_clean_snapshot(self) -> None:
        assert is_health_noteworthy([], _snapshot()) is False


# ---------------------------------------------------------------------------
# summarize_iteration_health
# ---------------------------------------------------------------------------


class TestSummarizeIterationHealth:
    def test_all_success(self) -> None:
        tasks = [_task("success")] * 5
        result = summarize_iteration_health(tasks, _snapshot())
        assert "success_rate=100%" in result
        assert "failure_streak=0" in result
        assert "outcome_trend=stable" in result
        assert "errors=0" in result
        assert "cost_trend=unknown" in result

    def test_mixed_outcomes(self) -> None:
        tasks = [_task("failure")] * 3 + [_task("success")] * 3
        result = summarize_iteration_health(tasks, _snapshot(error_count=7))
        assert "success_rate=50%" in result
        assert "failure_streak=0" in result
        assert "outcome_trend=improving" in result
        assert "errors=7" in result

    def test_empty_tasks(self) -> None:
        result = summarize_iteration_health([], _snapshot())
        assert "success_rate=100%" in result
        assert "failure_streak=0" in result

    def test_cost_trend_shown(self) -> None:
        tasks = [_task("success")] * 5
        result = summarize_iteration_health(tasks, _snapshot(cost_trend="spiking"))
        assert "cost_trend=spiking" in result

    def test_pipe_delimited_format(self) -> None:
        result = summarize_iteration_health([_task()], _snapshot())
        # Verify the pipe-delimited structure
        parts = [p.strip() for p in result.split("|")]
        assert len(parts) == 5
        assert parts[0].startswith("success_rate=")
        assert parts[1].startswith("failure_streak=")
        assert parts[2].startswith("outcome_trend=")
        assert parts[3].startswith("errors=")
        assert parts[4].startswith("cost_trend=")

    def test_no_op_rate_condition_appended(self) -> None:
        """High no-op task rate surfaces as an extra line appended after the pipe-delimited summary."""
        no_op = TaskRecord(
            task_id="t",
            goal="g",
            plan=[],
            outcome="success",  # type: ignore[arg-type]
            result_summary="No changes needed.",
            errors=[],
            duration_secs=1.0,
            timestamp="2026-01-01T00:00:00",
        )
        meaningful = TaskRecord(
            task_id="t",
            goal="g",
            plan=[],
            outcome="success",  # type: ignore[arg-type]
            result_summary="Shipped the feature.",
            errors=[],
            duration_secs=1.0,
            timestamp="2026-01-01T00:00:00",
        )
        tasks = [meaningful] * 6 + [no_op] * 4
        result = summarize_iteration_health(tasks, _snapshot())
        assert "No-op task rate" in result
        assert "4/10" in result
        # Condition is appended on its own line below the pipe summary.
        first_line, _, condition_line = result.partition("\n")
        assert first_line.startswith("success_rate=")
        assert "No-op task rate" in condition_line


# ---------------------------------------------------------------------------
# Settled-relap sub-classification — distinguish re-verifying a decided verdict
# from a genuine no-op at a live fork.
# ---------------------------------------------------------------------------


def _relap_task(
    result_summary: str,
    outcome: str = "success",
) -> dict[str, object]:
    """Build a synthetic task dict for settled-relap classification tests."""
    return {"outcome": outcome, "result_summary": result_summary}


def _relap_record(
    task_id: str,
    result_summary: str,
    outcome: str = "success",
) -> TaskRecord:
    """Build a TaskRecord for measure_relap_rate (disk-reading) tests."""
    return TaskRecord(
        task_id=task_id,
        goal="g",
        plan=[],
        outcome=outcome,  # type: ignore[arg-type]
        result_summary=result_summary,
        errors=[],
        duration_secs=1.0,
        timestamp="2026-01-01T00:00:00",
    )


class TestClassifySettledRelap:
    """A no-op re-verifying a decided verdict is settled-relap, not live-fork."""

    def test_merged_pr_reconfirmation_is_settled_relap(self) -> None:
        task = _relap_task(
            "No remediation needed — PR #2564 already merged into main.",
        )
        assert classify_settled_relap(task) == "settled_relap"

    def test_already_resolved_thread_is_settled_relap(self) -> None:
        task = _relap_task("Already resolved upstream; nothing to do.")
        assert classify_settled_relap(task) == "settled_relap"

    def test_handed_off_lineage_is_settled_relap(self) -> None:
        task = _relap_task(
            "No code changes — lineage already handed off to Thomas.",
        )
        assert classify_settled_relap(task) == "settled_relap"

    def test_live_fork_genuine_noop_is_not_settled_relap(self) -> None:
        task = _relap_task(
            "Confirmed existing state: gates green, awaiting tend push.",
        )
        assert classify_settled_relap(task) == "live_fork"

    def test_non_noop_task_returns_none(self) -> None:
        task = _relap_task("Shipped the new audit gate and tests.")
        assert classify_settled_relap(task) is None

    def test_missing_result_summary_returns_none(self) -> None:
        assert classify_settled_relap({"outcome": "success"}) is None


class TestMeasureRelapRate:
    """measure_relap_rate returns the settled-relap fraction over no-ops."""

    def test_fraction_over_fixture_records(
        self,
        mem_fs: dict[str, str],
    ) -> None:
        mem = Memory(_RELAP_DIR)
        # 3 no-ops: 2 settled-relap, 1 live-fork → relap_rate == 2/3.
        mem.record_task(
            _relap_record("t0", "No remediation needed — PR already merged."),
        )
        mem.record_task(_relap_record("t1", "Already resolved upstream."))
        mem.record_task(
            _relap_record("t2", "Confirmed existing state, awaiting tend push."),
        )
        # A meaningful task is not a no-op and is excluded from the denominator.
        mem.record_task(_relap_record("t3", "Shipped a new feature."))
        # A failed no-op is excluded by the success-outcome filter.
        mem.record_task(
            _relap_record(
                "t4", "No remediation needed — PR merged.", outcome="failure",
            ),
        )

        result = measure_relap_rate(_RELAP_DIR)
        assert result["total_noop"] == 3
        assert result["settled_relap"] == 2
        assert result["live_fork"] == 1
        assert result["relap_rate"] == pytest.approx(2 / 3)

    def test_empty_history_zero_rate(
        self,
        mem_fs: dict[str, str],
    ) -> None:
        result = measure_relap_rate(_RELAP_DIR)
        assert result["total_noop"] == 0
        assert result["relap_rate"] == pytest.approx(0.0)


def _proposal(
    proposal_id: str = "prop-1",
    status: str = "rolling_out",
    title: str = "Split the big refactor",
) -> EvolutionProposal:
    return EvolutionProposal(
        proposal_id=proposal_id,
        title=title,
        goal="Land the refactor across ordered slices.",
        status=status,  # type: ignore[arg-type]
        created_at="2026-08-24T00:00:00Z",
    )


def _slice(
    plan_id: str, phase_index: int, status: str = "pending_review",
) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id,
        title=f"Slice {phase_index}",
        category="capability",
        rationale="reason",
        proposed_changes=[],
        files_affected=[],
        expected_impact="",
        status=status,  # type: ignore[arg-type]
        parent_plan_id="prop-1",
        phase_index=phase_index,
        created_at="2026-08-24T00:00:00Z",
    )


