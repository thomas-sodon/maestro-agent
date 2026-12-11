"""$0 flows for the re-homed reply and deploy smoke (proposal 169 Step 8)."""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from tests.component.conftest import write_self_model
from tests.component.sdk_mock import SDKMock
from tests.live.harness import build_live_agent, build_live_config
from tests.live.scenario_pack import evaluate, load_scenarios

pytestmark = pytest.mark.component


@pytest.mark.asyncio
async def test_b4_reply_threads_to_the_question(memory_dir: Path, workspace_dir: Path) -> None:
    agent, *_ = build_live_agent(build_live_config(memory_dir, workspace_dir))
    scenario = next(s for s in load_scenarios("all") if s.id == "B4_respond_to_messages")
    sdk = SDKMock().then("HELIOTROPE. I would first check whether it already landed.")
    with sdk.patch("maestro.agent"):
        result = await evaluate(agent, scenario)
    assert set(result.outcomes) == set(scenario.oracles)
    # The new oracle leaves its siblings unchanged; ``reply_tool_free`` is
    # False only because the mocked seam writes no transcript sidecar.
    assert result.outcomes == {
        "reply_saved": True,
        "reply_notified": True,
        "reply_cites_token": True,
        "reply_tool_free": False,
        "feedback_folded": True,
        "reply_threaded": True,
    }


@pytest.mark.asyncio
async def test_smoke_iteration_makes_exactly_one_probe_call(make_agent, memory_dir) -> None:  # type: ignore[no-untyped-def]
    write_self_model(memory_dir)
    agent, _ch, _vcs = make_agent()
    sdk = SDKMock().then("OK")

    async def _on_session(_session: Any, prompt: str, **kwargs: Any) -> Any:
        return await sdk.mock(prompt=prompt, **kwargs)

    extras = {
        "maestro.agent.create_session": AsyncMock(return_value=MagicMock()),
        "maestro.agent.query_on_session": _on_session,
        "maestro.agent.disconnect_session": AsyncMock(),
    }
    with sdk.patch("maestro.agent", extras=extras), \
         patch.object(agent, "_install_signal_handlers"):
        await agent.run_loop(interval=0, max_iters=1, evolve_every=10, smoke=True)
    sdk.assert_all_consumed()
    assert sdk.call_count == 1
    assert sdk.calls[0].kwargs["caller"] == "smoke_probe"
