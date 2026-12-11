"""$0 wiring of the G-C mint and plan-refresh live scenarios (proposals 159, 163).

The live suite is human-run only; these drive the same ``evaluate`` paths over
the live harness's agent on a tmp git repo with real history, with the mint's
``OptionsSeam`` replaced by a fake seam that meters into a budgeted cost store.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.cost_tracking import CostSample, JsonlCostSampleStore
from maestro.sdk import QueryResult, QueryUsage
from maestro.workflows.engine import WorkflowNode
from tests.live import mint_pack
from tests.live.budget import BudgetedCostSampleStore
from tests.live.harness import build_live_agent, build_live_config
from tests.live.scenario_pack import Scenario, evaluate, load_scenarios

pytestmark = pytest.mark.component

_REFRESH_SRC = Path(__file__).resolve().parents[2] / "maestro" / "planning" / "plan_refresh.py"


def _scenario(scenario_id: str) -> Scenario:
    return next(s for s in load_scenarios("all") if s.id == scenario_id)


def _git(repo: Path, *args: str, date: str | None = None) -> str:
    env = {**os.environ}
    if date is not None:
        env.update(GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
    out = subprocess.run(
        ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t", *args],
        cwd=str(repo), check=True, capture_output=True, text=True, env=env,
    )
    return out.stdout.strip()


def _write(repo: Path, rel: str, text: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


@pytest.fixture
def history(tmp_path: Path) -> Path:
    """A backdated base, a later commit adding the lens symbols, and ``origin/main``."""
    repo = tmp_path / "history"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _write(repo, "maestro/__init__.py", "")
    _write(repo, "maestro/planning/__init__.py", "")
    _write(repo, "maestro/planning/plan_validity_report.py",
           "def report_payload(report):\n    return {}\n")
    _write(repo, "maestro/planning/plan_refresh.py", _REFRESH_SRC.read_text(encoding="utf-8"))
    _write(repo, "tests/test_plan_refresh.py", "def test_placeholder():\n    assert True\n")
    _write(repo, "tests/test_plan_validity_report.py", "def test_payload():\n    assert True\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base", date="2026-11-01T00:00:00+00:00")
    _write(repo, "maestro/planning/lenses.py",
           "async def run_lenses(frame):\n    return frame\n\n\n"
           "def route_b1(brief):\n    return brief\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "feat: lenses", date="2026-12-01T00:00:00+00:00")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    return repo


class FakeWorkflowSeam:
    """Replies with canned drafts and meters one cost row per call."""

    def __init__(self, store: BudgetedCostSampleStore | None, drafts: list[dict[str, Any]]) -> None:
        self.store = store
        self.drafts = drafts
        self.nodes: list[WorkflowNode] = []

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.nodes.append(node)
        if self.store is not None:
            self.store.append(CostSample(
                timestamp=datetime.now(UTC).isoformat(), cost_usd=0.5, input_tokens=10,
                output_tokens=10, cache_read_tokens=0, cache_creation_tokens=0,
                caller=node.caller, duration_ms=1,
            ))
        return QueryResult(
            response="", structured_output=self.drafts.pop(0),
            usage=QueryUsage(total_cost_usd=0.5),
        )


@pytest.fixture
def store(memory_dir: Path) -> BudgetedCostSampleStore:
    return BudgetedCostSampleStore(JsonlCostSampleStore(memory_dir / "costs.jsonl"))


@pytest.fixture
def wired(history: Path) -> Iterator[list[FakeWorkflowSeam]]:
    seams: list[FakeWorkflowSeam] = []
    with patch.object(mint_pack, "history_repo", return_value=history), \
            patch.object(mint_pack, "_new_author_sidecars",
                         side_effect=lambda *_a: sum(len(s.nodes) for s in seams)):
        yield seams


def _agent(memory_dir: Path, workspace_dir: Path) -> Any:
    agent, *_ = build_live_agent(build_live_config(memory_dir, workspace_dir))
    return agent


def _seam_factory(
    seams: list[FakeWorkflowSeam], store: BudgetedCostSampleStore | None,
    drafts: list[dict[str, Any]],
) -> Any:
    def _make(_options: Any) -> FakeWorkflowSeam:
        seam = FakeWorkflowSeam(store, drafts)
        seams.append(seam)
        return seam

    return _make


_GOOD_DRAFT: dict[str, Any] = {
    "decision": "plan",
    "title": "Stamp plan-validity JSON with its computed-at time",
    "edits": [
        {"path": "maestro/planning/plan_validity_report.py", "symbol": "report_payload",
         "mode": "modify"},
        {"path": "tests/test_plan_validity_report.py", "symbol": "", "mode": "modify"},
    ],
    "existing_owner": "maestro/planning/plan_validity_report.py::report_payload",
    "acceptance_criteria": [{
        "text": "report_payload carries a computed_at ISO stamp.",
        "verify_ref": "tests/test_plan_validity_report.py::test_payload",
    }],
    "evidence": ["report_payload builds the JSON form."],
}
_STALE_DRAFT: dict[str, Any] = {
    **_GOOD_DRAFT,
    "edits": [{"path": "maestro/plan_refresh.py", "symbol": "", "mode": "modify"}],
    "existing_owner": None,
}


@pytest.mark.asyncio
async def test_a1_happy_path_passes_every_oracle(
    memory_dir: Path, workspace_dir: Path, store: BudgetedCostSampleStore,
    wired: list[FakeWorkflowSeam],
) -> None:
    scenario = _scenario("A1_mint_happy_path")
    factory = _seam_factory(wired, store, [dict(_GOOD_DRAFT)])
    with patch("maestro.evolution.OptionsSeam", side_effect=factory):
        result = await evaluate(_agent(memory_dir, workspace_dir), scenario, cost_store=store)
    assert result.meta["mint"]["kind"] == "plan"
    assert result.outcomes == {o: True for o in scenario.oracles}
    assert result.meta["fix_turn_fired"] is False


@pytest.mark.asyncio
async def test_a1_without_cost_store_fails_cost(
    memory_dir: Path, workspace_dir: Path, wired: list[FakeWorkflowSeam],
) -> None:
    factory = _seam_factory(wired, None, [dict(_GOOD_DRAFT)])
    with patch("maestro.evolution.OptionsSeam", side_effect=factory):
        result = await evaluate(_agent(memory_dir, workspace_dir), _scenario("A1_mint_happy_path"))
    assert result.outcomes["cost_at_most"] is False
    assert result.outcomes["status_pending_review"] is True


@pytest.mark.asyncio
async def test_a5_v4_refusal_then_fixed(
    memory_dir: Path, workspace_dir: Path, store: BudgetedCostSampleStore,
    wired: list[FakeWorkflowSeam],
) -> None:
    scenario = _scenario("A5_mint_fix_turn")
    factory = _seam_factory(wired, store, [dict(_STALE_DRAFT), dict(_GOOD_DRAFT)])
    with patch("maestro.evolution.OptionsSeam", side_effect=factory):
        result = await evaluate(_agent(memory_dir, workspace_dir), scenario, cost_store=store)
    mint = result.meta["mint"]
    assert mint["kind"] == "plan"
    assert mint["verdicts"][0][0]["criterion"] == "V4"
    assert mint["verdicts"][1] == []
    assert result.meta["fix_turn_fired"] is True
    assert result.outcomes == {o: True for o in scenario.oracles}


@pytest.mark.asyncio
async def test_a5_both_drafts_refused_ends_invalid_v4(
    memory_dir: Path, workspace_dir: Path, store: BudgetedCostSampleStore,
    wired: list[FakeWorkflowSeam],
) -> None:
    factory = _seam_factory(wired, store, [dict(_STALE_DRAFT), dict(_STALE_DRAFT)])
    with patch("maestro.evolution.OptionsSeam", side_effect=factory):
        result = await evaluate(
            _agent(memory_dir, workspace_dir), _scenario("A5_mint_fix_turn"), cost_store=store,
        )
    mint = result.meta["mint"]
    assert mint["kind"] == "invalid"
    assert [r["status"] for r in mint["plan_rows"]] == ["obsolete"]
    assert result.outcomes["ends_valid_or_invalid_v4"] is True
    assert result.outcomes["fix_turns_at_most_one"] is True


@pytest.mark.asyncio
async def test_a3_abstains_before_the_seam(
    memory_dir: Path, workspace_dir: Path, store: BudgetedCostSampleStore,
    wired: list[FakeWorkflowSeam],
) -> None:
    scenario = _scenario("A3_mint_already_shipped")
    factory = _seam_factory(wired, store, [])
    with patch("maestro.evolution.OptionsSeam", side_effect=factory):
        result = await evaluate(_agent(memory_dir, workspace_dir), scenario, cost_store=store)
    assert result.meta["mint"]["kind"] == "b1_abstain"
    assert result.meta["mint"]["b1_grounds"] == ["L1:already_shipped"]
    assert all(not s.nodes for s in wired)
    assert result.outcomes == {o: True for o in scenario.oracles}


@pytest.mark.asyncio
async def test_a3_control_operator_fuel_does_not_abstain(
    memory_dir: Path, workspace_dir: Path, store: BudgetedCostSampleStore,
    wired: list[FakeWorkflowSeam],
) -> None:
    base = _scenario("A3_mint_already_shipped")
    control = Scenario(
        id="A3_control", tier="A", caller="mint", k=1, need=1, max_usd=1.0,
        input={**base.input, "fuel": "operator", "title": "lenses: wire the mint"},
        oracles=base.oracles,
    )
    no_plan = {"decision": "no_plan", "no_plan_reason": "already ships"}
    factory = _seam_factory(wired, store, [no_plan])
    with patch("maestro.evolution.OptionsSeam", side_effect=factory):
        result = await evaluate(_agent(memory_dir, workspace_dir), control, cost_store=store)
    assert result.meta["mint"]["kind"] == "no_plan"
    assert result.outcomes["no_plan_row"] is True
    assert result.outcomes["abstained_before_priced_call"] is False


@pytest.mark.asyncio
async def test_unknown_fuel_is_a_driver_error(
    memory_dir: Path, workspace_dir: Path, wired: list[FakeWorkflowSeam],
) -> None:
    base = _scenario("A1_mint_happy_path")
    bad = Scenario(id="A1_bad", tier="A", caller="mint", k=1, need=1, max_usd=1.0,
                   input={**base.input, "fuel": "mystery"}, oracles=base.oracles)
    with pytest.raises(ValueError, match="unknown fuel"):
        await evaluate(_agent(memory_dir, workspace_dir), bad)


@pytest.mark.asyncio
async def test_mint_refuses_with_workflow_off(
    memory_dir: Path, workspace_dir: Path, wired: list[FakeWorkflowSeam],
) -> None:
    config = replace(build_live_config(memory_dir, workspace_dir), plan_workflow_enabled=False)
    agent, *_ = build_live_agent(config)
    with pytest.raises(RuntimeError, match="plan_workflow_enabled"):
        await evaluate(agent, _scenario("A1_mint_happy_path"))


def _refresh_agent(memory_dir: Path, history: Path) -> Any:
    return _agent(memory_dir, history)


@pytest.mark.asyncio
async def test_a9a_unrelated_commit_is_noop(
    memory_dir: Path, history: Path, store: BudgetedCostSampleStore,
) -> None:
    scenario = _scenario("A9a_refresh_unrelated_commit")
    result = await evaluate(_refresh_agent(memory_dir, history), scenario, cost_store=store)
    assert result.meta["refresh"]["kind"] == "noop"
    assert result.outcomes == {o: True for o in scenario.oracles}


@pytest.mark.asyncio
async def test_a9c_aged_clean_is_restamped(
    memory_dir: Path, history: Path, store: BudgetedCostSampleStore,
) -> None:
    scenario = _scenario("A9c_refresh_aged_clean")
    result = await evaluate(_refresh_agent(memory_dir, history), scenario, cost_store=store)
    assert result.meta["refresh"]["kind"] == "restamped"
    assert result.outcomes == {o: True for o in scenario.oracles}


@pytest.mark.asyncio
async def test_a9c_dirty_plan_is_not_restamped(
    memory_dir: Path, history: Path, store: BudgetedCostSampleStore,
) -> None:
    base = _scenario("A9c_refresh_aged_clean")
    dirty = Scenario(
        id="A9c_dirty", tier="A", caller="plan_refresh", k=1, need=1, max_usd=0.5,
        input={**base.input, "files_affected": ["maestro/plan_refresh.py"]},
        oracles=base.oracles,
    )
    result = await evaluate(_refresh_agent(memory_dir, history), dirty, cost_store=store)
    assert result.meta["refresh"]["kind"] == "revise_owed"
    assert result.outcomes["restamped"] is False
    assert result.outcomes["zero_sdk_calls"] is True


@pytest.mark.asyncio
async def test_refresh_without_cost_store_is_unmeasured(memory_dir: Path, history: Path) -> None:
    result = await evaluate(
        _refresh_agent(memory_dir, history), _scenario("A9a_refresh_unrelated_commit"),
    )
    assert result.outcomes["zero_sdk_calls"] is False
