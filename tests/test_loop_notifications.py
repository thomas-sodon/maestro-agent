"""Tests for loop notification plumbing: the best-effort seam and run_loop wiring."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.agent import MaestroAgent
from maestro.cost_tracking import CostRateSnapshot
from maestro.notifications.base import NotifierTransportError
from tests.support.gap_fuel import stub_evolve_phase

_ZEROED_RATE = CostRateSnapshot(
    window_start="", window_end="", window_seconds=3600,
    total_cost_usd=0, total_input_tokens=0, total_output_tokens=0,
    total_cache_read_tokens=0, total_calls=0, cost_per_hour=0.0,
    cost_per_day=0, cost_per_month=0, tokens_in_per_hour=0,
    tokens_out_per_hour=0, by_caller={},
)


# ---------------------------------------------------------------------------
# _notify_best_effort — the best-effort notification seam
# ---------------------------------------------------------------------------


class TestNotifyBestEffort:
    """Direct tests for ``MaestroAgent._notify_best_effort``."""

    @pytest.mark.asyncio
    async def test_propagates_real_exception(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """A real ``Exception`` from the notifier is a bug and propagates."""
        agent: MaestroAgent = make_agent()
        agent.notifier = AsyncMock()  # type: ignore[assignment]
        agent.notifier.notify = AsyncMock(side_effect=RuntimeError("network"))

        with pytest.raises(RuntimeError, match="network"):
            await agent._notify_best_effort("msg", failure_log="x")

    @pytest.mark.asyncio
    async def test_swallows_cancelled_error(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """A residual SDK-teardown ``CancelledError`` is absorbed."""
        agent: MaestroAgent = make_agent()
        agent.notifier = AsyncMock()  # type: ignore[assignment]
        agent.notifier.notify = AsyncMock(side_effect=asyncio.CancelledError())

        await agent._notify_best_effort("msg", failure_log="x")

        agent.notifier.notify.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_survives_notifier_transport_error(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """A transient ``NotifierTransportError`` is absorbed (issue #3476)."""
        agent: MaestroAgent = make_agent()
        agent.notifier = AsyncMock()  # type: ignore[assignment]
        agent.notifier.notify = AsyncMock(
            side_effect=NotifierTransportError("timed out"),
        )

        await agent._notify_best_effort("msg", failure_log="x")

        agent.notifier.notify.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_passes_parse_mode_through(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """``parse_mode`` reaches ``Notifier.notify`` unchanged."""
        agent: MaestroAgent = make_agent()
        agent.notifier = AsyncMock()  # type: ignore[assignment]

        await agent._notify_best_effort(
            "msg", parse_mode="HTML", failure_log="x",
        )

        agent.notifier.notify.assert_awaited_once()
        assert agent.notifier.notify.call_args.kwargs["parse_mode"] == "HTML"


# ---------------------------------------------------------------------------
# _phase_will_run — gate helper unit tests
# ---------------------------------------------------------------------------


class TestPhaseWillRun:
    """Direct tests for the gate helper that drives phase-body execution."""

    def test_unknown_phase_defaults_to_run(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """Defensive default — unknown phase names return True so a newly
        added gated phase that lacks an entry here surfaces noisily rather
        than being silently skipped."""
        agent: MaestroAgent = make_agent()
        assert agent._phase_will_run(
            "nonexistent_phase",
            iteration=1, smoke=False, first_iteration_after_restart=True,
            task_every=0, evolve_every=999, dream_every=10,
            audit_self_every=0,
        ) is True

    @pytest.mark.parametrize(
        "phase,expected_when_throttled",
        [
            # Gated — return False under throttle.
            ("implement_approved_plans", False),
            ("process_rejected_plans", False),
            ("evolve", False),
            # Ungated — keep their base return value under throttle.
            # ``dream`` is zero-SDK since proposal 149 Step 5.
            ("dream", True),
            ("ensure_main_branch", True),
            ("check_contributions", True),
            ("process_messages", True),
            ("check_merged_plans", True),
            ("tend_evolution_prs", True),
        ],
    )
    def test_budget_throttle_gates_only_heavy_llm_phases(  # type: ignore[no-untyped-def]
        self, make_agent, phase, expected_when_throttled,
    ) -> None:
        """During a burn-rate throttle, the heavy LLM phases are silently skipped while messaging, merge-checks,
        and tend-PRs keep running (zero-SDK-cost or intentionally responsive)."""
        agent: MaestroAgent = make_agent()
        agent._budget_throttle_entered_at = "2026-04-24T00:00:00+00:00"
        assert agent.budget_throttle_active is True
        assert (
            agent._phase_will_run(
                phase,
                iteration=10, smoke=False, first_iteration_after_restart=True,
                task_every=1, evolve_every=1, dream_every=1,
                audit_self_every=1,
            )
            is expected_when_throttled
        )

    def test_gate_is_throttle_scoped(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """Without the throttle flag set, gated phases return their base
        values — proving the gate is genuinely throttle-scoped and not
        blanket-hardcoded off."""
        agent: MaestroAgent = make_agent()
        agent._budget_throttle_entered_at = None
        assert agent.budget_throttle_active is False
        for phase in (
            "implement_approved_plans",
            "process_rejected_plans",
            "evolve",
            "dream",
        ):
            assert (
                agent._phase_will_run(
                    phase,
                    iteration=10, smoke=False,
                    first_iteration_after_restart=True,
                    task_every=1, evolve_every=1, dream_every=1,
                    audit_self_every=1,
                )
                is True
            ), f"{phase} should run when throttle inactive"

    def test_respond_to_messages_runs_under_throttle(  # type: ignore[no-untyped-def]
        self, make_agent,
    ) -> None:
        """``respond_to_messages`` is intentionally not in the gated set —
        Maestro stays responsive to Thomas during throttle."""
        agent: MaestroAgent = make_agent()
        agent._iter_reply_context = "msg"
        agent._budget_throttle_entered_at = "2026-04-24T00:00:00+00:00"
        assert agent.budget_throttle_active is True
        assert agent._phase_will_run(
            "respond_to_messages",
            iteration=10, smoke=False, first_iteration_after_restart=True,
            task_every=1, evolve_every=1, dream_every=1,
            audit_self_every=1,
        ) is True

    def test_smoke_mode_blocks_non_gated_phase_even_if_throttle_flag_set(  # type: ignore[no-untyped-def]
        self, make_agent,
    ) -> None:
        """Defence-in-depth: ``_compute_budget_throttle_multiplier`` never
        sets the throttle flag in smoke, but if the flag were somehow set
        the smoke gate still wins. Targets ``check_merged_plans`` — a phase
        *not* in ``_BUDGET_GATED_PHASES`` — so the throttle early-return at
        the top of ``_phase_will_run`` cannot fire and the smoke gate is the
        only path that can return ``False`` under this setup. The contrast
        assertion (``smoke=False``) proves the phase would otherwise run."""
        agent: MaestroAgent = make_agent()
        agent._budget_throttle_entered_at = "2026-04-24T00:00:00+00:00"
        assert agent._phase_will_run(
            "check_merged_plans",
            iteration=1, smoke=True, first_iteration_after_restart=True,
            task_every=1, evolve_every=1, dream_every=1,
            audit_self_every=1,
        ) is False
        assert agent._phase_will_run(
            "check_merged_plans",
            iteration=1, smoke=False, first_iteration_after_restart=True,
            task_every=1, evolve_every=1, dream_every=1,
            audit_self_every=1,
        ) is True


# ---------------------------------------------------------------------------
# run_loop integration
# ---------------------------------------------------------------------------


def _prep_loop_agent(agent: MaestroAgent) -> MaestroAgent:
    """Stub out heavy loop phases so run_loop completes quickly."""
    agent._install_signal_handlers = MagicMock()  # type: ignore[method-assign]
    agent._write_pid_file = MagicMock()  # type: ignore[method-assign]
    agent.contributions.check_for_contributions = MagicMock()  # type: ignore[method-assign]
    agent._implement_approved_plans = AsyncMock()  # type: ignore[method-assign]
    stub_evolve_phase(agent, AsyncMock())
    agent.shutdown = AsyncMock()  # type: ignore[method-assign]
    agent.notifier = AsyncMock()  # type: ignore[assignment]
    return agent


class TestRunLoopNotifications:
    """End-to-end tests for notifications in run_loop."""

    @pytest.mark.asyncio
    async def test_run_loop_sends_no_iteration_start_message(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """No iteration-start status ping is sent (operator request 2026-11-27)."""
        agent = _prep_loop_agent(make_agent())

        with patch("maestro.loop.lifecycle.build_cost_rates", return_value=_ZEROED_RATE):
            await agent.run_loop(
                interval=0, max_iters=2, task_every=0, evolve_every=999,
            )

        messages = [str(c.args[0]) for c in agent.notifier.notify.call_args_list]
        starting = [m for m in messages if "— Starting" in m or "<b>Iter " in m]
        assert starting == []

    @pytest.mark.asyncio
    async def test_runs_phase_body_when_gate_passes(self, make_agent) -> None:  # type: ignore[no-untyped-def]
        """When the gate fires, the phase body runs."""
        agent = _prep_loop_agent(make_agent())

        with patch("maestro.loop.lifecycle.build_cost_rates", return_value=_ZEROED_RATE):
            await agent.run_loop(
                interval=0, max_iters=1, task_every=0, evolve_every=1,
            )

        agent._evolve_with_fuel.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_sdk_iteration_marker_precedes_iteration_calls(  # type: ignore[no-untyped-def]
        self, make_agent, caplog,
    ) -> None:
        """The ``SDK iteration: iter=N`` marker is logged *before* the
        iteration's phases run, not after them (regression for #431).

        The marker delimits SDK-call log lines for a between-markers
        consumer, so it must precede the calls it groups. A phase that
        runs during the iteration logs a sentinel ``SDK call:`` line; the
        ``iter=1`` marker must appear before it. Pre-fix the marker was
        emitted at end-of-iteration, after the phases, so this ordering
        assertion failed.
        """
        agent = _prep_loop_agent(make_agent())

        async def _contemplate_logs_call(*args: object, **kwargs: object) -> str:
            logging.getLogger("maestro").info(
                "SDK call: caller=contemplate tokens_in=1 tokens_out=1",
            )
            return "reflection"

        agent._process_messages = AsyncMock(  # type: ignore[method-assign]
            side_effect=_contemplate_logs_call,
        )

        with caplog.at_level(logging.INFO, logger="maestro"), \
             patch("maestro.loop.lifecycle.build_cost_rates", return_value=_ZEROED_RATE):
            await agent.run_loop(
                interval=0, max_iters=1, task_every=0, evolve_every=999,
            )

        messages = [r.getMessage() for r in caplog.records]
        marker_idx = next(
            i for i, m in enumerate(messages) if m == "SDK iteration: iter=1"
        )
        call_idx = next(
            i for i, m in enumerate(messages)
            if m.startswith("SDK call: caller=contemplate")
        )
        assert marker_idx < call_idx
