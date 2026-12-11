"""Task-shape, module-family, no-op, investigation and integration classifiers
plus their directive gates; split out of ``tests/test_audit_checks.py``.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest

from maestro import audit_checks
from maestro.audit_checks import (
    _MODULE_FAMILIES,
    _NO_OP_MARKERS,
    _NOOP_TASK_PATTERNS,
    classify_module_family,
    classify_noop_task,
    compute_no_op_rate,
    is_no_op_task,
    measure_noop_rate,
)
from maestro.memory import (
    TaskRecord,
)
from tests.test_audit_checks import (
    _task,
)

# ---------------------------------------------------------------------------
# classify_task_shape — task-shape diversity mirror
# ---------------------------------------------------------------------------


def test_classify_task_shape_github_issue_hash() -> None:
    """Goal mentioning ``#NNN`` classifies as ``github_issue``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Read open GitHub issues and fix #1566") == "github_issue"


def test_classify_task_shape_github_issue_keywords() -> None:
    """Goal mentioning ``oldest issue`` classifies as ``github_issue``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Read open GitHub issues and pick the oldest issue") == "github_issue"


def test_classify_task_shape_branch_promotion() -> None:
    """Goal mentioning branch promotion classifies as ``branch_promotion``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Promote the task branch for source_task_id t42") == "branch_promotion"


def test_classify_task_shape_module_extension() -> None:
    """Goal mentioning extending a module classifies as ``module_extension``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Extending the executor module with retry logic") == "module_extension"


def test_classify_task_shape_measurement() -> None:
    """Goal mentioning audit/measure/count classifies as ``measurement``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Audit the recent task history for cost patterns") == "measurement"
    assert classify_task_shape("Measure coverage of the SDK module") == "measurement"
    assert classify_task_shape("Count the number of silenced exceptions") == "measurement"
    # Constrained list/report phrasings that still express measurement intent.
    assert classify_task_shape("Listing the open questions") == "measurement"
    assert classify_task_shape("List all the silenced exceptions") == "measurement"
    assert classify_task_shape("Report on cost patterns") == "measurement"
    assert classify_task_shape("Reporting coverage of the SDK module") == "measurement"


def test_classify_task_shape_list_noun_not_measurement() -> None:
    """Bare ``list``/``report`` nouns are construction/maintenance, not measurement.

    Regression for #1900: the over-broad ``\\blist\\b`` / ``\\breport\\b``
    alternatives used to drag construction and bug-report goals into the
    ``measurement`` bucket. The invariant is that none of these are
    ``measurement``. With the construction bucket added (#2348), genuine
    building verbs (``Build``/``Add a|the|new``) now route to ``construction``
    rather than the ``other`` residual; non-building maintenance phrasings
    stay ``other``. Either way they never reach ``measurement``.
    """
    from maestro.audit_checks import classify_task_shape

    # #1900 core guard: bare list/report nouns are never ``measurement``.
    for goal in (
        "Build a list of features",
        "Update the publishable_files list",
        "Add the new module to the list of subsystems",
        "Report a bug in the executor",
    ):
        assert classify_task_shape(goal) != "measurement"

    # Building verbs now claim the construction bucket (#2348)…
    assert classify_task_shape("Build a list of features") == "construction"
    assert classify_task_shape("Add the new module to the list of subsystems") == "construction"
    # …while non-building maintenance phrasings stay in the ``other`` residual.
    assert classify_task_shape("Update the publishable_files list") == "other"
    assert classify_task_shape("Report a bug in the executor") == "other"


def test_classify_task_shape_other_fallback() -> None:
    """Goal without any shape markers classifies as ``other``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Write a poem about recursion") == "other"


def test_classify_task_shape_empty_goal() -> None:
    """Empty goal classifies as ``other``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("") == "other"


# -- Expanded shapes (remediation, external_request, investigation, construction)


def test_classify_shape_remediation() -> None:
    """PR-remediation goals classify as ``remediation``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Remediate PR #2321 quality gate failures") == "remediation"
    assert classify_task_shape("Fix PR #1234 ruff lint errors") == "remediation"
    assert classify_task_shape("Fix the PR after self-review findings") == "remediation"


def test_classify_shape_external_request() -> None:
    """Question-shaped goals classify as ``external_request``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("What is the average length of time between deployments?") == "external_request"
    assert classify_task_shape("How does the executor handle retries?") == "external_request"
    assert classify_task_shape("Should we add a rate-limit gate?") == "external_request"


def test_classify_shape_investigation() -> None:
    """Read-only / analysis goals classify as ``investigation``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Read task_history.jsonl and identify failure patterns") == "investigation"
    assert classify_task_shape("Compute prediction accuracy over last 20 tasks") == "investigation"
    assert classify_task_shape("Investigate why the last 3 tasks failed") == "investigation"
    assert classify_task_shape("Check whether the stale-entry rule fires correctly") == "investigation"


def test_classify_shape_construction() -> None:
    """Building / creation goals classify as ``construction``."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Build a cost-outcome gate for task generation") == "construction"
    assert classify_task_shape("Add a CLI subcommand for gate activation history") == "construction"
    assert classify_task_shape("Create a helper function for BM25 scoring") == "construction"
    assert classify_task_shape("Implement retry logic in the SDK backend") == "construction"


