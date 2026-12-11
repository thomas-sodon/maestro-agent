"""The mint's M2 evidence lenses and B1 abstention route (proposal 163)."""

from __future__ import annotations

import ast
import asyncio
import logging
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.config import Config
from maestro.evolution_fuel import EvolutionFuel, GapContextInputs, parse_owner_id
from maestro.issues import Issue
from maestro.memory import EvolutionPlan, VersionRecord
from maestro.planning import lenses
from maestro.planning.evidence_tools import EvidenceSources
from maestro.planning.lenses import (
    ABSTAIN_CLAIMS,
    LENS_MAX_NOUNS,
    B1Route,
    EvidenceBrief,
    FrameNouns,
    LensClaim,
    LensFinding,
    RouteVerdict,
    finding_verified,
    render_evidence_brief,
    route_b1,
    run_lenses,
)
from maestro.planning.plan_workflow import ConcernFrame, build_concern_frame
from maestro.source_budget import SPLIT_BUDGET
from maestro.taint import UNTRUSTED_DATA_RULE
from maestro.tree_retrieval import TreeView
from maestro.vcs import GitLogSearch, LogSearchHit, NounSearch, VCSError
from maestro.workflows.citations import (
    Citation,
    CitationContext,
    CitationKind,
    CitationReport,
    CitationVerifierError,
)

ROOT = Path("/fake/repo")
PLANNING = Path(__file__).resolve().parent.parent / "maestro" / "planning"
CREATED = "2026-01-01T00:00:00Z"
MOD = "def target_fn():\n    return 'target_fn'\n"
CLI = (
    "import argparse\n"
    "def build():\n"
    "    parser = argparse.ArgumentParser()\n"
    "    sub = parser.add_subparsers()\n"
    "    sub.add_parser('plan-eval')\n"
)
FLAGS = "refutable_standdown_enabled = 1\n"


@dataclass(frozen=True)
class Frame:
    issue_number: int = 9
    symbols: tuple[str, ...] = ()
    cli_tokens: tuple[str, ...] = ()
    config_keys: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    paths: tuple[str, ...] = ()


class FakeLog:
    def __init__(self, outcome: str = "searched", hits: int = 1, raises: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.outcome = outcome
        self.hits = hits
        self.raises = raises

    def git_log_search(self, nouns: Sequence[str], **kw: Any) -> GitLogSearch:
        self.calls.append({"nouns": nouns, **kw})
        if self.raises:
            raise VCSError("git broke")
        hits = tuple(LogSearchHit("a" * 40, CREATED, "s") for _ in range(self.hits))
        return GitLogSearch((NounSearch(nouns[0], self.outcome, hits),))  # type: ignore[arg-type]


class FakeCommits:
    def __init__(self, raises: bool = False, content: str | None = None) -> None:
        self.raises = raises
        self.content = content

    def commit_exists(self, sha: str) -> bool:
        if self.raises:
            raise VCSError("git broke")
        return True

    def show_path(self, sha: str, path: str) -> str | None:
        if self.content is not None:
            return self.content
        return {"maestro/mod.py": MOD, "maestro/cli.py": CLI}.get(path)


def _plan(
    plan_id: str, *, status: str = "pending_review", title: str = "t",
    issue_number: int | None = None,
) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title=title, category="maintenance", rationale="r",
        proposed_changes=[], files_affected=[], expected_impact="", status=status,
        issue_number=issue_number,
    )


def _version(plan_id: str, title: str, merged_at: str) -> VersionRecord:
    return VersionRecord(
        version_id=f"v-{plan_id}", plan_id=plan_id, plan_title=title, commit_sha="a" * 40,
        merged_at=merged_at, window_tasks_total=0, window_tasks_succeeded=0,
        window_tasks_failed=0, window_sdk_cost_usd=0.0, window_sdk_calls=0,
        window_cache_hit_rate=0.0, window_rate_limit_hits=0, window_error_count=0,
        quality_gate_pass=True,
    )


