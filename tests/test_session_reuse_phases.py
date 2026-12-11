"""Tests for phase-level session reuse (Sessions A, B, C).

When ``enable_session_reuse=True``, loop phases share persistent
``ClaudeSDKClient`` sessions so the identity system prompt and growing
conversation prefix stay in the prompt cache across sequential SDK calls.

These tests cover:
- Per-method session branches (consciousness, evolution,
  agent helpers) — verify ``query_on_session`` is used instead of ``query``
  when a session is supplied.
- Role-specific prompt prepending for ``reflect``.
- ``self_review`` fence message formatting.
- Session A/B lifecycle inside ``run_loop`` — creation, disconnect at phase
  boundary, teardown in ``finally``.
- Session C lifecycle inside ``implement_plan`` — creation, threading through
  ``implement`` / ``self_review`` / ``auto_fix``, teardown in ``finally``.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.evolution_fuel import FuelSelection
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.tool_gating import task_gate_from_hooks
from maestro.vcs import evolution_branch
from tests.conftest import MockQueryResult, arm_entry_clean_tree
from tests.support.gap_fuel import GAP

FAKE_DIR = Path("/fake/sessions")

def _fake_session() -> MagicMock:
    """A stand-in for ``ClaudeSDKClient`` — any object is fine; only identity
    comparison matters because the real session is never invoked."""
    return MagicMock(name="ClaudeSDKClient")


# ---------------------------------------------------------------------------
# evolution.reflect / propose_plan / auto_fix / self_review / implement
# ---------------------------------------------------------------------------


def _make_evolution(
    mem_fs: dict[str, str],
    vcs: MagicMock | None = None,
    host: MagicMock | None = None,
    self_review_max_rounds: int = 0,
) -> tuple[EvolutionEngine, Memory, Consciousness, Journal]:
    m = Memory(FAKE_DIR)
    c = Consciousness(FAKE_DIR)
    j = Journal(FAKE_DIR)
    n = NullNotifier()
    issues = IssueTracker(github_repo=None)
    e = EvolutionEngine(
        m, c, j, n, issues=issues, github_repo="owner/repo",
        config=Config(self_review_max_rounds=self_review_max_rounds),
        vcs=vcs, code_host=host,
    )
    return e, m, c, j


def _approved_plan() -> EvolutionPlan:
    return EvolutionPlan(
        plan_id="sess-test",
        title="Session test",
        category="capability",
        rationale="why",
        proposed_changes=["change"],
        files_affected=["maestro/agent.py"],
        expected_impact="better",
        priority="capability",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )


@pytest.mark.asyncio
async def test_auto_fix_session_path(mem_fs: dict[str, str]) -> None:
    from maestro.evolution import QualityGateResult

    vcs = MagicMock()
    vcs.has_changes.return_value = True
    e, _m, c, _j = _make_evolution(mem_fs, vcs=vcs)
    c.load_self_model()

    review = QualityGateResult(
        passed=False, ruff_ok=False, mypy_ok=True, tests_ok=True,
        raw_output="ruff failed",
    )

    sess = _fake_session()
    with (
        patch(
            "maestro.evolution_quality.query_on_session", new_callable=AsyncMock,
        ) as mock_qos,
        patch("maestro.evolution_quality.query", new_callable=AsyncMock) as mock_q,
        patch("maestro.evolution.subprocess.run") as mock_sub,
    ):
        mock_sub.return_value = MagicMock(stdout="diff", returncode=0)
        mock_qos.return_value = MockQueryResult(response="fixed")
        fixed = await e.auto_fix(
            _approved_plan(), review, session=sess, round_n=1, max_rounds=3,
        )

    assert fixed is True
    mock_qos.assert_awaited_once()
    assert mock_qos.call_args.kwargs["caller"] == "auto_fix"
    mock_q.assert_not_called()


@pytest.mark.asyncio
async def test_implement_session_path_returns_base_hash(
    mem_fs: dict[str, str],
) -> None:
    vcs = MagicMock()
    vcs.get_current_branch.return_value = "main"
    arm_entry_clean_tree(vcs)
    vcs.get_head_hash.return_value = "basehash123"
    e, _m, c, _j = _make_evolution(mem_fs, vcs=vcs)
    c.load_self_model()

    sess = _fake_session()
    with (
        patch(
            "maestro.evolution.query_on_session", new_callable=AsyncMock,
        ) as mock_qos,
        patch("maestro.evolution.query", new_callable=AsyncMock) as mock_q,
    ):
        mock_qos.return_value = MockQueryResult(response="done")
        base = await e.implement(_approved_plan(), session=sess)

    assert base == "basehash123"
    mock_qos.assert_awaited_once()
    assert mock_qos.call_args.kwargs["caller"] == "implement_plan"
    mock_q.assert_not_called()


@pytest.mark.asyncio
async def test_self_review_session_path_inserts_fence(
    mem_fs: dict[str, str],
) -> None:
    vcs = MagicMock()
    vcs.has_changes.return_value = False  # no changes -> loop exits cleanly
    e, _m, c, _j = _make_evolution(mem_fs, vcs=vcs, self_review_max_rounds=1)
    c.load_self_model()

    sess = _fake_session()
    with (
        patch(
            "maestro.evolution_quality.query_on_session", new_callable=AsyncMock,
        ) as mock_qos,
        patch("maestro.evolution_quality.query", new_callable=AsyncMock) as mock_q,
        patch("maestro.evolution.subprocess.run") as mock_sub,
    ):
        mock_sub.return_value = MagicMock(stdout="+ added", returncode=0)
        mock_qos.return_value = MockQueryResult(response="LGTM")
        await e.self_review(_approved_plan(), "base123", session=sess)

    mock_qos.assert_awaited_once()
    prompt_arg = mock_qos.call_args.args[1]
    # Progress-gated self-review (proposal 110): the fence reports the round
    # against the convergence ceiling, not a hard cap.  ceiling =
    # max(gate_convergence_ceiling=20, self_review_max_rounds=1) = 20.
    assert prompt_arg.startswith("=== SELF-REVIEW ROUND 1 (CEILING 20) ===")
    assert mock_qos.call_args.kwargs["caller"] == "self_review"
    mock_q.assert_not_called()


# ---------------------------------------------------------------------------
# agent._respond_to_messages
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_respond_to_messages_session_path(make_agent) -> None:  # type: ignore[no-untyped-def]
    from maestro.messaging import Message, MessageStore

    agent = make_agent()
    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.message_store.save_message(
        Message(
            message_id="m1", timestamp="2026-01-01T00:00:00Z",
            sender="thomas", content="hi",
            message_type="question",
        ),
    )

    sess = _fake_session()
    with (
        patch(
            "maestro.agent.query_on_session", new_callable=AsyncMock,
        ) as mock_qos,
        patch("maestro.agent.query", new_callable=AsyncMock) as mock_q,
    ):
        mock_qos.return_value = MockQueryResult(response="reply text")
        agent.notifier.notify = AsyncMock()  # type: ignore[method-assign]
        await agent._respond_to_messages("thomas said hi", session=sess)

    mock_qos.assert_awaited_once()
    assert mock_qos.call_args.kwargs["caller"] == "respond_to_messages"
    mock_q.assert_not_called()


# ---------------------------------------------------------------------------
# run_loop — Session A / Session B lifecycle
# ---------------------------------------------------------------------------


def _single_use_loop_agent(make_agent):  # type: ignore[no-untyped-def]
    """An agent with session reuse on (evolution calls are always single-use)."""
    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]
    return agent


@pytest.mark.asyncio
async def test_run_loop_never_opens_session_b(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """Proposal 139 step 4: evolve / curate run
    without slot B — no ``evolution_session`` or ``curate_session`` opens and
    each phase hands its caller ``session=None``."""
    from maestro.memory import EvolutionPlan

    agent = _single_use_loop_agent(make_agent)
    received_evolve: list[object] = []

    async def _evolve(_selection, session):  # type: ignore[no-untyped-def]
        received_evolve.append(session)

    agent._admitted_evolution_fuel = MagicMock(  # type: ignore[method-assign]
        return_value=FuelSelection(selected=GAP),
    )
    agent._evolve_with_fuel = _evolve  # type: ignore[method-assign]
    plan = EvolutionPlan(
        plan_id="p1", title="Stale", category="capability",
        rationale="why", proposed_changes=["c"],
        files_affected=["maestro/agent.py"], expected_impact="x",
        status="pending_review", created_at="2025-01-01T00:00:00Z",
    )
    agent.memory.get_all_plans = MagicMock(return_value=[plan])  # type: ignore[method-assign]
    agent.evolution.curate_pending_plans = AsyncMock()  # type: ignore[method-assign]

    with patch(
        "maestro.agent.create_session", new_callable=AsyncMock,
    ) as mock_create:
        await agent.run_loop(
            interval=0, max_iters=1, task_every=1, evolve_every=1,
            dream_every=1, curate_every=1, curate_enabled=True,
        )

    callers = [c.kwargs["options"].caller for c in mock_create.call_args_list]
    assert callers == []
    assert received_evolve == [None]
    agent.evolution.curate_pending_plans.assert_awaited_once_with(
        tree_reads=False,
    )
    assert agent._session_b is None


@pytest.mark.asyncio
async def test_run_loop_skips_session_b_when_task_skipped(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """With the task phase skipped, the evolve phase's fallback slot-B
    creation is bypassed."""
    agent = _single_use_loop_agent(make_agent)
    received_evolve: list[object] = []

    async def _evolve(_selection, session):  # type: ignore[no-untyped-def]
        received_evolve.append(session)

    agent._admitted_evolution_fuel = MagicMock(  # type: ignore[method-assign]
        return_value=FuelSelection(selected=GAP),
    )
    agent._evolve_with_fuel = _evolve  # type: ignore[method-assign]

    sess_a = MagicMock()
    sess_a.disconnect = AsyncMock()

    with patch(
        "maestro.agent.create_session", new_callable=AsyncMock,
    ) as mock_create:
        mock_create.side_effect = [sess_a]
        await agent.run_loop(
            interval=0, max_iters=1, task_every=0, evolve_every=1,
            dream_every=0,
        )

    callers = [c.kwargs["options"].caller for c in mock_create.call_args_list]
    assert "evolution_session" not in callers
    assert received_evolve == [None]
    assert agent._session_b is None


@pytest.mark.asyncio
async def test_run_loop_disabled_no_sessions_created(make_agent) -> None:  # type: ignore[no-untyped-def]
    """When enable_session_reuse=False, create_session is never called."""
    agent = make_agent()
    agent.config.enable_session_reuse = False  # explicit pin: prod default True; see make_agent fixture

    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent.evolve = AsyncMock()  # type: ignore[method-assign]
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]

    with patch(
        "maestro.agent.create_session", new_callable=AsyncMock,
    ) as mock_create:
        await agent.run_loop(
            interval=0, max_iters=1, task_every=1, evolve_every=1,
            dream_every=0,
        )

    mock_create.assert_not_called()


@pytest.mark.asyncio
async def test_smoke_mode_opens_only_the_probe_session(make_agent) -> None:  # type: ignore[no-untyped-def]
    """Under smoke the one session opened is the deploy probe's
    (``smoke_probe``); contemplate's Session A is never built."""
    agent = make_agent()
    agent.config.enable_session_reuse = True

    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent.evolve = AsyncMock()  # type: ignore[method-assign]
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]

    fake_session = MagicMock()
    with (
        patch(
            "maestro.agent.create_session", new_callable=AsyncMock,
            return_value=fake_session,
        ) as mock_create,
        patch(
            "maestro.agent.query_on_session", new_callable=AsyncMock,
            return_value=MockQueryResult(response="OK"),
        ) as mock_qos,
        patch(
            "maestro.agent.disconnect_session", new_callable=AsyncMock,
        ) as mock_dc,
    ):
        await agent.run_loop(
            interval=0, max_iters=1, task_every=0, evolve_every=0,
            dream_every=0, smoke=True,
        )

    assert mock_create.await_count == 1
    assert mock_create.call_args.kwargs["options"].caller == "smoke_probe"
    assert mock_qos.call_args.kwargs["caller"] == "smoke_probe"
    mock_dc.assert_awaited_once_with(fake_session)


