"""Gate-activation trace, shadow-ledger tokens, directive compliance, task
origin and outcome-trend sensors; split out of ``tests/test_audit_checks.py``.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from maestro.audit_checks import (
    _VERIFIABLE_MARKERS,
    GateActivation,
    _check_criteria_verifiability,
    format_outcome_trend_summary,
    measure_false_success_recurrence,
    measure_outcome_trends,
)
from maestro.state_store import (
    SqliteGateActivationLedger,
    StateStore,
)
from tests.test_audit_checks import (
    FAKE_DIR,
    _gate_backend,
)

# ---------------------------------------------------------------------------
# Gate-activation trace: log_gate_activation / measure_gate_triggers
# ---------------------------------------------------------------------------


def test_log_gate_activation_writes_jsonl_record(
    mem_fs: dict[str, str],
) -> None:
    """A single call writes a valid JSONL record with all expected fields."""
    import json as json_mod

    from maestro.audit_checks import log_gate_activation

    log_gate_activation(_gate_backend(), gate="audit_stall", action="blocked", detail="fired 3x")
    path = str(FAKE_DIR / "gate_activations.jsonl")
    assert path in mem_fs
    records = [json_mod.loads(line) for line in mem_fs[path].strip().splitlines()]
    assert len(records) == 1
    r = records[0]
    assert r["gate"] == "audit_stall"
    assert r["action"] == "blocked"
    assert r["detail"] == "fired 3x"
    assert "timestamp" in r


def test_log_gate_activation_appends_multiple_records(
    mem_fs: dict[str, str],
) -> None:
    """Multiple calls produce multiple lines."""
    import json as json_mod

    from maestro.audit_checks import log_gate_activation

    log_gate_activation(_gate_backend(), gate="cost_risk", action="blocked", detail="high cost")
    log_gate_activation(_gate_backend(), gate="terrain_exhaustion", action="rejected", detail="stale terrain")
    log_gate_activation(_gate_backend(), gate="cost_risk", action="blocked", detail="again")
    path = str(FAKE_DIR / "gate_activations.jsonl")
    records = [json_mod.loads(line) for line in mem_fs[path].strip().splitlines()]
    assert len(records) == 3
    assert records[0]["gate"] == "cost_risk"
    assert records[1]["gate"] == "terrain_exhaustion"
    assert records[2]["gate"] == "cost_risk"


def test_log_gate_activation_truncates_detail(
    mem_fs: dict[str, str],
) -> None:
    """Long detail strings are truncated to 200 characters."""
    import json as json_mod

    from maestro.audit_checks import log_gate_activation

    long_detail = "x" * 500
    log_gate_activation(_gate_backend(), gate="g", action="a", detail=long_detail)
    path = str(FAKE_DIR / "gate_activations.jsonl")
    record = json_mod.loads(mem_fs[path].strip())
    assert len(record["detail"]) == 200


def test_measure_gate_triggers_counts_per_gate(
    mem_fs: dict[str, str],
) -> None:
    """measure_gate_triggers returns correct per-gate counts."""
    import json as json_mod

    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    lines = [
        json_mod.dumps({"gate": "audit_stall", "action": "blocked", "timestamp": "t", "detail": "d"}),
        json_mod.dumps({"gate": "terrain_exhaustion", "action": "rejected", "timestamp": "t", "detail": "d"}),
        json_mod.dumps({"gate": "audit_stall", "action": "blocked", "timestamp": "t", "detail": "d"}),
        json_mod.dumps({"gate": "cost_risk", "action": "blocked", "timestamp": "t", "detail": "d"}),
    ]
    mem_fs[path] = "\n".join(lines) + "\n"
    counts = measure_gate_triggers(_gate_backend(), n=100)
    assert counts == {"audit_stall": 2, "terrain_exhaustion": 1, "cost_risk": 1}


def test_measure_gate_triggers_respects_n_window(
    mem_fs: dict[str, str],
) -> None:
    """Only the tail *n* records are counted."""
    import json as json_mod

    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    lines = [
        json_mod.dumps({"gate": "old_gate", "action": "a", "timestamp": "t", "detail": "d"}),
        json_mod.dumps({"gate": "new_gate", "action": "a", "timestamp": "t", "detail": "d"}),
        json_mod.dumps({"gate": "new_gate", "action": "a", "timestamp": "t", "detail": "d"}),
    ]
    mem_fs[path] = "\n".join(lines) + "\n"
    counts = measure_gate_triggers(_gate_backend(), n=2)
    assert counts == {"new_gate": 2}
    assert "old_gate" not in counts


def test_measure_gate_triggers_missing_file(
    mem_fs: dict[str, str],
) -> None:
    """Missing file returns empty dict."""
    from maestro.audit_checks import measure_gate_triggers

    counts = measure_gate_triggers(_gate_backend(), n=100)
    assert counts == {}


def test_measure_gate_triggers_empty_file(
    mem_fs: dict[str, str],
) -> None:
    """Empty file returns empty dict."""
    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    mem_fs[path] = ""
    counts = measure_gate_triggers(_gate_backend(), n=100)
    assert counts == {}


def test_measure_gate_triggers_skips_malformed_lines(
    mem_fs: dict[str, str],
) -> None:
    """Malformed lines are silently skipped."""
    import json as json_mod

    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    lines = [
        json_mod.dumps({"gate": "good", "action": "a", "timestamp": "t", "detail": "d"}),
        "NOT VALID JSON",
        json_mod.dumps({"gate": "also_good", "action": "a", "timestamp": "t", "detail": "d"}),
    ]
    mem_fs[path] = "\n".join(lines) + "\n"
    counts = measure_gate_triggers(_gate_backend(), n=100)
    assert counts == {"good": 1, "also_good": 1}


def test_measure_gate_triggers_oserror_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """When the trace read raises OSError, measure_gate_triggers returns {}."""
    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    mem_fs[path] = "valid content"  # File exists so path.exists() returns True

    with patch.object(Path, "read_text", side_effect=OSError("disk error")):
        counts = measure_gate_triggers(_gate_backend(), n=100)
    assert counts == {}


def test_measure_gate_triggers_skips_blank_lines(
    mem_fs: dict[str, str],
) -> None:
    """Blank lines interspersed with valid records are silently skipped."""
    import json as json_mod

    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    lines = [
        json_mod.dumps({"gate": "g1", "action": "a", "timestamp": "t", "detail": "d"}),
        "",
        "   ",
        json_mod.dumps({"gate": "g2", "action": "a", "timestamp": "t", "detail": "d"}),
    ]
    mem_fs[path] = "\n".join(lines) + "\n"
    counts = measure_gate_triggers(_gate_backend(), n=100)
    assert counts == {"g1": 1, "g2": 1}


def test_measure_gate_triggers_skips_non_object_lines(
    mem_fs: dict[str, str],
) -> None:
    """Valid-JSON but non-object lines (scalar/array) are skipped, not crashed.

    A partial/corrupted append can leave a line that parses as JSON yet is not
    an object — a bare number, string, or array. ``record.get(...)`` would raise
    AttributeError on such a value; the reader must tolerate it like any other
    corrupted-tail line rather than crash.
    """
    import json as json_mod

    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    lines = [
        json_mod.dumps({"gate": "good", "action": "a", "timestamp": "t", "detail": "d"}),
        "123",
        '"a bare string"',
        "[1, 2, 3]",
        json_mod.dumps({"gate": "also_good", "action": "a", "timestamp": "t", "detail": "d"}),
    ]
    mem_fs[path] = "\n".join(lines) + "\n"
    counts = measure_gate_triggers(_gate_backend(), n=100)
    # Negative control: only the two object rows count; the three non-object
    # lines neither crash the reader nor contribute a phantom key.
    assert counts == {"good": 1, "also_good": 1}


def test_measure_gate_triggers_skips_field_incomplete_rows(
    mem_fs: dict[str, str],
) -> None:
    """A dict row missing required GateActivation fields is dropped (not crashed).

    Exercises the JSONL read's structural-corruption tolerance: a well-formed
    JSON object that lacks ``action`` / ``timestamp`` / ``detail`` cannot hydrate
    into a :class:`GateActivation`, so ``_parse_gate_activation_dict`` returns
    ``None`` and the reader skips it — matching the SQLite path's per-row drop.
    """
    import json as json_mod

    from maestro.audit_checks import measure_gate_triggers

    path = str(FAKE_DIR / "gate_activations.jsonl")
    lines = [
        json_mod.dumps({"gate": "good", "action": "a", "timestamp": "t", "detail": "d"}),
        json_mod.dumps({"gate": "incomplete"}),  # missing action/timestamp/detail
    ]
    mem_fs[path] = "\n".join(lines) + "\n"
    counts = measure_gate_triggers(_gate_backend(), n=100)
    assert counts == {"good": 1}


def test_measure_gate_triggers_backend_parity_jsonl_vs_sqlite(
    mem_fs: dict[str, str],
) -> None:
    """The count is identical whether the trace is JSONL- or SQLite-backed.

    The flag-flip invariance the fold guarantees (proposal 106): a shared corpus
    fed to both a :class:`JsonlGateActivationLedger` and an in-memory
    :class:`SqliteGateActivationLedger` yields the same ``measure_gate_triggers``
    output, so ``[paths] sqlite_state_enabled`` never changes what the sensor sees.
    """
    from maestro.audit_checks import measure_gate_triggers

    corpus = [
        GateActivation(gate="g1", action="a", timestamp="t", detail="d"),
        GateActivation(gate="g1", action="a", timestamp="t", detail="d"),
        GateActivation(gate="g2", action="a", timestamp="t", detail="d"),
    ]
    jsonl = _gate_backend(Path("/fake/parity-reader"))
    sqlite = SqliteGateActivationLedger(StateStore(":memory:"))
    for backend in (jsonl, sqlite):
        for record in corpus:
            backend.append(record)
    assert measure_gate_triggers(jsonl, n=100) == {"g1": 2, "g2": 1}
    assert measure_gate_triggers(sqlite, n=100) == measure_gate_triggers(jsonl, n=100)


# ---------------------------------------------------------------------------
# Bounded tail read: load_recent_gate_activations / read_tail (#2566 review)
# ---------------------------------------------------------------------------


def test_load_recent_gate_activations_returns_bounded_tail(
    mem_fs: dict[str, str],
) -> None:
    """Only the newest *limit* rows are returned, oldest-first."""
    from maestro.audit_checks import load_recent_gate_activations

    backend = _gate_backend(FAKE_DIR)
    for i in range(4):
        backend.append(
            GateActivation(gate=f"g{i}", action="blocked", timestamp="t", detail="d"),
        )
    tail = load_recent_gate_activations(FAKE_DIR, 2)
    assert [r.gate for r in tail] == ["g2", "g3"]
    # The ledger's read_tail delegates to the same reader.
    assert backend.read_tail(2) == tail


def test_load_recent_gate_activations_nonpositive_limit_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """A limit of zero or negative short-circuits to an empty list."""
    from maestro.audit_checks import load_recent_gate_activations

    backend = _gate_backend(FAKE_DIR)
    backend.append(
        GateActivation(gate="g", action="blocked", timestamp="t", detail="d"),
    )
    assert load_recent_gate_activations(FAKE_DIR, 0) == []
    assert load_recent_gate_activations(FAKE_DIR, -3) == []


def test_load_recent_gate_activations_missing_file_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """An absent trace file yields an empty tail, not a crash."""
    from maestro.audit_checks import load_recent_gate_activations

    assert load_recent_gate_activations(FAKE_DIR, 5) == []


def test_load_recent_gate_activations_oserror_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """When the tail read raises OSError the reader returns an empty list."""
    from maestro.audit_checks import load_recent_gate_activations

    path = str(FAKE_DIR / "gate_activations.jsonl")
    mem_fs[path] = "valid content"  # exists so path.exists() is True
    with patch.object(Path, "read_text", side_effect=OSError("disk error")):
        assert load_recent_gate_activations(FAKE_DIR, 5) == []


def test_load_recent_gate_activations_skips_corrupt_tail_rows(
    mem_fs: dict[str, str],
) -> None:
    """Blank, non-JSON, non-object, and field-short rows in the tail are dropped."""
    import json as json_mod

    from maestro.audit_checks import load_recent_gate_activations

    path = str(FAKE_DIR / "gate_activations.jsonl")
    good = json_mod.dumps(
        {"gate": "g_ok", "action": "blocked", "timestamp": "t", "detail": "d"},
    )
    lines = [
        good,
        "",  # blank → filtered before the window
        "not-json",  # JSONDecodeError → skipped
        "42",  # valid JSON but non-object → skipped
        json_mod.dumps({"gate": "only-gate"}),  # missing fields → parser None
    ]
    mem_fs[path] = "\n".join(lines) + "\n"
    # Window of 4 raw non-blank lines: the three corrupt ones drop, leaving one.
    tail = load_recent_gate_activations(FAKE_DIR, 4)
    assert [r.gate for r in tail] == ["g_ok"]


def test_gate_activation_read_tail_jsonl_vs_sqlite_parity(
    mem_fs: dict[str, str],
) -> None:
    """The bounded tail read is identical on both substrates (proposal 106)."""
    corpus = [
        GateActivation(gate=f"g{i}", action="blocked", timestamp="t", detail="d")
        for i in range(5)
    ]
    jsonl = _gate_backend(Path("/fake/tail-parity"))
    sqlite = SqliteGateActivationLedger(StateStore(":memory:"))
    for backend in (jsonl, sqlite):
        for record in corpus:
            backend.append(record)
    assert jsonl.read_tail(3) == sqlite.read_tail(3)
    assert [r.gate for r in jsonl.read_tail(3)] == ["g2", "g3", "g4"]
    # A limit beyond the trace length returns the whole (short) trace on both.
    assert jsonl.read_tail(99) == sqlite.read_tail(99) == corpus


# ---------------------------------------------------------------------------
# Mechanical-outcome shadow-ledger tokens (proposal 105)
# ---------------------------------------------------------------------------


def test_mechanical_outcome_authority_tokens_are_stable() -> None:
    """The shadow-ledger token values must stay byte-stable.

    The prior increment's writer stamped these strings inline; the constants
    only refactor the source-of-truth, so their *values* must not change or the
    vocabulary would stop matching rows already appended to the ledger.
    """
    from maestro.audit_checks import (
        MECHANICAL_OUTCOME_AGREE_ACTION,
        MECHANICAL_OUTCOME_AUTHORITY_GATE,
        MECHANICAL_OUTCOME_DIVERGED_ACTION,
    )

    assert MECHANICAL_OUTCOME_AUTHORITY_GATE == "mechanical_outcome_authority"
    assert MECHANICAL_OUTCOME_DIVERGED_ACTION == "diverged"
    assert MECHANICAL_OUTCOME_AGREE_ACTION == "agree"


# ---------------------------------------------------------------------------
# _check_criteria_verifiability — verifiability-marker heuristic
# ---------------------------------------------------------------------------


def test_check_criteria_verifiability_all_activity_verbs_returns_false() -> None:
    """Criteria containing only activity verbs (analyze, review, assess)
    and no verifiable markers return False."""
    criteria = [
        "Analyze the codebase to understand architectural patterns",
        "Review the current design and assess potential improvements",
        "Investigate the root cause and explore alternative approaches",
    ]
    assert _check_criteria_verifiability(criteria) is False


def test_check_criteria_verifiability_one_marker_returns_true() -> None:
    """A single verifiable marker in any one criterion makes the set pass."""
    criteria = [
        "Analyze the codebase to understand patterns",
        "New test file covers the cost_gate validation path",
    ]
    assert _check_criteria_verifiability(criteria) is True


def test_check_criteria_verifiability_mixed_abstract_concrete_returns_true() -> None:
    """Mixed abstract and concrete criteria pass — one marker suffices."""
    criteria = [
        "Explore the relationship between reflection depth and task outcome",
        "Function returns non-zero exit code when ruff reports E302",
        "Assess the impact of the change on overall system behaviour",
    ]
    assert _check_criteria_verifiability(criteria) is True


def test_check_criteria_verifiability_empty_list_returns_true() -> None:
    """Empty list is a vacuous pass — no criteria to check."""
    assert _check_criteria_verifiability([]) is True


def test_check_criteria_verifiability_whole_word_matching() -> None:
    """Whole-word matching: 'testified' does not match 'test'."""
    criteria = [
        "The developer testified that the architecture was reviewed thoroughly",
    ]
    assert _check_criteria_verifiability(criteria) is False


def test_check_criteria_verifiability_case_insensitive() -> None:
    """Case insensitivity: 'DELETED' matches the 'deleted' marker."""
    criteria = [
        "The obsolete configuration DELETED from the repository",
    ]
    assert _check_criteria_verifiability(criteria) is True


def test_check_criteria_verifiability_integration_validate_success_criteria() -> None:
    """Fourth heuristic rejects via validate_success_criteria when no
    criterion in the surviving batch has verifiable markers."""
    from maestro.evolution import EvolutionEngine

    # These criteria pass heuristics 1-3 (long enough, low filler ratio,
    # non-generic nouns) but fail heuristic 4 (no verifiable markers).
    criteria = [
        "Analyze the codebase to understand architectural patterns thoroughly",
        "Review the design philosophy and assess alignment with stated goals",
        "Investigate the relationship between reflection depth and outcome quality",
    ]
    result = EvolutionEngine.validate_success_criteria(criteria)
    assert result == []


def test_check_criteria_verifiability_markers_frozenset_size() -> None:
    """Sanity check: the markers frozenset has a reasonable number of entries."""
    assert len(_VERIFIABLE_MARKERS) >= 60
    assert len(_VERIFIABLE_MARKERS) <= 150


def test_check_criteria_verifiability_does_not_reject_good_criteria() -> None:
    """Good criteria with concrete verbs and nouns survive the fourth heuristic."""
    from maestro.evolution import EvolutionEngine

    criteria = [
        "cost_gate rule 3 counts both failure and partial outcomes in the numerator",
        "run_quality_gates returns non-zero exit code when ruff reports E302",
    ]
    result = EvolutionEngine.validate_success_criteria(criteria)
    assert len(result) == 2


def test_verifiability_handles_trailing_punctuation() -> None:
    """Canonical 'verifiable state' phrases with trailing punctuation accepted.

    Regression: ``set(criterion.lower().split())`` only splits on whitespace,
    leaving trailing periods attached to tokens (``"pass."``). The fix
    tokenises with ``re.findall(r"[a-zA-Z]+", ...)`` to strip punctuation,
    consistent with heuristics 1-3 in ``evolution.py``.
    """
    # Canonical 'verifiable state' phrases from the docstring with trailing
    # punctuation should still be accepted as verifiable.
    assert _check_criteria_verifiability(["All tests pass."]) is True
    assert _check_criteria_verifiability(["Code refactored."]) is True
    assert _check_criteria_verifiability(["PR merged."]) is True


def _remediation_task(
    pr_number: int,
    outcome: str = "success",
) -> dict[str, object]:
    """Build a remediation task dict for false-success recurrence tests."""
    return {
        "goal": f"Remediate PR #{pr_number}: fix the failing CI gate",
        "outcome": outcome,
        "result_summary": "No remediation needed",
    }


class TestMeasureFalseSuccessRecurrence:
    """Group remediation outcomes by PR; count twice-stamped successes."""

    def test_pr_with_two_successes_is_counted(self) -> None:
        history: list[dict[str, object]] = [
            _remediation_task(101),
            _remediation_task(101),
        ]
        result = measure_false_success_recurrence(history, n=0)
        assert result["count"] == 1
        assert result["by_pr"] == {101: 2}

    def test_pr_with_one_success_not_counted(self) -> None:
        history: list[dict[str, object]] = [
            _remediation_task(202),
        ]
        result = measure_false_success_recurrence(history, n=0)
        assert result["count"] == 0
        assert result["by_pr"] == {}

    def test_empty_history_returns_zero(self) -> None:
        result = measure_false_success_recurrence([], n=0)
        assert result["count"] == 0
        assert result["by_pr"] == {}

    def test_non_remediation_tasks_ignored(self) -> None:
        history: list[dict[str, object]] = [
            {"goal": "Build a new audit gate", "outcome": "success"},
            {"goal": "Build a new audit gate", "outcome": "success"},
        ]
        result = measure_false_success_recurrence(history, n=0)
        assert result["count"] == 0

    def test_title_without_pr_number_does_not_crash(self) -> None:
        history: list[dict[str, object]] = [
            {"goal": "Remediate PR (no number here)", "outcome": "success"},
            {"goal": "Remediate PR (no number here)", "outcome": "success"},
        ]
        result = measure_false_success_recurrence(history, n=0)
        assert result["count"] == 0

    def test_non_success_outcomes_not_counted(self) -> None:
        history: list[dict[str, object]] = [
            _remediation_task(303, outcome="failure"),
            _remediation_task(303, outcome="partial"),
        ]
        result = measure_false_success_recurrence(history, n=0)
        assert result["count"] == 0

    def test_window_limits_to_tail(self) -> None:
        history: list[dict[str, object]] = [
            _remediation_task(505),
            _remediation_task(606),
            _remediation_task(606),
        ]
        # Window of 2 drops the first #505 entry; #606 still has 2 in window.
        result = measure_false_success_recurrence(history, n=2)
        assert result["count"] == 1
        assert result["by_pr"] == {606: 2}

    def test_missing_goal_falls_back_to_title(self) -> None:
        history: list[dict[str, object]] = [
            {"title": "Remediate PR #707: x", "outcome": "success"},
            {"title": "Remediate PR #707: x", "outcome": "success"},
        ]
        result = measure_false_success_recurrence(history, n=0)
        assert result["count"] == 1
        assert result["by_pr"] == {707: 2}

    def test_multiple_prs_only_recurrent_counted(self) -> None:
        history: list[dict[str, object]] = [
            _remediation_task(11),
            _remediation_task(11),
            _remediation_task(22),
            _remediation_task(33),
            _remediation_task(33),
            _remediation_task(33),
        ]
        result = measure_false_success_recurrence(history, n=0)
        assert result["count"] == 2
        assert result["by_pr"] == {11: 2, 33: 3}


# ---------------------------------------------------------------------------
# measure_outcome_trends / format_outcome_trend_summary
# ---------------------------------------------------------------------------


def _trend_task(
    outcome: str,
    goal: str = "Extend the executor module with retry logic",
) -> dict[str, object]:
    """Build a task dict for outcome-trend tests.

    The default *goal* is module-extension shaped (non-investigation), so
    investigation rate stays 0 unless a caller overrides it.
    """
    return {"outcome": outcome, "goal": goal}


class TestMeasureOutcomeTrends:
    """Tests for :func:`measure_outcome_trends`."""

    def test_empty_list_returns_none(self) -> None:
        assert measure_outcome_trends([]) is None

    def test_three_tasks_returns_none(self) -> None:
        tasks = [_trend_task("success") for _ in range(3)]
        assert measure_outcome_trends(tasks) is None

    def test_non_positive_window_returns_none(self) -> None:
        tasks = [_trend_task("success") for _ in range(10)]
        assert measure_outcome_trends(tasks, window=0) is None

    def test_ten_tasks_correct_rates_in_both_halves(self) -> None:
        # older half: 4 success, 1 failed -> 0.8 success
        older = (
            [_trend_task("success")] * 4
            + [_trend_task("failed")]
        )
        # newer half: 2 success, 3 failed -> 0.4 success
        newer = (
            [_trend_task("success")] * 2
            + [_trend_task("failed")] * 3
        )
        trend = measure_outcome_trends(older + newer)
        assert trend is not None
        assert trend.older_window == 5
        assert trend.newer_window == 5
        assert trend.older_success_rate == 0.8
        assert trend.newer_success_rate == 0.4

    def test_declining_success_negative_delta(self) -> None:
        older = [_trend_task("success")] * 4
        newer = [_trend_task("failed")] * 4
        trend = measure_outcome_trends(older + newer)
        assert trend is not None
        assert trend.success_delta == -1.0

    def test_improving_success_positive_delta(self) -> None:
        older = [_trend_task("failed")] * 4
        newer = [_trend_task("success")] * 4
        trend = measure_outcome_trends(older + newer)
        assert trend is not None
        assert trend.success_delta == 1.0

    def test_partial_rate_tracked(self) -> None:
        older = [_trend_task("partial")] * 4
        newer = [_trend_task("success")] * 4
        trend = measure_outcome_trends(older + newer)
        assert trend is not None
        assert trend.older_partial_rate == 1.0
        assert trend.newer_partial_rate == 0.0
        assert trend.partial_delta == -1.0

    def test_investigation_rate_tracks_classify_task_shape(self) -> None:
        # older half: all investigation-shaped (measurement)
        older = [
            _trend_task("success", goal="Audit the recent task history")
            for _ in range(4)
        ]
        # newer half: all construction-shaped (module_extension)
        newer = [_trend_task("success") for _ in range(4)]
        trend = measure_outcome_trends(older + newer)
        assert trend is not None
        assert trend.older_investigation_rate == 1.0
        assert trend.newer_investigation_rate == 0.0
        assert trend.investigation_delta == -1.0

    def test_window_truncates_to_most_recent(self) -> None:
        # 6 old failures then 4 recent successes; window=4 keeps only the
        # successes, which then split 2/2 -> all success.
        tasks = [_trend_task("failed")] * 6 + [_trend_task("success")] * 4
        trend = measure_outcome_trends(tasks, window=4)
        assert trend is not None
        assert trend.older_window == 2
        assert trend.newer_window == 2
        assert trend.older_success_rate == 1.0
        assert trend.newer_success_rate == 1.0

    def test_odd_window_splits_smaller_half_older(self) -> None:
        tasks = [_trend_task("success") for _ in range(5)]
        trend = measure_outcome_trends(tasks)
        assert trend is not None
        assert trend.older_window == 2
        assert trend.newer_window == 3


def test_outcome_half_rates_empty_returns_zeros() -> None:
    """The empty-half guard returns all-zero rates."""
    from maestro.audit_checks import _outcome_half_rates

    assert _outcome_half_rates([]) == (0.0, 0.0, 0.0)


class TestFormatOutcomeTrendSummary:
    """Tests for :func:`format_outcome_trend_summary`."""

    def test_none_returns_empty_string(self) -> None:
        assert format_outcome_trend_summary(None) == ""

    def test_valid_trend_returns_directional_string(self) -> None:
        older = [_trend_task("failed")] * 4
        newer = [_trend_task("success")] * 4
        trend = measure_outcome_trends(older + newer)
        summary = format_outcome_trend_summary(trend)
        assert summary != ""
        assert "OUTCOME TREND" in summary
        # success rose 0% -> 100%, a +100pp climb
        assert "success 0%→100% ↑100pp" in summary

    def test_regressing_shows_down_arrow(self) -> None:
        older = [_trend_task("success")] * 4
        newer = [_trend_task("failed")] * 4
        summary = format_outcome_trend_summary(
            measure_outcome_trends(older + newer)
        )
        assert "success 100%→0% ↓100pp" in summary

    def test_stable_shows_flat_arrow(self) -> None:
        tasks = [_trend_task("success") for _ in range(8)]
        summary = format_outcome_trend_summary(measure_outcome_trends(tasks))
        assert "success 100%→100% →0pp" in summary