def test_classify_shape_construction_over_investigation() -> None:
    """When both construction and investigation verbs co-occur, construction wins."""
    from maestro.audit_checks import classify_task_shape

    assert classify_task_shape("Read the codebase and implement a new gate") == "construction"
    assert classify_task_shape("Check the design then build a retry mechanism") == "construction"


def test_classify_shape_expanded_no_regression() -> None:
    """All 5 original shapes still classify correctly with their original test inputs."""
    from maestro.audit_checks import classify_task_shape

    # github_issue
    assert classify_task_shape("Read open GitHub issues and fix #1566") == "github_issue"
    assert classify_task_shape("Read open GitHub issues and pick the oldest issue") == "github_issue"
    # branch_promotion
    assert classify_task_shape("Promote the task branch for source_task_id t42") == "branch_promotion"
    # module_extension
    assert classify_task_shape("Extending the executor module with retry logic") == "module_extension"
    # measurement
    assert classify_task_shape("Audit the recent task history for cost patterns") == "measurement"
    assert classify_task_shape("Measure coverage of the SDK module") == "measurement"
    assert classify_task_shape("Count the number of silenced exceptions") == "measurement"
    # other
    assert classify_task_shape("Write a poem about recursion") == "other"
    assert classify_task_shape("") == "other"


# ──────────────────────────────────────────────────────────────────────
# is_branch_merged_into_main — subprocess-based merge check
# ──────────────────────────────────────────────────────────────────────


def test_is_branch_merged_into_main_merged() -> None:
    """Branch whose HEAD is ancestor of origin/main → True."""
    from maestro.audit_checks import is_branch_merged_into_main

    with patch("maestro.audit_checks.subprocess.run") as mock_run:
        mock_run.return_value = None  # check=True, no exception → exit 0
        assert is_branch_merged_into_main("maestro/task/t1") is True
        mock_run.assert_called_once_with(
            ["git", "merge-base", "--is-ancestor", "maestro/task/t1", "origin/main"],
            check=True,
            capture_output=True,
            timeout=10,
        )


def test_is_branch_merged_into_main_not_merged() -> None:
    """Branch not merged → CalledProcessError → False."""
    import subprocess as sp

    from maestro.audit_checks import is_branch_merged_into_main

    with patch("maestro.audit_checks.subprocess.run") as mock_run:
        mock_run.side_effect = sp.CalledProcessError(1, "git")
        assert is_branch_merged_into_main("maestro/task/t2") is False


def test_is_branch_merged_into_main_subprocess_error() -> None:
    """Arbitrary subprocess error → False (branch retained)."""
    from maestro.audit_checks import is_branch_merged_into_main

    with patch("maestro.audit_checks.subprocess.run") as mock_run:
        mock_run.side_effect = OSError("git not found")
        assert is_branch_merged_into_main("maestro/task/t3") is False


def test_is_branch_merged_into_main_timeout_warns(caplog: pytest.LogCaptureFixture) -> None:
    """TimeoutExpired must log at WARNING so operators can diagnose the issue."""
    import logging
    import subprocess as sp

    from maestro.audit_checks import is_branch_merged_into_main

    with patch("maestro.audit_checks.subprocess.run") as mock_run:
        mock_run.side_effect = sp.TimeoutExpired(["git", "merge-base"], 10)
        with caplog.at_level(logging.WARNING, logger="maestro.audit_checks"):
            result = is_branch_merged_into_main("some-feature-branch")

    assert result is False
    warning_records = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert warning_records, (
        "TimeoutExpired must be logged at WARNING; currently silently absorbed at DEBUG"
    )


def test_is_branch_merged_into_main_empty_branch() -> None:
    """Empty branch name → False without subprocess call."""
    from maestro.audit_checks import is_branch_merged_into_main

    with patch("maestro.audit_checks.subprocess.run") as mock_run:
        assert is_branch_merged_into_main("") is False
        mock_run.assert_not_called()


# ---------------------------------------------------------------------------
# classify_module_family
# ---------------------------------------------------------------------------


