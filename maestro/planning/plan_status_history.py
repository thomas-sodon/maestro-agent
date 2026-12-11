"""Append-only status history for evolution plans (proposal 160 step 2).

``Memory.update_plan_status``, ``Memory.refine_plan`` and
``Memory.mark_plan_obsolete`` rewrite ``evolution_plans.jsonl`` in place, so the
plan ledger holds only each plan's *final* state. Each of those writers also
appends one :class:`PlanStatusChange` row here, so a replay can ask what a plan's
status was at an instant (:func:`status_as_of`).

This file is not ``events.jsonl`` (the operational journal no reader may assume
a schema of): it is a typed, append-only ledger with its own archive rule — a
history row rotates to cold storage only together with its plan row
(:func:`archive_history`).

Pure apart from the two I/O helpers and the archive pass. No SDK, no journal.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast, get_args

from maestro.fileutil import append_jsonl_row, atomic_write, file_lock

if TYPE_CHECKING:
    from collections.abc import Iterable

    from maestro.memory import EvolutionPlan
    from maestro.types import PlanStatus

logger = logging.getLogger(__name__)

PLAN_STATUS_HISTORY_FILENAME = "plan_status_history.jsonl"

PlanStatusChangeKind = Literal["status", "refine", "obsolete"]

_KINDS: frozenset[str] = frozenset(get_args(PlanStatusChangeKind))

#: Corrupted rows tolerated before :func:`load_plan_status_history` stops
#: logging each one individually (it still skips them all).
_MALFORMED_LOG_LIMIT = 20

#: Final statuses a plan reaches only *after* its approval stamped
#: ``reviewed_at`` (only a later move to ``rejected`` restamps it), so with no history the instant of that
#: later transition is unknown and the plan reads ``approved`` at the cut-off.
_POST_APPROVAL_STATUSES: frozenset[str] = frozenset(
    {"approved", "implemented", "merged", "failed", "blocked"},
)


@dataclass(frozen=True)
class PlanStatusChange:
    """One status write, refine, or obsolete transition of a plan."""

    timestamp: str
    plan_id: str
    kind: PlanStatusChangeKind
    from_status: str
    to_status: str
    reason: str | None = None
    reviewed_at: str | None = None
    content_hash: str = ""
    refused_at_submission: bool = False


def record_plan_status_change(path: Path, change: PlanStatusChange) -> None:
    """Append *change* as one row under ``file_lock(path)`` (partial-tail safe)."""
    append_jsonl_row(path, asdict(change))


def _parse_row(data: object) -> PlanStatusChange | None:
    if not isinstance(data, dict):
        return None
    known = {f.name for f in fields(PlanStatusChange)}
    try:
        change = PlanStatusChange(**{k: v for k, v in data.items() if k in known})
    except TypeError:
        return None
    if change.kind not in _KINDS or not isinstance(change.timestamp, str):
        return None
    if not isinstance(change.plan_id, str):
        return None
    return change


def load_plan_status_history(path: Path) -> list[PlanStatusChange]:
    """Return every parseable history row oldest-first; malformed rows skip."""
    if not path.exists():
        return []
    rows: list[PlanStatusChange] = []
    skipped = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            change = _parse_row(json.loads(line))
        except json.JSONDecodeError:
            change = None
        if change is None:
            skipped += 1
            if skipped <= _MALFORMED_LOG_LIMIT:
                logger.debug("Skipping malformed plan status history row in %s", path)
            continue
        rows.append(change)
    return rows


def status_as_of(
    plan: EvolutionPlan,
    history_rows: Iterable[PlanStatusChange],
    cutoff: str,
) -> PlanStatus:
    """Return *plan*'s status at the instant *cutoff* (ISO, lexical compare).

    The last history row for the plan at or before *cutoff* wins. A plan with
    history rows, none yet at the cut-off, maps the earliest row's
    ``from_status`` through the same ``reviewed_at`` rule below, since that
    status may itself have been reached after the cut-off. A plan
    with no history row at all (minted before history began) falls back to
    ``reviewed_at``, stamped at the human decision and restamped by
    ``Memory.update_plan_status`` on a later move to ``rejected`` (e.g. a
    host-closed PR), so an approved-then-closed plan under-reports as
    ``pending_review`` between approval and closure (safe: it leaks nothing,
    but undercounts ``ACCEPT_IMPL_FAIL`` priors). Once ``reviewed_at <= cutoff`` a rejected plan reads
    ``"rejected"`` and an approval-family final status (``approved`` /
    ``implemented`` / ``merged`` / ``failed`` / ``blocked``) reads
    ``"approved"``, since the time of any later transition is unknown; any
    other case reads ``"pending_review"``.
    """
    own = [row for row in history_rows if row.plan_id == plan.plan_id]
    if own:
        visible = [row for row in own if row.timestamp <= cutoff]
        if not visible:
            first = min(own, key=lambda row: row.timestamp)
            return _reviewed_at_status(plan, first.from_status, cutoff)
        latest = max(visible, key=lambda row: row.timestamp)
        return cast("PlanStatus", latest.to_status)
    return _reviewed_at_status(plan, plan.status, cutoff)


def _reviewed_at_status(plan: EvolutionPlan, known: str, cutoff: str) -> PlanStatus:
    """Map a status known to hold *at some unknown time* back to *cutoff*.

    ``reviewed_at`` is the only decision timestamp, and a later ``rejected``
    write restamps it (see :func:`status_as_of`): before it (or without it)
    the plan was ``pending_review``; after it a rejected status reads
    ``"rejected"`` and an approval-family status reads ``"approved"``.
    """
    if plan.reviewed_at and plan.reviewed_at <= cutoff:
        if known == "rejected":
            return "rejected"
        if known in _POST_APPROVAL_STATUSES:
            return "approved"
    return "pending_review"


def archive_history(path: Path, hot_plan_ids: set[str]) -> None:
    """Rotate history rows whose plan left the hot plan ledger to cold storage.

    Under ``file_lock(path)``: a row stays hot iff its ``plan_id`` is in
    *hot_plan_ids* or the row is unparseable (archival is not a corruption
    recovery tool). The hot file is rewritten first via ``atomic_write``, then
    the cold rows are appended to ``<path>.archive.jsonl`` — the order
    ``Memory.archive`` uses. A pass with nothing to rotate writes nothing.
    """
    if not path.exists():
        return
    archive_path = path.with_suffix(path.suffix + ".archive.jsonl")
    with file_lock(path):
        hot: list[str] = []
        cold: list[str] = []
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                hot.append(line)
                continue
            plan_id = data.get("plan_id") if isinstance(data, dict) else None
            if not isinstance(plan_id, str) or plan_id in hot_plan_ids:
                hot.append(line)
            else:
                cold.append(line)
        if not cold:
            return
        atomic_write(path, "".join(line + "\n" for line in hot))
        with open(archive_path, "a", encoding="utf-8") as f:
            for line in cold:
                f.write(line + "\n")
