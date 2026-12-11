"""Mechanical self-audit sweep carved out of ``maestro.agent`` (proposal 147).

Holds the zero-SDK self-audit phase body formerly at
``MaestroAgent._audit_self_model``: it runs the :mod:`maestro.audit_checks`
rule registry, then the unwinnable-race, orphaned-cure
and owed-act give-up arms, and records the
:class:`~maestro.audit_checks.AuditResult`. It is one concern with one entry
point (``_phase_audit_self_model``), so it moves intact to keep
``maestro/agent.py`` within its source budget.

The extraction is behaviour-preserving: the same body, the same call order,
the same effects — only the receiver changed from ``self`` to a first
positional ``agent`` argument, matching
:func:`maestro.loop.lifecycle.teardown_task_run`. ``MaestroAgent`` keeps a
one-line ``_audit_self_model`` delegator. Every module global the body reads
is imported from its defining module, so a test patches it as
``maestro.loop.self_audit.<name>``.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from maestro import audit_checks, audit_checks_phantom, audit_checks_settlement, deed_ledger
from maestro.escalation_bridge import (
    UnlandedCureHandoff,
    deliver_handoff_cfg,
    deliver_retirement_disposition,
    deliver_unwinnable_race,
    has_standdown,
)
from maestro.loop.owed_act_binding import make_disposal_offer_recorder, owed_act_binding
from maestro.memory import AuditResult, EvolutionPlan
from maestro.pr_facts import Salvage
from maestro.remediation_tracker import measure_unwinnable_race_re_entries
from maestro.standdown_validity import StanddownClaim
from maestro.vcs import VCSError

if TYPE_CHECKING:
    from maestro.agent import MaestroAgent

logger = logging.getLogger("maestro")

# Trailing ``task_history.jsonl`` window scanned by the proposal 099 step 8
# unwinnable-race actuator. Wider than the 20-task audit tail so a genuinely
# stuck PR whose remediation laps interleave with other work still accumulates
# enough same-base re-entries to reach the threshold; 50 records is that
# wider window, sized on its own terms rather than borrowed from another
# lookback. Widening only ever raises a lineage's re-entry count, and the
# per-PR settled-filter plus message-thread idempotency keep the actuator's
# output identical — one heads-up per still-open, over-threshold PR.
_UNWINNABLE_RACE_TASK_WINDOW = 50


async def audit_self_model(agent: MaestroAgent, iteration: int) -> None:
    """Mechanical self-audit — cross-check git, ledger and plan facts.

    Runs the deterministic rules in :mod:`maestro.audit_checks` over
    the last 20 tasks plus git, ledger and plan-store facts. For each finding, records
    an ``audit_observation`` journal event (an operational record, kept
    out of the journal's inner-thought narrative); it makes no self-model
    write (#4754). The :class:`AuditResult` is persisted to
    ``audit_history.jsonl`` — zero-finding cycles are still recorded
    so "last audit found nothing" is an observable signal.

    No SDK calls. Exceptions propagate to :meth:`run_loop`'s crash
    boundary — a rule bug or I/O error is a real defect that must
    surface (fail-loud), not be swallowed.
    """
    tasks = agent.memory.get_recent_tasks(20)

    # Standing settlement reconciler (proposal 097). Computed once, ahead
    # of the rule dispatch, so one settled set reaches the orphaned-cure rule,
    # which skips a settled PR before its first-seen touch so the finding
    # self-extinguishes, and the settlement record reconciler drive, which
    # reconciles each settled PR's records. Gated by the (default-on)
    # ``[audit] settlement_reconciler_enabled`` switch:
    # flag off ⇒ ``frozenset()`` everywhere ⇒ byte-identical pre-097 output.
    settled_prs: frozenset[int] = frozenset()
    if agent.config.settlement_reconciler_enabled:
        settled_prs = audit_checks_settlement.reconcile_settled_verdicts(
            agent.config.memory_dir, 20, iteration,
            is_pr_settled=agent.is_pr_settled,
            backend=agent.settled_verdicts,
        )

    # The ten self-claim rules were retired with the priced reflection
    # (proposal 169 step 2); every surviving rule prepends below.
    findings: list[audit_checks.AuditFinding] = []

    # Rule 9 (impact review) needs the version archive + data dir. Prepend its findings and re-clip to the cycle
    # cap so they sit early; later prepend rules can still clip them, so
    # the surfaced mark is written only after the final clip (below the
    # ``append_audit_result`` persist) for findings that survived — a
    # clipped version stays unrecorded and re-surfaces next cycle.
    if agent.config.audit_impact_review_enabled:
        impact_findings = audit_checks.check_evolution_impact_reviews(
            agent.memory.get_recent_versions(
                agent.config.audit_impact_review_window,
            ),
            agent.memory.get_recent_tasks(30),
            agent.impact_review_surfaced,
            max_age_days=agent.config.audit_impact_review_after_days,
            review_window=agent.config.audit_impact_review_window,
            enabled=agent.config.audit_impact_review_enabled,
        )
        if impact_findings:
            findings = (impact_findings + list(findings))[
                : audit_checks.MAX_FINDINGS_PER_CYCLE
            ]

    # ``settled_prs`` is computed once (proposal 097) and reused here by the
    # orphaned-cure rule — one reconciler call, one settled set.
    # Rule 11 (orphaned cure) needs the plan archive + data dir + the audit iteration to measure
    # plan age in cycles via its first-seen sidecar. It turns the
    # unlanded-PR lens inward: an own ``implemented``-but-unmerged cure left
    # to rot while the remediations it would eliminate keep being lapped.
    # Prepend + re-clip like rules 9/10 so a surfaced orphaned cure reliably
    # survives the per-cycle findings cap.
    if agent.config.orphaned_cure_enabled:
        orphaned_findings = audit_checks_phantom.check_orphaned_cure(
            agent.memory.get_all_plans(),
            tasks,
            agent.orphaned_cure,
            iteration,
            age_cycles=agent.config.orphaned_cure_age_cycles,
            enabled=agent.config.orphaned_cure_enabled,
            settled_prs=settled_prs,
        )
        if orphaned_findings:
            findings = (orphaned_findings + list(findings))[
                : audit_checks.MAX_FINDINGS_PER_CYCLE
            ]
        # Rule 11's dispose complement — the mechanical retire actuator.
        # Runs after ``check_orphaned_cure`` because the check seeds and
        # prunes the first-seen map the sweep measures age against — the same
        # ``agent.orphaned_cure`` backend, so the sweep reads the freshly
        # pruned/touched map whether it lives in the JSON sidecar or state.db.
        # Retires (mark_plan_obsolete via fire_and_capture) each
        # ``implemented`` cure past the retire ceiling whose PR tend has
        # directly observed as CONFLICTING; the PR itself stays open.
        if agent.config.orphaned_cure_retire_enabled:
            first_seen = agent.orphaned_cure.load()

            def _deliver_disposition(plan: EvolutionPlan) -> bool:
                # Refuse retirement (return False → sweep leaves the plan
                # ``implemented``) without a real delivery path: no message
                # store, no PR URL, or an unparseable one. Otherwise deliver
                # the close-or-keep disposition to the PR and Thomas and
                # record the standdown; only a delivered (or already-recorded)
                # disposition permits the retirement.
                if agent.message_store is None or not plan.pr_url:
                    return False
                try:
                    pr_number = agent.evolution._pr_number_from_url(
                        plan.pr_url,
                    )
                except ValueError:
                    return False
                return deliver_retirement_disposition(
                    agent.config.memory_dir,
                    pr_number,
                    backend=agent.escalation_standdowns,
                    plan_title=plan.title,
                    pr_url=plan.pr_url,
                    comment_poster=agent.evolution.code_host.comment_issue,
                    message_store=agent.message_store,
                )

            def _salvage_permits_retire(plan: EvolutionPlan) -> bool:
                # Salvage veto (proposal 094): behind
                # ``salvage_before_disengage_enabled`` (default-off), route
                # this last autonomous PR-backing-work retirement through the
                # same ``assess_pr_salvage`` oracle the stand-down writers
                # honor. Refuse (return False → the sweep leaves the plan
                # ``implemented``) only when the plan backs an open own PR
                # that reads ``SALVAGE_AND_LAND`` — a code-clearable blocker
                # remains on non-disposable work, so the loop must reconcile
                # and land it, not throw it away. Flag off ⇒ always permit
                # (today's behavior). An absent/unparseable PR URL protects
                # nothing, and a PR absent from a *confirmed* open-owned
                # snapshot is closed or merged (its plan is genuinely dead),
                # so both permit. A failed listing confirms nothing, so it
                # vetoes (#4107). Only an open, salvageable PR vetoes.
                if not agent.config.salvage_before_disengage_enabled:
                    return True
                if not plan.pr_url:
                    return True
                try:
                    pr_number = agent.evolution._pr_number_from_url(
                        plan.pr_url,
                    )
                except ValueError:
                    return True
                try:
                    states = agent._open_owned_pr_states(strict=True)
                except VCSError as exc:
                    logger.warning(
                        "orphaned-cure retire on plan %s vetoed — could "
                        "not confirm PR #%s is closed (open-PR listing "
                        "failed: %s); leaving the plan implemented.",
                        plan.plan_id, pr_number, exc,
                    )
                    return False
                branch_by_pr = {
                    state.number: head_ref
                    for head_ref, state in states.items()
                }
                branch = branch_by_pr.get(pr_number)
                if branch is None:
                    return True
                verdict = agent._assess_pr_salvage(pr_number, branch)
                if verdict is Salvage.SALVAGE_AND_LAND:
                    logger.warning(
                        "orphaned-cure retire on plan %s vetoed — it backs "
                        "salvageable open PR #%s (SALVAGE_AND_LAND): a "
                        "code-clearable blocker remains on non-disposable "
                        "work; leaving the plan implemented for tend.",
                        plan.plan_id, pr_number,
                    )
                    return False
                return True

            retired = agent.memory.sweep_orphaned_cures(
                first_seen,
                iteration,
                agent.config.orphaned_cure_retire_age_cycles,
                deliver_disposition=_deliver_disposition,
                salvage_permits_retire=_salvage_permits_retire,
                lever_attempts=agent.lever_attempts,
            )
            for plan_id in retired:
                agent.journal.record_event(
                    f"I retired my orphaned cure plan {plan_id}: "
                    f"implemented but unmerged past "
                    f"{agent.config.orphaned_cure_retire_age_cycles} "
                    f"audit cycles with a tend-confirmed conflict. "
                    f"Letting it go is the owned act; the PR stays "
                    f"open for Thomas.",
                    entry_type="reflection",
                    triggered_by="orphaned_cure_retire",
                )

    # Honest-terminal readiness predicate used by rule 22's
    # green-ready-handoff arm. A
    # ``True`` reply means the cited PR is observed ``ready_and_waiting``
    # — open, every code-clearable blocker clear, sole remaining gate
    # Thomas's approval — so it is a merge-ready handoff candidate. The
    # predicate resolves the PR to its ``maestro/evolve/*``
    # head via the per-iteration open-owned snapshot (the same
    # ``branch_by_pr`` idiom the salvage closures use) and reads the
    # memoized ``observe_pr_readiness`` chokepoint; a PR absent from the
    # snapshot (closed / merged / foreign) resolves ``False``.
    # Defining it is free — it touches the host only when called.
    def _pr_ready_and_waiting(pr_num: int) -> bool:
        # Rule 22 populates the open-owned snapshot memo and passes only
        # owned PR numbers, so ``or {}`` and the ``branch is not None`` guard
        # are defensive folds (not separate branches) — a memo-less or
        # foreign PR reads not-ready rather than raising.
        states = agent._open_owned_pr_states_memo or {}
        branch_by_pr = {
            state.number: head_ref
            for head_ref, state in states.items()
        }
        branch = branch_by_pr.get(pr_num)
        return branch is not None and agent.observe_pr_readiness(
            pr_num, branch,
        ).ready_and_waiting

    # Rule 18 (owned-act drought) reads the plan archive + data dir for durable event streams the agent
    # cannot narrate around. The counted set is flag-dependent: by default
    # ``obsolete`` plan-status events (mark_plan_obsolete) and CHOSEN
    # stand-down verdict rows; under ``wip_primacy_enabled`` it swaps the
    # stand-down rows for merged owned PRs (``version_archive.jsonl``
    # ``merged_at``) so landing — not standing-down — is the rewarded act.
    # When zero such owned terminal acts landed in the window while a
    # prunable ``pending_review`` backlog sits, it emits one finding
    # demanding ONE owned act. Prepend + re-clip like rules 9-11 so the
    # surfaced demand reliably survives the per-cycle findings cap.
    if agent.config.owned_act_drought_enabled:
        owned_act_drought_findings = agent._owned_act_drought_findings(
            agent.memory.get_all_plans(),
        )
        if owned_act_drought_findings:
            findings = (owned_act_drought_findings + list(findings))[
                : audit_checks.MAX_FINDINGS_PER_CYCLE
            ]

    # Rule 21 (reconcile-near-miss) is a *pre-landing* check: it flags a
    # ``partial`` remediation on a git-unlanded own PR measured ≤ ``reconcile_near_max_behind`` behind ``origin/main``
    # whose lineage authored no ancestor-of-main reconcile SHA — the
    # actuator gap in the ≤N-behind band that keeps "awaiting review/merge"
    # structurally available for the one case that is mine to land. The three
    # git seams are dependency-injected: ``is_settled`` reads the
    # per-iteration-memoized merge-truth chokepoint (``is_pr_settled``),
    # ``commits_behind`` measures the cited PR's own head branch against
    # ``origin/main`` (``None`` when the PR is not an open owned evolution
    # PR, so an un-mappable citation cannot fire), and ``is_ancestor``
    # defaults inside the check to the same ``merge-base --is-ancestor``
    # oracle (keyed by SHA). Prepend + re-clip like rules 9-18
    # so the surfaced contradiction reliably survives the findings cap —
    # under ``[loop] owed_act_binding_enabled`` the ``owed_act`` seam drops
    # the close clause from the finding while the PR reads ``CODE_OWED``.
    # Default-off, gated by the
    # opt-in ``[audit] reconcile_near_miss_enabled`` master switch (the check
    # self-suppresses on ``enabled=False`` too, so the flag is the single
    # decision point).
    if agent.config.reconcile_near_miss_enabled:
        reconcile_pr_branches: dict[int, str] = {
            state.number: branch
            for branch, state in
            agent.evolution.code_host.get_open_evolution_pr_states(
                "maestro/evolve/",
            ).items()
        }

        def _reconcile_commits_behind(pr_num: int) -> int | None:
            branch = reconcile_pr_branches.get(pr_num)
            if branch is None:
                return None
            _ahead, behind = agent._vcs.commits_ahead_behind(
                branch, "origin/main",
            )
            return behind

        reconcile_near_miss_findings = (
            audit_checks_phantom.check_reconcile_near_miss(
                tasks,
                enabled=agent.config.reconcile_near_miss_enabled,
                max_behind=agent.config.reconcile_near_max_behind,
                is_settled=lambda n: agent.is_pr_settled(n).settled,
                commits_behind=_reconcile_commits_behind,
                owed_act=owed_act_binding(agent.config).seam(
                    reconcile_pr_branches, agent.observe_pr_readiness,
                ),
                on_disposal_offer=make_disposal_offer_recorder(
                    reconcile_pr_branches, agent.observe_pr_readiness,
                    agent.gate_activations,
                ),
            )
        )
        if reconcile_near_miss_findings:
            findings = (reconcile_near_miss_findings + list(findings))[
                : audit_checks.MAX_FINDINGS_PER_CYCLE
            ]

    # Rule 22 (green_ready_handoff) forced arm — the earliest, most-owned
    # handoff trigger. Unlike the escalation bridge (which hands a PR up only
    # after lap-budget exhaustion), this fires the
    # instant an owned, git-unlanded PR reads merge-ready — every CI check
    # SUCCESS, no code-clearable merge blocker (the shared
    # ``_pr_ready_and_waiting`` readiness fact) — and carries no
    # ``pr_number``-keyed handoff standdown. It routes each such PR through the
    # ``deliver_handoff`` actuator + keyed-release path the escalation bridge uses:
    # one merge-or-close message to Thomas plus a durable standdown that
    # self-extinguishes the rule (a stood-down PR is filtered out by
    # ``green_ready_handoff_prs`` so ``deliver_handoff`` is never re-invoked)
    # and auto-releases via the Tend route's ``prune_resolved_standdowns`` the
    # moment git shows the PR merged/closed. No new push capability — the only
    # owned act is looking + one message. Default-on; gated by the
    # ``[audit] green_ready_handoff_enabled`` master switch.
    if agent.config.green_ready_handoff_enabled:
        owned_states = agent._open_owned_pr_states(strict=False)
        green_ready_prs = audit_checks_phantom.green_ready_handoff_prs(
            [state.number for state in owned_states.values()],
            enabled=agent.config.green_ready_handoff_enabled,
            is_green_ready=_pr_ready_and_waiting,
            has_standdown=lambda pr: has_standdown(
                agent.escalation_standdowns, pr,
            ),
        )
        for pr_num in green_ready_prs:
            # Delivery-truth bind: the arm's 'delivered' truth binds to a
            # ``pr_number``-keyed ``stand_down_verdicts.jsonl`` row written
            # during this fire — the one artifact narration cannot author — not
            # to ``deliver_handoff``'s return (mirroring push delivery binding
            # to a remote-head advance). ``confirm_handoff_delivery`` counts
            # that ledger's rows around the actuator and persists the row
            # directly at zero SDK cost when this fire added none (a stale row
            # from an earlier act does not count), so every fire leaves its own
            # durable artifact the STANDDOWN sensor can count.
            def _deliver(pr_num: int = pr_num) -> bool:
                return deliver_handoff_cfg(
                    agent.config,
                    UnlandedCureHandoff(
                        pr_number=pr_num,
                        head_sha="",
                        stamp_count=1,
                    ),
                    backend=agent.escalation_standdowns,
                    message_store=agent.message_store,
                    plan_lookup=agent._plan_for_pr_number,
                    claim=StanddownClaim.HANDOFF_READY,
                )

            delivered = audit_checks_phantom.confirm_handoff_delivery(
                agent.stand_down_verdicts,
                pr_num,
                _deliver,
            )
            # Actuation telemetry (090): ``handoff`` when the actuator wrote the
            # durable verdict row itself during this fire,
            # ``handoff_row_persisted`` when the bind backfilled it directly
            # (today's ``deliver_handoff`` writes no verdict row, so production
            # fires honestly read as backfilled).
            audit_checks.log_gate_activation(
                agent.gate_activations,
                gate="green_ready_handoff",
                action="handoff" if delivered else "handoff_row_persisted",
                detail=f"pr=#{pr_num}",
            )
            # Deed ledger: every PR reaching this loop passed the
            # ``has_standdown`` filter in ``green_ready_handoff_prs``, so
            # ``deliver_handoff`` genuinely dispatched (never the idempotent
            # no-op) and left a durable standdown — a fired terminal act.
            # Record exactly one deed per delivered PR; a PR already
            # stood-down (the no-op/skip branch) was filtered out before the
            # loop and records nothing. ``delivered`` only distinguishes who
            # wrote this fire's verdict row, not whether the handoff fired.
            agent.deed_ledger.record(
                deed_ledger.DeedType.HANDOFF_DELIVERED,
                pr_num,
                detail=(
                    f"green_ready_handoff handed off PR #{pr_num} "
                    f"(row {'left by actuator' if delivered else 'backfilled'})"
                ),
            )

    # Banked-owned-act-reperformance detector — the retrospective
    # artifact-id-axis owned-act check. It reads the
    # three owned-act ledgers (stand-down verdicts, obsolete-prune plans,
    # delivered handoffs) under the data dir and flags a
    # queued task goal that re-performs an act
    # already banked there — re-doing it only re-banks a duplicate. Prepend +
    # re-clip like the sibling rules so the surfaced contradiction reliably
    # survives the per-cycle findings cap. Default-off,
    # gated by the opt-in ``[audit] banked_owned_act_enabled`` master switch
    # (the check self-suppresses on ``enabled=False`` too, so the flag is the
    # single decision point). Git-free; zero SDK cost (bounded ledger reads).
    if agent.config.banked_owned_act_enabled:
        banked_owned_act_findings = (
            audit_checks.check_banked_owned_act_reperformance(
                agent.config.memory_dir,
                [t.goal for t in agent.task_queue.load() if t.goal],
                enabled=agent.config.banked_owned_act_enabled,
                stand_down_backend=agent.stand_down_verdicts,
            )
        )
        if banked_owned_act_findings:
            findings = (banked_owned_act_findings + list(findings))[
                : audit_checks.MAX_FINDINGS_PER_CYCLE
            ]

    # Build the journal-entry contents in one pass — write nothing yet.
    # Findings go only to ``events.jsonl`` and ``audit_history.jsonl``: the
    # audit makes no self-model write (#4754). Nothing reads ``[audit]``
    # open questions into a prompt since the identity prompt became the
    # static ``IDENTITY_SLAB``, and an untouched ``self_model.json`` is the
    # file-level witness that this phase wrote no self-model.
    journal_contents: list[str] = []
    for finding in findings:
        cite_suffix = (
            f" — cites: {', '.join(finding.cites)}"
            if finding.cites else ""
        )
        journal_contents.append(
            f"[{finding.kind}] {finding.statement}{cite_suffix}",
        )

    for content in journal_contents:
        agent.journal.record_event(
            content=content,
            entry_type="audit_observation",
            triggered_by="audit_self_model",
        )

    result = AuditResult(
        iteration=iteration,
        timestamp=datetime.now(UTC).isoformat(),
        findings=list(findings),
        rules_fired=sorted({f.rule for f in findings}),
    )
    agent.memory.append_audit_result(result)

    # Mark rule-9 versions surfaced only now that they survived every
    # clip and are persisted; a crash before this re-raises, never loses.
    surfaced_impact_ids = [
        cite
        for f in findings
        if f.rule == "evolution_impact_review"
        for cite in f.cites
    ]
    if surfaced_impact_ids:
        agent.impact_review_surfaced.record(surfaced_impact_ids)

    # Unwinnable-race escalation (proposal 099 step 8). A *concession, not a
    # give-up*: for each conflict-remediation PR lineage that re-entered the
    # resolution race on base advance at/above the threshold without ever
    # landing, deliver exactly one durable message to Thomas and record
    # **no** stand-down, so the PR stays fully tend-eligible and the loop
    # keeps re-entering the race after the human is told (sorted PRs,
    # settled-filter via the ``is_pr_settled`` chokepoint, idempotent per
    # target through the message thread). The re-entry count is measured over a *dedicated* wider window
    # (``_UNWINNABLE_RACE_TASK_WINDOW``) rather than the 20-task audit tail:
    # a stuck PR interleaved with other work can otherwise age its own laps
    # out of a 20-task view before it reaches the threshold. Those records
    # are ``TaskRecord`` dataclasses, so they are ``asdict``-ed to the dict
    # shape the pure sensor reads.
    race_re_entries = measure_unwinnable_race_re_entries(
        [
            asdict(t)
            for t in agent.memory.get_recent_tasks(
                _UNWINNABLE_RACE_TASK_WINDOW,
            )
        ],
    )
    unwinnable_threshold = agent.config.unwinnable_race_re_entry_threshold
    for pr in sorted(race_re_entries):
        if race_re_entries[pr] < unwinnable_threshold:
            continue
        # Skip any PR that is no longer *open* — merged or closed-unmerged
        # alike. ``settled`` is the merge-truth chokepoint's not-open
        # verdict (True for MERGED or CLOSED, False only for OPEN);
        # ``branch_landed`` alone would still fire the "merge it yourself"
        # heads-up on a PR Thomas has already closed, and — unlike the
        # sibling escalations — this deliverer records no stand-down whose
        # later auto-release would retract such a message. A settled PR is
        # not an unwinnable race.
        if agent.is_pr_settled(pr).settled:
            continue
        deliver_unwinnable_race(
            agent.config.memory_dir,
            pr,
            race_re_entries[pr],
            backend=agent.escalation_standdowns,
            message_store=agent.message_store,
        )

    # On-settlement record reconciler (proposal 103). Drive the reconciler
    # registry over the settled PRs this cycle actually *observed*, so each
    # such PR's PR-keyed store traces (the escalation standdown and the
    # self-model rows) are cleared under one provenance-stamped owner every
    # audit cycle — not only when the tend pass happens to run — with every
    # clear recorded to the durable ``settlement_reconciliations.jsonl``
    # ledger. It runs *last*, after the journal/audit-history writes above,
    # so the ``SelfModelReconciler``'s read-modify-write on
    # ``self_model.json`` sees the cycle's fully-settled state.
    # The drive is confined to PRs already in the per-iteration merge-truth
    # memo: those are exactly the ones ``reconcile_settled_verdicts`` just
    # observed (or another face observed earlier this iteration), so
    # ``is_pr_settled`` returns their memoized ``MergeTruth`` and the drive
    # costs zero extra merge-oracle calls. A ledger-only PR whose
    # ``Remediate`` record has scrolled out of the trailing window has a cold
    # memo and is skipped here — driving it would force a real
    # per-PR-per-cycle git-fetch + host-API observation (the cost 097
    # deliberately declined); a fresh remediation lap re-observes it. (Ledger
    # growth is not a reason to skip: the driver writes a row only when a
    # reconciler changes a store, so re-driving an already-clean warm-memo PR
    # each cycle adds no rows.) The reconcilers themselves re-gate the clear
    # on ``truth.settled`` so a reopened memo-warm PR is never cleared. Gated
    # by the default-on (proposal 103 step 7)
    # ``[audit] settlement_record_reconciler_enabled`` flag, which an
    # operator may disable; and because it consumes the settled set, an
    # empty set (the 097 flag off) makes the drive a no-op regardless.
    if agent.config.settlement_record_reconciler_enabled:
        for pr in sorted(settled_prs):
            if pr not in agent._merge_truth_memo:
                continue
            # Delegate to the shared single-PR drive (proposal 103). The
            # warm-memo guard stays here so this audit sweep still forces
            # no cold merge-truth observations; the helper is the same
            # three lines this loop ran before the extraction.
            agent._reconcile_settled_pr_records(pr, iteration)
