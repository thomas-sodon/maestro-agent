"""Coverage test for the ``RETIRED_GUARDS`` registry (proposal 159, Lane rules).

Every retired structural guard must be absent from the active guard set and
must name the proposal that retired it, the incident it encoded, and at least
one existing test (or ``L-`` live-scenario row) that now covers that incident.
Deletion lanes extend the registry; this module is the check they extend under.
Read-only over the repository tree; no ``mem_fs``, network, subprocess or sleep.
"""

from __future__ import annotations

import ast
import dataclasses
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from tests.structural_guards import CHOKEPOINT_GUARDS, RETIRED_GUARDS, RetiredGuard

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PROPOSALS_DIR = _REPO_ROOT / "docs" / "proposals"
_PROPOSAL_NUMBER = re.compile(r"^\d{3}$")
_LIVE_ROW = re.compile(r"^L-[A-Z][A-Za-z0-9]*(?:\([a-z]\))?$")


def _proposal_exists(number: str, proposals_dir: Path) -> bool:
    """True when ``docs/proposals/**/<number>-*.md`` names exactly one doc."""
    return len(list(proposals_dir.rglob(f"{number}-*.md"))) == 1


def _coverage_problem(ref: str, repo_root: Path) -> str | None:
    """Return why one ``covered_by`` reference is invalid, or ``None``."""
    if ref.startswith("L-"):
        return None if _LIVE_ROW.match(ref) else f"malformed live row {ref!r}"
    path, _, test_name = ref.partition("::")
    if not path.startswith("tests/") or not path.endswith(".py"):
        return f"covering reference {ref!r} is not a tests/*.py path"
    if not (repo_root / path).is_file():
        return f"covering test {path!r} does not exist"
    if test_name and not _test_defined(repo_root / path, test_name):
        return f"covering test function {test_name!r} not found in {path!r}"
    return None


def _test_defined(module: Path, test_name: str) -> bool:
    """True when ``test_name`` (``func`` or ``Class::method``) is defined at top level."""
    body: list[ast.stmt] = ast.parse(module.read_text(encoding="utf-8")).body
    *classes, func = test_name.split("::")
    for cls_name in classes:
        cls = next((n for n in body if isinstance(n, ast.ClassDef) and n.name == cls_name), None)
        if cls is None:
            return False
        body = cls.body
    return any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == func for n in body)


def retired_guard_problems(
    entries: Iterable[RetiredGuard],
    active_names: frozenset[str],
    *,
    repo_root: Path = _REPO_ROOT,
    proposals_dir: Path = _PROPOSALS_DIR,
) -> list[str]:
    """Return one message per malformed or still-active registry entry."""
    problems: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        if not entry.name:
            problems.append("entry with an empty name")
        if entry.name in seen:
            problems.append(f"{entry.name}: duplicate registry row")
        seen.add(entry.name)
        if entry.name in active_names:
            problems.append(f"{entry.name}: still an active guard")
        if not _PROPOSAL_NUMBER.match(entry.proposal):
            problems.append(f"{entry.name}: proposal {entry.proposal!r} is not NNN")
        elif not _proposal_exists(entry.proposal, proposals_dir):
            problems.append(f"{entry.name}: proposal {entry.proposal} has no doc")
        if not entry.incident.strip():
            problems.append(f"{entry.name}: empty incident")
        if not entry.covered_by:
            problems.append(f"{entry.name}: no covering test")
        for ref in entry.covered_by:
            problem = _coverage_problem(ref, repo_root)
            if problem:
                problems.append(f"{entry.name}: {problem}")
    return problems


_ACTIVE = frozenset(guard.name for guard in CHOKEPOINT_GUARDS)
_THIS_TEST = "tests/test_retired_guard_coverage.py"


_BASE = RetiredGuard(
    name="seeded_retired_guard",
    proposal="159",
    incident="#0000 seeded incident",
    covered_by=(f"{_THIS_TEST}::test_registry_entries_are_well_formed", "L-B3w(a)"),
)


def _valid(**overrides: Any) -> RetiredGuard:
    return dataclasses.replace(_BASE, **overrides)


def test_active_guard_set_is_non_empty() -> None:
    """Non-vacuity: the absence check below compares against real guards."""
    assert len(_ACTIVE) >= 10


def test_registry_entries_are_well_formed() -> None:
    """Every ``RETIRED_GUARDS`` row is absent from the active set and covered."""
    assert retired_guard_problems(RETIRED_GUARDS, _ACTIVE) == []


def test_valid_seeded_entry_passes() -> None:
    assert retired_guard_problems([_valid()], _ACTIVE) == []


def test_detector_fires_on_still_active_guard() -> None:
    active_name = sorted(_ACTIVE)[0]
    problems = retired_guard_problems([_valid(name=active_name)], _ACTIVE)
    assert problems == [f"{active_name}: still an active guard"]


def test_detector_fires_on_duplicate_and_empty_name() -> None:
    problems = retired_guard_problems([_valid(), _valid(), _valid(name="")], _ACTIVE)
    assert problems == ["seeded_retired_guard: duplicate registry row", "entry with an empty name"]


def test_detector_fires_on_bad_proposal() -> None:
    assert retired_guard_problems([_valid(proposal="15")], _ACTIVE) == [
        "seeded_retired_guard: proposal '15' is not NNN"
    ]
    assert retired_guard_problems([_valid(proposal="999")], _ACTIVE) == [
        "seeded_retired_guard: proposal 999 has no doc"
    ]


def test_detector_fires_on_missing_incident_and_coverage() -> None:
    problems = retired_guard_problems([_valid(incident=" ", covered_by=())], _ACTIVE)
    assert problems == [
        "seeded_retired_guard: empty incident",
        "seeded_retired_guard: no covering test",
    ]


def test_detector_fires_on_bad_covering_references() -> None:
    problems = retired_guard_problems(
        [_valid(covered_by=("tests/no_such_test_module.py", "maestro/agent.py", "L-bad"))],
        _ACTIVE,
    )
    assert problems == [
        "seeded_retired_guard: covering test 'tests/no_such_test_module.py' does not exist",
        "seeded_retired_guard: covering reference 'maestro/agent.py' is not a tests/*.py path",
        "seeded_retired_guard: malformed live row 'L-bad'",
    ]


class _Holder:
    def test_scoped(self) -> None:
        """Seed target for ``Class::method`` coverage references."""


def test_detector_fires_on_missing_covering_function() -> None:
    problems = retired_guard_problems(
        [
            _valid(covered_by=(f"{_THIS_TEST}::test_no_such_function",)),
            _valid(name="b", covered_by=(f"{_THIS_TEST}::_Missing::test_scoped",)),
        ],
        _ACTIVE,
    )
    assert problems == [
        f"seeded_retired_guard: covering test function 'test_no_such_function' not found in '{_THIS_TEST}'",
        f"b: covering test function '_Missing::test_scoped' not found in '{_THIS_TEST}'",
    ]


def test_class_scoped_covering_function_passes() -> None:
    assert retired_guard_problems([_valid(covered_by=(f"{_THIS_TEST}::_Holder::test_scoped",))], _ACTIVE) == []
