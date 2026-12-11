"""The shadow plan-critic wiring in ``EvolutionEngine.mint_gap_plan`` (proposal 166)."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.audit_checks import load_all_gate_activations
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.evolution_fuel import EvolutionFuel
from maestro.flag_lifecycle import EXPERIMENTAL_FLAGS, OVERHAUL_FLAGS
from maestro.issues import Issue, IssueTracker
from maestro.journal import Journal
from maestro.memory import Memory, compute_plan_content_hash
from maestro.notifications.base import NullNotifier
from maestro.planning import plan_critics as pc
from maestro.planning import plan_workflow as pw
from maestro.planning.evidence_tools import EVIDENCE_SERVER_NAME
from maestro.planning.plan_critics import render_draft
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from maestro.sdk import ErrorCategory, QueryResult, SDKError
from maestro.taint import render_untrusted
from maestro.tree_retrieval import TREE_SERVER_NAME
from maestro.workflows.citations import CitationVerifierError

ROOT = Path("/fake/critic")
MEM = ROOT / "mem"
REPO = ROOT / "repo"
FILES = {
    "maestro/memory.py": "class Memory:\n    def refine_plan(self):\n        pass\n",
    "tests/test_memory.py": "def test_refine():\n    pass\n",
}
GOOD = {
    "decision": "plan", "title": "Tighten refine",
    "edits": [{"path": "maestro/memory.py", "symbol": "Memory.refine_plan", "mode": "modify"}],
    "acceptance_criteria": [{
        "text": "refine_plan returns an unchanged plan_content_hash and a test asserts it",
        "verify_ref": "tests/test_memory.py::test_refine",
    }],
    "existing_owner": "maestro/memory.py::Memory.refine_plan",
    "evidence": ["refine_plan drifts"],
}
BAD = {**GOOD, "edits": [{"path": "maestro/nope.py", "symbol": "", "mode": "modify"}]}
KEEP = {"verdict": "KEEP"}


def _fuel() -> EvolutionFuel:
    body = "Please change how refine_plan keeps the content hash stable across edits"
    return EvolutionFuel(
        issue=Issue(number=31, title="refine drift", labels=["gap:maestro"], body=body,
                    created_at="x"),
        owner=None, label="gap:maestro", fuel_class=2,  # type: ignore[arg-type]
        trust="operator",
    )


def _engine(mem_fs: dict[str, str], *, enabled: bool) -> EvolutionEngine:
    for rel, text in FILES.items():
        mem_fs[str(REPO / rel)] = text
    vcs = MagicMock()
    vcs.tracked_paths.return_value = frozenset(FILES)
    c = Consciousness(MEM)
    c.load_self_model()
    return EvolutionEngine(
        Memory(MEM), c, Journal(MEM), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="o/r",
        config=Config(memory_dir=MEM, workspace=REPO, plan_critic_enabled=enabled), vcs=vcs,
    )


@pytest.fixture
def engine(mem_fs: dict[str, str]) -> EvolutionEngine:
    return _engine(mem_fs, enabled=True)


def _seam(*replies: Any) -> AsyncMock:
    return AsyncMock(side_effect=[
        r if isinstance(r, BaseException) else QueryResult(response="", structured_output=r)
        for r in replies
    ])


async def _mint(
    engine: EvolutionEngine, call: AsyncMock, *, tree_reads: bool = False,
    throttle: list[bool] | None = None,
) -> MintOutcome:
    flags = throttle or []
    with patch.object(pw, "single_use_call", call):
        out = await engine.mint_gap_plan(
            _fuel(), tree_reads=tree_reads, throttled=lambda: bool(flags and flags.pop(0)),
        )
    assert isinstance(out, MintOutcome)
    return out


def _critic_rows() -> list[Any]:
    return [r for r in load_all_gate_activations(MEM) if r.gate == "plan_critic"]


@pytest.mark.asyncio
async def test_flag_off_is_byte_identical(mem_fs: dict[str, str]) -> None:
    off = _engine(mem_fs, enabled=False)
    call = _seam(GOOD)
    out = await _mint(off, call)
    assert out.verdict is MintVerdict.PLAN
    assert [c.args[0] for c in call.await_args_list] == ["plan_author"]
    assert _critic_rows() == []


@pytest.mark.asyncio
async def test_keep_writes_one_shadow_row(engine: EvolutionEngine) -> None:
    out = await _mint(engine, call := _seam(GOOD, KEEP))
    assert out.plan is not None
    assert [c.args[0] for c in call.await_args_list] == ["plan_author", "plan_critic_needed"]
    [row] = _critic_rows()
    assert row.action == "shadow:keep"
    assert len(row.detail) <= 200
    assert f"plan:{out.plan.plan_id}" in row.detail
    assert f"hash:{compute_plan_content_hash(out.plan)[:12]}" in row.detail
    assert "K1:KEEP" in row.detail
    assert "usd:" in row.detail
    assert out.plan.status == "pending_review"
    assert engine._memory.get_all_plans() == []


@pytest.mark.asyncio
async def test_critic_prompt_holds_only_fenced_draft(engine: EvolutionEngine) -> None:
    out = await _mint(engine, call := _seam(GOOD, KEEP))
    assert out.plan is not None
    author, critic = (c.args[1] for c in call.await_args_list)
    gap_body = _fuel().issue.body
    assert gap_body in author
    assert gap_body not in critic
    assert render_untrusted(render_draft(out.plan)) in critic
    assert len(critic) < pc.CRITIC_DRAFT_MAX_CHARS + 6000


@pytest.mark.asyncio
async def test_schema_invalid_critic_is_incomplete(engine: EvolutionEngine) -> None:
    err = SDKError("bad", category=ErrorCategory.STRUCTURED_OUTPUT_INVALID)
    out = await _mint(engine, _seam(GOOD, err))
    assert out.verdict is MintVerdict.PLAN
    [row] = _critic_rows()
    assert row.action == "shadow:incomplete"
    assert "INCOMPLETE" in row.detail
    assert "usd:" in row.detail


@pytest.mark.asyncio
async def test_other_critic_sdk_error_propagates(engine: EvolutionEngine) -> None:
    err = SDKError("auth", category=ErrorCategory.AUTH)
    with pytest.raises(SDKError):
        await _mint(engine, _seam(GOOD, err))


@pytest.mark.asyncio
async def test_hash_and_status_unchanged_by_critics(engine: EvolutionEngine) -> None:
    seen: list[tuple[str, str]] = []
    real = evolution_module.run_plan_critics

    async def _spy(plan: Any, **kw: Any) -> Any:
        seen.append((compute_plan_content_hash(plan), plan.status))
        return await real(plan, **kw)

    with patch.object(evolution_module, "run_plan_critics", _spy):
        out = await _mint(engine, _seam(GOOD, KEEP))
    assert out.plan is not None
    assert seen == [(compute_plan_content_hash(out.plan), out.plan.status)]


@pytest.mark.asyncio
async def test_transient_critic_is_incomplete(engine: EvolutionEngine) -> None:
    err = SDKError("stall", category=ErrorCategory.STREAM_STALL)
    out = await _mint(engine, _seam(GOOD, err))
    assert out.verdict is MintVerdict.PLAN
    [row] = _critic_rows()
    assert row.action == "shadow:incomplete"


@pytest.mark.asyncio
async def test_throttled_critic_is_incomplete(engine: EvolutionEngine) -> None:
    call = _seam(GOOD)
    out = await _mint(engine, call, throttle=[False, True])
    assert out.verdict is MintVerdict.PLAN
    assert call.await_count == 1
    [row] = _critic_rows()
    assert row.action == "shadow:incomplete"


@pytest.mark.asyncio
async def test_verifier_error_propagates(engine: EvolutionEngine) -> None:
    reject = {"verdict": "REJECT", "class": "C", "citations": [{"kind": "plan", "target": "x"}]}
    with (
        patch.object(engine._memory, "get_plan", side_effect=OSError("disk")),
        pytest.raises(CitationVerifierError),
    ):
        await _mint(engine, _seam(GOOD, reject))


@pytest.mark.asyncio
async def test_grounded_critics_carry_tree_and_evidence(engine: EvolutionEngine) -> None:
    call = _seam(GOOD, KEEP)
    await _mint(engine, call, tree_reads=True)
    author, critic = call.await_args_list
    assert set(author.kwargs["options"].mcp_servers) == {TREE_SERVER_NAME}
    options = critic.kwargs["options"]
    assert set(options.mcp_servers) == {TREE_SERVER_NAME, EVIDENCE_SERVER_NAME}
    assert "mcp__evidence__search_plan_ledger" in options.allowed_tools


@pytest.mark.asyncio
async def test_ungrounded_critics_get_no_options(engine: EvolutionEngine) -> None:
    call = _seam(GOOD, KEEP)
    await _mint(engine, call)
    assert call.await_args_list[1].kwargs["options"] is None


@pytest.mark.asyncio
async def test_grounded_without_tracked_paths_runs_tool_free(engine: EvolutionEngine) -> None:
    call = _seam(GOOD, KEEP)
    with patch.object(engine, "_build_tree_read_options", MagicMock(return_value=None)):
        await _mint(engine, call, tree_reads=True)
    assert call.await_args_list[1].kwargs["options"] is None


@pytest.mark.asyncio
async def test_non_plan_outcomes_write_no_row(engine: EvolutionEngine) -> None:
    await _mint(engine, _seam({"decision": "no_plan", "no_plan_reason": "done"}))
    await _mint(engine, _seam(BAD, BAD))
    assert _critic_rows() == []


def test_flag_registration() -> None:
    [entry] = [f for f in EXPERIMENTAL_FLAGS if f.flag == "plan_critic_enabled"]
    assert entry.gate == "plan_critic"
    assert "plan_critic_enabled" in OVERHAUL_FLAGS
    assert Config().plan_critic_enabled is False


def test_no_production_overlay_line() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "maestro.production.toml").read_text(encoding="utf-8")
    assert "plan_critic_enabled" not in text
    base = tomllib.loads((root / "maestro.toml").read_text(encoding="utf-8"))
    assert base["loop"]["plan_critic_enabled"] is False


def test_tree_options_without_evidence_only_tree(engine: EvolutionEngine) -> None:
    grant = engine._build_tree_read_options("plan_author")
    assert grant is not None
    assert set(grant[0].mcp_servers) == {TREE_SERVER_NAME}
