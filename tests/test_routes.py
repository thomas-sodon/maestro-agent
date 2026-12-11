"""Tests for the dashboard pending-plan surface serving the computed hash.

These cover #4794: after a reviewable field was retired, 136 of 893 stored
``plan_content_hash`` values diverged from what ``compute_plan_content_hash``
now produces. The pending surface must serve the *recomputed* hash so those
rows stay approvable, while a hash matching neither value is still refused and
the stored field on disk is left untouched.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.executor import Executor
from maestro.journal import Journal
from maestro.memory import EvolutionPlan, Memory, compute_plan_content_hash
from maestro.notifications.base import NullNotifier
from maestro.planner import Planner

FAKE_DIR = Path("/fake/routes")
_PLANS_PATH = str(FAKE_DIR / "evolution_plans.jsonl")


def _make_app(mem_fs: dict[str, str]):  # type: ignore[no-untyped-def]
    from maestro.agent import MaestroAgent
    from maestro.dashboard.app import create_app

    config = Config(
        memory_dir=FAKE_DIR,
        workspace=FAKE_DIR,
        max_page_size=500,
        log_buffer_size=500,
    )
    memory = Memory(FAKE_DIR)
    consciousness = Consciousness(FAKE_DIR)
    journal = Journal(FAKE_DIR)
    notifier = NullNotifier()
    executor = Executor()
    planner = Planner()
    evolution = EvolutionEngine(memory, consciousness, journal, notifier,
                                config=config)
    agent = MaestroAgent(
        config=config, consciousness=consciousness, journal=journal,
        memory=memory, executor=executor, planner=planner,
        evolution=evolution, notifier=notifier,
    )
    return create_app(agent), agent


def _save_pending(agent, plan_id: str) -> str:  # type: ignore[no-untyped-def]
    """Persist a pending plan; return its authoritative computed hash."""
    agent.memory.save_evolution_plan(EvolutionPlan(
        plan_id=plan_id, title=f"Title {plan_id}",
        category="capability", rationale=f"rationale {plan_id}",
        proposed_changes=["step 1"], files_affected=[], expected_impact="",
        status="pending_review", created_at="2025-01-01T00:00:00Z",
    ))
    plan = agent.memory.get_plan(plan_id)
    assert plan is not None
    return compute_plan_content_hash(plan)


def _corrupt_stored_hash(mem_fs: dict[str, str], plan_id: str, stale: str) -> None:
    """Rewrite the on-disk stored ``plan_content_hash`` to ``stale``.

    Emulates a row whose stored hash diverged after a field retirement
    (#4794): the stored value no longer matches what the current canonicaliser
    computes, but the reviewable content is unchanged.
    """
    lines = mem_fs[_PLANS_PATH].strip().splitlines()
    out: list[str] = []
    for line in lines:
        row = json.loads(line)
        if row.get("plan_id") == plan_id:
            row["plan_content_hash"] = stale
        out.append(json.dumps(row))
    mem_fs[_PLANS_PATH] = "\n".join(out) + "\n"


@pytest.mark.asyncio
async def test_pending_plans_serves_computed_hash(mem_fs: dict[str, str]) -> None:
    """Criterion 1: the handler serves ``compute_plan_content_hash(p)`` as each
    plan dict's ``plan_content_hash`` even when the stored field is stale, and
    leaves the paging envelope fields unchanged."""
    app, agent = _make_app(mem_fs)
    computed = _save_pending(agent, "rc1")
    stale = "a" * 64
    _corrupt_stored_hash(mem_fs, "rc1", stale)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        r = await client.get("/api/plans/pending")
    body = r.json()
    entry = body["plans"][0]
    # Served hash is the recomputed value, not the stale stored one.
    assert entry["plan_content_hash"] == computed
    assert entry["plan_content_hash"] != stale
    # Envelope fields untouched.
    assert body["total"] == 1
    assert body["offset"] == 0
    assert body["count"] == 1
    assert body["page_size"] >= 1
    assert body["max_page_size"] == 500


@pytest.mark.asyncio
async def test_stale_stored_hash_accepted_via_computed(
    mem_fs: dict[str, str],
) -> None:
    """Criterion 2: a row whose stored hash is stale is approvable and
    rejectable with the hash the pending surface serves — no 409."""
    app, agent = _make_app(mem_fs)
    for pid in ("rc_app", "rc_rej"):
        _save_pending(agent, pid)
        _corrupt_stored_hash(mem_fs, pid, "b" * 64)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        body = (await client.get("/api/plans/pending")).json()
        served = {e["plan_id"]: e["plan_content_hash"] for e in body["plans"]}

        r_app = await client.post(
            "/api/plans/rc_app/approve",
            json={"content_hash": served["rc_app"]},
        )
        r_rej = await client.post(
            "/api/plans/rc_rej/reject",
            json={"reason": "no", "content_hash": served["rc_rej"]},
        )
    assert r_app.status_code == 200
    assert r_rej.status_code == 200


@pytest.mark.asyncio
async def test_truly_stale_hash_still_409(mem_fs: dict[str, str]) -> None:
    """Criterion 3: a hash matching neither the stored nor the current computed
    hash is still refused on both approve and reject — not a blanket bypass."""
    app, agent = _make_app(mem_fs)
    for pid in ("rc_app2", "rc_rej2"):
        _save_pending(agent, pid)
        _corrupt_stored_hash(mem_fs, pid, "c" * 64)

    bogus = "d" * 64
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        r_app = await client.post(
            "/api/plans/rc_app2/approve", json={"content_hash": bogus},
        )
        r_rej = await client.post(
            "/api/plans/rc_rej2/reject",
            json={"reason": "no", "content_hash": bogus},
        )
    assert r_app.status_code == 409
    assert r_rej.status_code == 409


@pytest.mark.asyncio
async def test_stored_hash_on_disk_untouched(mem_fs: dict[str, str]) -> None:
    """Criterion 4: reading the pending surface leaves the stored
    ``plan_content_hash`` on disk at its original stale value."""
    app, agent = _make_app(mem_fs)
    _save_pending(agent, "rc_disk")
    stale = "e" * 64
    _corrupt_stored_hash(mem_fs, "rc_disk", stale)

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        await client.get("/api/plans/pending")

    rows = [
        json.loads(line)
        for line in mem_fs[_PLANS_PATH].strip().splitlines()
    ]
    stored = next(r for r in rows if r["plan_id"] == "rc_disk")
    assert stored["plan_content_hash"] == stale
