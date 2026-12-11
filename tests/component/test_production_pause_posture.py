"""Proposal 159 G-C — the production overlay lifts the G-A freeze.

The G-A freeze (``evolve_every = 0``, ``curate_enabled = false``,
``implementation_enabled = false``) was lifted by the G-C flip: evolve runs on
the base cadence, curation is on at ``curate_every = 5`` with reviewer-feedback
curation firing off-cadence, and implementation runs. These tests pin that
posture through the single phase gate (``LifecycleController.phase_will_run``),
while tend and run_task keep running.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from maestro import config_settings
from maestro.config import Config
from maestro.memory import EvolutionPlan
from maestro.plan_feedback import PlanFeedback
from maestro.plan_feedback_fold import feedback_serviceable
from tests.component.conftest import CONFIG_DIR, apply_test_overlay, build_base_config

pytestmark = pytest.mark.component

_WINDOW = range(1, 61)


@pytest.fixture
def production_config(memory_dir, workspace_dir) -> Config:  # type: ignore[no-untyped-def]
    """The shipped production ``Config`` with only per-test paths overlaid."""
    cfg = config_settings.build_config_authoritative(CONFIG_DIR, "production")
    return apply_test_overlay(cfg, memory_dir, workspace_dir)


def _feedback_plan() -> EvolutionPlan:
    """A ``pending_review`` plan carrying one unaddressed reviewer note."""
    plan = EvolutionPlan(
        plan_id="plan-1",
        title="Stale plan",
        category="capability",
        rationale="because",
        proposed_changes=["change one"],
        files_affected=["maestro/agent.py"],
        expected_impact="none",
        status="pending_review",
        created_at="2025-01-01T00:00:00Z",
    )
    plan.reviewer_feedback = [
        PlanFeedback(feedback_id="fb-1", text="narrow the scope", addressed_at=None),
    ]
    return plan


def _will_run(
    agent: Any,
    cfg: Config,
    phase: str,
    iteration: int,
    *,
    smoke: bool = False,
    first_iteration_after_restart: bool = False,
) -> bool:
    """Call the phase gate with cadence kwargs read from *cfg*, as ``cmd_run`` does."""
    return agent._phase_will_run(
        phase,
        iteration=iteration,
        smoke=smoke,
        first_iteration_after_restart=first_iteration_after_restart,
        task_every=cfg.loop_task_every,
        evolve_every=cfg.loop_evolve_every,
        dream_every=cfg.loop_dream_every,
        audit_self_every=cfg.loop_audit_self_every,
        curate_every=cfg.loop_curate_every,
        curate_enabled=cfg.loop_curate_enabled,
        body_frozen=False,
    )


def test_production_overlay_lifts_the_freeze(production_config) -> None:  # type: ignore[no-untyped-def]
    """G-C: evolve keeps the base cadence; curate and implementation are on."""
    assert production_config.loop_evolve_every == build_base_config().loop_evolve_every
    assert production_config.loop_evolve_every > 0
    assert production_config.loop_curate_enabled is True
    assert production_config.loop_implementation_enabled is True
    assert production_config.loop_curate_every == 5
    assert production_config.loop_plan_feedback_enabled is True


def test_base_config_keeps_the_cadences_on() -> None:
    """Base anchor: base evolves and implements, and keeps curation off."""
    base = build_base_config()
    assert base.loop_evolve_every > 0
    assert base.loop_implementation_enabled is True
    assert base.loop_curate_enabled is False


def test_curation_fires_on_its_cadence(make_agent, production_config) -> None:  # type: ignore[no-untyped-def]
    agent, _, _ = make_agent(config_override=production_config)
    agent.memory.get_pending_plans = MagicMock(return_value=[])
    fired = [
        i for i in _WINDOW
        if _will_run(agent, production_config, "curate_pending_plans", i)
    ]
    assert fired == [i for i in _WINDOW if i % 5 == 0]


def test_feedback_curation_fires_off_cadence(make_agent, production_config) -> None:  # type: ignore[no-untyped-def]
    agent, _, _ = make_agent(config_override=production_config)
    agent.memory.get_pending_plans = MagicMock(return_value=[_feedback_plan()])
    for iteration in _WINDOW:
        assert _will_run(agent, production_config, "curate_pending_plans", iteration) is True
    serviceable = feedback_serviceable(production_config, production_config.loop_curate_enabled)
    assert serviceable is True


def test_evolve_runs_on_the_base_cadence(make_agent, production_config) -> None:  # type: ignore[no-untyped-def]
    """Evolve fires on its cadence; gap fuel decides the spend."""
    agent, _, _ = make_agent(config_override=production_config)
    agent.memory.get_pending_plans = MagicMock(return_value=[])
    every = production_config.loop_evolve_every
    fired = [i for i in _WINDOW if _will_run(agent, production_config, "evolve", i)]
    assert fired == [i for i in _WINDOW if i % every == 0]


def test_implementation_runs(make_agent, production_config) -> None:  # type: ignore[no-untyped-def]
    agent, _, _ = make_agent(config_override=production_config)
    agent.memory.get_pending_plans = MagicMock(return_value=[])
    for iteration in _WINDOW:
        assert _will_run(agent, production_config, "implement_approved_plans", iteration) is True
    restart = _will_run(
        agent,
        production_config,
        "implement_approved_plans",
        1,
        first_iteration_after_restart=True,
    )
    assert restart is True
    smoke = _will_run(agent, production_config, "implement_approved_plans", 1, smoke=True)
    assert smoke is False


def test_tend_and_run_task_keep_running(make_agent, production_config) -> None:  # type: ignore[no-untyped-def]
    """The lifted posture leaves tend and run_task (PR remediation) live."""
    agent, _, _ = make_agent(config_override=production_config)
    agent.memory.get_pending_plans = MagicMock(return_value=[])
    agent._has_runnable_work = MagicMock(return_value=True)
    assert production_config.tend_prs_enabled is True
    every = production_config.tend_prs_every
    assert every > 0
    tend_fired = [
        i for i in _WINDOW
        if _will_run(agent, production_config, "tend_evolution_prs", i)
    ]
    assert tend_fired == [i for i in _WINDOW if i % every == 0]
    for iteration in _WINDOW:
        assert _will_run(agent, production_config, "run_task", iteration) is True
