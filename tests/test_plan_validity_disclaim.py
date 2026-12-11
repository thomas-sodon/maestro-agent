"""V4 precision and author disclaims over the #4828 fixture (``unaffected_sites``)."""

from __future__ import annotations

import pytest

from maestro.planning.plan_edits import PlanEdit, UnaffectedSite
from maestro.planning.plan_validity import (
    Criterion,
    ValidityDraft,
    VirtualTree,
    check_references,
)
from tests._v4_untrusted_input_fixture import DELETE_FIELD, REAL_EDITS, ROOT, build_tree

QUERY_RESULT = "different symbol: QueryResult.untrusted_input"
#: The ambiguous sites left once the real references are edited.
DISCLAIMS = (
    UnaffectedSite("tests/structural_guards.py", "", "guard text naming the fan_out keyword"),
    UnaffectedSite("tests/support/workflow_seam_fake.py", "seam_result", QUERY_RESULT),
    UnaffectedSite("tests/test_sdk_taint_seam.py", "test_default_is_clean", QUERY_RESULT),
)


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> VirtualTree:
    return build_tree(mem_fs)


def _draft(edits: tuple[PlanEdit, ...], unaffected: tuple[UnaffectedSite, ...] = ()) -> ValidityDraft:
    return ValidityDraft(
        title="Drop NodeOutcome.untrusted_input", edits=edits, existing_owner=None,
        criteria=(Criterion("a", "tests/test_workflow_engine.py"),), unaffected=unaffected,
    )


def _reasons(draft: ValidityDraft, tree: VirtualTree) -> list[str]:
    return [d.reason for d in check_references(draft, tree)]


def test_ac1_real_edits_plus_disclaims_pass(tree: VirtualTree) -> None:
    assert _reasons(_draft(REAL_EDITS, DISCLAIMS), tree) == []


def test_precision_alone_leaves_only_the_ambiguous_test_files(tree: VirtualTree) -> None:
    # The keyword parameters, the QueryResult field, the taint parameters, the
    # scenario-pack keyword and the comment are dropped by syntax alone.
    assert _reasons(_draft(REAL_EDITS), tree) == [
        "[invalid:V4:unlisted-reference:untrusted_input@3 unlisted:tests/structural_guards.py,"
        "tests/support/workflow_seam_fake.py,tests/test_sdk_taint_seam.py]",
    ]


def test_ac2_missing_real_reference_is_still_refused(tree: VirtualTree) -> None:
    edits = tuple(e for e in REAL_EDITS if e.path != "maestro/planning/plan_critics.py")
    assert _reasons(_draft(edits, DISCLAIMS), tree) == [
        "[invalid:V4:unlisted-reference:untrusted_input@1 unlisted:maestro/planning/plan_critics.py]",
    ]


def test_partial_disclaim_keeps_the_file_unlisted(tree: VirtualTree) -> None:
    # seam_result names the word on two lines of one site; a disclaim of an
    # unrelated (but real) site of another file does not clear this file.
    disclaims = (DISCLAIMS[0], DISCLAIMS[2])
    assert _reasons(_draft(REAL_EDITS, disclaims), tree) == [
        "[invalid:V4:unlisted-reference:untrusted_input@1 unlisted:tests/support/workflow_seam_fake.py]",
    ]


@pytest.mark.parametrize(
    ("item", "code"),
    [
        (UnaffectedSite("tests/test_ghost.py", "", QUERY_RESULT), "unaffected-site-unknown:tests/test_ghost.py::"),
        (UnaffectedSite("tests/test_sdk_taint_seam.py", "test_missing", QUERY_RESULT),
         "unaffected-site-unknown:tests/test_sdk_taint_seam.py::test_missing"),
        # The site exists but never names the word.
        (UnaffectedSite("tests/test_sdk_taint_seam.py", "test_unrelated", QUERY_RESULT),
         "unaffected-site-unknown:tests/test_sdk_taint_seam.py::test_unrelated"),
        # The file names the word only where the syntax already excludes it.
        (UnaffectedSite("maestro/taint.py", "", QUERY_RESULT), "unaffected-site-unknown:maestro/taint.py::"),
        (UnaffectedSite("tests/test_sdk_taint_seam.py", "test_default_is_clean", "  "),
         "unaffected-site-reason:tests/test_sdk_taint_seam.py::test_default_is_clean"),
        (UnaffectedSite("tests/test_sdk_taint_seam.py", "test_default_is_clean", "TBD"),
         "unaffected-site-reason:tests/test_sdk_taint_seam.py::test_default_is_clean"),
    ],
)
def test_ac3_bad_disclaims_are_refused(tree: VirtualTree, item: UnaffectedSite, code: str) -> None:
    assert f"[invalid:V4:{code}]" in _reasons(_draft(REAL_EDITS, (*DISCLAIMS, item)), tree)


def test_disclaim_without_any_delete_is_unknown(tree: VirtualTree) -> None:
    draft = _draft((PlanEdit("maestro/sdk.py", "QueryResult", "modify"),), (DISCLAIMS[2],))
    assert _reasons(draft, tree) == [
        "[invalid:V4:unaffected-site-unknown:tests/test_sdk_taint_seam.py::test_default_is_clean]",
    ]


def test_disclaim_inside_a_listed_test_file_clears_its_site(tree: VirtualTree) -> None:
    listed = (*REAL_EDITS, PlanEdit("tests/test_sdk_taint_seam.py", "test_unrelated", "modify"))
    assert _reasons(_draft(listed, DISCLAIMS[:2]), tree) == [
        "[invalid:V4:unlisted-site:untrusted_input@1 unlisted:"
        "tests/test_sdk_taint_seam.py::test_default_is_clean]",
    ]
    assert _reasons(_draft(listed, DISCLAIMS), tree) == []


