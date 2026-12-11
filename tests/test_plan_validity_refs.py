"""verify_ref grammar breadth and the inherited-member owner refusal."""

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
from tests.test_plan_validity import FILES, ROOT, _codes, _draft, _tree

BASE_PY = "class Base:\n    def shared(self):\n        pass\n\n\nclass Sub(Base):\n    def own(self):\n        pass\n"


@pytest.fixture
def files(mem_fs: dict[str, str]) -> dict[str, str]:
    for rel, text in {**FILES, "maestro/mod.py": BASE_PY}.items():
        mem_fs[str(ROOT / rel)] = text
    return mem_fs


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("pytest -k foo tests/test_x.py", []),
        ("pytest --tb=short tests/test_x.py::test_a", []),
        ("tests/test_x.py::test_a[1]", []),
        ("pytest tests/test_x.py::TestB::test_c[a-b]", []),
        ("python -m pytest tests/test_x.py", []),
        ("python3 -m pytest tests/test_x.py", []),
        ("python3.14 -m pytest tests/test_x.py::test_a", []),
        ("pytest -k", ["[invalid:V6:verify-ref:pytest -k]"]),
        ("python -m pip tests/test_x.py", ["[invalid:V6:verify-ref:python -m pip tests/test_x.py]"]),
        ("node -m pytest tests/test_x.py", ["[invalid:V6:verify-ref:node -m pytest tests/test_x.py]"]),
        ("tests/test_x.py::ghost[1]", ["[invalid:V6:verify-ref:tests/test_x.py::ghost[1]]"]),
    ],
)
def test_verify_ref_common_pytest_forms(
    files: dict[str, str], ref: str, expected: list[str],
) -> None:
    draft = _draft(criteria=(Criterion("c", ref),))
    assert _codes(check_criteria(draft, _tree())) == expected


def test_inherited_member_named_on_subclass_is_refused(files: dict[str, str]) -> None:
    """Intended: an inherited method's owner is the base that defines it."""
    tree = _tree(frozenset(FILES) | {"maestro/mod.py"})
    modify = _draft(PlanEdit("maestro/mod.py", "Sub.shared"))
    assert _codes(check_targets(modify, tree)) == [
        "[invalid:V4:symbol:Sub.shared@maestro/mod.py]",
    ]
    assert check_targets(_draft(PlanEdit("maestro/mod.py", "Base.shared")), tree) == ()
    owned = _draft(owner="maestro/mod.py::Sub.shared")
    assert _codes(check_targets(owned, tree)) == ["[invalid:V4:owner:maestro/mod.py::Sub.shared]"]


# ── every verify_ref resolves, each failure named ───────────────────────────

AUTO = "tests/test_auto_fix.py"
EVO = "tests/test_evolution.py"
GHOSTS = (
    "test_auto_fix_clean_self_commit_not_amended",
    "test_converge_continues_after_self_commit",
    "test_auto_fix_no_change_still_stuck",
)
CREATED = "test_auto_fix_self_commit_counts_as_progress"
REF_FILES = {
    AUTO: "def test_existing():\n    pass\n",
    EVO: "def test_create_pr_propagates_generic_notification_exception():\n    pass\n",
}


@pytest.fixture
def ref_files(files: dict[str, str]) -> dict[str, str]:
    for rel, text in REF_FILES.items():
        files[str(ROOT / rel)] = text
    return files


def _ref_tree() -> VirtualTree:
    return _tree(frozenset(FILES) | frozenset(REF_FILES))


def _cites(*refs: str) -> tuple[Criterion, ...]:
    return tuple(Criterion(f"c{i}", ref) for i, ref in enumerate(refs))


def _759_draft(*extra: PlanEdit) -> ValidityDraft:
    return _draft(
        PlanEdit(AUTO, CREATED, "create"), *extra,
        criteria=_cites(*(f"{AUTO}::{n}" for n in (CREATED, *GHOSTS))),
    )


def test_759_shape_names_each_undeclared_test(ref_files: dict[str, str]) -> None:
    assert _codes(check_criteria(_759_draft(), _ref_tree())) == [
        # A create of a different test in the same file declares none of these.
        f"[invalid:V6:verify-ref-undeclared:{AUTO}::{n}]" for n in GHOSTS
    ]
    declared = _759_draft(*(PlanEdit(AUTO, n, "create") for n in GHOSTS))
    assert check_criteria(declared, _ref_tree()) == ()


