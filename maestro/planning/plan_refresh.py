"""Trigger-only, zero-SDK refresh of waiting ``pending_review`` plans (proposal 163).

A pending plan is looked at only when an event names a reason
(:func:`detect_triggers`): commits since its recorded ``base_sha`` touched its
files (``overlap``), it is past :data:`REFRESH_MAX_AGE_DAYS` (``age``), a slice
was promoted (``promotion``), a reviewer left unaddressed feedback
(``feedback``), or a critic found something (``critic``). With a reason, it
climbs a fixed ladder (:func:`refresh_plan`): run the M4 check (the legacy
V4/V5/V6 projection, :func:`m4_validator`); restamp a clean plan; retire a
defective plan as ``[stale:shipped:<sha>]`` when one commit since its base
touched every edit path; otherwise record that a revise is owed (bookkeeping
only in this version); and retire a plan still owed a revise after
:data:`REFRESH_OBSOLETE_AGE_DAYS` as ``[stale:age]``.

An unrelated commit costs one ``git diff --name-only`` and nothing else. This
module is the only one that may call ``Memory.refine_plan`` (beyond a
shrink-only legacy baseline pinned in ``tests/test_plan_refresh.py``), though it
does not call it yet. No loop phase calls this detector yet.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from enum import StrEnum
from functools import partial
from types import MappingProxyType
from typing import TYPE_CHECKING

from maestro.audit_checks import GateActivationBackend, _parse_iso_utc, log_gate_activation
from maestro.lever_capture import (
    LeverAttemptsBackend,
    fire_and_capture,
    verify_obsolete_persisted,
)
from maestro.plan_feedback import has_unaddressed_feedback
from maestro.planning.plan_corpus import draft_of
from maestro.planning.plan_validity import (
    VirtualTree,
    _legacy_flag_edits,
    _TreeReader,
    check_criteria,
    check_shape,
    check_targets,
    legacy_draft,
)
from maestro.types import RefreshTrigger

if TYPE_CHECKING:
    from maestro.memory import EvolutionPlan, Memory
    from maestro.tree_retrieval import TreeView
    from maestro.vcs import VCSClient

REFRESH_MAX_AGE_DAYS = 7
REFRESH_OBSOLETE_AGE_DAYS = 21
MAX_SHIPPED_SCAN_COMMITS = 50
MAX_REFRESH_PLANS_PER_SWEEP = 20

PLAN_REFRESH_GATE = "plan_refresh"
ACTION_RESTAMPED = "restamped"
ACTION_STALE_SHIPPED = "stale_shipped"
ACTION_STALE_AGE = "stale_age"
ACTION_REVISE_OWED = "revise_owed"

#: Highest precedence first: the trigger recorded when a revise is owed.
TRIGGER_PRECEDENCE: tuple[RefreshTrigger, ...] = (
    "critic", "feedback", "promotion", "overlap", "age",
)
#: Triggers carrying content a restamp cannot address: a clean M4 still owes a revise.
_REVISE_DEMANDING: frozenset[RefreshTrigger] = frozenset({"feedback", "critic"})
_NO_EXPLICIT: Mapping[str, frozenset[RefreshTrigger]] = MappingProxyType({})


class RefreshKind(StrEnum):
    """What one :func:`refresh_plan` climb did."""

    NOOP = "noop"
    RESTAMPED = "restamped"
    REVISE_OWED = "revise_owed"
    STALE_SHIPPED = "stale_shipped"
    STALE_AGE = "stale_age"


@dataclass(frozen=True)
class RefreshOutcome:
    """The outcome for one plan: its kind, triggers and defect/obsolete reason."""

    plan_id: str
    kind: RefreshKind
    triggers: frozenset[RefreshTrigger]
    reason: str | None = None


Validator = Callable[["EvolutionPlan"], str | None]


def _anchor(plan: EvolutionPlan) -> datetime | None:
    return _parse_iso_utc(plan.last_refreshed_at or plan.created_at)


def detect_triggers(
    plan: EvolutionPlan,
    *,
    overlap: frozenset[str] | None,
    now: datetime,
    explicit: frozenset[RefreshTrigger] = frozenset(),
) -> frozenset[RefreshTrigger]:
    """Return the reasons to look at *plan* now; empty means leave it alone."""
    found: set[RefreshTrigger] = set()
    if overlap:
        found.add("overlap")
    anchor = _anchor(plan)
    if anchor is not None and now - anchor >= timedelta(days=REFRESH_MAX_AGE_DAYS):
        found.add("age")
    if has_unaddressed_feedback(plan):
        found.add("feedback")
    if "promotion" in explicit:
        found.add("promotion")
    if "critic" in explicit:
        found.add("critic")
    return frozenset(found)


def m4_validator(tree: TreeView) -> Validator:
    """Build the zero-SDK M4 check over the legacy V4/V5/V6 projection.

    The :class:`VirtualTree` is built eagerly, so an empty tracked set raises
    ``ValueError`` here instead of reading as a defect on every plan.
    """
    vtree = VirtualTree(tree)

    def validate(plan: EvolutionPlan) -> str | None:
        # A fresh per-plan parse cache shared across V4/V5/V6, as the ``v4_v6``
        # replay adapter builds one per plan, so a reused validator never
        # serves file text cached from an earlier plan's read.
        reader = _TreeReader(vtree)
        stored = draft_of(plan)
        draft = legacy_draft(stored, tree.tracked)
        for defect in check_targets(draft, vtree, reader=reader):
            return defect.reason
        shaped = replace(draft, edits=draft.edits + _legacy_flag_edits(stored))
        for defect in check_shape(shaped, vtree, reader=reader):
            return defect.reason
        for defect in check_criteria(
            draft, vtree, require_verify_ref=False, scope_check=None, reader=reader,
        ):
            return defect.reason
        return None

    return validate


def _overlap(plan: EvolutionPlan, vcs: VCSClient, head_sha: str) -> frozenset[str] | None:
    if plan.base_sha is None:
        return None
    return frozenset(vcs.changed_paths(plan.base_sha, head_sha)) & frozenset(plan.files_affected)


# A merge that syncs another branch into a feature branch diffs against its
# first parent as every path that branch gained, which can span unrelated PRs;
# it never names the commit that shipped a change. VCSClient has no
# first-parent listing, so these are skipped by their git-generated subject.
# This also drops a local non-PR merge into main ("Merge branch 'x'"), which
# does ship; the error is safe (the branch's own commits are still scanned, a
# miss falls to REVISE_OWED then [stale:age]) and is accepted until VCSClient
# (maestro/vcs.py) gains a first-parent listing.
_SYNC_MERGE_PREFIXES = ("Merge branch ", "Merge remote-tracking branch ")


def _shipping_commit(plan: EvolutionPlan, vcs: VCSClient, head_sha: str) -> str | None:
    paths = frozenset(plan.files_affected)
    if plan.base_sha is None or not paths:
        return None
    commits = [
        c for c in vcs.get_commits_between(plan.base_sha, head_sha)
        if not c.subject.startswith(_SYNC_MERGE_PREFIXES)
    ][-MAX_SHIPPED_SCAN_COMMITS:]
    for commit in reversed(commits):
        if paths <= frozenset(vcs.changed_paths(f"{commit.hash}^", commit.hash)):
            return commit.hash
    return None


def _retire(
    memory: Memory,
    lever_attempts: LeverAttemptsBackend,
    gate_activations: GateActivationBackend,
    plan_id: str,
    reason: str,
    action: str,
) -> bool:
    retired = fire_and_capture(
        lever_attempts,
        "mark_plan_obsolete",
        memory.mark_plan_obsolete,
        plan_id,
        reason,
        verify=partial(verify_obsolete_persisted, memory, plan_id),
    )
    if retired:
        log_gate_activation(gate_activations, PLAN_REFRESH_GATE, action, f"{plan_id} {reason}")
    return retired


def refresh_plan(
    plan: EvolutionPlan,
    *,
    vcs: VCSClient,
    head_sha: str,
    validate: Validator,
    now: datetime,
    memory: Memory,
    lever_attempts: LeverAttemptsBackend,
    gate_activations: GateActivationBackend,
    explicit: frozenset[RefreshTrigger] = frozenset(),
) -> RefreshOutcome:
    """Climb the refresh ladder for one pending plan at zero SDK cost.

    The revise rung only records the owed trigger; it is the insertion point
    for the priced revise a later step adds. ``[stale:age]`` retires only a
    plan already recorded as owing a revise (``refresh_trigger`` set), so a
    plan first seen past the bound is owed one sweep before it can retire. A
    retire the lever did not record as persisted returns ``NOOP``.
    """
    plan_id = plan.plan_id
    overlap = _overlap(plan, vcs, head_sha)
    triggers = detect_triggers(plan, overlap=overlap, now=now, explicit=explicit)
    if not triggers:
        return RefreshOutcome(plan_id, RefreshKind.NOOP, triggers)
    defect = validate(plan)
    if defect is None and not triggers & _REVISE_DEMANDING:
        if not memory.stamp_plan_refreshed(
            plan_id, base_sha=head_sha, refreshed_at=now.isoformat(),
        ):
            return RefreshOutcome(plan_id, RefreshKind.NOOP, triggers)
        log_gate_activation(
            gate_activations, PLAN_REFRESH_GATE, ACTION_RESTAMPED,
            f"{plan_id} {','.join(sorted(triggers))} {head_sha[:12]}",
        )
        return RefreshOutcome(plan_id, RefreshKind.RESTAMPED, triggers)
    if defect is not None and overlap:
        sha = _shipping_commit(plan, vcs, head_sha)
        if sha is not None:
            reason = f"[stale:shipped:{sha}]"
            if not _retire(
                memory, lever_attempts, gate_activations, plan_id, reason, ACTION_STALE_SHIPPED,
            ):
                return RefreshOutcome(plan_id, RefreshKind.NOOP, triggers)
            return RefreshOutcome(plan_id, RefreshKind.STALE_SHIPPED, triggers, reason)
    anchor = _anchor(plan)
    if (
        plan.refresh_trigger is not None
        and anchor is not None
        and now - anchor >= timedelta(days=REFRESH_OBSOLETE_AGE_DAYS)
    ):
        reason = "[stale:age]"
        if not _retire(memory, lever_attempts, gate_activations, plan_id, reason, ACTION_STALE_AGE):
            return RefreshOutcome(plan_id, RefreshKind.NOOP, triggers)
        return RefreshOutcome(plan_id, RefreshKind.STALE_AGE, triggers, reason)
    trigger = next(t for t in TRIGGER_PRECEDENCE if t in triggers)
    if memory.stamp_refresh_owed(plan_id, trigger):
        log_gate_activation(
            gate_activations, PLAN_REFRESH_GATE, ACTION_REVISE_OWED,
            f"{plan_id} {trigger} {defect or ''}",
        )
    return RefreshOutcome(plan_id, RefreshKind.REVISE_OWED, triggers, defect)


def refresh_pending_plans(
    memory: Memory,
    *,
    vcs: VCSClient,
    head_sha: str,
    validate: Validator,
    now: datetime,
    lever_attempts: LeverAttemptsBackend,
    gate_activations: GateActivationBackend,
    explicit: Mapping[str, frozenset[RefreshTrigger]] = _NO_EXPLICIT,
) -> tuple[RefreshOutcome, ...]:
    """Refresh the oldest :data:`MAX_REFRESH_PLANS_PER_SWEEP` pending plans."""
    pending = sorted(memory.get_pending_plans(), key=lambda p: (p.created_at, p.plan_id))
    return tuple(
        refresh_plan(
            p,
            vcs=vcs,
            head_sha=head_sha,
            validate=validate,
            now=now,
            memory=memory,
            lever_attempts=lever_attempts,
            gate_activations=gate_activations,
            explicit=explicit.get(p.plan_id, frozenset()),
        )
        for p in pending[:MAX_REFRESH_PLANS_PER_SWEEP]
    )
