"""The loop's seams onto the self-health detectors and evolution fuel (proposal 155).

:func:`run_evolve_prestep` gathers the reads the zero-SDK detectors in
:mod:`maestro.evolution_fuel` fold — the origin/main head (no fetch), its check
runs through the :class:`~maestro.vcs.CodeHost`, whether a live plan is on an
inherited hold against that head, and the source-budget scan — and runs them
as ``MaestroAgent.evolve``'s pre-step. :func:`open_inherited_gate` is the
inherited-hold seam ``record_inherited_hold`` calls. Both open the gap
store and close it in a ``finally``; neither runs a gate subprocess nor an SDK
call, and both return before any read when no GitHub repo is configured.

Step 4 makes fuel evolve's first act: :func:`admitted_evolution_fuel` runs the
detectors, :func:`select_fuel` picks one trusted gap issue, and proposal 165's
:func:`~maestro.planning.plan_admission.admit_mint` decides next (throttle, one
live plan per gap, live mint slots, then WIP primacy for non-red fuel); each
selected fuel writes one ``fuel_selections.jsonl`` row — all at zero SDK cost, so a tick
without fuel opens no session and runs no gate subprocess.
:func:`evolve_with_fuel` then plans and submits the gap.

Step 5's stuck-gap tripwire: :func:`select_fuel` queues each gap the selection
labelled ``needs-decision``, :func:`deliver_gap_decision_asks` asks Thomas
once per gap with a plain marked question, and
:func:`apply_gap_decision_reply` applies the first threaded reply.

Proposal 163's mint parks the gaps it abstains on through the same channel:
a B1 abstention, an M1 ``needs_human`` or an M3 ``no_plan`` is labelled
``needs-decision`` by :func:`~maestro.evolution_fuel.park_abstained_gap` and
asked about once; a gap parked this episode whose ``needs-decision`` removal
is a recorded decision (Thomas's ``build``, or an operator's removal) is
*invited*, skipping B1 and M1's vagueness refusal.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from maestro.evolution import ProposalParseError, pin_gap_plan
from maestro.evolution_fuel import (
    RED_MAIN_REF,
    DetectorOutcome,
    EvolutionFuel,
    FuelSelection,
    RedMainReading,
    SelfHealthReport,
    apply_gap_decision,
    effective_operator_logins,
    format_gap_decision_ask,
    format_gap_decision_followup,
    gap_decision_closed_row,
    gap_decision_note,
    gap_decision_reply_stamp,
    gap_invited_this_episode,
    gap_issue_url,
    gap_parked_this_episode,
    open_gate_for_inherited_hold,
    park_abstained_gap,
    parse_gap_decision_question,
    parse_gap_decision_reply,
    record_detector_outcome,
    render_gap_block,
    run_self_health_detectors,
    select_evolution_fuel,
)
from maestro.gap_decision_inbox import open_gap_decisions
from maestro.gap_store import build_gap_store
from maestro.loop import plan_holds
from maestro.messaging import Message
from maestro.planning.lenses import B1Abstention, describe_grounds
from maestro.planning.plan_admission import (
    FUEL_SELECTIONS_FILENAME,
    admit_mint,
    record_fuel_selection,
)
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from maestro.source_budget import read_source_budget, scan_target

if TYPE_CHECKING:
    from maestro.agent import MaestroAgent
    from maestro.memory import EvolutionPlan
    from maestro.providers.base import Session

logger = logging.getLogger("maestro")


def run_evolve_prestep(agent: MaestroAgent, now: datetime) -> SelfHealthReport | None:
    """Run the self-health detectors once; ``None`` when no repo is configured."""
    config = agent.config
    if not config.work_target().github_repo:
        return None
    code_host = agent.evolution.code_host
    sha = agent._vcs.rev_parse("origin/main") or ""
    ref = code_host.get_ref_check_runs(sha) if sha else None
    hold_live = any(
        plan_holds.plan_on_inherited_hold(plan, sha or None)
        for plan in agent.memory.get_live_plan_records()
    )
    readings = read_source_budget(*scan_target(config))
    logins = effective_operator_logins(config, code_host.resolve_owner())
    store = build_gap_store(config)
    try:
        return run_self_health_detectors(
            sha=sha,
            check_runs=ref.runs if ref is not None else None,
            inherited_hold_live=hold_live,
            readings=readings,
            grace_hours=config.evolution_fuel_red_main_grace_hours,
            tracker=agent.issues,
            store=store,
            operator_logins=logins,
            journal=agent.journal,
            now=now,
        )
    finally:
        store.close()


def open_inherited_gate(
    agent: MaestroAgent,
    plan: EvolutionPlan,
    identities: str,
    held_sha: str | None,
) -> DetectorOutcome | None:
    """Open or reuse the ``maestro:gate`` issue for *plan*'s inherited hold.

    *held_sha* is the ``origin/main`` head the caller stamped the hold against
    (``None`` when unmeasured), so the issue names exactly that head.

    Returns ``None`` without opening anything while ``[loop] evolve_every`` is
    ``0``: the only closer of a ``maestro:gate`` issue is the red-main
    detector's green arm in :func:`run_evolve_prestep`, which runs only on
    evolve's cadence, so an issue opened with that cadence off would stay open
    against a stale head. The open goes live together with its closer.
    """
    config = agent.config
    if config.loop_evolve_every <= 0:
        return None
    if not config.work_target().github_repo:
        return None
    logins = effective_operator_logins(
        config, agent.evolution.code_host.resolve_owner(),
    )
    store = build_gap_store(config)
    try:
        outcome = open_gate_for_inherited_hold(
            plan.plan_id,
            held_sha,
            identities,
            tracker=agent.issues,
            store=store,
            operator_logins=logins,
            now=datetime.now(UTC),
        )
    finally:
        store.close()
    record_detector_outcome(agent.journal, outcome)
    return outcome


def _red_main_excerpt(reading: RedMainReading) -> str:
    """The failing-gate excerpt a ``maestro:gate`` fuel carries into its prompt."""
    if not reading.failing_checks:
        return ""
    return (
        f"{RED_MAIN_REF} {reading.sha or '(unknown head)'} is red on: "
        f"{', '.join(reading.failing_checks)}"
    )


def select_fuel(
    agent: MaestroAgent, report: SelfHealthReport | None, now: datetime,
) -> FuelSelection:
    """Select this tick's evolution fuel (proposal 155 step 4); zero SDK.

    An empty selection when no repo is configured (*report* is ``None``).
    Each gap the tripwire parked is queued on ``agent._pending_gap_asks``.
    """
    if report is None:
        return FuelSelection()
    config = agent.config
    own_login = agent.evolution.code_host.resolve_owner()
    logins = effective_operator_logins(config, own_login)
    store = build_gap_store(config)
    try:
        selection = select_evolution_fuel(
            now,
            tracker=agent.issues,
            store=store,
            operator_logins=logins,
            journal=agent.journal,
            plans=agent.memory.get_all_plans(),
            max_attempts=config.evolution_fuel_max_plans_per_gap,
            retry_budget=config.max_implementation_attempts,
            failed_excerpt=_red_main_excerpt(report.red_main),
            own_login=own_login,
        )
    finally:
        store.close()
    agent._pending_gap_asks.extend(selection.tripped)
    withdraw_closed_gap_asks(agent, selection.parked_gaps)
    return selection


def withdraw_closed_gap_asks(agent: MaestroAgent, parked_gaps: frozenset[int] | None) -> None:
    """Journal a ``gap-decision-closed`` row per open ask whose gap is no longer parked.

    A drop (the operator closes the issue), a resolve (``close_gap_issue``) or
    an operator removing ``needs-decision`` on GitHub writes nothing the
    Decisions fold reads, so this tick's complete parked-gap read stands in.
    ``None`` (unreadable or cut-off read) withdraws nothing; a withdrawn ask leaves the fold, so it is journalled once.
    """
    store = agent.message_store
    if parked_gaps is None or store is None:
        return
    asks = open_gap_decisions(
        store.get_all(),
        lambda: [
            e.content
            for e in agent.journal.read_split_events_by_type("audit_observation")
        ],
        repo=None,
    )
    for ask in asks:
        if ask.issue_number not in parked_gaps:
            agent.journal.record_event(
                gap_decision_closed_row(ask.issue_number, ask.question_id),
                entry_type="audit_observation",
                triggered_by="evolution_fuel",
            )


async def deliver_gap_decision_asks(agent: MaestroAgent) -> None:
    """Ask Thomas once per gap the tripwire parked, then drain the queue.

    Each ask is one ``[gap-decision #N]`` question through
    :meth:`MaestroAgent.ask_thomas`, so a threaded reply routes back to
    :func:`apply_gap_decision_reply`. An ask
    that cannot be delivered (no message store) is logged and journaled as
    ``gap-decision-undelivered``; the tripwire's issue comment stays the
    fallback channel, since the ``needs-decision`` label already fences a
    second ask (a crash between selection and delivery loses it the same way).
    """
    pending, agent._pending_gap_asks = agent._pending_gap_asks, []
    if not pending:
        return
    config = agent.config
    repo = config.work_target().github_repo
    if not repo:
        logger.warning("Gap decision asks dropped: no GitHub repo is configured")
        return
    for trip in pending:
        message_id = await agent.ask_thomas(
            format_gap_decision_ask(
                trip.issue_number, gap_issue_url(repo, trip.issue_number),
                attempts=trip.attempts,
            ),
        )
        if not message_id:
            logger.warning(
                "Gap #%d decision ask undelivered; the issue comment is the only signal",
                trip.issue_number,
            )
            agent.journal.record_event(
                f"gap-decision-undelivered #{trip.issue_number}: ask not stored; "
                "the tripwire's issue comment is the fallback channel",
                entry_type="audit_observation",
                triggered_by="evolution_fuel",
            )


async def apply_gap_decision_reply(agent: MaestroAgent, msg: Message) -> bool:
    """Apply a Thomas reply threaded to a gap-decision question.

    ``False`` when *msg* does not reply to one (the caller handles it as
    before). ``True`` means consumed, never enqueued: the first Thomas reply
    to the question that names build or park is applied (an earlier
    unparseable, unapplied or ``drop`` reply does not block a corrective one);
    a later one, or an unparseable word, is only logged. Text after the
    decision word is journaled with it. A reply already journalled as applied
    (a crash between apply and ``mark_read_many``) is not applied again.

    A reply naming no option, a ``drop`` reply, and a decision whose host
    write failed, are answered by
    a fresh marked question through :meth:`MaestroAgent.ask_thomas`, so the
    notice reaches Thomas on the notifier and a reply to it routes here.
    """
    store = agent.message_store
    if store is None or not msg.reply_to:
        return False
    thread = store.get_thread(msg.reply_to)
    question = next(
        (m for m in thread if m.message_id == msg.reply_to and m.sender == "maestro"),
        None,
    )
    number = parse_gap_decision_question(question.content) if question else None
    if number is None:
        return False
    decision = parse_gap_decision_reply(msg.content)
    events = [e.content for e in agent.journal.read_events_by_type("audit_observation")]
    applied_head = f"gap-decision #{number}: "
    if any(
        c.startswith(applied_head) and gap_decision_reply_stamp(msg.message_id) in c
        for c in events
    ):
        logger.info("Gap #%d reply %s already applied; not re-applied", number, msg.message_id)
        return True
    unapplied_head = f"gap-decision-unapplied #{number}: "
    unapplied = {
        c[len(unapplied_head):].split(" ", 1)[0]
        for c in events
        if c.startswith(unapplied_head)
    }
    first = next(
        (
            m for m in thread
            if m.sender == "thomas" and m.reply_to == msg.reply_to
            and m.message_id not in unapplied
            and parse_gap_decision_reply(m.content) not in (None, "drop")
        ),
        None,
    )
    if decision is None:
        logger.info("Gap #%d decision reply names no option: %r", number, msg.content[:80])
        noop_stamp = f"gap-decision-noop #{number}: {msg.message_id}"
        if first is not None or noop_stamp in events:
            # Already answered (e.g. 'thanks' after an applied build), or a
            # crash re-drain of a reply already nagged: do not ask again.
            return True
        agent.journal.record_event(
            noop_stamp, entry_type="audit_observation", triggered_by="evolution_fuel",
        )
        await agent.ask_thomas(format_gap_decision_followup(
            number,
            f"Your reply on gap #{number} names no option. Reply to this message "
            "with build or park.",
        ))
        return True
    if decision != "drop" and first is not None and first.message_id != msg.message_id:
        logger.info("Gap #%d decision already answered; ignoring %s", number, msg.message_id)
        return True
    gap_store = build_gap_store(agent.config)
    try:
        applied = apply_gap_decision(
            agent.issues, agent.journal, number, decision,
            note=gap_decision_note(msg.content), reply_id=msg.message_id,
            store=gap_store,
        )
    finally:
        gap_store.close()
    if not applied:
        # A failed write must not win the thread: a repeated reply applies.
        agent.journal.record_event(
            f"{unapplied_head}{msg.message_id} — host write failed; a repeated "
            "reply will be applied",
            entry_type="audit_observation",
            triggered_by="evolution_fuel",
        )
        await agent.ask_thomas(format_gap_decision_followup(
            number,
            f"Your '{decision}' on gap #{number} did not apply (the issue label "
            "could not be changed). Reply to this message with build or park to retry.",
        ))
    elif decision == "drop":
        await agent.ask_thomas(format_gap_decision_followup(
            number,
            f"'drop' on gap #{number} changes nothing by itself: close issue "
            f"#{number} yourself to drop it, or reply to this message with "
            "build or park.",
        ))
    return True


def admitted_evolution_fuel(agent: MaestroAgent, now: datetime) -> FuelSelection | None:
    """Evolve's zero-SDK first act: detectors, fuel, then the mint gates.

    ``None`` means stand down this tick — no fuel (no row written), or a
    refusal: :func:`~maestro.planning.plan_admission.admit_mint` (``throttled``,
    ``gap-live``, ``slots-full``, ``wip-primacy``). Each selected fuel writes one
    ``fuel_selections.jsonl`` row carrying the verdict.
    """
    selection = select_fuel(agent, run_evolve_prestep(agent, now), now)
    fuel = selection.selected
    if fuel is None:
        logger.info(
            "Evolution fuel: no admissible gap issue (%d skipped) — standing down",
            len(selection.skipped),
        )
        return None
    config = agent.config
    actor = agent.issues.label_actor(fuel.issue.number, fuel.label)
    admission = admit_mint(
        fuel, plans=agent.memory.get_all_plans(),
        cap=config.evolution_fuel_max_live_mints,
        retry_budget=config.max_implementation_attempts,
        throttled=agent.budget_throttle_active,
        wip_owns_slot=agent._wip_owns_slot,
    )
    reason: str | None = admission.reason
    if reason == "wip-primacy":
        logger.info(
            "WIP primacy: owned work is pending (%r) — deferring gap #%d",
            agent._current_task_focus(), fuel.issue.number,
        )
    elif reason is not None:
        logger.info(
            "Mint admission refused gap #%d (%s, %d live slots)",
            fuel.issue.number, reason, admission.live_slots,
        )
    record_fuel_selection(
        config.memory_dir / FUEL_SELECTIONS_FILENAME, fuel,
        label_actor=actor if isinstance(actor, str) else None,
        admitted=reason is None, reason=reason, now=now,
    )
    return selection if reason is None else None


def _gap_invited(agent: MaestroAgent, number: int) -> bool | Literal["unread"]:
    """Whether Thomas's recorded decision re-fuelled gap *number* after a park.

    ``"unread"`` when the host's label events could not be read, or when the
    own login is unresolved: without it Maestro's own corroborated ``build``
    removal cannot be told from a drive-by, and re-labelling on that guess
    would silently undo Thomas's decision (the selector's ``owner-unresolved``).
    """
    own_login = agent.evolution.code_host.resolve_owner()
    if not own_login:
        return "unread"
    store = build_gap_store(agent.config)
    try:
        return gap_invited_this_episode(
            agent.journal, number, store=store, tracker=agent.issues,
            operator_logins=effective_operator_logins(agent.config, own_login),
            own_login=own_login,
        )
    finally:
        store.close()


class _InviteMemo:
    """One park and invitation read per tick, shared by the mint's check and the park."""

    def __init__(self, agent: MaestroAgent, number: int) -> None:
        self._agent, self._number = agent, number
        self._value: bool | Literal["unread"] | None = None
        self._parked: bool | None = None

    def parked(self) -> bool:
        """Whether the gap was parked or tripped this episode."""
        if self._parked is None:
            store = build_gap_store(self._agent.config)
            try:
                self._parked = gap_parked_this_episode(
                    self._agent.journal, self._number, store=store,
                )
            finally:
                store.close()
        return self._parked

    def read(self) -> bool | Literal["unread"]:
        if self._value is None:
            self._value = _gap_invited(self._agent, self._number)
        return self._value

    def invited(self) -> bool:
        """A settled invitation only; an unread one lifts no refusal."""
        return self.read() is True


