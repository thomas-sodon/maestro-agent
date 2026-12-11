"""Tests for the deterministic V4-V6 plan validator (proposal 163)."""

from __future__ import annotations

import ast
import json
import tomllib
from collections.abc import Iterator
from dataclasses import FrozenInstanceError, asdict
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from maestro import memory as memory_module
from maestro.audit_checks import JsonlGateActivationLedger, load_all_gate_activations
from maestro.evolution import UNPARSEABLE_PLAN_PLACEHOLDER, _mint_scope_check
from maestro.flag_lifecycle import (
    CUTOVER_FLAGS,
    EXPERIMENTAL_FLAGS,
    PROD_ONLY_CANARIES,
    PROD_ONLY_DISABLED,
    PROD_ONLY_OPERATIONAL,
)
from maestro.memory import DuplicatePlanError, EvolutionPlan, Memory, PlanStep
from maestro.planner import check_plan_scope
from maestro.planning import plan_validity as pv
from maestro.planning.plan_corpus import PlanDraft
from maestro.planning.plan_edits import EDIT_MODES, PlanEdit, format_edit
from maestro.planning.plan_status_history import load_plan_status_history
from maestro.planning.plan_validity import (
    INVALID_REASON_MAX_CHARS,
    MANIFESTED_FLAGS,
    Criterion,
    Defect,
    ValidityDraft,
    ValidityVerdict,
    VirtualTree,
    check_criteria,
    check_shape,
    check_targets,
    legacy_draft,
    record_invalid,
    validate,
)
from maestro.remediation_tracker import is_owned_obsolete_row
from maestro.tree_retrieval import TreeView
from tests.structural_guards import WORKFLOW_IMPORT_PURITY

ROOT = Path("/fake/tree")
SRC = Path(__file__).resolve().parent.parent / "maestro" / "planning"

MEMORY_PY = '''\
class Memory:
    LIMIT = 3

    def refine_plan(self):
        pass


def submit_for_review():
    pass


async def later():
    pass


CONST: int = 1
'''
CONFIG_PY = '''\
class Config:
    loop_evolve_every: int = 1
    refutable_standdown_enabled: bool = False
'''
FLAGS_PY = 'X = ExperimentalFlag(flag="x_enabled")\nY = thing(name="y_name")\n'
DEFAULTS_TOML = 'top = 1\n[loop]\nevolve_every = 2\nrefutable_standdown_enabled = false\n'
OVERLAY_TOML = '[loop]\nevolve_every = 0\n'
TEST_PY = 'def test_a():\n    pass\n\n\nclass TestB:\n    def test_c(self):\n        pass\n'
CLI_PY = '''\
import argparse
parser = argparse.ArgumentParser()
sub = parser.add_subparsers()
p = sub.add_parser("plan-eval")
'''

FILES = {
    "maestro/memory.py": MEMORY_PY,
    "maestro/evolution_submission.py": "def submit_for_review():\n    pass\n",
    "maestro/evolution.py": "def other():\n    pass\n",
    "docs/x.md": "# Old section\n",
    "maestro/config.py": CONFIG_PY,
    "maestro/flags.py": FLAGS_PY,
    "maestro/broken.py": "def (:\n",
    "maestro/notes.txt": "x",
    "maestro.toml": DEFAULTS_TOML,
    "maestro.production.toml": OVERLAY_TOML,
    "tests/test_x.py": TEST_PY,
    "pyproject.toml": "[tool]\n",
}


@pytest.fixture
def files(mem_fs: dict[str, str]) -> dict[str, str]:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    return mem_fs


def _tree(
    tracked: Iterator[str] | frozenset[str] | None = None,
    preds: tuple[PlanEdit, ...] = (),
) -> VirtualTree:
    paths = frozenset(FILES) if tracked is None else frozenset(tracked)
    return VirtualTree(TreeView(ROOT, paths), preds)


def _draft(
    *edits: PlanEdit,
    title: str = "Real title",
    owner: str | None = None,
    criteria: tuple[Criterion, ...] = (Criterion("it works", "tests/test_x.py::test_a"),),
    changes: tuple[str, ...] = (),
) -> ValidityDraft:
    return ValidityDraft(title, tuple(edits), owner, criteria, changes)


def _codes(defects: tuple[Defect, ...]) -> list[str]:
    return [d.reason for d in defects]


# ── AC1 / AC2: shape and purity ──────────────────────────────────────────────


def test_dataclasses_frozen_and_modes() -> None:
    edit = PlanEdit("a.py")
    with pytest.raises(FrozenInstanceError):
        edit.path = "b"  # type: ignore[misc]
    assert EDIT_MODES == ("modify", "create", "delete")
    assert edit.mode == "modify"
    assert edit.symbol == ""


def test_reason_rendering() -> None:
    assert Defect("V6", "verify-ref").reason == "[invalid:V6:verify-ref]"
    assert Defect("V5", "files", "4").reason == "[invalid:V5:files:4]"
    assert INVALID_REASON_MAX_CHARS <= memory_module._OBSOLETE_REASON_MAX_CHARS
    long = Defect("V4", "path-missing", "a" * 1000).reason
    assert len(long) <= INVALID_REASON_MAX_CHARS
    assert long.startswith("[invalid:V4:path-missing:")
    assert long.endswith("]")


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found.update(f"{node.module}.{a.name}" for a in node.names)
    return found


def _hits(names: set[str], forbidden: set[str]) -> set[str]:
    return {n for n in names for f in forbidden if n == f or n.startswith(f + ".")}


def test_module_purity() -> None:
    edits_imports = _imports(SRC / "plan_edits.py")
    assert not any(name.startswith("maestro") for name in edits_imports)
    forbidden = {
        "maestro.planner", "maestro.evolution", "maestro.sdk",
        "maestro.executor", "maestro.tool_gating",
    }
    for name in ("plan_edits.py", "plan_validity.py"):
        assert _hits(_imports(SRC / name), forbidden) == set()
        tree = ast.parse((SRC / name).read_text(encoding="utf-8"))
        classes = {n.name for n in ast.walk(tree) if isinstance(n, ast.ClassDef)}
        assert not (classes & {"GateContext", "GateOutcome", "GateKind"})
    assert WORKFLOW_IMPORT_PURITY.baseline == frozenset()


def test_verdict_ok() -> None:
    assert ValidityVerdict().ok is True
    assert ValidityVerdict((Defect("V4", "x"),)).ok is False


