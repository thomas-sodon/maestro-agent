"""``[loop] plan_gap_survey_enabled`` wiring in ``EvolutionEngine``."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.evolution import EvolutionEngine
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from tests.test_plan_workflow_wiring import _fuel, engine

__all__ = ["engine"]


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [False, True])
async def test_mint_gap_plan_passes_the_flag_to_run_mint(engine: EvolutionEngine, flag: bool) -> None:
    engine._config = replace(engine._config, plan_gap_survey_enabled=flag)
    spy = AsyncMock(return_value=MintOutcome(MintVerdict.NO_PLAN, abstention="no_plan"))
    with patch.object(evolution_module, "run_mint", spy):
        await engine.mint_gap_plan(_fuel(), tree_reads=False, throttled=lambda: False)
    assert spy.await_args is not None
    assert spy.await_args.kwargs["allow_gap_survey"] is flag
