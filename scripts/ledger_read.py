#!/usr/bin/env python3.14
"""Run a read-only ``maestro`` report subcommand against any data directory.

The installed ``maestro`` wrapper runs the checkout that contains the current
directory, and ``memory_dir = "data"`` resolves against that same directory, so
reading the live loop's ledgers means running the *production* checkout's
(older) code. This helper runs *this* checkout's CLI with ``memory_dir`` pinned
to ``--data-dir`` instead, so `/wtf` and `/quality-gates plan-eval` read the
live ledgers with the current report code.

Only the report subcommands in ``READ_ONLY_COMMANDS`` are admitted, and
``plan-eval --record`` (the one write among them) is refused, abbreviated or not.
Only the JSONL posture is admitted: it refuses when ``[paths]
sqlite_state_enabled`` is on here or in the checkout that owns the data
directory, or when that directory holds a ``state.db``, because the SQLite
backends write on open.

Usage: scripts/ledger_read.py [--data-dir DIR] <subcommand> [args...]
  DIR defaults to $MAESTRO_DATA_DIR, else /home/maestro/maestro/data.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = "/home/maestro/maestro/data"
READ_ONLY_COMMANDS = frozenset({"audit-flags", "cost-report", "plan-eval", "plan-validity"})
REFUSED_FLAGS = frozenset({"--record"})


class Refused(Exception):
    """The request is outside the read-only surface; exit 2 with this message."""


def parse(argv: Sequence[str]) -> tuple[Path, list[str]]:
    """Split ``argv`` into the data directory and the subcommand argv."""
    args = list(argv)
    data_dir = os.environ.get("MAESTRO_DATA_DIR") or DEFAULT_DATA_DIR
    if args and args[0].startswith("--data-dir"):
        flag = args.pop(0)
        if "=" in flag:
            data_dir = flag.split("=", 1)[1]
        elif args:
            data_dir = args.pop(0)
        else:
            raise Refused("--data-dir needs a value")
    if not args:
        raise Refused(f"no subcommand; expected one of {sorted(READ_ONLY_COMMANDS)}")
    if args[0] not in READ_ONLY_COMMANDS:
        raise Refused(f"{args[0]!r} is not a read-only report; expected one of "
                      f"{sorted(READ_ONLY_COMMANDS)}")
    # argparse (``allow_abbrev`` defaults on) expands any unambiguous prefix of
    # a long option, so ``--rec`` means ``--record``: refuse every prefix.
    names = (a.split("=", 1)[0] for a in args[1:])
    refused = [name for name in names
               if name.startswith("--") and len(name) > 2
               and any(flag.startswith(name) for flag in REFUSED_FLAGS)]
    if refused:
        raise Refused(f"{refused[0]} writes to the ledgers; refused")
    data = Path(data_dir).expanduser().resolve()
    if not data.is_dir():
        raise Refused(f"data directory {data} does not exist")
    return data, args


def live_sqlite_flag(data: Path) -> bool:
    """``[paths] sqlite_state_enabled`` as the checkout that owns ``data`` sets it.

    Reads ``maestro.toml`` then the ``maestro.$MAESTRO_ENV.toml`` overlay
    (``production`` by default, as the loop container sets it) beside the data
    directory; a missing file or key leaves the flag off.
    """
    flag = False
    env_name = os.environ.get("MAESTRO_ENV") or "production"
    for name in ("maestro.toml", f"maestro.{env_name}.toml"):
        path = data.parent / name
        if path.is_file():
            paths = tomllib.loads(path.read_text(encoding="utf-8")).get("paths") or {}
            flag = bool(paths.get("sqlite_state_enabled", flag))
    return flag


def check_jsonl_posture(data: Path, sqlite_enabled: bool) -> None:
    """Refuse whenever a report could open ``state.db``.

    The SQLite builders run ``CREATE TABLE IF NOT EXISTS`` and seed from the
    legacy JSONL on open, a write into the live data directory, and a posture
    that differs from the live loop's would read the wrong substrate. Until
    ``StateStore`` can open read-only, only the JSONL posture is admitted.
    """
    if sqlite_enabled:
        raise Refused("[paths] sqlite_state_enabled is on in this checkout; refused "
                      "(the SQLite backends write state.db on open)")
    if live_sqlite_flag(data):
        raise Refused(f"[paths] sqlite_state_enabled is on for {data.parent}; refused "
                      "(the SQLite backends write state.db on open)")
    if (data / "state.db").exists():
        raise Refused(f"{data / 'state.db'} exists; refused (the live loop may read it)")


def run(data: Path, command: Sequence[str]) -> None:
    """Run ``maestro <command>`` from this checkout with ``memory_dir = data``."""
    sys.path.insert(0, str(REPO_ROOT))
    from maestro import cli
    from maestro.config import Config

    config = dataclasses.replace(
        Config.from_env(env_file=REPO_ROOT / ".env", config_dir=REPO_ROOT),
        memory_dir=data, workspace=REPO_ROOT)
    check_jsonl_posture(data, config.sqlite_state_enabled)
    print(f"ledger_read: {data} (JSONL ledgers, sqlite_state_enabled=false)", file=sys.stderr)

    # ``patch.object`` restores the classmethod descriptor (not the bound
    # method) and ``sys.argv`` even when the command raises ``SystemExit``.
    with (mock.patch.object(Config, "from_env", staticmethod(lambda *_a, **_k: config)),
          mock.patch.object(sys, "argv", ["maestro", *command])):
        cli.main()


def main(argv: Sequence[str] | None = None) -> int:
    try:
        data, command = parse(sys.argv[1:] if argv is None else argv)
        run(data, command)
    except Refused as exc:
        print(f"ledger_read: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
