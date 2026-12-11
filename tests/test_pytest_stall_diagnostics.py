"""Stall diagnostics for the CI ``quality`` job's pytest run (issue #4725).

The parallel run has hung silently at ~99% until the job timeout. Three pieces
make the next hang show where it is stuck:

- ``tests/_stack_dump.py`` registers a per-process ``faulthandler`` dump on
  SIGUSR1 when ``MAESTRO_PYTEST_STACK_DUMP_DIR`` is set. ``tests/conftest.py``
  calls it in every pytest process.
- ``scripts/pytest-stall-watchdog.sh`` signals those processes and prints their
  stacks, the process tree and memory once the run's log goes quiet.
- The ``Tests with coverage (pytest)`` step wires both up around each pytest
  run.

The dumps then showed the hang itself: a worker crashed, xdist replaced it, and
xdist 3.8's ``loadfile`` scheduler deadlocked, which upstream fixed in 3.9. The
worker-restart limit of 0 that ``tests/conftest.py`` sets stays, to fail fast:
the first crash ends the run. The last section pins that flag and 3.9's
re-queue behaviour.

The helper is tested with ``faulthandler`` and file I/O mocked. The script and
the workflow step get static-text pins, the shape ``tests/test_git_push_tracked_script.py``
uses, because running the watchdog would need a real subprocess.
"""

from __future__ import annotations

import ast
import os
import re
import shlex
import tomllib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from xdist.dsession import DSession, get_default_max_worker_restart
from xdist.scheduler import LoadFileScheduling

from tests import _stack_dump
from tests._stack_dump import (
    DUMP_SIGNAL,
    STACK_DUMP_DIR_ENV,
    register_stack_dump,
    stack_dump_path,
)
from tests.conftest import disable_worker_restart
from tests.test_quality_gate_scheduler import _ci_quality_pytest_run

_REPO_ROOT = Path(__file__).resolve().parents[1]
_WATCHDOG = _REPO_ROOT / "scripts" / "pytest-stall-watchdog.sh"
_CONFTEST = _REPO_ROOT / "tests" / "conftest.py"


# ------------------------------------------------------------------
# tests/_stack_dump.py
# ------------------------------------------------------------------


@pytest.mark.parametrize("environ", [{}, {STACK_DUMP_DIR_ENV: ""}])
def test_unset_dump_dir_registers_nothing(environ: dict[str, str]) -> None:
    with (
        patch.object(_stack_dump.faulthandler, "register") as register,
        patch.object(Path, "open") as opener,
    ):
        assert register_stack_dump(environ) is None
    register.assert_not_called()
    opener.assert_not_called()


@pytest.mark.parametrize(
    ("worker", "role"),
    [("gw3", "gw3"), ("", "controller"), (None, "controller")],
)
def test_registers_a_per_process_dump_on_sigusr1(worker: str | None, role: str) -> None:
    environ = {STACK_DUMP_DIR_ENV: "/runner/tmp/pytest-stacks"}
    if worker is not None:
        environ["PYTEST_XDIST_WORKER"] = worker
    handle = MagicMock()
    kept: list[object] = []
    with (
        patch.object(_stack_dump.faulthandler, "register") as register,
        patch.object(Path, "open", return_value=handle) as opener,
        patch.object(_stack_dump, "_DUMP_FILES", kept),
    ):
        path = register_stack_dump(environ)
        assert kept == [handle]

    assert path == Path("/runner/tmp/pytest-stacks") / f"stacks-{role}-{os.getpid()}.txt"
    # Append, so the watchdog can truncate between dumps without leaving a gap.
    opener.assert_called_once_with("a", encoding="utf-8")
    register.assert_called_once_with(DUMP_SIGNAL, file=handle, all_threads=True, chain=False)


def test_dump_signal_is_sigusr1() -> None:
    """The watchdog sends USR1, so the registered signal must match."""
    assert DUMP_SIGNAL.name == "SIGUSR1"


def test_dump_file_name_ends_in_the_pid_the_watchdog_parses() -> None:
    """The watchdog takes the pid as the text after the last ``-``, minus ``.txt``."""
    name = stack_dump_path("/d", "gw10", 4321).name
    assert name == "stacks-gw10-4321.txt"
    assert name.rsplit("-", 1)[1].removesuffix(".txt") == "4321"


