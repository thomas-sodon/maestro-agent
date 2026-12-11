"""Git merge-truth oracle and the git-keyed landing rules 11, 21 and 22
(``maestro/audit_checks_phantom.py``); split out of
``tests/test_audit_checks.py``.
"""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from maestro import audit_checks, audit_checks_phantom
from maestro.audit_checks import (
    MAX_FINDINGS_PER_RULE,
)
from maestro.audit_checks_phantom import (
    JsonOrphanedCureStore,
    check_orphaned_cure,
    check_reconcile_near_miss,
    green_ready_handoff_prs,
)
from maestro.memory import (
    PlanStep,
    TaskRecord,
)
from maestro.remediation_tracker import JsonlStandDownVerdictLedger
from tests.test_audit_checks import (
    _impl_plan,
    _task,
)

# --- _git_pr_merged_default — subject-shape discriminator (#2619) -----------
# The oracle treats only a GitHub merge/squash *subject* as proof of merge; a
# bare body mention (Maestro cites PR numbers as ledger evidence in commit
# bodies) must not satisfy it. These patch ``subprocess.run`` with realistic
# ``%H\0%s`` stdout so the subject discriminator is actually exercised.


def _oracle_stdout(*subjects: str) -> str:
    """Build ``%H\\0%s``-formatted ``git log`` stdout from subject lines."""
    return "".join(
        f"deadbeef{i}\x00{subject}\n" for i, subject in enumerate(subjects)
    )


def test_git_pr_merged_default_merge_subject_is_merged() -> None:
    """A ``Merge pull request #N`` subject is proof of merge."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(
            stdout=_oracle_stdout("Merge pull request #2564 from example-org/x"),
            returncode=0,
        ),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is True


def test_git_pr_merged_default_squash_subject_is_merged() -> None:
    """The GitHub squash suffix ``(#N)`` is proof of merge."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(
            stdout=_oracle_stdout("fix: something useful (#2564)"),
            returncode=0,
        ),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is True


def test_git_pr_merged_default_body_only_mention_not_merged() -> None:
    """#2619: a body-only ``#N`` mention is NOT proof of merge.

    ``git log --grep`` over-selects this candidate (the number is in the
    message), but the subject carries no landing shape, so the oracle rejects
    it instead of treating a name-drop as a merge.
    """
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(
            stdout=_oracle_stdout(
                "maestro: Merge-block gate records partial — cites #2564 as evidence",
            ),
            returncode=0,
        ),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is False


def test_git_pr_merged_default_squash_boundary_not_merged() -> None:
    """``(#25640)`` must not satisfy a query for ``#2564`` (digit boundary)."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(
            stdout=_oracle_stdout("fix: adjacent number (#25640)"),
            returncode=0,
        ),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is False


def test_git_pr_merged_default_merge_boundary_not_merged() -> None:
    """``Merge pull request #25640`` must not satisfy a query for ``#2564``."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(
            stdout=_oracle_stdout("Merge pull request #25640 from x/y"),
            returncode=0,
        ),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is False


def test_git_pr_merged_default_merge_wins_among_candidates() -> None:
    """A genuine merge subject still counts when over-selected alongside a
    body-only mention candidate — the first subject match wins."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(
            stdout=_oracle_stdout(
                "maestro: follow-up commit referencing #2564 in prose",
                "Merge pull request #2564 from example-org/x",
            ),
            returncode=0,
        ),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is True


def test_git_pr_merged_default_skips_empty_subject_candidate() -> None:
    """A candidate line with an empty subject is skipped, not matched."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(
            stdout="deadbeef0\x00\ndeadbeef1\x00Merge pull request #2564 from x/y\n",
            returncode=0,
        ),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is True


def test_git_pr_merged_default_empty_stdout_not_merged() -> None:
    """No candidate commits → not merged."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(stdout="", returncode=0),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is False


def test_git_pr_merged_default_timeout_fails_open() -> None:
    """A hung ``git log`` (``TimeoutExpired``) fails open to not-merged."""

    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd=["git", "log"], timeout=30),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is False


def test_git_pr_merged_default_oserror_fails_open() -> None:
    """A missing git binary (``OSError``) fails open to not-merged."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        side_effect=OSError("git missing"),
    ):
        assert audit_checks_phantom._git_pr_merged_default(2564) is False


def test_git_pr_merged_default_threads_cwd_and_bounded_timeout() -> None:
    """Invariants 1 & 3: the caller's ``cwd`` and the bounded module timeout
    are forwarded to ``subprocess.run`` unchanged."""
    with patch(
        "maestro.audit_checks_phantom.subprocess.run",
        return_value=SimpleNamespace(stdout="", returncode=0),
    ) as mock_run:
        audit_checks_phantom._git_pr_merged_default(2564, cwd="/repo/workspace")
    assert mock_run.call_args.kwargs["cwd"] == "/repo/workspace"
    assert (
        mock_run.call_args.kwargs["timeout"]
        == audit_checks_phantom._GIT_MERGE_TRUTH_TIMEOUT_SECONDS
    )


# ---------------------------------------------------------------------------
# Rule 11: orphaned_cure
# ---------------------------------------------------------------------------