# ── AC3-AC6: V4 ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (PlanEdit("maestro/nope.py"), ["[invalid:V4:path-missing:maestro/nope.py]"]),
        (PlanEdit("maestro/nope.py", mode="delete"), ["[invalid:V4:path-missing:maestro/nope.py]"]),
        (PlanEdit("./maestro/memory.py"), []),
        (PlanEdit("../etc/passwd"), ["[invalid:V4:path-unconfined:../etc/passwd]"]),
        (PlanEdit("/abs/x.py"), ["[invalid:V4:path-unconfined:/abs/x.py]"]),
        (PlanEdit("pyproject.toml", "anything"), []),
        (PlanEdit("maestro/new.py"), []),
        (PlanEdit("maestro/memory.py", "submit_for_review"), []),
        (PlanEdit("maestro/memory.py", "later"), []),
        (PlanEdit("maestro/memory.py", "CONST"), []),
        (PlanEdit("maestro/memory.py", "Memory.LIMIT"), []),
        (PlanEdit("maestro/memory.py", "Memory.refine_plan"), []),
        (PlanEdit("maestro/memory.py", "Memory.nope"),
         ["[invalid:V4:symbol:Memory.nope@maestro/memory.py]"]),
        (PlanEdit("maestro/config.py", "loop_evolve_every"), []),
        (PlanEdit("maestro/flags.py", "x_enabled"), []),
        (PlanEdit("maestro/flags.py", "y_name"), []),
        (PlanEdit("maestro.toml", "top"), []),
        (PlanEdit("maestro.toml", "evolve_every"), []),
        (PlanEdit("maestro.toml", "loop.evolve_every"), []),
        (PlanEdit("maestro.toml", "[loop] evolve_every"), []),
        (PlanEdit("maestro.toml", "[loop] missing"),
         ["[invalid:V4:symbol:[loop] missing@maestro.toml]"]),
        (PlanEdit("maestro/broken.py", "whatever"), []),
        (PlanEdit("maestro/notes.txt", "whatever"), []),
        (PlanEdit("maestro/new.py", "made"), []),
        (PlanEdit("maestro/new.py", "other"), ["[invalid:V4:symbol:other@maestro/new.py]"]),
    ],
)
def test_v4_paths_and_symbols(
    files: dict[str, str], edit: PlanEdit, expected: list[str],
) -> None:
    tree = _tree(preds=(PlanEdit("maestro/new.py", "made", "create"),))
    assert _codes(check_targets(_draft(edit), tree)) == expected


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (PlanEdit("maestro/evolution.py", "submit_for_review"),
         ["[invalid:V4:symbol:submit_for_review@maestro/evolution.py]"]),
        (PlanEdit("maestro/evolution_submission.py", "submit_for_review"), []),
    ],
)
def test_v4_symbol_in_wrong_module(
    files: dict[str, str], edit: PlanEdit, expected: list[str],
) -> None:
    assert _codes(check_targets(_draft(edit), _tree())) == expected


def test_v4_predecessor_paths_normalised(files: dict[str, str]) -> None:
    tree = _tree(preds=(PlanEdit("./maestro/new.py", "made", "create"),))
    assert check_targets(_draft(PlanEdit("maestro/new.py", "made")), tree) == ()


def test_v4_owner_ghost(files: dict[str, str]) -> None:
    assert _codes(check_targets(_draft(owner="maestro/mod.py::ghost"), _tree())) == [
        "[invalid:V4:owner:maestro/mod.py::ghost]",
    ]


def test_v4_empty_tracked_raises() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        VirtualTree(TreeView(ROOT, frozenset()))


@pytest.mark.parametrize(
    ("edits", "expected"),
    [
        ((PlanEdit("maestro/memory.py", mode="create"),),
         ["[invalid:V4:create-collision:maestro/memory.py]"]),
        ((PlanEdit("maestro/new.py", mode="create"),),
         ["[invalid:V4:create-collision:maestro/new.py]"]),
        ((PlanEdit("maestro/memory.py", "submit_for_review", mode="create"),),
         ["[invalid:V4:create-collision:submit_for_review@maestro/memory.py]"]),
        ((PlanEdit("maestro/memory.py", "fresh", mode="create"),), []),
        ((PlanEdit("maestro/broken.py", "newfn", mode="create"),), []),
        ((PlanEdit("pyproject.toml", "newkey", mode="create"),), []),
        ((PlanEdit("docs/x.md", "New section", mode="create"),), []),
        ((PlanEdit("maestro/new.py", "made", mode="create"),),
         ["[invalid:V4:create-collision:made@maestro/new.py]"]),
        ((PlanEdit("maestro/brand.py", mode="create"),), []),
        ((PlanEdit("maestro/brand.py", mode="create"), PlanEdit("maestro/brand.py", mode="create")),
         ["[invalid:V4:create-collision:maestro/brand.py]"]),
    ],
)
def test_v4_creates(
    files: dict[str, str], edits: tuple[PlanEdit, ...], expected: list[str],
) -> None:
    tree = _tree(preds=(PlanEdit("maestro/new.py", "made", "create"),))
    assert _codes(check_targets(_draft(*edits), tree)) == expected


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        (None, []),
        ("none", []),
        ("None", []),
        ("maestro/memory.py::submit_for_review", []),
        ("./maestro/memory.py::Memory.refine_plan", []),
        ("maestro/memory.py::gone", ["[invalid:V4:owner:maestro/memory.py::gone]"]),
        ("maestro/gone.py::x", ["[invalid:V4:owner:maestro/gone.py::x]"]),
        ("maestro/memory.py", ["[invalid:V4:owner:maestro/memory.py]"]),
    ],
)
def test_v4_owner(files: dict[str, str], owner: str | None, expected: list[str]) -> None:
    assert _codes(check_targets(_draft(owner=owner), _tree())) == expected


# ── AC7-AC9: V5 ──────────────────────────────────────────────────────────────


def test_v5_file_count(files: dict[str, str]) -> None:
    four = [PlanEdit(f"maestro/m{i}.py") for i in range(4)]
    assert _codes(check_shape(_draft(*four), _tree())) == ["[invalid:V5:files:4]"]
    extras = (
        PlanEdit("./maestro/m0.py"), PlanEdit("tests/test_a.py"),
        PlanEdit("maestro_sdk/tests/helper.py"), PlanEdit("x/test_b.py"),
        PlanEdit("x/conftest.py"), PlanEdit("docs/a.txt"), PlanEdit("README.md"),
    )
    three = (*four[:3], *extras)
    assert check_shape(_draft(*three), _tree()) == ()
    assert check_shape(
        _draft(*four), _tree(), required_paths=frozenset({"maestro/m3.py"}),
    ) == ()


