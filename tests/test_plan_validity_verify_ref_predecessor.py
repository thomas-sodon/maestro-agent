"""PR #4782 review: V6 verify_ref over a predecessor that touches a tracked test file."""

from __future__ import annotations

import pytest

from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import Criterion, ValidityDraft, VirtualTree, check_criteria
from maestro.tree_retrieval import TreeView
from tests.test_plan_validity import ROOT

FILES = {"tests/test_x.py": "def test_a():\n    pass\n"}


@pytest.fixture
def files(mem_fs: dict[str, str]) -> dict[str, str]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    return mem_fs


def _refused(ref: str, *preds: PlanEdit) -> bool:
    draft = ValidityDraft("Real title", (), None, (Criterion("it works", ref),), ())
    defects = check_criteria(draft, VirtualTree(TreeView(ROOT, frozenset(FILES)), preds))
    return any("V6:verify-ref" in d.reason for d in defects)


@pytest.mark.parametrize(
    ("ref", "preds", "refused"),
    [
        # A symbol-level predecessor create in a tracked file still lets an
        # existing test in that file resolve.
        ("pytest tests/test_x.py::test_a", (PlanEdit("tests/test_x.py", "test_new", "create"),), False),
        ("pytest tests/test_x.py::test_new", (PlanEdit("tests/test_x.py", "test_new", "create"),), False),
        ("pytest tests/test_x.py::test_zz", (PlanEdit("tests/test_x.py", "test_new", "create"),), True),
        # A whole-file predecessor create is uncheckable, as in V4.
        ("pytest tests/test_new.py::test_any", (PlanEdit("tests/test_new.py", "", "create"),), False),
        # A symbol-only create of an untracked file does not make it exist.
        ("pytest tests/test_new.py", (PlanEdit("tests/test_new.py", "test_x", "create"),), True),
    ],
)
def test_verify_ref_against_predecessor(
    files: dict[str, str], ref: str, preds: tuple[PlanEdit, ...], refused: bool,
) -> None:
    assert _refused(ref, *preds) is refused