_ORPHANED_DIR = Path("/fake/orphaned")
_ORPHANED_SIDECAR = str(_ORPHANED_DIR / "orphaned_cure_first_seen.json")
# The default JSON backend for the rule: it writes the same sidecar file, so the
# existing ``mem_fs[_ORPHANED_SIDECAR]`` seeding and content assertions stay valid.
_ORPHANED_BACKEND = JsonOrphanedCureStore(_ORPHANED_DIR)


def _rem_task(task_id: str = "r1", pr: int = 10) -> TaskRecord:
    """A remediation-shaped task (one of the laps the cure would eliminate)."""
    return _task(task_id, outcome="partial", goal=f"Remediate PR #{pr}: fix")


def test_orphaned_cure_flags_stale_implemented_with_remediation(
    mem_fs: dict[str, str],
) -> None:
    """(a) An aged implemented plan + a remediation lap → one finding."""
    mem_fs[_ORPHANED_SIDECAR] = json.dumps({"ep1": 0})
    findings = check_orphaned_cure(
        [_impl_plan()], [_rem_task()], _ORPHANED_BACKEND, 5, age_cycles=3,
    )
    assert len(findings) == 1
    assert findings[0].kind == "unmerged_work"
    assert findings[0].rule == "orphaned_cure"
    assert findings[0].cites == ["ep1"]
    assert "ep1" in findings[0].statement
    assert "Add the cure" in findings[0].statement


def test_orphaned_cure_silent_when_merged(
    mem_fs: dict[str, str],
) -> None:
    """(b) A plan that reached ``merged`` is not ``implemented`` → silent."""
    mem_fs[_ORPHANED_SIDECAR] = json.dumps({"ep1": 0})
    findings = check_orphaned_cure(
        [_impl_plan(status="merged")], [_rem_task()], _ORPHANED_BACKEND, 5,
        age_cycles=3,
    )
    assert findings == []


def test_orphaned_cure_silent_without_remediation_laps(
    mem_fs: dict[str, str],
) -> None:
    """(c) No remediation-shaped task in the window → silent, no sidecar I/O."""
    mem_fs[_ORPHANED_SIDECAR] = json.dumps({"ep1": 0})
    findings = check_orphaned_cure(
        [_impl_plan()], [_task("t1", goal="Build a measurement")],
        _ORPHANED_BACKEND, 5, age_cycles=3,
    )
    assert findings == []


def test_orphaned_cure_silent_under_age_threshold(
    mem_fs: dict[str, str],
) -> None:
    """(d) A freshly-seen implemented plan (age 0 on a missing sidecar) is
    never flagged on its first cycle, even with remediation laps."""
    findings = check_orphaned_cure(
        [_impl_plan()], [_rem_task()], _ORPHANED_BACKEND, 5, age_cycles=3,
    )
    assert findings == []
    # The sidecar was seeded at the current iteration so age is 0.
    assert json.loads(mem_fs[_ORPHANED_SIDECAR]) == {"ep1": 5}


def test_orphaned_cure_silent_when_disabled(
    mem_fs: dict[str, str],
) -> None:
    """(e) ``enabled=False`` short-circuits before any I/O."""
    mem_fs[_ORPHANED_SIDECAR] = json.dumps({"ep1": 0})
    findings = check_orphaned_cure(
        [_impl_plan()], [_rem_task()], _ORPHANED_BACKEND, 5,
        age_cycles=3, enabled=False,
    )
    assert findings == []


def test_orphaned_cure_caps_findings(
    mem_fs: dict[str, str],
) -> None:
    """More aged implemented plans than the per-rule cap surface only the cap."""
    plans = [_impl_plan(plan_id=f"ep{i}") for i in range(MAX_FINDINGS_PER_RULE + 2)]
    mem_fs[_ORPHANED_SIDECAR] = json.dumps({p.plan_id: 0 for p in plans})
    findings = check_orphaned_cure(
        plans, [_rem_task()], _ORPHANED_BACKEND, 5, age_cycles=3,
    )
    assert len(findings) == MAX_FINDINGS_PER_RULE


def test_orphaned_cure_prunes_departed_plans_from_sidecar(
    mem_fs: dict[str, str],
) -> None:
    """A sidecar entry for a plan no longer ``implemented`` is dropped."""
    mem_fs[_ORPHANED_SIDECAR] = json.dumps({"ep1": 0, "ep_gone": 0})
    check_orphaned_cure(
        [_impl_plan(), _impl_plan(plan_id="ep_gone", status="merged")],
        [_rem_task()], _ORPHANED_BACKEND, 5, age_cycles=3,
    )
    assert json.loads(mem_fs[_ORPHANED_SIDECAR]) == {"ep1": 0}


def test_load_orphaned_cure_seen_corrupt_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """A corrupt sidecar reads as empty rather than crashing the rule."""
    mem_fs[_ORPHANED_SIDECAR] = "{not json"
    assert audit_checks_phantom._load_orphaned_cure_seen(_ORPHANED_DIR / "orphaned_cure_first_seen.json") == {}


def test_load_orphaned_cure_seen_non_dict_returns_empty(
    mem_fs: dict[str, str],
) -> None:
    """A sidecar holding a JSON non-object (list) reads as empty."""
    mem_fs[_ORPHANED_SIDECAR] = json.dumps(["ep1", 0])
    assert audit_checks_phantom._load_orphaned_cure_seen(_ORPHANED_DIR / "orphaned_cure_first_seen.json") == {}