def test_manifested_flags_union() -> None:
    expected = {
        e.flag for reg in (
            EXPERIMENTAL_FLAGS, CUTOVER_FLAGS, PROD_ONLY_CANARIES,
            PROD_ONLY_DISABLED, PROD_ONLY_OPERATIONAL,
        ) for e in reg
    }
    assert frozenset(expected) == MANIFESTED_FLAGS


FLAG = "refutable_standdown_enabled"


@pytest.mark.parametrize(
    "edit",
    [
        PlanEdit("maestro/config.py", FLAG),
        PlanEdit("maestro.toml", f"[loop] {FLAG}"),
        PlanEdit("maestro.toml", f"loop.{FLAG}"),
        PlanEdit("maestro/flag_lifecycle.py", FLAG),
        PlanEdit("maestro.toml", FLAG),
        PlanEdit("maestro.production.toml", f"[loop] {FLAG}"),
        PlanEdit("maestro/config.py", "enable_session_reuse"),
        PlanEdit("maestro/flag_lifecycle.py", "session_landing_enabled"),
    ],
)
def test_v5_flag_refused_unless_admitted(files: dict[str, str], edit: PlanEdit) -> None:
    tracked = frozenset(FILES) | {"maestro/flag_lifecycle.py"}
    flag = pv._flag_form_index()[edit.symbol]
    defects = check_shape(_draft(edit), _tree(tracked), overlay_env="none")
    assert _codes(defects) == [f"[invalid:V5:flag:{flag}]"]
    assert check_shape(
        _draft(edit, edit), _tree(tracked), overlay_env="none",
        admitted_flags=frozenset({flag}),
    ) == ()


def test_v5_cutover_flag_is_manifested() -> None:
    assert "enable_session_reuse" in {e.flag for e in CUTOVER_FLAGS}


@pytest.mark.parametrize(
    "edit",
    [
        PlanEdit("maestro/config.py", "unmanifested_enabled"),
        PlanEdit("maestro.toml", "[loop] unmanifested"),
        PlanEdit("maestro.dev.toml", "other_key"),
        PlanEdit("maestro/memory.py", FLAG),
        PlanEdit("maestro/config.py", "loop_new_probe_enabled", "create"),
        PlanEdit("maestro.toml", "new_probe_enabled", "create"),
        PlanEdit("maestro/flag_lifecycle.py", "EXPERIMENTAL_FLAGS"),
        PlanEdit("maestro/loop/x.py", FLAG),
    ],
)
def test_v5_flag_passes(files: dict[str, str], edit: PlanEdit) -> None:
    assert check_shape(_draft(edit), _tree(), overlay_env="none") == ()


@pytest.mark.parametrize(
    ("edits", "expected"),
    [
        ((PlanEdit("maestro/config.py", "loop_evolve_every"),),
         ["[invalid:V5:overlay:loop.evolve_every]"]),
        ((PlanEdit("maestro.toml", "evolve_every"),),
         ["[invalid:V5:overlay:loop.evolve_every]"]),
        ((PlanEdit("maestro.toml", "[loop] evolve_every"),
          PlanEdit("maestro.toml", "loop.evolve_every")),
         ["[invalid:V5:overlay:loop.evolve_every]"]),
        ((PlanEdit("maestro/config.py", "loop_evolve_every"),
          PlanEdit("maestro.production.toml", "[loop] evolve_every")), []),
        ((PlanEdit("maestro.toml", "evolve_every"),
          PlanEdit("maestro.production.toml", "evolve_every")), []),
        ((PlanEdit("maestro/config.py", "not_a_field"),), []),
        ((PlanEdit("maestro.toml", "top"),), []),
        ((PlanEdit("maestro.toml", "loop_evolve_every"),),
         ["[invalid:V5:overlay:loop.evolve_every]"]),
        ((PlanEdit("maestro/memory.py", "loop_evolve_every"),), []),
        ((PlanEdit("maestro/config.py"),), []),
    ],
)
def test_v5_overlay(
    files: dict[str, str], edits: tuple[PlanEdit, ...], expected: list[str],
) -> None:
    assert _codes(check_shape(_draft(*edits), _tree())) == expected


def test_v5_overlay_missing_or_undecodable(files: dict[str, str]) -> None:
    edit = PlanEdit("maestro/config.py", "loop_evolve_every")
    untracked = frozenset(FILES) - {"maestro.production.toml"}
    assert check_shape(_draft(edit), _tree(untracked)) == ()
    files[str(ROOT / "maestro.production.toml")] = "[[[bad"
    assert check_shape(_draft(edit), _tree()) == ()


# ── AC10-AC12: V6 ────────────────────────────────────────────────────────────


def test_v6_duplicate_verify_ref_refused_once_per_ref(files: dict[str, str]) -> None:
    a, b = "tests/test_x.py::test_a", "tests/test_x.py"
    criteria = (Criterion("1", a), Criterion("2", a), Criterion("3", f" {a} "), Criterion("4", b),
                Criterion("5", b), Criterion("6", "pytest tests/test_x.py -k once"))
    assert _codes(check_criteria(_draft(criteria=criteria), _tree())) == [
        f"[invalid:V6:verify-ref-duplicate:{a}]", f"[invalid:V6:verify-ref-duplicate:{b}]",
    ]
    assert check_criteria(_draft(criteria=criteria), _tree(), require_verify_ref=False) == ()


def test_v6_counts(files: dict[str, str]) -> None:
    good = tuple(Criterion("ok", f"pytest tests/test_x.py -k c{i}") for i in range(11))
    assert _codes(check_criteria(_draft(criteria=()), _tree())) == [
        "[invalid:V6:criteria-count:0]", "[invalid:V6:verify-ref]",
    ]
    assert check_criteria(_draft(criteria=good[:10]), _tree()) == ()
    assert _codes(check_criteria(_draft(criteria=good), _tree())) == [
        "[invalid:V6:criteria-count:11]",
    ]
    source = (SRC / "plan_validity.py").read_text(encoding="utf-8")
    assert "ACCEPTANCE_CRITERIA_MAX_ITEMS =" not in source


