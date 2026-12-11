"""The bounded $0 evidence readers and the read-only ``evidence`` server (proposal 163)."""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from maestro.config import Config
from maestro.memory import EvolutionPlan, VersionRecord
from maestro.planning import evidence_tools as et
from maestro.planning.evidence_tools import (
    EVIDENCE_MAX_HITS,
    EVIDENCE_REV,
    EVIDENCE_SERVER_NAME,
    EVIDENCE_SESSION_MAX_TURNS,
    EVIDENCE_TOOL_RESULT_CHAR_CAP,
    MAX_EVIDENCE_TOOL_CALLS,
    READ_ONLY_EVIDENCE_TOOLS,
    EvidenceSources,
    build_bounded_evidence_tool_set,
    git_log_search,
    list_live_plans,
    read_effective_config,
    read_flag_status,
    search_noun,
    search_versions,
)
from maestro.tree_retrieval import TREE_TOOL_RESULT_CHAR_CAP, TreeView
from maestro.vcs import GitLogSearch, LogSearchHit, NounSearch, VCSError

ROOT = Path("/fake/repo")
SRC = Path(__file__).resolve().parent.parent / "maestro" / "planning" / "evidence_tools.py"


class FakeLog:
    def __init__(
        self, hits: int = 1, outcome: str = "searched", raises: bool = False,
    ) -> None:
        self.calls: list[tuple[Sequence[str], dict[str, Any]]] = []
        self.hits = hits
        self.outcome = outcome
        self.raises = raises

    def git_log_search(self, nouns: Sequence[str], **kw: Any) -> GitLogSearch:
        self.calls.append((nouns, kw))
        if self.raises:
            raise VCSError("git broke")
        hits = tuple(
            LogSearchHit(f"{i:040x}", "2026-11-01T00:00:00Z", f"subject {i}")
            for i in range(self.hits)
        )
        return GitLogSearch((NounSearch(nouns[0], self.outcome, hits),))  # type: ignore[arg-type]


def _plan(plan_id: str, status: str = "pending_review", title: str = "t") -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title=title, category="maintenance", rationale="r",
        proposed_changes=[], files_affected=[], expected_impact="", status=status,
    )


def _version(plan_id: str, title: str) -> VersionRecord:
    return VersionRecord(
        version_id=f"v-{plan_id}", plan_id=plan_id, plan_title=title, commit_sha="a" * 40,
        merged_at="2026-11-02T00:00:00+00:00", window_tasks_total=0,
        window_tasks_succeeded=0, window_tasks_failed=0, window_sdk_cost_usd=0.0,
        window_sdk_calls=0, window_cache_hit_rate=0.0, window_rate_limit_hits=0,
        window_error_count=0, quality_gate_pass=True,
    )


class FakeMemory:
    def __init__(
        self, plans: list[EvolutionPlan] | None = None,
        versions: list[VersionRecord] | None = None,
    ) -> None:
        self.plans = plans or []
        self.versions = versions or []
        self.version_n: list[int] = []

    def get_all_plans(self) -> list[EvolutionPlan]:
        return list(self.plans)

    def get_plan(self, plan_id: str) -> EvolutionPlan | None:
        return next((p for p in self.plans if p.plan_id == plan_id), None)

    def read_version_records(self, n: int = 30) -> list[VersionRecord]:
        self.version_n.append(n)
        return list(self.versions)


class FakeCommits:
    def commit_exists(self, sha: str) -> bool:
        return True

    def show_path(self, sha: str, path: str) -> str | None:
        return None


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    mem_fs[str(ROOT / "maestro/mod.py")] = "def target():\n    pass\n"
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset({"maestro/mod.py", "data/x.py"}))


def _sources(
    tree: TreeView, log: FakeLog | None = None, memory: FakeMemory | None = None,
) -> EvidenceSources:
    mem = memory or FakeMemory()
    return EvidenceSources(
        tree=tree, log=log or FakeLog(), commits=FakeCommits(), plans=mem,
        versions=mem, config=Config(),
    )