class FakeMemory:
    def __init__(
        self, plans: list[EvolutionPlan] | None = None,
        versions: list[VersionRecord] | None = None,
    ) -> None:
        self.plans = plans or []
        self.versions = versions or []

    def get_all_plans(self) -> list[EvolutionPlan]:
        return list(self.plans)

    def get_plan(self, plan_id: str) -> EvolutionPlan | None:
        return next((p for p in self.plans if p.plan_id == plan_id), None)

    def read_version_records(self, n: int = 30) -> list[VersionRecord]:
        return list(self.versions)


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    mem_fs[str(ROOT / "maestro/mod.py")] = MOD
    mem_fs[str(ROOT / "maestro/cli.py")] = CLI
    mem_fs[str(ROOT / "maestro/flag_lifecycle.py")] = FLAGS
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(
            root=ROOT,
            tracked=frozenset({"maestro/mod.py", "maestro/cli.py", "maestro/flag_lifecycle.py"}),
        )


def _fuel(fuel_class: int = 4, created_at: str = CREATED, body: str = "") -> EvolutionFuel:
    trust = "rederived" if fuel_class == 4 else "operator"
    return EvolutionFuel(
        issue=Issue(number=9, title="gap", labels=["gap:maestro"], body=body, created_at=created_at),
        owner=parse_owner_id("maestro:gate") if fuel_class == 4 else None,
        label="gap:maestro", fuel_class=fuel_class, trust=trust,  # type: ignore[arg-type]
    )


def _sources(
    tree: TreeView, *, log: FakeLog | None = None, memory: FakeMemory | None = None,
) -> EvidenceSources:
    mem = memory or FakeMemory()
    return EvidenceSources(
        tree=tree, log=log or FakeLog(), commits=FakeCommits(), plans=mem,
        versions=mem, config=Config(),
    )


def _ctx(tree: TreeView, memory: FakeMemory | None = None, commits: FakeCommits | None = None) -> CitationContext:
    return CitationContext(tree=tree, plans=memory or FakeMemory(), commits=commits or FakeCommits())


SHIPPED = Frame(symbols=("target_fn",), cli_tokens=("plan-eval",))


# ── Types ────────────────────────────────────────────────────────────────────


def test_types() -> None:
    assert {c.value for c in LensClaim} == {
        "already_shipped", "prior_merge", "config_reading",
        "existing_owner", "owner_missing", "cutover_pending", "live_duplicate",
    }
    assert {LensClaim.ALREADY_SHIPPED} == ABSTAIN_CLAIMS
    assert LENS_MAX_NOUNS == 6


def test_concern_frame_satisfies_frame_nouns() -> None:
    frame = build_concern_frame(_fuel(body="`target_fn`"), GapContextInputs())
    assert isinstance(frame, ConcernFrame)
    nouns: FrameNouns = frame
    assert nouns.symbols == ("target_fn",)


# ── L1 ───────────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_l1_already_shipped(tree: TreeView) -> None:
    log = FakeLog()
    clock = iter([0.0, 1.0, 5.0])
    with patch.object(lenses, "_monotonic", lambda: next(clock)):
        brief = await run_lenses(SHIPPED, _fuel(), _sources(tree, log=log))
    shipped = [f for f in brief.findings if f.claim is LensClaim.ALREADY_SHIPPED]
    assert len(shipped) == 1
    kinds = [c.kind for c in shipped[0].citations]
    assert kinds == [CitationKind.SYMBOL, CitationKind.COMMIT, CitationKind.READER, CitationKind.COMMIT]
    assert shipped[0].citations[2].reader == "list_cli_surface"
    assert [c["since"] for c in log.calls] == [CREATED, CREATED]
    assert [c["rev"] for c in log.calls] == ["origin/main", "origin/main"]
    assert [c["paths"] for c in log.calls] == [("maestro/mod.py",), ("maestro/cli.py",)]
    caps = [c["time_cap_seconds"] for c in log.calls]
    assert caps == [29.0, 25.0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("frame", "log"),
    [
        (Frame(), FakeLog()),  # (a) no nouns
        (Frame(symbols=tuple(f"s{i}" for i in range(7))), FakeLog()),  # (b) too many
        (Frame(symbols=("missing_fn",)), FakeLog()),  # (c) unresolved symbol
        (Frame(cli_tokens=("nope-cmd",)), FakeLog()),  # (c) unknown cli token
        (SHIPPED, FakeLog(hits=0)),  # (d) no history
        (SHIPPED, FakeLog(outcome="time_capped")),  # (e) timed out
        (SHIPPED, FakeLog(outcome="skipped")),  # (e) budget spent
    ],
)
async def test_l1_negatives(tree: TreeView, frame: Frame, log: FakeLog) -> None:
    brief = await run_lenses(frame, _fuel(), _sources(tree, log=log))
    assert LensClaim.ALREADY_SHIPPED not in {f.claim for f in brief.findings}


