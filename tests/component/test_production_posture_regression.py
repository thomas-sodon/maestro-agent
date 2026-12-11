"""Behavioral guard: one loop phase exercised under the *shipped production*
flag combination.

CI runs the suite with ``MAESTRO_ENV`` unset, and the component ``config``
fixture pins ``env_name=None`` on purpose (#3460) so ambient env cannot leak
into component behavior.  The consequence is a measurement gap: nothing in the
suite runs a loop phase under the combination of levers
``maestro.production.toml`` actually ships.  The production-aware tests in
``tests/test_config_flag_lifecycle.py`` compare values and manifest membership;
they never call a phase.

That is the class of failure a production-only divergence in a phase's priced
call sequence produces: invisible to CI while the loop's gate goes red.  This
module closes it for ``evolve()``, the highest-value phase to pin because its
priced call sequence is lever-dependent (the proposal-139 single-use seam).
Proposal 149 deleted the stage-progression lever and its readiness call, so
the production and base postures no longer differ there.

A new production-only lever that changes a phase's priced call sequence
belongs here.

Since the proposal 159 G-C flip production runs ``evolve()`` on the base
cadence with ``plan_workflow_enabled`` and ``plan_lineage_enabled`` on, so a
fuelled evolve mints through ``mint_gap_plan``'s single ``plan_author`` node.
Since the proposal 167 flip (2026-12-09) ``multi_pr_proposals_enabled`` is on
too, so that author may answer an ordered slice chain instead of one plan.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import config_settings
from maestro.config import Config
from maestro.sdk import QueryResult
from tests.component.conftest import (
    CONFIG_DIR,
    apply_test_overlay,
    build_base_config,
    make_quality_gates_mock,
    write_self_model,
)
from tests.component.sdk_mock import SDKMock
from tests.support.gap_fuel import fuel_patch

# Levers the production overlay flips *on* (the proposal 125 canary, the
# operational curate switch and the proposal 159 G-C mint-workflow canaries),
# asserted below to be genuinely part of the base-vs-production diff, so the
# guard degrades loudly rather than passing vacuously if the overlay stops
# flipping them.
_ENABLED_LEVERS_UNDER_TEST = (
    "host_capacity_sensor_enabled",
    "loop_curate_enabled",
    "plan_workflow_enabled",
    "plan_lineage_enabled",
    "multi_pr_proposals_enabled",
)


@pytest.fixture
def production_config(memory_dir, workspace_dir) -> Config:
    """The shipped production ``Config``, with only per-test paths overlaid.

    Shares ``apply_test_overlay`` with the component ``config`` fixture, so the
    only difference from that fixture is the ``production`` TOML overlay
    itself.
    """
    cfg = config_settings.build_config_authoritative(CONFIG_DIR, "production")
    return apply_test_overlay(cfg, memory_dir, workspace_dir)


def test_production_overlay_flips_the_levers_this_module_pins(production_config):
    """Non-vacuity anchor: the levers are really part of the overlay diff.

    Derived from the base-vs-production field diff rather than a hardcoded list
    alone, mirroring ``_PRODUCTION_OVERRIDDEN_LEVERS`` in
    ``test_config_integration``: if the overlay is edited so a lever no longer
    differs, this fails instead of the behavioral guard silently passing for the
    wrong reason.
    """
    base = build_base_config()
    overridden = {
        name
        for name in type(base).__dataclass_fields__
        if getattr(base, name) != getattr(production_config, name)
    }
    for lever in _ENABLED_LEVERS_UNDER_TEST:
        assert lever in overridden, lever
        assert getattr(production_config, lever) is True, lever


_MINT_FILES = {
    "maestro/memory.py": "class Memory:\n    def refine_plan(self):\n        pass\n",
    "tests/test_memory.py": "def test_refine():\n    pass\n",
}
_MINT_DRAFT = {
    "decision": "plan", "title": "Tighten refine",
    "edits": [{"path": "maestro/memory.py", "symbol": "Memory.refine_plan", "mode": "modify"}],
    "acceptance_criteria": [{
        "text": "refine_plan returns an unchanged plan_content_hash and a test asserts it",
        "verify_ref": "tests/test_memory.py::test_refine",
    }],
    "existing_owner": "maestro/memory.py::Memory.refine_plan",
    "evidence": ["refine_plan drifts"],
}


@pytest.mark.asyncio
async def test_evolve_under_production_posture_runs_the_mint_sequence(
    make_agent, production_config, memory_dir, workspace_dir, mem_fs,
):
    """A fuelled ``evolve()`` under the production posture mints through one node.

    With ``plan_workflow_enabled`` on, ``evolve_with_fuel`` calls
    ``mint_gap_plan``: one ``plan_author`` call through the single-use seam, a
    valid draft, and one plan submitted. The response queue is exactly
    consumed, so an extra priced call desyncs it and fails.
    """
    write_self_model(memory_dir, evolution_count=1,
                     identity_statements=["I am Maestro"])
    for rel, text in _MINT_FILES.items():
        mem_fs[str(workspace_dir / rel)] = text
    agent, _code_host, vcs = make_agent(config_override=production_config)
    vcs.tracked_paths = MagicMock(return_value=frozenset(_MINT_FILES))

    sdk = SDKMock()
    sdk.then(QueryResult(response="", structured_output=_MINT_DRAFT))

    async def _single_use_turn(_session: object, prompt: str, **kwargs: Any) -> Any:
        return await sdk.mock(prompt=prompt, **kwargs)

    create_session = AsyncMock()
    single_use_seam = {
        "maestro.call_policy.create_session": create_session,
        "maestro.call_policy.query_on_session": _single_use_turn,
        "maestro.call_policy.disconnect_session": AsyncMock(),
    }
    with fuel_patch(), sdk.patch(
        "maestro.evolution", "maestro.evolution_quality",
        extras=single_use_seam,
    ), \
         patch("maestro.evolution.subprocess.run",
               side_effect=make_quality_gates_mock()):
        await agent.evolve()

    sdk.assert_all_consumed()
    callers = [
        c.kwargs["options"].caller for c in create_session.await_args_list
    ]
    assert callers == ["plan_author"]
    assert len(agent.memory.get_pending_plans()) == 1


_SLICE_A = {k: v for k, v in _MINT_DRAFT.items() if k != "decision"}
_SLICE_B = {**_SLICE_A, "title": "Tighten refine again"}
_MINT_CHAIN = {
    "decision": "proposal", "proposal_title": "Refine in two steps",
    "proposal_goal": "Stabilise the content hash", "slices": [_SLICE_A, _SLICE_B],
}


@pytest.mark.asyncio
async def test_evolve_under_production_posture_mints_a_slice_chain(
    make_agent, production_config, memory_dir, workspace_dir, mem_fs,
):
    """With ``multi_pr_proposals_enabled`` on, one ``plan_author`` call can mint a chain.

    The author answers ``proposal``: the chain persists through
    ``submit_proposal_chain`` as one ``rolling_out`` proposal whose head slice is
    ``pending_review`` and whose tail stays ``sliced``, for one priced call.
    """
    write_self_model(memory_dir, evolution_count=1,
                     identity_statements=["I am Maestro"])
    for rel, text in _MINT_FILES.items():
        mem_fs[str(workspace_dir / rel)] = text
    agent, _code_host, vcs = make_agent(config_override=production_config)
    vcs.tracked_paths = MagicMock(return_value=frozenset(_MINT_FILES))

    sdk = SDKMock()
    sdk.then(QueryResult(response="", structured_output=_MINT_CHAIN))

    async def _single_use_turn(_session: object, prompt: str, **kwargs: Any) -> Any:
        return await sdk.mock(prompt=prompt, **kwargs)

    create_session = AsyncMock()
    single_use_seam = {
        "maestro.call_policy.create_session": create_session,
        "maestro.call_policy.query_on_session": _single_use_turn,
        "maestro.call_policy.disconnect_session": AsyncMock(),
    }
    with fuel_patch(), sdk.patch(
        "maestro.evolution", "maestro.evolution_quality",
        extras=single_use_seam,
    ), \
         patch("maestro.evolution.subprocess.run",
               side_effect=make_quality_gates_mock()):
        await agent.evolve()

    sdk.assert_all_consumed()
    callers = [
        c.kwargs["options"].caller for c in create_session.await_args_list
    ]
    assert callers == ["plan_author"]
    proposals = agent.memory.get_evolution_proposals()
    assert [p.status for p in proposals] == ["rolling_out"]
    assert [p.title for p in agent.memory.get_pending_plans()] == ["Tighten refine"]
    statuses = {p.title: p.status for p in agent.memory.get_all_plans()}
    assert statuses["Tighten refine again"] == "sliced"
    linkage = {
        p.title: (p.parent_plan_id, p.phase_index)
        for p in agent.memory.get_all_plans()
    }
    proposal_id = proposals[0].proposal_id
    assert linkage["Tighten refine"] == (proposal_id, 0)
    assert linkage["Tighten refine again"] == (proposal_id, 1)


@pytest.fixture(autouse=True)
def _no_label_actor_read():  # type: ignore[no-untyped-def]
    """Proposal 165: evolve's admission reads the fuel's gap-label actor once
    (for the ``fuel_selections.jsonl`` row); stub the host read here."""
    with patch("maestro.issues.IssueTracker.label_actor", return_value=None):
        yield