@pytest.mark.parametrize(
    "title",
    ["", "  ", "placeholder", "TBD", "todo", "N/A", "...", "<...>",
     "Abstain: nothing", "Decline to plan", "No plan today"],
)
def test_v6_placeholder_titles(files: dict[str, str], title: str) -> None:
    assert _codes(check_criteria(_draft(title=title), _tree())) == [
        "[invalid:V6:placeholder:title]",
    ]


def test_v6_real_title_naming_placeholder(files: dict[str, str]) -> None:
    draft = _draft(title="Add placeholder detection to the validator")
    assert check_criteria(draft, _tree()) == ()


def test_v6_placeholder_criteria_and_changes(files: dict[str, str]) -> None:
    assert pv._UNPARSEABLE_PLAN_TEXT == UNPARSEABLE_PLAN_PLACEHOLDER
    draft = _draft(
        criteria=(Criterion("TBD"), Criterion("x", "tests/test_x.py")),
        changes=(UNPARSEABLE_PLAN_PLACEHOLDER,),
    )
    assert _codes(check_criteria(draft, _tree())) == [
        "[invalid:V6:placeholder:criteria]", "[invalid:V6:placeholder:proposed_changes]",
    ]
    assert check_criteria(_draft(changes=("real change",)), _tree()) == ()


@pytest.mark.parametrize(
    ("ref", "edits", "ok"),
    [
        ("tests/test_x.py::test_a", (), True),
        ("tests/test_x.py::TestB::test_c", (), True),
        ("tests/test_x.py::test_missing", (), False),
        ("tests/test_new.py::test_a", (PlanEdit("tests/test_new.py", mode="create"),), True),
        ("tests/test_new.py::test_a", (), False),
        ("pytest tests/test_x.py", (), True),
        ("python3.14 -m pytest tests/test_x.py::test_a", (), True),
        ("pytest maestro/broken.py::x", (), False),
        ("pytest maestro/memory.py", (), False),
        ("pytest maestro/memory.py::Memory", (), False),
        ("maestro plan-eval --split heldout", (), True),
        ("maestro brand-new", (), False),
        ("maestro brand-new", (PlanEdit("maestro/cli.py"),), True),
        ("just eyeball it", (), False),
        ("", (), False),
    ],
)
def test_v6_verify_ref(
    files: dict[str, str], ref: str, edits: tuple[PlanEdit, ...], ok: bool,
) -> None:
    files[str(ROOT / "maestro/cli.py")] = CLI_PY
    tree = _tree(frozenset(FILES) | {"maestro/cli.py"})
    draft = _draft(*edits, criteria=(Criterion("c", ref),))
    defects = check_criteria(draft, tree)
    assert (defects == ()) is ok


def test_v6_verify_ref_no_cli_and_every_ref(files: dict[str, str]) -> None:
    draft = _draft(criteria=(Criterion("c", "maestro plan-eval"),))
    assert _codes(check_criteria(draft, _tree())) == ["[invalid:V6:verify-ref:maestro plan-eval]"]
    many = _draft(criteria=(Criterion("a", "nope"), Criterion("b"), Criterion("c", "tests/test_x.py")))
    assert _codes(check_criteria(many, _tree())) == ["[invalid:V6:verify-ref:nope]"]
    assert check_criteria(draft, None, require_verify_ref=False) == ()
    assert _codes(check_criteria(draft, None)) == ["[invalid:V6:verify-ref:maestro plan-eval]"]


def test_v6_scope_injection(files: dict[str, str]) -> None:
    stub = MagicMock(return_value=(False, "x"))
    draft = _draft(
        PlanEdit("maestro/memory.py"), PlanEdit("./maestro/memory.py", "Memory"),
        PlanEdit("maestro/config.py"), changes=("c1",),
    )
    assert _codes(check_criteria(draft, _tree(), scope_check=stub)) == ["[invalid:V6:scope:x]"]
    stub.assert_called_once_with(("c1",), ["maestro/memory.py", "maestro/config.py"])
    assert check_criteria(draft, _tree(), scope_check=None) == ()


def _real_scope(changes: Any, paths: Any) -> tuple[bool, str]:
    steps = [PlanStep(step_id=f"pc_{i}", description=c) for i, c in enumerate(changes)]
    return check_plan_scope(steps, list(paths))


def test_v6_real_scope_wrapper(files: dict[str, str]) -> None:
    edits = (PlanEdit("maestro/a.py", mode="create"), PlanEdit("maestro/b.py", mode="create"))
    bad = _draft(*edits, changes=("edit maestro/a.py", "edit maestro/b.py"))
    good = _draft(*edits, changes=("add tests verifying maestro/a.py and maestro/b.py",))
    assert _codes(check_criteria(bad, _tree(), scope_check=_real_scope)) == [
        "[invalid:V6:scope:maestro/a.py, maestro/b.py]",
    ]
    assert check_criteria(good, _tree(), scope_check=_real_scope) == ()


_OPERATOR_FUEL_EDITS = (
    PlanEdit("maestro/memory.py", "Memory._save_all_plans", "modify"),
    PlanEdit("tests/test_memory_plans.py", "test_save_all_plans_locks", "create"),
    PlanEdit("tests/test_memory_plans.py", "test_save_all_plans_round_trip", "create"),
    PlanEdit("tests/test_migration.py", "test_migration_keeps_plans", "create"),
)


def _mint_shape_draft(*edits: PlanEdit) -> ValidityDraft:
    criteria = tuple(
        Criterion(f"criterion {i}", f"{e.path}::{e.symbol}")
        for i, e in enumerate(edits) if e.path.startswith("tests/")
    )
    return _draft(
        *edits, criteria=criteria, changes=tuple(format_edit(e) for e in edits),
    )


def test_v6_mint_scope_credits_split_test_module(files: dict[str, str]) -> None:
    draft = _mint_shape_draft(*_OPERATOR_FUEL_EDITS)
    assert check_criteria(draft, _tree(), scope_check=_mint_scope_check) == ()


def test_v6_mint_scope_still_refuses_untested_sibling(files: dict[str, str]) -> None:
    draft = _mint_shape_draft(
        *_OPERATOR_FUEL_EDITS, PlanEdit("maestro/config.py", "Config", "modify"),
    )
    assert _codes(check_criteria(draft, _tree(), scope_check=_mint_scope_check)) == [
        "[invalid:V6:scope:maestro/config.py]",
    ]


