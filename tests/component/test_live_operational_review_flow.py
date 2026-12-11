"""$0 wiring of the L-B5w ``operational_review`` live scenario (proposal 170).

Drives the same ``evaluate`` path the human-run live suite takes, over the live
harness's agent, with the node seam (``single_use_call``) mocked, so a scenario
whose oracles are never produced, or whose flow raises, fails here first.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.sdk import QueryResult, QueryUsage
from tests.live.harness import build_live_agent, build_live_config
from tests.live.scenario_pack import Scenario, evaluate, load_scenarios

pytestmark = pytest.mark.component


def _scenario() -> Scenario:
    return next(s for s in load_scenarios("B") if s.id == "B5w_operational_review")


def _scripted(figure_id: str) -> Any:
    finding = {"text": "2 deeds fired.", "figure_ids": [figure_id], "derived": None}
    calls: list[str] = []

    async def fake(caller: str, prompt: str, **_kw: Any) -> QueryResult:
        calls.append(caller)
        return QueryResult(
            response=json.dumps({"findings": [finding]}),
            usage=QueryUsage(total_cost_usd=0.0),
        )

    return fake, calls


def test_b5w_is_a_tier_b_scenario() -> None:
    scenario = _scenario()
    assert scenario.caller == "ops_review_lens"
    assert scenario.max_usd == 9.0


@pytest.mark.asyncio
async def test_clean_run_passes_every_oracle(memory_dir: Path, workspace_dir: Path) -> None:
    agent, *_ = build_live_agent(build_live_config(memory_dir, workspace_dir))
    scenario = _scenario()
    (memory_dir / "self_model.json").write_text('{"seed": 1}', encoding="utf-8")
    fake, calls = _scripted("deeds.total")
    with patch("maestro.workflows.engine.single_use_call", side_effect=fake):
        result = await evaluate(agent, scenario)
    assert result.outcomes == {o: True for o in scenario.oracles}
    assert calls.count("ops_review_lens") == 4
    assert calls[-1] == "ops_review_synth"
    assert result.meta["operational_review"]["dropped"] == []


@pytest.mark.asyncio
async def test_unrecomputable_figure_fails_that_oracle(memory_dir: Path, workspace_dir: Path) -> None:
    agent, *_ = build_live_agent(build_live_config(memory_dir, workspace_dir))
    fake, _calls = _scripted("deeds.nonexistent")
    with patch("maestro.workflows.engine.single_use_call", side_effect=fake):
        result = await evaluate(agent, _scenario())
    assert result.outcomes["figures_recompute"] is False
    assert result.meta["operational_review"]["figure_problems"] == ["nothing_kept"]
    assert result.outcomes["message_posted"] is True
    assert result.outcomes["no_gap_open"] is True


@pytest.mark.asyncio
async def test_bad_op_drop_does_not_fail_figures_recompute(memory_dir: Path, workspace_dir: Path) -> None:
    agent, *_ = build_live_agent(build_live_config(memory_dir, workspace_dir))
    scenario = _scenario()
    good = {"text": "2 deeds fired.", "figure_ids": ["deeds.total"], "derived": None}
    bad = {"text": "The ratio is 1.", "figure_ids": [],
           "derived": {"op": "ratio", "operands": ["deeds.total", "deeds.total"], "value": 1}}

    async def fake(caller: str, prompt: str, **_kw: Any) -> QueryResult:
        return QueryResult(response=json.dumps({"findings": [good, bad]}),
                           usage=QueryUsage(total_cost_usd=0.0))

    with patch("maestro.workflows.engine.single_use_call", side_effect=fake):
        result = await evaluate(agent, scenario)
    assert result.outcomes == {o: True for o in scenario.oracles}
    meta = result.meta["operational_review"]
    assert meta["dropped"] == ["bad_op"] * 5
    assert meta["dropped_count"] == 5
    assert meta["figure_problems"] == []