# ---------------------------------------------------------------------------
# implement_plan — Session C lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("own_session", [False, True])
async def test_implement_plan_session_c_lifecycle(  # type: ignore[no-untyped-def]
    make_agent, own_session: bool,
) -> None:
    """Session C is created before implement(), passed to implement / self_review /
    auto_fix, and disconnected in finally. With
    ``self_review_own_session_enabled`` the review receives ``session=None``
    (it opens its own) while implement and auto_fix keep Session C."""
    from maestro.evolution import QualityGateResult

    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent.config.self_review_max_rounds = 1
    agent.config.self_review_own_session_enabled = own_session

    plan = EvolutionPlan(
        plan_id="p-C",
        title="Session C test",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)

    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    received_impl: list[object] = []
    received_review: list[object] = []
    received_fix: list[object] = []

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        received_impl.append(session)
        return "base"

    async def _review(p, base, session=None):  # type: ignore[no-untyped-def]
        received_review.append(session)
        # Approve so the unconditional convergence path (proposal 110) runs and
        # threads Session C through auto_fix, rather than the loud self-review
        # terminal firing before the gate loop.
        return True

    # First gate failing forces auto_fix; second gate passing lets implement
    # continue to PR creation.
    failing = QualityGateResult(
        passed=False, ruff_ok=False, mypy_ok=True, tests_ok=True, raw_output="fail",
    )
    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    async def _fix(p, review, session=None, **_):  # type: ignore[no-untyped-def]
        received_fix.append(session)
        return True

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(agent.evolution, "self_review", side_effect=_review),
        patch.object(agent.evolution, "auto_fix", side_effect=_fix),
        patch.object(
            agent.evolution, "run_quality_gates",
            side_effect=[failing, passing],
        ),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-C")

    # Session C created with expected caller, pinned to the workspace tree
    # so the agent edits config.workspace regardless of the process cwd
    # (issue #420).
    mock_create.assert_awaited_once()
    assert mock_create.call_args.kwargs["options"].caller == "implementation_session"
    assert mock_create.call_args.kwargs["options"].cwd == str(agent.config.workspace)
    # The same session was threaded through all three calls, except the
    # review when it owns its session.
    expected_review = None if own_session else session_c
    assert received_impl == [session_c]
    assert received_review == [expected_review]
    assert received_fix == [session_c]
    # Cleanly disconnected in finally.
    session_c.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_implement_plan_session_c_default_no_long_context_options(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """With long-context impl disabled (the default), Session C is
    created without ``model``/``betas`` overrides so the global SDK
    defaults apply."""
    from maestro.evolution import QualityGateResult

    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent.config.self_review_max_rounds = 0  # skip review for brevity

    plan = EvolutionPlan(
        plan_id="p-C-default",
        title="default",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)
    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        return "base"

    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(
            agent.evolution, "run_quality_gates", return_value=passing,
        ),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-C-default")

    options = mock_create.call_args.kwargs["options"]
    assert options.model is None
    assert options.betas is None
    # With serena off (the default) the impl session carries no deny list, so
    # the SDK's default ``["Agent"]`` denial applies — byte-identical to today.
    assert options.disallowed_tools is None


@pytest.mark.asyncio
async def test_implement_plan_session_c_carries_action_gate_hooks(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """Session C's ``QueryOptions`` install the #2280 Bash action-gate (#2914).

    ``implementation`` is declared action-gated in ``action_gated_phases()``, but
    that is a provider-name *trust* declaration only — both guard-carrying
    providers derive the real gate from ``QueryOptions.hooks``. A session built
    without ``hooks=`` is un-gated on every provider, so the implementation
    lineage could issue ``gh pr merge`` / a push to ``main`` straight from
    ``Bash``. This pins the *installation* half: the hooks mapping is the
    recognised task gate, and it is scoped to the plan's own evolve branch so
    the phase can still push its own work (``allowed_branches=None`` would
    fail closed on every push).
    """
    from maestro.evolution import QualityGateResult

    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent.config.self_review_max_rounds = 0  # skip review for brevity

    plan = EvolutionPlan(
        plan_id="p-C-gate",
        title="gate",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)
    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        return "base"

    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(
            agent.evolution, "run_quality_gates", return_value=passing,
        ),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-C-gate")

    assert mock_create.call_args.kwargs["phase"] == "implementation"
    options = mock_create.call_args.kwargs["options"]
    gate = task_gate_from_hooks(options.hooks)
    assert gate is not None
    assert gate.allowed_branches == frozenset({evolution_branch("p-C-gate")})
    assert gate.current_branch == evolution_branch("p-C-gate")
    # Against the config value, not today's default: this pins that the lever is
    # forwarded, so flipping the default cannot fail correct wiring.
    assert gate.strip_redirections == agent.config.gate_strip_redirections_enabled


@pytest.mark.asyncio
async def test_implement_plan_session_c_disallowed_tools_from_serena(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """With serena enabled, Session C's QueryOptions carry the deny list.

    This is the implementation half of the read-only external-MCP trust
    boundary (proposal 084): ``Config.external_mcp_disallowed_tools()`` must
    reach the implementation session's ``QueryOptions`` so serena's exec/write
    tools cannot bypass the ``Bash``-scoped action gate. Only the ``None``
    default path had a behavioral assertion before; this pins the on path.
    """
    from maestro.evolution import QualityGateResult

    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent.config.self_review_max_rounds = 0  # skip review for brevity
    agent.config.serena_mcp_enabled = True

    plan = EvolutionPlan(
        plan_id="p-C-serena",
        title="serena-deny",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)
    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        return "base"

    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(
            agent.evolution, "run_quality_gates", return_value=passing,
        ),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-C-serena")

    options = mock_create.call_args.kwargs["options"]
    assert options.disallowed_tools == agent.config.external_mcp_disallowed_tools()
    assert "mcp__serena__execute_shell_command" in options.disallowed_tools


@pytest.mark.asyncio
async def test_implement_plan_session_c_long_context_options(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """When ``long_context_implementation_enabled`` AND
    ``sdk_model_long_context`` are set, Session C is created on the
    long-context model with the SDK beta so ``self_review``/``auto_fix``
    running on this session inherit the 1M window."""
    from maestro.evolution import QualityGateResult
    from maestro.sdk import LONG_CONTEXT_BETA

    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent.config.self_review_max_rounds = 0
    agent.config.sdk_model_long_context = "claude-opus-4-7[1m]"
    agent.config.long_context_implementation_enabled = True

    plan = EvolutionPlan(
        plan_id="p-C-long",
        title="long",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)
    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        return "base"

    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(
            agent.evolution, "run_quality_gates", return_value=passing,
        ),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-C-long")

    options = mock_create.call_args.kwargs["options"]
    assert options.model == "claude-opus-4-7[1m]"
    assert options.betas == [LONG_CONTEXT_BETA]


@pytest.mark.asyncio
async def test_implement_plan_session_c_long_context_requires_both_flags(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """``long_context_implementation_enabled=True`` alone (without a
    long-context model set) is a no-op — the long-context model name
    is the load-bearing switch and we must not partially flip the
    session into a half-configured state."""
    from maestro.evolution import QualityGateResult

    agent = make_agent()
    agent.config.enable_session_reuse = True
    agent.config.self_review_max_rounds = 0
    agent.config.sdk_model_long_context = ""  # not configured
    agent.config.long_context_implementation_enabled = True

    plan = EvolutionPlan(
        plan_id="p-C-half",
        title="half",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)
    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        return "base"

    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(
            agent.evolution, "run_quality_gates", return_value=passing,
        ),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-C-half")

    options = mock_create.call_args.kwargs["options"]
    assert options.model is None
    assert options.betas is None


@pytest.mark.asyncio
async def test_implement_plan_session_c_disconnect_on_exception(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """Session C is disconnected even if implement() raises."""
    agent = make_agent()
    agent.config.enable_session_reuse = True

    plan = EvolutionPlan(
        plan_id="p-Cerr",
        title="Session C error test",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)

    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        raise RuntimeError("boom")

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ),
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(agent.evolution, "cleanup_branch", MagicMock()),
        patch.object(agent.evolution, "create_issue", MagicMock()),
        patch.object(agent.notifier, "notify", AsyncMock()),
        pytest.raises(RuntimeError, match="boom"),
    ):
        await agent.implement_plan("p-Cerr")

    session_c.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_implement_plan_no_session_when_reuse_disabled(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """When enable_session_reuse=False, no Session C is created and all SDK
    helpers receive session=None."""
    from maestro.evolution import QualityGateResult

    agent = make_agent()
    agent.config.enable_session_reuse = False  # explicit pin: prod default True; see make_agent fixture

    plan = EvolutionPlan(
        plan_id="p-noC",
        title="No session C",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)

    received: list[object] = []

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        received.append(session)
        return "base"

    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    with (
        patch("maestro.loop.implementation.create_session", new_callable=AsyncMock) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(agent.evolution, "run_quality_gates", return_value=passing),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-noC")

    mock_create.assert_not_called()
    assert received == [None]


# ---------------------------------------------------------------------------
# planner.decompose / replan — session path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_planner_decompose_session_path() -> None:
    from maestro.planner import Planner

    planner = Planner()
    sess = _fake_session()
    body = json.dumps({"steps": [{"id": "s1", "description": "do thing"}]})
    with (
        patch(
            "maestro.planner.query_on_session", new_callable=AsyncMock,
        ) as mock_qos,
        patch("maestro.planner.query", new_callable=AsyncMock) as mock_q,
    ):
        mock_qos.return_value = MockQueryResult(response=body)
        steps = await planner.decompose("Goal", "identity", session=sess)

    assert len(steps) == 1
    assert steps[0].description == "do thing"
    mock_qos.assert_awaited_once()
    assert mock_qos.call_args.args[0] is sess
    assert mock_qos.call_args.kwargs["caller"] == "planner"
    mock_q.assert_not_called()


@pytest.mark.asyncio
async def test_planner_replan_session_path() -> None:
    from maestro.memory import PlanStep
    from maestro.planner import Planner

    planner = Planner()
    sess = _fake_session()
    body = json.dumps({"steps": [{"id": "r1", "description": "recover"}]})
    with (
        patch(
            "maestro.planner.query_on_session", new_callable=AsyncMock,
        ) as mock_qos,
        patch("maestro.planner.query", new_callable=AsyncMock) as mock_q,
    ):
        mock_qos.return_value = MockQueryResult(response=body)
        steps = await planner.replan(
            goal="Goal",
            identity_context="identity",
            completed_steps=[],
            failed_step=PlanStep(step_id="s1", description="failed"),
            session=sess,
        )

    assert len(steps) == 1
    assert steps[0].description == "recover"
    mock_qos.assert_awaited_once()
    assert mock_qos.call_args.kwargs["caller"] == "replan"
    mock_q.assert_not_called()


# ---------------------------------------------------------------------------
# run() — run-scoped session lifecycle
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_creates_run_session_and_threads_through(make_agent) -> None:  # type: ignore[no-untyped-def]
    """run() opens one ClaudeSDKClient and threads it through planner.decompose;
    the same session is disconnected in finally."""
    agent = make_agent()
    agent.config.enable_session_reuse = True

    received_decompose: list[object] = []

    async def _decompose(goal, identity_context, context="", session=None, *, require_claude_md_update=False):  # type: ignore[no-untyped-def]
        from maestro.memory import PlanStep
        received_decompose.append(session)
        return [PlanStep(step_id="s1", description="step")]

    fake_session = MagicMock(name="run_session")
    fake_session.disconnect = AsyncMock()

    agent.planner.decompose = _decompose  # type: ignore[method-assign]
    agent.executor.execute = AsyncMock(  # type: ignore[method-assign]
        return_value=MagicMock(success=True, output="ok", error=None),
    )

    with patch(
        "maestro.loop.lifecycle.create_session", new_callable=AsyncMock,
        return_value=fake_session,
    ) as mock_create:
        record = await agent.run("Test goal")

    assert record.outcome == "success"
    mock_create.assert_awaited_once()
    assert mock_create.call_args.kwargs["options"].caller == "run_session"
    assert received_decompose == [fake_session]
    fake_session.disconnect.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_no_session_when_reuse_disabled(make_agent) -> None:  # type: ignore[no-untyped-def]
    """When enable_session_reuse=False, run() makes no session and threads None
    through decompose."""
    agent = make_agent()
    agent.config.enable_session_reuse = False  # explicit pin: prod default True; see make_agent fixture

    received: list[object] = []

    async def _decompose(goal, identity_context, context="", session=None, *, require_claude_md_update=False):  # type: ignore[no-untyped-def]
        from maestro.memory import PlanStep
        received.append(session)
        return [PlanStep(step_id="s1", description="step")]

    agent.planner.decompose = _decompose  # type: ignore[method-assign]
    agent.executor.execute = AsyncMock(  # type: ignore[method-assign]
        return_value=MagicMock(success=True, output="ok", error=None),
    )

    with patch(
        "maestro.agent.create_session", new_callable=AsyncMock,
    ) as mock_create:
        await agent.run("Test goal")

    mock_create.assert_not_called()
    assert received == [None]


@pytest.mark.asyncio
async def test_run_disconnects_session_on_exception(make_agent) -> None:  # type: ignore[no-untyped-def]
    """run() disconnects the run-scoped session even when decompose raises."""
    agent = make_agent()
    agent.config.enable_session_reuse = True

    fake_session = MagicMock(name="run_session")
    fake_session.disconnect = AsyncMock()

    async def _decompose(*a, **kw):  # type: ignore[no-untyped-def]
        raise RuntimeError("boom")

    agent.planner.decompose = _decompose  # type: ignore[method-assign]

    with (
        patch(
            "maestro.loop.lifecycle.create_session", new_callable=AsyncMock,
            return_value=fake_session,
        ),
        pytest.raises(RuntimeError, match="boom"),
    ):
        await agent.run("Test goal")

    fake_session.disconnect.assert_awaited_once()


# ---------------------------------------------------------------------------
# Tool gating: pure-text/JSON sessions must carry ``tools=[]`` so the SDK
# emits ``--tools ""`` to the underlying CLI, gating the base tool set off.
# ``allowed_tools=[]`` is *not* equivalent — ``claude-agent-sdk`` 's
# ``subprocess_cli.py:196`` does a truthiness check, so an empty allowlist
# is silently dropped and the CLI falls back to its full toolbelt. Session C
# and the executor session are the only sessions that legitimately need
# tools and pass non-empty ``allowed_tools=[...]`` allowlists.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_respond_to_messages_reply_uses_own_low_effort_session(make_agent) -> None:  # type: ignore[no-untyped-def]
    """Invariant: message replies run on their own low-effort session.

    The phase opens its own low-effort tool-free ``respond_session`` on the
    ``messages`` phase (proposal 169 Step 8) and the reply turn rides it —
    never a shared iteration session (#1239)."""
    from maestro.messaging import Message, MessageStore

    agent = make_agent()
    agent.config.enable_session_reuse = True

    agent.message_store = MessageStore(agent.config.memory_dir)
    agent.message_store.save_message(
        Message(
            message_id="m1", timestamp="2026-01-01T00:00:00Z",
            sender="thomas", content="are you awake?",
            message_type="question",
        ),
    )

    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    # ``_process_messages`` is stubbed to drain one question into the reply
    # context, so the respond phase has something to answer.
    async def _drain() -> str:
        agent._iter_reply_context = "[Q] are you awake?"
        agent._iter_reply_to_id = "m1"
        return "[Q] are you awake?"

    agent._process_messages = AsyncMock(side_effect=_drain)  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent.evolve = AsyncMock()  # type: ignore[method-assign]
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]
    agent.notifier.notify = AsyncMock()  # type: ignore[method-assign]

    sessions: dict[str, MagicMock] = {}

    async def _create(*_a, **kwargs):  # type: ignore[no-untyped-def]
        sess = MagicMock(name=kwargs["options"].caller)
        sess.disconnect = AsyncMock()
        sessions[kwargs["options"].caller] = sess
        return sess

    with (
        patch("maestro.agent.create_session", side_effect=_create) as mock_create,
        patch("maestro.agent.query_on_session", new_callable=AsyncMock) as mock_qos,
        patch("maestro.agent.query", new_callable=AsyncMock) as mock_q,
        patch("maestro.agent.disconnect_session", new_callable=AsyncMock) as mock_dc,
    ):
        mock_qos.return_value = MockQueryResult(response="reply via session")
        mock_q.return_value = MockQueryResult(response="reply text")
        await agent.run_loop(
            interval=0, max_iters=1, task_every=0, evolve_every=0,
            dream_every=0,
        )

    # The reply rides its own low-effort ``respond_session`` (phase
    # ``messages``).
    respond_opens = [
        c for c in mock_create.call_args_list
        if c.kwargs["options"].caller == "respond_session"
    ]
    assert len(respond_opens) == 1
    assert respond_opens[0].kwargs["phase"] == "messages"
    assert respond_opens[0].kwargs["options"].tools == []
    respond_turns = [
        c for c in mock_qos.call_args_list
        if c.kwargs.get("caller") == "respond_to_messages"
    ]
    assert len(respond_turns) == 1
    assert respond_turns[0].args[0] is sessions["respond_session"]
    mock_q.assert_not_called()
    mock_dc.assert_any_await(sessions["respond_session"])
    # The saved reply threads ``reply_to`` to the question it answers.
    saved = [
        m for m in agent.message_store.get_recent(10) if m.sender == "maestro"
    ]
    assert saved[-1].reply_to == "m1"


@pytest.mark.asyncio
async def test_evolve_opens_no_evolution_session(make_agent) -> None:  # type: ignore[no-untyped-def]
    """Evolve opens no slot-B ``evolution_session`` at all."""
    agent = make_agent()
    agent.config.enable_session_reuse = True

    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent._admitted_evolution_fuel = MagicMock(  # type: ignore[method-assign]
        return_value=FuelSelection(selected=GAP),
    )
    agent._evolve_with_fuel = AsyncMock()  # type: ignore[method-assign]
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]

    sess_a = MagicMock()
    sess_a.disconnect = AsyncMock()
    sess_b = MagicMock()
    sess_b.disconnect = AsyncMock()

    with patch(
        "maestro.agent.create_session", new_callable=AsyncMock,
    ) as mock_create:
        mock_create.side_effect = [sess_a, sess_b]
        await agent.run_loop(
            interval=0, max_iters=1, task_every=0, evolve_every=1,
            dream_every=0,
        )

    evolution_calls = [
        c for c in mock_create.call_args_list
        if c.kwargs["options"].caller == "evolution_session"
    ]
    # Proposal 161 step 4: evolve never opens slot B.
    assert evolution_calls == []


@pytest.mark.asyncio
async def test_run_session_gates_tools(make_agent) -> None:  # type: ignore[no-untyped-def]
    """The run-scoped session in ``agent.run()`` passes ``tools=[]``
    to create_session."""
    agent = make_agent()
    agent.config.enable_session_reuse = True

    async def _decompose(goal, identity_context, context="", session=None, *, require_claude_md_update=False):  # type: ignore[no-untyped-def]
        from maestro.memory import PlanStep
        return [PlanStep(step_id="s1", description="step")]

    agent.planner.decompose = _decompose  # type: ignore[method-assign]
    agent.executor.execute = AsyncMock(  # type: ignore[method-assign]
        return_value=MagicMock(success=True, output="ok", error=None),
    )

    fake_session = MagicMock(name="run_session")
    fake_session.disconnect = AsyncMock()

    with patch(
        "maestro.loop.lifecycle.create_session", new_callable=AsyncMock,
        return_value=fake_session,
    ) as mock_create:
        await agent.run("Test goal")

    mock_create.assert_awaited_once()
    options = mock_create.call_args.kwargs["options"]
    assert options.caller == "run_session"
    assert options.tools == [], (
        f"run_session must pass tools=[]; got {options.tools!r}"
    )


@pytest.mark.asyncio
async def test_session_c_keeps_tool_allowlist(make_agent) -> None:  # type: ignore[no-untyped-def]
    """Regression guard: Session C (implementation) keeps its six-tool
    allowlist and MCP servers. A future refactor that generalises a session
    factory must not strip tools from the one session that needs them."""
    from maestro.evolution import QualityGateResult

    agent = make_agent()
    agent.config.enable_session_reuse = True

    plan = EvolutionPlan(
        plan_id="p-tools",
        title="Session C tools",
        category="capability",
        rationale="r",
        proposed_changes=["c"],
        files_affected=["f.py"],
        expected_impact="i",
        status="approved",
        created_at="2026-01-01T00:00:00Z",
    )
    agent.memory.save_evolution_plan(plan)

    session_c = MagicMock()
    session_c.disconnect = AsyncMock()

    async def _impl(p, session=None):  # type: ignore[no-untyped-def]
        return "base"

    passing = QualityGateResult(
        passed=True, ruff_ok=True, mypy_ok=True, tests_ok=True, raw_output="",
    )

    with (
        patch(
            "maestro.loop.implementation.create_session", new_callable=AsyncMock,
            return_value=session_c,
        ) as mock_create,
        patch.object(agent.evolution, "implement", side_effect=_impl),
        patch.object(agent.evolution, "self_review", AsyncMock()),
        patch.object(agent.evolution, "run_quality_gates", return_value=passing),
        patch.object(
            agent.evolution, "create_pr", AsyncMock(return_value="http://pr"),
        ),
        patch.object(agent.contributions, "get_current_head", return_value="abc"),
        patch.object(agent.contributions, "get_new_commits", return_value=[]),
        patch.object(agent.contributions, "record_own_commit", MagicMock()),
        patch.object(agent.loop_state, "increment_evolution", MagicMock()),
    ):
        await agent.implement_plan("p-tools")

    mock_create.assert_awaited_once()
    options = mock_create.call_args.kwargs["options"]
    assert options.caller == "implementation_session"
    # Pinned to the workspace tree so the agent edits config.workspace
    # regardless of the process cwd (issue #420).
    assert options.cwd == str(agent.config.workspace)
    assert options.allowed_tools == [
        "Read", "Write", "Edit", "Bash", "Glob", "Grep",
    ], (
        f"Session C must keep its six-tool allowlist; got "
        f"{options.allowed_tools!r}"
    )
    assert options.mcp_servers is agent.evolution._mcp_servers


# ---------------------------------------------------------------------------
# Ephemeral phase sessions — rejection/review/docs/process_rejected
#
# These four phase blocks each open a short-lived session when
# ``enable_session_reuse=True`` and dispose of it via ``disconnect_session``
# in a ``finally`` clause that swallows ``Exception`` (logged at debug). The
# tests below exercise each open + dispose-with-failure path so that:
#
#   1) the ``await create_session(...)`` line is reached, AND
#   2) the ``except Exception:`` log-and-continue branch is reached.
#
# Each test makes ``disconnect_session`` raise so a single test covers both
# lines of interest per phase.
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_run_loop_rejection_session_in_check_merged_plans(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """``check_merged_plans`` opens a ``rejection_session`` when there is a
    rejected PR and ``enable_session_reuse=True``; a raising
    ``disconnect_session`` is logged and swallowed in the finally block."""
    from maestro.evolution import MergeCheckResult

    agent = make_agent()
    agent.config.enable_session_reuse = True
    # First iteration — check_merged_plans is gated by
    # ``first_iteration_after_restart``.
    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent.evolve = AsyncMock()  # type: ignore[method-assign]
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]

    plan = EvolutionPlan(
        plan_id="rej_check",
        title="Rejected via merged-check",
        category="capability",
        rationale="t",
        proposed_changes=[], files_affected=[], expected_impact="",
        status="implemented", pr_url="https://x.test/y/pull/1",
    )
    agent.memory.save_evolution_plan(plan)
    agent.evolution.check_merged_plans = MagicMock(  # type: ignore[method-assign]
        return_value=MergeCheckResult(
            merged=[], rejected=[("rej_check", "no thanks")],
        ),
    )
    agent.evolution.learn_from_rejection = AsyncMock()  # type: ignore[method-assign]

    received_callers: list[str] = []

    async def _create(*args, **kwargs):  # type: ignore[no-untyped-def]
        options = kwargs.get("options")
        if options is None and len(args) >= 2:
            options = args[1]
        received_callers.append(options.caller)
        sess = MagicMock(name=f"sess-{options.caller}")
        sess.disconnect = AsyncMock()
        return sess

    raising_disconnect = AsyncMock(side_effect=RuntimeError("rej dc boom"))

    with (
        patch("maestro.agent.create_session", side_effect=_create),
        patch("maestro.loop.rejection_sessions.create_session", side_effect=_create),
        patch("maestro.loop.rejection_sessions.disconnect_session", raising_disconnect),
        patch("maestro.agent.disconnect_session", raising_disconnect),
    ):
        await agent.run_loop(
            interval=0, max_iters=1, task_every=1, evolve_every=0,
            dream_every=0,
        )

    # The rejection_session caller name was used (proves line 4078 ran).
    assert "rejection_session" in received_callers
    # learn_from_rejection saw a non-None session forwarded.
    fwd = agent.evolution.learn_from_rejection.await_args.kwargs["session"]
    assert fwd is not None
    # ``disconnect_session`` was attempted and raised — the swallowing
    # branch is what kept the loop alive (lines 4096-4099).
    assert raising_disconnect.await_count >= 1


@pytest.mark.asyncio
async def test_run_loop_process_rejected_session_swallows_disconnect_failure(
    make_agent,  # type: ignore[no-untyped-def]
) -> None:
    """``process_rejected_plans`` opens a session when there is a pending
    rejected plan and ``enable_session_reuse=True``; a raising
    ``disconnect_session`` is swallowed."""
    agent = make_agent()
    agent.config.enable_session_reuse = True

    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    agent.evolve = AsyncMock()  # type: ignore[method-assign]
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]

    plan = EvolutionPlan(
        plan_id="rej_proc",
        title="Pending rejection",
        category="capability",
        rationale="t",
        proposed_changes=[], files_affected=[], expected_impact="",
        status="rejected", rejection_reason="closed",
    )
    agent.memory.save_evolution_plan(plan)
    # Disable the merged-check so the per-iteration "rejection_session"
    # caller comes only from the process_rejected_plans phase.
    from maestro.evolution import MergeCheckResult
    agent.evolution.check_merged_plans = MagicMock(  # type: ignore[method-assign]
        return_value=MergeCheckResult(),
    )
    agent.evolution.learn_from_rejection = AsyncMock()  # type: ignore[method-assign]

    received_callers: list[str] = []
    process_rejected_session_seen: list[object] = []

    real_process_rejected = agent._process_rejected_plans

    async def _wrapped_process(session=None):  # type: ignore[no-untyped-def]
        process_rejected_session_seen.append(session)
        await real_process_rejected(session=session)

    agent._process_rejected_plans = _wrapped_process  # type: ignore[method-assign]

    async def _create(*args, **kwargs):  # type: ignore[no-untyped-def]
        options = kwargs.get("options")
        if options is None and len(args) >= 2:
            options = args[1]
        received_callers.append(options.caller)
        sess = MagicMock(name=f"sess-{options.caller}")
        sess.disconnect = AsyncMock()
        return sess

    raising_disconnect = AsyncMock(side_effect=RuntimeError("proc dc boom"))

    with (
        patch("maestro.agent.create_session", side_effect=_create),
        patch("maestro.loop.rejection_sessions.create_session", side_effect=_create),
        patch("maestro.loop.rejection_sessions.disconnect_session", raising_disconnect),
        patch("maestro.agent.disconnect_session", raising_disconnect),
    ):
        await agent.run_loop(
            interval=0, max_iters=1, task_every=1, evolve_every=0,
            dream_every=0,
        )

    # The process_rejected_plans phase opened a rejection_session and
    # forwarded a non-None session into ``_process_rejected_plans``.
    assert "rejection_session" in received_callers
    assert (
        process_rejected_session_seen
        and process_rejected_session_seen[0] is not None
    )
    assert raising_disconnect.await_count >= 1


# ---------------------------------------------------------------------------
# Always-sessionless scope-gate calls carry their phase route (#4101)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_replan_for_scope_sessionless_routes_implementation_phase(make_agent) -> None:  # type: ignore[no-untyped-def]
    """The scope-gate replan never receives a session from ``implement_plan``,
    so its fallback ``query`` must declare the implementation phase or it
    bypasses ``[sdk] implementation_provider``."""
    agent = make_agent()
    plan = _approved_plan()
    payload = json.dumps({"proposed_changes": ["change, with a test added to verify"]})
    q_mock = AsyncMock(return_value=MockQueryResult(response=payload))
    with patch("maestro.loop.implementation.query", q_mock):
        await agent._replan_for_scope(plan, "Plan-scope gate: ...")

    assert q_mock.await_args.kwargs.get("phase") == "implementation"
    assert q_mock.await_args.kwargs["options"].tools == []  # tool-free (#4127)


@pytest.mark.asyncio
async def test_propose_plan_chain_sessionless_routes_evolution_phase(
    mem_fs: dict[str, str],
) -> None:
    """A sessionless ``propose_plan_chain`` call (*session* is ``None``); the fallback must follow the evolution route every single-use evolution call uses."""
    e, _, _, _ = _make_evolution(mem_fs)
    plan_json = json.dumps({
        "multi_pr": False,
        "title": "One focused change",
        "category": "capability",
        "priority": "capability",
        "rationale": "Fits one PR",
        "proposed_changes": ["Edit maestro/foo.py and add a test to verify it"],
        "acceptance_criteria": ["foo() returns 1"],
        "files_affected": ["maestro/foo.py"],
        "expected_impact": "Forward",
    })
    create = AsyncMock(return_value=_fake_session())
    with (
        patch("maestro.call_policy.create_session", create),
        patch(
            "maestro.call_policy.query_on_session",
            AsyncMock(return_value=MockQueryResult(response=plan_json)),
        ),
        patch("maestro.call_policy.disconnect_session", AsyncMock()),
    ):
        await e.propose_plan_chain("some reflection")

    assert create.await_args.kwargs.get("phase") == "evolution"


# Functions whose fallback ``query`` runs sessionless in every config — reuse
# on or off — so the ``Config.validate`` reuse-off guard never covers them and
# each must name its phase route directly. A closed allowlist of known sites
# (keyed by path + function), not a sweep: it pins these routes, it does not
# discover a newly added always-sessionless call.
_ALWAYS_SESSIONLESS_QUERY_SITES = [
    ("maestro/loop/implementation.py", "_replan_for_scope", "implementation"),
]


def _query_phases(source: str, func_name: str) -> list[object]:
    """Return the ``phase=`` constant of each bare ``query(...)`` call inside
    *func_name* (``None`` when the keyword is absent)."""
    import ast

    phases: list[object] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == func_name:
            for call in ast.walk(node):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "query"
                ):
                    kw = {k.arg: k.value for k in call.keywords}
                    value = kw.get("phase")
                    phases.append(value.value if isinstance(value, ast.Constant) else None)
    return phases


@pytest.mark.parametrize(("path", "func_name", "phase"), _ALWAYS_SESSIONLESS_QUERY_SITES)
def test_always_sessionless_query_sites_carry_phase(
    path: str, func_name: str, phase: str,
) -> None:
    source = (Path(__file__).resolve().parent.parent / path).read_text(encoding="utf-8")
    assert _query_phases(source, func_name) == [phase]


def test_always_sessionless_guard_detects_seeded_missing_phase() -> None:
    """Dropping the ``phase=`` keyword must be caught, so the pin above
    cannot pass vacuously."""
    seeded = (
        "async def _replan_for_scope(self):\n"
        "    result = await query(prompt='p', options=None)\n"
    )
    assert _query_phases(seeded, "_replan_for_scope") == [None]