def test_load_orphaned_cure_seen_filters_bad_entries(
    mem_fs: dict[str, str],
) -> None:
    """Non-str keys, non-int values, and booleans are filtered out."""
    mem_fs[_ORPHANED_SIDECAR] = json.dumps(
        {"ep1": 2, "ep_bad": "x", "ep_bool": True},
    )
    seen = audit_checks_phantom._load_orphaned_cure_seen(
        _ORPHANED_DIR / "orphaned_cure_first_seen.json",
    )
    assert seen == {"ep1": 2}


def _is_banked_check_call(node: ast.AST) -> bool:
    """True for a call to ``*.check_banked_owned_act_reperformance(...)``."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "check_banked_owned_act_reperformance"
    )


def _is_banked_flag_test(test: ast.expr) -> bool:
    """True for the guard ``self.config.banked_owned_act_enabled``."""
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "banked_owned_act_enabled"
        and isinstance(test.value, ast.Attribute)
        and test.value.attr == "config"
    )


def test_banked_owned_act_reperformance_dispatched_flag_gated_in_audit_self_model() -> (
    None
):
    """Corrected-behaviour guard: the banked-owned-act rule is not merely
    *registered* — it is actually *dispatched* from
    ``loop/self_audit.py::audit_self_model``, and every dispatch is gated by
    ``self.config.banked_owned_act_enabled``.

    The rule shipped fully implemented and unit-tested but carried no ``[audit]``
    flag and no dispatch call, so its artifact-id-axis shield governed nothing in
    production (#3082). This AST guard binds registry membership to a real,
    flag-gated call site: it fails loud if the dispatch is dropped (regressing to
    the inert-flag bug) or made unconditional (breaking the opt-in convention).

    Reads the committed ``maestro/loop/self_audit.py`` source; parsing a file needs no
    ``mem_fs`` and no mocks.
    """
    audit_src = (
        Path(__file__).resolve().parent.parent
        / "maestro" / "loop" / "self_audit.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(audit_src)

    audit_fn = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "audit_self_model"
        ),
        None,
    )
    assert audit_fn is not None, "audit_self_model not found in self_audit.py"

    # Every call to the check anywhere in the coroutine.
    total_calls = sum(1 for n in ast.walk(audit_fn) if _is_banked_check_call(n))
    # Calls inside an ``if self.config.banked_owned_act_enabled:`` guard body.
    flag_guards = [
        n
        for n in ast.walk(audit_fn)
        if isinstance(n, ast.If) and _is_banked_flag_test(n.test)
    ]
    gated_calls = sum(
        1
        for guard in flag_guards
        for n in ast.walk(guard)
        if _is_banked_check_call(n)
    )

    # It IS dispatched...
    assert total_calls >= 1, (
        "check_banked_owned_act_reperformance is registered but never "
        "dispatched in _audit_self_model — the banked_owned_act_enabled flag "
        "is inert"
    )
    # ...and every dispatch is flag-gated (fires only when the flag is true).
    assert gated_calls == total_calls, (
        "every check_banked_owned_act_reperformance dispatch in "
        "_audit_self_model must be guarded by "
        "`if self.config.banked_owned_act_enabled:`"
    )


# ---------------------------------------------------------------------------
# Rule 21: check_reconcile_near_miss (≤N-behind unlanded own PR, no reconcile SHA)
# ---------------------------------------------------------------------------

# A committed SHA carrying hex letters so it matches SELF_COMMITTED_SHA_RE.
_RECONCILE_SHA = "ac48a769"


def _reconcile_task(
    task_id: str,
    *,
    outcome: str = "partial",
    summary: str | None = None,
) -> TaskRecord:
    """A partial remediation task citing an own PR but no reconcile SHA."""
    if summary is None:
        summary = (
            "Resolved threads on #3083; branch is a few commits behind main — "
            "awaiting review/merge."
        )
    return TaskRecord(
        task_id=task_id,
        goal="Remediate PR #3083",
        plan=[PlanStep(step_id="s1", description="x", status="done")],
        outcome=outcome,  # type: ignore[arg-type]
        result_summary=summary,
        errors=[],
        duration_secs=0.5,
        timestamp="2026-07-15T00:00:00Z",
    )


def test_reconcile_near_miss_fires_on_near_unlanded_no_sha() -> None:
    """Criterion 1 — a partial remediation on a git-unlanded own PR measured ≤
    max_behind behind origin/main with no authored reconcile SHA surfaces
    exactly one ``reconcile_near_miss`` finding when the flag is enabled."""
    findings = check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 7,
        is_ancestor=lambda s: False,
    )
    assert len(findings) == 1
    assert findings[0].kind == "reconcile_near_miss"
    assert findings[0].rule == "reconcile_near_miss"
    assert findings[0].cites == ["t1"]
    assert "#3083" in findings[0].statement
    assert "Reconcile+push" in findings[0].statement


def test_reconcile_near_miss_silent_when_lineage_sha_landed() -> None:
    """Criterion 2 — the rule self-extinguishes once any lineage SHA is
    confirmed an ancestor of origin/main (a landed reconcile)."""
    summary = (
        f"Reconciled #3083; committed {_RECONCILE_SHA} — awaiting tend push."
    )
    findings = check_reconcile_near_miss(
        [_reconcile_task("t1", summary=summary)],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 7,
        is_ancestor=lambda s: True,
    )
    assert findings == []


def test_reconcile_near_miss_silent_above_max_behind() -> None:
    """Criterion 3 — no finding when the measured distance exceeds
    max_behind (the disposal band's territory, not the reconcile lane)."""
    findings = check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 11,
        is_ancestor=lambda s: False,
    )
    assert findings == []


def test_reconcile_near_miss_fires_at_exact_ceiling() -> None:
    """The near band is inclusive of ``max_behind`` — a PR exactly at the
    ceiling still fires (only strictly greater is the disposal band)."""
    findings = check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 10,
        is_ancestor=lambda s: False,
    )
    assert len(findings) == 1