def _park(
    agent: MaestroAgent, fuel: EvolutionFuel, step: Literal["B1", "M1", "M3"], text: str,
    memo: _InviteMemo,
) -> None:
    """Park *fuel*'s gap after a mint abstention and queue its one ask.

    A gap already parked this episode whose removal was no recorded decision
    is only re-labelled (AC11: a park is never repeated in its episode); an
    invited gap whose fresh mint abstains again parks with a new ask. When the
    label events are unreadable nothing is written: re-labelling blind could
    undo Thomas's own removal, so the park is retried next tick.
    """
    number = fuel.issue.number
    parked = memo.parked()
    invited = memo.read() if parked else False
    if invited == "unread":
        logger.info(
            "Gap #%d abstained at %s but its label events are unreadable; park deferred",
            number, step,
        )
        return
    trip = park_abstained_gap(
        number, step, text, tracker=agent.issues, journal=agent.journal,
        already_asked=parked and not invited,
    )
    if trip is not None:
        agent._pending_gap_asks.append(trip)


def _park_mint_abstention(
    agent: MaestroAgent, fuel: EvolutionFuel, outcome: MintOutcome | B1Abstention,
    memo: _InviteMemo,
) -> None:
    if isinstance(outcome, B1Abstention):
        _park(agent, fuel, "B1", describe_grounds(outcome.route), memo)
    elif outcome.verdict is MintVerdict.NO_PLAN and outcome.abstention == "needs_human":
        _park(agent, fuel, "M1", "too vague", memo)
    elif outcome.verdict is MintVerdict.NO_PLAN and outcome.abstention == "no_plan":
        _park(agent, fuel, "M3", outcome.no_plan_reason or "no plan", memo)


