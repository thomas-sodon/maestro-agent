"""Defer and re-drive a deployment whose smoke was inconclusive (account rate-limited).

``scripts/safe-deploy.sh`` and ``scripts/deploy-agent.sh`` run this as
``python3 -I`` on the host. A rate-limited ``maestro loop --smoke`` prints the
``MAESTRO_SMOKE_OUTCOME=inconclusive`` marker (``maestro.cli``'s
``format_smoke_inconclusive_marker``) and exits 75; ``safe-deploy.sh`` then
restores the previous version and exits 5, and the agent records a deferral
here so the *same* deployment id is driven again after the reported reset,
within ``MAX_DEFERRALS``. Exits 1, 2 and 4 are never deferred.

Subcommands:

- ``smoke-marker FILE`` prints the marker's ``resets_at`` (epoch or
  ``unknown``); exit 0 when a marker is present, 1 when absent.
- ``defer --state F --deployment-id ID --resets-at N|unknown --now N`` records
  one more deferral and prints ``<retry_after_epoch> <ISO-UTC>``; exit 0 within
  budget, 3 once the budget is spent (the state is left unchanged).
- ``gate --state F --deployment-id ID --now N`` exit 0 to drive (no state, a
  different id, or the retry time has passed), 3 while still deferred (prints
  the ISO retry time).

Any unreadable or malformed state exits 2. ``now`` is always injected, so
nothing here reads a clock. Stdlib only, no syntax newer than Python 3.10.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import NamedTuple

MAX_DEFERRALS = 6
# Margin past the reported reset before the deploy is driven again.
RESET_MARGIN_SECONDS = 120
# Never re-drive sooner than this after the deferral (a reset already past,
# or a clock skew, must not spin the deploy agent).
MIN_DEFER_SECONDS = 300
# Never defer longer than this in one step, whatever the reported reset.
MAX_DEFER_SECONDS = 6 * 3600
# Backoff base when the reset time is unknown (doubling per deferral).
UNKNOWN_RESET_BASE_SECONDS = 1800

_EXIT_OK = 0
_EXIT_ABSENT = 1
_EXIT_ERROR = 2
_EXIT_DEFERRED = 3

_MARKER_RE = re.compile(
    r"MAESTRO_SMOKE_OUTCOME=inconclusive reason=rate_limited resets_at=(\d+|unknown)$"
)


class _NoMarker:
    """Sentinel type: the smoke output carried no inconclusive marker."""

    def __repr__(self) -> str:
        return "NO_MARKER"


NO_MARKER = _NoMarker()


class StateError(ValueError):
    """The deferral state file cannot be read as a deferral record."""


class Deferral(NamedTuple):
    """One deployment's deferral record."""

    deployment_id: str
    deferrals: int
    retry_after: int
    resets_at: int | None


def iso_utc(epoch: int) -> str:
    """Render *epoch* seconds as an ISO-8601 UTC timestamp."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def parse_smoke_marker(text: str) -> int | _NoMarker | None:
    """Return the last marker's ``resets_at`` (``None`` for ``unknown``), or ``NO_MARKER``."""
    found: int | _NoMarker | None = NO_MARKER
    for line in text.splitlines():
        match = _MARKER_RE.search(line.rstrip())
        if match is None:
            continue
        value = match.group(1)
        found = None if value == "unknown" else int(value)
    return found


def compute_retry_after(resets_at: int | None, now: int, count: int) -> int:
    """Return when to drive the deployment again (epoch seconds).

    A known reset retries ``RESET_MARGIN_SECONDS`` after it, clamped to
    ``[now + MIN_DEFER_SECONDS, now + MAX_DEFER_SECONDS]``. An unknown reset
    backs off ``UNKNOWN_RESET_BASE_SECONDS * 2**(count-1)``, capped likewise.
    """
    if resets_at is None:
        step = UNKNOWN_RESET_BASE_SECONDS * (1 << max(count - 1, 0))
        return now + min(step, MAX_DEFER_SECONDS)
    target = resets_at + RESET_MARGIN_SECONDS
    return max(now + MIN_DEFER_SECONDS, min(target, now + MAX_DEFER_SECONDS))