def test_reconcile_near_miss_silent_when_level_with_main() -> None:
    """A PR level with origin/main (0 behind) is not 'behind' — nothing to
    reconcile, so the rule stays silent (the awaiting-approval terminal)."""
    findings = check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 0,
        is_ancestor=lambda s: False,
    )
    assert findings == []


def test_reconcile_near_miss_silent_when_distance_unmeasurable() -> None:
    """An un-mappable PR (``commits_behind`` returns ``None``) cannot be
    measured, so the rule never fires."""
    findings = check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: None,
        is_ancestor=lambda s: False,
    )
    assert findings == []


def test_reconcile_near_miss_silent_when_settled() -> None:
    """A settled PR (merged or closed) owes no reconcile — no finding, and the
    distance is never measured."""
    called = False

    def _behind(_n: int) -> int:
        nonlocal called
        called = True
        return 7

    findings = check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: True,
        commits_behind=_behind,
        is_ancestor=lambda s: False,
    )
    assert findings == []
    assert called is False


def test_reconcile_near_miss_silent_on_non_partial() -> None:
    """Only ``partial`` remediations are scanned — a success/failed/investigation
    outcome is not a near-miss for this rule."""
    for outcome in ("success", "failed", "investigation"):
        findings = check_reconcile_near_miss(
            [_reconcile_task(f"t-{outcome}", outcome=outcome)],
            enabled=True,
            max_behind=10,
            is_settled=lambda n: False,
            commits_behind=lambda n: 7,
            is_ancestor=lambda s: False,
        )
        assert findings == []


def test_reconcile_near_miss_silent_without_pr_reference() -> None:
    """A partial summary citing no ``#NNNN`` has no PR to reconcile → no
    finding, and neither git seam is consulted."""
    settled_called = False
    behind_called = False

    def _settled(_n: int) -> bool:
        nonlocal settled_called
        settled_called = True
        return False

    def _behind(_n: int) -> int:
        nonlocal behind_called
        behind_called = True
        return 7

    findings = check_reconcile_near_miss(
        [_reconcile_task("t1", summary="Investigated churn; no PR touched.")],
        enabled=True,
        max_behind=10,
        is_settled=_settled,
        commits_behind=_behind,
        is_ancestor=lambda s: False,
    )
    assert findings == []
    assert settled_called is False
    assert behind_called is False


def test_reconcile_near_miss_silent_when_summary_empty() -> None:
    """A partial record whose ``result_summary`` is empty cannot cite a PR →
    no finding, and no git seam is consulted."""
    task = _reconcile_task("t1")
    task.result_summary = ""
    findings = check_reconcile_near_miss(
        [task],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 7,
        is_ancestor=lambda s: False,
    )
    assert findings == []


def test_reconcile_near_miss_disabled_emits_nothing() -> None:
    """Criterion 4/5 — with the master switch off the rule short-circuits and
    never consults any injected seam (no side effects)."""
    called = False

    def _settled(_n: int) -> bool:
        nonlocal called
        called = True
        return False

    findings = check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=False,
        max_behind=10,
        is_settled=_settled,
        commits_behind=lambda n: 7,
        is_ancestor=lambda s: False,
    )
    assert findings == []
    assert called is False


def test_reconcile_near_miss_no_seams_short_circuits() -> None:
    """Criterion 5 — a missing ``is_settled``/``commits_behind`` seam
    short-circuits to an empty list with no I/O (no module-level git default)."""
    assert check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        commits_behind=lambda n: 7,
    ) == []
    assert check_reconcile_near_miss(
        [_reconcile_task("t1")],
        enabled=True,
        is_settled=lambda n: False,
    ) == []


