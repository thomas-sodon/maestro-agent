"""Record-assembly stages carved out of ``maestro.agent`` (proposal 106).

Holds the four stages ``MaestroAgent.run`` executes once every step group has
run and the branch is committed — the tail that turns a finished lap into a
persisted ``TaskRecord`` and its aftermath: the capped ``result_summary``
composition, the deterministic step digest that becomes the findings (``# 5b.``), the
``TaskRecord`` assembly, and the post-task reflection journal entry plus
completion notice (``# 6.``). They form one concern — summary → findings →
record → reflection — and ``run`` is their sole caller.

The extraction is behaviour-preserving: the same bodies, the same call order,
the same effects — only the receiver changed from ``self`` to a first
positional ``agent: MaestroAgent`` argument, matching
:func:`maestro.loop.task_delivery.commit_task_artifacts` and
:func:`maestro.loop.step_execution.execute_step_groups`.
``_cap_task_summary`` is reached through the instance
(``agent._cap_task_summary``) rather than the class, since
``tests/test_compose_task_summary.py`` patches it as an instance attribute.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from maestro.consciousness import Consciousness
from maestro.memory import PlanStep, TaskRecord

if TYPE_CHECKING:
    from maestro.agent import MaestroAgent
    from maestro.types import TaskOutcome, TaskSource

logger = logging.getLogger("maestro")


def compose_task_summary(
    agent: MaestroAgent,
    *,
    all_output: list[str],
    kept_branch: str | None,
    remediation_note: str | None,
) -> str:
    """Compose the task ``result_summary`` — ``run``'s inline summary-building
    block (proposal 106), extracted verbatim.

    Joins the step outputs, appends the kept-branch suffix, reserves room for
    any remediation note the later ``apply_remediation_narration_framing``
    prepend will consume, and delegates to the shared static
    ``_cap_task_summary`` for the 500-char budget. A pure/sync
    behaviour-preserving lift — reassigns nothing in the caller's scope — so
    the budget arithmetic is now unit-testable in isolation
    (``tests/test_compose_task_summary.py``) rather than only end-to-end. The
    full-``run`` regression harness (``tests/test_agent_task_branch.py``'s
    ``test_run_summary_*`` suite, which now flows through this stage) proves
    the block's behaviour is unchanged.
    """
    joined = "\n".join(all_output).strip() if all_output else ""
    branch_suffix = f"\n\nBranch: {kept_branch}" if kept_branch else ""
    # When ``apply_remediation_narration_framing`` will prepend a
    # remediation note, reserve room for it so the trailing branch
    # suffix survives the 500-char cap instead of being truncated off
    # the end by ``_frame_remediation_note`` (#2457).
    note_reserve = len(f"{remediation_note} ") if remediation_note else 0
    return agent._cap_task_summary(joined, branch_suffix, note_reserve)


_PER_STEP_RESULT_CAP = 200
_FINDINGS_CAP = 1000
#: Step statuses rendered in the digest under a keyword-free label: ``done``
#: is a ``narration_cues.RESOLUTION_KEYWORDS`` word, so writing it verbatim
#: would hand the CI red-read bind a completion claim the agent never made.
_DIGEST_STATUS_LABELS = {"done": "completed"}


def distill_task_findings(*, steps: list[PlanStep]) -> str | None:
    """Digest the steps into ``key_findings`` — pure, sync and deterministic.

    One ``- [status] description: result`` line per step (each result capped
    at :data:`_PER_STEP_RESULT_CAP` chars), the whole capped at
    :data:`_FINDINGS_CAP`; ``None`` with no steps. It reads only the fields
    :func:`compose_task_summary`'s step output reads, so the push-truth
    scrub, the CI red-read bind and the remediation framing downstream see
    no new claim class, and no SDK failure can cost the record its findings.
    """
    if not steps:
        return None
    lines = [
        f"- [{_DIGEST_STATUS_LABELS.get(s.status, s.status)}] {s.description}: "
        f"{(s.result or '')[:_PER_STEP_RESULT_CAP]}"
        for s in steps
    ]
    return "\n".join(lines).strip()[:_FINDINGS_CAP]


def assemble_task_record(
    agent: MaestroAgent,
    *,
    task_id: str,
    goal: str,
    steps: list[PlanStep],
    outcome: TaskOutcome,
    summary: str,
    errors: list[str],
    duration: float,
    source: TaskSource,
    kept_branch: str | None,
    key_findings: str | None,
    artifacts_path: Path,
    replans: int,
    linked_question: str | None,
    pr_head_sha_stamp: str | None,
    base_head_sha_stamp: str | None,
    merge_clean: bool | None,
    pr_readiness_snapshot_stamp: dict[str, object] | None,
    push_delivered: bool | None,
    push_error: str | None,
) -> TaskRecord:
    """Assemble the completed run's ``TaskRecord`` — ``run``'s inline
    ``record = TaskRecord(...)`` block, extracted verbatim (proposal 106).

    The final glue block ``run`` still built inline: it maps the locals every
    prior stage produced onto the ``TaskRecord`` fields (``steps`` → ``plan``,
    ``summary`` → ``result_summary``, ``kept_branch`` → ``branch``,
    ``artifacts_path`` → ``artifacts_dir``, and the ``*_stamp`` →
    ``pr_head_sha`` / ``base_head_sha`` / ``pr_readiness_snapshot`` renames),
    computing the three derived fields inside so the mapping is unchanged:
    ``timestamp`` (the record's mint moment), ``duration_secs`` (the passed-in
    *duration* rounded to 2 dp), and ``artifacts_dir`` (``str(artifacts_path)``).

    A pure/sync behaviour-preserving lift — it reassigns nothing in the
    caller's scope and returns exactly the record ``run`` reads back — so the
    assembled record is byte-for-byte identical to the inline construction and
    the field mapping is now unit-testable in isolation
    (``tests/test_assemble_task_record.py``) rather than only end-to-end
    through a full ``run``. The full-``run`` regression harness
    (``tests/test_agent_task_branch.py``'s ``record.*`` assertions) proves the block's
    behaviour is unchanged.

    Precondition: *duration* is captured by the caller before the findings
    digest and the record-time actuators, so ``duration_secs`` measures the
    task's work, not the post-run bookkeeping — capturing it here would fold
    that tail into the figure, a behaviour change.
    """
    return TaskRecord(
        task_id=task_id,
        goal=goal,
        plan=steps,
        outcome=outcome,
        result_summary=summary,
        errors=errors,
        duration_secs=round(duration, 2),
        timestamp=datetime.now(UTC).isoformat(),
        source=source,
        branch=kept_branch,
        key_findings=key_findings,
        artifacts_dir=str(artifacts_path),
        replans=replans,
        linked_question=linked_question,
        pr_head_sha=pr_head_sha_stamp,
        base_head_sha=base_head_sha_stamp,
        merge_clean=merge_clean,
        pr_readiness_snapshot=pr_readiness_snapshot_stamp,
        push_delivered=push_delivered,
        push_error=push_error,
    )


# Producer-side caps on the reflection entry (Context bloat caps).
_REFLECTION_GOAL_CHARS = 200
_REFLECTION_ERRORS_CHARS = 300


async def run_post_task_reflection(
    agent: MaestroAgent,
    *,
    goal: str,
    task_id: str,
    outcome: TaskOutcome,
    steps: list[PlanStep],
    errors: list[str],
    failed: int,
    key_findings: str | None,
    summary: str,
    linked_question: str | None,
    source: TaskSource,
) -> None:
    """Write the post-task reflection journal entry and fire the completion
    notice — ``run``'s ``# 6.`` tail.

    Runs after the outcome is classified and the ``TaskRecord`` is built.
    It reads run-scoped values only (all passed in as keyword params),
    reassigns none of them, and touches no checkpoint, branch, or
    outcome machinery — it is a delegate, not a new stage in the control
    flow. The journal entry carries a capped first-line goal label and a
    capped errors rendering (#4372); the completion notice still uses the
    full goal. The journal write is guarded so a journal failure never
    blocks the completion notice.
    """
    target_prefix = (
        f"[Targeting: {linked_question}] " if linked_question else ""
    )
    # A remediation lap's ``goal`` is the full multi-KB directive; the
    # event record carries only its first-line label, so one entry stays
    # bounded in ``events.jsonl`` (#4372).
    goal_label = Consciousness._truncate_item(
        goal.strip().splitlines()[0] if goal.strip() else goal,
        _REFLECTION_GOAL_CHARS,
    )
    errors_text = Consciousness._truncate_item(
        str(errors), _REFLECTION_ERRORS_CHARS
    )
    try:
        if outcome == "failure":
            agent.journal.record_event(
                content=f"{target_prefix}Task failed: {goal_label}. Errors: {errors_text}. What went wrong?",
                entry_type="reflection",
                triggered_by=f"task:{task_id}",
            )
        elif outcome == "partial":
            findings_text = (key_findings or summary)[:300]
            agent.journal.record_event(
                content=f"{target_prefix}Partial success: {goal_label}. {failed}/{len(steps)} steps failed. Findings: {findings_text}. Errors: {errors_text}. What can I learn?",
                entry_type="reflection",
                triggered_by=f"task:{task_id}",
            )
        elif outcome == "success":
            findings_text = (key_findings or summary)[:500]
            agent.journal.record_event(
                content=f"{target_prefix}Completed: {goal_label}. Findings: {findings_text}",
                entry_type="reflection",
                triggered_by=f"task:{task_id}",
            )
    except Exception:
        logger.warning("Failed to write post-task journal entry", exc_info=True)

    # Notify
    if outcome == "failure":
        message = f"Task failed: {goal}"
    else:
        message = f"Task completed ({outcome}): {goal}"
    if source == "self_directed" and linked_question:
        message += f"\nTargeting: {linked_question}"
        if key_findings:
            message += f"\nFinding: {key_findings[:500]}"
    await agent._notify_best_effort(
        message,
        failure_log="Notification failed",
    )