# ── Constants and purity ─────────────────────────────────────────────────────


def test_constants() -> None:
    assert EVIDENCE_SERVER_NAME == "evidence"
    assert {
        "git_log_search", "search_versions", "read_effective_config",
        "list_live_plans", "read_flag_status", "search_plan_ledger",
    } == READ_ONLY_EVIDENCE_TOOLS
    assert MAX_EVIDENCE_TOOL_CALLS == 12
    assert EVIDENCE_TOOL_RESULT_CHAR_CAP is TREE_TOOL_RESULT_CHAR_CAP
    assert EVIDENCE_MAX_HITS == 20
    assert EVIDENCE_SESSION_MAX_TURNS == 26
    assert EVIDENCE_REV == "origin/main"


def test_module_imports_no_subprocess_or_sdk() -> None:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    imported = {
        n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module
    } | {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    forbidden = {
        "subprocess", "maestro.sdk", "maestro.call_policy", "maestro.executor",
        "maestro.tool_gating",
    }
    assert imported & forbidden == set()


# ── search_noun / git_log_search ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("noun", "since", "path"),
    [
        ("", None, None),
        ("   ", None, None),
        ("x" * 201, None, None),
        ("target", None, "maestro/untracked.py"),
        ("target", None, "/etc/passwd"),
        ("target", None, "../maestro/mod.py"),
        ("target", None, "data/x.py"),
        ("target", "yesterday", None),
    ],
)
def test_search_noun_refuses_without_vcs(
    tree: TreeView, noun: str, since: str | None, path: str | None,
) -> None:
    log = FakeLog()
    out = search_noun(log, tree, noun, since=since, path=path)
    assert isinstance(out, str)
    assert out.startswith("refused:")
    assert log.calls == []


def test_search_noun_one_call(tree: TreeView) -> None:
    log = FakeLog()
    out = search_noun(
        log, tree, "target", since="2026-01-01T00:00:00Z", path="maestro/mod.py",
        time_cap_seconds=5.0,
    )
    assert isinstance(out, NounSearch)
    assert len(log.calls) == 1
    nouns, kw = log.calls[0]
    assert nouns == ("target",)
    assert kw == {
        "since": "2026-01-01T00:00:00Z", "paths": ("maestro/mod.py",),
        "rev": "origin/main", "time_cap_seconds": 5.0,
    }


def test_search_noun_without_path(tree: TreeView) -> None:
    log = FakeLog()
    search_noun(log, tree, "target")
    assert log.calls[0][1]["paths"] == ()


def test_search_noun_vcs_error_propagates(tree: TreeView) -> None:
    with pytest.raises(VCSError):
        search_noun(FakeLog(raises=True), tree, "target")


def test_git_log_search_renders_capped(tree: TreeView) -> None:
    out = git_log_search(_sources(tree, FakeLog(hits=25)), "target")
    lines = out.splitlines()
    assert len(lines) == 21
    assert lines[0] == f"{0:040x} 2026-11-01T00:00:00Z subject 0"
    assert lines[-1] == "[+5 more]"


def test_git_log_search_outcomes(tree: TreeView) -> None:
    assert git_log_search(_sources(tree, FakeLog(hits=0)), "target") == "no matches"
    capped = _sources(tree, FakeLog(outcome="time_capped"))
    assert git_log_search(capped, "target") == "time_capped: target"
    assert git_log_search(_sources(tree), "").startswith("refused:")


# ── search_versions / list_live_plans ────────────────────────────────────────


def test_search_versions(tree: TreeView) -> None:
    versions = [_version(f"p{i}", f"Add Widget {i}") for i in range(22)]
    versions.append(_version("q", "unrelated"))
    memory = FakeMemory(versions=versions)
    out = search_versions(_sources(tree, memory=memory), "widget")
    assert memory.version_n == [100]
    lines = out.splitlines()
    assert len(lines) == 21
    assert lines[-1] == "[+2 more]"
    assert search_versions(_sources(tree, memory=memory), "zzz") == "no matches"
    assert search_versions(_sources(tree, memory=memory), " ").startswith("refused:")