def test_7c6_shape_names_the_nonexistent_test(ref_files: dict[str, str]) -> None:
    edits = (
        PlanEdit("maestro/evolution.py", "other"),
        PlanEdit(EVO, "test_create_pr_absorbs_notifier_transport_error", "create"),
    )
    created = f"{EVO}::test_create_pr_absorbs_notifier_transport_error"
    ghost = f"{EVO}::test_create_pr_notify_other_exception_propagates"
    draft = _draft(*edits, criteria=_cites(created, ghost))
    assert _codes(check_criteria(draft, _ref_tree())) == [f"[invalid:V6:verify-ref-undeclared:{ghost}]"]
    real = f"{EVO}::test_create_pr_propagates_generic_notification_exception"
    assert check_criteria(_draft(*edits, criteria=_cites(created, real)), _ref_tree()) == ()


def test_whole_file_create_resolves_any_test(files: dict[str, str]) -> None:
    draft = _draft(
        PlanEdit("tests/test_new.py", "", "create"),
        criteria=_cites("tests/test_new.py::test_a", "tests/test_new.py::TestK::test_b"),
    )
    assert check_criteria(draft, _tree()) == ()
    path_only = _draft(
        PlanEdit("tests/test_new.py", "test_a", "create"), criteria=_cites("tests/test_new.py"),
    )
    assert check_criteria(path_only, _tree()) == ()


def test_class_create_resolves_its_methods(files: dict[str, str]) -> None:
    draft = _draft(
        PlanEdit("tests/test_new.py", "TestK", "create"),
        criteria=_cites("tests/test_new.py::TestK::test_b"),
    )
    assert check_criteria(draft, _tree()) == ()
    ghost = "tests/test_x.py::TestB::test_missing"
    modify = _draft(PlanEdit("tests/test_x.py", "TestB"), criteria=_cites(ghost))
    # A modify-only edit of a tracked test file declares no new test: the
    # refusal names that case as ``verify-ref-undeclared``.
    assert _codes(check_criteria(modify, _tree())) == [f"[invalid:V6:verify-ref-undeclared:{ghost}]"]


@pytest.mark.parametrize(
    ("symbol", "ref"),
    [("TestB.test_new", "tests/test_x.py::TestB::test_new"), ("test_new", "tests/test_x.py::test_new")],
)
def test_modify_naming_a_ghost_test_is_refused(files: dict[str, str], symbol: str, ref: str) -> None:
    draft = _draft(PlanEdit("tests/test_x.py", symbol), criteria=_cites(ref))
    assert _codes(check_criteria(draft, _tree())) == [f"[invalid:V6:verify-ref-undeclared:{ref}]"]
    created = _draft(PlanEdit("tests/test_x.py", symbol, "create"), criteria=_cites(ref))
    assert check_criteria(created, _tree()) == ()


def test_bare_symbol_does_not_resolve_class_scoped_ref(files: dict[str, str]) -> None:
    ghost = "tests/test_t.py::TestK::test_b"
    draft = _draft(PlanEdit("tests/test_t.py", "test_b", "create"), criteria=_cites(ghost))
    assert _codes(check_criteria(draft, _tree())) == [f"[invalid:V6:verify-ref:{ghost}]"]


def test_existing_test_refs_resolve(files: dict[str, str]) -> None:
    draft = _draft(criteria=_cites(
        "tests/test_x.py::test_a", "tests/test_x.py::TestB::test_c", "tests/test_x.py::test_a[1]",
    ))
    assert check_criteria(draft, _tree()) == ()


def test_one_test_two_criteria(files: dict[str, str]) -> None:
    ref = "tests/test_x.py::test_a"
    same = _draft(criteria=_cites(ref, ref))
    assert _codes(check_criteria(same, _tree())) == [f"[invalid:V6:verify-ref-duplicate:{ref}]"]
    ghost = "tests/test_x.py::test_ghost"
    twice = _draft(criteria=_cites(ghost, f" {ghost} "))
    assert _codes(check_criteria(twice, _tree())) == [
        f"[invalid:V6:verify-ref:{ghost}]", f"[invalid:V6:verify-ref-duplicate:{ghost}]",
    ]


def test_no_ref_keeps_bare_defect(files: dict[str, str]) -> None:
    draft = _draft(criteria=(Criterion("a"), Criterion("b", ""), Criterion("c", "   ")))
    assert _codes(check_criteria(draft, _tree())) == ["[invalid:V6:verify-ref]"]


def test_require_verify_ref_false_skips(ref_files: dict[str, str]) -> None:
    assert check_criteria(_759_draft(), _ref_tree(), require_verify_ref=False) == ()
