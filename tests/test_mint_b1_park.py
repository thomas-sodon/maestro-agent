"""The mint's M2/B1 wiring and the park of an abstained gap (proposal 163)."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.evolution_fuel import (
    GAP_CONTEXT_CAPS,
    NEEDS_DECISION_LABEL,
    EvolutionFuel,
    FuelSelection,
    GapContextInputs,
    TrippedGap,
    format_gap_decision_ask,
    gap_invited_this_episode,
    open_gap_issue,
    park_abstained_gap,
    select_evolution_fuel,
)
from maestro.gap_store import GapStore, build_gap_store
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.loop import self_health
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.planning.evidence_tools import EvidenceSources
from maestro.planning.lenses import (
    B1Abstention,
    RouteVerdict,
)
from maestro.planning.plan_workflow import MintEvidence, MintOutcome, MintVerdict, run_mint
from maestro.sdk import QueryResult
from maestro.tree_retrieval import TreeView
from maestro.vcs import GitLogSearch, IssueClosure, LogSearchHit, NounSearch
from maestro.workflows.citations import CitationContext
from maestro.workflows.engine import WorkflowNode
from tests._mint_fixtures import CREATED, INCIDENT_REASON, SHIPPED_BODY
from tests._mint_fixtures import abstention as _abstention
from tests._mint_fixtures import mint_fuel as _fuel
from tests.component.mock_vcs import MockCodeHost
from tests.component.sdk_mock import SDKMock

NOW = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)
ROOT = Path("/fake/repo")
MOD = "def target_fn():\n    return 'target_fn'\n"
OWNER = "maestro:source_budget:maestro/agent.py"


# ── park_abstained_gap ───────────────────────────────────────────────────────


def _tracker(*, label: bool = True, comment: bool = True) -> MagicMock:
    tracker = MagicMock()
    tracker.add_label.return_value = label
    tracker.comment.return_value = comment
    return tracker


def test_park_label_failure_does_nothing_else() -> None:
    tracker, journal = _tracker(label=False), MagicMock()
    assert park_abstained_gap(5, "B1", "x", tracker=tracker, journal=journal) is None
    tracker.add_label.assert_called_once_with(5, NEEDS_DECISION_LABEL)
    tracker.comment.assert_not_called()
    journal.record_event.assert_not_called()


def test_park_comments_once_and_records_event() -> None:
    tracker, journal = _tracker(), MagicMock()
    grounds = "\n".join([f"already_shipped: sha{i}, target_fn" for i in range(13)] + ["y" * 400])
    trip = park_abstained_gap(5, "B1", grounds, tracker=tracker, journal=journal)
    assert trip == TrippedGap(5, 0)
    tracker.comment.assert_called_once()
    body = tracker.comment.call_args.args[1]
    assert "step B1" in body
    assert "already_shipped: sha0, target_fn" in body
    assert "already_shipped: sha12" not in body
    assert "[+2 more]" in body
    assert "reply 'build'" in body
    assert "add detail" in body
    assert "`gap:*`" in body
    assert "remove `needs-decision`" in body
    event = journal.record_event.call_args.args[0]
    assert event.startswith("gap-abstained #5: abstained at B1 (already_shipped: sha0")
    assert len(event) < 60 + GAP_CONTEXT_CAPS["evidence_brief"].chars


def test_park_comment_failure_is_journalled() -> None:
    tracker, journal = _tracker(comment=False), MagicMock()
    assert park_abstained_gap(5, "M3", "", tracker=tracker, journal=journal) == TrippedGap(5, 0)
    contents = [c.args[0] for c in journal.record_event.call_args_list]
    assert contents[0].startswith("gap-abstain-comment-failed #5")
    assert contents[1] == "gap-abstained #5: abstained at M3 ((no detail))"


def test_ask_wording_for_an_abstention() -> None:
    ask = format_gap_decision_ask(5, "https://x", attempts=0)
    assert "abstained from planning gap issue 5" in ask
    assert "spent its plan attempts" not in ask
    assert "spent its plan attempts" in format_gap_decision_ask(5, "https://x", attempts=2)


# ── gap_invited_this_episode and the second tick ──────────────────────────────

_STORES: list[GapStore] = []


@pytest.fixture(autouse=True)
def _close_stores() -> Iterator[None]:
    yield
    while _STORES:
        _STORES.pop().close()


def _store() -> GapStore:
    config = MagicMock()
    config.memory_dir = Path("/fake/mem")
    store = build_gap_store(config, connection=sqlite3.connect(":memory:"))
    _STORES.append(store)
    return store


class _Host(MockCodeHost):
    def create_issue(self, title: str, body: str, labels: list[str] | None = None) -> int | None:
        number = super().create_issue(title, body, labels)
        if number is not None:
            self.issues.append({
                "number": number, "title": title, "body": body, "labels": list(labels or []),
                "state": "open", "createdAt": "2026-10-01T00:00:00Z",
            })
        return number


def _rig() -> tuple[_Host, IssueTracker, GapStore, int]:
    host = _Host()
    tracker = IssueTracker("o/r", code_host=host)
    store = _store()
    result = open_gap_issue(
        OWNER, "detector", "agent.py is over budget", "scan:1", untrusted_input=False,
        tracker=tracker, store=store, operator_logins=("Thomas",), now=NOW,
    )
    assert result.issue_number is not None
    return host, tracker, store, result.issue_number


def _journal(*events: tuple[str, str]) -> MagicMock:
    journal = MagicMock()
    journal.read_events_by_type.return_value = [
        MagicMock(content=c, timestamp=t) for c, t in events
    ]
    return journal


def _invited(journal: MagicMock, n: int, store: GapStore, tracker: Any) -> bool | str:
    return gap_invited_this_episode(
        journal, n, store=store, tracker=tracker, operator_logins=("Thomas", ""),
        own_login="Maestro-Bot",
    )


def _removed(tracker: MagicMock, actor: str, at: str = "2026-10-14T13:00:00Z") -> None:
    tracker.label_removed_at.return_value = MagicMock(readable=True, at=at, actor=actor)


def test_invited_needs_park_and_recorded_decision(mem_fs: dict[str, str]) -> None:
    host, tracker, store, n = _rig()
    removals = MagicMock()
    _removed(removals, "thomas")
    assert _invited(_journal(), n, store, removals) is False
    parked = _journal((f"gap-abstained #{n}: abstained at B1 (x)", NOW.isoformat()))
    assert _invited(parked, n, store, removals) is True
    # An unrecorded own-login removal (a task session's gh issue edit) invites nothing.
    _removed(removals, "maestro-bot")
    assert _invited(parked, n, store, removals) is False
    # ... unless Maestro's own 'build' row corroborates it.
    built = _journal(
        (f"gap-abstained #{n}: abstained at B1 (x)", NOW.isoformat()),
        (
            f"gap-decision #{n}: build (reply m1) — {NEEDS_DECISION_LABEL} removed; "
            "the attempt count restarts",
            "2026-10-14T13:00:00+00:00",
        ),
    )
    assert _invited(built, n, store, removals) is True
    _removed(removals, "stranger")
    assert _invited(parked, n, store, removals) is False
    removals.label_removed_at.return_value = None
    assert _invited(parked, n, store, removals) is False
    removals.label_removed_at.return_value = MagicMock(readable=False)
    assert _invited(parked, n, store, removals) == "unread"
    _removed(removals, "thomas")
    host.issues[0]["state"] = "closed"
    host.issue_closures[n] = IssueClosure("maestro-bot", via_commit=False)
    reopened = open_gap_issue(
        OWNER, "detector", "again", "scan:2", untrusted_input=False, tracker=tracker,
        store=store, operator_logins=("Thomas",), now=NOW,
    )
    assert reopened.outcome == "reopened"
    old = _journal((f"gap-abstained #{n}: abstained at B1 (x)", "2026-10-05T00:00:00+00:00"))
    assert _invited(old, n, store, removals) is False


def test_parked_gap_is_not_reselected(mem_fs: dict[str, str]) -> None:
    _host, tracker, store, n = _rig()
    trip = park_abstained_gap(n, "B1", "already_shipped: x", tracker=tracker, journal=MagicMock())
    assert trip == TrippedGap(n, 0)
    selection = select_evolution_fuel(
        NOW, tracker=tracker, store=store, operator_logins=("Thomas",), journal=_journal(),
        plans=[], max_attempts=2, own_login="maestro-bot",
    )
    assert selection.selected is None
    assert selection.skipped == ((n, "needs-decision"),)


# ── run_mint with evidence ───────────────────────────────────────────────────


class FakeLog:
    def git_log_search(self, nouns: Any, **_kw: Any) -> GitLogSearch:
        hit = LogSearchHit("a" * 40, CREATED, "s")
        return GitLogSearch((NounSearch(nouns[0], "searched", (hit,)),))


class FakeCommits:
    def commit_exists(self, sha: str) -> bool:
        return True

    def show_path(self, sha: str, path: str) -> str | None:
        return MOD


class FakeMemory:
    def get_all_plans(self) -> list[EvolutionPlan]:
        return []

    def get_plan(self, plan_id: str) -> EvolutionPlan | None:
        return None

    def read_version_records(self, n: int = 30) -> list[Any]:
        return []


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    mem_fs[str(ROOT / "maestro/mod.py")] = MOD
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset({"maestro/mod.py"}))


def _evidence(tree: TreeView, invited: bool = False) -> MintEvidence:
    memory = FakeMemory()
    return MintEvidence(
        sources=EvidenceSources(
            tree=tree, log=FakeLog(), commits=FakeCommits(), plans=memory,
            versions=memory, config=Config(),
        ),
        ctx=CitationContext(tree=tree, plans=memory, commits=FakeCommits()),
        invited=lambda: invited,
    )


class FakeSeam:
    def __init__(self, *replies: Any) -> None:
        self.replies = list(replies)
        self.nodes: list[WorkflowNode] = []

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.nodes.append(node)
        return QueryResult(response="", structured_output=self.replies.pop(0))


NO_PLAN = {"decision": "no_plan", "no_plan_reason": "fine"}


async def _run(fuel: EvolutionFuel, seam: FakeSeam, evidence: MintEvidence) -> Any:
    return await run_mint(
        fuel, GapContextInputs(), seam=seam, throttled=lambda: False,
        to_plan=MagicMock(), validate=MagicMock(), evidence=evidence,
    )


@pytest.mark.asyncio
async def test_detector_gap_abstains_at_b1(tree: TreeView) -> None:
    seam = FakeSeam()
    out = await _run(_fuel(4, SHIPPED_BODY), seam, _evidence(tree))
    assert isinstance(out, B1Abstention)
    assert out.route.verdict is RouteVerdict.ABSTAIN
    assert seam.nodes == []


@pytest.mark.asyncio
async def test_invited_detector_gap_proceeds(tree: TreeView) -> None:
    seam = FakeSeam(NO_PLAN)
    out = await _run(_fuel(4, SHIPPED_BODY), seam, _evidence(tree, invited=True))
    assert isinstance(out, MintOutcome)
    assert len(seam.nodes) == 1


@pytest.mark.asyncio
async def test_operator_gap_carries_brief(tree: TreeView) -> None:
    seam = FakeSeam(NO_PLAN)
    out = await _run(_fuel(2, SHIPPED_BODY), seam, _evidence(tree))
    assert isinstance(out, MintOutcome)
    assert len(seam.nodes) == 1
    assert "Evidence brief:" in seam.nodes[0].prompt
    assert "L1 already_shipped [verified]" in seam.nodes[0].prompt


@pytest.mark.asyncio
async def test_empty_brief_renders_none(tree: TreeView) -> None:
    seam = FakeSeam(NO_PLAN)
    await _run(_fuel(2, "Please make the planner remember earlier rejected plans better."), seam, _evidence(tree))
    prompt = seam.nodes[0].prompt
    brief = prompt[prompt.index("Evidence brief:"):]
    assert "(none)" in brief


@pytest.mark.asyncio
async def test_invited_vague_operator_gap_reaches_author(tree: TreeView) -> None:
    vague = await _run(_fuel(2, ""), FakeSeam(), _evidence(tree))
    assert vague.abstention == "needs_human"
    seam = FakeSeam(NO_PLAN)
    out = await _run(_fuel(2, ""), seam, _evidence(tree, invited=True))
    assert out.verdict is MintVerdict.NO_PLAN
    assert len(seam.nodes) == 1


# ── EvolutionEngine.mint_gap_plan ────────────────────────────────────────────

MEM = Path("/fake/mint/mem")
REPO = Path("/fake/mint/repo")


@pytest.mark.asyncio
async def test_engine_builds_evidence_and_returns_abstention(mem_fs: dict[str, str]) -> None:
    vcs = MagicMock()
    tracked = frozenset({"maestro/mod.py"})
    vcs.tracked_paths.return_value = tracked
    consciousness = Consciousness(MEM)
    consciousness.load_self_model()
    config = Config(memory_dir=MEM, workspace=REPO)
    engine = EvolutionEngine(
        Memory(MEM), consciousness, Journal(MEM), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="o/r", config=config, vcs=vcs,
    )
    abstention = _abstention()
    run = AsyncMock(return_value=abstention)
    invited = MagicMock(return_value=True)
    with patch.object(evolution_module, "run_mint", run):
        out = await engine.mint_gap_plan(
            _fuel(4, SHIPPED_BODY), tree_reads=False, throttled=lambda: False, invited=invited,
        )
        default = await engine.mint_gap_plan(
            _fuel(4, SHIPPED_BODY), tree_reads=False, throttled=lambda: False,
        )
    assert out is abstention
    assert default is abstention
    evidence = run.await_args_list[0].kwargs["evidence"]
    assert evidence.sources.tree.tracked is tracked
    assert evidence.sources.log is vcs
    assert evidence.sources.commits is vcs
    assert evidence.sources.plans is engine._memory
    assert evidence.sources.versions is engine._memory
    assert evidence.sources.config is config
    assert evidence.ctx.tree is evidence.sources.tree
    assert evidence.invited is invited
    assert run.await_args_list[1].kwargs["evidence"].invited() is False
    assert engine._memory.get_all_plans() == []


# ── evolve_with_fuel ─────────────────────────────────────────────────────────


def _agent(make_agent: Any, outcome: Any) -> Any:
    agent = make_agent()
    agent.config.plan_workflow_enabled = True
    agent.evolution.mint_gap_plan = AsyncMock(return_value=outcome)
    agent.evolution.submit_for_review = AsyncMock()
    agent.issues = _tracker()
    agent._pending_gap_asks = []
    return agent


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "step"),
    [
        (_abstention(), "B1"),
        (MintOutcome(MintVerdict.NO_PLAN, abstention="needs_human"), "M1"),
        (MintOutcome(MintVerdict.NO_PLAN, abstention="no_plan", no_plan_reason="shipped"), "M3"),
        (MintOutcome(MintVerdict.NO_PLAN, abstention="no_plan"), "M3"),
    ],
)
async def test_abstentions_park_once(make_agent: Any, outcome: Any, step: str) -> None:
    agent = _agent(make_agent, outcome)
    agent.ask_thomas = AsyncMock(return_value="m1")
    fuel = _fuel(4, SHIPPED_BODY)
    with (
        patch.object(self_health, "pin_gap_plan") as pin,
        patch.object(self_health, "build_gap_store"),
        patch.object(self_health, "gap_parked_this_episode", return_value=False),
        patch.object(agent.config, "work_target") as target,
    ):
        target.return_value.github_repo = "o/r"
        await self_health.evolve_with_fuel(agent, FuelSelection(selected=fuel), None)
    agent.issues.add_label.assert_called_once_with(9, NEEDS_DECISION_LABEL)
    agent.issues.comment.assert_called_once()
    assert f"step {step}" in agent.issues.comment.call_args.args[1]
    # The ask is delivered in the same tick that parked, not held in memory.
    assert agent._pending_gap_asks == []
    agent.ask_thomas.assert_awaited_once()
    assert "#9" in agent.ask_thomas.await_args.args[0]
    agent.evolution.submit_for_review.assert_not_awaited()
    pin.assert_not_called()


@pytest.mark.asyncio
async def test_unparked_no_plan_and_failed_label(make_agent: Any) -> None:
    agent = _agent(make_agent, MintOutcome(MintVerdict.NO_PLAN))
    with (
        patch.object(self_health, "build_gap_store"),
        patch.object(self_health, "gap_parked_this_episode", return_value=False),
    ):
        await self_health.evolve_with_fuel(
            agent, FuelSelection(selected=_fuel(4, SHIPPED_BODY)), None,
        )
    agent.issues.add_label.assert_not_called()
    agent = _agent(make_agent, _abstention())
    agent.issues.add_label.return_value = False
    with (
        patch.object(self_health, "build_gap_store"),
        patch.object(self_health, "gap_parked_this_episode", return_value=False),
    ):
        await self_health.evolve_with_fuel(
            agent, FuelSelection(selected=_fuel(4, SHIPPED_BODY)), None,
        )
    assert agent._pending_gap_asks == []


@pytest.mark.asyncio
async def test_invited_reads_the_gap_store(make_agent: Any) -> None:
    agent = _agent(make_agent, _abstention())
    with (
        patch.object(self_health, "build_gap_store"),
        patch.object(self_health, "gap_parked_this_episode", return_value=False),
    ):
        await self_health.evolve_with_fuel(
            agent, FuelSelection(selected=_fuel(4, SHIPPED_BODY)), None,
        )
    invited = agent.evolution.mint_gap_plan.await_args.kwargs["invited"]
    store = MagicMock()
    agent.evolution.code_host.resolve_owner = MagicMock(return_value="maestro-bot")
    with (
        patch.object(self_health, "build_gap_store", return_value=store) as build,
        patch.object(self_health, "gap_invited_this_episode", return_value=True) as asked,
        patch.object(self_health, "effective_operator_logins", return_value=("thomas",)),
    ):
        assert invited() is True
    build.assert_called_once_with(agent.config)
    asked.assert_called_once_with(
        agent.journal, 9, store=store, tracker=agent.issues,
        operator_logins=("thomas",), own_login="maestro-bot",
    )
    store.close.assert_called_once()


@pytest.mark.asyncio
async def test_ask_passes_attempts(make_agent: Any) -> None:
    agent = make_agent()
    agent._pending_gap_asks = [TrippedGap(9, 0)]
    agent.ask_thomas = AsyncMock(return_value="m1")
    with patch.object(agent.config, "work_target") as target:
        target.return_value.github_repo = "o/r"
        await self_health.deliver_gap_decision_asks(agent)
    assert "abstained from planning" in agent.ask_thomas.await_args.args[0]


@pytest.mark.asyncio
async def test_engine_b1_abstention_through_run_mint_spends_nothing(
    mem_fs: dict[str, str],
) -> None:
    """AC10: the real run_mint under mint_gap_plan abstains with 0 SDK calls, 0 plan rows."""
    mem_fs[str(REPO / "maestro/mod.py")] = MOD
    vcs = MagicMock()
    vcs.tracked_paths.return_value = frozenset({"maestro/mod.py"})
    vcs.git_log_search.side_effect = FakeLog().git_log_search
    vcs.commit_exists.return_value = True
    vcs.show_path.return_value = MOD
    consciousness = Consciousness(MEM)
    consciousness.load_self_model()
    config = Config(memory_dir=MEM, workspace=REPO)
    engine = EvolutionEngine(
        Memory(MEM), consciousness, Journal(MEM), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="o/r", config=config, vcs=vcs,
    )
    before = engine._memory.get_all_plans()
    sdk = SDKMock()
    with sdk.patch(), patch.object(Path, "is_dir", lambda self: str(self) == str(REPO)):
        out = await engine.mint_gap_plan(
            _fuel(4, SHIPPED_BODY), tree_reads=False, throttled=lambda: False,
        )
    assert isinstance(out, B1Abstention)
    assert out.route.verdict is RouteVerdict.ABSTAIN
    assert sdk.call_count == 0
    assert engine._memory.get_all_plans() == before


@pytest.mark.asyncio
async def test_scope_ground_abstention_parks_at_m3_with_its_reason(make_agent: Any) -> None:
    outcome = MintOutcome(MintVerdict.NO_PLAN, abstention="no_plan", no_plan_reason=INCIDENT_REASON)
    agent = _agent(make_agent, outcome)
    agent.ask_thomas = AsyncMock(return_value="m1")
    with (
        patch.object(self_health, "build_gap_store"),
        patch.object(self_health, "gap_parked_this_episode", return_value=False),
        patch.object(agent.config, "work_target") as target,
    ):
        target.return_value.github_repo = "o/r"
        await self_health.evolve_with_fuel(agent, FuelSelection(selected=_fuel(4, SHIPPED_BODY)), None)
    comment = agent.issues.comment.call_args.args[1]
    assert "step M3" in comment
    assert "plan_critics.py" in comment
    assert "re-scope" in comment
