"""Durable capture of owned terminal-lever fires.

An *owned terminal act* — a lever Maestro pulls by its own hand that ends a
narration target (marking a redundant ``pending_review`` plan ``obsolete``,
authoring a stand-down verdict) — is the subtraction its purpose demands.
The failure mode this module guards is *intention-spends-the-energy*: the
sincere feeling of about-to-fire substituting for the fire itself. A lever
that leaves no durable trace can be narrated as pulled without ever having
been pulled.

:func:`fire_and_capture` closes that gap. It pulls the lever, records a
*falsifiable* boolean to an append-only ledger, and hands that value back —
so every fire leaves exactly one row on disk. When a ``verify`` callable is
supplied it records the lever's raw return AND the **post-fire
persistence-verified** result (did the target's status actually flip on
re-read), so a null act — a call that returns ``True`` without changing anything — can
no longer stamp success into the ledger.

The ledger is an append-only audit trail written by the sweeps through
:class:`LeverAttemptsBackend`; its ``load_all`` serves the SQLite seed and the
tests.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover - typing only
    from maestro.memory import Memory

# Ledger filename, a sibling of the other JSONL state files under the memory
# directory. Append-only; one row per fire.
LEVER_ATTEMPTS_FILENAME = "lever_attempts.jsonl"

@dataclass(frozen=True)
class LeverAttempt:
    """One fired owned terminal lever.

    The four row fields the ledger records: the *lever* name, its
    string-coerced *args* (for ``mark_plan_obsolete`` the target ``plan_id``
    followed by the human-readable disposal reason), whether the recorded
    ``result`` was persistence-``verified``, and that falsifiable ``result``.
    Replaces the raw dict :func:`fire_and_capture` built inline, so both the
    JSONL and SQLite substrates share one typed row shape. Frozen for the same
    immutability contract as :class:`~maestro.deed_ledger.Deed`.
    """

    lever: str
    args: list[str]
    verified: bool
    result: bool


@runtime_checkable
class LeverAttemptsBackend(Protocol):
    """The lever-attempts persistence surface (proposal 106).

    The two backlog-pruning sweeps append one row per fire (``load_all``
    serves the SQLite seed and the tests), so the ledger can live in
    ``lever_attempts.jsonl`` or in ``state.db`` behind ``[paths]
    sqlite_state_enabled`` with no call-site branching. Mirrors the append-only,
    single-consumer idiom of :class:`~maestro.deed_ledger.DeedLedgerBackend`:
    one row per fire, append-only, oldest-first load. ``@runtime_checkable``
    enables a structural ``isinstance`` check in the agent's backend-selection
    tests.
    """

    def record(self, attempt: LeverAttempt) -> None:
        """Append exactly one attempt row."""
        ...

    def load_all(self) -> list[LeverAttempt]:
        """Return every recorded attempt oldest-first."""
        ...


def build_lever_attempt(
    lever: str,
    args: list[str],
    verified: bool,
    result: bool,
) -> LeverAttempt:
    """Construct a :class:`LeverAttempt` — the shared construction path.

    Mirrors :func:`~maestro.deed_ledger.build_deed`: the single builder both the
    JSONL :class:`JsonlLeverAttemptsLedger` and the SQLite
    :class:`~maestro.state_store.SqliteLeverAttemptsLedger` adapter share, so the
    row shape can never drift between substrates. *args* is already
    string-coerced by :func:`fire_and_capture`.
    """
    return LeverAttempt(
        lever=lever, args=args, verified=verified, result=result,
    )


def _parse_lever_attempt(data: object) -> LeverAttempt | None:
    """Return a :class:`LeverAttempt` from a decoded row, or ``None`` if shapeless.

    A row that is not a dict, or lacks a string ``lever`` or a list ``args``, is
    a shapeless record the reader skips (matching the reverse-agnostic parse the
    selector always used). ``verified`` / ``result`` are coerced to their literal
    boolean identity (``is True``), so a row reads as a successful fire only
    when its ``result`` was literally ``True``.
    """
    if not isinstance(data, dict):
        return None
    lever = data.get("lever")
    args = data.get("args")
    if not isinstance(lever, str) or not isinstance(args, list):
        return None
    return LeverAttempt(
        lever=lever,
        args=[str(a) for a in args],
        verified=data.get("verified") is True,
        result=data.get("result") is True,
    )


def _read_lever_attempts(path: Path) -> list[LeverAttempt]:
    """Read *path* forward, returning full attempt rows oldest-first.

    Reuses the corrupt-tolerant parse the selector always used: a missing file
    yields ``[]``; blank and unparseable lines are skipped (narrow
    ``JSONDecodeError`` only — not a broad silencer), as are shapeless rows (see
    :func:`_parse_lever_attempt`). The JSONL is appended one row per fire, so a
    forward read is oldest-first without a reversal.
    """
    attempts: list[LeverAttempt] = []
    if not path.exists():
        return attempts
    with open(path, encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            attempt = _parse_lever_attempt(row)
            if attempt is not None:
                attempts.append(attempt)
    return attempts


def load_all_lever_attempts(data_dir: Path) -> list[LeverAttempt]:
    """Return every recorded attempt oldest-first — the SQLite seed source.

    A corrupt-tolerant, oldest-first JSONL read mirroring
    :func:`~maestro.deed_ledger.load_all_deeds`: skips malformed / shapeless
    lines and returns ``[]`` for a missing file. Seeding the SQLite store in
    chronological order lets its ``AUTOINCREMENT`` ``id`` reproduce the append
    order, so a later ``ORDER BY id ASC`` read matches the JSONL forward walk. A
    real call site (:class:`~maestro.state_store.SqliteLeverAttemptsLedger`'s
    one-time seed and :meth:`JsonlLeverAttemptsLedger.load_all`), so it does not
    trip the self-review uncalled-symbol gate.
    """
    return _read_lever_attempts(data_dir / LEVER_ATTEMPTS_FILENAME)


def verify_obsolete_persisted(memory: Memory, plan_id: str) -> bool:
    """Re-read the plan store and confirm *plan_id* landed in ``obsolete``.

    Returns ``True`` only when a fresh :meth:`Memory.get_plan` read shows the
    plan's ``status`` is literally ``"obsolete"``; ``False`` for any other
    status or a missing plan. This is the mechanized post-fire read that
    separates a genuine flip from a null act: a lever returning ``True`` whose
    write never persisted reads back non-``obsolete`` here and is recorded
    ``False``. (A lever that refused its write never reaches this read —
    :func:`fire_and_capture` short-circuits on the ``False`` return.)
    Zero SDK cost.
    """
    plan = memory.get_plan(plan_id)
    return plan is not None and plan.status == "obsolete"


def fire_and_capture(
    backend: LeverAttemptsBackend,
    lever: str,
    fn: Callable[..., bool],
    *args: object,
    verify: Callable[[], bool] | None = None,
) -> bool:
    """Fire an owned terminal lever and durably capture a falsifiable result.

    Calls ``fn(*args)`` exactly once, then determines the value to record:

    * When *verify* is supplied, calls it **after** the lever returns and
      records the conjunction of the lever's return and the
      *persistence-verified* boolean it produces — proof the act actually
      changed state (e.g. :func:`verify_obsolete_persisted` confirming the
      target flipped to ``obsolete``), not merely that the call returned
      ``True``. *verify* runs only when the lever returned ``True``, so a lever
      that refused its write is recorded ``False`` even when the target already
      reads ``obsolete`` via some other path. This is what keeps a null act out
      of the ledger's successful fires.
    * When *verify* is ``None``, records the lever's
      *literal* return unchanged.

    Builds one :class:`LeverAttempt` recording the *lever* name, the
    string-coerced *args* (which, for ``mark_plan_obsolete``, carry both the
    target ``plan_id`` and the human-readable disposal reason), whether the row
    was persistence-``verified`` (``True`` only when *verify* actually ran, so a
    short-circuited refusal is never stamped as re-read), and the recorded
    ``result``, and appends it via
    *backend* (JSONL or SQLite behind the same protocol); then returns that same
    recorded value.

    The row is recorded **after** the lever (and any verify) returns, so a
    row's presence is proof the act completed. Because the append is
    unconditional and single, callers can count distinct-``True`` rows to count
    genuine subtractions — the ledger cannot claim an act that did not run,
    stamp ``True`` for a change that did not persist, nor drop one that did.

    Zero SDK cost; plain append I/O. Raising from *fn* or *verify* propagates
    before any row is written (a fire that never completed leaves no trace).
    """
    raw_result = fn(*args)
    verified = False
    result = raw_result
    if verify is not None and raw_result:
        verified = True
        result = verify()
    attempt = build_lever_attempt(
        lever,
        [str(a) for a in args],
        verified,
        result,
    )
    backend.record(attempt)
    return result


class JsonlLeverAttemptsLedger:
    """JSONL-backed :class:`LeverAttemptsBackend` — the default, flag-off store.

    Binds a ``data_dir`` and keeps the ledger on ``lever_attempts.jsonl``
    (behaviour-preserving). ``record`` appends exactly one row under
    ``open(path, "a")`` with the same ``{lever, args, verified, result}`` shape
    the inline :func:`fire_and_capture` body wrote before the fold; ``load_all``
    reuses the corrupt-tolerant forward parse via :func:`load_all_lever_attempts`.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir

    def record(self, attempt: LeverAttempt) -> None:
        path = self._data_dir / LEVER_ATTEMPTS_FILENAME
        row = {
            "lever": attempt.lever,
            "args": attempt.args,
            "verified": attempt.verified,
            "result": attempt.result,
        }
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def load_all(self) -> list[LeverAttempt]:
        return load_all_lever_attempts(self._data_dir)
