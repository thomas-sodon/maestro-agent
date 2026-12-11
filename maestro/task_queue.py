"""Mutable on-disk queue of candidate tasks awaiting execution.

The queue has no writer since self-directed generation was retired
(proposal 169); ``_run_task_phase`` drains a surviving legacy head. The queue is persisted as JSON (not JSONL) because
entries are pruned, reordered, and edited — JSONL's append-only invariant
would not fit. Reads and writes go through :func:`fileutil.atomic_write`
so a crash mid-write cannot corrupt the file.
"""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from maestro.fileutil import atomic_write, file_lock

logger = logging.getLogger("maestro")

def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _new_task_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class QueuedTask:
    task_id: str = field(default_factory=_new_task_id)
    goal: str = ""
    linked_question: str | None = None
    rationale: str | None = None
    created_at: str = field(default_factory=_now_iso)
    last_touched_at: str = field(default_factory=_now_iso)


def normalize_task(task: QueuedTask) -> QueuedTask | None:
    """Apply the queue's defensive cleaning to *task*, or ``None`` to drop it.

    Mirrors :meth:`TaskQueue.load`'s per-item cleaning so both backends yield
    identical ``load()`` output regardless of substrate: a blank goal drops the
    task, a blank / missing ``task_id`` is regenerated, a non-string
    ``created_at`` collapses to ``""`` and a non-string ``last_touched_at`` to
    the coerced ``created_at`` (so the SQLite path's ``NOT NULL`` timestamp
    columns can never see ``None``), non-string ``linked_question`` /
    ``rationale`` collapse to ``None``. The JSON backend
    cleans on read; :class:`~maestro.state_store.SqliteTaskQueue` cleans on
    write so every read path (``load`` / ``head`` / ``pop_head``) is
    substrate-parity-clean.
    """
    if not isinstance(task.goal, str) or not task.goal.strip():
        return None
    task_id = (
        task.task_id
        if isinstance(task.task_id, str) and task.task_id
        else _new_task_id()
    )
    created_at = task.created_at if isinstance(task.created_at, str) else ""
    last_touched_at = (
        task.last_touched_at
        if isinstance(task.last_touched_at, str)
        else created_at
    )
    return replace(
        task,
        task_id=task_id,
        created_at=created_at,
        last_touched_at=last_touched_at,
        linked_question=(
            task.linked_question
            if isinstance(task.linked_question, str)
            else None
        ),
        rationale=(
            task.rationale if isinstance(task.rationale, str) else None
        ),
    )


@runtime_checkable
class TaskQueueBackend(Protocol):
    """Structural contract shared by the JSON and SQLite task-queue backends.

    ``MaestroAgent`` holds exactly one backend and never branches on which; the
    two implementations — :class:`TaskQueue` (the JSON file) and
    :class:`~maestro.state_store.SqliteTaskQueue` (the SQLite store) — satisfy
    this surface structurally, so the construction seam is the only site that
    knows which is live. Mirrors the house ``@runtime_checkable``
    :class:`typing.Protocol` idiom of
    :class:`~maestro.providers.base.Provider` and
    :class:`~maestro.settlement_record_reconciler.SettlementReconciler`:
    ``@runtime_checkable`` enables a structural ``isinstance`` check of the
    surface (method presence only — it does not verify signatures).
    """

    def load(self) -> list[QueuedTask]:
        """Return every queued task in FIFO order."""
        ...

    def save(self, items: list[QueuedTask]) -> None:
        """Replace the queue with *items*, preserving their order."""
        ...

    def head(self) -> QueuedTask | None:
        """Return the FIFO head without removing it, or ``None`` if empty."""
        ...

    def pop_head(self) -> QueuedTask | None:
        """Remove and return the FIFO head, or ``None`` if empty."""
        ...


class TaskQueue:
    """JSON-backed FIFO of :class:`QueuedTask` items.

    :meth:`pop_head` takes the :func:`~maestro.fileutil.file_lock` across its
    load → save span. A bare :meth:`save` is a whole-state replacement with
    *no* lost-update protection; since the queue has no writer (proposal 169)
    it is retained only for the Protocol's parity surface and for the callers
    that hold no concurrently-mutated state — seeding
    (:meth:`~maestro.state_store.SqliteTaskQueue._maybe_seed`,
    :meth:`~maestro.state_store.StateStore._migrate_task_queue`) and tests.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> list[QueuedTask]:
        if not self._path.exists():
            return []
        try:
            raw = self._path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            logger.warning("Failed to load task_queue.json; treating as empty",
                           exc_info=True)
            return []
        if not isinstance(data, list):
            return []
        known = {f.name for f in fields(QueuedTask)}
        out: list[QueuedTask] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            filtered = {k: v for k, v in item.items() if k in known}
            goal = filtered.get("goal")
            if not isinstance(goal, str) or not goal.strip():
                continue
            if "task_id" not in filtered or not isinstance(
                filtered["task_id"], str,
            ) or not filtered["task_id"]:
                filtered["task_id"] = _new_task_id()
            if "created_at" not in filtered or not isinstance(
                filtered.get("created_at"), str,
            ):
                filtered["created_at"] = ""
            if "last_touched_at" not in filtered or not isinstance(
                filtered.get("last_touched_at"), str,
            ):
                filtered["last_touched_at"] = filtered["created_at"]
            for opt in ("linked_question", "rationale"):
                val = filtered.get(opt)
                if val is not None and not isinstance(val, str):
                    filtered[opt] = None
            out.append(QueuedTask(**filtered))
        return out

    def save(self, items: list[QueuedTask]) -> None:
        payload = json.dumps([asdict(t) for t in items], indent=2)
        atomic_write(self._path, payload)

    def head(self) -> QueuedTask | None:
        items = self.load()
        return items[0] if items else None

    def pop_head(self) -> QueuedTask | None:
        with file_lock(self._path):
            items = self.load()
            if not items:
                return None
            head = items[0]
            self.save(items[1:])
        return head