def load_deferral(path: Path) -> Deferral | None:
    """Return the recorded deferral, ``None`` when there is none; ``StateError`` if malformed."""
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StateError(f"{path}: {type(exc).__name__}") from exc
    if not isinstance(raw, dict):
        raise StateError(f"{path}: not a JSON object")
    deployment_id = raw.get("deployment_id")
    count = raw.get("count")
    retry_after = raw.get("retry_after")
    resets_at = raw.get("resets_at")
    if (
        not isinstance(deployment_id, str)
        or not deployment_id
        or not isinstance(count, int)
        or isinstance(count, bool)
        or not isinstance(retry_after, int)
        or isinstance(retry_after, bool)
        or not (resets_at is None or (isinstance(resets_at, int) and not isinstance(resets_at, bool)))
    ):
        raise StateError(f"{path}: malformed deferral record")
    return Deferral(deployment_id, count, retry_after, resets_at)


def record_deferral(path: Path, deployment_id: str, resets_at: int | None, now: int) -> Deferral | None:
    """Record one more deferral of *deployment_id*; ``None`` once the budget is spent.

    The count carries over only for the same id. The write is atomic (a
    sibling tmp file, then ``replace``) and UTF-8; an exhausted budget writes
    nothing.
    """
    prior = load_deferral(path)
    count = prior.deferrals + 1 if prior is not None and prior.deployment_id == deployment_id else 1
    if count > MAX_DEFERRALS:
        return None
    deferral = Deferral(deployment_id, count, compute_retry_after(resets_at, now, count), resets_at)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(
            {
                "deployment_id": deferral.deployment_id,
                "count": deferral.deferrals,
                "retry_after": deferral.retry_after,
                "resets_at": deferral.resets_at,
            }
        ),
        encoding="utf-8",
    )
    tmp.replace(path)
    return deferral


def _parse_resets_at(value: str) -> int | None:
    if value == "unknown":
        return None
    if not value.isdigit():
        raise argparse.ArgumentTypeError(f"resets_at must be an epoch or 'unknown', got {value!r}")
    return int(value)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Defer and re-drive an inconclusive deploy smoke.")
    sub = parser.add_subparsers(dest="command", required=True)
    marker = sub.add_parser("smoke-marker")
    marker.add_argument("file")
    defer = sub.add_parser("defer")
    defer.add_argument("--state", required=True)
    defer.add_argument("--deployment-id", required=True)
    defer.add_argument("--resets-at", required=True, type=_parse_resets_at)
    defer.add_argument("--now", required=True, type=int)
    gate = sub.add_parser("gate")
    gate.add_argument("--state", required=True)
    gate.add_argument("--deployment-id", required=True)
    gate.add_argument("--now", required=True, type=int)
    return parser


def _cmd_smoke_marker(file: str) -> int:
    text = Path(file).read_text(encoding="utf-8", errors="replace")
    found = parse_smoke_marker(text)
    if isinstance(found, _NoMarker):
        return _EXIT_ABSENT
    print("unknown" if found is None else found)
    return _EXIT_OK


def _cmd_defer(state: str, deployment_id: str, resets_at: int | None, now: int) -> int:
    deferral = record_deferral(Path(state), deployment_id, resets_at, now)
    if deferral is None:
        print(f"deploy-retry: deferral budget spent ({MAX_DEFERRALS}) for {deployment_id}", file=sys.stderr)
        return _EXIT_DEFERRED
    print(f"{deferral.retry_after} {iso_utc(deferral.retry_after)}")
    return _EXIT_OK


def _cmd_gate(state: str, deployment_id: str, now: int) -> int:
    deferral = load_deferral(Path(state))
    if deferral is None or deferral.deployment_id != deployment_id or now >= deferral.retry_after:
        return _EXIT_OK
    print(iso_utc(deferral.retry_after))
    return _EXIT_DEFERRED


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "smoke-marker":
            return _cmd_smoke_marker(args.file)
        if args.command == "defer":
            return _cmd_defer(args.state, args.deployment_id, args.resets_at, args.now)
        return _cmd_gate(args.state, args.deployment_id, args.now)
    except (OSError, StateError) as exc:
        print(f"deploy-retry: {exc}", file=sys.stderr)
        return _EXIT_ERROR


if __name__ == "__main__":
    sys.exit(main())
