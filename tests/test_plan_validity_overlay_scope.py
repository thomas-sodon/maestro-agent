"""V5 overlay check resolves a bare ``maestro.toml`` key to its own section only."""

from __future__ import annotations

from pathlib import Path

import pytest

from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import Criterion, ValidityDraft, VirtualTree, check_shape
from maestro.tree_retrieval import TreeView

ROOT = Path("/fake/overlay-tree")


def _shape(*edits: PlanEdit) -> list[str]:
    paths = frozenset({"maestro.toml", "maestro.production.toml"})
    draft = ValidityDraft(
        "Real title", edits, None, (Criterion("ok", "tests/test_x.py::test_a"),), (),
    )
    return [d.reason for d in check_shape(draft, VirtualTree(TreeView(ROOT, paths), ()))]


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> dict[str, str]:
    return mem_fs


def _write(mem_fs: dict[str, str], defaults: str, overlay: str) -> None:
    mem_fs[str(ROOT / "maestro.toml")] = defaults
    mem_fs[str(ROOT / "maestro.production.toml")] = overlay


def test_bare_key_in_other_section_is_not_an_overlay_hit(tree: dict[str, str]) -> None:
    _write(tree, "[a]\nother = 1\n[b]\nk = 1\n", "[a]\nk = 0\n")
    assert _shape(PlanEdit("maestro.toml", "k")) == []


def test_bare_key_unique_in_defaults_still_hits(tree: dict[str, str]) -> None:
    _write(tree, "[a]\nk = 1\n", "[a]\nk = 0\n")
    assert _shape(PlanEdit("maestro.toml", "k")) == ["[invalid:V5:overlay:a.k]"]


def test_ambiguous_bare_key_is_unscored(tree: dict[str, str]) -> None:
    _write(tree, "[a]\nk = 1\n[b]\nk = 1\n", "[a]\nk = 0\n")
    assert _shape(PlanEdit("maestro.toml", "k")) == []


def test_ambiguous_bare_overlay_edit_clears_nothing(tree: dict[str, str]) -> None:
    _write(tree, "[a]\nk = 1\n", "[a]\nk = 0\n[b]\nk = 0\n")
    edits = (PlanEdit("maestro.toml", "[a] k"), PlanEdit("maestro.production.toml", "k"))
    assert _shape(*edits) == ["[invalid:V5:overlay:a.k]"]


def test_missing_defaults_leaves_bare_key_unscored(tree: dict[str, str]) -> None:
    tree[str(ROOT / "maestro.production.toml")] = "[a]\nk = 0\n"
    assert _shape(PlanEdit("maestro.toml", "k")) == []
