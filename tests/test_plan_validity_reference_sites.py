"""``plan_validity.check_references``: V4 ``unlisted-site`` inside a listed test file."""

from __future__ import annotations

from pathlib import Path

import pytest

from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import (
    Criterion,
    ValidityDraft,
    VirtualTree,
    check_references,
)
from maestro.tree_retrieval import REFERENCE_CLOSURE_MAX_PATHS, TreeView

ROOT = Path("/fake/sites")
FILES = {
    "maestro/spec.py": "def gone():\n    pass\n\n\ndef kept():\n    pass\n",
    "tests/test_spec.py": (
        "from maestro.spec import gone, kept\n\n\n"
        "def test_gone():\n    gone()\n\n\n"
        "def test_kept():\n    kept()\n\n\n"
        "class TestBoth:\n"
        "    def test_both(self):\n        gone()\n        kept()\n\n"
        "    def test_patch(self):\n        patch('maestro.spec.gone')\n"
    ),
    "tests/test_broken.py": "def (:\n    gone()\n",
    "docs/spec.md": "`gone` is documented.\n",
}
DELETE_GONE = PlanEdit("maestro/spec.py", "gone", "delete")


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> VirtualTree:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    return VirtualTree(TreeView(ROOT, frozenset(FILES)))


def _reasons(tree: VirtualTree, *edits: PlanEdit) -> list[str]:
    draft = ValidityDraft(
        title="Remove gone", edits=edits, existing_owner=None,
        criteria=(Criterion("a", "tests/test_spec.py"),),
    )
    return [d.reason for d in check_references(draft, tree)]


def test_delete_leaving_uncovered_site_is_refused(tree: VirtualTree) -> None:
    reasons = _reasons(
        tree, DELETE_GONE, PlanEdit("tests/test_spec.py", "test_gone", "delete"),
        PlanEdit("tests/test_broken.py", "", "modify"),
    )
    assert reasons == [
        "[invalid:V4:unlisted-site:gone@2 unlisted:"
        "tests/test_spec.py::TestBoth.test_both,tests/test_spec.py::TestBoth.test_patch]",
    ]


def test_every_site_named_passes(tree: VirtualTree) -> None:
    assert _reasons(
        tree, DELETE_GONE,
        PlanEdit("tests/test_spec.py", "test_gone", "delete"),
        PlanEdit("tests/test_spec.py", "TestBoth", "modify"),
        PlanEdit("tests/test_broken.py", "", "modify"),
    ) == []


def test_class_docstring_site_covered_by_declared_members(
    mem_fs: dict[str, str], tree: VirtualTree,
) -> None:
    mem_fs[str(ROOT / "tests/test_spec.py")] = (
        "class TestGone:\n    \"\"\"Pins gone.\"\"\"\n\n"
        "    def test_one(self):\n        gone()\n"
    )
    assert _reasons(
        tree, DELETE_GONE, PlanEdit("tests/test_spec.py", "TestGone.test_one", "delete"),
        PlanEdit("tests/test_broken.py"),
    ) == []


def test_whole_file_edit_covers_every_site(tree: VirtualTree) -> None:
    # The module-level import is covered by any edit on the file; a symbol-less
    # edit covers the whole file.
    assert _reasons(
        tree, DELETE_GONE, PlanEdit("tests/test_spec.py"), PlanEdit("tests/test_broken.py"),
    ) == []


def test_module_level_import_alone_is_exempt(mem_fs: dict[str, str], tree: VirtualTree) -> None:
    mem_fs[str(ROOT / "tests/test_spec.py")] = "from maestro.spec import gone\n"
    assert _reasons(
        tree, DELETE_GONE, PlanEdit("tests/test_spec.py", "test_other", "modify"),
        PlanEdit("tests/test_broken.py", "", "modify"),
    ) == []


def test_modify_site_never_refuses(tree: VirtualTree) -> None:
    assert _reasons(
        tree, PlanEdit("maestro/spec.py", "gone", "modify"),
        PlanEdit("tests/test_spec.py", "test_kept", "modify"),
    ) == []


def test_unparseable_listed_file_refuses_nothing(tree: VirtualTree) -> None:
    reasons = _reasons(
        tree, DELETE_GONE, PlanEdit("tests/test_spec.py"),
        PlanEdit("tests/test_broken.py", "something", "modify"),
    )
    assert reasons == []


def test_overflowing_word_refuses_nothing(mem_fs: dict[str, str]) -> None:
    files = {f"tests/test_{i:03}.py": "def test_x():\n    gone()\n"
             for i in range(REFERENCE_CLOSURE_MAX_PATHS + 1)}
    files["maestro/spec.py"] = FILES["maestro/spec.py"]
    for rel, text in files.items():
        mem_fs[str(ROOT / rel)] = text
    tree = VirtualTree(TreeView(ROOT, frozenset(files)))
    assert _reasons(tree, DELETE_GONE, PlanEdit("tests/test_000.py", "test_y", "modify")) == []


def test_same_name_sibling_method_is_not_an_unlisted_site(
    mem_fs: dict[str, str], tree: VirtualTree,
) -> None:
    mem_fs[str(ROOT / "tests/test_spec.py")] = (
        "class TestA:\n    def test_round_trip(self):\n        pass\n\n\n"
        "class TestB:\n    def test_round_trip(self):\n        pass\n"
    )
    assert _reasons(
        tree, PlanEdit("tests/test_spec.py", "TestA.test_round_trip", "delete"),
    ) == []
