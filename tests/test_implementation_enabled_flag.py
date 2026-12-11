"""``[loop] implementation_enabled`` kill switch (proposal 159 W-A, step 160.1)."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from maestro.config import Config
from maestro.config_settings import _LoopSettings
from maestro.flag_lifecycle import CUTOVER_FLAGS

_REPO = Path(__file__).resolve().parent.parent


def _will_run(agent, phase: str) -> bool:  # type: ignore[no-untyped-def]
    return agent._phase_will_run(
        phase,
        iteration=1, smoke=False, first_iteration_after_restart=True,
        task_every=1, evolve_every=1, dream_every=10, audit_self_every=10,
    )


def _seed_approved_plan(agent) -> None:  # type: ignore[no-untyped-def]
    from maestro.memory import EvolutionPlan

    agent.memory.save_evolution_plan(EvolutionPlan(
        plan_id="p-approved",
        title="Approved Plan",
        category="capability",
        rationale="test",
        proposed_changes=["change"],
        files_affected=["file.py"],
        expected_impact="better",
        status="approved",
        created_at="2025-01-01T00:00:00Z",
    ))


def test_default_is_enabled() -> None:
    assert Config().loop_implementation_enabled is True


def test_flag_off_skips_implement_approved_plans(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent._budget_throttle_entered_at = None
    _seed_approved_plan(agent)
    agent.config.loop_implementation_enabled = False
    assert _will_run(agent, "implement_approved_plans") is False


def test_flag_on_preserves_behaviour(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent._budget_throttle_entered_at = None
    _seed_approved_plan(agent)
    agent.config.loop_implementation_enabled = True
    assert _will_run(agent, "implement_approved_plans") is True


@pytest.mark.parametrize("phase", ["tend_evolution_prs", "run_task"])
@pytest.mark.parametrize("enabled", [True, False])
def test_flag_does_not_change_other_phases(
    make_agent, monkeypatch, phase: str, enabled: bool,  # type: ignore[no-untyped-def]
) -> None:
    agent = make_agent()
    agent._budget_throttle_entered_at = None
    # Stub the runnable-work probe so run_task is schedulable in both flag states.
    monkeypatch.setattr(agent, "_has_runnable_work", lambda: True)
    agent.config.loop_implementation_enabled = enabled
    assert _will_run(agent, phase) is True


def test_toml_key_maps_to_config_field() -> None:
    field = _LoopSettings.model_fields["loop_implementation_enabled"]
    assert field.alias == "implementation_enabled"
    base = tomllib.loads((_REPO / "maestro.toml").read_text(encoding="utf-8"))
    assert base["loop"]["implementation_enabled"] is True


def test_flag_registered_in_lifecycle_manifest() -> None:
    names = [f.flag for f in CUTOVER_FLAGS]
    assert "loop_implementation_enabled" in names
