"""``[loop] plan_forced_callsites_enabled`` wiring in ``EvolutionEngine``."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.evolution import EvolutionEngine
from maestro.memory import EvolutionPlan
from maestro.planning.plan_edits import ForcedCallsite
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from tests.test_evolution import _make
from tests.test_plan_workflow_wiring import GOOD, _fuel, _tree, engine

__all__ = ["engine"]

DECL = {"path": "maestro/ghost.py", "forced_by": "maestro/memory.py::Memory.refine_plan", "change": "rename"}
FORCED = {**GOOD, "forced_callsites": [DECL, {"path": 3}]}


def _enable(engine: EvolutionEngine) -> None:
    engine._config = replace(engine._config, plan_forced_callsites_enabled=True)


def test_flag_off_mint_ignores_forced_callsites(engine: EvolutionEngine) -> None:
    assert engine._mint_plan_from_draft(FORCED, _fuel()).forced_callsites is None


def test_flag_on_mint_keeps_well_formed_declarations(engine: EvolutionEngine) -> None:
    _enable(engine)
    plan = engine._mint_plan_from_draft(FORCED, _fuel())
    assert plan.forced_callsites == [ForcedCallsite("maestro/ghost.py", DECL["forced_by"], "rename")]
    assert engine._mint_plan_from_draft(GOOD, _fuel()).forced_callsites is None


def test_validator_refuses_a_bogus_declaration(engine: EvolutionEngine) -> None:
    _enable(engine)
    fuel = _fuel()
    verdict = engine._mint_validator(fuel, _tree())(engine._mint_plan_from_draft(FORCED, fuel))
    assert verdict is not None
    reasons = [d.reason for d in verdict.defects]
    assert "[invalid:V5:forced-callsite-unknown:maestro/ghost.py]" in reasons


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [False, True])
async def test_mint_gap_plan_passes_the_flag_to_run_mint(engine: EvolutionEngine, flag: bool) -> None:
    engine._config = replace(engine._config, plan_forced_callsites_enabled=flag)
    spy = AsyncMock(return_value=MintOutcome(MintVerdict.NO_PLAN, abstention="no_plan"))
    with patch.object(evolution_module, "run_mint", spy):
        await engine.mint_gap_plan(_fuel(), tree_reads=False, throttled=lambda: False)
    assert spy.await_args is not None
    assert spy.await_args.kwargs["allow_forced_callsites"] is flag


async def _pr_body(mem_fs: dict[str, str], forced: list[ForcedCallsite] | None) -> str:
    e, m, _c, _j = _make(mem_fs)
    plan = EvolutionPlan(
        plan_id="pr-fc-1", title="Forced", category="capability", rationale="r",
        proposed_changes=["x"], files_affected=["f.py"], expected_impact="t",
        acceptance_criteria=["criterion alpha"], status="approved",
        created_at="2025-01-01T00:00:00Z", forced_callsites=forced,
    )
    m.save_evolution_plan(plan)
    e._vcs = MagicMock()
    e._vcs.porcelain_status.return_value = ""
    e._vcs.commits_ahead_behind.return_value = (0, 0)
    e._host = MagicMock()
    e._host.create_pr.return_value = "https://github.com/test/repo/pull/1"
    await e.create_pr(plan)
    body: str = e._host.create_pr.call_args.args[1]
    return body


@pytest.mark.asyncio
async def test_pr_body_lists_forced_callsites(mem_fs: dict[str, str]) -> None:
    body = await _pr_body(mem_fs, [ForcedCallsite("maestro/a.py", "maestro/b.py::f", "remove-parameter")])
    assert (
        "\n\n### Forced call sites (signature change in this PR)\n"
        "- maestro/a.py — call sites of maestro/b.py::f (remove-parameter)"
    ) in body
    assert body.index("### Acceptance Criteria") < body.index("### Forced call sites")


@pytest.mark.asyncio
@pytest.mark.parametrize("forced", [None, []])
async def test_pr_body_omits_section_without_declarations(
    mem_fs: dict[str, str], forced: list[ForcedCallsite] | None,
) -> None:
    assert "Forced call sites" not in await _pr_body(mem_fs, forced)
