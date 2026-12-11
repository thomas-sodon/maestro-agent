"""Mint admission: reviewable WIP decided before the priced call (proposal 165).

:func:`admit_mint` runs right after fuel selection and before any session or
SDK call. It is pure: no SDK, host, subprocess or file I/O. Each selected fuel
appends one row to ``fuel_selections.jsonl`` (:func:`record_fuel_selection`),
the reader for the operator's later fuel-count decision. :func:`replay_admission`
lets ``maestro plan-eval --validator admission`` measure the cap offline.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from maestro.evolution_submission import (
    GAP_LIVE_STATUSES,
    gap_has_live_plan,
    gap_plan_disposition,
)
from maestro.fileutil import append_jsonl_row

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime
    from pathlib import Path

    from maestro.evolution_fuel import EvolutionFuel
    from maestro.memory import EvolutionPlan
    from maestro.planning.plan_corpus import PlanDraft
    from maestro.planning.plan_replay import ReplayContext, Verdict

logger = logging.getLogger("maestro")

MintRefusal = Literal["throttled", "gap-live", "slots-full", "wip-primacy"]

FUEL_SELECTIONS_FILENAME = "fuel_selections.jsonl"
#: The live-slot cap the offline replay measures (the G-C operator target).
REPLAY_MINT_CAP = 2


@dataclass(frozen=True)
class MintAdmission:
    """The admission verdict; ``reason`` is ``None`` iff ``admitted``."""

    admitted: bool
    reason: MintRefusal | None
    live_slots: int


def _slot_keys(plans: Sequence[EvolutionPlan], retry_budget: int) -> frozenset[str]:
    """One slot per gap-pinned proposal live on its gap.

    The key is ``parent_plan_id``, else ``plan_id``.

    A plan with no ``issue_number`` is not a gap mint and holds no slot.
    """
    return frozenset(
        p.parent_plan_id or p.plan_id
        for p in plans
        if p.issue_number is not None
        and gap_plan_disposition(p, retry_budget) == "live"
    )


def admit_mint(
    fuel: EvolutionFuel,
    *,
    plans: Sequence[EvolutionPlan],
    cap: int,
    retry_budget: int,
    throttled: bool,
    wip_owns_slot: Callable[[], bool],
) -> MintAdmission:
    """Decide whether *fuel* may mint, in a fixed order.

    1. ``throttled`` — refused while the budget throttle is active.
    2. ``gap-live`` — at most one live plan per gap. This repeats
       ``select_evolution_fuel``'s live-plan skip, which sees ``drafted``
       through ``GAP_LIVE_STATUSES``.
    3. ``slots-full`` — at most *cap* live gap-pinned mint slots, one per
       proposal (``parent_plan_id``, else ``plan_id``); red-gate fuel may
       exceed *cap* by one.
    4. ``wip-primacy`` — WIP primacy, for non-red fuel only; *wip_owns_slot*
       is called at most once, and only when every earlier arm admits.

    The ``max_plans_per_gap`` attempt bound is owned by
    ``select_evolution_fuel``'s tripwire: a gap at that cap is never selected,
    so it never reaches here. Lineage belongs to the mint workflow;
    admission takes no lineage input.
    """
    live = len(_slot_keys(plans, retry_budget))
    red = fuel.bypasses_gates
    reason: MintRefusal | None = None
    if throttled:
        reason = "throttled"
    elif gap_has_live_plan(plans, fuel.issue.number, retry_budget):
        reason = "gap-live"
    elif live >= cap + (1 if red else 0):
        reason = "slots-full"
    elif not red and wip_owns_slot():
        reason = "wip-primacy"
    return MintAdmission(admitted=reason is None, reason=reason, live_slots=live)


def record_fuel_selection(
    path: Path,
    fuel: EvolutionFuel,
    *,
    label_actor: str | None,
    admitted: bool,
    reason: str | None,
    now: datetime,
) -> None:
    """Append one ``fuel_selections.jsonl`` row for a selected fuel."""
    append_jsonl_row(path, {
        "timestamp": now.isoformat(),
        "issue_number": fuel.issue.number,
        "gap_label": fuel.label,
        "fuel_class": fuel.fuel_class,
        "trust": fuel.trust,
        "label_actor": label_actor,
        "admitted": admitted,
        "reason": reason,
    })


def load_fuel_selections(path: Path) -> list[dict[str, object]]:
    """Every ``fuel_selections.jsonl`` row, oldest first; ``[]`` when absent."""
    if not path.exists():
        return []
    rows: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            logger.debug("fuel_selections: skipping a malformed line")
            continue
        if not isinstance(row, dict):
            logger.debug("fuel_selections: skipping a non-object line")
            continue
        rows.append(row)
    return rows


def replay_admission(draft: PlanDraft, ctx: ReplayContext) -> Verdict:
    """Replay the live-slot cap at ``REPLAY_MINT_CAP`` over the cut ledgers.

    Counts distinct slot keys over the priors whose status at the cut-off is
    in ``GAP_LIVE_STATUSES``. Withheld (refined) priors are absent from
    ``prior_plans``, so they are not counted — a known under-count. A ``failed``
    prior under its retry budget is not counted either: the replay has no ``failure_count``. Admission decides
    at mint time, so under the default ``--cutoff reviewed_at`` a prior minted
    after the target but before its review is counted too — an over-count;
    ``--cutoff created_at`` measures the live set at mint time. A slice
    draft's own proposal is never counted against it: its sibling slices are
    priors (emitted microseconds apart), but live admission never adds a slice
    to an existing proposal, so that slot is the draft's own. Only gap-pinned
    priors (an ``issue_number``) count, as live admission does.
    """
    keys = {
        p.parent_plan_id or p.plan_id
        for p in ctx.prior_plans
        if p.issue_number is not None
        and ctx.prior_status.get(p.plan_id) in GAP_LIVE_STATUSES
    }
    if draft.parent_plan_id:
        keys.discard(draft.parent_plan_id)
    return "refuse" if len(keys) >= REPLAY_MINT_CAP else "keep"