class TestClassifyModuleFamily:
    """Tests for :func:`classify_module_family`."""

    # --- Phase 1: file-path extraction ---

    def test_single_module_path(self) -> None:
        task: dict[str, object] = {
            "goal": "Fix a bug in maestro/consciousness.py",
        }
        assert classify_module_family(task) == "consciousness"

    def test_package_path(self) -> None:
        task: dict[str, object] = {
            "goal": "Update maestro/dashboard/routes.py for auth",
        }
        assert classify_module_family(task) == "dashboard"

    def test_test_file_path(self) -> None:
        task: dict[str, object] = {
            "goal": "Add tests in tests/test_sdk.py",
        }
        assert classify_module_family(task) == "sdk"

    def test_most_frequent_module_wins(self) -> None:
        task: dict[str, object] = {
            "goal": (
                "Refactor maestro/sdk.py and maestro/executor.py "
                "and maestro/sdk.py again"
            ),
        }
        assert classify_module_family(task) == "sdk"

    def test_paths_in_plan_steps(self) -> None:
        task: dict[str, object] = {
            "goal": "Improve logging",
            "plan": [
                {"description": "Edit maestro/journal.py", "result": "done"},
            ],
        }
        assert classify_module_family(task) == "journal"

    def test_paths_in_errors(self) -> None:
        task: dict[str, object] = {
            "goal": "Fix test failure",
            "errors": ["ImportError in maestro/memory.py line 42"],
        }
        assert classify_module_family(task) == "memory"

    def test_paths_in_result_summary(self) -> None:
        task: dict[str, object] = {
            "goal": "Refactor code",
            "result_summary": "Modified maestro/planner.py successfully",
        }
        assert classify_module_family(task) == "planner"

    def test_paths_in_key_findings(self) -> None:
        task: dict[str, object] = {
            "goal": "Investigate issue",
            "key_findings": "Root cause in maestro/evolution.py",
        }
        assert classify_module_family(task) == "evolution"

    def test_paths_in_branch(self) -> None:
        """Branch names rarely contain paths, but the field is checked."""
        task: dict[str, object] = {
            "goal": "Work on feature",
            "branch": "fix/maestro/dreaming.py-cleanup",
        }
        assert classify_module_family(task) == "dreaming"

    def test_unknown_path_ignored(self) -> None:
        """A path component not in _MODULE_FAMILIES is not matched."""
        task: dict[str, object] = {
            "goal": "Edit maestro/nonexistent_module.py",
        }
        # Should fall through to other phases or return "other".
        result = classify_module_family(task)
        assert result == "other"

    # --- Phase 2: keyword aliases ---

    def test_keyword_alias_telegram(self) -> None:
        task: dict[str, object] = {
            "goal": "Fix telegram notification delivery",
        }
        assert classify_module_family(task) == "telegram_tools"

    def test_keyword_alias_self_model(self) -> None:
        task: dict[str, object] = {
            "goal": "Update the self-model with new capabilities",
        }
        assert classify_module_family(task) == "consciousness"

    def test_keyword_alias_dream(self) -> None:
        task: dict[str, object] = {
            "goal": "Improve dream cycle compression",
        }
        assert classify_module_family(task) == "dreaming"

    def test_keyword_alias_evolve(self) -> None:
        task: dict[str, object] = {
            "goal": "Make the agent evolve more carefully",
        }
        assert classify_module_family(task) == "evolution"

    def test_keyword_alias_budget(self) -> None:
        task: dict[str, object] = {
            "goal": "Tune the budget throttle thresholds",
        }
        assert classify_module_family(task) == "cost_tracking"

    # --- Phase 3: bare module-name match ---

    def test_bare_module_name(self) -> None:
        task: dict[str, object] = {
            "goal": "The executor is too slow",
        }
        assert classify_module_family(task) == "executor"

    def test_bare_module_name_dashboard(self) -> None:
        task: dict[str, object] = {
            "goal": "The dashboard needs a new status panel",
        }
        assert classify_module_family(task) == "dashboard"

    def test_bare_module_name_tie_is_deterministic(self) -> None:
        # "journal" and "memory" both match once as bare names; no file
        # paths and no keyword aliases fire, so phase 3 decides the tie.
        # With sorted(_MODULE_FAMILIES) the alphabetically-first family
        # ("journal" < "memory") wins on every process; pre-fix the winner
        # depended on hash-randomized frozenset iteration order.
        task: dict[str, object] = {
            "goal": "Compare the journal and memory subsystems",
        }
        assert classify_module_family(task) == "journal"

    # --- Phase 4: fallback to "other" ---

    def test_empty_task(self) -> None:
        assert classify_module_family({}) == "other"

    def test_empty_goal(self) -> None:
        task: dict[str, object] = {"goal": ""}
        assert classify_module_family(task) == "other"

    def test_unclassifiable_goal(self) -> None:
        task: dict[str, object] = {
            "goal": "Think about what to do next",
        }
        assert classify_module_family(task) == "other"

    def test_whitespace_only_goal(self) -> None:
        task: dict[str, object] = {"goal": "   \n  "}
        assert classify_module_family(task) == "other"

    # --- Edge cases ---

    def test_non_string_fields_ignored(self) -> None:
        task: dict[str, object] = {
            "goal": 12345,
            "result_summary": None,
            "plan": "not a list",
        }
        assert classify_module_family(task) == "other"

    def test_plan_step_not_dict_ignored(self) -> None:
        task: dict[str, object] = {
            "goal": "Do something",
            "plan": ["just a string", 42],
        }
        assert classify_module_family(task) == "other"

    def test_multiple_fields_combine(self) -> None:
        """File-path signals from different fields are combined."""
        task: dict[str, object] = {
            "goal": "Fix bug",
            "result_summary": "Edited maestro/sdk.py",
            "errors": ["Also touched maestro/sdk.py"],
        }
        assert classify_module_family(task) == "sdk"

    def test_test_and_source_paths_combine(self) -> None:
        """Test file paths and source file paths contribute together."""
        task: dict[str, object] = {
            "goal": (
                "Modified tests/test_memory.py and maestro/memory.py"
            ),
        }
        assert classify_module_family(task) == "memory"

    def test_test_path_regex_captures_sub_feature_test_files(self) -> None:
        """Sub-feature test files (``test_<family>_<suffix>.py``) resolve.

        ``test_memory_archive.py`` should classify as ``memory`` via the
        longest-prefix match against ``_MODULE_FAMILIES`` — previously
        the regex captured the whole stem ``memory_archive`` which was
        not a known family, so the test reference contributed nothing.
        """
        task: dict[str, object] = {
            "goal": "Add coverage to tests/test_memory_archive.py",
            "result_summary": (
                "Updated tests in tests/test_memory_archive.py"
            ),
            "key_findings": "",
            "branch": "",
        }
        assert classify_module_family(task) == "memory"

    def test_test_path_regex_longest_prefix_wins(self) -> None:
        """``test_cost_tracking_smoke.py`` resolves to ``cost_tracking``.

        The two-token family must beat shorter prefixes — longest-known
        prefix wins.
        """
        task: dict[str, object] = {
            "goal": (
                "Add tests/test_cost_tracking_smoke.py coverage"
            ),
        }
        assert classify_module_family(task) == "cost_tracking"

    def test_module_families_is_frozen(self) -> None:
        """Sanity: the known families set is immutable."""
        assert isinstance(_MODULE_FAMILIES, frozenset)

    def test_all_known_families_classify_from_path(self) -> None:
        """Every known family can be classified from a maestro/ path."""
        for family in _MODULE_FAMILIES:
            # Subdirectories use the package path form.
            if family in ("dashboard", "notifications", "prompts"):
                path = f"maestro/{family}/foo.py"
            else:
                path = f"maestro/{family}.py"
            task: dict[str, object] = {"goal": f"Edit {path}"}
            assert classify_module_family(task) == family, (
                f"Failed for family={family!r} with path={path!r}"
            )


