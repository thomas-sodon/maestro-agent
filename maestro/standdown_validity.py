"""Stand-down *validity* oracle — does the live reading still support the latch?

A handoff stand-down is a claim about a fact: *"this PR is merge-ready; only
Thomas can act on it."* The fact is measured live —
:func:`~maestro.audit_checks_phantom.green_ready_handoff_prs` reads the
:class:`~maestro.pr_facts.PRReadiness` ``ready_and_waiting`` observation and
fires the moment an owned PR reads green and unblocked. The *claim*, once made,
is latched: :mod:`maestro.escalation_bridge`'s ``pr_number``-keyed ledger record
releases only via :func:`~maestro.escalation_bridge.prune_resolved_standdowns`
(the host reports merged / closed) or
:func:`~maestro.escalation_bridge.prune_expired_standdowns` (an ``expires_at``
deadline, which no PR handoff ever carries). Nothing re-asks whether the fact
that earned the latch still reads the same way.

When a sibling PR merges and turns a stood-down PR ``CONFLICTING``, the claim
becomes false: the blocker is owned, code-clearable work, while the latch above
the dequeue gate keeps suppressing the remediation that would clear it. The loop
can observe the contradiction from both sides and has no vocabulary for it.

This module is that vocabulary. It **names** what a ledger record claims
(:class:`StanddownClaim`) and decides whether a live owed-act reading refutes
that claim (:func:`assess_standdown_validity`). It releases nothing itself: the
release actuator is
:func:`~maestro.escalation_bridge.prune_refuted_standdowns`, which consumes
:func:`assess_standdown_validity` to drop each refuted ``handoff-ready`` latch.

Pure and zero-cost by construction: its only ``maestro`` import is
:mod:`maestro.pr_owed_act` (a pure composer of existing oracles), and it reaches
no filesystem, no network, no SDK and no merge-truth seam.
"""

from __future__ import annotations

import enum

from maestro.pr_owed_act import OwedAct


class StanddownClaim(enum.Enum):
    """The fact a durable stand-down record asserts — one member per writer.

    Each :mod:`maestro.escalation_bridge` deliverer stamps the claim it actually
    makes, so a later reader can re-ask *that* question rather than assuming
    every latch means the same thing:

    * :attr:`HANDOFF_READY` (:func:`~maestro.escalation_bridge.deliver_handoff`)
      — "this PR is merge-ready; no owned code work remains, only Thomas can
      act." Stamped by readiness callers only. The one claim a live reading can
      refute, because the owed-act oracle answers exactly that question.
    * :attr:`LAP_BUDGET_EXHAUSTED`
      (:func:`~maestro.escalation_bridge.deliver_handoff`) — "the lap / no-op
      budget for this PR was spent without landing; owned work may well remain,
      so the owed-act oracle does not refute it." Stamped by exhaustion callers
      (#4110) — the lap / no-op budget and unlanded-cure gates — each of whose PR is
      typically still ``CODE_OWED`` when the record lands.
    * :attr:`RETIREMENT_PENDING`
      (:func:`~maestro.escalation_bridge.deliver_retirement_disposition`) — "a
      disposition for this PR's plan is on record and retirement may proceed."
    * :attr:`ESCALATION_CLAIMED` (legacy rows only; their writer was retired in
      proposal 169 step 7) — "an escalation was claimed for this number."
      Issue-keyed records land here and
      keep their ``expires_at`` age release; a plain issue number has no PR from
      which to read an owed act, so this claim is never refutable by
      construction.

    The values are the strings persisted in the ledger's ``claim`` key; a record
    written before this key existed carries no claim at all (see
    :func:`parse_standdown_claim`).
    """

    HANDOFF_READY = "handoff-ready"
    LAP_BUDGET_EXHAUSTED = "lap-budget-exhausted"
    RETIREMENT_PENDING = "retirement-pending"
    ESCALATION_CLAIMED = "escalation-claimed"


class StanddownValidity(enum.Enum):
    """Whether a live reading still supports a latched stand-down claim.

    * :attr:`HOLDS` — the claim is unrefuted (or unreadable), so the latch keeps
      suppressing everything it was built to suppress. The safe default.
    * :attr:`REFUTED` — the live reading contradicts the claim: owned,
      code-clearable work has reappeared under a latch that said none was owed.
    """

    HOLDS = "holds"
    REFUTED = "refuted"


def parse_standdown_claim(raw: str | None) -> StanddownClaim | None:
    """Parse a persisted ``claim`` string into a :class:`StanddownClaim`.

    Tolerant by design, mirroring
    :func:`~maestro.escalation_bridge._parse_standdown_entry`'s graceful
    degradation: ``None`` (a legacy row written before the key existed), an
    empty string, or an unrecognised value all return ``None`` — *unclaimed*,
    which :func:`assess_standdown_validity` reads as :attr:`StanddownValidity.HOLDS`.
    Defaulting an unclaimed row to :attr:`StanddownClaim.HANDOFF_READY` instead
    would mis-attribute a retirement-disposition record (or a legacy record
    from the retired reality-refutation writer) and
    let a live reading "refute" a claim that record never made.

    Case- and whitespace-normalised. Pure.
    """
    if raw is None:
        return None
    normalised = raw.strip().lower()
    for claim in StanddownClaim:
        if claim.value == normalised:
            return claim
    return None


def assess_standdown_validity(
    claim: StanddownClaim | None, live_act: OwedAct | None,
) -> StanddownValidity:
    """Return whether *claim* survives the live *live_act* reading.

    :attr:`StanddownValidity.REFUTED` iff *claim* is
    :attr:`StanddownClaim.HANDOFF_READY` **and** *live_act* is
    :attr:`~maestro.pr_owed_act.OwedAct.CODE_OWED` — the latch asserted no owned
    work remained, and the live reading says owned, code-clearable work is owed.
    That is the single contradiction this oracle names.

    Every other combination reads :attr:`StanddownValidity.HOLDS`:

    * an unclaimed record (*claim* ``None``) — there is no claim to re-read;
    * a non-handoff claim — a lap-budget-exhausted, retirement-disposition or
      legacy claimed-escalation record asserts something the
      owed-act oracle does not answer;
    * ``HANDOFF_READY`` against ``HANDOFF_READY`` / ``WAIT_CI`` /
      ``EXTERNAL_BLOCKED`` — still green-and-waiting, still on the CI clock, or
      blocked by a gate my code does not clear; none contradicts "only Thomas can
      act";
    * a ``None`` *live_act* — the PR is settled (merged / closed), which the
      existing merge/close pruner already releases.

    Failing toward ``HOLDS`` is the conservative direction: an unnamed
    contradiction is a missed measurement, while a spurious refutation would
    later license releasing a latch that is doing its job. Pure.
    """
    if claim is StanddownClaim.HANDOFF_READY and live_act is OwedAct.CODE_OWED:
        return StanddownValidity.REFUTED
    return StanddownValidity.HOLDS


