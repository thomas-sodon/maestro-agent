"""Transitive import purity of ``maestro/workflows`` and ``maestro/planning``.

Enforces ``WORKFLOW_IMPORT_PURITY`` (proposal 161 step 2): nothing under the
roots binds ``sdk.query`` or reaches ``executor`` / ``tool_gating``, even
through eager imports. Source reads in the live check are real-tree reads of
checked-in code (no writes); the seeded checks run on in-memory sources.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from tests.structural_guards import (
    WORKFLOW_IMPORT_PURITY,
    TransitiveImportPurity,
    stale_baseline_entries,
    transitive_import_violations,
)

_REPO = Path(__file__).resolve().parent.parent


def _live_read(path: str) -> str | None:
    target = _REPO / path
    return target.read_text(encoding="utf-8") if target.is_file() else None


def _live_list(root: str) -> list[str]:
    return sorted(p.relative_to(_REPO).as_posix() for p in (_REPO / root).rglob("*.py"))


def test_live_tree_has_no_violations() -> None:
    assert transitive_import_violations(WORKFLOW_IMPORT_PURITY, _live_read, _live_list) == []


def test_live_baseline_has_no_stale_entries() -> None:
    assert stale_baseline_entries(WORKFLOW_IMPORT_PURITY, _live_read, _live_list) == []


_SPEC = TransitiveImportPurity(
    roots=("maestro/workflows",),
    forbidden_modules=("maestro.executor", "maestro.tool_gating"),
    forbidden_bindings=(("maestro.sdk", "query"),),
    baseline=frozenset(),
)


def _seeded(files: Mapping[str, str]) -> tuple[
    Callable[[str], str | None], Callable[[str], Sequence[str]],
]:
    def read(path: str) -> str | None:
        return files.get(path)

    def listing(root: str) -> Sequence[str]:
        return sorted(p for p in files if p.startswith(root + "/"))

    return read, listing


def _violations(files: Mapping[str, str], spec: TransitiveImportPurity = _SPEC) -> list[str]:
    read, listing = _seeded(files)
    return transitive_import_violations(spec, read, listing)


_BASE = {
    "maestro/__init__.py": "",
    "maestro/sdk.py": "def query(): ...\n",
    "maestro/workflows/__init__.py": "",
}


def test_clean_seed_has_no_violations() -> None:
    files = {**_BASE, "maestro/workflows/x.py": "from maestro.sdk import QueryResult\n"}
    assert _violations(files) == []


@pytest.mark.parametrize(
    ("source", "fragment"),
    [
        ("from maestro.sdk import query\n", "binds maestro.sdk.query"),
        ("import maestro.sdk as s\n\ndef f():\n    s.query()\n", "uses maestro.sdk.query"),
        ("import maestro.sdk\n\ndef f():\n    maestro.sdk.query()\n", "uses maestro.sdk.query"),
        ("from maestro import sdk\n\ndef f():\n    sdk.query()\n", "uses maestro.sdk.query"),
        ("def f():\n    import maestro.executor\n", "imports maestro.executor"),
        ("from maestro import tool_gating\n", "imports maestro.tool_gating"),
        ("from maestro.tool_gating import gate\n", "imports maestro.tool_gating"),
        (
            "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from maestro.sdk import query\n",
            "binds maestro.sdk.query",
        ),
    ],
)
def test_own_file_violations_fire(source: str, fragment: str) -> None:
    files = {**_BASE, "maestro/workflows/x.py": source}
    found = _violations(files)
    assert any(fragment in v for v in found), found


def test_relative_import_resolves() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "from ..sdk import query\n",
    }
    assert any("binds maestro.sdk.query" in v for v in _violations(files))


def test_transitive_forbidden_module_reports_chain() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "import maestro.helper\n",
        "maestro/helper.py": "from maestro.tool_gating import gate\n",
        "maestro/tool_gating.py": "gate = 1\n",
    }
    found = _violations(files)
    assert found == [
        "maestro/workflows: reaches maestro.tool_gating: "
        "maestro.tool_gating <- maestro.helper <- maestro.workflows.x",
    ]


@pytest.mark.parametrize(
    "wrapper",
    [
        "try:\n    {imp}\nexcept ImportError:\n    pass\n",
        "import sys\nif sys.version_info > (3,):\n    {imp}\nelse:\n    pass\n",
    ],
)
def test_transitive_through_try_and_if(wrapper: str) -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "from maestro import helper\n",
        "maestro/helper.py": wrapper.format(imp="import maestro.executor"),
        "maestro/executor.py": "",
    }
    assert any("reaches maestro.executor" in v for v in _violations(files))


def test_transitive_query_binder_outside_baseline_fires() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "from maestro.helper import thing\n",
        "maestro/helper.py": "from maestro.sdk import query\nthing = 1\n",
    }
    found = _violations(files)
    assert found == [
        "maestro/workflows: reaches a forbidden binding in maestro.helper: "
        "maestro.helper <- maestro.workflows.x",
    ]


def test_baselined_binder_passes_and_is_not_stale() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "from maestro.helper import thing\n",
        "maestro/helper.py": "from maestro.sdk import query\nthing = 1\n",
    }
    spec = TransitiveImportPurity(
        _SPEC.roots, _SPEC.forbidden_modules, _SPEC.forbidden_bindings,
        frozenset({("maestro/workflows", "maestro.helper")}),
    )
    read, listing = _seeded(files)
    assert transitive_import_violations(spec, read, listing) == []
    assert stale_baseline_entries(spec, read, listing) == []


def test_type_checking_only_closure_import_does_not_fire() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "import maestro.helper\n",
        "maestro/helper.py": (
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n    import maestro.executor\n"
            "import typing\nif typing.TYPE_CHECKING:\n    import maestro.tool_gating\n"
        ),
        "maestro/executor.py": "",
        "maestro/tool_gating.py": "",
    }
    assert _violations(files) == []


def test_function_level_closure_import_does_not_fire() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "import maestro.helper\n",
        "maestro/helper.py": "def f():\n    import maestro.executor\n",
        "maestro/executor.py": "",
    }
    assert _violations(files) == []


def test_package_submodule_import_is_followed() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "from maestro.pkg import mod\n",
        "maestro/pkg/__init__.py": "from . import other\n",
        "maestro/pkg/mod.py": "",
        "maestro/pkg/other.py": "import maestro.executor\n",
        "maestro/executor.py": "",
    }
    assert any("reaches maestro.executor" in v for v in _violations(files))


def test_stale_baseline_entry_reported() -> None:
    files = {**_BASE, "maestro/workflows/x.py": ""}
    spec = TransitiveImportPurity(
        _SPEC.roots, _SPEC.forbidden_modules, _SPEC.forbidden_bindings,
        frozenset({("maestro/workflows", "maestro.gone")}),
    )
    read, listing = _seeded(files)
    assert stale_baseline_entries(spec, read, listing) == [
        ("maestro/workflows", "maestro.gone"),
    ]


def test_unreadable_listed_file_skipped() -> None:
    def read(path: str) -> str | None:
        return None

    assert transitive_import_violations(_SPEC, read, lambda root: ["maestro/workflows/x.py"]) == []
