"""Tests for the V4-V6 ``plan-eval`` replay adapters (proposal 163)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from maestro.cli import main
from maestro.planning.plan_corpus import PlanDraft
from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_replay import TREE_VALIDATORS, VALIDATORS, ReplayContext
from maestro.planning.plan_validity import (
    _legacy_flag_edits,
    legacy_draft,
    v4_targets,
    v4_v6,
    v5_shape,
    v6_criteria,
)
from maestro.tree_retrieval import TreeView

ROOT = Path("/fake/tree")
FLAG = "refutable_standdown_enabled"


def _draft(**overrides: object) -> PlanDraft:
    fields: dict[str, object] = dict(
        plan_id="p", title="Real title", category="capability", rationale="r",
        proposed_changes=("change maestro/memory.py",), files_affected=("maestro/memory.py",),
        acceptance_criteria=("it works",), created_at="2026-10-02",
        source_task_id=None, parent_plan_id=None,
    )
    fields.update(overrides)
    return PlanDraft(**fields)  # type: ignore[arg-type]


def _ctx(tree: TreeView | None) -> ReplayContext:
    return ReplayContext(
        cutoff="c", tree=tree, prior_plans=(), prior_status={}, prior_rejections=(),
    )


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> TreeView:
    mem_fs[str(ROOT / "maestro/memory.py")] = "def f():\n    pass\n"
    mem_fs[str(ROOT / "maestro/config.py")] = "class Config:\n    x: int = 1\n"
    mem_fs[str(ROOT / "maestro.toml")] = "[loop]\nx = 1\n"
    return TreeView(
        ROOT, frozenset({"maestro/memory.py", "maestro/config.py", "maestro.toml"}),
    )


def test_legacy_projection() -> None:
    draft = _draft(
        files_affected=("./maestro/new_mod.py", "maestro/other.py", "maestro/memory.py"),
        proposed_changes=("Add new_mod.py with a helper", "tweak other.py"),
    )
    projected = legacy_draft(draft, frozenset({"maestro/memory.py"}))
    assert projected.edits == (
        PlanEdit("maestro/new_mod.py", "", "create"),
        PlanEdit("maestro/other.py", "", "modify"),
        PlanEdit("maestro/memory.py", "", "modify"),
    )
    assert projected.existing_owner is None
    assert [c.verify_ref for c in projected.criteria] == [None]
    assert projected.proposed_changes == draft.proposed_changes
    tracked = legacy_draft(
        _draft(files_affected=("maestro/memory.py",), proposed_changes=("add memory.py",)),
        frozenset({"maestro/memory.py"}),
    )
    assert tracked.edits[0].mode == "modify"
    bounded = legacy_draft(_draft(files_affected=("maestro/a.py",), proposed_changes=("add data.py",)))
    assert bounded.edits[0].mode == "modify"
    assert legacy_draft(_draft(files_affected=("maestro/a.py",), proposed_changes=("add a.py",))).edits[0].mode == "create"


def test_legacy_flag_edits() -> None:
    assert _legacy_flag_edits(_draft(title=f"flip {FLAG}")) == ()
    on_surface = _draft(
        title=f"flip {FLAG}", files_affected=("maestro/config.py",),
        proposed_changes=(f"set [loop] {FLAG} and {FLAG} again",),
    )
    assert _legacy_flag_edits(on_surface) == (PlanEdit("maestro/config.py", FLAG),)
    plain = _draft(files_affected=("maestro/config.py",), proposed_changes=("tidy",))
    assert _legacy_flag_edits(plain) == ()


def test_flag_edits_reach_v5_only(tree: TreeView) -> None:
    draft = _draft(
        title=f"flip {FLAG}", files_affected=("maestro/config.py",),
        proposed_changes=("change config",),
    )
    assert v5_shape(draft, _ctx(tree)) == "refuse"
    assert v4_targets(draft, _ctx(tree)) == "keep"
    assert v6_criteria(draft, _ctx(tree)) == "keep"
    assert v4_v6(draft, _ctx(tree)) == "refuse"


@pytest.mark.parametrize(
    ("draft", "expected"),
    [
        (_draft(), {"v4-targets": "keep", "v5-shape": "keep", "v6-criteria": "keep", "v4-v6": "keep"}),
        (_draft(files_affected=("maestro/gone.py",)),
         {"v4-targets": "refuse", "v5-shape": "keep", "v6-criteria": "keep", "v4-v6": "refuse"}),
        (_draft(files_affected=tuple(f"maestro/m{i}.py" for i in range(4)),
                proposed_changes=("create m0.py m1.py m2.py m3.py",)),
         {"v4-targets": "keep", "v5-shape": "refuse", "v6-criteria": "keep", "v4-v6": "refuse"}),
        (_draft(title="TBD"),
         {"v4-targets": "keep", "v5-shape": "keep", "v6-criteria": "refuse", "v4-v6": "refuse"}),
        (_draft(title="placeholder", acceptance_criteria=()),
         {"v6-criteria": "refuse", "v4-v6": "refuse"}),
        (_draft(files_affected=("maestro.toml",), proposed_changes=(f"flip {FLAG} on",)),
         {"v5-shape": "refuse"}),
    ],
)
def test_adapters(tree: TreeView, draft: PlanDraft, expected: dict[str, str]) -> None:
    got = {name: VALIDATORS[name](draft, _ctx(tree)) for name in expected}
    assert got == expected


def test_tree_adapters_keep_without_tree() -> None:
    draft = _draft(files_affected=("maestro/gone.py",))
    for adapter in (v4_targets, v5_shape, v4_v6):
        assert adapter(draft, _ctx(None)) == "keep"
    assert v6_criteria(_draft(title="TBD"), _ctx(None)) == "refuse"


def test_registry() -> None:
    assert {"v4-targets", "v5-shape", "v6-criteria", "v4-v6"} <= set(VALIDATORS)
    assert {"v4-targets", "v5-shape", "v4-v6"} <= TREE_VALIDATORS
    assert "v6-criteria" not in TREE_VALIDATORS


def test_cli_accepts_validator(mem_fs: dict[str, str]) -> None:
    argv = ["maestro", "plan-eval", "--split", "heldout", "--validator", "v4-v6"]
    with patch("sys.argv", argv), patch("maestro.cli.cmd_plan_eval") as cmd:
        main()
    assert cmd.call_args.args[0].validator == "v4-v6"
