"""Shared builders for the plan lineage tests (proposal 164)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from maestro.config import Config
from maestro.evolution_fuel import GapContextInputs
from maestro.memory import EvolutionPlan
from maestro.planning import plan_lineage as pl
from maestro.planning.evidence_tools import EvidenceSources
from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_workflow import MintEvidence, run_mint
from maestro.sdk import QueryResult
from maestro.tree_retrieval import TreeView
from maestro.workflows.citations import CitationContext
from maestro.workflows.engine import WorkflowNode
from tests.test_mint_b1_park import FakeCommits, FakeLog


def plan_row(
    plan_id: str,
    status: str = "rejected",
    *,
    created: str = "2026-01-01",
    issue: int | None = 9,
    title: str = "t",
    changes: list[str] | None = None,
    files: list[str] | None = None,
    edits: list[PlanEdit] | None = None,
    parent: str | None = None,
    rejection: str | None = None,
    obsolete: str | None = None,
    failure: str | None = None,
) -> EvolutionPlan:
    """One plan ledger row, by default a human rejection on gap #9."""
    plan = EvolutionPlan(
        plan_id=plan_id, title=title, category="capability", rationale="r",
        proposed_changes=changes or [], files_affected=files or [], expected_impact="e",
        issue_number=issue, status=status,  # type: ignore[arg-type]
        created_at=created,
    )
    plan.edits = edits
    plan.parent_plan_id = parent
    plan.rejection_reason = rejection
    plan.obsolete_reason = obsolete
    plan.last_failure_reason = failure
    return plan


class PlanStore:
    """An in-memory plan ledger satisfying the lens and citation readers."""

    def __init__(self, plans: list[EvolutionPlan]) -> None:
        self.plans = plans

    def get_all_plans(self) -> list[EvolutionPlan]:
        return self.plans

    def get_plan(self, plan_id: str) -> EvolutionPlan | None:
        return next((p for p in self.plans if p.plan_id == plan_id), None)

    def read_version_records(self, n: int = 30) -> list[Any]:
        return []


class Seam:
    """A workflow seam replying with each queued draft in turn."""

    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.nodes: list[WorkflowNode] = []

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.nodes.append(node)
        return QueryResult(response="", structured_output=self.replies.pop(0))


def lineage_evidence(
    tree: TreeView,
    plans: list[EvolutionPlan],
    *,
    invited: Callable[[], bool] = lambda: False,
    gate: bool = True,
) -> MintEvidence:
    """Mint evidence over *plans*, with a ``PlanLineage`` unless *gate* is off."""
    store = PlanStore(plans)
    lineage = pl.PlanLineage(store.get_all_plans) if gate else None
    return MintEvidence(
        sources=EvidenceSources(
            tree=tree, log=FakeLog(), commits=FakeCommits(), plans=store,
            versions=store, config=Config(),
        ),
        ctx=CitationContext(tree=tree, plans=store, commits=FakeCommits()),
        lineage_gate=lineage, invited=invited,
    )


async def mint(fuel: Any, seam: Seam, evidence: MintEvidence, validate: Any = None) -> Any:
    """``run_mint`` over *seam*, every draft becoming pending plan ``new``."""
    return await run_mint(
        fuel, GapContextInputs(), seam=seam, throttled=lambda: False,
        to_plan=lambda d: plan_row("new", "pending_review", title=str(d.get("title", ""))),
        validate=validate or (lambda _p: None), evidence=evidence,
    )
