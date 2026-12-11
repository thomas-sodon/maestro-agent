"""Plan lineage end to end: evolve_with_fuel through the real mint (proposal 164).

These drive ``self_health.evolve_with_fuel`` into the real
``EvolutionEngine.mint_gap_plan`` and ``run_mint`` over a ``mem_fs`` plan
ledger, with :class:`~tests.support.workflow_seam_fake.FakeWorkflowSeam` in
place of the priced seam: a twice-rejected gap still reaches the author with
its priors, and an ``answers_prior`` refusal shows the draft's own priors in
the fix turn.
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.evolution_fuel import EvolutionFuel, FuelSelection
from maestro.loop import self_health
from maestro.memory import EvolutionPlan, Memory
from maestro.planning import plan_lineage as pl
from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_workflow import MintVerdict
from maestro.sdk import QueryResult
from maestro.tree_retrieval import TreeView
from tests._lineage_fixtures import Seam, lineage_evidence, mint, plan_row
from tests.support.gap_fuel import make_fuel
from tests.support.workflow_seam_fake import FakeWorkflowSeam
from tests.test_mint_b1_park import MOD, FakeCommits, FakeLog

AGENT = Path("/fake/agent")
DETECTOR = "maestro:source_budget:maestro/agent.py"
DRAFT_EDIT = {"path": "maestro/mod.py", "symbol": "target_fn", "mode": "modify"}


class _Vcs(FakeLog, FakeCommits):
    def tracked_paths(self) -> frozenset[str]:
        return frozenset({"maestro/mod.py"})


def _rejected(plan_id: str, *, issue: int | None = 42, edits: list[PlanEdit] | None = None) -> EvolutionPlan:
    return plan_row(plan_id, issue=issue, title=f"Title {plan_id}", edits=edits, rejection="no")


def _gate_rows(mem_fs: dict[str, str]) -> list[dict[str, Any]]:
    text = mem_fs.get(str(AGENT / "gate_activations.jsonl"), "")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def _author(**extra: Any) -> QueryResult:
    draft = {
        "decision": "plan", "title": "Touch target_fn", "category": "capability",
        "rationale": "r", "proposed_changes": ["edit target_fn"],
        "files_affected": ["maestro/mod.py"], "expected_impact": "e",
        "acceptance_criteria": ["target_fn returns its name"], "edits": [DRAFT_EDIT],
        "verify_refs": [], "answers_prior": [], **extra,
    }
    return QueryResult(response="", structured_output=draft)


@pytest.fixture
def agent(make_agent: Any, mem_fs: dict[str, str]) -> Iterator[Any]:
    mem_fs[str(AGENT / "maestro/mod.py")] = MOD
    agent = make_agent()
    agent.config.plan_workflow_enabled = True
    agent.config.plan_lineage_enabled = True
    agent.evolution._config.plan_workflow_enabled = True
    agent.evolution._config.plan_lineage_enabled = True
    agent.evolution._vcs = _Vcs()
    agent.issues = MagicMock()
    agent.issues.add_label.return_value = True
    agent.issues.comment.return_value = True
    agent._pending_gap_asks = []
    with patch.object(Path, "is_dir", lambda self: str(self) == str(AGENT)):
        yield agent


async def _evolve(
    agent: Any, fuel: EvolutionFuel, seam: FakeWorkflowSeam,
) -> tuple[MagicMock, MagicMock]:
    with (
        patch.object(evolution_module, "OptionsSeam", return_value=seam),
        patch.object(self_health, "build_gap_store"),
        patch.object(self_health, "gap_parked_this_episode", return_value=False),
        patch.object(self_health, "pin_gap_plan"),
        patch.object(self_health, "_gap_invited", return_value=False),
        patch.object(agent.evolution._notifier, "notify_plan_for_review") as notify,
        patch.object(Memory, "get_all_plans", autospec=True, side_effect=Memory.get_all_plans) as reads,
    ):
        await self_health.evolve_with_fuel(agent, FuelSelection(selected=fuel), None)
    return notify, reads


def _seed(agent: Any, plans: list[EvolutionPlan]) -> None:
    for plan in plans:
        agent.evolution._memory.save_evolution_plan(plan)


# ── no closure: a rejected gap reaches the author ────────────────────────────


@pytest.mark.asyncio
@pytest.mark.parametrize("fuel_class", [4, 3])
async def test_twice_rejected_gap_reaches_author(
    agent: Any, mem_fs: dict[str, str], fuel_class: int,
) -> None:
    _seed(agent, [_rejected("rej1"), _rejected("rej2")])
    prompts: list[str] = []
    seam = FakeWorkflowSeam(
        {"author": _author(answers_prior=["rej1: a", "rej2: b"])},
        on_call=lambda node: prompts.append(node.prompt),
    )
    fuel = dataclasses.replace(make_fuel(42, owner_id=DETECTOR), fuel_class=fuel_class)
    await _evolve(agent, fuel, seam)
    assert seam.started[0] == "author"
    assert pl.LINEAGE_PRIORS_MARKER in prompts[0]
    assert all(
        (r["gate"], r["action"]) != ("plan_lineage", "refused") for r in _gate_rows(mem_fs)
    )
    events = mem_fs.get(str(AGENT / "events.jsonl"), "")
    assert "plan_lineage:refused" not in events


@pytest.mark.asyncio
async def test_flag_off_reads_no_lineage(agent: Any, mem_fs: dict[str, str]) -> None:
    _seed(agent, [_rejected("rej1"), _rejected("rej2")])
    agent.evolution._config.plan_lineage_enabled = False
    seam = FakeWorkflowSeam({"author": _author()})
    with patch.object(evolution_module, "PlanLineage") as spy:
        await _evolve(agent, make_fuel(42), seam)
    spy.assert_not_called()
    assert all(r["gate"] != "plan_lineage" for r in _gate_rows(mem_fs))


# ── review fixes: draft priors ───────────────────────────────────────────────


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    root = Path("/fake/repo")
    mem_fs[str(root / "maestro/mod.py")] = MOD
    with patch.object(Path, "is_dir", lambda self: str(self) == str(root)):
        yield TreeView(root=root, tracked=frozenset({"maestro/mod.py"}))


SYM_DRAFT = {"decision": "plan", "title": "x", "edits": [{"path": "maestro/x.py", "symbol": "f"}]}


@pytest.mark.asyncio
async def test_answers_prior_fix_turn_shows_draft_priors(tree: TreeView) -> None:
    priors = [plan_row("f1", "failed", issue=None, edits=[PlanEdit("maestro/x.py", "f")], failure="boom")]
    draft = {**SYM_DRAFT}
    seam = Seam(draft, {**draft, "answers_prior": ["f1: guarded now"]})
    evidence = lineage_evidence(tree, priors, invited=MagicMock(return_value=False))
    out = await mint(make_fuel(9), seam, evidence)
    assert out.verdict is MintVerdict.PLAN
    assert out.fix_turns == 1
    assert pl.LINEAGE_PRIORS_MARKER not in seam.nodes[0].prompt
    fix = seam.nodes[1].prompt
    assert "[invalid:V3:answers_prior]" in fix
    assert pl.LINEAGE_PRIORS_MARKER in fix
    assert "f1: (failed) boom" in fix
