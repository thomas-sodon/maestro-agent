"""``GET /api/gap-decisions`` — the Decisions tab's read-only feed."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.evolution_fuel import (
    MAX_DECISION_NOTE_CHARS,
    current_episode_build_notes,
    format_gap_decision_ask,
)
from maestro.executor import Executor
from maestro.gap_store import build_gap_store
from maestro.journal import Journal
from maestro.loop import self_health
from maestro.memory import Memory
from maestro.messaging import Message, MessageStore
from maestro.notifications.base import NullNotifier
from maestro.planner import Planner

FAKE_DIR = Path("/fake/gapdash")
SECRET = "gap-decisions-secret"


def _make_app(  # type: ignore[no-untyped-def]
    *, with_store: bool = True, repo: str | None = "o/r", max_page_size: int = 500,
    token: str | None = None,
):
    from maestro.agent import MaestroAgent
    from maestro.dashboard.app import create_app

    config = Config(
        memory_dir=FAKE_DIR, workspace=FAKE_DIR, github_repo=repo,
        max_page_size=max_page_size, dashboard_token=token,
    )
    memory = Memory(FAKE_DIR)
    consciousness = Consciousness(FAKE_DIR)
    journal = Journal(FAKE_DIR)
    notifier = NullNotifier()
    evolution = EvolutionEngine(memory, consciousness, journal, notifier, config=config)
    issues = MagicMock()
    issues.remove_label.return_value = True
    agent = MaestroAgent(
        config=config, consciousness=consciousness, journal=journal,
        memory=memory, executor=Executor(), planner=Planner(),
        evolution=evolution, notifier=notifier,
        message_store=MessageStore(FAKE_DIR) if with_store else None,
        issues=issues,
    )
    return create_app(agent), agent


def _ask(agent: Any, mid: str, number: int) -> None:
    agent.message_store.save_message(Message(
        message_id=mid, timestamp="2026-12-07T00:00:00+00:00", sender="maestro",
        content=format_gap_decision_ask(number, f"https://github.com/o/r/issues/{number}"),
        message_type="question",
    ))


async def _get(app: Any, path: str = "/api/gap-decisions", **headers: str) -> Any:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        return await c.get(path, headers=headers)


@pytest.mark.asyncio
async def test_lists_open_and_pending(mem_fs: dict[str, str]) -> None:
    app, agent = _make_app()
    _ask(agent, "q1", 7)
    _ask(agent, "q2", 9)
    agent.message_store.save_message(Message(
        message_id="r1", timestamp="t", sender="thomas", content="park",
        message_type="answer", reply_to="q2",
    ))
    r = await _get(app)
    assert r.status_code == 200
    body = r.json()
    assert [d["issue_number"] for d in body["decisions"]] == [9, 7]
    assert [d["pending"] for d in body["decisions"]] == [True, False]
    assert body["decisions"][1]["question_id"] == "q1"
    assert body["total"] == 2
    assert body["count"] == 2
    assert body["awaiting"] == 1
    assert body["page_size"] == 25
    assert body["max_page_size"] == 500
    assert body["note_max_chars"] == MAX_DECISION_NOTE_CHARS


@pytest.mark.asyncio
@pytest.mark.parametrize("word", ["park", "buy"])
async def test_hides_a_gap_answered_by_a_real_apply(mem_fs: dict[str, str], word: str) -> None:
    from maestro.evolution_fuel import apply_gap_decision, parse_gap_decision_reply

    app, agent = _make_app()
    _ask(agent, "q1", 7)
    agent.message_store.save_message(Message(
        message_id="r1", timestamp="t", sender="thomas", content=word,
        message_type="answer", reply_to="q1", read=True,
    ))
    decision = parse_gap_decision_reply(word)
    assert decision == "park"
    apply_gap_decision(agent.issues, agent.journal, 7, decision, reply_id="r1")
    body = (await _get(app)).json()
    assert body["decisions"] == []
    assert body["total"] == 0
    assert body["awaiting"] == 0


@pytest.mark.asyncio
async def test_caps_by_n_and_reports_total(mem_fs: dict[str, str]) -> None:
    app, agent = _make_app()
    for number in (1, 2, 3):
        _ask(agent, f"q{number}", number)
    body = (await _get(app, "/api/gap-decisions?n=2")).json()
    assert [d["issue_number"] for d in body["decisions"]] == [3, 2]
    assert body["count"] == 2
    assert body["total"] == 3
    assert body["awaiting"] == 3
    assert body["page_size"] == 2


@pytest.mark.asyncio
async def test_n_above_max_page_size_is_422(mem_fs: dict[str, str]) -> None:
    app, _ = _make_app(max_page_size=10)
    assert (await _get(app, "/api/gap-decisions?n=11")).status_code == 422
    body = (await _get(app)).json()
    assert body["page_size"] == 10


@pytest.mark.asyncio
async def test_no_message_store_gives_an_empty_page(mem_fs: dict[str, str]) -> None:
    app, _ = _make_app(with_store=False)
    body = (await _get(app)).json()
    assert body["decisions"] == []
    assert body["total"] == 0
    assert body["count"] == 0
    assert body["awaiting"] == 0


@pytest.mark.asyncio
async def test_poll_with_no_question_skips_the_journal_read(mem_fs: dict[str, str]) -> None:
    """The 10 s poll must not parse the journal while no ask is open."""
    app, agent = _make_app()
    agent.message_store.save_message(Message(
        message_id="m1", timestamp="2026-12-07T00:00:00+00:00", sender="maestro",
        content="Unrelated question?", message_type="question",
    ))
    with patch.object(agent.journal, "read_split_events_by_type") as read_events:
        body = (await _get(app)).json()
    read_events.assert_not_called()
    assert body["decisions"] == []


@pytest.mark.asyncio
async def test_answered_question_reads_the_journal_once(mem_fs: dict[str, str]) -> None:
    app, agent = _make_app()
    _ask(agent, "q1", 7)
    agent.message_store.save_message(Message(
        message_id="r1", timestamp="2026-12-07T02:00:00+00:00", sender="thomas",
        content="build", message_type="answer", reply_to="q1",
    ))
    with patch.object(agent.journal, "read_split_events_by_type", return_value=[]) as read_events:
        body = (await _get(app)).json()
    read_events.assert_called_once_with("audit_observation")
    assert body["total"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("repo", "url"), [("o/r", "https://github.com/o/r/issues/7"), (None, None)],
)
async def test_issue_url_comes_from_work_target(
    mem_fs: dict[str, str], repo: str | None, url: str | None,
) -> None:
    app, agent = _make_app(repo=repo)
    _ask(agent, "q1", 7)
    (row,) = (await _get(app)).json()["decisions"]
    assert row["issue_url"] == url


@pytest.mark.asyncio
async def test_requires_auth(mem_fs: dict[str, str]) -> None:
    app, _ = _make_app(token=SECRET)
    assert (await _get(app)).status_code == 401
    ok = await _get(app, Authorization=f"Bearer {SECRET}")
    assert ok.status_code == 200


@pytest.mark.asyncio
async def test_panel_post_is_consumed_by_applier(mem_fs: dict[str, str]) -> None:
    """The exact body the panel posts is applied by the loop's real consumer."""
    app, agent = _make_app()
    _ask(agent, "q1", 7)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        posted = await c.post("/api/messages", json={
            "content": "build: split it by subcommand",
            "message_type": "answer", "reply_to": "q1",
        })
    assert posted.status_code == 200
    reply_id = posted.json()["message_id"]
    (pending,) = (await _get(app)).json()["decisions"]
    assert pending["pending"] is True

    reply = next(m for m in agent.message_store.get_all() if m.message_id == reply_id)
    store = build_gap_store(agent.config, connection=sqlite3.connect(":memory:"))
    try:
        with (
            patch.object(self_health, "build_gap_store", return_value=store),
            patch.object(store, "close"),
        ):
            assert await self_health.apply_gap_decision_reply(agent, reply) is True
        agent.issues.remove_label.assert_called_once_with(7, "needs-decision")
        assert current_episode_build_notes(store, 7) == ["split it by subcommand"]
    finally:
        store.close()
    agent.message_store.mark_read_many({reply_id})
    body = (await _get(app)).json()
    assert body["decisions"] == []


def test_decisions_tab_offers_park_never_buy() -> None:
    from pathlib import Path

    import maestro.dashboard

    js = (Path(maestro.dashboard.__file__).parent / "static" / "index.js").read_text(encoding="utf-8")
    assert 'data-gap-action="park"' in js
    assert ">Park</button>" in js
    assert 'data-gap-action="buy"' not in js
    assert ">Buy<" not in js
