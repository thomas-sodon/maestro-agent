"""Tests for mechanical self-audit rules."""

from __future__ import annotations

import ast
import inspect
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maestro import audit_checks
from maestro.audit_checks import (
    MAX_FINDINGS_PER_RULE,
    AuditFinding,
    JsonImpactReviewSurfacedStore,
    JsonlGateActivationLedger,
    check_evolution_impact_reviews,
    extract_issue_numbers,
    select_curation_target,
)
from maestro.audit_checks_calibration import (
    JsonlPredictionLedger,
)
from maestro.memory import (
    EvolutionPlan,
    PlanStep,
    TaskRecord,
    TaskSource,
    VersionRecord,
)

FAKE_DIR = Path("/fake/mem")


def _gate_backend(data_dir: Path = FAKE_DIR) -> JsonlGateActivationLedger:
    """JSONL gate-activation backend over *data_dir* (default ``FAKE_DIR``).

    The re-signatured writer/readers (proposal 106) take a
    ``GateActivationBackend`` instead of a data dir; this binds the default-off
    JSONL adapter so the tests keep exercising the same ``gate_activations.jsonl``
    substrate under ``mem_fs``. The adapter is stateless (it re-reads the file on
    each ``read_all``), so a fresh instance per call is fine.
    """
    return JsonlGateActivationLedger(data_dir)


def _prediction_backend(data_dir: Path = FAKE_DIR) -> JsonlPredictionLedger:
    """JSONL prediction backend over *data_dir* (default ``FAKE_DIR``).

    The re-signatured prediction writer/readers (proposal 106) take a
    ``PredictionBackend`` instead of a data dir; this binds the default-off JSONL
    adapter so the tests keep exercising the same ``predictions.jsonl`` substrate
    under ``mem_fs``. The adapter is stateless (it re-reads the file on each
    ``read_all``), so a fresh instance per call is fine.
    """
    return JsonlPredictionLedger(data_dir)


def _task(
    task_id: str,
    outcome: str = "success",
    errors: list[str] | None = None,
    goal: str = "goal",
    branch: str | None = None,
    key_findings: str | None = None,
    source: TaskSource = "external",
) -> TaskRecord:
    return TaskRecord(
        task_id=task_id,
        goal=goal,
        plan=[PlanStep(step_id="s1", description="x", status="done")],
        outcome=outcome,  # type: ignore[arg-type]
        result_summary="",
        errors=errors or [],
        duration_secs=0.5,
        timestamp="2025-01-01T00:00:00Z",
        branch=branch,
        key_findings=key_findings,
        source=source,
    )


# ---------------------------------------------------------------------------
# Rule 4: repeated_target_attempt
# ---------------------------------------------------------------------------


def test_extract_issue_numbers() -> None:
    """extract_issue_numbers returns the distinct ``#NNN`` issue numbers."""
    assert extract_issue_numbers("Fix #1566 and check #1588") == {1566, 1588}
    assert extract_issue_numbers("No issues here") == set()
    assert extract_issue_numbers("") == set()
    assert extract_issue_numbers("Edge case #0") == {0}
    # Set semantics: duplicates within a single text collapse so a goal
    # mentioning the same issue three times still contributes one
    # element — rule 4 and the terrain-exhaustion check depend on this.
    assert extract_issue_numbers("fix #1566 see also #1566 #1566") == {1566}


# ---------------------------------------------------------------------------
# Global combiner: per-rule cap + global cap + round-robin
# ---------------------------------------------------------------------------


def test_audit_finding_is_frozen() -> None:
    """AuditFinding is a frozen dataclass — mutation raises."""
    import dataclasses

    f = AuditFinding(
        kind="contradicted_claim",
        statement="x",
        cites=["t1"],
        rule="test",
    )
    try:
        f.kind = "undeclared_limitation"  # type: ignore[misc]
    except dataclasses.FrozenInstanceError:
        return
    raise AssertionError("AuditFinding should be frozen")


def test_construction_dominance_retired() -> None:
    """The dead ``check_construction_dominance`` rule is fully removed.

    It left no ``def`` in ``audit_checks``, no entry in the live registry, no
    key in ``RULE_AUTHORITY``, and no name in the summary the helper reports.
    Reviving dispatch would wire a finding to retired self-model machinery, so
    the honest close is total removal. Deterministic and externals-free.
    """
    from maestro import audit_checks

    assert not hasattr(audit_checks, "check_construction_dominance")
    registered = {fn.__name__ for fn in audit_checks._registered_audit_checks()}
    assert "check_construction_dominance" not in registered
    assert "construction_dominance" not in audit_checks.RULE_AUTHORITY
    summary = audit_checks.format_audit_checks_summary()
    assert "check_construction_dominance" not in summary