@pytest.mark.asyncio
async def test_l1_refused_since_and_spent_deadline(tree: TreeView) -> None:
    log = FakeLog()
    brief = await run_lenses(SHIPPED, _fuel(created_at="not a date"), _sources(tree, log=log))
    assert LensClaim.ALREADY_SHIPPED not in {f.claim for f in brief.findings}
    assert log.calls == []
    clock = iter([0.0, 100.0])
    with patch.object(lenses, "_monotonic", lambda: next(clock)):
        brief = await run_lenses(SHIPPED, _fuel(), _sources(tree, log=log))
    assert LensClaim.ALREADY_SHIPPED not in {f.claim for f in brief.findings}
    assert log.calls == []


@pytest.mark.asyncio
async def test_l1_cli_token_also_symbol_and_missing_cli(tree: TreeView, mem_fs: dict[str, str]) -> None:
    frame = Frame(symbols=("target_fn",), cli_tokens=("target_fn",))
    brief = await run_lenses(frame, _fuel(), _sources(tree))
    assert LensClaim.ALREADY_SHIPPED in {f.claim for f in brief.findings}
    no_cli = TreeView(root=ROOT, tracked=frozenset({"maestro/mod.py"}))
    brief = await run_lenses(Frame(cli_tokens=("plan-eval",)), _fuel(), _sources(no_cli))
    assert LensClaim.ALREADY_SHIPPED not in {f.claim for f in brief.findings}


@pytest.mark.asyncio
async def test_prior_merge_hint(tree: TreeView) -> None:
    memory = FakeMemory(
        plans=[_plan("p1", status="merged", title="Ship it", issue_number=9),
               _plan("p2", status="merged", issue_number=7)],
        versions=[
            _version("p1", "Ship it", "2026-02-01T00:00:00+00:00"),
            _version("p1", "Ship it", "2025-02-01T00:00:00+00:00"),
            _version("p1", "Ship it", "garbage"),
            _version("p1", "Ship it", "2026-02-01T00:00:00"),
            _version("p2", "Other", "2026-02-01T00:00:00+00:00"),
            _version("gone", "Gone", "2026-02-01T00:00:00+00:00"),
        ],
    )
    brief = await run_lenses(Frame(), _fuel(), _sources(tree, memory=memory))
    hints = [f for f in brief.findings if f.claim is LensClaim.PRIOR_MERGE]
    assert len(hints) == 1
    assert hints[0].citations == (Citation(CitationKind.PLAN, target="p1", quote="Ship it"),)
    assert LensClaim.PRIOR_MERGE not in ABSTAIN_CLAIMS
    bad = await run_lenses(Frame(), _fuel(created_at="x"), _sources(tree, memory=memory))
    assert bad.findings == ()
    naive = await run_lenses(Frame(), _fuel(created_at="2026-01-01"), _sources(tree, memory=memory))
    assert naive.findings == ()


