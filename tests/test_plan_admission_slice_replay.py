"""``replay_admission`` never counts a slice draft's own proposal as occupied."""

from __future__ import annotations

from maestro.memory import EvolutionPlan
from maestro.planning.plan_admission import replay_admission
from maestro.planning.plan_corpus import draft_of
from maestro.planning.plan_replay import ReplayContext


def _plan(
    plan_id: str, parent: str | None = None, issue_number: int | None = 100,
) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title=plan_id, category="maintenance", rationale="r",
        proposed_changes=["c"], files_affected=[], expected_impact="e",
        status="pending_review", parent_plan_id=parent,
        issue_number=issue_number,
    )


def _ctx() -> ReplayContext:
    priors = [_plan("sib", "p1"), _plan("other")]
    return ReplayContext(
        cutoff="c", tree=None, prior_plans=tuple(draft_of(p) for p in priors),
        prior_status={"sib": "pending_review", "other": "approved"},
        prior_rejections=(),
    )


def test_slice_draft_with_live_sibling_and_one_other_is_kept() -> None:
    assert replay_admission(draft_of(_plan("slice2", "p1")), _ctx()) == "keep"


def test_unrelated_draft_still_refused_by_the_same_priors() -> None:
    assert replay_admission(draft_of(_plan("fresh")), _ctx()) == "refuse"
