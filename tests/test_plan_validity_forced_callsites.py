"""V5 forced call-site exemption over the #4828 fixture (``forced_callsites``)."""

from __future__ import annotations

import pytest

from maestro.planning.plan_edits import ForcedCallsite, PlanEdit
from maestro.planning.plan_validity import (
    MAX_FORCED_CALLSITE_FILES,
    Criterion,
    ValidityDraft,
    VirtualTree,
    check_shape,
    validate,
)
from tests._v5_forced_callsite_fixture import (
    ENGINE,
    EXTRA_CALLERS,
    ISSUE_4828_EDITS,
    ISSUE_4828_FORCED,
    MUTUAL_A,
    MUTUAL_B,
    OPS,
    TRIGGER,
    WORKFLOW,
    build_tree,
)

FAN_OUT = f"{ENGINE}::fan_out"


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> VirtualTree:
    return build_tree(mem_fs)


def _draft(
    edits: tuple[PlanEdit, ...] = ISSUE_4828_EDITS,
    forced: tuple[ForcedCallsite, ...] = ISSUE_4828_FORCED,
) -> ValidityDraft:
    return ValidityDraft(
        title="Drop the write-only untrusted_input", edits=edits, existing_owner=None,
        criteria=(Criterion("a", "tests/test_workflow_engine.py"),), forced=forced,
    )


def _v4_v5(draft: ValidityDraft, tree: VirtualTree) -> list[str]:
    verdict = validate(draft, tree, require_verify_ref=False)
    return [d.reason for d in verdict.defects if d.criterion in ("V4", "V5")]


def _v5(draft: ValidityDraft, tree: VirtualTree) -> list[str]:
    return [d.reason for d in check_shape(draft, tree)]


def test_issue_4828_shape_passes_v4_and_v5_with_forced_callsites(tree: VirtualTree) -> None:
    assert _v4_v5(_draft(), tree) == []


def test_issue_4828_shape_without_declaration_refused_files_5(tree: VirtualTree) -> None:
    assert _v4_v5(_draft(forced=()), tree) == ["[invalid:V5:files:5]"]


def test_forced_file_with_unrelated_edit_refused(tree: VirtualTree) -> None:
    edits = (*ISSUE_4828_EDITS, PlanEdit(WORKFLOW, "keep_me", "modify"))
    assert _v5(_draft(edits), tree) == [
        "[invalid:V5:files:5]",
        f"[invalid:V5:forced-callsite-site:{WORKFLOW}::keep_me]",
    ]


@pytest.mark.parametrize("extra", [
    PlanEdit(TRIGGER, "", "modify"),
    PlanEdit(TRIGGER, "new_helper", "create"),
    PlanEdit(TRIGGER, "unrelated", "delete"),
])
def test_forced_file_whole_file_create_or_delete_edit_refused(
    tree: VirtualTree, extra: PlanEdit,
) -> None:
    reasons = _v5(_draft((*ISSUE_4828_EDITS, extra)), tree)
    assert reasons == [
        "[invalid:V5:files:5]",
        f"[invalid:V5:forced-callsite-site:{TRIGGER}::{extra.symbol}]",
    ]


def test_forced_files_over_bound_refused(tree: VirtualTree) -> None:
    callers = EXTRA_CALLERS[:MAX_FORCED_CALLSITE_FILES + 1]
    edits = (
        PlanEdit(ENGINE, "fan_out", "modify"),
        *(PlanEdit(p, f"call_{i}", "modify") for i, p in enumerate(callers)),
    )
    forced = tuple(ForcedCallsite(p, FAN_OUT, "remove-parameter") for p in callers)
    assert _v5(_draft(edits, forced), tree) == [
        f"[invalid:V5:files:{len(callers) + 1}]",
        f"[invalid:V5:forced-callsites:{len(callers)}]",
    ]


def test_forced_files_at_bound_pass(tree: VirtualTree) -> None:
    callers = EXTRA_CALLERS[:MAX_FORCED_CALLSITE_FILES]
    edits = (
        PlanEdit(ENGINE, "fan_out", "modify"),
        *(PlanEdit(p, f"call_{i}", "modify") for i, p in enumerate(callers)),
    )
    forced = tuple(ForcedCallsite(p, FAN_OUT, "remove-parameter") for p in callers)
    assert _v5(_draft(edits, forced), tree) == []