def test_concrete_shapes_derived_from_taskshape_literal() -> None:
    """``_CONCRETE_SHAPES`` must stay in lockstep with the ``TaskShape`` Literal.

    Regression guard for the duplicated-vocabulary trap: if anyone reverts to
    a hardcoded concrete-shape list that drifts from the Literal, this fails.
    The expected set is re-derived independently here from
    ``typing.get_args(TaskShape)`` minus the residual ``"other"`` bucket.
    """
    from typing import get_args

    from maestro.audit_checks import _CONCRETE_SHAPES, TaskShape

    expected = {s for s in get_args(TaskShape) if s != "other"}
    assert set(_CONCRETE_SHAPES) == expected
    # The residual catch-all must never appear among the concrete shapes.
    assert "other" not in _CONCRETE_SHAPES


# ---------------------------------------------------------------------------
# No-op task classification: is_no_op_task + compute_no_op_rate
# ---------------------------------------------------------------------------


class TestIsNoOpTaskMatchesKnownMarkers:
    """Each marker in _NO_OP_MARKERS individually triggers is_no_op_task."""

    @pytest.mark.parametrize("marker", _NO_OP_MARKERS)
    def test_each_marker_matches(self, marker: str) -> None:
        assert is_no_op_task(f"Task result: {marker} for this item")

    @pytest.mark.parametrize("marker", _NO_OP_MARKERS)
    def test_case_insensitive(self, marker: str) -> None:
        assert is_no_op_task(marker.upper())

    def test_marker_count_minimum(self) -> None:
        """Plan requires ≥5 markers."""
        assert len(_NO_OP_MARKERS) >= 5


class TestIsNoOpTaskRejectsMeaningfulSummaries:
    """Meaningful task summaries must not be classified as no-op."""

    def test_rejects_code_change(self) -> None:
        assert not is_no_op_task(
            "Added compute_no_op_rate function to audit_checks.py "
            "and updated health_check.py integration."
        )

    def test_rejects_bug_fix(self) -> None:
        assert not is_no_op_task(
            "Fixed race condition in session attachment by adding "
            "a mutex guard around the shared state."
        )

    def test_rejects_refactoring(self) -> None:
        assert not is_no_op_task(
            "Refactored the executor loop detection to use "
            "fingerprint-based deduplication instead of string matching."
        )


