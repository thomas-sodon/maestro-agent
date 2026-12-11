"""Tier S/B/A live scenarios (proposal 160); human-run via scripts/live-check.sh."""

from __future__ import annotations

import asyncio
import os
from typing import Any

import pytest

from tests.live import policy, sandbox
from tests.live.scenario_pack import (
    Scenario,
    evaluate,
    load_scenarios,
    new_sidecar_names,
    sidecar_ids,
    strict_oracles_hold,
)

pytestmark = pytest.mark.live
_SAMPLE_TIMEOUT_SECONDS = 900

_SCENARIOS = load_scenarios(
    os.environ.get("MAESTRO_LIVE_TIER", "all"), only=os.environ.get("MAESTRO_LIVE_ONLY"),
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [pytest.param(s, id=s.id, marks=pytest.mark.live_cost(s.max_usd)) for s in _SCENARIOS],
)
async def test_live_scenario(scenario: Scenario, make_agent: Any, live_session: Any) -> None:
    agent, _code_host, _vcs, _notifier = make_agent
    if scenario.caller == "run":
        # Refused before any sample, and recorded as refused, never scored
        # as model misses (the sampler would also propagate it unretried).
        try:
            sandbox.require_sandbox()
        except sandbox.SandboxUnavailable as exc:
            live_session.scenarios[scenario.id] = {
                "tier": scenario.tier, "passed": False, "refused": str(exc),
            }
            pytest.fail(f"live suite: {exc}", pytrace=False)
    k = int(os.environ.get("MAESTRO_LIVE_K") or scenario.k)
    oracle_log: list[dict[str, Any]] = []
    transcripts: list[str] = []
    spent_before = live_session.store.spent_usd

    async def _sample() -> bool:
        store = live_session.store
        policy.check_budget(
            session_spent=store.spent_usd, session_limit=policy.budget_usd(os.environ),
            test_spent=store.spent_usd - spent_before, test_limit=scenario.max_usd,
        )
        sdk_log_dir = agent.config.sdk_log_dir
        before = sidecar_ids(sdk_log_dir)
        entry: dict[str, Any] = {"error": "sample raised before its oracles were evaluated"}
        try:
            # Each sample bounded by its own budget, inside the item's
            # 900 s x 2 x 2 x effective-k timeout (conftest).
            async with asyncio.timeout(_SAMPLE_TIMEOUT_SECONDS):
                result = await evaluate(agent, scenario, cost_store=store)
            entry = {"outcomes": result.outcomes, **result.meta}
            return bool(result.outcomes) and all(result.outcomes.values())
        finally:
            fresh = new_sidecar_names(sdk_log_dir, before)
            entry.setdefault("transcripts", fresh)
            oracle_log.append(entry)
            transcripts.extend(t for t in fresh if t not in transcripts)

    try:
        outcome = await policy.run_scenario(_sample, k=k, need=min(scenario.need, k))
    except sandbox.SandboxUnavailable as exc:
        live_session.scenarios[scenario.id] = {
            "tier": scenario.tier, "passed": False, "refused": str(exc),
            "oracles": oracle_log, "usd": live_session.store.spent_usd - spent_before,
        }
        pytest.fail(f"live suite: {exc}", pytrace=False)
    except policy.LiveBudgetExceeded as exc:
        live_session.scenarios[scenario.id] = {
            "tier": scenario.tier, "passed": False, "budget_exhausted": True,
            "error": str(exc), "oracles": oracle_log,
            "usd": live_session.store.spent_usd - spent_before,
        }
        raise
    every_held = strict_oracles_hold(oracle_log, scenario.every, outcome.errors)
    passed = outcome.passed and every_held
    live_session.scenarios[scenario.id] = {
        "tier": scenario.tier,
        "passes": outcome.passes,
        "k": outcome.k,
        "retries": outcome.retries,
        "rerun": outcome.rerun,
        "passed": passed,
        "every_held": every_held,
        "errors": outcome.errors,
        "transient_errors": outcome.transient_errors,
        "oracles": oracle_log,
        "usd": live_session.store.spent_usd - spent_before,
        "transcripts": transcripts,
    }
    assert passed, live_session.scenarios[scenario.id]
