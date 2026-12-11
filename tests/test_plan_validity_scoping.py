"""PR #4782 review: V4 symbol scoping and V6 verify_ref over predecessor creates."""

from __future__ import annotations

import pytest

from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import (
    Criterion,
    ValidityDraft,
    VirtualTree,
    check_criteria,
    check_targets,
)
from maestro.tree_retrieval import TreeView
from tests.test_plan_validity import ROOT

MOD_PY = '''\
import logging

log = logging.getLogger(name="load")


class Store:
    def load(self):
        def inner():
            pass

    class Inner:
        def close(self):
            pass


if True:
    def run():
        pass


def top():
    pass


def create_router():
    async def plan_feedback():
        pass

    def helper():
        pass

    if True:
        class Panel:
            def show(self):
                pass
    try:
        def tried():
            pass
    except ValueError:
        def handled():
            pass
    match 1:
        case 1:
            def matched():
                pass


def other_factory():
    def helper():
        pass
'''
FILES = {"maestro/x.py": MOD_PY, "tests/test_x.py": "def test_a():\n    pass\n"}


@pytest.fixture
def files(mem_fs: dict[str, str]) -> dict[str, str]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    return mem_fs


def _tree(preds: tuple[PlanEdit, ...] = ()) -> VirtualTree:
    return VirtualTree(TreeView(ROOT, frozenset(FILES)), preds)


def _draft(*edits: PlanEdit, ref: str = "tests/test_x.py::test_a") -> ValidityDraft:
    return ValidityDraft("Real title", edits, None, (Criterion("it works", ref),), ())


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        # A module-level create does not collide with a method, a nested def,
        # a def under ``if`` or a ``name=`` keyword string.
        (PlanEdit("maestro/x.py", "load", "create"), []),
        (PlanEdit("maestro/x.py", "inner", "create"), []),
        (PlanEdit("maestro/x.py", "close", "create"), []),
        (PlanEdit("maestro/x.py", "top", "create"),
         ["[invalid:V4:create-collision:top@maestro/x.py]"]),
        (PlanEdit("maestro/x.py", "Store.load", "create"),
         ["[invalid:V4:create-collision:Store.load@maestro/x.py]"]),
        (PlanEdit("maestro/x.py", "Store.Inner.close", "create"),
         ["[invalid:V4:create-collision:Store.Inner.close@maestro/x.py]"]),
        # A dotted create equal to a nested qualname collides; a bare one never does.
        (PlanEdit("maestro/x.py", "plan_feedback", "create"), []),
        (PlanEdit("maestro/x.py", "create_router.plan_feedback", "create"),
         ["[invalid:V4:create-collision:create_router.plan_feedback@maestro/x.py]"]),
        # A modify resolves a nested definition bare or by dotted qualname.
        (PlanEdit("maestro/x.py", "inner"), []),
        (PlanEdit("maestro/x.py", "Store.load.inner"), []),
        (PlanEdit("maestro/x.py", "plan_feedback"), []),
        (PlanEdit("maestro/x.py", "create_router.plan_feedback"), []),
        (PlanEdit("maestro/x.py", "create_router.Panel.show"), []),
        (PlanEdit("maestro/x.py", "create_router.tried"), []),
        (PlanEdit("maestro/x.py", "handled"), []),
        (PlanEdit("maestro/x.py", "matched"), []),
        # A bare name nested in two scopes resolves, like a bare class member.
        (PlanEdit("maestro/x.py", "helper"), []),
        # A genuinely missing nested name is still refused, bare or dotted.
        (PlanEdit("maestro/x.py", "missing"), ["[invalid:V4:symbol:missing@maestro/x.py]"]),
        (PlanEdit("maestro/x.py", "create_router.missing"),
         ["[invalid:V4:symbol:create_router.missing@maestro/x.py]"]),
        (PlanEdit("maestro/x.py", "Store.load"), []),
        # A modify may still name a ``name=`` keyword string.
        (PlanEdit("maestro/x.py", "load"), []),
    ],
)
def test_create_and_modify_are_scoped(
    files: dict[str, str], edit: PlanEdit, expected: list[str],
) -> None:
    assert [d.reason for d in check_targets(_draft(edit), _tree())] == expected


@pytest.mark.parametrize(
    ("preds", "ref", "ok"),
    [
        ((PlanEdit("tests/test_new.py", "test_x", "create"),),
         "pytest tests/test_new.py::test_x", True),
        ((PlanEdit("tests/test_new.py", "", "create"),), "pytest tests/test_new.py", True),
        ((PlanEdit("tests/test_new.py", "test_x", "create"),),
         "pytest tests/test_new.py::test_y", False),
        ((), "pytest tests/test_new.py::test_x", False),
    ],
)
def test_verify_ref_sees_predecessor_creates(
    files: dict[str, str], preds: tuple[PlanEdit, ...], ref: str, ok: bool,
) -> None:
    defects = check_criteria(_draft(ref=ref), _tree(preds))
    assert any("V6:verify-ref" in d.reason for d in defects) is (not ok)


@pytest.mark.parametrize(
    ("owner", "ok"),
    [
        ("maestro/x.py::create_router.plan_feedback", True),
        ("maestro/x.py::plan_feedback", True),
        ("maestro/x.py::create_router.missing", False),
    ],
)
def test_owner_resolves_nested_definitions(
    files: dict[str, str], owner: str, ok: bool,
) -> None:
    draft = ValidityDraft("Real title", (), owner, (Criterion("it works", "tests/test_x.py::test_a"),), ())
    defects = check_targets(draft, _tree())
    owner_refused = any("V4:owner" in d.reason for d in defects)
    assert owner_refused == (not ok)


def test_nested_index_reads_module_and_class_bodies_like_symbol_indexes() -> None:
    """A nested name is indexed only under a parent ``_py_symbols`` resolves:
    module and class bodies are direct-children only, function bodies look
    through compound blocks."""
    import ast

    from maestro.planning.plan_validity import _py_nested_defs, _py_symbols

    source = (
        "if TYPE_CHECKING:\n"
        "    def guarded():\n"
        "        def inner_g(): ...\n"
        "class C:\n"
        "    if True:\n"
        "        def m(self):\n"
        "            def deep(): ...\n"
        "    def n(self):\n"
        "        if True:\n"
        "            def kept(): ...\n"
    )
    module = ast.parse(source)
    assert _py_nested_defs(module) == frozenset({"C.n.kept"})
    assert "C.n" in _py_symbols(module)
    assert "C.m" not in _py_symbols(module)
    assert "guarded" not in _py_symbols(module)
