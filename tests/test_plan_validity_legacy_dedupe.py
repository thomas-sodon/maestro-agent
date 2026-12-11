"""``legacy_draft`` collapses duplicate ``files_affected`` paths after normalising."""

from __future__ import annotations

from pathlib import Path

from maestro.planning.plan_corpus import PlanDraft
from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import VirtualTree, check_targets, legacy_draft
from maestro.tree_retrieval import TreeView


def _draft(files: tuple[str, ...]) -> PlanDraft:
    return PlanDraft(
        plan_id="p", title="Real title", category="capability", rationale="r",
        proposed_changes=("add new.py helper",), files_affected=files,
        acceptance_criteria=("it works",), created_at="2026-10-02",
        source_task_id=None, parent_plan_id=None,
    )


def test_repeated_new_file_is_one_create_edit() -> None:
    projected = legacy_draft(_draft(("maestro/new.py", "./maestro/new.py")))
    assert projected.edits == (PlanEdit("maestro/new.py", "", "create"),)


def test_repeated_new_file_is_not_a_create_collision() -> None:
    projected = legacy_draft(_draft(("maestro/new.py", "./maestro/new.py")))
    tree = VirtualTree(TreeView(Path("/repo"), frozenset({"maestro/mod.py"})), ())
    assert check_targets(projected, tree) == ()