@pytest.mark.parametrize("fc", [
    ForcedCallsite(WORKFLOW, f"{ENGINE}::not_edited", "remove-parameter"),
    ForcedCallsite(WORKFLOW, f"{WORKFLOW}::_one_node", "remove-parameter"),
    ForcedCallsite(WORKFLOW, "fan_out", "remove-parameter"),
    ForcedCallsite(WORKFLOW, f"{ENGINE}::", "remove-parameter"),
], ids=["not-a-plan-edit", "same-file", "no-path", "no-symbol"])
def test_forced_by_not_a_plan_edit_refused(tree: VirtualTree, fc: ForcedCallsite) -> None:
    reasons = _v5(_draft(forced=(fc, ISSUE_4828_FORCED[1])), tree)
    assert reasons == ["[invalid:V5:files:5]", f"[invalid:V5:forced-callsite-signature:{WORKFLOW}]"]


def test_change_mode_mismatch_refused(tree: VirtualTree) -> None:
    # ``delete`` declared, but the plan only modifies fan_out.
    fc = ForcedCallsite(WORKFLOW, FAN_OUT, "delete")
    reasons = _v5(_draft(forced=(fc, ISSUE_4828_FORCED[1])), tree)
    assert reasons == ["[invalid:V5:files:5]", f"[invalid:V5:forced-callsite-signature:{WORKFLOW}]"]


def test_rename_needs_a_modify_edit(tree: VirtualTree) -> None:
    edits = (*ISSUE_4828_EDITS, PlanEdit(OPS, "helper", "delete"))
    fc = ForcedCallsite(TRIGGER, f"{OPS}::helper", "rename")
    reasons = _v5(_draft(edits, (ISSUE_4828_FORCED[0], fc)), tree)
    assert reasons == ["[invalid:V5:files:5]", f"[invalid:V5:forced-callsite-signature:{TRIGGER}]"]


def test_remove_parameter_on_non_def_refused(tree: VirtualTree) -> None:
    edits = (*ISSUE_4828_EDITS, PlanEdit("maestro/sdk.py", "QueryResult.untrusted_input", "modify"))
    fc = ForcedCallsite(TRIGGER, "maestro/sdk.py::QueryResult.untrusted_input", "remove-parameter")
    reasons = _v5(_draft(edits, (ISSUE_4828_FORCED[0], fc)), tree)
    assert reasons[1:] == [f"[invalid:V5:forced-callsite-signature:{TRIGGER}]"]


def test_remove_parameter_on_unparseable_home_refused(tree: VirtualTree) -> None:
    edits = (*ISSUE_4828_EDITS, PlanEdit("maestro/planning/broken.py", "broken", "modify"))
    fc = ForcedCallsite(TRIGGER, "maestro/planning/broken.py::broken", "remove-parameter")
    reasons = _v5(_draft(edits, (ISSUE_4828_FORCED[0], fc)), tree)
    assert reasons[1:] == [f"[invalid:V5:forced-callsite-signature:{TRIGGER}]"]


@pytest.mark.parametrize(("home_edit", "forced_by"), [
    (PlanEdit("maestro.toml", "loop.foo_enabled", "delete"), "maestro.toml::loop.foo_enabled"),
    (PlanEdit("docs/notes.md", "fan_out", "delete"), "docs/notes.md::fan_out"),
    (PlanEdit("tests/test_plan_workflow.py", "fan_out", "delete"), "tests/test_plan_workflow.py::fan_out"),
    (PlanEdit(ENGINE, "ghost_symbol", "delete"), f"{ENGINE}::ghost_symbol"),
], ids=["toml-key", "doc", "test", "undefined-py-symbol"])
def test_delete_of_non_code_or_undefined_home_refused(
    tree: VirtualTree, home_edit: PlanEdit, forced_by: str,
) -> None:
    # A TOML key (whose module name ``maestro`` binds any ``from maestro
    # import``), a doc, a test, or a symbol the home never defines carries
    # no Python signature, so it forces no call site.
    fc = ForcedCallsite(TRIGGER, forced_by, "delete")
    reasons = _v5(_draft((*ISSUE_4828_EDITS, home_edit), (ISSUE_4828_FORCED[0], fc)), tree)
    assert reasons[1:] == [f"[invalid:V5:forced-callsite-signature:{TRIGGER}]"]


