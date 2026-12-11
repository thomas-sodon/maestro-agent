"""Producer/detector pinning for plan-review framing (#4759)."""

from __future__ import annotations

import pytest

from maestro.memory import EvolutionPlan
from maestro.plan_review_message import (
    REFINED_PLAN_HEADING,
    compose_review_message,
    mimics_plan_review_message,
)


def _plan(**overrides: object) -> EvolutionPlan:
    fields: dict[str, object] = {
        "plan_id": "p1", "title": "Add X", "category": "capability",
        "rationale": "why", "proposed_changes": ["c.py"],
        "files_affected": ["c.py"], "expected_impact": "medium",
        "priority": "capability", "acceptance_criteria": ["X works"],
        "status": "pending_review",
    }
    fields.update(overrides)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("plan", "heading"),
    [
        (_plan(), None),
        (_plan(), REFINED_PLAN_HEADING),
        (_plan(acceptance_criteria=[]), None),
    ],
    ids=["new", "refined", "no-criteria"],
)
def test_composer_output_is_detected(
    plan: EvolutionPlan, heading: str | None,
) -> None:
    body = (
        compose_review_message(plan)
        if heading is None
        else compose_review_message(plan, heading)
    )
    assert mimics_plan_review_message(body) is True


@pytest.mark.parametrize(
    "text",
    [
        "Evolution proposal - please approve: X",
        "Evolution proposal: trim the journal\nWHY: noisy\nCHANGE: trim",
        "## Evolution plan\nACCEPTANCE CRITERIA: quieter",
        "\U0001f4cb Proposal for approval \u2014 X\nWHY: a\nCHANGE: b",
        "Plan for approval \u2014 X\nWHY: a\nACCEPTANCE CRITERIA: b",
        "**Evolution proposal** \u2014 tighten X\n**WHY:** y",
        "_Evolution plan_: X\n__ACCEPTANCE CRITERIA__: b",
        "I just filed an evolution proposal for approval",
        "Done. I submitted an evolution plan to trim X.",
    ],
)
def test_costume_variants_detected(text: str) -> None:
    assert mimics_plan_review_message(text) is True


@pytest.mark.parametrize(
    "text",
    [
        "The plan is pending for your review on the dashboard.",
        "Plan p12 is waiting for your approval",
        "My plan for review: rerun the tests",
        "Plan for review: rerun the tests",
        "Proposal: open an issue to fix the flaky gate\nWhy: the race in X",
        "Plan:\n1. reproduce\n2. fix\nWhy: because",
        "## Plan\nChange: none needed",
        "Here is my plan for approval of PR fixes",
        "Evolution proposal ideas are in the issue tracker.",
        "WHY: the test flaked because of a race",
        "Evolution plan p12 is pending for your review on the dashboard.",
        "Evolution plan 3f2a failed self_review.\n\nWhy: ruff flagged an "
        "unused import.",
    ],
)
def test_honest_status_prose_not_detected(text: str) -> None:
    assert mimics_plan_review_message(text) is False