def test_format_audit_checks_summary_reflects_registry() -> None:
    """The summary reports the genuine audit-rule set, not a prefix scrape.

    Non-tautological: the expected rule set is a hand-derived oracle (the
    rules dispatched in ``loop/self_audit.py::audit_self_model``),
    independent of the helper's own private ``_registered_audit_checks``. A
    misclassification — a task-gate or directive-bridge ``check_*`` leaking
    into the registry, or an audit rule dropping out — changes the count or
    names and fails this test.

    Deterministic and externals-free: the helper takes no arguments and
    performs no I/O, so the assertion needs neither ``mem_fs`` nor mocks.
    """
    from maestro import audit_checks

    expected_audit_rules = {
        # Rules dispatched in loop/self_audit.py::audit_self_model.
        "check_evolution_impact_reviews",
        "check_orphaned_cure",
        # Rule 18 — registered (default-on); owned-act-drought detector.
        "check_owned_act_drought",
        # Rule 21 — registered (default-off); reconcile-near-miss detector;
        # a pre-landing check.
        "check_reconcile_near_miss",
        # Rule 22 — registered (default-on); green-ready-handoff forced arm;
        # a merge-ready owned PR never handed off (no journal detector — it
        # fires deliver_handoff directly).
        "green_ready_handoff_prs",
        # Registered (default-off); banked-owned-act-reperformance detector —
        # the retrospective artifact-id-axis check (its prospective task-gate
        # complement was retired by proposal 169).
        "check_banked_owned_act_reperformance",
    }
    registered = {fn.__name__ for fn in audit_checks._registered_audit_checks()}
    summary = audit_checks.format_audit_checks_summary()

    # The registry must be EXACTLY the genuine audit rules — no helper
    # leaking in, no audit rule missing.
    assert registered == expected_audit_rules
    # The summary's reported count must equal the genuine audit-rule total,
    # checked against the literal oracle rather than the helper's own length.
    assert f"{len(expected_audit_rules)} deterministic" in summary
    # Every genuine audit rule must be named in the summary...
    for name in expected_audit_rules:
        assert name in summary


def test_claude_md_audit_rule_count_matches_registry() -> None:
    """CLAUDE.md's spelled-out audit-rule count must track the live registry.

    CLAUDE.md's audit-subsystem headline states how many deterministic rules
    ``audit_self_model`` runs as a spelled-out cardinal. That word is prose,
    so CI never bound it to the runtime registry: when rule 18
    (owned-act-drought) landed default-on the headline was left saying
    "seventeen" while ``_registered_audit_checks`` grew to 18. This test binds
    the doc headline to the live registry so future count drift fails loud
    here instead of silently lagging the code.

    Reads the committed CLAUDE.md directly from the repo root
    (``Path(__file__).parent.parent``); reading a source file needs no
    ``mem_fs`` and no mocks.
    """
    from maestro import audit_checks

    claude_md = (Path(__file__).resolve().parent.parent / "CLAUDE.md").read_text(
        encoding="utf-8"
    )
    match = re.search(
        r"`audit_self_model` runs ([\w-]+) deterministic rules", claude_md
    )
    assert match is not None, "audit-subsystem headline not found in CLAUDE.md"

    cardinals = {
        "sixteen": 16,
        "seventeen": 17,
        "eighteen": 18,
        "nineteen": 19,
        "twenty": 20,
        "twenty-one": 21,
        "eleven": 11,
        "seven": 7,
        "six": 6,
        "twenty-two": 22,
    }
    word = match.group(1)
    assert word in cardinals, f"unmapped cardinal word in headline: {word!r}"

    registry_count = len(
        audit_checks._registered_audit_checks(owned_act_drought_enabled=True)
    )
    assert cardinals[word] == registry_count


