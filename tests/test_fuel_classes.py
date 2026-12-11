"""The pure four-class fuel rule (proposal 162 step 1)."""

from __future__ import annotations

import ast
import dataclasses
import itertools
from pathlib import Path
from typing import get_args

import pytest

from maestro.fuel_class import FuelClass, FuelEvidence, fuel_class_of

REPO = Path(__file__).resolve().parents[1]

# Explicit table keyed by (red_gate, operator_labelled, operator_opened, observation_due).
_EXPECTED: dict[tuple[bool, bool, bool, bool], int] = {
    (True, True, True, True): 1, (True, True, True, False): 1,
    (True, True, False, True): 1, (True, True, False, False): 1,
    (True, False, True, True): 1, (True, False, True, False): 1,
    (True, False, False, True): 1, (True, False, False, False): 1,
    (False, True, True, True): 2, (False, True, True, False): 2,
    (False, True, False, True): 2, (False, True, False, False): 2,
    (False, False, True, True): 2, (False, False, True, False): 2,
    (False, False, False, True): 3, (False, False, False, False): 4,
}


def test_classes_are_one_to_four() -> None:
    assert get_args(FuelClass) == (1, 2, 3, 4)


def test_evidence_is_frozen() -> None:
    evidence = FuelEvidence(red_gate=False, operator_labelled=False, operator_opened=False)
    assert evidence.observation_due is False
    with pytest.raises(dataclasses.FrozenInstanceError):
        evidence.red_gate = True  # type: ignore[misc]


@pytest.mark.parametrize("combo", list(itertools.product([True, False], repeat=4)))
def test_every_combination(combo: tuple[bool, bool, bool, bool]) -> None:
    red, labelled, opened, due = combo
    evidence = FuelEvidence(red, labelled, opened, due)
    assert fuel_class_of(evidence) == _EXPECTED[combo]


def test_named_classes() -> None:
    assert fuel_class_of(FuelEvidence(
        red_gate=True, operator_labelled=True, operator_opened=False, observation_due=True,
    )) == 1
    assert fuel_class_of(FuelEvidence(
        red_gate=False, operator_labelled=False, operator_opened=True, observation_due=True,
    )) == 2
    assert fuel_class_of(FuelEvidence(False, False, False, observation_due=True)) == 3
    assert fuel_class_of(FuelEvidence(False, False, False)) == 4


def test_module_is_pure_and_spells_no_gap_literal() -> None:
    tree = ast.parse((REPO / "maestro" / "fuel_class.py").read_text(encoding="utf-8"))
    strings = [
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert not [s for s in strings if s.startswith("gap:")]
    imported = [
        n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)
    ] + [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
    assert not [m for m in imported if m.split(".")[0] == "maestro"]


def test_production_repo_owner_is_the_operator_login() -> None:
    from maestro.config_settings import build_config_via_pydantic

    config = build_config_via_pydantic(REPO, env_name="production")
    slug = config.work_target().github_repo
    assert slug is not None
    assert slug.split("/")[0] == "thomas-sodon"
    # AC8: thomas-sodon is a user login (since #4750), so the slug owner may
    # be configured as an operator login; the production list itself is set
    # by the operator's G-B act and is not pinned here.


def test_settings_accept_the_operator_login() -> None:
    from maestro.config_settings import _EvolutionFuelSettings

    settings = _EvolutionFuelSettings.model_validate({
        "operator_github_logins": ["thomas-sodon"], "max_plans_per_gap": 3,
        "max_live_mints": 1,
        "red_main_grace_hours": 12.0,
    })
    assert list(settings.evolution_fuel_operator_github_logins) == ["thomas-sodon"]
