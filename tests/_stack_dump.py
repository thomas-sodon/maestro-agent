"""On-demand Python stack dumps for a stalled CI pytest run (issue #4725).

The CI ``quality`` job's parallel pytest run has hung silently at ~99% until the
job timeout, with no stack trace to show where. When
:data:`STACK_DUMP_DIR_ENV` is set, :func:`register_stack_dump` registers a
``faulthandler`` dump of every thread on :data:`DUMP_SIGNAL` in the calling
process. The conftest calls it from ``pytest_configure``, so the xdist
controller and each worker register. ``scripts/pytest-stall-watchdog.sh`` sends
the signal once the run's output stalls, then prints the files.

Each process writes to its own file under that directory instead of stderr.
pytest's fd-level capture redirects fd 2 while a test runs, so a dump sent to
stderr from inside a stuck test would land in the capture buffer and never
reach the log. The file is opened for append so the watchdog can truncate it
between dumps without leaving a gap in it. The file name carries the pid, which
is how the watchdog finds the processes to signal.

Unset (every local run), this does nothing.
"""

from __future__ import annotations

import faulthandler
import os
import signal
from collections.abc import Mapping
from pathlib import Path
from typing import IO

STACK_DUMP_DIR_ENV = "MAESTRO_PYTEST_STACK_DUMP_DIR"
DUMP_SIGNAL = signal.SIGUSR1

# faulthandler holds only the file descriptor, so keep each file object alive for
# the life of the process.
_DUMP_FILES: list[IO[str]] = []


def stack_dump_path(directory: str, role: str, pid: int) -> Path:
    """The per-process dump file: ``stacks-<role>-<pid>.txt``.

    The watchdog reads the pid back from the part after the last ``-``.
    """
    return Path(directory) / f"stacks-{role}-{pid}.txt"


def register_stack_dump(environ: Mapping[str, str] | None = None) -> Path | None:
    """Dump every thread's stack to a per-process file on :data:`DUMP_SIGNAL`.

    Returns the dump file, or ``None`` when :data:`STACK_DUMP_DIR_ENV` is unset
    or empty. *role* in the file name is the xdist worker id (``gw0``, …), or
    ``controller`` outside a worker.
    """
    env = os.environ if environ is None else environ
    directory = env.get(STACK_DUMP_DIR_ENV, "")
    if not directory:
        return None
    role = env.get("PYTEST_XDIST_WORKER", "") or "controller"
    path = stack_dump_path(directory, role, os.getpid())
    handle = path.open("a", encoding="utf-8")
    faulthandler.register(DUMP_SIGNAL, file=handle, all_threads=True, chain=False)
    _DUMP_FILES.append(handle)
    return path
