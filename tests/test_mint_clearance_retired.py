"""The mint clearance is retired (proposal 162 step 2).

``clear_mint`` / ``declares_cli_capability``, the ``new_capability_names``
plan field, its prompt fragment and schema, and the first guard in
``submit_for_review`` were deleted. The advisory ``problem_ref`` parse was
later deleted with the ``problem_ref`` field; the shipped-CLI guard
(``_cli_grounding_verdict``) still refuses already-shipped CLI surface.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution, evolution_submission, reality_inventory
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.prompts import plan_fields
from tests.conftest import MockQueryResult
from tests.structural_guards import _MINT_CLEARANCE, CHOKEPOINT_GUARDS, retired_concept_hits
from tests.support.gap_fuel import GAP

FAKE_DIR = Path("/fake/mint_clearance")

_PLAN_JSON = json.dumps({
    "title": "One focused change",
    "priority": "capability",
    "rationale": "Fits one PR",
    "proposed_changes": ["Edit maestro/foo.py and add a test to verify it"],
    "acceptance_criteria": ["foo() returns 1"],
    "files_affected": ["maestro/foo.py"],
    "expected_impact": "Forward",
})


class _GateRows:
    def __init__(self) -> None:
        self.rows: list[Any] = []

    def append(self, record: Any) -> None:
        self.rows.append(record)

    def read_all(self) -> list[Any]:
        return list(self.rows)

    def read_tail(self, limit: int) -> list[Any]:
        return list(self.rows)[-limit:]


def _engine(flag: bool = True) -> tuple[EvolutionEngine, Memory]:
    c = Consciousness(FAKE_DIR)
    c.load_self_model()
    m = Memory(FAKE_DIR)
    e = EvolutionEngine(
        m, c, Journal(FAKE_DIR), NullNotifier(),
        issues=IssueTracker(github_repo=None),
        config=Config(generator_reality_grounding_enabled=flag),
    )
    return e, m


def _plan(plan_id: str, title: str, changes: list[str], files: list[str]) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title=title, category="capability",
        rationale="ground the proposal against the shipped surface",
        proposed_changes=changes, files_affected=files,
        expected_impact="", created_at="2025-01-01T00:00:00Z",
    )


# --- AC7: the deleted surface ------------------------------------------------


@pytest.mark.parametrize(
    "name",
    ["clear_mint", "MintClearance", "declares_cli_capability",
     "MAX_CLEARANCE_NAMES", "MAX_OFFENDING_CHARS"],
)
def test_reality_inventory_clearance_symbols_absent(name: str) -> None:
    assert hasattr(reality_inventory, name) is False


def test_retired_fields_and_helpers_absent() -> None:
    inventory_fields = {f.name for f in dataclasses.fields(reality_inventory.RealityInventory)}
    plan_fields_names = {f.name for f in dataclasses.fields(EvolutionPlan)}
    assert "measured_problem_ids" not in inventory_fields
    assert "new_capability_names" not in plan_fields_names
    assert hasattr(plan_fields, "_REALITY_NAMES_FIELDS_PROMPT") is False
    assert hasattr(plan_fields, "_REALITY_NAMES_SCHEMA_PROPERTIES") is False
    assert hasattr(EvolutionEngine, "_load_generation_inventory") is False
    assert hasattr(EvolutionEngine, "_reality_declarations_from_spec") is False


# --- AC8: flag on, no clearance ----------------------------------------------


@pytest.mark.asyncio
async def test_flag_on_schema_and_prompt_carry_no_names_field(mem_fs: dict[str, str]) -> None:
    e, _m = _engine()
    call = AsyncMock(return_value=MockQueryResult(response=_PLAN_JSON))
    with patch.object(evolution, "single_use_call", call):
        plan = await e.propose_plan(gap=GAP)
    schema = call.call_args.kwargs["output_format"]["schema"]
    assert "new_capability_names" not in schema["properties"]
    assert "REALITY GROUNDING" not in call.call_args.args[1]
    assert plan.issue_number == GAP.issue.number


@pytest.mark.asyncio
async def test_submit_notifies_without_reading_the_inventory(mem_fs: dict[str, str]) -> None:
    e, _m = _engine()
    gates = _GateRows()
    e._gate_activations = gates  # type: ignore[assignment]
    notify = AsyncMock()
    e._notifier = MagicMock()
    e._notifier.notify_plan_for_review = notify
    plan = _plan("p-ok", "Tidy foo", ["Edit maestro/foo.py and verify it"], ["maestro/foo.py"])
    with patch.object(
        reality_inventory, "load_reality_inventory", side_effect=RuntimeError("boom"),
    ):
        await e.submit_for_review(plan)
    notify.assert_awaited_once()
    gate_names = [getattr(r, "gate", None) for r in gates.rows]
    assert "generator_reality_grounding" not in gate_names


@pytest.mark.asyncio
async def test_shipped_cli_guard_refuses_with_flag_on(
    mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    e, m = _engine()
    monkeypatch.setattr(
        evolution_submission, "_shipped_cli_surface",
        lambda source=None: ({"cost-report"}, {"cost-report": {"--json"}}, set()),
    )
    plan = _plan(
        "p-cli", "Add the cost-report subcommand",
        ["Register the new maestro cost-report subcommand"], ["maestro/cli.py"],
    )
    assert evolution_submission._cli_grounding_verdict(plan) == {"cost-report"}
    await e.submit_for_review(plan)
    got = m.get_plan("p-cli")
    assert got is not None
    assert got.status == "obsolete"
    assert got.obsolete_reason is not None
    assert got.obsolete_reason.startswith("Proposes only already-shipped CLI surface")
    assert "[ungrounded-generation" not in got.obsolete_reason


# --- AC9: the advisory problem_ref parse is retired --------------------------


def test_problem_ref_parse_helper_absent() -> None:
    assert hasattr(EvolutionEngine, "_problem_ref_from_spec") is False


def test_legacy_row_with_names_field_loads(mem_fs: dict[str, str]) -> None:
    m = Memory(FAKE_DIR)
    row = {
        "plan_id": "legacy", "title": "t", "category": "capability",
        "rationale": "r", "proposed_changes": [], "files_affected": [],
        "expected_impact": "", "status": "pending_review",
        "created_at": "2025-01-01T00:00:00Z",
        "problem_ref": "audit:x", "new_capability_names": ["x"],
    }
    mem_fs[str(FAKE_DIR / "evolution_plans.jsonl")] = json.dumps(row) + "\n"
    got = m.get_plan("legacy")
    assert got is not None
    assert hasattr(got, "problem_ref") is False


# --- AC11 / AC12: the retirement records -------------------------------------


def test_seeded_clear_mint_reference_is_flagged() -> None:
    hits = retired_concept_hits("def f(inv):\n    return clear_mint(inv)\n", _MINT_CLEARANCE, "x.py")
    assert hits != []


def test_reality_clearance_co_occurrences_retired() -> None:
    retired = {"notify_dominated_by_reality_clearance", "notify_dominated_by_reality_clearance_door"}
    active = {
        co.name for guard in CHOKEPOINT_GUARDS for co in guard.co_occurrences
    }
    assert retired & active == set()