def test_format_audit_checks_summary_is_not_constant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Monkeypatching the registry changes the output — it is functional.

    A banner would return the same string regardless of state; this helper
    derives its output from the registry, so shrinking the registry to
    empty must change what it reports.
    """
    from maestro import audit_checks

    baseline = audit_checks.format_audit_checks_summary()
    monkeypatch.setattr(audit_checks, "_registered_audit_checks", list)
    changed = audit_checks.format_audit_checks_summary()

    assert changed != baseline
    assert "0 deterministic" in changed


# ---------------------------------------------------------------------------
# RULE_AUTHORITY classification + drift guard (proposal 129 Phase C)
# ---------------------------------------------------------------------------


def _rule_constants_in(source: str, allowed: set[str]) -> set[str]:
    """Every ``rule=`` string literal an ``AuditFinding(...)`` call carries
    inside a top-level function whose name is in *allowed*.

    Pure over source text (mirroring the flag-lifecycle gate scanners), so the
    real-file coverage guard and the seeded negative control share one scanner.
    Restricting to *allowed* keeps non-registry ``check_*`` callables that also
    emit findings out of the measured rule set.
    """
    constants: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef) or node.name not in allowed:
            continue
        for call in ast.walk(node):
            if not isinstance(call, ast.Call):
                continue
            if not (isinstance(call.func, ast.Name) and call.func.id == "AuditFinding"):
                continue
            for kw in call.keywords:
                if kw.arg != "rule":
                    continue
                if isinstance(kw.value, ast.Constant) and isinstance(
                    kw.value.value, str,
                ):
                    constants.add(kw.value.value)
    return constants


@pytest.mark.timeout(15)
def test_rule_authority_covers_registry() -> None:
    """``RULE_AUTHORITY`` classifies exactly the live registry's rule set.

    Non-tautological: parses every source file defining a registered rule
    (``audit_checks.py`` and its proposal-147 siblings) with ``ast``, restricts
    to the functions the live registry names (``_registered_audit_checks``), and
    collects every ``rule=`` string literal those functions pass to an
    ``AuditFinding(...)``. The set must equal ``RULE_AUTHORITY`` in both
    directions, so adding, removing, or renaming a registered rule's ``rule=``
    constant reds the build until the authority map is updated.
    ``green_ready_handoff_prs`` is registered but emits no finding, so it
    contributes no key — the equality tolerates that by construction.
    """
    rules = audit_checks._registered_audit_checks()
    files = sorted({inspect.getsourcefile(fn) or "" for fn in rules})
    source = "\n".join(Path(f).read_text(encoding="utf-8") for f in files)
    registered = {fn.__name__ for fn in rules}
    emitted = _rule_constants_in(source, registered)

    # Vacuity guard: an empty scrape would let the equality pass meaninglessly.
    assert emitted, (
        "No rule= constants scraped from the registered audit checks — the "
        "scanner or the registry is broken."
    )
    missing = emitted - set(audit_checks.RULE_AUTHORITY)
    extra = set(audit_checks.RULE_AUTHORITY) - emitted
    assert not missing, (
        f"Registered rules lack a RULE_AUTHORITY class: {sorted(missing)}. "
        f"Add each to maestro/audit_checks.py::RULE_AUTHORITY."
    )
    assert not extra, (
        f"RULE_AUTHORITY names no-longer-registered rules: {sorted(extra)}. "
        f"Remove each from maestro/audit_checks.py::RULE_AUTHORITY."
    )


def test_rule_authority_drift_guard_detects_removed_constant() -> None:
    """The pure scanner finds a seeded rule= and detects its removal.

    Negative control for :func:`test_rule_authority_covers_registry`: a source
    with the constant is reported, a source without it is not, and a rule= inside
    a NON-allowed function is never swept in — so the coverage guard cannot rot
    into a vacuous pass.
    """
    allowed = {"check_example"}
    with_constant = (
        "def check_example():\n"
        "    return AuditFinding(kind='x', statement='s', rule='seeded_rule')\n"
    )
    without_constant = (
        "def check_example():\n"
        "    return AuditFinding(kind='x', statement='s')\n"
    )
    non_allowed = (
        "def check_not_allowed():\n"
        "    return AuditFinding(kind='x', statement='s', rule='comfort_cluster')\n"
    )
    assert _rule_constants_in(with_constant, allowed) == {"seeded_rule"}
    assert _rule_constants_in(without_constant, allowed) == set()
    assert _rule_constants_in(non_allowed, allowed) == set()


def test_rule_authority_classes_are_known() -> None:
    """Every class in the map is one of the three declared authority values."""
    assert set(audit_checks.RULE_AUTHORITY.values()) <= {
        "mechanical_fact", "derived_measure", "heuristic",
    }


def _curation_plan(
    plan_id: str = "plan-1",
    *,
    status: str = "pending_review",
    created_at: str = "2025-01-01T00:00:00Z",
    refined_at: str | None = None,
    last_curated_at: str | None = None,
    reviewer_feedback: list[Any] | None = None,
) -> EvolutionPlan:
    """Build an EvolutionPlan with the fields select_curation_target reads."""
    return EvolutionPlan(
        plan_id=plan_id,
        title="Test Plan",
        category="capability",
        rationale="because",
        proposed_changes=["change one"],
        files_affected=["maestro/agent.py"],
        expected_impact="none",
        status=status,
        created_at=created_at,
        refined_at=refined_at,
        last_curated_at=last_curated_at,
        reviewer_feedback=reviewer_feedback or [],
    )


def test_select_curation_target_prefers_oldest_unrefined() -> None:
    plans = [
        _curation_plan("new", created_at="2025-03-01T00:00:00Z"),
        _curation_plan("old", created_at="2025-01-01T00:00:00Z"),
        _curation_plan("mid", created_at="2025-02-01T00:00:00Z"),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "old"


def test_select_curation_target_never_curated_sorts_before_curated() -> None:
    """Round-robin cursor (#2885): among unrefined plans, one already stamped
    with ``last_curated_at`` sorts *after* a never-curated plan even when the
    curated one is older — so a kept plan yields its slot to the backlog."""
    plans = [
        _curation_plan(
            "old-curated",
            created_at="2025-01-01T00:00:00Z",
            last_curated_at="2025-06-01T00:00:00Z",
        ),
        _curation_plan("newer-never-curated", created_at="2025-03-01T00:00:00Z"),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "newer-never-curated"


def test_select_curation_target_least_recently_curated_first() -> None:
    """Round-robin cursor (#2885): among curated-but-unrefined plans the
    least-recently-curated one is serviced first, so the cursor cycles the
    whole backlog rather than fixating on any single plan."""
    plans = [
        _curation_plan(
            "recent",
            created_at="2025-01-01T00:00:00Z",
            last_curated_at="2025-06-10T00:00:00Z",
        ),
        _curation_plan(
            "stale",
            created_at="2025-02-01T00:00:00Z",
            last_curated_at="2025-06-01T00:00:00Z",
        ),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "stale"


def test_select_curation_target_prefers_unrefined_over_older_refined() -> None:
    plans = [
        _curation_plan(
            "old-refined",
            created_at="2025-01-01T00:00:00Z",
            refined_at="2025-04-01T00:00:00Z",
        ),
        _curation_plan("new-unrefined", created_at="2025-03-01T00:00:00Z"),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "new-unrefined"


def test_select_curation_target_falls_back_to_oldest_refined() -> None:
    plans = [
        _curation_plan(
            "newer",
            created_at="2025-03-01T00:00:00Z",
            refined_at="2025-04-01T00:00:00Z",
        ),
        _curation_plan(
            "older",
            created_at="2025-01-01T00:00:00Z",
            refined_at="2025-02-01T00:00:00Z",
        ),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "older"


def test_select_curation_target_tie_break_on_plan_id() -> None:
    plans = [
        _curation_plan("b", created_at="2025-01-01T00:00:00Z"),
        _curation_plan("a", created_at="2025-01-01T00:00:00Z"),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "a"


def test_select_curation_target_none_when_no_pending() -> None:
    plans = [
        _curation_plan("p1", status="approved"),
        _curation_plan("p2", status="merged"),
        _curation_plan("p3", status="obsolete"),
    ]
    assert select_curation_target(plans) is None


def test_select_curation_target_empty_list() -> None:
    assert select_curation_target([]) is None


def test_select_curation_target_skips_non_pending_statuses() -> None:
    plans = [
        _curation_plan(
            "approved-old", status="approved", created_at="2024-01-01T00:00:00Z"
        ),
        _curation_plan(
            "pending", status="pending_review", created_at="2025-06-01T00:00:00Z"
        ),
        _curation_plan(
            "merged-old", status="merged", created_at="2024-02-01T00:00:00Z"
        ),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "pending"
    assert target.status == "pending_review"


def test_select_curation_target_excludes_plan_younger_than_min_age() -> None:
    """A plan whose age is below ``min_age_hours`` is dropped before the sort,
    so a freshly-minted plan is not eligible for curation on the next tick."""
    now = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)
    young = _curation_plan(
        "young", created_at=(now - timedelta(hours=1)).isoformat()
    )
    assert select_curation_target([young], now=now, min_age_hours=24.0) is None


def test_select_curation_target_selects_plan_once_aged_past_min_age() -> None:
    """The same plan, once older than ``min_age_hours``, becomes eligible."""
    now = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)
    aged = _curation_plan(
        "aged", created_at=(now - timedelta(hours=48)).isoformat()
    )
    target = select_curation_target([aged], now=now, min_age_hours=24.0)
    assert target is not None
    assert target.plan_id == "aged"


def test_select_curation_target_default_min_age_selects_just_created() -> None:
    """With the defaults (``now=None``, ``min_age_hours=0.0``) the gate is
    inert: a just-created plan is selected exactly as before the grace period."""
    now = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)
    fresh = _curation_plan("fresh", created_at=now.isoformat())
    target = select_curation_target([fresh])
    assert target is not None
    assert target.plan_id == "fresh"


def test_select_curation_target_min_age_inert_without_now() -> None:
    """A positive ``min_age_hours`` with ``now=None`` leaves the gate inert —
    both operands are required before any plan is dropped."""
    fresh = _curation_plan("fresh", created_at="2025-06-01T12:00:00Z")
    target = select_curation_target([fresh], min_age_hours=24.0)
    assert target is not None
    assert target.plan_id == "fresh"


def test_select_curation_target_excludes_unparseable_created_at() -> None:
    """An empty or unparseable ``created_at`` is treated as not-yet-eligible
    and excluded when a positive ``min_age_hours`` gate is active."""
    now = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)
    garbage = _curation_plan("garbage", created_at="not-a-timestamp")
    empty = _curation_plan("empty", created_at="")
    assert (
        select_curation_target([garbage], now=now, min_age_hours=24.0) is None
    )
    assert select_curation_target([empty], now=now, min_age_hours=24.0) is None


def test_select_curation_target_age_gate_filters_within_backlog() -> None:
    """Among a mixed backlog, only plans aged past the floor survive the gate;
    the too-young one is dropped and the aged one is selected."""
    now = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)
    young = _curation_plan(
        "young", created_at=(now - timedelta(hours=2)).isoformat()
    )
    aged = _curation_plan(
        "aged", created_at=(now - timedelta(hours=72)).isoformat()
    )
    target = select_curation_target(
        [young, aged], now=now, min_age_hours=24.0
    )
    assert target is not None
    assert target.plan_id == "aged"


def _unaddressed_feedback() -> list[Any]:
    from maestro.plan_feedback import PlanFeedback

    return [
        PlanFeedback(
            feedback_id="f1",
            text="please sharpen",
            submitted_at="2025-06-01T00:00:00+00:00",
            content_hash_seen="dead",
        )
    ]


def test_select_curation_skip_serviced_returns_none_all_serviced() -> None:
    """Flag on: every pending plan serviced (refined OR curated), none with
    unaddressed feedback, yields None (criterion 1)."""
    plans = [
        _curation_plan("refined", refined_at="2025-06-01T00:00:00Z"),
        _curation_plan("kept", last_curated_at="2025-06-01T00:00:00Z"),
    ]
    assert (
        select_curation_target(
            plans, loop_curate_skip_serviced_enabled=True
        )
        is None
    )


def test_select_curation_skip_serviced_returns_never_serviced() -> None:
    """Flag on: a never-serviced plan is still returned (criterion 2)."""
    plans = [
        _curation_plan("kept", last_curated_at="2025-06-01T00:00:00Z"),
        _curation_plan("fresh"),
    ]
    target = select_curation_target(
        plans, loop_curate_skip_serviced_enabled=True
    )
    assert target is not None
    assert target.plan_id == "fresh"


def test_select_curation_skip_serviced_excludes_kept() -> None:
    """Flag on: a kept plan (last_curated_at set, refined_at None, no
    unaddressed feedback) is NOT re-selected (criterion 3)."""
    plans = [_curation_plan("kept", last_curated_at="2025-06-01T00:00:00Z")]
    assert (
        select_curation_target(
            plans, loop_curate_skip_serviced_enabled=True
        )
        is None
    )


def test_select_curation_skip_serviced_feedback_lane_unchanged() -> None:
    """Flag on: a refined plan carrying unaddressed feedback is still returned
    via the prioritize_feedback lane (criterion 4)."""
    plan = _curation_plan(
        "refined-fb",
        refined_at="2025-06-01T00:00:00Z",
        last_curated_at="2025-06-01T00:00:00Z",
        reviewer_feedback=_unaddressed_feedback(),
    )
    target = select_curation_target(
        [plan],
        prioritize_feedback=True,
        loop_curate_skip_serviced_enabled=True,
    )
    assert target is not None
    assert target.plan_id == "refined-fb"


def test_select_curation_skip_serviced_default_off_round_robin() -> None:
    """Flag off (default): a kept plan is still re-selected when no
    never-serviced peer exists — byte-for-byte the round-robin selector
    (criterion 5)."""
    plans = [_curation_plan("kept", last_curated_at="2025-06-01T00:00:00Z")]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "kept"
    # Explicit false matches the implicit default.
    target_explicit = select_curation_target(
        plans, loop_curate_skip_serviced_enabled=False
    )
    assert target_explicit is not None
    assert target_explicit.plan_id == "kept"


# ---------------------------------------------------------------------------
# Rule 9: evolution_impact_review
# ---------------------------------------------------------------------------

_IMPACT_NOW = datetime(2026, 6, 6, tzinfo=UTC)
_IMPACT_SIDECAR = str(FAKE_DIR / "impact_review_surfaced.json")


def _version(
    version_id: str = "v1",
    merged_at: str = "2026-05-01T00:00:00+00:00",
    commit_sha: str = "abcdef1234567890",
    quality_gate_pass: bool = True,
    plan_title: str = "Some evolution",
) -> VersionRecord:
    return VersionRecord(
        version_id=version_id,
        plan_id="ep1",
        plan_title=plan_title,
        commit_sha=commit_sha,
        merged_at=merged_at,
        window_tasks_total=0,
        window_tasks_succeeded=0,
        window_tasks_failed=0,
        window_sdk_cost_usd=0.0,
        window_sdk_calls=0,
        window_cache_hit_rate=0.0,
        window_rate_limit_hits=0,
        window_error_count=0,
        quality_gate_pass=quality_gate_pass,
    )


def _summary_task(
    task_id: str,
    result_summary: str = "",
    key_findings: str | None = None,
) -> TaskRecord:
    return TaskRecord(
        task_id=task_id,
        goal="goal",
        plan=[PlanStep(step_id="s1", description="x", status="done")],
        outcome="success",  # type: ignore[arg-type]
        result_summary=result_summary,
        errors=[],
        duration_secs=0.5,
        timestamp="2026-06-01T00:00:00Z",
        key_findings=key_findings,
    )


def test_impact_review_no_versions_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """(a) No version records → no findings, no sidecar write."""
    findings = check_evolution_impact_reviews(
        [], [], JsonImpactReviewSurfacedStore(FAKE_DIR), now=_IMPACT_NOW,
    )
    assert findings == []
    assert _IMPACT_SIDECAR not in mem_fs


def test_impact_review_young_version_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """(b) A version merged within the age window is not yet review-due."""
    young = _version(merged_at="2026-06-05T00:00:00+00:00")
    findings = check_evolution_impact_reviews(
        [young], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert findings == []


def test_impact_review_sha_matched_task_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """(c) An overdue version already revisited by a recent task (its
    commit-SHA prefix appears in a task summary) is suppressed."""
    old = _version(commit_sha="abcdef1234567890")
    revisiting = _summary_task(
        "t1", result_summary="Re-validated evolution abcdef12 criteria",
    )
    findings = check_evolution_impact_reviews(
        [old], [revisiting], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert findings == []


def test_impact_review_sha_matched_via_key_findings(
    mem_fs: dict[str, str],
) -> None:
    """(c, variant) The SHA prefix may live in ``key_findings`` too."""
    old = _version(commit_sha="abcdef1234567890")
    revisiting = _summary_task(
        "t1", key_findings="checked commit abcdef12 still holds",
    )
    findings = check_evolution_impact_reviews(
        [old], [revisiting], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert findings == []


def test_impact_review_overdue_unrevisited_returns_finding(
    mem_fs: dict[str, str],
) -> None:
    """(d) An overdue version with no revisiting task surfaces a finding
    and is appended to the surfaced-set sidecar."""
    old = _version(version_id="v_old", plan_title="Old feature")
    unrelated = _summary_task("t1", result_summary="something else")
    findings = check_evolution_impact_reviews(
        [old], [unrelated], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert len(findings) == 1
    assert findings[0].kind == "unreviewed_evolution"
    assert findings[0].rule == "evolution_impact_review"
    assert findings[0].cites == ["v_old"]
    assert "v_old" in findings[0].statement
    assert "Old feature" in findings[0].statement
    assert _IMPACT_SIDECAR not in mem_fs


def test_impact_review_reports_failed_gate_status(
    mem_fs: dict[str, str],
) -> None:
    """A version whose merge-CI did not pass is flagged as such."""
    old = _version(version_id="v_fail", quality_gate_pass=False)
    findings = check_evolution_impact_reviews(
        [old], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert len(findings) == 1
    assert "did NOT pass" in findings[0].statement


def test_impact_review_already_surfaced_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """(e) A version already in the sidecar is not re-raised."""
    mem_fs[_IMPACT_SIDECAR] = json.dumps(["v_old"])
    old = _version(version_id="v_old")
    findings = check_evolution_impact_reviews(
        [old], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert findings == []


def test_impact_review_disabled_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """(f) ``enabled=False`` short-circuits before any I/O."""
    old = _version(version_id="v_old")
    findings = check_evolution_impact_reviews(
        [old], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, enabled=False, now=_IMPACT_NOW,
    )
    assert findings == []
    assert _IMPACT_SIDECAR not in mem_fs


def test_impact_review_dedup_across_two_calls(
    mem_fs: dict[str, str],
) -> None:
    """Re-raised until the caller records it (#4099), then suppressed."""
    old = _version(version_id="v_old")
    store = JsonImpactReviewSurfacedStore(FAKE_DIR)
    for _ in range(2):
        first = check_evolution_impact_reviews([old], [], store, max_age_days=7, now=_IMPACT_NOW)
        assert len(first) == 1
    store.record(first[0].cites)
    assert check_evolution_impact_reviews([old], [], store, max_age_days=7, now=_IMPACT_NOW) == []


def test_impact_review_persists_through_shared_backend(
    mem_fs: dict[str, str],
) -> None:
    """The surfaced set persists through a single backend instance across calls.

    Passing one :class:`JsonImpactReviewSurfacedStore` to two calls proves the
    dedup rides the injected backend (not a re-read of the raw file): the version
    surfaces once, the backend records it (``load`` sees it), and the second call
    is suppressed."""
    backend = JsonImpactReviewSurfacedStore(FAKE_DIR)
    old = _version(version_id="v_shared")
    first = check_evolution_impact_reviews(
        [old], [], backend, max_age_days=7, now=_IMPACT_NOW,
    )
    assert len(first) == 1
    assert backend.load() == set()
    backend.record(first[0].cites)
    assert backend.load() == {"v_shared"}
    second = check_evolution_impact_reviews(
        [old], [], backend, max_age_days=7, now=_IMPACT_NOW,
    )
    assert second == []


def test_impact_review_window_limits_scan(
    mem_fs: dict[str, str],
) -> None:
    """Only the last ``review_window`` records are scanned."""
    versions = [
        _version(version_id=f"v{i}", commit_sha=f"sha{i:05d}aa")
        for i in range(5)
    ]
    findings = check_evolution_impact_reviews(
        versions, [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, review_window=2,
        now=_IMPACT_NOW,
    )
    surfaced = {f.cites[0] for f in findings}
    assert surfaced == {"v3", "v4"}


def test_impact_review_zero_window_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """A non-positive review window scans nothing."""
    findings = check_evolution_impact_reviews(
        [_version()], [], JsonImpactReviewSurfacedStore(FAKE_DIR), review_window=0, now=_IMPACT_NOW,
    )
    assert findings == []


def test_impact_review_unparseable_timestamp_skipped(
    mem_fs: dict[str, str],
) -> None:
    """A version with a garbage ``merged_at`` is skipped, not crashed on."""
    bad = _version(version_id="v_bad", merged_at="not-a-timestamp")
    findings = check_evolution_impact_reviews(
        [bad], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert findings == []


def test_impact_review_corrupt_sidecar_recovers(
    mem_fs: dict[str, str],
) -> None:
    """A corrupt sidecar is treated as empty so the rule still fires."""
    mem_fs[_IMPACT_SIDECAR] = "{not json"
    old = _version(version_id="v_old")
    findings = check_evolution_impact_reviews(
        [old], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert len(findings) == 1
    JsonImpactReviewSurfacedStore(FAKE_DIR).record(findings[0].cites)
    assert json.loads(mem_fs[_IMPACT_SIDECAR]) == ["v_old"]


def test_impact_review_caps_findings_per_rule(
    mem_fs: dict[str, str],
) -> None:
    """At most ``MAX_FINDINGS_PER_RULE`` versions surface per call; the
    remainder stay unsurfaced for a later cycle."""
    versions = [
        _version(version_id=f"v{i}", commit_sha=f"unique{i:04d}")
        for i in range(MAX_FINDINGS_PER_RULE + 2)
    ]
    findings = check_evolution_impact_reviews(
        versions, [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7,
        review_window=len(versions), now=_IMPACT_NOW,
    )
    assert len(findings) == MAX_FINDINGS_PER_RULE
    assert _IMPACT_SIDECAR not in mem_fs


def test_impact_review_non_list_sidecar_treated_as_empty(
    mem_fs: dict[str, str],
) -> None:
    """A sidecar holding valid JSON that is not a list is treated as
    empty, so the rule still fires."""
    mem_fs[_IMPACT_SIDECAR] = json.dumps({"unexpected": "object"})
    old = _version(version_id="v_old")
    findings = check_evolution_impact_reviews(
        [old], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert len(findings) == 1
    JsonImpactReviewSurfacedStore(FAKE_DIR).record(findings[0].cites)
    assert json.loads(mem_fs[_IMPACT_SIDECAR]) == ["v_old"]


def test_impact_review_naive_timestamp_coerced_to_utc(
    mem_fs: dict[str, str],
) -> None:
    """A timezone-naive ``merged_at`` is coerced to UTC, so an old naive
    timestamp is still recognised as overdue."""
    old = _version(version_id="v_naive", merged_at="2026-05-01T00:00:00")
    findings = check_evolution_impact_reviews(
        [old], [], JsonImpactReviewSurfacedStore(FAKE_DIR), max_age_days=7, now=_IMPACT_NOW,
    )
    assert len(findings) == 1
    assert findings[0].cites == ["v_naive"]


def test_parse_iso_utc_handles_empty_and_naive() -> None:
    """The ISO helper returns None for empty input and UTC-coerces naive
    timestamps."""
    assert audit_checks._parse_iso_utc("") is None
    assert audit_checks._parse_iso_utc(None) is None
    naive = audit_checks._parse_iso_utc("2026-05-01T00:00:00")
    assert naive is not None
    assert naive.tzinfo is UTC


def _impl_plan(
    plan_id: str = "ep1",
    status: str = "implemented",
    title: str = "Add the cure",
) -> EvolutionPlan:
    """An evolution plan in *status* (default ``implemented``)."""
    return EvolutionPlan(
        plan_id=plan_id,
        title=title,
        category="capability",
        rationale="r",
        proposed_changes=["x"],
        files_affected=["maestro/x.py"],
        expected_impact="none",
        status=status,  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# Proposal 155 step 6 — skip unchanged curation
# ---------------------------------------------------------------------------


def _feedback_entry(fid: str, submitted_at: str) -> Any:
    from maestro.plan_feedback import PlanFeedback

    return PlanFeedback(
        feedback_id=fid, text="narrow it", submitted_at=submitted_at,
        addressed_at=None,
    )


def _stamped(plan: EvolutionPlan) -> EvolutionPlan:
    from maestro.memory import compute_curation_fingerprint

    plan.curated_hash = compute_curation_fingerprint(plan)
    return plan


def test_select_curation_target_skips_unchanged_plan() -> None:
    plans = [
        _stamped(_curation_plan("a", created_at="2025-01-01T00:00:00Z")),
        _curation_plan("b", created_at="2025-02-01T00:00:00Z"),
    ]
    target = select_curation_target(plans)
    assert target is not None
    assert target.plan_id == "b"


def test_select_curation_target_all_unchanged_returns_none() -> None:
    plans = [_stamped(_curation_plan("a")), _stamped(_curation_plan("b"))]
    assert select_curation_target(plans) is None


def test_select_curation_target_stale_stamp_on_content_edit_is_eligible() -> None:
    plan = _stamped(_curation_plan("a"))
    plan.rationale = "edited"
    target = select_curation_target([plan])
    assert target is not None
    assert target.plan_id == "a"


def test_select_curation_target_stale_stamp_on_new_feedback_is_eligible() -> None:
    plan = _stamped(_curation_plan("a"))
    plan.reviewer_feedback = [_feedback_entry("fb-new", "2025-01-02T00:00:00Z")]
    plan.reviewer_feedback[0].addressed_at = "2025-01-03T00:00:00Z"
    target = select_curation_target([plan])
    assert target is not None
    assert target.plan_id == "a"


def test_select_curation_target_none_stamp_is_eligible() -> None:
    target = select_curation_target([_curation_plan("a")])
    assert target is not None
    assert target.plan_id == "a"


def test_select_curation_target_feedback_lane_exempt_from_skip() -> None:
    plan = _curation_plan(
        "a", reviewer_feedback=[_feedback_entry("fb-1", "2025-01-02T00:00:00Z")],
    )
    _stamped(plan)
    target = select_curation_target([plan], prioritize_feedback=True)
    assert target is not None
    assert target.plan_id == "a"


def test_select_curation_target_skip_composes_with_age_and_serviced() -> None:
    now = datetime(2025, 3, 1, tzinfo=UTC)
    plans = [
        _stamped(_curation_plan("unchanged", created_at="2025-01-01T00:00:00Z")),
        _curation_plan("young", created_at="2025-02-28T23:00:00Z"),
        _curation_plan(
            "serviced", created_at="2025-01-02T00:00:00Z",
            last_curated_at="2025-01-05T00:00:00Z",
        ),
        _curation_plan("fresh", created_at="2025-01-03T00:00:00Z"),
    ]
    target = select_curation_target(
        plans, now=now, min_age_hours=24.0,
        loop_curate_skip_serviced_enabled=True,
    )
    assert target is not None
    assert target.plan_id == "fresh"
