"""Tests for ``maestro.loop.task_record.distill_task_findings``.

``run``'s ``# 5b.`` findings step is a pure, sync, deterministic digest of the
executed steps (proposal 169 Step 8): one ``- [status] description: result``
line per step, each result capped, the whole capped, ``None`` with no steps.
No SDK call can cost the record its findings.
"""

from __future__ import annotations

import inspect

from maestro.loop.task_record import (
    _FINDINGS_CAP,
    _PER_STEP_RESULT_CAP,
    distill_task_findings,
)
from maestro.memory import PlanStep


def _steps() -> list[PlanStep]:
    return [
        PlanStep(step_id="1", description="First", status="done", result="ok"),
        PlanStep(step_id="2", description="Second", status="failed", result=None),
    ]


def test_digest_one_line_per_step() -> None:
    assert distill_task_findings(steps=_steps()) == (
        "- [completed] First: ok\n- [failed] Second:"
    )


def test_no_steps_yields_none() -> None:
    assert distill_task_findings(steps=[]) is None


def test_per_step_result_is_capped() -> None:
    step = PlanStep(step_id="1", description="d", status="done", result="x" * 900)
    digest = distill_task_findings(steps=[step])
    assert digest == "- [completed] d: " + "x" * _PER_STEP_RESULT_CAP


def test_total_is_capped() -> None:
    steps = [
        PlanStep(step_id=str(i), description="d", status="done", result="y" * 300)
        for i in range(20)
    ]
    digest = distill_task_findings(steps=steps)
    assert digest is not None
    assert len(digest) == _FINDINGS_CAP


def test_is_sync_and_deterministic() -> None:
    assert not inspect.iscoroutinefunction(distill_task_findings)
    assert distill_task_findings(steps=_steps()) == distill_task_findings(steps=_steps())