async def evolve_with_fuel(
    agent: MaestroAgent, selection: FuelSelection, session: Session | None,
) -> None:
    """Plan the selected gap and submit it (proposal 155 step 4).

    One ``propose_plan`` (or, under ``multi_pr_proposals_enabled``,
    ``propose_plan_chain``) call over the capped gap block; every plan it
    returns is pinned to the gap before ``submit_for_review``. Under
    ``plan_workflow_enabled`` (proposal 163) it instead awaits
    ``mint_gap_plan`` (never ``propose_plan_chain``) and submits only a
    ``PLAN`` outcome, or, under ``multi_pr_proposals_enabled``, a
    ``PROPOSAL`` chain through ``submit_proposal_chain``; an invalid or a halted mint submits nothing, and a
    B1 abstention or a ``NO_PLAN`` (M1 ``needs_human`` / M3 ``no_plan``) parks
    the gap ``needs-decision`` and delivers one ask in this same tick.
    """
    fuel = selection.selected
    if fuel is None:
        return
    evolution = agent.evolution

    def tr(caller: str) -> bool:  # proposal 143
        return evolution.tree_reads_for(caller, throttled=agent.budget_throttle_active)

    mint_outcome: MintOutcome | B1Abstention | None = None
    invite_memo = _InviteMemo(agent, fuel.issue.number)
    try:
        if agent.config.plan_workflow_enabled:
            mint_outcome = await evolution.mint_gap_plan(
                fuel, tree_reads=tr("propose_plan"),
                throttled=lambda: agent.budget_throttle_active,
                invited=invite_memo.invited,
            )
        elif agent.config.multi_pr_proposals_enabled:
            block = render_gap_block(fuel, evolution._gap_context_inputs(fuel))
            result = await evolution.propose_plan_chain(
                f"Close this capability gap:\n{block}", session=session,
                tree_reads=tr("propose_plan_chain"), gap_pinned=True,
            )
        else:
            result = await evolution.propose_plan(
                gap=fuel, session=session, tree_reads=tr("propose_plan"),
            )
    except ProposalParseError as exc:
        logger.warning("Evolution proposal parse failure — skipping submission: %s", exc)
        agent.journal.record_event(
            content=(
                "Skipped evolution proposal this iteration: the LLM returned an "
                f"unparseable response. Detail: {exc}"
            ),
            entry_type="evolution_note",
            triggered_by="evolution_skip",
        )
        return

    if mint_outcome is not None:
        if isinstance(mint_outcome, B1Abstention) or mint_outcome.verdict is MintVerdict.NO_PLAN:
            _park_mint_abstention(agent, fuel, mint_outcome, invite_memo)
            # Deliver in the tick that parked: the park's event already fences
            # a re-ask, so an in-memory ask held to the next tick is lost on a
            # restart.
            await deliver_gap_decision_asks(agent)
        elif mint_outcome.verdict is MintVerdict.PLAN and mint_outcome.plan is not None:
            await evolution.submit_for_review(mint_outcome.plan, self_initiated=True)
        elif mint_outcome.verdict is MintVerdict.PROPOSAL and mint_outcome.proposal is not None:
            # The slices were minted gap-pinned and linked by mint_gap_plan.
            await evolution.submit_proposal_chain(
                mint_outcome.proposal, list(mint_outcome.slices),
            )
        return
    if isinstance(result, tuple):
        proposal, slices = result
        await evolution.submit_proposal_chain(proposal, [pin_gap_plan(s, fuel) for s in slices])
        return
    plan = pin_gap_plan(result, fuel)
    await evolution.submit_for_review(plan, self_initiated=True)
