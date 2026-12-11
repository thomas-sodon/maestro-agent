"""What proposal 161 step 4 left behind outside its lane, pinned until removed.

* ``self_review_own_session_enabled`` defaults on and ``Config.validate``
  refuses false, but ``evolution_quality.self_review`` still carries its
  pre-flag stateless ``query`` arm (a reported follow-up). The arm is reachable
  only by mutating the field after validation; this pins that it still runs at
  the review tier on the implementation phase, so its eventual deletion is a
  visible change.
* Slot B is never opened any more, so asking the agent for slot B's saved
  session id fails loud instead of resuming a stale evolution session.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution_quality
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from tests.conftest import MockQueryResult

_DIR = Path("/fake/canary_residue")


def _engine() -> EvolutionEngine:
    c = Consciousness(_DIR)
    c.load_self_model()
    return EvolutionEngine(
        Memory(_DIR), c, Journal(_DIR), NullNotifier(),
        issues=IssueTracker(github_repo=None), config=Config(),
    )


def _plan() -> EvolutionPlan:
    return EvolutionPlan(
        plan_id="p1", title="t", category="capability", rationale="r",
        proposed_changes=["x"], files_affected=["f.py"], expected_impact="t",
        status="approved", created_at="2025-01-01T00:00:00Z",
    )


@pytest.mark.asyncio
async def test_mutated_off_arm_runs_bare_query_at_review_tier(
    mem_fs: dict[str, str],
) -> None:
    e = _engine()
    e._config = Config(self_review_max_rounds=1)
    e._config.self_review_own_session_enabled = False
    vcs = MagicMock()
    vcs.get_head_hash.return_value = "abc"
    vcs.get_diff.return_value = "diff --git a/x b/x\n+x = 1"
    e._vcs = vcs
    single = AsyncMock()
    with (
        patch.object(e, "_find_uncalled_symbols", return_value=[]),
        patch.object(evolution_quality, "single_use_call", single),
        patch.object(
            evolution_quality, "query",
            AsyncMock(return_value=MockQueryResult(response="LGTM")),
        ) as bare,
    ):
        assert await e.self_review(_plan(), base_hash="base") is True

    single.assert_not_called()
    bare.assert_awaited_once()
    kwargs = bare.call_args.kwargs
    assert kwargs["phase"] == "implementation"
    assert kwargs["options"].caller == "self_review"
    assert kwargs["options"].effort == "high"


