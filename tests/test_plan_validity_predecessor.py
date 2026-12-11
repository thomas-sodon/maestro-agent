"""V4 resolution of symbols and owners that exist only in the virtual tree."""

from __future__ import annotations

from pathlib import Path

import pytest

from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import ValidityDraft, VirtualTree, check_references, check_targets
from maestro.tree_retrieval import TreeView

ROOT = Path("/repo")


def _tree(*preds: PlanEdit) -> VirtualTree:
    return VirtualTree(TreeView(ROOT, frozenset({"maestro/mod.py"})), preds)


def _draft(*edits: PlanEdit, owner: str | None = None) -> ValidityDraft:
    return ValidityDraft("Real title", edits, owner, (), ())


def test_symbol_in_whole_file_predecessor_create_is_uncheckable() -> None:
    tree = _tree(PlanEdit("maestro/new.py", "", "create"))
    assert check_targets(_draft(PlanEdit("maestro/new.py", "helper")), tree) == ()


def test_create_in_predecessor_file_does_not_collide() -> None:
    tree = _tree(PlanEdit("maestro/new.py", "", "create"))
    edit = PlanEdit("maestro/new.py", "helper", "create")
    assert check_targets(_draft(edit), tree) == ()


def test_owner_created_by_predecessor_resolves() -> None:
    tree = _tree(PlanEdit("maestro/new.py", "Helper", "create"))
    assert check_targets(_draft(owner="maestro/new.py::Helper"), tree) == ()


def test_owner_untracked_and_not_predecessor_refused() -> None:
    reasons = [d.reason for d in check_targets(_draft(owner="maestro/gone.py::X"), _tree())]
    assert reasons == ["[invalid:V4:owner:maestro/gone.py::X]"]


def test_symbol_scoped_predecessor_create_still_refuses_other_symbol() -> None:
    tree = _tree(PlanEdit("maestro/new.py", "made", "create"))
    reasons = [d.reason for d in check_targets(_draft(PlanEdit("maestro/new.py", "other")), tree)]
    assert reasons == ["[invalid:V4:symbol:other@maestro/new.py]"]


# ── predecessor_edits: V4 references aware of earlier slices ───────────────

REF_ROOT = Path("/fake/pred-refs")
REF_FILES = {
    "maestro/spec.py": "def helper():\n    return 1\n",
    "maestro/user.py": "from maestro.spec import helper\n",
    "tests/test_spec.py": (
        "from maestro.spec import helper\n\n\n"
        "def test_helper():\n    assert helper() == 1\n"
    ),
}
DELETE = PlanEdit("maestro/spec.py", "helper", "delete")


@pytest.fixture
def ref_view(mem_fs: dict[str, str]) -> TreeView:
    for rel, text in REF_FILES.items():
        mem_fs[str(REF_ROOT / rel)] = text
    return TreeView(REF_ROOT, frozenset(REF_FILES))


def _reasons(view: TreeView, *edits: PlanEdit, preds: tuple[PlanEdit, ...] = ()) -> list[str]:
    tree = VirtualTree(view, predecessor_edits=preds)
    return [d.reason for d in check_references(_draft(*edits), tree)]


def test_delete_reference_in_predecessor_edited_file_not_refused(ref_view: TreeView) -> None:
    preds = (
        PlanEdit("maestro/user.py", "", "modify"),
        PlanEdit("tests/test_spec.py", "", "modify"),
    )
    assert _reasons(ref_view, DELETE, preds=preds) == []


def test_predecessor_edits_default_empty_is_byte_identical(ref_view: TreeView) -> None:
    assert VirtualTree(ref_view).predecessor_edits == ()
    assert _reasons(ref_view, DELETE) == _reasons(ref_view, DELETE, preds=())
    assert _reasons(ref_view, DELETE) == [
        "[invalid:V4:unlisted-reference:helper@2 unlisted:maestro/user.py,tests/test_spec.py]",
    ]


def test_unlisted_site_covered_by_predecessor_edit(ref_view: TreeView) -> None:
    listed = (DELETE, PlanEdit("maestro/user.py", "", "modify"), PlanEdit("tests/test_spec.py", "helper", "modify"))
    assert _reasons(ref_view, *listed) == [
        "[invalid:V4:unlisted-site:helper@1 unlisted:tests/test_spec.py::test_helper]",
    ]
    site = (PlanEdit("tests/test_spec.py", "test_helper", "modify"),)
    assert _reasons(ref_view, *listed, preds=site) == []


# ── predecessor deletes: a later slice runs against a tree without them ────


