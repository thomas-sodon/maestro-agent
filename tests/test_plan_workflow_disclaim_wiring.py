"""``[loop] plan_unaffected_sites_enabled`` wiring in ``EvolutionEngine`` (proposal 163)."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.evolution import EvolutionEngine
from maestro.memory import EvolutionPlan
from maestro.planning.plan_edits import UnaffectedSite
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from tests.test_evolution import _make
from tests.test_plan_workflow_wiring import GOOD, _fuel, _tree, engine

__all__ = ["engine"]

SITE = {"path": "tests/test_memory.py", "site": "test_refine", "reason": "different symbol: X.refine_plan"}
DISCLAIMED = {**GOOD, "unaffected_sites": [SITE, {"path": 3}]}


def _enable(engine: EvolutionEngine) -> None:
    engine._config = replace(engine._config, plan_unaffected_sites_enabled=True)


def test_flag_off_mint_ignores_unaffected_sites(engine: EvolutionEngine) -> None:
    assert engine._mint_plan_from_draft(DISCLAIMED, _fuel()).unaffected_sites is None


def test_flag_on_mint_keeps_well_formed_disclaims(engine: EvolutionEngine) -> None:
    _enable(engine)
    plan = engine._mint_plan_from_draft(DISCLAIMED, _fuel())
    assert plan.unaffected_sites == [UnaffectedSite(**SITE)]
    assert engine._mint_plan_from_draft(GOOD, _fuel()).unaffected_sites is None


def test_validator_checks_the_plan_disclaims(engine: EvolutionEngine) -> None:
    _enable(engine)
    fuel = _fuel()
    ghost = {**GOOD, "unaffected_sites": [{**SITE, "path": "tests/test_ghost.py"}]}
    verdict = engine._mint_validator(fuel, _tree())(engine._mint_plan_from_draft(ghost, fuel))
    assert verdict is not None
    assert [d.reason for d in verdict.defects] == [
        "[invalid:V4:unaffected-site-unknown:tests/test_ghost.py::test_refine]",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [False, True])
async def test_mint_gap_plan_passes_the_flag_to_run_mint(engine: EvolutionEngine, flag: bool) -> None:
    engine._config = replace(engine._config, plan_unaffected_sites_enabled=flag)
    spy = AsyncMock(return_value=MintOutcome(MintVerdict.NO_PLAN, abstention="no_plan"))
    with patch.object(evolution_module, "run_mint", spy):
        await engine.mint_gap_plan(_fuel(), tree_reads=False, throttled=lambda: False)
    assert spy.await_args is not None
    assert spy.await_args.kwargs["allow_disclaim"] is flag


async def _pr_body(mem_fs: dict[str, str], sites: list[UnaffectedSite] | None) -> str:
    e, m, _c, _j = _make(mem_fs)
    plan = EvolutionPlan(
        plan_id="pr-ua-1", title="Disclaims", category="capability", rationale="r",
        proposed_changes=["x"], files_affected=["f.py"], expected_impact="t",
        acceptance_criteria=["criterion alpha"], status="approved",
        created_at="2025-01-01T00:00:00Z", unaffected_sites=sites,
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
async def test_pr_body_lists_disclaimed_sites(mem_fs: dict[str, str]) -> None:
    body = await _pr_body(mem_fs, [UnaffectedSite("tests/a.py", "", "different symbol: Q.x")])
    assert (
        "\n\n### Unaffected sites (disclaimed by the plan author)\n"
        "- tests/a.py (every site) — different symbol: Q.x"
    ) in body
    assert body.index("### Acceptance Criteria") < body.index("### Unaffected sites")


@pytest.mark.asyncio
@pytest.mark.parametrize("sites", [None, []])
async def test_pr_body_omits_section_without_disclaims(
    mem_fs: dict[str, str], sites: list[UnaffectedSite] | None,
) -> None:
    assert "Unaffected sites" not in await _pr_body(mem_fs, sites)