def test_delete_change_passes_with_delete_edit(tree: VirtualTree) -> None:
    edits = (
        PlanEdit(ENGINE, "fan_out", "delete"),
        PlanEdit(EXTRA_CALLERS[0], "call_0", "modify"),
    )
    fc = ForcedCallsite(EXTRA_CALLERS[0], FAN_OUT, "delete")
    assert _v5(_draft(edits, (fc,)), tree) == []


@pytest.mark.parametrize(("path", "files"), [
    ("maestro/planning/never_tracked.py", 6),
    ("tests/test_plan_workflow.py", 5),
    ("docs/notes.md", 5),
    ("maestro/extra/not_edited.py", 5),
], ids=["untracked", "test", "doc", "not-edited"])
def test_forced_path_unknown_untracked_test_or_doc_refused(
    tree: VirtualTree, path: str, files: int,
) -> None:
    edits = (*ISSUE_4828_EDITS, *(() if path.endswith("not_edited.py") else (PlanEdit(path, "", "modify"),)))
    fc = ForcedCallsite(path, FAN_OUT, "remove-parameter")
    reasons = _v5(_draft(edits, (*ISSUE_4828_FORCED, fc)), tree)
    assert reasons == [f"[invalid:V5:files:{files}]", f"[invalid:V5:forced-callsite-unknown:{path}]"]


def test_forced_file_without_real_reference_refused(tree: VirtualTree) -> None:
    path = "maestro/planning/comment_only.py"
    edits = (*ISSUE_4828_EDITS, PlanEdit(path, "fan_out_like", "modify"))
    fc = ForcedCallsite(path, FAN_OUT, "remove-parameter")
    reasons = _v5(_draft(edits, (*ISSUE_4828_FORCED, fc)), tree)
    assert reasons == ["[invalid:V5:files:6]", f"[invalid:V5:forced-callsite-signature:{path}]"]


def test_unparseable_forced_file_refused(tree: VirtualTree) -> None:
    path = "maestro/planning/broken.py"
    edits = (*ISSUE_4828_EDITS, PlanEdit(path, "broken", "modify"))
    fc = ForcedCallsite(path, FAN_OUT, "remove-parameter")
    reasons = _v5(_draft(edits, (*ISSUE_4828_FORCED, fc)), tree)
    assert reasons == ["[invalid:V5:files:6]", f"[invalid:V5:forced-callsite-site:{path}::broken]"]


def test_false_declaration_refused_under_cap(tree: VirtualTree) -> None:
    edits = (PlanEdit(ENGINE, "fan_out", "modify"), PlanEdit(WORKFLOW, "keep_me", "modify"))
    fc = ForcedCallsite(WORKFLOW, FAN_OUT, "remove-parameter")
    assert _v5(_draft(edits, (fc,)), tree) == [f"[invalid:V5:forced-callsite-site:{WORKFLOW}::keep_me]"]


def test_forced_file_that_forces_another_refused_as_chain(tree: VirtualTree) -> None:
    chain = ForcedCallsite(OPS, FAN_OUT, "remove-parameter")
    reasons = _v5(_draft(forced=(*ISSUE_4828_FORCED, chain)), tree)
    assert reasons == ["[invalid:V5:files:5]", f"[invalid:V5:forced-callsite-home:{OPS}]"]


def test_undeclared_chain_home_refused(tree: VirtualTree) -> None:
    forced = (ISSUE_4828_FORCED[0], ForcedCallsite(OPS, FAN_OUT, "remove-parameter"))
    reasons = _v5(_draft(forced=forced), tree)
    assert reasons == ["[invalid:V5:files:5]", f"[invalid:V5:forced-callsite-home:{OPS}]"]


def test_files_forcing_each_other_refused(tree: VirtualTree) -> None:
    edits = (
        PlanEdit(MUTUAL_A, "f", "modify"),
        PlanEdit(MUTUAL_B, "g", "modify"),
        *(PlanEdit(EXTRA_CALLERS[i], f"call_{i}", "modify") for i in range(3)),
    )
    forced = (
        ForcedCallsite(MUTUAL_A, f"{MUTUAL_B}::g", "remove-parameter"),
        ForcedCallsite(MUTUAL_B, f"{MUTUAL_A}::f", "remove-parameter"),
    )
    assert _v5(_draft(edits, forced), tree) == [
        "[invalid:V5:files:5]",
        f"[invalid:V5:forced-callsite-home:{MUTUAL_A}]",
        f"[invalid:V5:forced-callsite-home:{MUTUAL_B}]",
    ]