def test_list_live_plans_routes_through_oracle(tree: TreeView) -> None:
    memory = FakeMemory(plans=[_plan("a", title="Alpha"), _plan("b", status="merged")])
    with patch.object(et, "select_live_plans", wraps=et.select_live_plans) as spy:
        out = list_live_plans(_sources(tree, memory=memory))
    assert spy.call_count == 1
    assert out == "a pending_review Alpha"
    assert list_live_plans(_sources(tree)) == "no live plans"


# ── read_flag_status / read_effective_config ─────────────────────────────────


def test_read_flag_status() -> None:
    exp = read_flag_status("refutable_standdown_enabled")
    assert exp.startswith("refutable_standdown_enabled: stage=experimental proposal=- review_by=")
    assert read_flag_status("[loop] refutable_standdown_enabled") == exp
    cut = read_flag_status("enable_session_reuse")
    assert cut == "enable_session_reuse: stage=retain proposal=- review_by=2027-04-30"
    # The cutover stage is read through the lifecycle accessor, not reflection.
    with patch.object(et, "cutover_lifecycle", return_value="collapse_eligible") as acc:
        routed = read_flag_status("enable_session_reuse")
    assert acc.called
    assert routed == "enable_session_reuse: stage=collapse_eligible proposal=- review_by=2027-04-30"
    numbered = read_flag_status("structured_transcripts_enabled")
    assert "proposal=-" not in numbered
    assert read_flag_status("sdk_model") == "refused: not a tracked flag"
    assert read_flag_status("[nope] missing") == "refused: not a tracked flag"


@pytest.mark.parametrize(
    "key", ["telegram_bot_token", "telegram_chat_id", "dashboard_token", "email_password"],
)
def test_read_effective_config_refuses_secrets(key: str) -> None:
    assert read_effective_config(Config(), key) == "refused: secret-shaped field"


def test_read_effective_config_admits_and_refuses() -> None:
    config = Config()
    assert read_effective_config(config, "sdk_task_budget_tokens") == "sdk_task_budget_tokens = 0"
    assert read_effective_config(config, "[sdk] task_budget_tokens") == "sdk_task_budget_tokens = 0"
    assert read_effective_config(config, "no_such_field") == "refused: unknown config key"
    assert read_effective_config(config, "[nope] missing") == "refused: unknown config key"
    assert read_effective_config(config, "grounded_planning_callers") == "refused: non-scalar value"


_STR_FIELD_ADMITTED: dict[str, bool] = {
    "context7_mcp_command": True, "dashboard_host": True, "dashboard_token": False,
    "email_address": False, "email_imap_host": True, "email_password": False,
    "email_smtp_host": True, "github_repo": False,
    "github_reviewer": False, "peak_throttle_timezone": True,
    "sdk_cli_paced_marker_pack": False, "sdk_fallback_model": True, "sdk_model": True,
    "sdk_model_long_context": True, "sdk_provider": True, "serena_mcp_command": True,
    "telegram_bot_token": False, "telegram_chat_id": False, "work_focus_profile": True,
    "work_gate_source_path": True, "work_gate_tests_path": True,
    "work_github_repo": True, "work_repo_workspace": True,
}


def _str_fields() -> set[str]:
    return {
        f.name for f in dataclasses.fields(Config)
        if "str" in str(f.type)
        and not any(c in str(f.type) for c in ("list", "dict", "tuple", "set"))
    }


def test_every_str_field_is_classified() -> None:
    assert set(_STR_FIELD_ADMITTED) == _str_fields()


@pytest.mark.parametrize(("name", "admitted"), sorted(_STR_FIELD_ADMITTED.items()))
def test_str_field_classification(name: str, admitted: bool) -> None:
    out = read_effective_config(Config(), name)
    assert out.startswith("refused:") is not admitted