def test_conftest_registers_before_installing_the_fence() -> None:
    """Every pytest process (controller and each worker) runs ``pytest_configure``."""
    tree = ast.parse(_CONFTEST.read_text(encoding="utf-8"))
    configure = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "pytest_configure"
    )
    calls = [
        node.func.id
        for node in ast.walk(configure)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert "register_stack_dump" in calls
    assert "install_fence" in calls
    assert calls.index("register_stack_dump") < calls.index("install_fence")


# ------------------------------------------------------------------
# scripts/pytest-stall-watchdog.sh
# ------------------------------------------------------------------


def _watchdog_code_lines() -> list[str]:
    text = _WATCHDOG.read_text(encoding="utf-8")
    return [line for line in text.splitlines() if not line.lstrip().startswith("#")]


def test_watchdog_signals_only_registered_live_python_processes() -> None:
    """SIGUSR1 kills a process with no handler, so only registered pids are signalled."""
    code = "\n".join(_watchdog_code_lines())
    kills = [line.strip() for line in _watchdog_code_lines() if re.search(r"\bkill\b", line)]
    usr1 = [line for line in kills if "-USR1" in line]
    assert usr1 == ['kill -USR1 "$pid" 2>/dev/null || true']
    assert 'for file in "$dump_dir"/stacks-*.txt; do' in code
    assert 'pid="${file##*-}"' in code
    assert "/proc/$pid/cmdline" in code
    assert "grep -q python" in code
    # The only other kill stops its own sleep; pytest itself is never killed.
    assert [line for line in kills if line not in usr1] == [
        "trap 'if [[ -n \"$nap_pid\" ]]; then kill \"$nap_pid\" 2>/dev/null; fi; exit 0' TERM"
    ]


def test_watchdog_forgets_its_sleep_once_reaped() -> None:
    """The TERM trap kills ``$nap_pid``, so it must hold only a live sleep.

    A TERM outside ``nap`` (during a dump, or between polls) would otherwise kill
    the last sleep's pid after it was reaped, and the kernel may have reused it.
    """
    lines = [line.strip() for line in _watchdog_code_lines()]
    assert 'wait "$nap_pid"; nap_pid=""' in lines


def test_watchdog_never_writes_to_the_log_it_watches() -> None:
    """Its own output must not refresh the log's mtime and look like progress."""
    for line in _watchdog_code_lines():
        assert not re.search(r'>>?\s*"\$log"', line), line
        assert "tee" not in line, line


def test_watchdog_reports_process_state_and_is_bounded() -> None:
    code = "\n".join(_watchdog_code_lines())
    assert 'stall="${3:-300}"' in code
    assert 'max_dumps="${4:-3}"' in code
    assert "while ((dumps < max_dumps)); do" in code
    assert "wchan" in code
    assert "free -m" in code
    assert "::warning title=pytest stalled::" in code
    assert "::group::Python stacks:" in code


# ------------------------------------------------------------------
# The quality job's pytest step
# ------------------------------------------------------------------


def test_ci_step_exports_the_dump_dir_the_helper_reads() -> None:
    run_text = _ci_quality_pytest_run()
    assert f'export {STACK_DUMP_DIR_ENV}="$RUNNER_TEMP/pytest-stacks"' in run_text


def test_ci_step_watches_both_pytest_runs() -> None:
    """The watchdog runs beside the parallel run and the serial re-run alike."""
    run_text = _ci_quality_pytest_run()
    lines = [line.strip() for line in run_text.splitlines()]
    assert (
        'bash scripts/pytest-stall-watchdog.sh "$log" "$MAESTRO_PYTEST_STACK_DUMP_DIR" &'
        in lines
    )
    assert _WATCHDOG.is_file()
    assert "trap stop_watchdog EXIT" in lines

    def index(line: str) -> int:
        return lines.index(line)

    parallel = index('pytest "${args[@]}" -n auto --dist loadfile 2>&1 | tee "$log"')
    serial = index('pytest "${args[@]}" 2>&1 | tee -a "$log"')
    starts = [i for i, line in enumerate(lines) if line == "start_watchdog"]
    stops = [i for i, line in enumerate(lines) if line == "stop_watchdog"]
    assert len(starts) == 2
    assert starts[0] < parallel < starts[1] < serial
    # Stopped (and the dump files removed) before anything else runs after the
    # parallel run, so no stale pid is left to signal.
    assert any(parallel < i < starts[1] for i in stops)


def test_ci_serial_rerun_keeps_its_own_exit_status() -> None:
    """Piping the serial re-run through tee must not hide its result."""
    lines = [line.strip() for line in _ci_quality_pytest_run().splitlines()]
    serial = lines.index('pytest "${args[@]}" 2>&1 | tee -a "$log"')
    assert lines[serial - 1] == "set +e"
    assert lines[serial + 1 : serial + 4] == [
        'serial_rc="${PIPESTATUS[0]}"',
        "set -e",
        'exit "$serial_rc"',
    ]


# ------------------------------------------------------------------
# A crashed worker ends the run (fail fast)
# ------------------------------------------------------------------


def _fake_node(worker_id: str) -> MagicMock:
    """A ``WorkerController`` stand-in whose ``shutdown()`` flips ``shutting_down``."""
    node = MagicMock()
    node.gateway.id = worker_id
    node.shutting_down = False

    def shutdown() -> None:
        node.shutting_down = True

    node.shutdown.side_effect = shutdown
    return node


def test_loadfile_requeues_only_the_crashed_file() -> None:
    """xdist 3.9's ``remove_node`` re-queues only work with an uncompleted test.

    The crashed worker's finished files stay finished, so the survivor is
    handed the crashed file, the queue empties, shutdown is sent and the run
    finishes. xdist 3.8 re-queued the whole history and deadlocked (#4725),
    which is why the ``[dev]`` floor is 3.9. If this starts failing, xdist
    changed ``remove_node`` and the floor needs another look.
    """
    ids = ["c.py::t1", "c.py::t2", "c.py::t3", "c.py::t4", "c.py::t5",
           "a.py::t1", "d.py::t1", "b.py::t1"]
    config = MagicMock()
    config.option.loadscopereorder = False
    with patch("xdist.scheduler.loadscope.parse_tx_spec_config", return_value=["popen"] * 2):
        sched = LoadFileScheduling(config, MagicMock())
    survivor, crasher = _fake_node("gw0"), _fake_node("gw1")
    for node in (survivor, crasher):
        sched.add_node(node)
    for node in (survivor, crasher):
        sched.add_node_collection(node, ids)
    sched.schedule()
    # The crasher finishes a.py and d.py, is handed b.py, then dies on b.py::t1.
    sched.mark_test_complete(crasher, ids.index("a.py::t1"))
    sched.mark_test_complete(crasher, ids.index("d.py::t1"))
    assert sched.remove_node(crasher) == "b.py::t1"
    assert list(sched.workqueue) == ["b.py"]

    survivor.send_runtest_some.reset_mock()
    for nodeid in ids[:4]:
        sched.mark_test_complete(survivor, ids.index(nodeid))

    sent = [call.args[0] for call in survivor.send_runtest_some.call_args_list]
    assert sent == [[ids.index("b.py::t1")]]
    assert list(sched.workqueue) == []
    survivor.shutdown.assert_called_once_with()

    sched.mark_test_complete(survivor, ids.index("c.py::t5"))
    sched.mark_test_complete(survivor, ids.index("b.py::t1"))
    assert sched.tests_finished is True


def _config(*, has_xdist: bool, limit: str | None) -> MagicMock:
    config = MagicMock()
    config.pluginmanager.hasplugin.return_value = has_xdist
    config.option.maxworkerrestart = limit
    return config


def test_worker_restart_is_disabled_when_xdist_is_loaded() -> None:
    config = _config(has_xdist=True, limit=None)
    disable_worker_restart(config)
    config.pluginmanager.hasplugin.assert_called_once_with("xdist")
    assert config.option.maxworkerrestart == "0"


def test_an_explicit_worker_restart_limit_wins() -> None:
    config = _config(has_xdist=True, limit="3")
    disable_worker_restart(config)
    assert config.option.maxworkerrestart == "3"


def test_a_run_without_xdist_is_left_alone() -> None:
    config = _config(has_xdist=False, limit=None)
    disable_worker_restart(config)
    assert config.option.maxworkerrestart is None


def test_addopts_carries_no_xdist_only_option() -> None:
    """An xdist option in addopts breaks every ``-p no:xdist`` run (live-check.sh)."""
    data = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    args = shlex.split(str(data["tool"]["pytest"]["ini_options"]["addopts"]))
    assert [a for a in args if a.startswith("--max-worker-restart")] == []


def test_first_worker_crash_shuts_the_run_down(pytestconfig: pytest.Config) -> None:
    """With this session's own setting, a crash triggers shutdown, not a clone.

    xdist reads the limit through ``get_default_max_worker_restart``, so feeding
    the live config's value to the real ``worker_errordown`` binds the
    conftest setting to the behaviour: the crashed test is reported, the run is
    told to shut down, and no replacement worker is started.
    """
    if not pytestconfig.pluginmanager.hasplugin("xdist"):
        pytest.skip("reads the live xdist option, absent under -p no:xdist")
    limit = get_default_max_worker_restart(pytestconfig)
    assert limit == 0
    session = MagicMock()
    session._max_worker_restart = limit
    session._failed_nodes_count = 0
    session.sched.remove_node.return_value = "tests/test_x.py::test_slow"
    crashed = _fake_node("gw1")
    session._active_nodes = {crashed}

    DSession.worker_errordown(session, crashed, "Not properly terminated")

    session.handle_crashitem.assert_called_once_with("tests/test_x.py::test_slow", crashed)
    session.triggershutdown.assert_called_once_with()
    session._clone_node.assert_not_called()
    assert session._summary_report == "worker gw1 crashed and worker restarting disabled"
    assert session._active_nodes == set()