def test_reconcile_near_miss_default_ancestor_oracle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When *is_ancestor* is omitted the rule falls back to
    ``is_branch_merged_into_main`` (the ``merge-base --is-ancestor`` oracle)."""
    seen: list[str] = []

    def _fake(sha: str) -> bool:
        seen.append(sha)
        return True

    monkeypatch.setattr(audit_checks_phantom, "is_branch_merged_into_main", _fake)
    summary = f"Reconciled #3083; committed {_RECONCILE_SHA}."
    findings = check_reconcile_near_miss(
        [_reconcile_task("t1", summary=summary)],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 7,
    )
    # The landed SHA (default oracle returns True) self-extinguishes the rule.
    assert findings == []
    assert seen == [_RECONCILE_SHA]


def test_reconcile_near_miss_dedupes_pr_across_tasks() -> None:
    """Two partial tasks citing the same near-miss PR surface it once; the
    settlement and distance probes are memoized per PR."""
    settled_calls: list[int] = []
    behind_calls: list[int] = []

    findings = check_reconcile_near_miss(
        [_reconcile_task("t1"), _reconcile_task("t2")],
        enabled=True,
        max_behind=10,
        is_settled=lambda n: settled_calls.append(n) or False,
        commits_behind=lambda n: behind_calls.append(n) or 7,
        is_ancestor=lambda s: False,
    )
    assert len(findings) == 1
    assert findings[0].cites == ["t1"]
    assert settled_calls == [3083]
    assert behind_calls == [3083]


def test_reconcile_near_miss_caps_findings() -> None:
    """Distinct near-miss PRs are capped at the per-rule finding budget."""
    tasks = [
        _reconcile_task(
            f"t{i}",
            summary=f"Branch behind main on #{3000 + i} — awaiting merge.",
        )
        for i in range(MAX_FINDINGS_PER_RULE + 2)
    ]
    findings = check_reconcile_near_miss(
        tasks,
        enabled=True,
        max_behind=10,
        is_settled=lambda n: False,
        commits_behind=lambda n: 7,
        is_ancestor=lambda s: False,
    )
    assert len(findings) == MAX_FINDINGS_PER_RULE


def test_reconcile_near_miss_registered_and_summarised() -> None:
    """Criterion 4 — the rule is in the registry and named in the summary."""
    registered = {
        fn.__name__ for fn in audit_checks._registered_audit_checks()
    }
    assert "check_reconcile_near_miss" in registered
    assert "check_reconcile_near_miss" in (
        audit_checks.format_audit_checks_summary()
    )


def _is_reconcile_check_call(node: ast.AST) -> bool:
    """True for a call to ``*.check_reconcile_near_miss(...)``."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "check_reconcile_near_miss"
    )


def _is_reconcile_flag_test(test: ast.expr) -> bool:
    """True for the guard ``self.config.reconcile_near_miss_enabled``."""
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "reconcile_near_miss_enabled"
        and isinstance(test.value, ast.Attribute)
        and test.value.attr == "config"
    )


def test_reconcile_near_miss_dispatched_flag_gated_in_audit_self_model() -> None:
    """Rule 21 is dispatched from ``loop/self_audit.py::audit_self_model`` and every
    dispatch is gated by ``agent.config.reconcile_near_miss_enabled``."""
    audit_src = (
        Path(__file__).resolve().parent.parent
        / "maestro" / "loop" / "self_audit.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(audit_src)

    audit_fn = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "audit_self_model"
        ),
        None,
    )
    assert audit_fn is not None, "audit_self_model not found in self_audit.py"

    total_calls = sum(
        1 for n in ast.walk(audit_fn) if _is_reconcile_check_call(n)
    )
    flag_guards = [
        n
        for n in ast.walk(audit_fn)
        if isinstance(n, ast.If) and _is_reconcile_flag_test(n.test)
    ]
    gated_calls = sum(
        1
        for guard in flag_guards
        for n in ast.walk(guard)
        if _is_reconcile_check_call(n)
    )

    assert total_calls >= 1, (
        "check_reconcile_near_miss is registered but never dispatched in "
        "_audit_self_model — the reconcile_near_miss_enabled flag is inert"
    )
    assert gated_calls == total_calls, (
        "every check_reconcile_near_miss dispatch in _audit_self_model must "
        "be guarded by `if self.config.reconcile_near_miss_enabled:`"
    )


def _is_settlement_record_call(node: ast.AST) -> bool:
    """True for a call to the module-level ``reconcile_pr_settlement(...)``."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "reconcile_pr_settlement"
    )


def _is_settlement_record_flag_test(test: ast.expr) -> bool:
    """True for the guard ``self.config.settlement_record_reconciler_enabled``."""
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "settlement_record_reconciler_enabled"
        and isinstance(test.value, ast.Attribute)
        and test.value.attr == "config"
    )


def _is_settlement_record_flag_off_guard(stmt: ast.stmt) -> bool:
    """True for ``if not self.config.settlement_record_reconciler_enabled: return``."""
    return (
        isinstance(stmt, ast.If)
        and isinstance(stmt.test, ast.UnaryOp)
        and isinstance(stmt.test.op, ast.Not)
        and _is_settlement_record_flag_test(stmt.test.operand)
        and any(isinstance(s, ast.Return) for s in stmt.body)
    )


def _is_reconcile_settled_pr_records_call(node: ast.AST) -> bool:
    """True for a call to ``self._reconcile_settled_pr_records(...)``."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "_reconcile_settled_pr_records"
    )