_ROUTES_PY = """\
def create_router():
    async def plan_feedback():
        pass

    return None
"""


_FEEDBACK_TEST_PY = """\
async def test_feedback_full_ledger_409(mem_fs):
    pass
"""

_FEEDBACK = "tests/test_dashboard_plan_feedback.py"


@pytest.mark.parametrize(
    ("symbol", "test_name", "verify_refs"),
    [
        # d1a9e95b0546 (V4 refusal): its production verify_refs, verbatim.
        (
            "plan_feedback", "test_feedback_queued_undrained_count_409",
            (f"{_FEEDBACK}::test_feedback_queued_undrained_count_409",) * 3
            + (f"{_FEEDBACK}::test_feedback_full_ledger_409",),
        ),
        # Its dotted variant.
        (
            "create_router.plan_feedback", "test_feedback_queued_undrained_count_409",
            (f"{_FEEDBACK}::test_feedback_queued_undrained_count_409",) * 3
            + (f"{_FEEDBACK}::test_feedback_full_ledger_409",),
        ),
        # 21d8262993f6 (V6 refusal): its production verify_refs, verbatim.
        (
            "create_router", "test_feedback_409_counts_queued_messages",
            (f"{_FEEDBACK}::test_feedback_409_counts_queued_messages",) * 2
            + (_FEEDBACK,),
        ),
    ],
)
def test_v4_v6_operator_fuel_4815_shapes(
    mem_fs: dict[str, str], symbol: str, test_name: str, verify_refs: tuple[str, ...],
) -> None:
    """The refused #4815 drafts: a routes.py modify plus one new test in the
    existing feedback test module, one criterion per production verify_ref.

    V4 accepts them; their verbatim refs share one test across criteria, so
    V6 now refuses that shared ref once (``verify-ref-duplicate``)."""
    tracked = {"maestro/dashboard/routes.py": _ROUTES_PY, _FEEDBACK: _FEEDBACK_TEST_PY}
    for rel, text in tracked.items():
        mem_fs[str(ROOT / rel)] = text
    edits = (
        PlanEdit("maestro/dashboard/routes.py", symbol, "modify"),
        PlanEdit(_FEEDBACK, test_name, "create"),
    )
    draft = _draft(
        *edits,
        owner=f"maestro/dashboard/routes.py::{symbol}",
        criteria=tuple(Criterion(f"criterion {i}", ref) for i, ref in enumerate(verify_refs)),
        changes=tuple(format_edit(e) for e in edits),
    )
    verdict = validate(
        draft, _tree(iter(tracked)), require_verify_ref=True, scope_check=_mint_scope_check,
    )
    assert _codes(verdict.defects) == [f"[invalid:V6:verify-ref-duplicate:{verify_refs[0]}]"]


# ── AC13: ordering and purity ────────────────────────────────────────────────


def test_validate_order_and_single_parse(files: dict[str, str]) -> None:
    parses: dict[str, int] = {"ast": 0, "toml": 0}
    real_parse, real_loads = ast.parse, tomllib.loads

    def counting_parse(*a: Any, **k: Any) -> Any:
        parses["ast"] += 1
        return real_parse(*a, **k)

    def counting_loads(*a: Any, **k: Any) -> Any:
        parses["toml"] += 1
        return real_loads(*a, **k)

    mixed = _draft(
        PlanEdit("maestro/memory.py", "submit_for_review"),
        PlanEdit("maestro/memory.py", "Memory"),
        PlanEdit("maestro.toml", "top"),
        PlanEdit("maestro.toml", "[loop] evolve_every"),
        PlanEdit("maestro/gone.py"),
        title="TBD",
        criteria=(Criterion("a", "tests/test_x.py::test_a"), Criterion("b", "tests/test_x.py")),
    )
    with (
        patch("subprocess.run", side_effect=AssertionError("no subprocess")),
        patch.object(pv.ast, "parse", counting_parse),
        patch.object(pv.tomllib, "loads", counting_loads),
    ):
        verdict = validate(mixed, _tree())
    assert verdict.ok is False
    assert verdict.defects[0].criterion == "V4"
    assert [d.criterion for d in verdict.defects] == ["V4", "V5", "V6"]
    assert parses == {"ast": 2, "toml": 2}
    clean = _draft(PlanEdit("maestro/memory.py", "submit_for_review"))
    assert validate(clean, _tree()).ok is True


# ── AC14: record_invalid ─────────────────────────────────────────────────────


MEM_DIR = Path("/fake/mem")


def _plan(status: str = "pending_review") -> EvolutionPlan:
    return EvolutionPlan(
        plan_id="p1", title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at="2026-11-30T00:00:00+00:00",
        acceptance_criteria=["a"], status=status,  # type: ignore[arg-type]
    )


def _history(mem_fs: dict[str, str]) -> list[str]:
    text = mem_fs.get(str(MEM_DIR / "plan_status_history.jsonl"), "")
    return [line for line in text.splitlines() if '"obsolete"' in line]


def test_record_invalid_writes_once(mem_fs: dict[str, str]) -> None:
    mem = Memory(MEM_DIR)
    ledger = JsonlGateActivationLedger(MEM_DIR)
    verdict = ValidityVerdict((Defect("V4", "path-missing", "maestro/x.py"), Defect("V6", "scope")))
    reason = "[invalid:V4:path-missing:maestro/x.py]"
    record_invalid(mem, ledger, _plan(), verdict)
    plan = mem.get_plan("p1")
    assert plan is not None
    assert plan.status == "obsolete"
    assert plan.obsolete_reason == reason
    assert plan.refused_at_submission is True
    assert plan.reviewed_at is not None
    assert is_owned_obsolete_row(asdict(plan)) is False
    rows = load_all_gate_activations(MEM_DIR)
    assert [(r.gate, r.action, r.detail) for r in rows] == [("plan_validity", "invalid", reason)]
    assert len(_history(mem_fs)) == 1


def test_refused_plan_is_born_obsolete(mem_fs: dict[str, str]) -> None:
    # One append carries the terminal status: the plans file never holds a
    # pending_review row for a refusal, so no crash window makes it approvable.
    mem = Memory(MEM_DIR)
    record_invalid(mem, JsonlGateActivationLedger(MEM_DIR), _plan(), ValidityVerdict((Defect("V6", "scope"),)))
    rows = mem_fs[str(MEM_DIR / "evolution_plans.jsonl")].splitlines()
    assert len(rows) == 1
    assert json.loads(rows[0])["status"] == "obsolete"
    assert mem.get_pending_plans() == []