@pytest.mark.asyncio
async def test_l1_vcs_error_is_unavailable(tree: TreeView, caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        brief = await run_lenses(SHIPPED, _fuel(), _sources(tree, log=FakeLog(raises=True)))
    assert brief.unavailable == ("L1",)
    assert "L1 lens unavailable" in caplog.text


@pytest.mark.asyncio
async def test_empty_tracked_set(tree: TreeView) -> None:
    empty = TreeView(root=ROOT, tracked=frozenset())
    brief = await run_lenses(SHIPPED, _fuel(), _sources(empty))
    assert brief.unavailable == ("L1", "L4", "L5")
    route = route_b1(brief, _ctx(empty), fuel_class=4, invited=False)
    assert route.verdict is RouteVerdict.PROCEED


@pytest.mark.asyncio
async def test_lenses_use_threads(tree: TreeView) -> None:
    with patch.object(lenses.asyncio, "to_thread", wraps=asyncio.to_thread) as spy:
        await run_lenses(SHIPPED, _fuel(), _sources(tree))
    assert spy.call_count == 4


# ── L2 to L6 ─────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_l2_config_reading(tree: TreeView) -> None:
    brief = await run_lenses(Frame(config_keys=("[sdk] task_budget_tokens",)), _fuel(), _sources(tree))
    [finding] = brief.findings
    assert finding == LensFinding("L2", LensClaim.CONFIG_READING, "sdk_task_budget_tokens = 0")


@pytest.mark.asyncio
async def test_l4_owner(tree: TreeView) -> None:
    brief = await run_lenses(Frame(symbols=("target_fn", "ghost_fn")), _fuel(), _sources(tree, log=FakeLog(hits=0)))
    owners = [f for f in brief.findings if f.lens == "L4"]
    assert [f.claim for f in owners] == [LensClaim.EXISTING_OWNER, LensClaim.OWNER_MISSING]
    assert owners[0].citations == (Citation(CitationKind.SYMBOL, target="target_fn", path="maestro/mod.py"),)


@pytest.mark.asyncio
async def test_l5_flags(tree: TreeView) -> None:
    brief = await run_lenses(
        Frame(flags=("refutable_standdown_enabled", "untracked_flag")), _fuel(), _sources(tree),
    )
    [finding] = [f for f in brief.findings if f.lens == "L5"]
    assert finding.claim is LensClaim.CUTOVER_PENDING
    assert finding.citations[0].reader == "grep_source"
    assert finding.citations[0].args == {
        "pattern": "refutable_standdown_enabled", "path_glob": "maestro/flag_lifecycle.py",
    }


@pytest.mark.asyncio
async def test_l6_duplicates_and_cap(tree: TreeView) -> None:
    plans = [_plan("same", issue_number=9), _plan("named", title="Fix target_fn"),
             _plan("other", title="unrelated"), _plan("dead", status="merged", issue_number=9)]
    plans += [_plan(f"x{i}", issue_number=9) for i in range(15)]
    brief = await run_lenses(Frame(symbols=("target_fn",)), _fuel(), _sources(
        tree, log=FakeLog(hits=0), memory=FakeMemory(plans=plans),
    ))
    dupes = [f for f in brief.findings if f.lens == "L6"]
    assert len(dupes) == 12
    assert [f.citations[0].target for f in dupes[:2]] == ["same", "named"]


# ── B1 ───────────────────────────────────────────────────────────────────────


async def _shipped_brief(tree: TreeView) -> EvidenceBrief:
    return await run_lenses(SHIPPED, _fuel(), _sources(tree))


@pytest.mark.asyncio
async def test_route_b1_table(tree: TreeView) -> None:
    brief = await _shipped_brief(tree)
    ctx = _ctx(tree)
    abstain = route_b1(brief, ctx, fuel_class=4, invited=False)
    assert abstain.verdict is RouteVerdict.ABSTAIN
    assert [g.claim for g in abstain.grounds] == [LensClaim.ALREADY_SHIPPED]
    for fuel_class in (1, 2, 3):
        assert route_b1(brief, ctx, fuel_class=fuel_class, invited=False).verdict is RouteVerdict.PROCEED
    assert route_b1(brief, ctx, fuel_class=4, invited=True).verdict is RouteVerdict.PROCEED
    unverified_ctx = _ctx(tree, commits=FakeCommits(content="nothing here"))
    assert route_b1(brief, unverified_ctx, fuel_class=4, invited=False).verdict is RouteVerdict.PROCEED


@pytest.mark.asyncio
async def test_route_b1_non_abstain_claims_proceed(tree: TreeView) -> None:
    memory = FakeMemory(plans=[_plan("same", issue_number=9)])
    brief = await run_lenses(Frame(flags=("refutable_standdown_enabled",)), _fuel(), _sources(tree, memory=memory))
    assert {f.claim for f in brief.findings} == {LensClaim.CUTOVER_PENDING, LensClaim.LIVE_DUPLICATE}
    route = route_b1(brief, _ctx(tree, memory), fuel_class=4, invited=False)
    assert route.verdict is RouteVerdict.PROCEED
    assert finding_verified(route, brief) == (True, True)


@pytest.mark.asyncio
async def test_route_b1_verifier_error_and_single_call(tree: TreeView) -> None:
    brief = await _shipped_brief(tree)
    with pytest.raises(CitationVerifierError):
        route_b1(brief, _ctx(tree, commits=FakeCommits(raises=True)), fuel_class=4, invited=False)
    with patch.object(lenses, "verify_citations", wraps=lenses.verify_citations) as spy:
        route_b1(brief, _ctx(tree), fuel_class=4, invited=False)
    assert spy.call_count == 1


# ── Rendering ────────────────────────────────────────────────────────────────


def _route(brief: EvidenceBrief) -> B1Route:
    return B1Route(RouteVerdict.PROCEED, (), CitationReport(()))


def test_render_caps_and_fences() -> None:
    findings = tuple(LensFinding("L2", LensClaim.CONFIG_READING, f"v{i}") for i in range(12))
    findings += (LensFinding("L2", LensClaim.CONFIG_READING, "x" * 301),)
    brief = EvidenceBrief(findings)
    out = render_evidence_brief(brief, _route(brief), issue_number=9)
    assert out.startswith("Evidence brief:\n")
    assert out.endswith(UNTRUSTED_DATA_RULE)
    assert out.count("source=gap_issue") == 1
    assert "L2 config_reading [unverified]: v0" in out
    assert "[+1 more]" in out
    long_line = render_evidence_brief(EvidenceBrief(findings[12:]), _route(brief), issue_number=9)
    assert "[truncated: 1 chars]" in long_line


@pytest.mark.asyncio
async def test_render_verified_and_empty(tree: TreeView) -> None:
    brief = await _shipped_brief(tree)
    route = route_b1(brief, _ctx(tree), fuel_class=2, invited=False)
    out = render_evidence_brief(brief, route, issue_number=9)
    assert "L1 already_shipped [verified]" in out
    empty = EvidenceBrief()
    assert "(none)" in render_evidence_brief(empty, _route(empty), issue_number=9)


# ── Purity (AC13) ────────────────────────────────────────────────────────────

_FORBIDDEN_CALLS = {
    "comment", "add_label", "remove_label", "create", "close", "update_plan_status",
    "mark_plan_obsolete", "refine_plan", "record_event", "write_thought", "push",
    "checkout", "commit",
}
_FORBIDDEN_IMPORTS = {
    "subprocess", "maestro.sdk", "maestro.call_policy", "maestro.executor", "maestro.tool_gating",
}


@pytest.mark.parametrize("name", ["lenses.py", "evidence_tools.py"])
def test_module_purity(name: str) -> None:
    from tests.structural_guards import _TREE_RETRIEVAL_FUNCTIONS

    path = PLANNING / name
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    imported = {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
    } | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported & _FORBIDDEN_IMPORTS == set()
    called = {
        n.func.attr for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
    }
    assert called & _FORBIDDEN_CALLS == set()
    defined = {
        n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert defined & _TREE_RETRIEVAL_FUNCTIONS == set()
    constants = [
        n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    ]
    assert [c for c in constants if "gap:" in c] == []
    assert len(source.encode("utf-8")) < SPLIT_BUDGET
