"""Unit test for ``loop.task_outcome.classify_task_outcome``.

The stage is the verbatim lift of ``run``'s ``# 4.`` + ``# 4a.``
outcome-classification blocks (proposal 106): before any PR-remediation stamping
it answers one question — what is this task's outcome verdict? ``# 4.`` derives
the base verdict from the step pass/fail/skip counts (empty plan or
all-failed/skipped → ``failure``; none failed or skipped → ``success``;
otherwise ``partial``). ``# 4a.`` is the zero-SDK API-error guard, which forces
``failure`` when a "successful" step output is actually a raw transport error.
The criteria-anchored override (``# 4b.``) was retired with self-directed
generation (proposal 169 step 4).
"""

from __future__ import annotations

from maestro.loop.task_outcome import classify_task_outcome
from maestro.memory import PlanStep
from maestro.types import StepStatus


def _step(status: StepStatus) -> PlanStep:
    """Build a bare ``PlanStep`` — only ``.status`` is read by the classifier."""
    return PlanStep(step_id="s", description="d", status=status)


def test_empty_steps_yields_failure() -> None:
    """(a) An empty plan is ``failure``."""
    outcome, failed = classify_task_outcome(steps=[], all_output=[])
    assert outcome == "failure"
    assert failed == 0


def test_all_failed_or_skipped_yields_failure() -> None:
    """(b) When every step either failed or was skipped, nothing succeeded."""
    steps = [_step("failed"), _step("pending")]
    outcome, failed = classify_task_outcome(steps=steps, all_output=["some output"])
    assert outcome == "failure"
    assert failed == 1


def test_mixed_pass_and_fail_yields_partial() -> None:
    """(c) A plan with at least one done and one failed step is ``partial``."""
    steps = [_step("done"), _step("failed")]
    outcome, failed = classify_task_outcome(steps=steps, all_output=["ok"])
    assert outcome == "partial"
    assert failed == 1


def test_all_passing_yields_success() -> None:
    """(d) Every step done and a clean output is ``success``."""
    steps = [_step("done"), _step("done")]
    outcome, failed = classify_task_outcome(
        steps=steps, all_output=["clean run, nothing wrong"],
    )
    assert outcome == "success"
    assert failed == 0


def test_api_error_forces_failure() -> None:
    """(e) A "successful" step whose output is a raw transport error is ``failure``."""
    steps = [_step("done")]
    outcome, failed = classify_task_outcome(
        steps=steps, all_output=["API Error: 500 internal server error"],
    )
    assert outcome == "failure"
    assert failed == 0
