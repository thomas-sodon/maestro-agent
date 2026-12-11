"""Reflection's live consumers re-homed (proposal 169 Step 8).

The Telegram reply runs on its own tool-free ``respond_session`` on the
``messages`` phase and threads ``reply_to``; findings are a pure step digest;
rejection learning is one classifier call with no self-model write; and the
deploy smoke makes one tool-free ``smoke_probe`` call in place of
``contemplate``. Proposal 169 step 2 then deleted ``contemplate`` and the
reflection machinery; these pins keep the re-homes alive.
"""

from __future__ import annotations

import ast
import inspect
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.agent import MaestroAgent, _select_reply_to_id
from maestro.call_policy import CALL_POLICIES, SESSION_LINEAGES
from maestro.config import SDK_PHASE_NAMES
from maestro.cost_tracking import CALLER_GROUPS, RETIRED_CALLERS
from maestro.evolution import EvolutionEngine, MergeCheckResult
from maestro.memory import EvolutionPlan, PlanStep
from maestro.messaging import Message, MessageStore
from maestro.phase_cost_report import _PHASE_REDUCTION_TARGETS
from maestro.prompts import defaults
from maestro.sdk import ErrorCategory, SDKError
from tests.conftest import MockQueryResult
from tests.structural_guards import (
    _SESSION_ATTACHMENT_GUARD,
    UNDECLARED_TOOLSET_BASELINE,
)
from tests.support.gap_fuel import stub_evolve_phase

_MAESTRO = Path(__file__).resolve().parents[1] / "maestro"


def _fn_node(path: Path, cls: str | None, name: str) -> ast.AST:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if cls is not None and isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == name:
                    return item
        if cls is None and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return node
    raise AssertionError(f"{name} not found in {path}")