class TestIsNoOpTaskHandlesNoneAndEmpty:
    """Edge cases: None and empty string."""

    def test_none_returns_false(self) -> None:
        assert not is_no_op_task(None)

    def test_empty_returns_false(self) -> None:
        assert not is_no_op_task("")

    def test_whitespace_only_returns_false(self) -> None:
        assert not is_no_op_task("   ")


class TestComputeNoOpRateMixedWindow:
    """Mixed task windows yield correct no-op fractions."""

    def test_mixed_window(self) -> None:
        tasks = [
            _task("t1", outcome="success", goal="do stuff"),
            _task("t2", outcome="success", goal="check things"),
            _task("t3", outcome="success", goal="fix bug"),
            _task("t4", outcome="success", goal="verify"),
        ]
        # Replace with tasks that have result_summary set
        tasks[0] = TaskRecord(
            task_id="t1", goal="do stuff", plan=[], outcome="success",
            result_summary="No changes needed — already correct.",
            errors=[], duration_secs=1.0, timestamp="2026-01-01T00:00:00",
        )
        tasks[1] = TaskRecord(
            task_id="t2", goal="check things", plan=[], outcome="success",
            result_summary="Shipped the new health condition.",
            errors=[], duration_secs=1.0, timestamp="2026-01-01T00:00:00",
        )
        tasks[2] = TaskRecord(
            task_id="t3", goal="fix bug", plan=[], outcome="success",
            result_summary="Was a no-op; config already set.",
            errors=[], duration_secs=1.0, timestamp="2026-01-01T00:00:00",
        )
        tasks[3] = TaskRecord(
            task_id="t4", goal="verify", plan=[], outcome="success",
            result_summary="Implemented the new gate and added tests.",
            errors=[], duration_secs=1.0, timestamp="2026-01-01T00:00:00",
        )
        rate = compute_no_op_rate(tasks, window=4)
        assert rate == pytest.approx(0.5)  # 2 of 4

    def test_window_truncation(self) -> None:
        """Only the last `window` tasks are considered."""
        meaningful = TaskRecord(
            task_id="t0", goal="meaningful", plan=[], outcome="success",
            result_summary="Shipped a real feature.",
            errors=[], duration_secs=1.0, timestamp="2026-01-01T00:00:00",
        )
        no_op = TaskRecord(
            task_id="t1", goal="check", plan=[], outcome="success",
            result_summary="No changes needed.",
            errors=[], duration_secs=1.0, timestamp="2026-01-01T00:00:00",
        )
        tasks = [no_op, meaningful, meaningful, meaningful]
        # Window=3 sees only the last 3 (all meaningful)
        assert compute_no_op_rate(tasks, window=3) == pytest.approx(0.0)
        # Window=4 sees the no_op at position 0
        assert compute_no_op_rate(tasks, window=4) == pytest.approx(0.25)


class TestComputeNoOpRateEmptyReturnsZero:
    """Empty inputs return 0.0."""

    def test_empty_task_list(self) -> None:
        assert compute_no_op_rate([], window=10) == 0.0

    def test_zero_window(self) -> None:
        tasks = [_task("t1")]
        assert compute_no_op_rate(tasks, window=0) == 0.0

    def test_negative_window(self) -> None:
        tasks = [_task("t1")]
        assert compute_no_op_rate(tasks, window=-1) == 0.0


# ---------------------------------------------------------------------------
# classify_noop_task
# ---------------------------------------------------------------------------


class TestClassifyNoopTaskPositiveMatches:
    """Each pattern in _NOOP_TASK_PATTERNS individually triggers classify_noop_task."""

    @pytest.mark.parametrize("pattern", _NOOP_TASK_PATTERNS)
    def test_each_pattern_matches(self, pattern: str) -> None:
        task: dict[str, object] = {"result_summary": f"Task outcome: {pattern} here"}
        assert classify_noop_task(task)

    @pytest.mark.parametrize("pattern", _NOOP_TASK_PATTERNS)
    def test_case_insensitive(self, pattern: str) -> None:
        task: dict[str, object] = {"result_summary": pattern.upper()}
        assert classify_noop_task(task)

    @pytest.mark.parametrize("pattern", _NOOP_TASK_PATTERNS)
    def test_mixed_case(self, pattern: str) -> None:
        # Alternate upper/lower per character
        mixed = "".join(
            c.upper() if i % 2 == 0 else c.lower()
            for i, c in enumerate(pattern)
        )
        task: dict[str, object] = {"result_summary": mixed}
        assert classify_noop_task(task)

    def test_pattern_embedded_in_longer_summary(self) -> None:
        task: dict[str, object] = {
            "result_summary": (
                "Checked all quality gates — already passing before any "
                "changes were applied to the codebase."
            ),
        }
        assert classify_noop_task(task)

    def test_pattern_count_minimum(self) -> None:
        """Task requires the 7 specific patterns listed in the spec."""
        assert len(_NOOP_TASK_PATTERNS) >= 7

    def test_merge_truth_standdown_record_is_noop(self) -> None:
        """The merge-truth-first stand-down record (``run`` declining to service
        an already-settled PR) classifies as a no-op, satisfying the acceptance
        criterion that a stand-down is a no-op and not a success (#2662)."""
        from maestro.remediation_tracker import _CHOSEN_QUIET_MARKER

        task: dict[str, object] = {
            "result_summary": _CHOSEN_QUIET_MARKER,
            "outcome": "partial",
        }
        assert classify_noop_task(task)


