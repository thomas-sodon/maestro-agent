"""I/O wiring for ``operational_review`` (proposal 170): slot, bank, run, post."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.caller_spend import CallerWindowSpend, SpendReading
from maestro.health_check import HealthSummary
from maestro.journal import Journal
from maestro.loop import operational_review_trigger as trig
from maestro.messaging import Message, MessageStore, is_operational_review_post
from maestro.pr_owed_act import OwedAct
from maestro.reality_inventory import RealityInventory
from maestro.vcs import VCSError
from maestro.workflows import operational_review as ops
from tests.support.activity_window import steady_activity
from tests.support.workflow_seam_fake import FakeWorkflowSeam, result

_CTX_WINDOW = object()
"""Sentinel context-window reading, asserted to reach the evidence snapshot."""


def _slot_file(agent: Any) -> str:
    return str(agent.config.memory_dir / trig.SLOT_FILENAME)


def _seed_slot(mem_fs: dict[str, str], agent: Any, **slot: Any) -> None:
    mem_fs[_slot_file(agent)] = json.dumps(slot)


def _inputs() -> ops.EvidenceInputs:
    spend = SpendReading(
        7, 7, 10, 2.0, 0.3, 0.2, (CallerWindowSpend("propose_plan", "Evolution", 1.5, 3, None),),
    )
    return ops.EvidenceInputs(
        spend=spend, activity=steady_activity(), gate_triggers={}, deeds=[], deed_total=0,
        owed_acts=[(4712, "maestro/evolve/x", OwedAct.WAIT_CI)], owed_acts_error=None,
        versions=[], shipped_capabilities=frozenset(), measured_problems=[],
        health=HealthSummary(1.0, 0, "stable", 0, None, False, []),
    )


@pytest.fixture
def agent(make_agent: Any) -> Any:
    a = make_agent()
    a.message_store = MessageStore(a.config.memory_dir)
    a._notify_best_effort = AsyncMock()
    return a


def _replies(agent: Any) -> list[str]:
    return [c.args[0] for c in agent._notify_best_effort.call_args_list]


# ── handle_review_command ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_non_review_text_is_not_consumed(agent: Any) -> None:
    assert await trig.handle_review_command(agent, "/reviewer please") is False
    assert await trig.handle_review_command(agent, "hello") is False
    agent._notify_best_effort.assert_not_called()


@pytest.mark.asyncio
async def test_throttle_refuses_without_touching_slot(agent: Any, mem_fs: dict[str, str]) -> None:
    _seed_slot(mem_fs, agent, started_at=None)
    before = mem_fs[_slot_file(agent)]
    agent._maintenance_mode_active = True
    seam = FakeWorkflowSeam()
    with patch.object(trig, "SingleUseSeam", return_value=seam):
        assert await trig.handle_review_command(agent, "  /REVIEW ") is True
    assert mem_fs[_slot_file(agent)] == before
    assert seam.started == []
    assert "budget throttle" in _replies(agent)[0]


@pytest.mark.asyncio
async def test_accept_banks_under_lock_and_replies_queued(agent: Any, mem_fs: dict[str, str]) -> None:
    locked: list[Path] = []
    real_lock = trig.file_lock

    def spy(path: Path) -> Any:
        locked.append(path)
        return real_lock(path)

    with patch.object(trig, "file_lock", side_effect=spy):
        assert await trig.handle_review_command(agent, "/review") is True
    slot = json.loads(mem_fs[_slot_file(agent)])
    assert set(slot) == {"requested_at"}
    assert locked == [agent.config.memory_dir / trig.SLOT_FILENAME]
    assert "queued" in _replies(agent)[0]


@pytest.mark.asyncio
async def test_refused_inside_24h_names_next_eligible(agent: Any, mem_fs: dict[str, str]) -> None:
    started = datetime.now(UTC) - timedelta(hours=1)
    _seed_slot(mem_fs, agent, started_at=started.isoformat())
    await trig.handle_review_command(agent, "/review")
    expected = (started + trig.WINDOW).strftime("%Y-%m-%d %H:%M UTC")
    assert expected in _replies(agent)[0]
    assert json.loads(mem_fs[_slot_file(agent)]).get("requested_at") is None


@pytest.mark.asyncio
async def test_refused_when_already_banked(agent: Any, mem_fs: dict[str, str]) -> None:
    _seed_slot(mem_fs, agent, requested_at="2026-11-19T00:00:00+00:00")
    await trig.handle_review_command(agent, "/review")
    assert "already queued" in _replies(agent)[0]


def test_read_slot_non_dict_reads_empty(agent: Any, mem_fs: dict[str, str]) -> None:
    mem_fs[_slot_file(agent)] = "[1]"
    assert trig.read_slot(agent.config.memory_dir) == {}


# ── service_banked_review ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_service_without_bank_is_noop(agent: Any, mem_fs: dict[str, str]) -> None:
    with patch.object(trig, "collect_evidence_inputs") as collect:
        await trig.service_banked_review(agent)
    collect.assert_not_called()
    assert _slot_file(agent) not in mem_fs


@pytest.mark.asyncio
async def test_service_under_throttle_keeps_bank(agent: Any, mem_fs: dict[str, str]) -> None:
    _seed_slot(mem_fs, agent, requested_at="2026-11-19T00:00:00+00:00")
    agent._maintenance_mode_active = True
    with patch.object(trig, "collect_evidence_inputs") as collect:
        await trig.service_banked_review(agent)
    collect.assert_not_called()
    assert json.loads(mem_fs[_slot_file(agent)])["requested_at"] == "2026-11-19T00:00:00+00:00"


@pytest.mark.asyncio
async def test_service_superseded_clears_bank(agent: Any, mem_fs: dict[str, str]) -> None:
    started = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    _seed_slot(mem_fs, agent, requested_at="x", started_at=started)
    with patch.object(trig, "collect_evidence_inputs") as collect:
        await trig.service_banked_review(agent)
    collect.assert_not_called()
    slot = json.loads(mem_fs[_slot_file(agent)])
    assert slot["requested_at"] is None
    assert slot["started_at"] == started
    assert "superseded" in _replies(agent)[0]


@pytest.mark.asyncio
async def test_service_bank_served_by_older_run_is_superseded(
    agent: Any, mem_fs: dict[str, str],
) -> None:
    requested = (datetime.now(UTC) - timedelta(hours=30)).isoformat()
    started = (datetime.now(UTC) - timedelta(hours=26)).isoformat()
    _seed_slot(mem_fs, agent, requested_at=requested, started_at=started)
    with patch.object(trig, "collect_evidence_inputs") as collect:
        await trig.service_banked_review(agent)
    collect.assert_not_called()
    assert json.loads(mem_fs[_slot_file(agent)])["requested_at"] is None
    assert "superseded" in _replies(agent)[0]


@pytest.mark.asyncio
async def test_service_claims_slot_before_reading_and_crash_leaves_it_consumed(
    agent: Any, mem_fs: dict[str, str],
) -> None:
    _seed_slot(mem_fs, agent, requested_at="2026-11-19T00:00:00+00:00")
    seen: list[dict[str, Any]] = []

    def collect(**_kw: Any) -> Any:
        seen.append(json.loads(mem_fs[_slot_file(agent)]))
        raise RuntimeError("ledger read failed")

    with patch.object(trig, "collect_evidence_inputs", side_effect=collect), \
            pytest.raises(RuntimeError):
        await trig.service_banked_review(agent)
    assert seen[0]["requested_at"] is None
    assert seen[0]["started_at"]
    assert json.loads(mem_fs[_slot_file(agent)]) == seen[0]


@pytest.mark.asyncio
async def test_service_runs_posts_and_relays(agent: Any, mem_fs: dict[str, str]) -> None:
    _seed_slot(mem_fs, agent, requested_at="2026-11-19T00:00:00+00:00")
    self_model = str(agent.config.memory_dir / "self_model.json")
    loop_state = str(agent.config.memory_dir / "loop_state.json")
    mem_fs[self_model] = '{"seed": 1}'
    mem_fs[loop_state] = '{"seed": 2}'
    finding = {"text": "PR #4712 waits on CI", "figure_ids": ["owed.wait-ci.count"], "derived": None}
    reply = result(json.dumps({"findings": [finding]}))
    seam = FakeWorkflowSeam({n: reply for n in (
        "lens.spend_vs_outcome", "lens.impact", "lens.stuck_work", "lens.inward_drift", "synth",
    )})
    boom = MagicMock(side_effect=AssertionError("gap seam reached"))
    with patch.object(trig, "collect_evidence_inputs", return_value=_inputs()), \
            patch.object(trig, "SingleUseSeam", return_value=seam), \
            patch("maestro.evolution_fuel.open_gap_issue", boom), \
            patch("maestro.gap_store.build_gap_store", boom):
        await trig.service_banked_review(agent)
    assert seam.labels[0] is not None
    assert seam.labels[0].startswith("operational_review:")
    posted = [m for m in agent.message_store.get_recent(10) if is_operational_review_post(m)]
    assert len(posted) == 1
    assert "PR 4712" in posted[0].content
    assert posted[0].message_id in _replies(agent)[0]
    assert mem_fs[self_model] == '{"seed": 1}'
    assert mem_fs[loop_state] == '{"seed": 2}'
    boom.assert_not_called()


# ── collect_evidence_inputs ───────────────────────────────────────────


def _collect(agent: Any, owed: Any, threshold: int = 0) -> ops.EvidenceInputs:
    agent.config.archive_threshold_days = threshold
    now = datetime(2026, 11, 25, tzinfo=UTC)
    deeds = MagicMock()
    deeds.recent.return_value = []
    deeds.count.return_value = 3
    memory = MagicMock()
    memory.read_version_records.return_value = []
    memory.get_recent_tasks.return_value = []
    inventory = RealityInventory(frozenset({"cli:x"}), ())
    health = HealthSummary(1.0, 0, "stable", 0, None, False, [])
    spend = _inputs().spend
    activity = steady_activity()
    stamps = [MagicMock()]
    with patch.object(trig.cost_tracking, "read_usage_stamps", return_value=stamps) as ru, \
            patch.object(trig.caller_spend, "read_activity_window",
                         return_value=(activity, spend)) as ra, \
            patch.object(trig, "load_reality_inventory", return_value=inventory), \
            patch.object(trig, "measure_gate_triggers", return_value={"g": 2}) as mg, \
            patch.object(trig, "load_settled_prs", return_value=frozenset()), \
            patch.object(trig.pr_owed_act, "read_open_pr_owed_acts", side_effect=owed), \
            patch.object(trig, "latest_context_window", return_value=_CTX_WINDOW), \
            patch.object(trig.diagnostics, "build_diagnostic_snapshot",
                         return_value=MagicMock()) as bd, \
            patch.object(trig.health_check, "summarize_health", return_value=health) as sh:
        out = trig.collect_evidence_inputs(
            config=agent.config, memory=memory, cost_samples=MagicMock(),
            gate_activations=MagicMock(), deed_backend=deeds, settled_backend=MagicMock(),
            code_host=MagicMock(), vcs=MagicMock(), now=now,
        )
        horizon = now - timedelta(days=threshold) if threshold else datetime.min.replace(tzinfo=UTC)
        ru.assert_called_once_with(agent.config.usage_log_path, horizon)
        kwargs = ra.call_args.kwargs
        assert kwargs["last_iterations"] == trig.ACTIVITY_ITERATIONS
        assert kwargs["usage_stamps"] is stamps
        assert kwargs["now"] == now
    assert out.activity is activity
    assert out.spend is spend
    assert mg.call_args.kwargs["n"] == ops.GATE_TRIGGER_TAIL
    deeds.recent.assert_called_once_with(ops.MAX_DEEDS)
    memory.read_version_records.assert_called_once_with(ops.MAX_VERSIONS)
    assert sh.call_count == 1
    assert bd.call_args.kwargs["context_window"] is _CTX_WINDOW
    assert out.deed_total == 3
    assert out.gate_triggers == {"g": 2}
    assert out.shipped_capabilities == frozenset({"cli:x"})
    return out


def test_collect_reads_every_source(agent: Any, mem_fs: dict[str, str]) -> None:
    out = _collect(agent, lambda *a, **k: [(1, "b", OwedAct.WAIT_CI)])
    assert out.owed_acts == [(1, "b", OwedAct.WAIT_CI)]
    assert out.owed_acts_error is None


def test_collect_strict_listing_error_marks_owed_unavailable(agent: Any, mem_fs: dict[str, str]) -> None:
    out = _collect(agent, VCSError("gh down"))
    assert out.owed_acts is None
    assert out.owed_acts_error == "gh down"
    pack = ops.build_evidence_pack(out)
    assert "owed acts: unavailable (gh down)" in pack.text


def test_build_evidence_host(agent: Any) -> None:
    with patch.object(trig, "SubprocessCodeHost") as host, patch.object(trig, "SubprocessVCS") as vcs:
        h, v = trig.build_evidence_host(agent.config)
    assert h is host.return_value
    assert v is vcs.return_value


# ── make_post ─────────────────────────────────────────────────────────


def test_make_post_writes_one_row_and_one_event(agent: Any, mem_fs: dict[str, str]) -> None:
    journal = Journal(agent.config.memory_dir)
    with patch.object(journal, "record_event", wraps=journal.record_event) as rec:
        mid = trig.make_post(agent.message_store, journal)("hello report")
    rows = agent.message_store.get_recent(10)
    assert len(rows) == 1
    assert rows[0].message_id == mid
    assert mid.startswith("operational-review-")
    assert rows[0].sender == "maestro"
    assert rows[0].message_type == "info"
    assert rec.call_count == 1
    assert rec.call_args.kwargs == {"entry_type": "milestone", "triggered_by": "operational_review"}


def test_is_operational_review_post_requires_maestro_sender() -> None:
    forged = Message("operational-review-x", "t", "thomas", "c", "instruction")
    assert is_operational_review_post(forged) is False


# ── run_cli_review ────────────────────────────────────────────────────


def _cli_kwargs(agent: Any, throttled: bool = False) -> dict[str, Any]:
    return {
        "throttled": lambda: throttled, "memory": MagicMock(), "cost_samples": MagicMock(),
        "gate_activations": MagicMock(), "deed_backend": MagicMock(),
        "settled_backend": MagicMock(), "message_store": agent.message_store,
        "journal": MagicMock(),
    }


@pytest.mark.asyncio
async def test_cli_review_refusals(agent: Any, mem_fs: dict[str, str]) -> None:
    refused = await trig.run_cli_review(agent.config, **_cli_kwargs(agent, throttled=True))
    assert isinstance(refused, trig.Refusal)
    assert "throttle" in refused.reason
    _seed_slot(mem_fs, agent, started_at=datetime.now(UTC).isoformat())
    refused = await trig.run_cli_review(agent.config, **_cli_kwargs(agent))
    assert isinstance(refused, trig.Refusal)
    assert "next eligible" in refused.reason


@pytest.mark.asyncio
async def test_cli_review_claims_and_runs(agent: Any, mem_fs: dict[str, str]) -> None:
    seam = FakeWorkflowSeam()
    with patch.object(trig, "build_evidence_host", return_value=(MagicMock(), MagicMock())), \
            patch.object(trig, "collect_evidence_inputs", return_value=_inputs()), \
            patch.object(trig, "SingleUseSeam", return_value=seam):
        out = await trig.run_cli_review(agent.config, **_cli_kwargs(agent))
    assert isinstance(out, ops.ReviewOutcome)
    assert json.loads(mem_fs[_slot_file(agent)])["started_at"]
    assert "nothing recomputable" in out.posted_text


# ── loop wiring ───────────────────────────────────────────────────────


def _telegram(agent: Any, captured: dict[str, Any]) -> None:
    from maestro.notifications.telegram import TelegramNotifier

    async def fake_start_polling(on_approve: Any, on_reject: Any, **kwargs: Any) -> None:
        captured["on_message"] = kwargs.get("on_message")

    mock = MagicMock(spec=TelegramNotifier)
    mock.notify = AsyncMock()
    mock.start_approval_polling = AsyncMock(side_effect=fake_start_polling)
    mock.stop_approval_polling = AsyncMock()
    mock.resolve_plan = AsyncMock()
    mock.__class__ = TelegramNotifier
    mock.poll_failure = None
    agent.notifier = mock
    agent._install_signal_handlers = MagicMock()
    agent._write_pid_file = MagicMock()
    agent.contributions.check_for_contributions = MagicMock()
    agent._implement_approved_plans = AsyncMock()
    agent.evolve = AsyncMock()
    agent.shutdown = AsyncMock()


@pytest.mark.asyncio
async def test_on_message_consumes_review_after_maintenance(agent: Any, mem_fs: dict[str, str]) -> None:
    captured: dict[str, Any] = {}
    _telegram(agent, captured)
    order: list[str] = []
    real_service = trig.service_banked_review

    async def service(a: Any) -> None:
        order.append("service")
        await real_service(a)

    flush = agent._flush_iteration_usage

    def flushed() -> None:
        order.append("flush")
        flush()

    agent._flush_iteration_usage = flushed
    with patch.object(trig, "service_banked_review", side_effect=service):
        await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)
    assert order[:2] == ["service", "flush"]
    on_message = captured["on_message"]
    await on_message("/review")
    await on_message("/maintenance status")
    await on_message("ordinary text")
    saved = [m.content for m in agent.message_store.get_recent(10)]
    assert saved == ["ordinary text"]
    assert json.loads(mem_fs[_slot_file(agent)])["requested_at"]


def test_unauthorized_chat_never_reaches_on_message() -> None:
    with patch("maestro.notifications.telegram.Bot", return_value=MagicMock()):
        from maestro.notifications.telegram import TelegramNotifier

        notifier = TelegramNotifier(bot_token="t", chat_id="123", max_message_length=4096)
    message = MagicMock()
    message.chat.id = 999
    message.text = "/review"
    assert notifier._authorized_chat(message) is False


@pytest.mark.asyncio
async def test_respond_skips_review_posts(agent: Any) -> None:
    agent.message_store.save_message(Message(
        "operational-review-zz", "2026-11-19T00:00:00+00:00", "maestro",
        "SECRET-REVIEW-BODY", "info",
    ))
    agent.message_store.save_message(Message(
        "m1", "2026-11-19T00:00:01+00:00", "thomas", "hi there", "instruction",
    ))
    prompts: list[str] = []

    async def fake_query(*a: Any, **k: Any) -> Any:
        prompts.append(k["prompt"])
        return result("ok")

    with patch("maestro.agent.query", side_effect=fake_query):
        await agent._respond_to_messages("[Thomas] hi there")
    assert prompts
    assert "SECRET-REVIEW-BODY" not in prompts[0]
    assert "hi there" in prompts[0]


def test_collect_horizon_follows_archive_threshold(agent: Any, mem_fs: dict[str, str]) -> None:
    out = _collect(agent, lambda *a, **k: [], threshold=30)
    assert out.owed_acts == []
