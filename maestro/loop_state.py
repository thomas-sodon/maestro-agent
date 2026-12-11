"""Mechanical loop state — request queues and loop counters (proposal 170).

:class:`LoopStateStore` owns ``loop_state.json``; every read-modify-write runs
through :meth:`LoopStateStore.mutate` under ``file_lock``. Imports only the
standard library and :mod:`maestro.fileutil`, so no cycle with consciousness.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

from maestro.fileutil import atomic_write, file_lock

logger = logging.getLogger(__name__)

T = TypeVar("T")

LOOP_STATE_FILENAME = "loop_state.json"
SELF_MODEL_FILENAME = "self_model.json"
MAX_QUEUE_ITEMS = 10
MAX_USER_REQUEST_CHARS = 200
LEGACY_LOOP_STATE_KEYS: tuple[str, ...] = (
    "pending_user_requests", "enqueued_instruction_ids", "pending_pr_requests", "evolution_count", "awakened_at")


@dataclass
class PendingPRRequest:
    """One ``pending_pr_requests`` entry; ``pr_branch`` is the PR head ref."""

    directive: str
    pr_branch: str | None = None


@dataclass(frozen=True)
class UserRequestSource:
    """The ``messages.jsonl`` id an enqueued ``pending_user_requests`` text came from."""

    request: str
    message_id: str


@dataclass(frozen=True)
class DequeuedUserRequest:
    """A popped user request plus its source message id (``None`` when unsourced)."""

    request: str
    source_message_id: str | None


@dataclass
class LoopState:
    """The mechanical loop state persisted in ``loop_state.json``."""

    pending_user_requests: list[str] = field(default_factory=list)
    # Ids already appended to pending_user_requests (#4602), same transaction.
    enqueued_instruction_ids: list[str] = field(default_factory=list)
    # Source message id per queued text, written/popped in the queue's own mutate.
    user_request_sources: list[UserRequestSource] = field(default_factory=list)
    pending_pr_requests: list[PendingPRRequest] = field(default_factory=list)
    evolution_count: int = 0
    awakened_at: str = ""


def truncate_user_request(s: str) -> str:
    """Cap a user request at :data:`MAX_USER_REQUEST_CHARS` (ellipsis rule)."""
    if len(s) <= MAX_USER_REQUEST_CHARS:
        return s
    return s[: MAX_USER_REQUEST_CHARS - 1] + "…"


def _coerce_pending_pr_requests(val: Any) -> list[PendingPRRequest]:
    """Coerce v1 ``list[str]`` / v2 ``list[dict]``; never truncates a directive."""
    if not isinstance(val, list):
        return []
    out: list[PendingPRRequest] = []
    for item in val:
        if isinstance(item, PendingPRRequest):
            item = asdict(item)
        if isinstance(item, str):
            if item.strip():
                out.append(PendingPRRequest(directive=item))
        elif isinstance(item, dict):
            directive = item.get("directive")
            if not isinstance(directive, str) or not directive.strip():
                continue
            pr_branch = item.get("pr_branch")
            if pr_branch is not None and not isinstance(pr_branch, str):
                pr_branch = None
            out.append(PendingPRRequest(directive=directive, pr_branch=pr_branch))
    return out


def _coerce_user_requests(val: Any) -> list[str]:
    """Coerce a ``pending_user_requests`` value; blank / non-str items drop."""
    if isinstance(val, str):
        val = [val]
    if not isinstance(val, list):
        return []
    return [truncate_user_request(i) for i in val if isinstance(i, str) and i.strip()]


def _coerce_ids(val: Any) -> list[str]:
    """Keep only the string ids of an ``enqueued_instruction_ids`` value."""
    if not isinstance(val, list):
        return []
    return [item for item in val if isinstance(item, str)]


def _coerce_user_request_sources(val: Any) -> list[UserRequestSource]:
    """Keep well-formed sources (non-blank str request and message_id)."""
    if not isinstance(val, list):
        return []
    out: list[UserRequestSource] = []
    for item in val:
        if isinstance(item, UserRequestSource):
            request: Any = item.request
            message_id: Any = item.message_id
        elif isinstance(item, dict):
            request, message_id = item.get("request"), item.get("message_id")
        else:
            continue
        if (isinstance(request, str) and request.strip()
                and isinstance(message_id, str) and message_id.strip()):
            out.append(UserRequestSource(truncate_user_request(request), message_id))
    return out


def _prune_sources(
    sources: list[UserRequestSource], queue: list[str],
) -> list[UserRequestSource]:
    """Keep, per text, only the oldest *k* sources (*k* = its queue count).

    Oldest-first matches FIFO pop and head-keep, so a capped duplicate's
    source is the one dropped.
    """
    budget = {text: queue.count(text) for text in set(queue)}
    kept: list[UserRequestSource] = []
    for src in sources:
        if budget.get(src.request, 0) > 0:
            budget[src.request] -= 1
            kept.append(src)
    return kept


def _coerce_count(val: Any) -> int:
    """Coerce ``evolution_count``: float → int; bool, negative, non-int → 0."""
    if isinstance(val, bool):
        return 0
    if isinstance(val, float):
        val = int(val)
    if not isinstance(val, int) or val < 0:
        return 0
    return val


def _head_keep[I](name: str, items: list[I]) -> list[I]:
    """Keep the first :data:`MAX_QUEUE_ITEMS` of a FIFO queue, naming a drop."""
    if len(items) <= MAX_QUEUE_ITEMS:
        return items
    dropped = len(items) - MAX_QUEUE_ITEMS
    logger.warning(
        "loop_state.json %s over the %d-item cap — dropped %d entr%s (head-keep)",
        name, MAX_QUEUE_ITEMS, dropped, "y" if dropped == 1 else "ies",
    )
    return items[:MAX_QUEUE_ITEMS]


def _normalise(state: LoopState) -> LoopState:
    """Apply the caps and coercions shared by load and save."""
    awakened = state.awakened_at if isinstance(state.awakened_at, str) else ""
    queue = _head_keep(
        "pending_user_requests", _coerce_user_requests(state.pending_user_requests))
    return LoopState(
        pending_user_requests=queue,
        enqueued_instruction_ids=_coerce_ids(state.enqueued_instruction_ids)[-MAX_QUEUE_ITEMS:],
        user_request_sources=_prune_sources(
            _coerce_user_request_sources(state.user_request_sources), queue),
        pending_pr_requests=_head_keep(
            "pending_pr_requests", _coerce_pending_pr_requests(state.pending_pr_requests)),
        evolution_count=_coerce_count(state.evolution_count),
        awakened_at=awakened,
    )


def _from_dict(data: dict[str, Any]) -> LoopState:
    """Build a normalised :class:`LoopState` from a raw dict (unknown keys drop)."""
    known = {f.name for f in fields(LoopState)}
    state = LoopState(**{k: v for k, v in data.items() if k in known})
    return _normalise(state)


def _serialise(state: LoopState) -> str:
    return json.dumps(asdict(state), indent=2)


def _read_dict(path: Path) -> dict[str, Any] | None:
    """Raw-read a JSON object; ``None`` when absent, raise on corruption."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} is not a JSON object")
    return data