class TestClassifyNoopTaskNegativeMatches:
    """Meaningful task summaries must not be classified as no-op."""

    def test_rejects_code_change(self) -> None:
        task: dict[str, object] = {
            "result_summary": (
                "Added classify_noop_task function to audit_checks.py "
                "and updated tests."
            ),
        }
        assert not classify_noop_task(task)

    def test_rejects_bug_fix(self) -> None:
        task: dict[str, object] = {
            "result_summary": (
                "Fixed race condition in session attachment by adding "
                "a mutex guard around the shared state."
            ),
        }
        assert not classify_noop_task(task)

    def test_rejects_refactoring(self) -> None:
        task: dict[str, object] = {
            "result_summary": (
                "Refactored the executor loop detection to use "
                "fingerprint-based deduplication."
            ),
        }
        assert not classify_noop_task(task)

    def test_rejects_partial_pattern_match(self) -> None:
        """'already' alone is not a pattern — must match the full substring."""
        task: dict[str, object] = {
            "result_summary": "Already shipped the new feature.",
        }
        assert not classify_noop_task(task)

    def test_rejects_generic_success(self) -> None:
        task: dict[str, object] = {
            "result_summary": "Successfully implemented the new health check.",
        }
        assert not classify_noop_task(task)


class TestClassifyNoopTaskMissingAndEmpty:
    """Edge cases: missing key, None, empty, whitespace-only."""

    def test_missing_result_summary(self) -> None:
        assert not classify_noop_task({})

    def test_none_result_summary(self) -> None:
        task: dict[str, object] = {"result_summary": None}
        assert not classify_noop_task(task)

    def test_empty_result_summary(self) -> None:
        task: dict[str, object] = {"result_summary": ""}
        assert not classify_noop_task(task)

    def test_whitespace_only_result_summary(self) -> None:
        task: dict[str, object] = {"result_summary": "   "}
        assert not classify_noop_task(task)

    def test_non_string_result_summary(self) -> None:
        task: dict[str, object] = {"result_summary": 42}
        assert not classify_noop_task(task)

    def test_list_result_summary(self) -> None:
        task: dict[str, object] = {"result_summary": ["no remediation"]}
        assert not classify_noop_task(task)


class TestClassifyNoopTaskEdgeCases:
    """Edge cases for boundary behaviour."""

    def test_exact_pattern_only(self) -> None:
        """A summary that is exactly a pattern string matches."""
        task: dict[str, object] = {"result_summary": "no-op"}
        assert classify_noop_task(task)

    def test_pattern_at_start(self) -> None:
        task: dict[str, object] = {
            "result_summary": "No remediation needed for this PR.",
        }
        assert classify_noop_task(task)

    def test_pattern_at_end(self) -> None:
        task: dict[str, object] = {
            "result_summary": "The branch was already green",
        }
        assert classify_noop_task(task)

    def test_multiple_patterns_in_same_summary(self) -> None:
        """Multiple patterns in one summary — still returns True (not double-True)."""
        task: dict[str, object] = {
            "result_summary": "No remediation; already passing; confirmed existing state.",
        }
        assert classify_noop_task(task)

    def test_other_task_fields_ignored(self) -> None:
        """Only result_summary is checked, not goal or other fields."""
        task: dict[str, object] = {
            "goal": "no remediation",
            "result_summary": "Shipped a meaningful feature.",
        }
        assert not classify_noop_task(task)

    def test_empty_dict(self) -> None:
        assert not classify_noop_task({})


# ---------------------------------------------------------------------------
# measure_noop_rate
# ---------------------------------------------------------------------------


def _success_task(
    source: str,
    result_summary: str,
    outcome: str = "success",
) -> dict[str, object]:
    """Helper to build a synthetic task dict for measure_noop_rate tests."""
    return {
        "outcome": outcome,
        "source": source,
        "result_summary": result_summary,
    }


def test_success_outcome_sets_subset_of_task_outcome() -> None:
    """Success sets must never drift from the canonical TaskOutcome vocabulary."""
    from typing import get_args

    from maestro.types import TaskOutcome

    valid_outcomes = set(get_args(TaskOutcome))
    assert audit_checks._SUCCESS_OUTCOMES.issubset(valid_outcomes)