def test_record_invalid_duplicate_raises(mem_fs: dict[str, str]) -> None:
    mem = Memory(MEM_DIR)
    mem.save_evolution_plan(_plan())
    ledger = JsonlGateActivationLedger(MEM_DIR)
    with pytest.raises(DuplicatePlanError):
        record_invalid(mem, ledger, _plan(), ValidityVerdict((Defect("V6", "scope"),)))
    assert load_all_gate_activations(MEM_DIR) == []


@pytest.mark.parametrize("reason", ["", "   ", "x" * 1000])
def test_save_refused_plan_bad_reason(mem_fs: dict[str, str], reason: str) -> None:
    mem = Memory(MEM_DIR)
    with pytest.raises(ValueError, match="reason"):
        mem.save_refused_plan(_plan(), reason)
    assert mem.get_plan("p1") is None


def test_save_refused_plan_non_string_reason(mem_fs: dict[str, str]) -> None:
    with pytest.raises(TypeError, match="reason must be a string"):
        Memory(MEM_DIR).save_refused_plan(_plan(), 7)  # type: ignore[arg-type]


def test_record_invalid_ok_verdict_raises(mem_fs: dict[str, str]) -> None:
    mem = MagicMock()
    ledger = MagicMock()
    with pytest.raises(ValueError, match="defect"):
        record_invalid(mem, ledger, _plan(), ValidityVerdict())
    mem.save_refused_plan.assert_not_called()
    ledger.append.assert_not_called()


# ── Review-round fixes ───────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("Config.refutable_standdown_enabled",
         ["[invalid:V5:flag:refutable_standdown_enabled]"]),
        ("refutable_standdown_enabled", ["[invalid:V5:flag:refutable_standdown_enabled]"]),
    ],
)
def test_v5_flag_dotted_config_symbol(
    files: dict[str, str], symbol: str, expected: list[str],
) -> None:
    draft = _draft(PlanEdit("maestro/config.py", symbol))
    assert _codes(check_shape(draft, _tree())) == expected


def test_v5_overlay_dotted_config_symbol(files: dict[str, str]) -> None:
    draft = _draft(PlanEdit("maestro/config.py", "Config.loop_evolve_every"))
    assert _codes(check_shape(draft, _tree())) == ["[invalid:V5:overlay:loop.evolve_every]"]


def test_v5_toml_symbol_not_split(files: dict[str, str]) -> None:
    draft = _draft(PlanEdit("maestro.toml", "Config.top"))
    assert check_shape(draft, _tree()) == ()


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("Memory.submit_for_review", []),
        ("Memory.fresh", []),
        ("Memory.refine_plan",
         ["[invalid:V4:create-collision:Memory.refine_plan@maestro/memory.py]"]),
        ("Memory.LIMIT", ["[invalid:V4:create-collision:Memory.LIMIT@maestro/memory.py]"]),
    ],
)
def test_v4_create_dotted_is_class_scoped(
    files: dict[str, str], symbol: str, expected: list[str],
) -> None:
    draft = _draft(PlanEdit("maestro/memory.py", symbol, mode="create"))
    assert _codes(check_targets(draft, _tree())) == expected


def test_v4_class_scoped_annotated_member(files: dict[str, str]) -> None:
    draft = _draft(PlanEdit("maestro/config.py", "Config.loop_evolve_every", mode="create"))
    assert _codes(check_targets(draft, _tree())) == [
        "[invalid:V4:create-collision:Config.loop_evolve_every@maestro/config.py]",
    ]


@pytest.mark.parametrize(
    ("owner", "expected"),
    [
        ("", []),
        ("   ", []),
        ("NONE", []),
        (" maestro/memory.py::Memory ", []),
        ("target_fn", ["[invalid:V4:owner:target_fn]"]),
    ],
)
def test_v4_owner_blank_and_stripped(
    files: dict[str, str], owner: str, expected: list[str],
) -> None:
    assert _codes(check_targets(_draft(owner=owner), _tree())) == expected


def test_v5_required_paths_normalised(files: dict[str, str]) -> None:
    four = [PlanEdit(f"maestro/m{i}.py") for i in range(4)]
    required = frozenset({"./maestro/m0.py"})
    assert check_shape(_draft(*four), _tree(), required_paths=required) == ()


def test_v5_toml_and_config_count_as_code(files: dict[str, str]) -> None:
    edits = (
        PlanEdit("maestro.toml"), PlanEdit("maestro/config.py"),
        PlanEdit("maestro/memory.py"), PlanEdit("maestro/evolution.py"),
    )
    assert _codes(check_shape(_draft(*edits), _tree())) == ["[invalid:V5:files:4]"]


def test_v6_verify_ref_non_test_ghost(files: dict[str, str]) -> None:
    draft = _draft(criteria=(Criterion("c", "maestro/mod.py::ghost"),))
    assert _codes(check_criteria(draft, _tree(frozenset(FILES)))) == [
        "[invalid:V6:verify-ref:maestro/mod.py::ghost]",
    ]


def test_record_invalid_history_via_loader(mem_fs: dict[str, str]) -> None:
    mem = Memory(MEM_DIR)
    ledger = JsonlGateActivationLedger(MEM_DIR)
    verdict = ValidityVerdict((Defect("V4", "path-missing", "maestro/x.py"),))
    record_invalid(mem, ledger, _plan(), verdict)
    rows = load_plan_status_history(MEM_DIR / "plan_status_history.jsonl")
    obsolete = [r for r in rows if r.to_status == "obsolete"]
    assert len(obsolete) == 1
    assert obsolete[0].plan_id == "p1"
    assert obsolete[0].reason == "[invalid:V4:path-missing:maestro/x.py]"
    assert obsolete[0].refused_at_submission is True
    assert obsolete[0].from_status == "pending_review"


@pytest.mark.parametrize(
    "change",
    ["Creates x.py", "Adding x.py", "Added x.py", "Introduce x.py", "new x.py"],
)
def test_legacy_create_word_inflections(change: str) -> None:
    draft = PlanDraft(
        plan_id="p", title="t", category="capability", rationale="r",
        proposed_changes=(change,), files_affected=("maestro/x.py",),
        acceptance_criteria=("a",), created_at="2026-10-02",
        source_task_id=None, parent_plan_id=None,
    )
    assert legacy_draft(draft).edits[0].mode == "create"