def test_settlement_record_reconciler_dispatched_flag_gated_in_audit() -> None:
    """Proposal 103: ``reconcile_pr_settlement`` has exactly one dispatch site in
    ``agent.py`` — the shared ``_reconcile_settled_pr_records`` helper — and that
    helper flag-gates the dispatch with an early return on
    ``not self.config.settlement_record_reconciler_enabled``. All three drive
    faces (the per-cycle ``loop/self_audit.py::audit_self_model`` sweep, the merge/close-transition
    ``_reconcile_settled_merge_check`` drive, and the tend-pass
    ``_reconcile_settled_tend_prs`` drive) reach the reconciler *only* through
    that single helper, so disabling the flag keeps the whole path inert in
    production no matter which face calls it."""
    agent_src = (
        Path(__file__).resolve().parent.parent / "maestro" / "agent.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(agent_src)

    # Exactly one module-level ``reconcile_pr_settlement(...)`` dispatch, so the
    # flag can gate the drive in one place.
    dispatch_calls = [n for n in ast.walk(tree) if _is_settlement_record_call(n)]
    assert len(dispatch_calls) == 1, (
        "reconcile_pr_settlement must have exactly one dispatch site "
        "(_reconcile_settled_pr_records); found "
        f"{len(dispatch_calls)}"
    )

    drive_fn = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef)
            and node.name == "_reconcile_settled_pr_records"
        ),
        None,
    )
    assert drive_fn is not None, (
        "_reconcile_settled_pr_records not found in agent.py"
    )
    # The dispatch lives in the helper, guarded by a flag-off early return.
    assert any(_is_settlement_record_call(n) for n in ast.walk(drive_fn)), (
        "the reconcile_pr_settlement dispatch must live in "
        "_reconcile_settled_pr_records"
    )
    assert any(
        _is_settlement_record_flag_off_guard(stmt) for stmt in drive_fn.body
    ), (
        "_reconcile_settled_pr_records must early-return when "
        "settlement_record_reconciler_enabled is off, so disabling the flag "
        "keeps every drive face inert"
    )

    # No drive face calls the reconciler directly — every one delegates to the
    # single flag-gated helper, so no face can bypass the gate.
    audit_tree = ast.parse(
        (
            Path(__file__).resolve().parent.parent
            / "maestro" / "loop" / "self_audit.py"
        ).read_text(encoding="utf-8")
    )
    for face_name, face_tree in (
        ("audit_self_model", audit_tree),
        ("_reconcile_settled_merge_check", tree),
        ("_reconcile_settled_tend_prs", tree),
    ):
        face_fn = next(
            (
                node
                for node in ast.walk(face_tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == face_name
            ),
            None,
        )
        assert face_fn is not None, f"{face_name} not found"
        assert not any(
            _is_settlement_record_call(n) for n in ast.walk(face_fn)
        ), (
            f"{face_name} must not call reconcile_pr_settlement directly; it "
            "must delegate to the flag-gated _reconcile_settled_pr_records"
        )
        assert any(
            _is_reconcile_settled_pr_records_call(n) for n in ast.walk(face_fn)
        ), f"{face_name} must delegate to _reconcile_settled_pr_records"


# ---------------------------------------------------------------------------
# Rule 22: green_ready_handoff_prs (merge-ready owned PR never handed off)
# ---------------------------------------------------------------------------

_GREEN_READY_DIR = Path("/fake/green-ready")


def test_green_ready_handoff_fires_once_on_green_ready() -> None:
    """Criterion 1 — a merge-ready owned PR with no standdown is returned for
    exactly one ``deliver_handoff`` dispatch."""
    green_probes: list[int] = []
    standdown_probes: list[int] = []
    prs = green_ready_handoff_prs(
        [3181],
        enabled=True,
        is_green_ready=lambda n: green_probes.append(n) or True,
        has_standdown=lambda n: standdown_probes.append(n) or False,
    )
    assert prs == [3181]
    # Each oracle is consulted once for the single candidate.
    assert green_probes == [3181]
    assert standdown_probes == [3181]


def test_green_ready_handoff_suppressed_when_standdown_exists() -> None:
    """Criterion 2 — once the pr_number-keyed handoff standdown exists the PR is
    filtered out (self-extinguishing) and the readiness oracle is never even
    consulted, so ``deliver_handoff`` is never re-invoked."""

    def _boom(_n: int) -> bool:
        raise AssertionError("readiness must not be probed for a stood-down PR")

    prs = green_ready_handoff_prs(
        [3181],
        enabled=True,
        is_green_ready=_boom,
        has_standdown=lambda n: True,
    )
    assert prs == []


def test_green_ready_handoff_skips_ci_pending_or_failing() -> None:
    """Criterion 3 — a CI-pending or CI-failing owned PR reads not-green-ready,
    so it is not returned (no handoff)."""
    prs = green_ready_handoff_prs(
        [3181, 3182],
        enabled=True,
        # #3181 is green-ready; #3182 is CI-pending/failing (not ready).
        is_green_ready=lambda n: n == 3181,
        has_standdown=lambda n: False,
    )
    assert prs == [3181]


def test_green_ready_handoff_disabled_returns_empty() -> None:
    """Criterion 4 (pure surface) — ``enabled=False`` short-circuits before any
    oracle runs (no side effects)."""

    def _boom(_n: int) -> bool:
        raise AssertionError("no oracle may run when the rule is disabled")

    prs = green_ready_handoff_prs(
        [3181],
        enabled=False,
        is_green_ready=_boom,
        has_standdown=_boom,
    )
    assert prs == []


def test_green_ready_handoff_dedupes_and_sorts() -> None:
    """Duplicate owned PR numbers collapse; the result is ascending."""
    prs = green_ready_handoff_prs(
        [3182, 3181, 3182, 3181],
        enabled=True,
        is_green_ready=lambda n: True,
        has_standdown=lambda n: False,
    )
    assert prs == [3181, 3182]


def test_green_ready_handoff_ignores_nonpositive_numbers() -> None:
    """A zero/negative PR number (a malformed state) is ignored, never probed."""
    prs = green_ready_handoff_prs(
        [0, -5, 3181],
        enabled=True,
        is_green_ready=lambda n: True,
        has_standdown=lambda n: False,
    )
    assert prs == [3181]


def test_green_ready_handoff_registered_and_summarised() -> None:
    """The rule is in the deterministic registry and named in the summary."""
    registered = {
        fn.__name__ for fn in audit_checks._registered_audit_checks()
    }
    assert "green_ready_handoff_prs" in registered
    assert "green_ready_handoff_prs" in (
        audit_checks.format_audit_checks_summary()
    )


def _stand_down_rows(mem_fs: dict[str, str], data_dir: Path) -> list[dict]:
    """Parse every JSONL row in *data_dir*'s ``stand_down_verdicts.jsonl``."""
    raw = mem_fs.get(str(data_dir / "stand_down_verdicts.jsonl"))
    if raw is None:
        return []
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def test_confirm_handoff_delivery_yields_pr_keyed_row_when_actuator_persists(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 1 — after the arm fires ``deliver_handoff`` on a merge-ready
    owned PR, a row keyed to that pr_number exists in ``stand_down_verdicts.jsonl``
    when the rule returns. Here the actuator itself leaves the durable verdict
    row, so the bind reports 'delivered' (True) and does not backfill."""

    def _actuator() -> bool:
        # Simulate an actuator that leaves the durable verdict artifact behind.
        audit_checks_phantom._persist_handoff_stand_down_row(
            3181, JsonlStandDownVerdictLedger(_GREEN_READY_DIR), head_sha="deadbeef", now="t-actuator",
        )
        return True

    delivered = audit_checks_phantom.confirm_handoff_delivery(
        JsonlStandDownVerdictLedger(_GREEN_READY_DIR), 3181, _actuator,
    )
    assert delivered is True
    rows = _stand_down_rows(mem_fs, _GREEN_READY_DIR)
    # Exactly one row, keyed to the PR, left by the actuator (no backfill).
    assert [r for r in rows if r["pr"] == 3181]
    assert len(rows) == 1
    assert rows[0]["head_sha"] == "deadbeef"


def test_confirm_handoff_delivery_backfills_when_actuator_leaves_no_row(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 2 — an actuator that returns without persisting the keyed row
    triggers direct persistence of the pr_number-keyed row at zero SDK cost, and
    the bind reports False (not 'delivered') because it backfilled the artifact."""
    calls: list[bool] = []

    def _actuator() -> bool:
        # A real ``deliver_handoff`` records only the escalation-ledger standdown,
        # never a ``stand_down_verdicts.jsonl`` verdict row — so the re-read misses.
        calls.append(True)
        return True

    delivered = audit_checks_phantom.confirm_handoff_delivery(
        JsonlStandDownVerdictLedger(_GREEN_READY_DIR), 3181, _actuator, now="t-backfill",
    )
    # The actuator ran, but the bind did not report delivered — it backfilled.
    assert calls == [True]
    assert delivered is False
    rows = _stand_down_rows(mem_fs, _GREEN_READY_DIR)
    assert len(rows) == 1
    assert rows[0]["pr"] == 3181
    assert rows[0]["recorded_at"] == "t-backfill"
    # The arm carries no lap head, so the directly-persisted row's head is empty
    # (inert for ``find_stand_down`` yet still a counted owned terminal act).
    assert rows[0]["head_sha"] == ""


def test_confirm_handoff_delivery_not_invoked_for_non_ready_pr(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 3 — the firing predicate is unchanged: a CI-pending / non-merge-
    ready owned PR is not returned by ``green_ready_handoff_prs``, so the bind is
    never invoked and no ``stand_down_verdicts.jsonl`` row is produced."""

    def _boom() -> bool:
        raise AssertionError("actuator must not fire for a non-ready PR")

    prs = green_ready_handoff_prs(
        [3181],
        enabled=True,
        is_green_ready=lambda n: False,
        has_standdown=lambda n: False,
    )
    assert prs == []
    # Mirror the dispatch loop: nothing to iterate ⇒ the bind never runs.
    for pr_num in prs:  # pragma: no cover - empty by construction
        audit_checks_phantom.confirm_handoff_delivery(JsonlStandDownVerdictLedger(_GREEN_READY_DIR), pr_num, _boom)
    assert str(_GREEN_READY_DIR / "stand_down_verdicts.jsonl") not in mem_fs
    assert _stand_down_rows(mem_fs, _GREEN_READY_DIR) == []


def test_confirm_handoff_delivery_ignores_actuator_return_value(
    mem_fs: dict[str, str],
) -> None:
    """The re-read, not the actuator's word, is the ground truth: an actuator that
    returns ``False`` (an idempotent no-op) still yields a backfilled keyed row."""
    delivered = audit_checks_phantom.confirm_handoff_delivery(
        JsonlStandDownVerdictLedger(_GREEN_READY_DIR), 3181, lambda: False, now="t",
    )
    assert delivered is False
    rows = _stand_down_rows(mem_fs, _GREEN_READY_DIR)
    assert len(rows) == 1
    assert rows[0]["pr"] == 3181


def test_persist_handoff_stand_down_row_skips_non_positive_pr(
    mem_fs: dict[str, str],
) -> None:
    """A non-positive PR carries no key to match on, so nothing is written."""
    audit_checks_phantom._persist_handoff_stand_down_row(0, JsonlStandDownVerdictLedger(_GREEN_READY_DIR))
    audit_checks_phantom._persist_handoff_stand_down_row(-3, JsonlStandDownVerdictLedger(_GREEN_READY_DIR))
    assert str(_GREEN_READY_DIR / "stand_down_verdicts.jsonl") not in mem_fs


def test_pr_keyed_stand_down_row_count_reader(mem_fs: dict[str, str]) -> None:
    """The re-read reader counts verdict rows by PR head-agnostically, ignores a
    release row / other PR, tolerates a corrupted tail, and rejects a bool PR."""
    path = str(_GREEN_READY_DIR / "stand_down_verdicts.jsonl")
    mem_fs[path] = "\n".join([
        "",  # blank line (skipped)
        "not json",
        json.dumps(["not", "a", "dict"]),
        json.dumps({"pr": True, "head_sha": "x", "recorded_at": "t"}),
        json.dumps({"pr": 9999, "released_at": "t"}),  # release row (no verdict)
        json.dumps({"pr": 3181, "head_sha": "", "recorded_at": "t"}),
        json.dumps({"pr": 3181, "head_sha": "abc", "recorded_at": "t2"}),
    ]) + "\n"
    backend = JsonlStandDownVerdictLedger(_GREEN_READY_DIR)
    assert audit_checks_phantom._pr_keyed_stand_down_row_count(3181, backend) == 2
    # A PR with only a release row (no ``recorded_at`` verdict) counts zero.
    assert audit_checks_phantom._pr_keyed_stand_down_row_count(9999, backend) == 0
    assert audit_checks_phantom._pr_keyed_stand_down_row_count(3182, backend) == 0
    assert audit_checks_phantom._pr_keyed_stand_down_row_count(0, backend) == 0


def test_pr_keyed_stand_down_row_count_missing_file(
    mem_fs: dict[str, str],
) -> None:
    """An absent ledger reads as zero rows."""
    backend = JsonlStandDownVerdictLedger(_GREEN_READY_DIR)
    assert audit_checks_phantom._pr_keyed_stand_down_row_count(3181, backend) == 0


def test_pr_keyed_stand_down_row_count_oserror(mem_fs: dict[str, str]) -> None:
    """An ``OSError`` while reading the ledger degrades to zero rows (no crash)."""
    path = str(_GREEN_READY_DIR / "stand_down_verdicts.jsonl")
    mem_fs[path] = "content"  # exists so path.exists() is True
    backend = JsonlStandDownVerdictLedger(_GREEN_READY_DIR)
    with patch("builtins.open", side_effect=OSError("disk error")):
        assert audit_checks_phantom._pr_keyed_stand_down_row_count(3181, backend) == 0


def _is_green_ready_call(node: ast.AST) -> bool:
    """True for a call to ``*.green_ready_handoff_prs(...)``."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "green_ready_handoff_prs"
    )


def _is_green_ready_flag_test(test: ast.expr) -> bool:
    """True for the guard ``self.config.green_ready_handoff_enabled``."""
    return (
        isinstance(test, ast.Attribute)
        and test.attr == "green_ready_handoff_enabled"
        and isinstance(test.value, ast.Attribute)
        and test.value.attr == "config"
    )


def test_green_ready_handoff_dispatched_flag_gated_in_audit_self_model() -> None:
    """Rule 22 is dispatched from ``loop/self_audit.py::audit_self_model`` and every
    dispatch is gated by ``agent.config.green_ready_handoff_enabled``."""
    audit_src = (
        Path(__file__).resolve().parent.parent
        / "maestro" / "loop" / "self_audit.py"
    ).read_text(encoding="utf-8")
    tree = ast.parse(audit_src)

    audit_fn = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "audit_self_model"
        ),
        None,
    )
    assert audit_fn is not None, "audit_self_model not found in self_audit.py"

    total_calls = sum(
        1 for n in ast.walk(audit_fn) if _is_green_ready_call(n)
    )
    flag_guards = [
        n
        for n in ast.walk(audit_fn)
        if isinstance(n, ast.If) and _is_green_ready_flag_test(n.test)
    ]
    gated_calls = sum(
        1
        for guard in flag_guards
        for n in ast.walk(guard)
        if _is_green_ready_call(n)
    )

    assert total_calls >= 1, (
        "green_ready_handoff_prs is registered but never dispatched in "
        "_audit_self_model — the green_ready_handoff_enabled flag is inert"
    )
    assert gated_calls == total_calls, (
        "every green_ready_handoff_prs dispatch in _audit_self_model must "
        "be guarded by `if self.config.green_ready_handoff_enabled:`"
    )
