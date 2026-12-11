"""Pin ``scripts/safe-deploy.sh``'s three-way single-iteration smoke outcome.

A rate-limited account makes the deploy smoke *inconclusive*: not a pass (the
new build must not go live untested) and not a fail (the target should be
retried once the window resets). ``maestro loop --smoke`` signals it with
``SMOKE_INCONCLUSIVE_EXIT_CODE`` plus the ``MAESTRO_SMOKE_OUTCOME=inconclusive``
marker; ``safe-deploy.sh`` must require *both*, restore the previous version
exactly as ``rollback()`` does, and exit 5 instead of 1.

Detectors are pure over injected text, in the house style of
``tests/test_deploy_agent.py``: a thin caller reads the committed script, which
is never executed, and every detector arm carries seeded positive and negative
controls (``scripts/`` is outside the ``maestro/``-only coverage gate).
"""

from __future__ import annotations

import re
from pathlib import Path

from maestro.cli import SMOKE_INCONCLUSIVE_EXIT_CODE

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "safe-deploy.sh"


def _read(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    assert text.strip(), f"{path} is empty"
    return text


def _smoke_block(script: str) -> str | None:
    """Return the text from the smoke run statement through its classification ``fi``."""
    run = script.find("loop loop --smoke")
    if run == -1:
        return None
    start = script.rfind("\n", 0, script.rfind("timeout", 0, run)) + 1
    end = re.compile(r"^fi\b", re.M).search(script, run)
    if end is None:
        return None
    return script[start : end.end()]


def _rollback_body(script: str) -> str | None:
    match = re.search(r"^rollback\(\)\s*\{\n(.*?)^\}", script, re.S | re.M)
    return None if match is None else match.group(1)


def _smoke_outcome_report(script: str) -> str:
    """Return why the smoke is not classified three ways, or ``""`` when it is."""
    block = _smoke_block(script)
    if block is None:
        return "safe-deploy has no `loop loop --smoke` run followed by a classification"
    problems: list[str] = []
    if re.search(r"\|\|\s*SMOKE_RC=\$\?", block) is None:
        problems.append("the smoke rc is not captured via `|| SMOKE_RC=$?`")
    if re.search(r"\bif\s+!\s+timeout\b", block) is not None:
        problems.append("the smoke is still a binary `if ! timeout …` block")
    inconclusive = re.search(r"\bif\b(?P<cond>.*?)\bthen\b(?P<body>.*?)\belif\b", block, re.S)
    if inconclusive is None:
        problems.append("no inconclusive arm ahead of the failure arm")
    else:
        cond, body = inconclusive.group("cond"), inconclusive.group("body")
        if '"$SMOKE_INCONCLUSIVE_RC"' not in cond:
            problems.append("the inconclusive arm does not require SMOKE_INCONCLUSIVE_RC")
        if "deploy_retry.py" not in cond or "smoke-marker" not in cond:
            problems.append("the inconclusive arm does not require the smoke-marker check")
        set_exit = body.find("ROLLBACK_SUCCESS_EXIT=5")
        call = re.search(r"^\s*rollback\s*$", body, re.M)
        if set_exit == -1 or call is None or set_exit > call.start():
            problems.append("the inconclusive arm does not set ROLLBACK_SUCCESS_EXIT=5 before rollback")
    if problems:
        return "safe-deploy smoke outcome wrong: " + "; ".join(problems)
    return ""


def _rollback_exit_report(script: str) -> str:
    """Return why ``rollback()``'s exits are wrong, or ``""`` when they hold."""
    body = _rollback_body(script)
    if body is None:
        return "safe-deploy has no rollback() function"
    problems: list[str] = []
    if 'exit "$ROLLBACK_SUCCESS_EXIT"' not in body:
        problems.append('rollback() does not end with `exit "$ROLLBACK_SUCCESS_EXIT"`')
    if re.search(r"^\s*exit 1\s*$", body, re.M) is not None:
        problems.append("rollback() still hard-codes `exit 1`")
    if re.search(r"^\s*exit 2\s*$", body, re.M) is None:
        problems.append("rollback() lost its `exit 2` error path")
    if re.search(r"^ROLLBACK_SUCCESS_EXIT=1$", script, re.M) is None:
        problems.append("ROLLBACK_SUCCESS_EXIT does not default to 1")
    if problems:
        return "safe-deploy rollback exits wrong: " + "; ".join(problems)
    return ""


def _inconclusive_rc(script: str) -> int | None:
    match = re.search(r"^SMOKE_INCONCLUSIVE_RC=(\d+)$", script, re.M)
    return None if match is None else int(match.group(1))


def _header_exit5_report(script: str) -> str:
    header = script.split("set -Eeuo pipefail", 1)[0]
    if re.search(r"^#\s+5 — smoke inconclusive", header, re.M) is None:
        return "safe-deploy header does not document exit 5 (smoke inconclusive)"
    return ""


# --- Real-tree callers ------------------------------------------------------


def test_smoke_is_classified_three_ways() -> None:
    assert _smoke_outcome_report(_read(_SCRIPT_PATH)) == ""


def test_rollback_success_exit_is_parameterised() -> None:
    assert _rollback_exit_report(_read(_SCRIPT_PATH)) == ""


def test_inconclusive_rc_matches_the_cli() -> None:
    """The script's inconclusive rc is the CLI's ``SMOKE_INCONCLUSIVE_EXIT_CODE``."""
    assert _inconclusive_rc(_read(_SCRIPT_PATH)) == SMOKE_INCONCLUSIVE_EXIT_CODE


def test_header_documents_exit_5() -> None:
    assert _header_exit5_report(_read(_SCRIPT_PATH)) == ""


# --- Seeded controls --------------------------------------------------------

_GOOD = """# Exit codes:
#   5 — smoke inconclusive (account rate-limited): previous version restored
set -Eeuo pipefail
ROLLBACK_SUCCESS_EXIT=1
SMOKE_INCONCLUSIVE_RC=75
rollback() {
    if [ "$rc" -ne 0 ]; then
        exit 2
    fi
    cleanup
    exit "$ROLLBACK_SUCCESS_EXIT"
}
SMOKE_RC=0
timeout --kill-after=30s 600s docker compose run --rm --no-deps \\
        loop loop --smoke --max-iters 1 2>&1 | tee "$SMOKE_OUTPUT" || SMOKE_RC=$?
if [ "$SMOKE_RC" -eq "$SMOKE_INCONCLUSIVE_RC" ] \\
        && SMOKE_RESETS_AT="$(python3 -I deploy_retry.py smoke-marker "$SMOKE_OUTPUT")"; then
    ROLLBACK_SUCCESS_EXIT=5
    rollback
elif [ "$SMOKE_RC" -ne 0 ]; then
    rollback
fi
"""

#: The pre-fix shape: any non-zero smoke (a rate limit included) rolls back with exit 1.
_BINARY = """
rollback() {
    exit 2
    exit 1
}
if ! timeout --kill-after=30s 600s docker compose run --rm --no-deps \\
        loop loop --smoke --max-iters 1; then
    rollback
fi
"""


def test_smoke_outcome_report_accepts_a_three_way_block() -> None:
    assert _smoke_outcome_report(_GOOD) == ""


def test_smoke_outcome_report_fires_on_the_binary_block() -> None:
    report = _smoke_outcome_report(_BINARY)
    assert "`|| SMOKE_RC=$?`" in report
    assert "binary `if ! timeout" in report


def test_smoke_outcome_report_fires_without_a_smoke_run() -> None:
    assert "no `loop loop --smoke`" in _smoke_outcome_report("echo hi\n")


def test_smoke_outcome_report_fires_without_a_closing_fi() -> None:
    truncated = _GOOD.rsplit("fi\n", 1)[0]
    assert "no `loop loop --smoke`" in _smoke_outcome_report(truncated)


def test_smoke_outcome_report_fires_without_the_rc_check() -> None:
    bad = _GOOD.replace('[ "$SMOKE_RC" -eq "$SMOKE_INCONCLUSIVE_RC" ]', "true")
    assert "does not require SMOKE_INCONCLUSIVE_RC" in _smoke_outcome_report(bad)


def test_smoke_outcome_report_fires_without_the_marker_check() -> None:
    bad = _GOOD.replace("smoke-marker", "noop")
    assert "does not require the smoke-marker check" in _smoke_outcome_report(bad)


def test_smoke_outcome_report_fires_when_exit_5_set_after_rollback() -> None:
    bad = _GOOD.replace("    ROLLBACK_SUCCESS_EXIT=5\n    rollback\n", "    rollback\n    ROLLBACK_SUCCESS_EXIT=5\n")
    assert "ROLLBACK_SUCCESS_EXIT=5 before rollback" in _smoke_outcome_report(bad)


def test_smoke_outcome_report_fires_without_an_inconclusive_arm() -> None:
    bad = _GOOD.replace("elif [", "if [", 1)
    assert "no inconclusive arm" in _smoke_outcome_report(bad)


def test_rollback_exit_report_accepts_a_parameterised_rollback() -> None:
    assert _rollback_exit_report(_GOOD) == ""


def test_rollback_exit_report_fires_on_the_hard_coded_exit() -> None:
    report = _rollback_exit_report(_BINARY)
    assert 'does not end with `exit "$ROLLBACK_SUCCESS_EXIT"`' in report
    assert "hard-codes `exit 1`" in report
    assert "does not default to 1" in report


def test_rollback_exit_report_fires_without_the_error_exit() -> None:
    bad = _GOOD.replace("        exit 2\n", "")
    assert "lost its `exit 2`" in _rollback_exit_report(bad)


def test_rollback_exit_report_fires_without_rollback() -> None:
    assert "no rollback()" in _rollback_exit_report("echo hi\n")


def test_inconclusive_rc_control() -> None:
    assert _inconclusive_rc(_GOOD) == 75
    assert _inconclusive_rc("echo hi\n") is None


def test_header_exit5_report_controls() -> None:
    assert _header_exit5_report(_GOOD) == ""
    assert "does not document exit 5" in _header_exit5_report(_BINARY)
