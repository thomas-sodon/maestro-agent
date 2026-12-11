"""AC5 of proposal 169.8 (lane r2a): the record_binds markers still land in
``key_findings`` now that ``run()`` digests its steps with no SDK call.

Reuses the remediation-lap fixtures of ``tests/test_pr_remediation_lap.py``
by import.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.executor import StepResult
from maestro.memory import PlanStep
from maestro.outcome_grounding import _RED_UNREAD_NOTE
from tests.test_pr_remediation_lap import (
    _arm_downgraded_remediation,
    _run_remediation_lap,
)

_DIGEST = "- [completed] Step 1: Step completed"
_NOTE_HEAD = "Resolved on branch, delivered to pr, awaiting review/merge"


@pytest.mark.asyncio
async def test_run_remediation_framing_note_prepends_the_digest(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """The stamp-gate note the framing stage prepends and the step digest
    both reach the persisted ``key_findings``."""
    agent = make_agent()
    _arm_downgraded_remediation(agent)

    record = await _run_remediation_lap(agent)

    findings = record.key_findings  # type: ignore[attr-defined]
    assert findings is not None
    assert _DIGEST in findings
    assert findings.startswith(_NOTE_HEAD)
    assert "PR #97 not yet landed" in findings
    assert findings.index("PR #97 not yet landed") < findings.index(_DIGEST)
    persisted = agent.memory.get_recent_tasks()[0].key_findings
    assert persisted == findings


@pytest.mark.asyncio
async def test_run_red_bind_appends_red_unread_note_after_digest(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """A lap that surfaced a CI red, ran commands and pushed no fix fires
    the CI-red read bind (keyed here on the stamp-gate note): the record
    persists ``partial`` with ``_RED_UNREAD_NOTE`` appended after the
    digest.  That the digest alone makes no completion claim is pinned by
    ``test_done_step_renders_without_resolution_keyword``."""
    agent = make_agent()
    agent.config.loop_max_replans = 0
    agent.config.enable_session_reuse = False
    agent._git_pr_merged = MagicMock(return_value=False)
    agent._ci_oracle_surfaced[97] = True
    agent.evolution.code_host.get_pr_check_conclusion = MagicMock(
        return_value="FAILURE",
    )
    agent.planner.decompose = AsyncMock(  # type: ignore[method-assign]
        return_value=[PlanStep(step_id="s1", description="Step 1")],
    )
    agent.executor.execute = AsyncMock(  # type: ignore[method-assign]
        return_value=StepResult(
            success=True, output="Step completed", bash_commands=["pytest -x"],
        ),
    )
    with (
        patch("maestro.agent.query", side_effect=AssertionError("no SDK")),
        patch("maestro.agent.query_on_session", side_effect=AssertionError("no SDK")),
    ):
        record = await agent.run(
            "Remediate PR #97: address comments", source="external",
            pr_branch="maestro/evolve/ep97",
        )

    findings = record.key_findings
    assert findings is not None
    assert findings.startswith(_NOTE_HEAD)
    assert _DIGEST in findings
    assert "[seen]" not in findings
    assert record.outcome == "partial"
    assert _RED_UNREAD_NOTE in findings
    assert findings.index(_DIGEST) < findings.index(_RED_UNREAD_NOTE)
    assert agent.memory.get_recent_tasks()[0].key_findings == record.key_findings
