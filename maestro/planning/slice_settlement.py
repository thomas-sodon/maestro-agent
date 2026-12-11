"""Slice settlement verdict for multi-PR evolution proposals (proposal 167).

The single owner of *"has this slice's PR landed?"*. A slice PR closed without
merging must not read as done, so the verdict is four-way and derived from
``MergeTruth.branch_landed`` (with ``settled`` telling closed from open):
``LANDED | CLOSED_UNLANDED | OPEN | NO_PR``. Only ``LANDED`` advances or
completes a proposal's chain; a ``CLOSED_UNLANDED`` eligible slice pauses it.

Pure: the PR-number parser and the merge-truth door are injected by the caller,
so merge state is read only through the chokepoint it passes.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from maestro.memory import EvolutionPlan
    from maestro.pr_facts import MergeTruth


class SliceSettlement(StrEnum):
    """Where a slice's PR stands against ``main``."""

    LANDED = "landed"
    CLOSED_UNLANDED = "closed_unlanded"
    OPEN = "open"
    NO_PR = "no_pr"


def slice_settlement(
    slice_plan: EvolutionPlan,
    *,
    pr_number_from_url: Callable[[str], int],
    is_pr_settled: Callable[[int], MergeTruth],
) -> SliceSettlement:
    """Return *slice_plan*'s settlement verdict.

    No ``pr_url``, or one *pr_number_from_url* rejects with ``ValueError``,
    names no PR → ``NO_PR`` without a merge read. Otherwise one
    *is_pr_settled* read: landed → ``LANDED``; settled but unlanded →
    ``CLOSED_UNLANDED``; else ``OPEN``.
    """
    if not slice_plan.pr_url:
        return SliceSettlement.NO_PR
    try:
        pr_num = pr_number_from_url(slice_plan.pr_url)
    except ValueError:
        return SliceSettlement.NO_PR
    truth = is_pr_settled(pr_num)
    if truth.branch_landed:
        return SliceSettlement.LANDED
    if truth.settled:
        return SliceSettlement.CLOSED_UNLANDED
    return SliceSettlement.OPEN
