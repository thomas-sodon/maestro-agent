"""The inert ``drafted`` plan status (proposal 165): live on its gap, never pending."""

from __future__ import annotations

from pathlib import Path
from typing import Any, get_args

import pytest
from httpx import ASGITransport, AsyncClient

from maestro.dashboard.routes import VALID_PLAN_STATUSES
from maestro.evolution_submission import GAP_LIVE_STATUSES, gap_plan_disposition
from maestro.memory import ARCHIVABLE_PLAN_STATUSES, EvolutionPlan, compute_plan_content_hash
from maestro.plan_decision import apply_telegram_plan_decision
from maestro.planning.plan_corpus import label_plan
from maestro.pr_facts import LIVE_STATUSES
from maestro.types import PlanStatus


def _drafted(plan_id: str = "d1", created_at: str = "2025-01-01T00:00:00+00:00") -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title="t", category="maintenance", rationale="r",
        proposed_changes=["c"], files_affected=[], expected_impact="e",
        status="drafted", issue_number=7, created_at=created_at,
    )


def test_literal_membership() -> None:
    assert "drafted" in get_args(PlanStatus)
    assert "drafted" in GAP_LIVE_STATUSES
    assert "drafted" not in LIVE_STATUSES
    assert "drafted" not in ARCHIVABLE_PLAN_STATUSES
    assert "drafted" in VALID_PLAN_STATUSES


def test_drafted_is_live_on_its_gap() -> None:
    assert gap_plan_disposition(_drafted()) == "live"


def test_label_plan_excludes_drafted() -> None:
    assert label_plan(_drafted()) == ("EXCLUDED", "status:drafted")


def test_drafted_is_never_pending_live_or_archived(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    mem = agent.memory
    mem.save_evolution_plan(_drafted())
    assert mem.get_pending_plans() == []
    assert [p.plan_id for p in mem.get_live_plan_records()] == []
    mem.archive(threshold_days=7)
    plan = mem.get_plan("d1")
    assert plan is not None
    assert plan.status == "drafted"


def test_drafted_refuses_approval_and_feedback(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    mem = agent.memory
    mem.save_evolution_plan(_drafted())
    assert mem.update_plan_status("d1", "approved", expect_status="pending_review") is False
    assert mem.add_plan_feedback("d1", "x", source="dashboard", content_hash_seen="h") is False
    plan = mem.get_plan("d1")
    assert plan is not None
    assert plan.status == "drafted"


FAKE_DIR = Path("/fake/drafted")
_NOT_PENDING = {"error": "Plan is not pending review"}


def _app_with_drafted() -> tuple[Any, Any, EvolutionPlan]:
    from maestro.agent import MaestroAgent
    from maestro.config import Config
    from maestro.consciousness import Consciousness
    from maestro.dashboard.app import create_app
    from maestro.evolution import EvolutionEngine
    from maestro.executor import Executor
    from maestro.journal import Journal
    from maestro.memory import Memory
    from maestro.messaging import MessageStore
    from maestro.notifications.base import NullNotifier
    from maestro.planner import Planner

    config = Config(
        memory_dir=FAKE_DIR, workspace=FAKE_DIR,
        loop_plan_feedback_enabled=True, loop_curate_enabled=True,
    )
    memory = Memory(FAKE_DIR)
    consciousness = Consciousness(FAKE_DIR)
    journal = Journal(FAKE_DIR)
    notifier = NullNotifier()
    agent = MaestroAgent(
        config=config, consciousness=consciousness, journal=journal,
        memory=memory, executor=Executor(), planner=Planner(),
        evolution=EvolutionEngine(memory, consciousness, journal, notifier, config=config),
        notifier=notifier, message_store=MessageStore(FAKE_DIR),
    )
    plan = _drafted()
    plan.plan_content_hash = compute_plan_content_hash(plan)
    memory.save_evolution_plan(plan)
    return create_app(agent), agent, plan


def _status(agent: Any) -> str:
    plan = agent.memory.get_plan("d1")
    assert plan is not None
    return str(plan.status)


@pytest.mark.asyncio
async def test_dashboard_pending_surface_omits_drafted(mem_fs: dict[str, str]) -> None:
    app, _agent, _plan = _app_with_drafted()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.get("/api/plans/pending")
    assert r.status_code == 200
    assert r.json()["total"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["approve", "reject", "feedback"])
async def test_dashboard_decisions_refuse_drafted(mem_fs: dict[str, str], route: str) -> None:
    app, agent, plan = _app_with_drafted()
    body: dict[str, str] = {"content_hash": plan.plan_content_hash}
    if route == "reject":
        body["reason"] = "no"
    if route == "feedback":
        body["text"] = "narrow it"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        r = await c.post(f"/api/plans/d1/{route}", json=body)
    assert r.status_code == 400
    assert r.json() == _NOT_PENDING
    assert _status(agent) == "drafted"


@pytest.mark.parametrize("status", ["approved", "rejected"])
def test_telegram_decision_refuses_drafted(mem_fs: dict[str, str], status: str) -> None:
    _app, agent, _plan = _app_with_drafted()
    result = apply_telegram_plan_decision(agent.memory, "d1", status)  # type: ignore[arg-type]
    assert result == "ignored"
    assert _status(agent) == "drafted"