def _legacy(change: str) -> PlanDraft:
    return PlanDraft(
        plan_id="p", title="t", category="capability", rationale="r",
        proposed_changes=(change,), files_affected=("maestro/ghost.py",),
        acceptance_criteria=("a",), created_at="2026-10-02",
        source_task_id=None, parent_plan_id=None,
    )


@pytest.mark.parametrize(
    "change",
    ["Address the crash in ghost.py", "Additional guard in ghost.py",
     "Addresses ghost.py", "Recreational ghost.py"],
)
def test_legacy_create_word_not_overmatched(change: str) -> None:
    assert legacy_draft(_legacy(change)).edits[0].mode == "modify"


@pytest.mark.parametrize(
    "title",
    ["No planner call on the hot path", "No planning overhead", "Declined toggles"],
)
def test_v6_decline_prefix_word_bounded(files: dict[str, str], title: str) -> None:
    assert check_criteria(_draft(title=title), _tree()) == ()


@pytest.mark.parametrize("title", ["abstain: nothing", "DECLINE TO act", "no plan here"])
def test_v6_decline_prefix_case_insensitive(files: dict[str, str], title: str) -> None:
    assert _codes(check_criteria(_draft(title=title), _tree())) == [
        "[invalid:V6:placeholder:title]",
    ]


@pytest.mark.parametrize(
    ("ref", "expected"),
    [
        ("python3.14 -m pytest -q tests/test_x.py", []),
        ("pytest -q -x tests/test_x.py::test_a", []),
        ("pytest -q", ["[invalid:V6:verify-ref:pytest -q]"]),
    ],
)
def test_v6_verify_ref_skips_options(
    files: dict[str, str], ref: str, expected: list[str],
) -> None:
    draft = _draft(criteria=(Criterion("c", ref),))
    assert _codes(check_criteria(draft, _tree())) == expected


def test_v4_tracked_but_unreadable_is_uncheckable(files: dict[str, str]) -> None:
    tracked = frozenset(FILES) | {"maestro/gone.py"}
    draft = _draft(PlanEdit("maestro/gone.py", "anything"))
    assert check_targets(draft, _tree(tracked)) == ()


@pytest.mark.parametrize(
    ("symbol", "expected"),
    [
        ("Memory.submit_for_review",
         ["[invalid:V4:symbol:Memory.submit_for_review@maestro/memory.py]"]),
        ("Memory.refine_plan", []),
        ("Memory.LIMIT", []),
        ("CONST.later", []),
    ],
)
def test_v4_modify_class_member_owner(
    files: dict[str, str], symbol: str, expected: list[str],
) -> None:
    draft = _draft(PlanEdit("maestro/memory.py", symbol))
    assert _codes(check_targets(draft, _tree())) == expected


def test_v4_owner_wrong_class_member(files: dict[str, str]) -> None:
    owner = "maestro/memory.py::Memory.submit_for_review"
    assert _codes(check_targets(_draft(owner=owner), _tree())) == [f"[invalid:V4:owner:{owner}]"]


# ── V5 flag index reads the pinned tree's registry (plan-eval replay) ─────────


def _replay_draft(**overrides: object) -> PlanDraft:
    fields: dict[str, object] = dict(
        plan_id="p", title="Real title", category="capability", rationale="r",
        proposed_changes=("change maestro/memory.py",), files_affected=("maestro/config.py",),
        acceptance_criteria=("it works",), created_at="2026-10-02",
        source_task_id=None, parent_plan_id=None,
    )
    fields.update(overrides)
    return PlanDraft(**fields)  # type: ignore[arg-type]


def test_replay_flag_index_pinned_tree(mem_fs: dict[str, str]) -> None:
    """V5 flag detection under replay reads the pinned tree's flag_lifecycle.py
    registry, not the current-tree MANIFESTED_FLAGS."""
    from maestro.planning.plan_replay import ReplayContext

    pinned_root = Path("/pinned/tree")
    pinned_flag = "pinned_only_flag_enabled"
    current_flag = next(iter(sorted(MANIFESTED_FLAGS)))
    assert pinned_flag not in MANIFESTED_FLAGS

    lifecycle_src = (
        "EXPERIMENTAL_FLAGS: tuple[object, ...] = (\n"
        f'    ExperimentalFlag(flag="{pinned_flag}", review_by="2027-01-01"),\n'
        ")\n"
    )
    mem_fs[str(pinned_root / "maestro/flag_lifecycle.py")] = lifecycle_src
    mem_fs[str(pinned_root / "maestro/config.py")] = "class Config:\n    x: int = 1\n"
    tree = TreeView(
        pinned_root, frozenset({"maestro/flag_lifecycle.py", "maestro/config.py"}),
    )
    ctx = ReplayContext(
        cutoff="c", tree=tree, prior_plans=(), prior_status={}, prior_rejections=(),
    )

    # Criterion 1: the helper re-derives the manifested set from the pinned tree.
    pinned_set = pv._pinned_manifested_flags(pv._TreeReader(VirtualTree(tree)))
    assert pinned_flag in pinned_set
    assert current_flag not in pinned_set
    pinned_index = pv._flag_form_index(pinned_set)
    assert pinned_flag in pinned_index.values()
    assert current_flag not in pinned_index.values()

    # Criterion 3: a flag in the pinned registry but absent from MANIFESTED_FLAGS
    # still refuses under replay.
    draft_pinned = _replay_draft(
        title=f"flip {pinned_flag}", proposed_changes=(f"set [loop] {pinned_flag} on",),
    )
    assert pv.v5_shape(draft_pinned, ctx) == "refuse"
    assert pv.v4_v6(draft_pinned, ctx) == "refuse"

    # Criterion 4: a flag present only in the current registry does not refuse.
    draft_current = _replay_draft(
        title=f"flip {current_flag}", proposed_changes=(f"set [loop] {current_flag} on",),
    )
    assert pv.v5_shape(draft_current, ctx) == "keep"
    assert pv.v4_v6(draft_current, ctx) == "keep"