def _targets(view: TreeView, *edits: PlanEdit, preds: tuple[PlanEdit, ...]) -> list[str]:
    creates = tuple(e for e in preds if e.mode == "create")
    tree = VirtualTree(view, predecessor_creates=creates, predecessor_edits=preds)
    return [d.reason for d in check_targets(_draft(*edits), tree)]


def test_modify_of_symbol_a_predecessor_deleted_refused(ref_view: TreeView) -> None:
    reasons = _targets(ref_view, PlanEdit("maestro/spec.py", "helper"), preds=(DELETE,))
    assert reasons == ["[invalid:V4:symbol:helper@maestro/spec.py]"]


def test_recreate_of_symbol_a_predecessor_deleted_does_not_collide(ref_view: TreeView) -> None:
    edit = PlanEdit("maestro/spec.py", "helper", "create")
    assert _targets(ref_view, edit, preds=(DELETE,)) == []


def test_predecessor_recreate_after_delete_restores_symbol(ref_view: TreeView) -> None:
    preds = (DELETE, PlanEdit("maestro/spec.py", "helper", "create"))
    assert _targets(ref_view, PlanEdit("maestro/spec.py", "helper"), preds=preds) == []


def test_modify_in_file_a_predecessor_deleted_refused(ref_view: TreeView) -> None:
    preds = (PlanEdit("maestro/spec.py", "", "delete"),)
    reasons = _targets(ref_view, PlanEdit("maestro/spec.py", ""), preds=preds)
    assert reasons == ["[invalid:V4:path-missing:maestro/spec.py]"]


CLASS_FILES = {"maestro/spec.py": "class Holder:\n    def method(self):\n        return 1\n"}


@pytest.fixture
def class_view(mem_fs: dict[str, str]) -> TreeView:
    for rel, text in CLASS_FILES.items():
        mem_fs[str(REF_ROOT / rel)] = text
    return TreeView(REF_ROOT, frozenset(CLASS_FILES))


def test_member_of_class_a_predecessor_deleted_refused(class_view: TreeView) -> None:
    preds = (PlanEdit("maestro/spec.py", "Holder", "delete"),)
    reasons = _targets(class_view, PlanEdit("maestro/spec.py", "Holder.method"), preds=preds)
    assert reasons == ["[invalid:V4:symbol:Holder.method@maestro/spec.py]"]


def test_owner_member_of_class_a_predecessor_deleted_refused(class_view: TreeView) -> None:
    tree = VirtualTree(class_view, predecessor_edits=(PlanEdit("maestro/spec.py", "Holder", "delete"),))
    reasons = [d.reason for d in check_targets(_draft(owner="maestro/spec.py::Holder.method"), tree)]
    assert reasons == ["[invalid:V4:owner:maestro/spec.py::Holder.method]"]


def test_symbol_recreated_after_whole_file_delete_resolves(ref_view: TreeView) -> None:
    preds = (PlanEdit("maestro/spec.py", "", "delete"), PlanEdit("maestro/spec.py", "fresh", "create"))
    assert _targets(ref_view, PlanEdit("maestro/spec.py", "fresh"), preds=preds) == []


def test_original_symbol_absent_after_whole_file_delete_and_recreate(ref_view: TreeView) -> None:
    preds = (PlanEdit("maestro/spec.py", "", "delete"), PlanEdit("maestro/spec.py", "fresh", "create"))
    reasons = _targets(ref_view, PlanEdit("maestro/spec.py", "helper"), preds=preds)
    assert reasons == ["[invalid:V4:symbol:helper@maestro/spec.py]"]


def test_whole_file_delete_after_recreate_removes_file_again(ref_view: TreeView) -> None:
    preds = (
        PlanEdit("maestro/spec.py", "", "delete"),
        PlanEdit("maestro/spec.py", "fresh", "create"),
        PlanEdit("maestro/spec.py", "", "delete"),
    )
    reasons = _targets(ref_view, PlanEdit("maestro/spec.py", ""), preds=preds)
    assert reasons == ["[invalid:V4:path-missing:maestro/spec.py]"]


def test_original_symbol_absent_after_whole_file_delete_and_whole_file_recreate(ref_view: TreeView) -> None:
    preds = (PlanEdit("maestro/spec.py", "", "delete"), PlanEdit("maestro/spec.py", "", "create"))
    reasons = _targets(ref_view, PlanEdit("maestro/spec.py", "helper"), preds=preds)
    assert reasons == ["[invalid:V4:symbol:helper@maestro/spec.py]"]