def test_whole_file_disclaim_covers_every_site(tree: VirtualTree) -> None:
    whole = (
        DISCLAIMS[0],
        UnaffectedSite("tests/support/workflow_seam_fake.py", "", QUERY_RESULT),
        UnaffectedSite("tests/test_sdk_taint_seam.py", "", QUERY_RESULT),
    )
    assert _reasons(_draft(REAL_EDITS, whole), tree) == []


def test_unparseable_test_file_counts_and_needs_a_whole_file_disclaim(
    tree: VirtualTree, mem_fs: dict[str, str],
) -> None:
    mem_fs[str(ROOT / "tests/test_sdk_taint_seam.py")] = "def (:\n    x.untrusted_input\n"
    disclaims = (*DISCLAIMS[:2], UnaffectedSite("tests/test_sdk_taint_seam.py", "", QUERY_RESULT))
    assert _reasons(_draft(REAL_EDITS, DISCLAIMS[:2]), tree) == [
        "[invalid:V4:unlisted-reference:untrusted_input@1 unlisted:tests/test_sdk_taint_seam.py]",
    ]
    assert _reasons(_draft(REAL_EDITS, disclaims), tree) == []


def test_non_python_disclaim_needs_the_word(tree: VirtualTree, mem_fs: dict[str, str]) -> None:
    mem_fs[str(ROOT / "tests/data.txt")] = "untrusted_input\n"
    mem_fs[str(ROOT / "tests/empty.txt")] = "nothing\n"
    files = frozenset((*tree.view.tracked, "tests/data.txt", "tests/empty.txt"))
    wider = VirtualTree(type(tree.view)(tree.view.root, files))
    ok = UnaffectedSite("tests/data.txt", "", QUERY_RESULT)
    bad = UnaffectedSite("tests/empty.txt", "", QUERY_RESULT)
    reasons = _reasons(_draft(REAL_EDITS, (*DISCLAIMS, ok, bad)), wider)
    assert reasons == ["[invalid:V4:unaffected-site-unknown:tests/empty.txt::]"]


def test_delete_without_disclaims_is_unchanged_for_a_whole_module(tree: VirtualTree) -> None:
    draft = _draft((PlanEdit("maestro/taint.py", "", "delete"),))
    assert _reasons(draft, tree) == [
        "[invalid:V4:unlisted-reference:maestro.taint@1 unlisted:maestro/workflows/engine.py]",
    ]


def test_field_delete_alone_names_the_real_maestro_readers(tree: VirtualTree) -> None:
    reasons = _reasons(_draft((DELETE_FIELD,)), tree)
    assert reasons == [
        "[invalid:V4:unlisted-reference:untrusted_input@5 unlisted:maestro/planning/plan_critics.py,"
        "tests/structural_guards.py,tests/support/workflow_seam_fake.py,+2 more]",
    ]


def test_tree_reader_defines_misses_an_absent_module(tree: VirtualTree) -> None:
    from maestro.planning.plan_validity import _TreeReader

    reader = _TreeReader(tree)
    assert reader.defines("maestro.sdk", "QueryResult") is not None
    assert reader.defines("maestro.nowhere", "QueryResult") is None


def test_per_site_disclaim_never_clears_a_module_level_reference(
    tree: VirtualTree, mem_fs: dict[str, str],
) -> None:
    """A file with a module-level reference line and a def site naming the word:
    the sweep shows the module-level line as the bare path, and only a
    whole-file disclaim (or an edit) covers it, so a per-site disclaim of the
    def site cannot silently clear a real module-level use."""
    path = "tests/test_mixed.py"
    mem_fs[str(ROOT / path)] = (
        'FLAG = "untrusted_input"\n\n\ndef test_reads():\n    assert x.untrusted_input\n'
    )
    wider = VirtualTree(type(tree.view)(tree.view.root, frozenset((*tree.view.tracked, path))))
    per_site = UnaffectedSite(path, "test_reads", QUERY_RESULT)
    refused = [f"[invalid:V4:unlisted-reference:untrusted_input@1 unlisted:{path}]"]
    assert _reasons(_draft(REAL_EDITS, (*DISCLAIMS, per_site)), wider) == refused
    assert _reasons(_draft(REAL_EDITS, DISCLAIMS), wider) == refused
    whole = UnaffectedSite(path, "", QUERY_RESULT)
    assert _reasons(_draft(REAL_EDITS, (*DISCLAIMS, whole)), wider) == []


def test_real_module_level_constructor_call_beside_a_disclaimed_def_site_refuses(
    tree: VirtualTree, mem_fs: dict[str, str],
) -> None:
    path = "tests/test_mixed.py"
    mem_fs[str(ROOT / path)] = (
        "from maestro.workflows.engine import NodeOutcome\n"
        'CASES = [NodeOutcome("n", untrusted_input=True)]\n\n\n'
        "def test_reads():\n    assert not QueryResult().untrusted_input\n"
    )
    wider = VirtualTree(type(tree.view)(tree.view.root, frozenset((*tree.view.tracked, path))))
    per_site = UnaffectedSite(path, "test_reads", QUERY_RESULT)
    assert _reasons(_draft(REAL_EDITS, (*DISCLAIMS, per_site)), wider) == [
        f"[invalid:V4:unlisted-reference:untrusted_input@1 unlisted:{path}]",
    ]