class LoopStateStore:
    """Owner of ``loop_state.json`` (proposal 170)."""

    def __init__(self, memory_dir: Path) -> None:
        self.path = memory_dir / LOOP_STATE_FILENAME

    def load(self) -> LoopState:
        """Unlocked, side-effect-free read; corrupt input raises."""
        data = _read_dict(self.path)
        return LoopState() if data is None else _from_dict(data)

    def mutate(self, fn: Callable[[LoopState], T]) -> T:
        """Re-read → *fn* → normalise → write, one lock; *fn* calls no Consciousness or mutate."""
        with file_lock(self.path):
            state = self.load()
            result = fn(state)
            atomic_write(self.path, _serialise(_normalise(state)))
            return result

    def dequeue_user_request(self) -> DequeuedUserRequest | None:
        """Pop the head of the **live** ``pending_user_requests`` (#4403).

        The first source whose text matches is popped in the same mutate.
        """

        def _pop(state: LoopState) -> DequeuedUserRequest | None:
            if not state.pending_user_requests:
                return None
            request = state.pending_user_requests.pop(0)
            source_id: str | None = None
            for i, src in enumerate(state.user_request_sources):
                if src.request == request:
                    source_id = state.user_request_sources.pop(i).message_id
                    break
            return DequeuedUserRequest(request=request, source_message_id=source_id)

        return self.mutate(_pop)

    def dequeue_pr_request(self, selected: PendingPRRequest) -> PendingPRRequest | None:
        """Remove the first live entry equal to *selected*; ``None`` if gone."""

        def _pop(state: LoopState) -> PendingPRRequest | None:
            for i, live in enumerate(state.pending_pr_requests):
                if live == selected:
                    return state.pending_pr_requests.pop(i)
            return None

        return self.mutate(_pop)

    def increment_evolution(self) -> LoopState:
        """Bump ``evolution_count`` in one :meth:`mutate`; return the state."""

        def _bump(state: LoopState) -> LoopState:
            state.evolution_count += 1
            return state

        return self.mutate(_bump)


def _merge_list[I](live: list[I], legacy: list[I]) -> list[I]:
    merged, spare = list(live), list(live)
    for item in legacy:
        if item in spare:
            spare.remove(item)
        else:
            merged.append(item)
    return merged


def carry_legacy_loop_state(memory_dir: Path) -> bool:
    """Merge legacy keys from ``self_model.json`` into loop state, then strip.

    Idempotent; lock order self-model then loop state; returns whether legacy
    keys were carried.
    """
    model_path = memory_dir / SELF_MODEL_FILENAME
    store = LoopStateStore(memory_dir)
    with file_lock(model_path):
        raw = _read_dict(model_path)
        legacy_present = raw is not None and any(k in raw for k in LEGACY_LOOP_STATE_KEYS)
        with file_lock(store.path):
            live_raw = _read_dict(store.path)
            live = LoopState() if live_raw is None else _from_dict(live_raw)
            legacy = _from_dict(raw) if raw is not None and legacy_present else LoopState()
            merged = _normalise(LoopState(
                pending_user_requests=_merge_list(
                    live.pending_user_requests, legacy.pending_user_requests),
                enqueued_instruction_ids=_merge_list(
                    live.enqueued_instruction_ids, legacy.enqueued_instruction_ids),
                user_request_sources=live.user_request_sources,
                pending_pr_requests=_merge_list(
                    live.pending_pr_requests, legacy.pending_pr_requests),
                evolution_count=max(live.evolution_count, legacy.evolution_count),
                awakened_at=(legacy.awakened_at or live.awakened_at
                             or datetime.now(UTC).isoformat()),
            ))
            wrote = live_raw is None or merged != live
            if wrote:
                atomic_write(store.path, _serialise(merged))
        if raw is not None and legacy_present:
            for key in LEGACY_LOOP_STATE_KEYS:
                raw.pop(key, None)
            atomic_write(model_path, json.dumps(raw, indent=2))
    return legacy_present