class TestMeasureNoopRateAllSources:
    """Mixed sources with known no-op and meaningful tasks."""

    def test_all_three_sources_with_mixed_outcomes(self) -> None:
        tasks: list[dict[str, object]] = [
            # pending_pr_requests: 2 success, 1 noop
            _success_task("pending_pr_requests", "No remediation needed"),
            _success_task("pending_pr_requests", "Fixed merge conflict and pushed"),
            # pending_user_requests: 2 success, 1 noop
            _success_task("pending_user_requests", "Confirmed existing state is correct"),
            _success_task("pending_user_requests", "Implemented the requested feature"),
            # queue: 3 success, 2 noop
            _success_task("queue", "Already passing all tests"),
            _success_task("queue", "Already green after upstream merge"),
            _success_task("queue", "Shipped new audit gate and tests"),
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 7
        assert result["noop_count"] == 4
        assert result["noop_rate"] == pytest.approx(4 / 7)

        by_source = result["by_source"]
        assert isinstance(by_source, dict)

        pr = by_source["pending_pr_requests"]
        assert pr["total"] == 2
        assert pr["noop"] == 1
        assert pr["rate"] == pytest.approx(0.5)

        user = by_source["pending_user_requests"]
        assert user["total"] == 2
        assert user["noop"] == 1
        assert user["rate"] == pytest.approx(0.5)

        queue = by_source["queue"]
        assert queue["total"] == 3
        assert queue["noop"] == 2
        assert queue["rate"] == pytest.approx(2 / 3)

    def test_single_source_all_noop(self) -> None:
        tasks: list[dict[str, object]] = [
            _success_task("pending_pr_requests", "No remediation needed"),
            _success_task("pending_pr_requests", "Already resolved upstream"),
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 2
        assert result["noop_count"] == 2
        assert result["noop_rate"] == pytest.approx(1.0)
        assert result["by_source"]["pending_pr_requests"]["rate"] == pytest.approx(1.0)

    def test_single_source_no_noop(self) -> None:
        tasks: list[dict[str, object]] = [
            _success_task("queue", "Built the new health check integration"),
            _success_task("queue", "Refactored executor loop detection"),
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 2
        assert result["noop_count"] == 0
        assert result["noop_rate"] == pytest.approx(0.0)
        assert result["by_source"]["queue"]["rate"] == pytest.approx(0.0)


class TestMeasureNoopRateOutcomeFiltering:
    """Only 'success' outcomes are counted."""

    def test_failure_tasks_excluded(self) -> None:
        tasks: list[dict[str, object]] = [
            _success_task("queue", "No remediation needed"),
            {"outcome": "failure", "source": "queue", "result_summary": "No remediation"},
            {"outcome": "partial", "source": "queue", "result_summary": "No remediation"},
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 1
        assert result["noop_count"] == 1

    def test_multiple_success_outcomes_counted(self) -> None:
        tasks: list[dict[str, object]] = [
            _success_task("queue", "Already green"),
            _success_task("queue", "Shipped feature"),
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 2
        assert result["noop_count"] == 1
        assert result["noop_rate"] == pytest.approx(0.5)

    def test_non_string_outcome_skipped(self) -> None:
        tasks: list[dict[str, object]] = [
            {"outcome": 42, "source": "queue", "result_summary": "No remediation"},
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 0


class TestMeasureNoopRateEmptyInput:
    """Empty or degenerate inputs return zero-valued results."""

    def test_empty_list(self) -> None:
        result = measure_noop_rate([])
        assert result["total_success"] == 0
        assert result["noop_count"] == 0
        assert result["noop_rate"] == 0.0
        assert result["by_source"] == {}

    def test_all_failures(self) -> None:
        tasks: list[dict[str, object]] = [
            {"outcome": "failure", "source": "queue", "result_summary": "No remediation"},
            {"outcome": "failure", "source": "queue", "result_summary": "Already green"},
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 0
        assert result["noop_count"] == 0
        assert result["noop_rate"] == 0.0
        assert result["by_source"] == {}


class TestMeasureNoopRateSourceDefaulting:
    """Missing/empty/non-string source defaults to 'queue'."""

    def test_missing_source_defaults_to_queue(self) -> None:
        tasks: list[dict[str, object]] = [
            {"outcome": "success", "result_summary": "No remediation needed"},
        ]
        result = measure_noop_rate(tasks)
        assert "queue" in result["by_source"]
        assert result["by_source"]["queue"]["total"] == 1

    def test_none_source_defaults_to_queue(self) -> None:
        tasks: list[dict[str, object]] = [
            {"outcome": "success", "source": None, "result_summary": "No-op"},
        ]
        result = measure_noop_rate(tasks)
        assert "queue" in result["by_source"]

    def test_empty_source_defaults_to_queue(self) -> None:
        tasks: list[dict[str, object]] = [
            {"outcome": "success", "source": "", "result_summary": "No-op"},
        ]
        result = measure_noop_rate(tasks)
        assert "queue" in result["by_source"]

    def test_whitespace_source_defaults_to_queue(self) -> None:
        tasks: list[dict[str, object]] = [
            {"outcome": "success", "source": "   ", "result_summary": "No-op"},
        ]
        result = measure_noop_rate(tasks)
        assert "queue" in result["by_source"]

    def test_non_string_source_defaults_to_queue(self) -> None:
        tasks: list[dict[str, object]] = [
            {"outcome": "success", "source": 42, "result_summary": "No-op"},
        ]
        result = measure_noop_rate(tasks)
        assert "queue" in result["by_source"]


class TestMeasureNoopRateBySourceIsolation:
    """Each source bucket is counted independently."""

    def test_sources_dont_leak_across_buckets(self) -> None:
        tasks: list[dict[str, object]] = [
            _success_task("pending_pr_requests", "No remediation"),
            _success_task("pending_user_requests", "Shipped feature"),
            _success_task("queue", "Already green"),
        ]
        result = measure_noop_rate(tasks)
        by_source = result["by_source"]
        assert by_source["pending_pr_requests"]["total"] == 1
        assert by_source["pending_pr_requests"]["noop"] == 1
        assert by_source["pending_user_requests"]["total"] == 1
        assert by_source["pending_user_requests"]["noop"] == 0
        assert by_source["queue"]["total"] == 1
        assert by_source["queue"]["noop"] == 1

    def test_by_source_keys_sorted(self) -> None:
        """by_source keys are in sorted order for determinism."""
        tasks: list[dict[str, object]] = [
            _success_task("queue", "No-op"),
            _success_task("pending_pr_requests", "No-op"),
            _success_task("pending_user_requests", "No-op"),
        ]
        result = measure_noop_rate(tasks)
        keys = list(result["by_source"].keys())  # type: ignore[union-attr]
        assert keys == sorted(keys)

    def test_custom_source_values_preserved(self) -> None:
        """Non-standard source values are not rejected."""
        tasks: list[dict[str, object]] = [
            _success_task("custom_source", "No-op detected"),
        ]
        result = measure_noop_rate(tasks)
        assert "custom_source" in result["by_source"]
        assert result["by_source"]["custom_source"]["total"] == 1


class TestMeasureNoopRateReturnStructure:
    """Return dict always has exactly the expected keys and types."""

    def test_return_keys_present(self) -> None:
        result = measure_noop_rate([])
        assert set(result.keys()) == {"total_success", "noop_count", "noop_rate", "by_source"}

    def test_return_types_empty(self) -> None:
        result = measure_noop_rate([])
        assert isinstance(result["total_success"], int)
        assert isinstance(result["noop_count"], int)
        assert isinstance(result["noop_rate"], float)
        assert isinstance(result["by_source"], dict)

    def test_return_types_populated(self) -> None:
        tasks: list[dict[str, object]] = [
            _success_task("queue", "No-op"),
        ]
        result = measure_noop_rate(tasks)
        assert isinstance(result["total_success"], int)
        assert isinstance(result["noop_count"], int)
        assert isinstance(result["noop_rate"], float)
        assert isinstance(result["by_source"], dict)

    def test_by_source_bucket_keys(self) -> None:
        tasks: list[dict[str, object]] = [
            _success_task("queue", "No-op"),
        ]
        result = measure_noop_rate(tasks)
        bucket = result["by_source"]["queue"]  # type: ignore[index]
        assert set(bucket.keys()) == {"total", "noop", "rate"}  # type: ignore[union-attr]


class TestMeasureNoopRateMissingFields:
    """Tasks with missing fields are handled gracefully."""

    def test_missing_outcome_key_skipped(self) -> None:
        """Task dict with no 'outcome' key is not counted."""
        tasks: list[dict[str, object]] = [
            {"source": "queue", "result_summary": "No remediation needed"},
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 0

    def test_missing_result_summary_not_noop(self) -> None:
        """Successful task with no result_summary is counted but not classified as noop."""
        tasks: list[dict[str, object]] = [
            {"outcome": "success", "source": "queue"},
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 1
        assert result["noop_count"] == 0

    def test_none_outcome_skipped(self) -> None:
        """None outcome is not a string and is skipped."""
        tasks: list[dict[str, object]] = [
            {"outcome": None, "source": "queue", "result_summary": "No remediation"},
        ]
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 0

    def test_large_task_list_arithmetic(self) -> None:
        """Verify correctness with 100 tasks (50 noop, 50 meaningful)."""
        tasks: list[dict[str, object]] = []
        for i in range(100):
            if i % 2 == 0:
                tasks.append(_success_task("queue", "No remediation needed"))
            else:
                tasks.append(_success_task("queue", "Shipped real feature"))
        result = measure_noop_rate(tasks)
        assert result["total_success"] == 100
        assert result["noop_count"] == 50
        assert result["noop_rate"] == pytest.approx(0.5)
        assert result["by_source"]["queue"]["total"] == 100  # type: ignore[index]
        assert result["by_source"]["queue"]["noop"] == 50  # type: ignore[index]