# ── The server ───────────────────────────────────────────────────────────────


async def _call(tools: dict[str, Any], name: str, args: Any) -> dict[str, Any]:
    tool = next(t for t in tools[EVIDENCE_SERVER_NAME] if t.name == name)
    result: dict[str, Any] = await tool.handler(args)
    return result


@pytest.mark.asyncio
async def test_server_shape_and_receipt(tree: TreeView) -> None:
    registry, receipt = build_bounded_evidence_tool_set(_sources(tree))
    assert list(registry) == ["evidence"]
    assert {t.name for t in registry["evidence"]} == READ_ONLY_EVIDENCE_TOOLS - {"search_plan_ledger"}
    await _call(registry, "git_log_search", {"noun": "target", "since": "2026-01-01"})
    await _call(registry, "read_effective_config", {"key": "dashboard_token"})
    await _call(registry, "list_live_plans", {})
    await _call(registry, "search_versions", {"query": "x"})
    await _call(registry, "read_flag_status", {"name": "sdk_model"})
    assert receipt.entries == [
        ("git_log_search", "target", True),
        ("read_effective_config", "dashboard_token", False),
        ("list_live_plans", "live_plans", True),
        ("search_versions", "x", True),
        ("read_flag_status", "sdk_model", False),
    ]


@pytest.mark.asyncio
async def test_server_budget(tree: TreeView) -> None:
    log = FakeLog()
    registry, _receipt = build_bounded_evidence_tool_set(_sources(tree, log))
    for _ in range(MAX_EVIDENCE_TOOL_CALLS):
        await _call(registry, "git_log_search", {"noun": "target"})
    over = await _call(registry, "git_log_search", {"noun": "target"})
    assert over["is_error"] is True
    assert "budget exhausted" in over["text"]
    assert len(log.calls) == MAX_EVIDENCE_TOOL_CALLS
    fresh, fresh_receipt = build_bounded_evidence_tool_set(_sources(tree, log))
    assert fresh_receipt.entries == []
    again = await _call(fresh, "git_log_search", {"noun": "target"})
    assert "is_error" not in again


@pytest.mark.asyncio
async def test_server_bad_argument_spends_slot(tree: TreeView) -> None:
    log = FakeLog()
    registry, receipt = build_bounded_evidence_tool_set(_sources(tree, log))
    bad = await _call(registry, "git_log_search", {"noun": 5})
    assert bad["text"] == "refused: bad argument 'noun'"
    bad_opt = await _call(registry, "git_log_search", {"noun": "target", "since": 3})
    assert bad_opt["text"] == "refused: bad argument 'since'"
    for _ in range(MAX_EVIDENCE_TOOL_CALLS - 2):
        await _call(registry, "list_live_plans", "not a dict")
    over = await _call(registry, "git_log_search", {"noun": "target"})
    assert over["is_error"] is True
    assert receipt.entries[0] == ("list_live_plans", "live_plans", True)
    assert log.calls == []


@pytest.mark.asyncio
async def test_server_vcs_error_is_error_text(tree: TreeView) -> None:
    registry, receipt = build_bounded_evidence_tool_set(_sources(tree, FakeLog(raises=True)))
    out = await _call(registry, "git_log_search", {"noun": "target"})
    assert out == {"type": "text", "text": "git error: git broke", "is_error": True}
    assert receipt.entries == []


@pytest.mark.asyncio
async def test_server_caps_output(tree: TreeView) -> None:
    long_title = "w" * 400
    memory = FakeMemory(plans=[_plan(f"p{i}", title=long_title) for i in range(20)])
    registry, _receipt = build_bounded_evidence_tool_set(_sources(tree, memory=memory))
    out = await _call(registry, "list_live_plans", {})
    assert len(out["text"]) <= EVIDENCE_TOOL_RESULT_CHAR_CAP
    assert "[truncated — " in out["text"]
