"""``operational_review`` (proposal 170): slot races, bounds and placement.

Covers the review findings on the r6 lane: the CLI claim leaves a banked
request for the loop's "superseded" notice, the loop decides inside the slot
lock, per-section pack budgets, finding caps, the no-reply post, signed
figures, the run_loop placement negatives, and the CLI-path AC15 pin.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import cli
from maestro.caller_spend import CallerWindowSpend, SpendReading
from maestro.deed_ledger import Deed
from maestro.health_check import HealthSummary
from maestro.loop import operational_review_trigger as trig
from maestro.memory import VersionRecord
from maestro.messaging import MessageStore, is_operational_review_post
from maestro.pr_owed_act import OwedAct
from maestro.prompts.operational_review import (
    LENS_OUTPUT_FORMAT,
    MAX_FINDING_CHARS,
    MAX_FINDINGS_PER_NODE,
    SYNTH_OUTPUT_FORMAT,
)
from maestro.reality_inventory import Problem, RealityInventory
from maestro.sdk import ErrorCategory, SDKError
from maestro.workflows import operational_review as ops
from maestro.workflows.engine import WorkflowRun
from tests.support.activity_window import steady_activity
from tests.support.workflow_seam_fake import FakeWorkflowSeam, result
from tests.test_cli import _make_config

LENS_IDS = ["lens.spend_vs_outcome", "lens.impact", "lens.stuck_work", "lens.inward_drift"]


def _spend(callers: int = 1) -> SpendReading:
    by_caller = [CallerWindowSpend("propose_plan", "Evolution", 1.5, 3, None)]
    by_caller += [
        CallerWindowSpend(f"caller_{i:02d}", "Other", 0.01 * i, 1, None)
        for i in range(1, callers)
    ]
    return SpendReading(7, 7, 10, 2.0, 2.0 / 7, 0.2, tuple(by_caller))


def _inputs(**over: Any) -> ops.EvidenceInputs:
    base: dict[str, Any] = {
        "spend": _spend(),
        "activity": steady_activity(),
        "gate_triggers": {},
        "deeds": [],
        "deed_total": 0,
        "owed_acts": [(4712, "maestro/evolve/x", OwedAct.WAIT_CI)],
        "owed_acts_error": None,
        "versions": [],
        "shipped_capabilities": frozenset(),
        "measured_problems": [],
        "health": HealthSummary(1.0, 0, "stable", 0, None, False, []),
    }
    base.update(over)
    return ops.EvidenceInputs(**base)


def _slot_file(agent: Any) -> str:
    return str(agent.config.memory_dir / trig.SLOT_FILENAME)


@pytest.fixture
def agent(make_agent: Any) -> Any:
    a = make_agent()
    a.message_store = MessageStore(a.config.memory_dir)
    a._notify_best_effort = AsyncMock()
    return a


def _replies(agent: Any) -> list[str]:
    return [c.args[0] for c in agent._notify_best_effort.call_args_list]


def _cli_kwargs(agent: Any) -> dict[str, Any]:
    return {
        "throttled": lambda: False, "memory": MagicMock(), "cost_samples": MagicMock(),
        "gate_activations": MagicMock(), "deed_backend": MagicMock(),
        "settled_backend": MagicMock(), "message_store": agent.message_store,
        "journal": MagicMock(),
    }


# ── slot: CLI claim vs the banked request ─────────────────────────────


@pytest.mark.asyncio
async def test_bank_then_cli_run_then_loop_notifies_superseded(
    agent: Any, mem_fs: dict[str, str],
) -> None:
    assert await trig.handle_review_command(agent, "/review") is True
    with patch.object(trig, "build_evidence_host", return_value=(MagicMock(), MagicMock())), \
            patch.object(trig, "collect_evidence_inputs", return_value=_inputs()), \
            patch.object(trig, "SingleUseSeam", return_value=FakeWorkflowSeam()):
        out = await trig.run_cli_review(agent.config, **_cli_kwargs(agent))
    assert isinstance(out, ops.ReviewOutcome)
    slot = json.loads(mem_fs[_slot_file(agent)])
    assert slot["requested_at"]
    assert slot["started_at"]
    with patch.object(trig, "collect_evidence_inputs") as collect:
        assert await trig.service_banked_review(agent) is None
    collect.assert_not_called()
    assert "superseded" in _replies(agent)[-1]
    assert json.loads(mem_fs[_slot_file(agent)])["requested_at"] is None


@pytest.mark.asyncio
async def test_service_decides_inside_the_lock(agent: Any, mem_fs: dict[str, str]) -> None:
    mem_fs[_slot_file(agent)] = json.dumps({"requested_at": "2026-11-19T00:00:00+00:00"})
    real_lock = trig.file_lock
    claimed = datetime.now(UTC).isoformat()

    @contextlib.contextmanager
    def racing_lock(path: Path) -> Any:
        # A concurrent CLI claim lands just before the loop takes the lock.
        slot = json.loads(mem_fs[_slot_file(agent)])
        slot["started_at"] = claimed
        mem_fs[_slot_file(agent)] = json.dumps(slot)
        with real_lock(path):
            yield

    with patch.object(trig, "file_lock", side_effect=racing_lock), \
            patch.object(trig, "collect_evidence_inputs") as collect:
        assert await trig.service_banked_review(agent) is None
    collect.assert_not_called()
    slot = json.loads(mem_fs[_slot_file(agent)])
    assert slot["started_at"] == claimed
    assert slot["requested_at"] is None
    assert "superseded" in _replies(agent)[0]


@pytest.mark.asyncio
async def test_missing_message_store_refuses_before_claim(
    agent: Any, mem_fs: dict[str, str],
) -> None:
    seeded = json.dumps({"requested_at": "2026-11-19T00:00:00+00:00"})
    mem_fs[_slot_file(agent)] = seeded
    agent.message_store = None
    with patch.object(trig, "collect_evidence_inputs") as collect, \
            pytest.raises(RuntimeError, match="message store"):
        await trig.service_banked_review(agent)
    collect.assert_not_called()
    assert mem_fs[_slot_file(agent)] == seeded


@pytest.mark.asyncio
async def test_missing_message_store_without_bank_is_noop(agent: Any, mem_fs: dict[str, str]) -> None:
    agent.message_store = None
    assert await trig.service_banked_review(agent) is None
    assert _slot_file(agent) not in mem_fs


@pytest.mark.asyncio
async def test_refusals_do_not_write_the_slot(agent: Any, mem_fs: dict[str, str]) -> None:
    seeded = json.dumps({"requested_at": "2026-11-19T00:00:00+00:00"})
    mem_fs[_slot_file(agent)] = seeded
    with patch.object(trig, "atomic_write") as write:
        await trig.handle_review_command(agent, "/review")
    write.assert_not_called()
    reply = _replies(agent)[0]
    assert "already queued" in reply
    assert "next iteration boundary" in reply


@pytest.mark.asyncio
async def test_cli_refusal_inside_24h_does_not_write(agent: Any, mem_fs: dict[str, str]) -> None:
    mem_fs[_slot_file(agent)] = json.dumps({"started_at": datetime.now(UTC).isoformat()})
    with patch.object(trig, "atomic_write") as write:
        refused = await trig.run_cli_review(agent.config, **_cli_kwargs(agent))
    assert isinstance(refused, trig.Refusal)
    write.assert_not_called()


# ── collect: host capacity and blind spots ────────────────────────────


@pytest.mark.parametrize("enabled", [True, False])
def test_collect_threads_host_capacity_and_blind_spots(agent: Any, enabled: bool) -> None:
    agent.config.host_capacity_sensor_enabled = enabled
    memory = MagicMock()
    memory.read_version_records.return_value = []
    memory.get_recent_tasks.return_value = []
    snapshot = MagicMock()
    snapshot.blind_spots.return_value = ["context_window"]
    reading = object()
    health = HealthSummary(1.0, 0, "stable", 0, None, False, [])
    with patch.object(trig.cost_tracking, "read_usage_stamps", return_value=[]), \
            patch.object(trig.caller_spend, "read_activity_window",
                         return_value=(steady_activity(), _spend())), \
            patch.object(trig, "load_reality_inventory",
                         return_value=RealityInventory(frozenset(), ())), \
            patch.object(trig, "measure_gate_triggers", return_value={}), \
            patch.object(trig, "load_settled_prs", return_value=frozenset()), \
            patch.object(trig.pr_owed_act, "read_open_pr_owed_acts", return_value=[]), \
            patch.object(trig.host_capacity, "read_host_capacity", return_value=reading) as rhc, \
            patch.object(trig.diagnostics, "build_diagnostic_snapshot",
                         return_value=snapshot) as bds, \
            patch.object(trig.health_check, "summarize_health", return_value=health):
        out = trig.collect_evidence_inputs(
            config=agent.config, memory=memory, cost_samples=MagicMock(),
            gate_activations=MagicMock(), deed_backend=MagicMock(),
            settled_backend=MagicMock(), code_host=MagicMock(), vcs=MagicMock(),
            now=datetime.now(UTC),
        )
    expected = reading if enabled else None
    assert bds.call_args.kwargs["host_capacity"] is expected
    assert rhc.call_count == int(enabled)
    assert out.blind_spots == ("context_window",)
    assert "blind spots (not measured): context_window" in ops.build_evidence_pack(out).text


# ── Stage 0: per-section budgets ──────────────────────────────────────


def test_section_budgets_fit_inside_the_pack_cap() -> None:
    separators = 2 * (len(ops.SECTION_BUDGETS) - 1)
    assert sum(ops.SECTION_BUDGETS.values()) + separators <= ops.MAX_EVIDENCE_PACK_CHARS


def _realistic() -> ops.EvidenceInputs:
    title = "Bound the remediation lap budget to the measured reconcile ledger rows here"
    return _inputs(
        spend=_spend(callers=20),
        gate_triggers={f"gate_name_number_{i:02d}": i for i in range(20)},
        deeds=[
            Deed("handoff_delivered", 4700 + i, "x" * 56, "2026-11-10T00:00:00Z")
            for i in range(20)
        ],
        deed_total=99,
        owed_acts=[(4700 + i, f"maestro/evolve/branch-{i}", OwedAct.CODE_OWED) for i in range(20)],
        versions=[
            VersionRecord(f"v{i}", f"p{i}", title, "sha", "2026-11-01",
                          4, 3, 1, 0.5, 9, 0.1, 0, 0, True)
            for i in range(15)
        ],
        measured_problems=[
            Problem(f"audit:rule_{i}", "audit", "y" * 100, i) for i in range(10)
        ],
        health=HealthSummary(0.5, 2, "down", 4, None, True, [f"condition {i} " + "z" * 60
                                                            for i in range(3)]),
        blind_spots=("context_window", "host_capacity"),
    )


def test_every_section_header_survives_realistic_lengths() -> None:
    pack = ops.build_evidence_pack(_realistic())
    assert len(pack.text) <= ops.MAX_EVIDENCE_PACK_CHARS
    for name in ops.SECTION_BUDGETS:
        assert f"## {name}" in pack.text
    assert "- PR 4719 code-owed" in pack.text
    assert "condition 2 " in pack.text
    assert "blind spots (not measured)" in pack.text
    assert "more lines truncated]" not in pack.text
    for i in range(ops.MAX_VERSIONS):
        assert f"[version.{i}.cost_usd]" in pack.text
        assert f"[version.{i}.tasks_succeeded]" in pack.text
    assert pack.text.count(" handoff_delivered PR ") == ops.MAX_DEEDS


def test_section_marks_truncation_and_keeps_its_budget() -> None:
    with patch.dict(ops.SECTION_BUDGETS, {"owed acts": 80}):
        text, shown = ops._section("owed acts", [f"- PR {i} code-owed [b]" for i in range(10)])
    assert shown < 10
    assert text.endswith("more lines truncated]")
    assert text.startswith("## owed acts\n- PR 0")
    assert len(text) <= 80


def test_section_last_line_overflow_is_marked() -> None:
    with patch.dict(ops.SECTION_BUDGETS, {"gates": 20}):
        text, shown = ops._section("gates", ["y" * 50])
    assert shown == 0
    assert text == "## gates\n[... 1 more lines truncated]"


def test_pack_ids_cover_every_figure_on_the_oversized_seed() -> None:
    inputs = _realistic()
    pack = ops.build_evidence_pack(inputs)
    assert len(pack.figures) == len(ops._figures(inputs))


# ── Stage 1/2: finding caps ───────────────────────────────────────────


def test_schemas_mirror_the_finding_caps() -> None:
    for envelope in (LENS_OUTPUT_FORMAT, SYNTH_OUTPUT_FORMAT):
        findings = envelope["schema"]["properties"]["findings"]  # type: ignore[index]
        assert findings["maxItems"] == MAX_FINDINGS_PER_NODE
        assert findings["items"]["properties"]["text"]["maxLength"] == MAX_FINDING_CHARS


def test_parse_findings_drops_overflow_and_overlong() -> None:
    items = [{"text": f"f{i}", "figure_ids": [], "derived": None}
             for i in range(MAX_FINDINGS_PER_NODE + 2)]
    items[0]["text"] = "x" * (MAX_FINDING_CHARS + 1)
    kept, dropped = ops.parse_findings("lens.impact", {"findings": items})
    assert len(kept) == MAX_FINDINGS_PER_NODE - 1
    assert [d.reason for d in dropped] == ["overlong", "overflow", "overflow"]


# ── Stage 2: signed figures ───────────────────────────────────────────


def test_negative_difference_backs_its_numeral() -> None:
    pack = ops.build_evidence_pack(_inputs())
    finding = ops.Finding(
        "iterations exceed spend by -8.", (),
        ops.Derived("difference", ("spend.total_usd", "window.iterations"), -8.0),
    )
    kept, dropped = ops.critique([finding], _inputs(), pack)
    assert kept == [finding]
    assert dropped == []


# ── Stage 3: no lens reply ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_all_lenses_transient_names_no_reply() -> None:
    stall = SDKError("stall", category=ErrorCategory.STREAM_STALL)
    seam = FakeWorkflowSeam(dict.fromkeys(LENS_IDS, stall))
    texts: list[str] = []

    def post(text: str) -> str:
        texts.append(text)
        return "operational-review-abc"

    run = WorkflowRun(label="operational_review:t", budget_usd=ops.BUDGET_USD,
                      max_calls=ops.MAX_CALLS, throttled=lambda: False)
    await ops.run_operational_review(_inputs(), seam=seam, run=run, post=post,
                                     untrusted_input=False)
    assert "no lens returned a reply" in texts[0]
    assert "nothing recomputable" not in texts[0]


# ── run_loop placement negatives (AC12) ───────────────────────────────


def _loop_ready(agent: Any) -> None:
    agent._install_signal_handlers = MagicMock()
    agent._write_pid_file = MagicMock()
    agent.contributions.check_for_contributions = MagicMock()
    agent._implement_approved_plans = AsyncMock()
    agent.evolve = AsyncMock()
    agent.shutdown = AsyncMock()


@pytest.mark.asyncio
async def test_run_loop_smoke_never_services_the_bank(agent: Any, mem_fs: dict[str, str]) -> None:
    _loop_ready(agent)
    agent._run_smoke_probe = AsyncMock()
    mem_fs[_slot_file(agent)] = json.dumps({"requested_at": "2026-11-19T00:00:00+00:00"})
    spy = AsyncMock()
    with patch.object(trig, "service_banked_review", spy):
        await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999, smoke=True)
    spy.assert_not_awaited()
    assert json.loads(mem_fs[_slot_file(agent)])["requested_at"] == "2026-11-19T00:00:00+00:00"


@pytest.mark.asyncio
async def test_run_loop_shutdown_break_never_services_the_bank(
    agent: Any, mem_fs: dict[str, str],
) -> None:
    _loop_ready(agent)
    mem_fs[_slot_file(agent)] = json.dumps({"requested_at": "2026-11-19T00:00:00+00:00"})
    persist = agent._persist_progress

    def stop_after_first_phase(*a: Any, **k: Any) -> None:
        persist(*a, **k)
        agent._ensure_shutdown_event().set()

    agent._persist_progress = stop_after_first_phase
    spy = AsyncMock()
    with patch.object(trig, "service_banked_review", spy):
        await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)
    spy.assert_not_awaited()
    assert json.loads(mem_fs[_slot_file(agent)])["requested_at"] == "2026-11-19T00:00:00+00:00"


# ── CLI path AC15 ─────────────────────────────────────────────────────


def test_cli_path_leaves_self_model_and_loop_state_and_opens_no_gap(
    mem_fs: dict[str, str],
) -> None:
    config = _make_config()
    self_model = str(config.memory_dir / "self_model.json")
    loop_state = str(config.memory_dir / "loop_state.json")
    mem_fs[self_model] = '{"seed": 1}'
    mem_fs[loop_state] = '{"seed": 2}'
    finding = {"text": "PR #4712 waits on CI", "figure_ids": ["owed.wait-ci.count"],
               "derived": None}
    reply = result(json.dumps({"findings": [finding]}))
    seam = FakeWorkflowSeam({n: reply for n in (*LENS_IDS, "synth")})
    runtime = MagicMock()
    runtime.budget_throttle_active = False
    boom = MagicMock(side_effect=AssertionError("gap seam reached"))
    out = io.StringIO()
    with patch("maestro.dashboard.routes.read_loop_runtime", return_value=runtime), \
            patch.object(type(config), "check_secrets", return_value=[]), \
            patch.object(trig, "build_evidence_host", return_value=(MagicMock(), MagicMock())), \
            patch.object(trig, "collect_evidence_inputs", return_value=_inputs()), \
            patch.object(trig, "SingleUseSeam", return_value=seam), \
            patch("maestro.evolution_fuel.open_gap_issue", boom), \
            patch("maestro.gap_store.build_gap_store", boom), \
            contextlib.redirect_stdout(out):
        cli.cmd_operational_review(argparse.Namespace(json=False), config)
    posted = [m for m in MessageStore(config.memory_dir).get_recent(10)
              if is_operational_review_post(m)]
    assert len(posted) == 1
    assert "PR 4712" in posted[0].content
    assert mem_fs[self_model] == '{"seed": 1}'
    assert mem_fs[loop_state] == '{"seed": 2}'
    boom.assert_not_called()


# ── AC13 through the poll dispatch ────────────────────────────────────


@pytest.mark.asyncio
async def test_unauthorized_update_never_reaches_on_message() -> None:
    bot = MagicMock()
    with patch("maestro.notifications.telegram.Bot", return_value=bot):
        from maestro.notifications.telegram import TelegramNotifier

        notifier = TelegramNotifier(bot_token="t", chat_id="123")
    update = MagicMock()
    update.update_id = 1
    update.callback_query = None
    update.message.text = "/review"
    update.message.chat.id = 999
    calls = 0

    async def get_updates(**_kw: Any) -> list[Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return [update]
        notifier._polling = False
        return []

    bot.get_updates = AsyncMock(side_effect=get_updates)
    on_message = AsyncMock()
    notifier._on_message = on_message
    notifier._polling = True
    with patch.object(TelegramNotifier, "_claim_polling_session", new_callable=AsyncMock):
        await notifier._poll_loop(AsyncMock(), AsyncMock())
    on_message.assert_not_called()
    assert notifier._poll_offset == 2