def _pinned_reader(mem_fs: dict[str, str], lifecycle_src: str) -> pv._TreeReader:
    """A `_TreeReader` over a pinned tree whose flag_lifecycle.py is *lifecycle_src*."""
    pinned_root = Path("/pinned/branches")
    mem_fs[str(pinned_root / "maestro/flag_lifecycle.py")] = lifecycle_src
    tree = TreeView(pinned_root, frozenset({"maestro/flag_lifecycle.py"}))
    return pv._TreeReader(VirtualTree(tree))


def test_pinned_manifested_flags_missing_file() -> None:
    """A pinned tree whose flag_lifecycle.py is untracked falls back to MANIFESTED_FLAGS."""
    tree = TreeView(Path("/pinned/empty"), frozenset({"maestro/config.py"}))
    reader = pv._TreeReader(VirtualTree(tree))
    assert pv._pinned_manifested_flags(reader) == MANIFESTED_FLAGS


def test_pinned_manifested_flags_unparseable(mem_fs: dict[str, str]) -> None:
    """An unparseable pinned flag_lifecycle.py falls back to MANIFESTED_FLAGS (457-458)."""
    reader = _pinned_reader(mem_fs, "EXPERIMENTAL_FLAGS = (  # missing close\n")
    assert pv._pinned_manifested_flags(reader) == MANIFESTED_FLAGS


def test_pinned_manifested_flags_branch_coverage(mem_fs: dict[str, str]) -> None:
    """Plain `=` registries are read (462-463); non-assign statements (468),
    non-registry / non-tuple assignments (470), and non-Call tuple elements (473)
    are skipped, while real flag calls are still harvested."""
    lifecycle_src = (
        "import os\n"  # a non-assign statement -> else: continue (468)
        "def helper():\n"
        "    return os\n"  # another non-assign statement
        "UNRELATED = (ExperimentalFlag(flag='ignored_unrelated'),)\n"  # not a registry name (470)
        "CUTOVER_FLAGS = make_flags()\n"  # registry name but value not a tuple (470)
        "EXPERIMENTAL_FLAGS = (\n"  # plain Assign branch (461-463)
        "    SOME_ALIAS,\n"  # tuple element not a Call -> continue (473)
        "    ExperimentalFlag(flag='plain_assign_flag', review_by='2027-01-01'),\n"
        ")\n"
    )
    pinned_set = pv._pinned_manifested_flags(_pinned_reader(mem_fs, lifecycle_src))
    assert "plain_assign_flag" in pinned_set
    assert "ignored_unrelated" not in pinned_set


def test_flag_form_index_defaults_to_manifested_flags() -> None:
    """Criterion 1 & 5: the default index is the current MANIFESTED_FLAGS registries;
    injected indices override check_shape / _legacy_flag_edits (criterion 2)."""
    current_flag = next(iter(sorted(MANIFESTED_FLAGS)))
    assert pv._flag_form_index() == pv._flag_form_index(MANIFESTED_FLAGS)
    assert current_flag in pv._flag_form_index().values()

    # Criterion 5: live mint (no injected index) detects the current flag.
    draft = ValidityDraft(
        title=f"flip {current_flag}",
        edits=(PlanEdit("maestro/config.py", current_flag),),
        existing_owner=None, criteria=(Criterion("it works"),),
    )
    live = check_shape(draft, _tree(frozenset({"maestro/config.py"})))
    assert any(d.code == "flag" and d.subject == current_flag for d in live)

    # Criterion 2: an injected index that omits the flag suppresses the defect.
    injected = check_shape(
        draft, _tree(frozenset({"maestro/config.py"})), flag_index={},
    )
    assert not any(d.code == "flag" for d in injected)

    # Criterion 2: _legacy_flag_edits honours an injected index.
    pinned_flag = "pinned_only_flag_enabled"
    d = _replay_draft(
        title=f"flip {pinned_flag}", proposed_changes=(f"set {pinned_flag} on",),
    )
    assert pv._legacy_flag_edits(d) == ()
    assert pv._legacy_flag_edits(d, {pinned_flag: pinned_flag}) == (
        PlanEdit("maestro/config.py", pinned_flag),
    )


def test_mint_scope_check_credits_root_toml_config() -> None:
    ok, reason = _mint_scope_check(
        [
            "modify maestro/config.py::Config",
            "modify maestro.toml::[loop] foo_enabled",
            "create tests/test_config.py::test_foo",
        ],
        ["maestro/config.py", "maestro.toml", "tests/test_config.py"],
    )
    assert ok is True
    assert reason == ""


def test_v6_symbolless_modify_does_not_declare_new_test(mem_fs: dict[str, str]) -> None:
    """Plan cc1268cff4bb: a new test declared only by a symbol-less ``modify`` of
    its file stays refused, now as ``verify-ref-undeclared``; a ``create`` edit
    naming the test (or its file) declares it."""
    path = "tests/test_workflow_engine.py"
    mem_fs[str(ROOT / path)] = "def test_existing():\n    pass\n"
    tree = _tree(frozenset({*FILES, path}))
    ref = f"{path}::test_fan_out_stamps_node_input_tainted"
    criteria = (Criterion("taint is stamped", ref),)
    modify = _draft(PlanEdit(path), criteria=criteria)
    assert _codes(check_criteria(modify, tree)) == [f"[invalid:V6:verify-ref-undeclared:{ref}]"]
    named = _draft(
        PlanEdit(path), PlanEdit(path, "test_fan_out_stamps_node_input_tainted", "create"),
        criteria=criteria,
    )
    assert check_criteria(named, tree) == ()
    # A create of a *different* test in the same file declares no such test.
    other = _draft(PlanEdit(path, "test_something_else", "create"), criteria=criteria)
    assert _codes(check_criteria(other, tree)) == [f"[invalid:V6:verify-ref-undeclared:{ref}]"]
    # An untracked file, a path-only ref and a non-test ref keep the plain code.
    ghost = _draft(PlanEdit("tests/test_ghost.py"), criteria=(Criterion("c", "tests/test_ghost.py::test_a"),))
    assert _codes(check_criteria(ghost, tree)) == ["[invalid:V6:verify-ref:tests/test_ghost.py::test_a]"]
    bogus = _draft(PlanEdit(path), criteria=(Criterion("c", "not a ref"),))
    assert _codes(check_criteria(bogus, tree)) == ["[invalid:V6:verify-ref:not a ref]"]
    unedited = _draft(criteria=criteria)
    assert _codes(check_criteria(unedited, tree)) == [f"[invalid:V6:verify-ref:{ref}]"]
