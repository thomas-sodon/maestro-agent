"""Self-audit actuators - finding routing, orphaned-cure retire,
handoff and refutation delivery (``maestro/loop/self_audit.py``);
split out of ``tests/test_agent_lifecycle.py``.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from maestro.memory import EvolutionPlan, TaskRecord, VersionRecord
from maestro.vcs import PrMergeState

# ──────────────────────────────────────────────────────────────────────
# Audit findings reach events.jsonl only (the directive bridge is retired)
# ──────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_audit_finding_reaches_events_only(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """A finding is journalled as an ``audit_observation`` event; it leaves
    ``self_model.json`` byte-identical (#4754) and logs no
    ``audit_directive_bridge`` activation row."""
    from maestro.audit_checks import AuditFinding

    agent = make_agent()
    agent.consciousness.load_self_model()  # seed, as startup does
    model_path = str(agent.config.memory_dir / "self_model.json")
    before = mem_fs[model_path]
    finding = AuditFinding(
        kind="undeclared_limitation",
        statement="Error pattern 'timeout' recurred 4 times.",
        cites=["t1", "t2"],
        rule="repeated_error_without_limitation",
    )

    with patch(
        "maestro.audit_checks.check_evolution_impact_reviews", return_value=[finding],
    ):
        await agent._audit_self_model(iteration=1)

    assert mem_fs[model_path] == before
    entries = agent.journal.read_events_by_type("audit_observation")
    assert any("[undeclared_limitation]" in e.content for e in entries)
    assert _narration_activation_rows(
        agent, mem_fs, gate="audit_directive_bridge",
    ) == []


def _overdue_version(
    version_id: str = "v_overdue",
    commit_sha: str = "deadbeefcafe0000",
    quality_gate_pass: bool = True,
) -> VersionRecord:
    """A VersionRecord merged long ago — past any impact-review cutoff."""
    return VersionRecord(
        version_id=version_id,
        plan_id="ep_old",
        plan_title="Ancient evolution",
        commit_sha=commit_sha,
        merged_at="2020-01-01T00:00:00+00:00",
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


@pytest.mark.asyncio
async def test_audit_self_model_surfaces_overdue_impact_review(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """An overdue, never-revisited VersionRecord surfaces as an
    ``unreviewed_evolution`` finding in the journal."""
    agent = make_agent()
    agent.memory.record_version(_overdue_version())


    await agent._audit_self_model(iteration=1)

    entries = agent.journal.read_recent_events(20)
    assert any(
        isinstance(e.content, str)
        and "[unreviewed_evolution]" in e.content
        and "v_overdue" in e.content
        for e in entries
    )


@pytest.mark.asyncio
async def test_audit_self_model_clipped_impact_review_stays_unrecorded(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """Regression #4099: a rule-9 finding clipped off the cycle cap by later
    prepend rules must not be marked surfaced — only the surviving version is
    recorded, and the clipped one re-surfaces next cycle."""
    from maestro.audit_checks import MAX_FINDINGS_PER_RULE, AuditFinding

    agent = make_agent()
    agent.config.orphaned_cure_enabled = True
    agent.memory.record_version(_overdue_version("v_a", commit_sha="aaaa0000"))
    agent.memory.record_version(_overdue_version("v_b", commit_sha="bbbb0000"))

    orphaned = [
        AuditFinding(
            kind="unmerged_work",
            statement=f"Cure plan ep_{i} unmerged.",
            cites=[f"ep_{i}"],
            rule="orphaned_cure",
        )
        # Rule 11 at its real per-rule cap; with one later-prepended rule-18
        # finding the prepends clip one of the two rule-9 findings off the
        # cycle cap.
        for i in range(MAX_FINDINGS_PER_RULE)
    ]
    drought = [
        AuditFinding(
            kind="owned_act_drought",
            statement="Zero owned terminal acts; perform one.",
            cites=["ep_x"],
            rule="owned_act_drought",
        ),
    ]
    agent.config.owned_act_drought_enabled = True

    with patch("maestro.audit_checks_phantom.check_orphaned_cure",
               return_value=orphaned), \
            patch.object(agent, "_owned_act_drought_findings",
                         return_value=drought):
        await agent._audit_self_model(iteration=1)

    first = agent.memory.get_most_recent_audit()
    first_impact = [
        f for f in first.findings if f.kind == "unreviewed_evolution"
    ]
    assert len(first_impact) == 1
    survivor = first_impact[0].cites[0]
    assert agent.impact_review_surfaced.load() == {survivor}
    (clipped,) = {"v_a", "v_b"} - {survivor}

    with patch("maestro.audit_checks_phantom.check_orphaned_cure", return_value=[]):
        await agent._audit_self_model(iteration=2)

    second = agent.memory.get_most_recent_audit()
    impact = [f for f in second.findings if f.kind == "unreviewed_evolution"]
    assert len(impact) == 1
    assert impact[0].cites == [clipped]
    entries = agent.journal.read_events_by_type("audit_observation")
    assert any(
        "[unreviewed_evolution]" in e.content and clipped in e.content
        for e in entries
    )
    recorded = agent.impact_review_surfaced.load()
    assert recorded == {"v_a", "v_b"}
    persisted_cites = {
        c
        for r in agent.memory._audit_history.load_all()
        for f in r.findings
        if f.kind == "unreviewed_evolution"
        for c in f.cites
    }
    assert recorded <= persisted_cites


@pytest.mark.asyncio
async def test_audit_self_model_impact_review_disabled(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """With ``audit_impact_review_enabled=False`` the rule never runs even
    when an overdue version exists."""
    agent = make_agent()
    agent.config.audit_impact_review_enabled = False
    agent.memory.record_version(_overdue_version())


    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        await agent._audit_self_model(iteration=1)

    entries = agent.journal.read_events_by_type("audit_observation")
    assert not any("[unreviewed_evolution]" in e.content for e in entries)


def _phantom_remediation_task(
    pr_number: int = 2376, task_id: str = "t_phantom",
) -> TaskRecord:
    """A remediation stamped not-landed (the stamp-gate downgrade note)."""
    return TaskRecord(
        task_id=task_id,
        goal=f"Remediate PR #{pr_number}: Fix the widget",
        plan=[],
        outcome="partial",  # type: ignore[arg-type]
        result_summary=(
            f"Resolved on branch, awaiting tend push — PR #{pr_number} "
            f"not yet landed (merge blocker: BEHIND_MAIN)."
        ),
        errors=[],
        duration_secs=1.0,
        timestamp="2026-06-01T00:00:00Z",
    )


def _implemented_cure_plan(plan_id: str = "ep_cure") -> EvolutionPlan:
    """An ``implemented``-but-unmerged evolution plan (a built, opened cure)."""
    return EvolutionPlan(
        plan_id=plan_id,
        title="Add the cure",
        category="capability",
        rationale="r",
        proposed_changes=["x"],
        files_affected=["maestro/x.py"],
        expected_impact="none",
        status="implemented",
    )


@pytest.mark.asyncio
async def test_audit_self_model_surfaces_orphaned_cure(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """An aged ``implemented``-but-unmerged plan coexisting with remediation
    laps surfaces an ``unmerged_work`` finding in the journal."""
    agent = make_agent()
    agent.memory.save_evolution_plan(_implemented_cure_plan())
    agent.memory.record_task(_phantom_remediation_task())
    # Pre-seed the first-seen sidecar so the plan reads as aged (age = 5 - 0).
    mem_fs[str(agent.config.memory_dir / "orphaned_cure_first_seen.json")] = (
        json.dumps({"ep_cure": 0})
    )


    # Isolate rule 11: silence the legacy combiner and rule 9.
    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        agent.config.audit_impact_review_enabled = False
        await agent._audit_self_model(iteration=5)

    entries = agent.journal.read_recent_events(20)
    assert any(
        isinstance(e.content, str)
        and "[unmerged_work]" in e.content
        and "ep_cure" in e.content
        for e in entries
    )


@pytest.mark.asyncio
async def test_audit_self_model_orphaned_cure_disabled(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """With ``orphaned_cure_enabled=False`` the rule never runs even when an
    aged implemented cure coexists with remediation laps."""
    agent = make_agent()
    agent.config.orphaned_cure_enabled = False
    # Silence the other git-touching audit rules so the phantom task we use as
    # a remediation lap does not reach the real git-merge-truth subprocess.
    agent.config.audit_impact_review_enabled = False
    agent.memory.save_evolution_plan(_implemented_cure_plan())
    agent.memory.record_task(_phantom_remediation_task())
    mem_fs[str(agent.config.memory_dir / "orphaned_cure_first_seen.json")] = (
        json.dumps({"ep_cure": 0})
    )


    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        await agent._audit_self_model(iteration=5)

    entries = agent.journal.read_events_by_type("audit_observation")
    assert not any("[unmerged_work]" in e.content for e in entries)


def _seed_conflicted_cure(agent, mem_fs) -> None:  # type: ignore[no-untyped-def]
    """Seed an aged implemented cure with tend-confirmed conflict evidence."""
    from maestro.messaging import MessageStore

    agent.memory.save_evolution_plan(_implemented_cure_plan())
    agent.memory.update_plan_status(
        "ep_cure",
        "implemented",
        pr_url="https://github.com/o/r/pull/1",
        last_conflict_resolution_attempt_at="2026-01-01T00:00:00+00:00",
    )
    # Pre-seed the first-seen sidecar so the cure reads as far past the
    # default retire ceiling of 30 cycles (age = 40 - 0).
    mem_fs[str(agent.config.memory_dir / "orphaned_cure_first_seen.json")] = (
        json.dumps({"ep_cure": 0})
    )
    # Proposal 091: the sweep now gates retirement on a delivered disposition,
    # which needs a real message store and a PR-comment poster. Wire both so the
    # sweep can retire; ``make_agent`` leaves ``message_store`` None and the real
    # ``comment_issue`` would shell out to ``gh``. The failure test overrides
    # ``comment_issue`` to a failing post.
    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.evolution._host.comment_issue = MagicMock(return_value=True)


@pytest.mark.asyncio
async def test_audit_self_model_retires_orphaned_cure(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """With both rule-11 flags on, an aged conflict-evidenced implemented cure
    is retired at the audit dispatch after its disposition is delivered — a PR
    comment, a message to Thomas, and a standdown — and the retirement is
    journaled."""
    from maestro.escalation_bridge import has_standdown

    agent = make_agent()
    _seed_conflicted_cure(agent, mem_fs)

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        agent.config.audit_impact_review_enabled = False
        await agent._audit_self_model(iteration=40)

    reloaded = agent.memory.get_plan("ep_cure")
    assert reloaded is not None
    assert reloaded.status == "obsolete"
    # The disposition was delivered before retirement: a PR comment posted, a
    # close-or-keep message reached Thomas, and a standdown was recorded.
    agent.evolution._host.comment_issue.assert_called_once()
    assert agent.evolution._host.comment_issue.call_args.args[0] == 1
    disposition = [
        m for m in agent.message_store.get_recent()
        if m.message_id == "disposition-1"
    ]
    assert len(disposition) == 1
    assert has_standdown(agent.escalation_standdowns, 1) is True
    entries = agent.journal.read_recent_events(20)
    assert any(
        e.triggered_by == "orphaned_cure_retire"
        and isinstance(e.content, str)
        and "ep_cure" in e.content
        for e in entries
    )


@pytest.mark.asyncio
async def test_audit_self_model_leaves_cure_when_disposition_fails(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """When the PR-comment post fails, delivery is fail-closed: the cure is left
    ``implemented`` (tend keeps servicing it), no message or standdown lands, and
    nothing is journaled."""
    from maestro.escalation_bridge import has_standdown

    agent = make_agent()
    _seed_conflicted_cure(agent, mem_fs)
    # The host cannot post the disposition comment → deliver_disposition returns
    # False → the sweep refuses to retire.
    agent.evolution._host.comment_issue = MagicMock(return_value=False)

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        agent.config.audit_impact_review_enabled = False
        await agent._audit_self_model(iteration=40)

    reloaded = agent.memory.get_plan("ep_cure")
    assert reloaded is not None
    assert reloaded.status == "implemented"
    # Fail-closed: nothing durable was written and nothing journaled.
    assert agent.message_store.get_recent() == []
    assert has_standdown(agent.escalation_standdowns, 1) is False
    entries = agent.journal.read_recent_events(20)
    assert not any(
        e.triggered_by == "orphaned_cure_retire" for e in entries
    )


@pytest.mark.asyncio
async def test_audit_self_model_skips_retire_when_pr_url_missing(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """A retire candidate with no PR URL has no delivery path: the closure
    refuses (returns False) and the plan is left implemented."""
    from maestro.messaging import MessageStore

    agent = make_agent()
    agent.memory.save_evolution_plan(_implemented_cure_plan())
    # Aged and conflict-evidenced, but no ``pr_url`` — the delivery closure
    # short-circuits on ``not plan.pr_url``.
    agent.memory.update_plan_status(
        "ep_cure",
        "implemented",
        last_conflict_resolution_attempt_at="2026-01-01T00:00:00+00:00",
    )
    mem_fs[str(agent.config.memory_dir / "orphaned_cure_first_seen.json")] = (
        json.dumps({"ep_cure": 0})
    )
    agent.message_store = MessageStore(agent.config.memory_dir)

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        agent.config.audit_impact_review_enabled = False
        await agent._audit_self_model(iteration=40)

    reloaded = agent.memory.get_plan("ep_cure")
    assert reloaded is not None
    assert reloaded.status == "implemented"
    assert agent.message_store.get_recent() == []


@pytest.mark.asyncio
async def test_audit_self_model_skips_retire_when_pr_url_unparseable(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """A retire candidate whose PR URL cannot be parsed refuses retirement: the
    closure catches the ValueError and returns False, leaving the plan
    implemented and never posting a comment."""
    from maestro.messaging import MessageStore

    agent = make_agent()
    agent.memory.save_evolution_plan(_implemented_cure_plan())
    agent.memory.update_plan_status(
        "ep_cure",
        "implemented",
        pr_url="https://github.com/o/r/pull/not-a-number",
        last_conflict_resolution_attempt_at="2026-01-01T00:00:00+00:00",
    )
    mem_fs[str(agent.config.memory_dir / "orphaned_cure_first_seen.json")] = (
        json.dumps({"ep_cure": 0})
    )
    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.evolution._host.comment_issue = MagicMock(return_value=True)

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        agent.config.audit_impact_review_enabled = False
        await agent._audit_self_model(iteration=40)

    reloaded = agent.memory.get_plan("ep_cure")
    assert reloaded is not None
    assert reloaded.status == "implemented"
    # Unparseable URL → no delivery attempted, so no comment posted.
    agent.evolution._host.comment_issue.assert_not_called()


@pytest.mark.asyncio
async def test_audit_self_model_retire_flag_off_leaves_cure(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """With ``orphaned_cure_retire_enabled=False`` the dispose never fires."""
    agent = make_agent()
    agent.config.orphaned_cure_retire_enabled = False
    _seed_conflicted_cure(agent, mem_fs)

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        agent.config.audit_impact_review_enabled = False
        await agent._audit_self_model(iteration=40)

    reloaded = agent.memory.get_plan("ep_cure")
    assert reloaded is not None
    assert reloaded.status == "implemented"
    entries = agent.journal.read_recent_events(20)
    assert not any(
        e.triggered_by == "orphaned_cure_retire" for e in entries
    )


@pytest.mark.asyncio
async def test_audit_self_model_retire_requires_rule_master_switch(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """With ``orphaned_cure_enabled=False`` the dispose never fires even when
    the retire flag itself is on — the actuator lives inside rule 11's block."""
    agent = make_agent()
    agent.config.orphaned_cure_enabled = False
    agent.config.orphaned_cure_retire_enabled = True
    _seed_conflicted_cure(agent, mem_fs)

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        agent.config.audit_impact_review_enabled = False
        await agent._audit_self_model(iteration=40)

    reloaded = agent.memory.get_plan("ep_cure")
    assert reloaded is not None
    assert reloaded.status == "implemented"
    entries = agent.journal.read_recent_events(20)
    assert not any(
        e.triggered_by == "orphaned_cure_retire" for e in entries
    )


def _evolve_pr_state(number: int, head_ref: str) -> PrMergeState:
    """A minimal open ``maestro/evolve/*`` PR state for the readiness tests."""
    return PrMergeState(
        number=number, head_ref=head_ref, title="t", body="b", state="OPEN",
        mergeable="MERGEABLE", merge_state_status="CLEAN",
        review_decision="", created_at="", updated_at="", url="",
    )


def _handoff_messages(agent, pr_number):  # type: ignore[no-untyped-def]
    """Merge-or-close handoff messages delivered for *pr_number*."""
    from maestro.messaging import MessageStore

    prefix = f"handoff-{pr_number}-"
    return [
        m for m in MessageStore(agent.config.memory_dir).get_recent()
        if m.message_id.startswith(prefix)
    ]


@pytest.mark.asyncio
async def test_green_ready_handoff_delivers_when_flag_on(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """Criterion 1/4 — with ``green_ready_handoff_enabled`` on, an owned,
    git-unlanded, merge-ready PR (``observe_pr_readiness`` reads
    ``ready_and_waiting``) with no standdown records a ``pr_number``-keyed
    standdown and delivers exactly one merge-or-close message via the existing
    ``deliver_handoff`` actuator — the earliest handoff path.

    Delivery-truth bind: the arm's 'delivered' truth binds to a re-read of the
    ``pr_number``-keyed ``stand_down_verdicts.jsonl`` row. ``deliver_handoff``
    records only the escalation-ledger standdown, never that verdict row, so the
    bind backfills it directly and stamps ``handoff_row_persisted`` (not
    ``handoff``) — the honest signal that the actuator left no artifact."""
    from maestro.audit_checks_phantom import (
        _pr_keyed_stand_down_row_count,
    )
    from maestro.escalation_bridge import has_standdown

    agent = make_agent()
    _silence_git_audit_rules(agent)
    agent.config.green_ready_handoff_enabled = True
    host = MagicMock()
    host.get_open_evolution_pr_states.return_value = {
        "maestro/evolve/p31": _evolve_pr_state(3181, "maestro/evolve/p31"),
    }
    agent.evolution._host = host  # type: ignore[attr-defined]
    agent.observe_pr_readiness = MagicMock(  # type: ignore[method-assign]
        return_value=MagicMock(ready_and_waiting=True),
    )

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        await agent._audit_self_model(iteration=1)

    assert has_standdown(agent.escalation_standdowns, 3181) is True
    delivered = _handoff_messages(agent, 3181)
    assert len(delivered) == 1
    assert "#3181" in delivered[0].content
    # Delivery-truth bind: a pr_number-keyed stand_down_verdicts.jsonl row is on
    # disk when the rule returns — the durable artifact narration cannot author.
    assert _pr_keyed_stand_down_row_count(3181, agent.stand_down_verdicts) == 1
    # Actuation telemetry: the bind backfilled the row deliver_handoff left out,
    # so the row is ``handoff_row_persisted`` rather than ``handoff``.
    acts = _narration_activation_rows(
        agent, mem_fs, gate="green_ready_handoff",
    )
    assert len(acts) == 1
    assert acts[0]["action"] == "handoff_row_persisted"
    assert acts[0]["detail"] == "pr=#3181"
    # Deed ledger: the fired forced arm records exactly one HANDOFF_DELIVERED
    # deed keyed to the handed-off PR.
    from maestro import deed_ledger

    deeds = deed_ledger.recent_deeds(agent.config.memory_dir, n=10)
    assert len(deeds) == 1
    assert deeds[0].deed_type == deed_ledger.DeedType.HANDOFF_DELIVERED.value
    assert deeds[0].pr_number == 3181


@pytest.mark.asyncio
async def test_green_ready_handoff_skipped_when_flag_off(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """Criterion 4 — with the flag off, ``_audit_self_model`` never dispatches
    rule 22: no standdown, no message, and the readiness chokepoint is never
    consulted (even one that WOULD hand off must not be read)."""
    from maestro.escalation_bridge import has_standdown

    agent = make_agent()
    _silence_git_audit_rules(agent)
    # _silence_git_audit_rules already sets this False; restate the precondition.
    agent.config.green_ready_handoff_enabled = False
    host = MagicMock()
    host.get_open_evolution_pr_states.return_value = {
        "maestro/evolve/p31": _evolve_pr_state(3181, "maestro/evolve/p31"),
    }
    agent.evolution._host = host  # type: ignore[attr-defined]
    agent.observe_pr_readiness = MagicMock(  # type: ignore[method-assign]
        return_value=MagicMock(ready_and_waiting=True),
    )

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        await agent._audit_self_model(iteration=1)

    assert has_standdown(agent.escalation_standdowns, 3181) is False
    assert _handoff_messages(agent, 3181) == []
    agent.observe_pr_readiness.assert_not_called()
    # Flag off is the no-op branch: no handoff fired, so no deed recorded.
    from maestro import deed_ledger

    assert deed_ledger.count_deeds(agent.config.memory_dir) == 0


@pytest.mark.asyncio
async def test_green_ready_handoff_ci_pending_no_delivery(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """Criterion 3 — a CI-pending/failing owned PR reads not-``ready_and_waiting``,
    so rule 22 hands nothing off even with the flag on: no message, no
    escalation-ledger standdown, and no ``stand_down_verdicts.jsonl`` row."""
    from maestro.audit_checks_phantom import (
        _pr_keyed_stand_down_row_count,
    )
    from maestro.escalation_bridge import has_standdown

    agent = make_agent()
    _silence_git_audit_rules(agent)
    agent.config.green_ready_handoff_enabled = True
    host = MagicMock()
    host.get_open_evolution_pr_states.return_value = {
        "maestro/evolve/p31": _evolve_pr_state(3181, "maestro/evolve/p31"),
    }
    agent.evolution._host = host  # type: ignore[attr-defined]
    # Not merge-ready — CI is still pending / failing.
    agent.observe_pr_readiness = MagicMock(  # type: ignore[method-assign]
        return_value=MagicMock(ready_and_waiting=False),
    )

    with patch("maestro.audit_checks.check_evolution_impact_reviews", return_value=[]):
        await agent._audit_self_model(iteration=1)

    assert has_standdown(agent.escalation_standdowns, 3181) is False
    assert _handoff_messages(agent, 3181) == []
    assert _pr_keyed_stand_down_row_count(3181, agent.stand_down_verdicts) == 0
    # Not-merge-ready is the skip branch: no handoff fired, so no deed recorded.
    from maestro import deed_ledger

    assert deed_ledger.count_deeds(agent.config.memory_dir) == 0


def _narration_activation_rows(agent, mem_fs, gate=None):  # type: ignore[no-untyped-def]
    """Narration→action gate-activation rows persisted for *agent* (proposal 090).

    When *gate* is given, only rows whose ``gate`` matches are returned.
    """
    raw = mem_fs.get(
        str(agent.config.memory_dir / "gate_activations.jsonl"),
    )
    if not raw:
        return []
    rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if gate is not None:
        rows = [r for r in rows if r.get("gate") == gate]
    return rows


# ──────────────────────────────────────────────────────────────────────
# Ungrounded-question-closure rule 16 (proposal 088 Phase 1)
# ──────────────────────────────────────────────────────────────────────


def _silence_git_audit_rules(agent) -> None:  # type: ignore[no-untyped-def]
    """Disable the git-keyed audit rules dispatched alongside the rules under test."""
    agent.config.audit_impact_review_enabled = False
    agent.config.orphaned_cure_enabled = False
    # Rule 22 (green_ready_handoff) ships default-*on* (its veto-proof handoff
    # lever must not depend on intention), so it is silenced here explicitly so the rules-under-test do not also
    # trip an unrelated merge-ready-PR handoff.
    agent.config.green_ready_handoff_enabled = False