def _attr_names(node: ast.AST) -> set[str]:
    return {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


# --- AC1: prompt, signature, session arms ----------------------------------


def test_reply_prompt_carries_no_reflection() -> None:
    assert "{reflection}" not in defaults.MESSAGE_RESPONSE_PROMPT
    assert "recent contemplation" not in defaults.MESSAGE_RESPONSE_PROMPT.lower()


def test_respond_signature_has_no_reflection() -> None:
    params = inspect.signature(MaestroAgent._respond_to_messages).parameters
    assert "reflection" not in params
    assert params["reply_to"].kind is inspect.Parameter.KEYWORD_ONLY


def test_reply_path_never_reads_iter_reflection() -> None:
    for name in ("_phase_respond_to_messages", "_respond_to_messages"):
        node = _fn_node(_MAESTRO / "agent.py", "MaestroAgent", name)
        assert "_iter_reflection" not in _attr_names(node)


def _reply_agent(make_agent, *, reuse: bool):  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.config.enable_session_reuse = reuse
    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.notifier.notify = AsyncMock()  # type: ignore[method-assign]
    agent._iter_reply_context = "[Question from Thomas] hi"
    agent._iter_reply_to_id = "q1"
    return agent


@pytest.mark.asyncio
async def test_phase_reply_reuse_on_opens_respond_session(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _reply_agent(make_agent, reuse=True)
    sess = MagicMock(name="respond_session")
    with (
        patch("maestro.agent.create_session", new_callable=AsyncMock, return_value=sess) as mc,
        patch(
            "maestro.agent.query_on_session", new_callable=AsyncMock,
            return_value=MockQueryResult(response="hello back"),
        ) as mq,
        patch("maestro.agent.disconnect_session", new_callable=AsyncMock) as md,
        patch("maestro.agent.query", new_callable=AsyncMock) as bare,
    ):
        await agent._phase_respond_to_messages(iteration=1)

    mc.assert_awaited_once()
    assert mc.call_args.kwargs["options"].caller == "respond_session"
    assert mc.call_args.kwargs["options"].tools == []
    assert mc.call_args.kwargs["phase"] == "messages"
    assert mq.call_args.args[0] is sess
    assert mq.call_args.kwargs["caller"] == "respond_to_messages"
    md.assert_awaited_once_with(sess)
    bare.assert_not_called()
    [saved] = agent.message_store.get_recent(10)
    assert saved.reply_to == "q1"


@pytest.mark.asyncio
async def test_phase_reply_turn_failure_still_disconnects(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _reply_agent(make_agent, reuse=True)
    sess = MagicMock()
    with (
        patch("maestro.agent.create_session", new_callable=AsyncMock, return_value=sess),
        patch(
            "maestro.agent.query_on_session", new_callable=AsyncMock,
            side_effect=SDKError("boom", category=ErrorCategory.UNKNOWN),
        ),
        patch("maestro.agent.disconnect_session", new_callable=AsyncMock) as md,
        pytest.raises(SDKError, match="boom"),
    ):
        await agent._phase_respond_to_messages(iteration=1)
    md.assert_awaited_once_with(sess)


@pytest.mark.asyncio
async def test_phase_reply_disconnect_failure_propagates(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _reply_agent(make_agent, reuse=True)
    with (
        patch("maestro.agent.create_session", new_callable=AsyncMock, return_value=MagicMock()),
        patch(
            "maestro.agent.query_on_session", new_callable=AsyncMock,
            return_value=MockQueryResult(response="ok"),
        ),
        patch(
            "maestro.agent.disconnect_session", new_callable=AsyncMock,
            side_effect=RuntimeError("dc"),
        ),
        pytest.raises(RuntimeError, match="dc"),
    ):
        await agent._phase_respond_to_messages(iteration=1)


@pytest.mark.asyncio
async def test_phase_reply_reuse_off_is_bare_messages_call(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _reply_agent(make_agent, reuse=False)
    with (
        patch("maestro.agent.create_session", new_callable=AsyncMock) as mc,
        patch(
            "maestro.agent.query", new_callable=AsyncMock,
            return_value=MockQueryResult(response="hi"),
        ) as bare,
    ):
        await agent._phase_respond_to_messages(iteration=1)
    mc.assert_not_called()
    assert bare.call_args.kwargs["phase"] == "messages"
    assert bare.call_args.kwargs["options"].tools == []


@pytest.mark.asyncio
async def test_phase_reply_without_context_opens_nothing(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _reply_agent(make_agent, reuse=True)
    agent._iter_reply_context = ""
    with patch("maestro.agent.create_session", new_callable=AsyncMock) as mc:
        await agent._phase_respond_to_messages(iteration=1)
    mc.assert_not_called()


# --- AC2: reply_to selection and persistence --------------------------------


def _msg(mid: str, mtype: str, ts: str) -> Message:
    return Message(
        message_id=mid, timestamp=ts, sender="thomas", content=f"c-{mid}",
        message_type=mtype,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("messages", "expected"),
    [
        ([("q", "question"), ("f", "plan_feedback")], "q"),
        ([("f", "plan_feedback")], "f"),
        ([("q1", "question"), ("q2", "question")], "q2"),
        ([("pre-deploy-1700000000000", "info")], None),
        ([], None),
    ],
)
async def test_process_messages_selects_reply_to(  # type: ignore[no-untyped-def]
    make_agent, messages, expected,
) -> None:
    agent = make_agent()
    agent._iter_reply_to_id = "stale"
    store = MessageStore(agent.config.memory_dir)
    for i, (mid, mtype) in enumerate(messages):
        store.save_message(_msg(mid, mtype, f"2026-01-01T00:00:0{i}+00:00"))
    agent.message_store = store
    await agent._process_messages()
    assert agent._iter_reply_to_id == expected


@pytest.mark.asyncio
async def test_process_messages_without_store_resets_reply_to(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.message_store = None
    agent._iter_reply_to_id = "stale"
    await agent._process_messages()
    assert agent._iter_reply_to_id is None


def test_select_reply_to_id_rule() -> None:
    assert _select_reply_to_id([]) is None
    assert _select_reply_to_id([("a", True), ("b", True)]) == "b"
    assert _select_reply_to_id([("a", False), ("b", True)]) == "a"


def test_both_lifecycle_writers_emit_reply_to_id(make_agent, mem_fs) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent._iter_reply_to_id = "q7"
    agent._persist_progress(iteration=2, next_phase="evolve")
    assert json.loads(mem_fs[str(agent.config.lifecycle_path)])["reply_to_id"] == "q7"
    agent._iter_reply_to_id = "q8"
    agent._write_lifecycle_shutdown()
    assert json.loads(mem_fs[str(agent.config.lifecycle_path)])["reply_to_id"] == "q8"
    assert agent._lifecycle.read_reply_to_id() == "q8"


@pytest.mark.parametrize(
    "raw",
    [None, "{not json", "[1, 2]", json.dumps({}), json.dumps({"reply_to_id": 5})],
)
def test_read_reply_to_id_degrades_to_none(make_agent, mem_fs, raw) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    if raw is not None:
        mem_fs[str(agent.config.lifecycle_path)] = raw
    assert agent._lifecycle.read_reply_to_id() is None


def _stub_loop(agent) -> None:  # type: ignore[no-untyped-def]
    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent.evolution.ensure_main_branch = MagicMock()  # type: ignore[method-assign]
    agent._process_messages = AsyncMock(return_value="")  # type: ignore[method-assign]
    agent._respond_to_messages = AsyncMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent._process_rejected_plans = AsyncMock()  # type: ignore[method-assign]
    agent.evolution.check_merged_plans = MagicMock(  # type: ignore[method-assign]
        return_value=MergeCheckResult(),
    )
    stub_evolve_phase(agent, AsyncMock())
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]


@pytest.mark.asyncio
async def test_mid_iteration_resume_restores_reply_to(make_agent, mem_fs) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.config.enable_session_reuse = False
    mem_fs[str(agent.config.lifecycle_path)] = json.dumps({
        "last_shutdown": "2026-04-05T10:00:00+00:00",
        "iteration": 3,
        "next_phase": "respond_to_messages",
        "reply_context": "[Question from Thomas] hi",
        "reply_to_id": "q9",
    })
    _stub_loop(agent)
    await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)
    agent._respond_to_messages.assert_awaited_once()
    assert agent._respond_to_messages.call_args.kwargs["reply_to"] == "q9"


@pytest.mark.asyncio
async def test_fresh_iteration_resets_reply_to(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    _stub_loop(agent)
    agent._iter_reply_to_id = "stale"
    seen: list[str | None] = []

    async def _record_reply_to(*_a, **_k) -> str:  # type: ignore[no-untyped-def]
        seen.append(agent._iter_reply_to_id)
        return ""

    agent._process_messages = AsyncMock(side_effect=_record_reply_to)  # type: ignore[method-assign]
    await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)
    # Read mid-iteration, so only the fresh-iteration reset can clear it
    # (the clean-end reset runs after the phases).
    assert seen == [None]


# --- AC3: registry ----------------------------------------------------------


def test_registry_rows_and_lineages() -> None:
    assert "messages" in SDK_PHASE_NAMES
    assert CALL_POLICIES["respond_to_messages"].phase == "messages"
    assert CALL_POLICIES["respond_session"].phase == "messages"
    assert CALL_POLICIES["smoke_probe"].phase is None
    assert SESSION_LINEAGES["respond_session"] == frozenset({"respond_to_messages"})
    assert SESSION_LINEAGES["smoke_probe"] == frozenset({"smoke_probe"})
    assert CALLER_GROUPS["respond_to_messages"] == "Messaging"
    assert CALLER_GROUPS["respond_session"] == "Messaging"
    assert CALLER_GROUPS["smoke_probe"] == "Probes"
    assert "Messaging" in _PHASE_REDUCTION_TARGETS
    for tag in ("distill_findings", "rejection_self_model_session"):
        assert tag in RETIRED_CALLERS
        assert tag not in CALL_POLICIES
        assert all(tag not in members for members in SESSION_LINEAGES.values())
        assert tag not in SESSION_LINEAGES


# --- AC4 / AC5: findings ----------------------------------------------------


def test_distill_findings_method_is_gone() -> None:
    assert not hasattr(MaestroAgent, "_distill_findings")


@pytest.mark.asyncio
async def test_run_persists_digest_with_sdk_seams_refusing(make_agent) -> None:  # type: ignore[no-untyped-def]
    from maestro.executor import StepResult

    agent = make_agent()
    agent.config.loop_max_replans = 0
    agent.planner.decompose = AsyncMock(  # type: ignore[method-assign]
        return_value=[PlanStep(step_id="s1", description="only step")],
    )
    agent.executor.execute = AsyncMock(  # type: ignore[method-assign]
        return_value=StepResult(success=True, output="did it"),
    )
    with (
        patch("maestro.agent.query", side_effect=AssertionError("no SDK")),
        patch("maestro.agent.query_on_session", side_effect=AssertionError("no SDK")),
    ):
        record = await agent.run("goal")
    assert record.key_findings == "- [completed] only step: did it"
    assert agent.memory.get_recent_tasks()[0].key_findings == record.key_findings


# --- AC6: rejection learning --------------------------------------------------


def test_learn_from_rejection_signature() -> None:
    params = inspect.signature(EvolutionEngine.learn_from_rejection).parameters
    assert "self_model_session" not in params


def test_evolution_module_has_no_self_model_update() -> None:
    tree = ast.parse((_MAESTRO / "evolution.py").read_text(encoding="utf-8"))
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    attrs = _attr_names(tree)
    args = {n.arg for n in ast.walk(tree) if isinstance(n, ast.arg)}
    for banned in ("update_self_model", "self_model_session"):
        assert banned not in names
        assert banned not in attrs
        assert banned not in args


@pytest.mark.asyncio
async def test_learn_from_rejection_one_call_no_self_model_write(make_agent, mem_fs) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.consciousness.load_self_model()
    path = str(agent.config.memory_dir / "self_model.json")
    before = mem_fs.get(path)
    plan = EvolutionPlan(
        plan_id="rj1", title="t", category="capability", rationale="r",
        proposed_changes=[], files_affected=[], expected_impact="",
        status="rejected", rejection_reason="nope",
    )
    with patch(
        "maestro.evolution.query", new_callable=AsyncMock,
        return_value=MockQueryResult(response="duplicate"),
    ) as mq:
        await agent.evolution.learn_from_rejection(plan, "nope")
        await agent.evolution.learn_from_rejection(plan, "nope")
    assert mq.await_count == 1
    assert mq.call_args.kwargs["options"].caller == "rejection_classifier"
    assert mem_fs.get(path) == before
    [rec] = agent.memory.get_recent_rejections()
    assert rec.rejection_category == "duplicate"
    events = agent.journal.read_events_by_type("realization")
    assert [e.triggered_by for e in events] == ["rejection:rj1"]


# --- AC7: smoke -----------------------------------------------------------------


def _smoke_agent(make_agent):  # type: ignore[no-untyped-def]
    agent = make_agent()
    _stub_loop(agent)
    agent._run_smoke_probe = AsyncMock()  # type: ignore[method-assign]
    return agent


@pytest.mark.asyncio
async def test_smoke_runs_probe_not_contemplate(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _smoke_agent(make_agent)
    await agent.run_loop(interval=0, max_iters=1, smoke=True)
    agent._run_smoke_probe.assert_awaited_once()


@pytest.mark.asyncio
async def test_smoke_probe_runs_past_a_restored_cursor(make_agent, mem_fs) -> None:  # type: ignore[no-untyped-def]
    agent = _smoke_agent(make_agent)
    mem_fs[str(agent.config.lifecycle_path)] = json.dumps({
        "last_shutdown": "2026-04-05T10:00:00+00:00",
        "iteration": 4, "next_phase": "evolve",
    })
    await agent.run_loop(interval=0, max_iters=1, smoke=True)
    agent._run_smoke_probe.assert_awaited_once()


@pytest.mark.asyncio
async def test_smoke_probe_non_transient_error_propagates(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _smoke_agent(make_agent)
    agent._run_smoke_probe = AsyncMock(  # type: ignore[method-assign]
        side_effect=SDKError("auth", category=ErrorCategory.AUTH),
    )
    with pytest.raises(SDKError, match="auth"):
        await agent.run_loop(interval=0, max_iters=1, smoke=True)


@pytest.mark.asyncio
async def test_smoke_probe_transient_error_resumes_in_place(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = _smoke_agent(make_agent)
    agent._run_smoke_probe = AsyncMock(  # type: ignore[method-assign]
        side_effect=[SDKError("crash", category=ErrorCategory.CLI_CRASH), None],
    )
    with patch("asyncio.sleep", new_callable=AsyncMock):
        await agent.run_loop(interval=0, max_iters=1, smoke=True)
    assert agent._run_smoke_probe.await_count == 2


@pytest.mark.asyncio
async def test_run_smoke_probe_one_turn_then_disconnect(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    sess = MagicMock()
    with (
        patch("maestro.agent.create_session", new_callable=AsyncMock, return_value=sess) as mc,
        patch(
            "maestro.agent.query_on_session", new_callable=AsyncMock,
            return_value=MockQueryResult(response="OK"),
        ) as mq,
        patch("maestro.agent.disconnect_session", new_callable=AsyncMock) as md,
    ):
        await agent._run_smoke_probe()
    assert mc.call_args.kwargs["options"].caller == "smoke_probe"
    assert mc.call_args.kwargs["options"].tools == []
    assert mq.call_args.kwargs["caller"] == "smoke_probe"
    md.assert_awaited_once_with(sess)


@pytest.mark.asyncio
async def test_run_smoke_probe_empty_reply_raises(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    sess = MagicMock()
    with (
        patch("maestro.agent.create_session", new_callable=AsyncMock, return_value=sess),
        patch(
            "maestro.agent.query_on_session", new_callable=AsyncMock,
            return_value=MockQueryResult(response="  "),
        ),
        patch("maestro.agent.disconnect_session", new_callable=AsyncMock) as md,
        pytest.raises(SDKError, match="empty reply") as info,
    ):
        await agent._run_smoke_probe()
    assert info.value.category == ErrorCategory.UNKNOWN
    md.assert_awaited_once_with(sess)


# --- AC8: structural pins ----------------------------------------------------


def test_retired_tags_appear_only_in_cost_tracking() -> None:
    hits: list[str] = []
    for path in _MAESTRO.rglob("*.py"):
        if path.name == "cost_tracking.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value in {
                "distill_findings", "rejection_self_model_session",
            }:
                hits.append(f"{path}:{node.lineno}")
    assert hits == []


def test_undeclared_toolset_baseline_dropped_distill() -> None:
    assert ("agent.py", "distill_findings") not in UNDECLARED_TOOLSET_BASELINE


def test_session_attachment_allowlist_unchanged() -> None:
    assert _SESSION_ATTACHMENT_GUARD.allowlist == frozenset({
        ("agent.py", "_run_rate_limit_idle_probe"),
        ("agent.py", "_probe_rate_limit"),
        ("agent.py", "_run_warning_hold_probe"),
        ("executor.py", "execute"),
    })
