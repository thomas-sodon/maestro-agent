"""Proposal 169 step 6: the artifact-review and publication pipeline is retired.

Pins every surface the retirement removed — modules, loop phases, callers,
config, the ``check_secrets`` scope probe, the code-host repo verbs, the
dashboard routes, the Telegram ``pub_*`` buttons, the CLI read surfaces and the
persisted ledgers — plus a seeded control proving the ``publication`` row in
``RETIRED_CONCEPTS`` flags each reference shape it bans.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib
import importlib.machinery
import inspect
import json
import logging
import re
import sys
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.routing import APIRoute

import maestro.memory as memory_mod
import maestro.types as types_mod
from maestro.call_policy import CALL_POLICIES, SESSION_LINEAGES
from maestro.cli import _build_agent
from maestro.config import SDK_PHASE_NAMES, Config
from maestro.config_settings import _SECTION_MODELS, build_config_via_pydantic
from maestro.cost_tracking import CALLER_GROUPS, RETIRED_CALLERS
from maestro.dashboard import routes
from maestro.dashboard.ratelimit import _APPROVAL_PATH_RE
from maestro.loop import assembly, iteration
from maestro.loop.iteration import _LOOP_PHASES
from maestro.loop.lifecycle import DEDUPED_CADENCE_PHASES, LifecycleController
from maestro.loop.phases import REGISTERED_PHASE_NAMES, validate_registered_phase_order
from maestro.memory import EvolutionPlan, Memory, TaskRecord
from maestro.migration import _SCHEMA_FILE, _STATE_FILES, _TRACKED_CLASSES, ensure_schema
from maestro.notifications.base import Notifier, NullNotifier
from maestro.notifications.telegram import TelegramNotifier
from maestro.vcs import CodeHost, SubprocessCodeHost
from tests.component.mock_vcs import MockCodeHost
from tests.structural_guards import RETIRED_CONCEPTS, retired_concept_hits

_ROOT = Path(__file__).resolve().parent.parent
_MAESTRO = _ROOT / "maestro"
_FAKE = Path("/fake/pubretired")

_RETIRED_PHASES = ("review_artifacts", "execute_approved_publications")
_RETIRED_CALLER_NAMES = ("artifact_review", "artifact_review_session")
_RETIRED_MODULES = (
    "maestro.publication",
    "maestro.artifact_review",
    "maestro.prompts.artifact_review",
)
_PUBLICATION = next(c for c in RETIRED_CONCEPTS if c.name == "publication")


def _maestro_trees() -> list[tuple[str, ast.Module]]:
    return [
        (path.relative_to(_MAESTRO).as_posix(), ast.parse(path.read_text(encoding="utf-8")))
        for path in sorted(_MAESTRO.rglob("*.py"))
    ]


# --- modules -------------------------------------------------------------------


@pytest.mark.parametrize("module", _RETIRED_MODULES)
def test_retired_module_is_absent(module: str) -> None:
    # Resolve against the imported package's own ``__path__`` rather than the
    # global meta path, so a sibling checkout's editable-install finder cannot
    # answer for this tree.
    parent_name, _, leaf = module.rpartition(".")
    parent = importlib.import_module(parent_name)
    assert importlib.machinery.PathFinder.find_spec(leaf, list(parent.__path__)) is None


@pytest.mark.timeout(15)
def test_no_module_imports_a_retired_module_or_passes_the_publication_kwarg() -> None:
    imports: list[str] = []
    publication_kwargs: list[str] = []
    for rel, tree in _maestro_trees():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (
                node.module in _RETIRED_MODULES
                or any(f"{node.module}.{a.name}" in _RETIRED_MODULES for a in node.names)
            ):
                imports.append(rel)
            if isinstance(node, ast.Import):
                imports.extend(rel for a in node.names if a.name in _RETIRED_MODULES)
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "check_secrets"
                and any(k.arg == "publication_enabled" for k in node.keywords)
            ):
                publication_kwargs.append(rel)
    assert imports == []
    assert publication_kwargs == []


# --- phases --------------------------------------------------------------------


def _phase_meta_keys() -> set[str]:
    source = (_MAESTRO / "dashboard" / "static" / "public.js").read_text(encoding="utf-8")
    marker = "const PHASE_META = {"
    body = source[source.index(marker) + len(marker):]
    body = body[: body.index("};")]
    return set(re.findall(r"^\s*(\w+):", body, re.MULTILINE))


@pytest.mark.parametrize("phase", _RETIRED_PHASES)
def test_retired_phase_is_absent_from_every_registry(phase: str) -> None:
    assert phase not in _LOOP_PHASES
    assert phase not in REGISTERED_PHASE_NAMES
    assert phase not in DEDUPED_CADENCE_PHASES
    assert phase not in _phase_meta_keys()
    assert f'"{phase}"' not in inspect.getsource(assembly)


def test_registered_phase_order_still_validates() -> None:
    validate_registered_phase_order(_LOOP_PHASES)


def test_phase_will_run_has_no_retired_branch() -> None:
    source = inspect.getsource(LifecycleController.phase_will_run)
    assert "artifact_review_" not in source
    assert "publication_enabled" not in source


def test_run_loop_wires_no_publication_callbacks() -> None:
    source = inspect.getsource(iteration.run_loop)
    assert "on_publication_approve" not in source
    assert "on_publication_reject" not in source


# --- callers -------------------------------------------------------------------


@pytest.mark.parametrize("caller", _RETIRED_CALLER_NAMES)
def test_retired_caller_keeps_only_its_cost_history(caller: str) -> None:
    assert caller not in CALL_POLICIES
    assert caller not in SESSION_LINEAGES
    assert all(caller not in members for members in SESSION_LINEAGES.values())
    assert CALLER_GROUPS[caller] == "Artifacts & Docs"
    assert caller in RETIRED_CALLERS


# --- config --------------------------------------------------------------------


def test_config_carries_no_retired_surface() -> None:
    assert "artifact_review" not in SDK_PHASE_NAMES
    assert "artifacts" not in _SECTION_MODELS
    assert "publication" not in _SECTION_MODELS
    retired = [
        f.name for f in dataclasses.fields(Config)
        if f.name.startswith(("artifact_review_", "publication_"))
    ]
    assert retired == []


def test_committed_toml_has_neither_table() -> None:
    with (_ROOT / "maestro.toml").open("rb") as fh:
        data = tomllib.load(fh)
    assert "artifacts" not in data
    assert "publication" not in data


@pytest.mark.parametrize(
    "table", ["[publication]\nenabled = true\n", "[artifacts]\nreview_every = 3\n"],
)
def test_retired_table_fails_loud_at_load(mem_fs: dict[str, str], table: str) -> None:
    mem_fs[str(_FAKE / "maestro.toml")] = table
    with pytest.raises(ValueError, match="Unknown top-level TOML section"):
        build_config_via_pydantic(_FAKE)


# --- secrets -------------------------------------------------------------------


def test_check_secrets_signature_drops_the_scope_probe_params() -> None:
    params = inspect.signature(Config.check_secrets).parameters
    for name in ("publication_enabled", "check_publication_scope", "smoke"):
        assert name not in params
    agent_params = inspect.signature(_build_agent).parameters
    assert "smoke" not in agent_params
    assert "check_publication_scope" not in agent_params


def test_check_secrets_runs_no_subprocess_for_the_github_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-test")
    monkeypatch.delenv("CLAUDE_CODE_OAUTH_TOKEN", raising=False)
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_x")
    with patch("maestro.config.subprocess.run") as fake_run:
        warnings = Config.check_secrets()
    fake_run.assert_not_called()
    assert isinstance(warnings, list)


# --- code hosts ----------------------------------------------------------------


@pytest.mark.parametrize("host", [CodeHost, SubprocessCodeHost, MockCodeHost])
def test_code_host_drops_the_repo_verbs(host: type) -> None:
    assert not hasattr(host, "create_public_repo")
    assert not hasattr(host, "repo_exists")
    assert hasattr(host, "resolve_owner")


def test_mock_code_host_drops_the_repo_knobs() -> None:
    names = {f.name for f in dataclasses.fields(MockCodeHost)}
    for retired in (
        "existing_repos", "created_public_repos",
        "create_public_repo_fail_count", "resolve_owner_fail",
    ):
        assert retired not in names
    assert MockCodeHost(mock_owner="o").resolve_owner() == "o"


# --- routes --------------------------------------------------------------------


def _router_routes() -> list[APIRoute]:
    agent = MagicMock()
    agent.config.max_page_size = 100
    agent.config.log_buffer_size = 500
    router = routes.create_router(agent)
    return [r for r in router.routes if isinstance(r, APIRoute)]


def test_router_registers_no_retired_route() -> None:
    paths = [r.path for r in _router_routes()]
    assert [p for p in paths if p.startswith("/api/publications")] == []
    assert "/api/artifact-reviews" not in paths


def test_every_approve_route_declares_a_body() -> None:
    approve = [r for r in _router_routes() if r.path.endswith("/approve")]
    assert approve
    assert [r.path for r in approve if r.body_field is None] == []


def test_approval_rate_limit_regex_covers_plans_only() -> None:
    assert _APPROVAL_PATH_RE.match("/api/plans/p1/approve") is not None
    assert _APPROVAL_PATH_RE.match("/api/plans/p1/reject") is not None
    assert _APPROVAL_PATH_RE.match("/api/publications/p1/approve") is None


# --- notifiers -----------------------------------------------------------------


@pytest.mark.parametrize("cls", [Notifier, NullNotifier, TelegramNotifier])
def test_notifier_drops_the_publication_methods(cls: type) -> None:
    assert not hasattr(cls, "notify_publication_for_review")
    assert not hasattr(cls, "resolve_publication")


def test_start_approval_polling_drops_the_publication_kwargs() -> None:
    params = inspect.signature(TelegramNotifier.start_approval_polling).parameters
    assert "on_publication_approve" not in params
    assert "on_publication_reject" not in params


@pytest.mark.asyncio
async def test_pub_approve_press_is_an_unknown_prefix(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bot = MagicMock()
    bot.answer_callback_query = AsyncMock()
    bot.edit_message_text = AsyncMock()
    with patch("maestro.notifications.telegram.Bot", return_value=bot):
        notifier = TelegramNotifier(bot_token="fake-token", chat_id="123")
    on_approve = AsyncMock()
    on_reject = AsyncMock()
    cq = MagicMock()
    cq.data = "pub_approve:x"
    with caplog.at_level(logging.WARNING, logger="maestro"):
        await notifier._handle_callback(cq, on_approve, on_reject)
    assert any("unknown action prefix" in r.getMessage() for r in caplog.records)
    on_approve.assert_not_called()
    on_reject.assert_not_called()
    bot.answer_callback_query.assert_not_called()


# --- CLI -----------------------------------------------------------------------


@pytest.mark.parametrize("command", ["reviews", "publications"])
def test_retired_cli_command_is_not_registered(command: str) -> None:
    from maestro import cli

    with (
        patch.object(sys, "argv", ["maestro", command]),
        patch("maestro.cli.Config.from_env", return_value=Config()),
        pytest.raises(SystemExit) as exc,
    ):
        cli.main()
    assert exc.value.code == 2


def test_docs_command_keeps_the_publication_category() -> None:
    from maestro import cli

    with (
        patch.object(sys, "argv", ["maestro", "docs", "--type", "publication"]),
        patch("maestro.cli.Config.from_env", return_value=Config()),
        patch("maestro.cli.cmd_docs") as fake_docs,
    ):
        cli.main()
    fake_docs.assert_called_once()


# --- memory, types, migration --------------------------------------------------


def test_memory_and_types_drop_the_retired_symbols() -> None:
    for name in (
        "write_artifact_review", "_save_all_reviews", "update_artifact_review_verdict",
        "_load_all_reviews", "get_artifact_reviews", "get_reviewed_task_ids",
        "write_publication_proposal", "_load_all_proposals", "_save_all_proposals",
        "get_publication_proposals", "get_proposal", "update_proposal_status",
        "get_task",
    ):
        assert not hasattr(Memory, name), name
    assert hasattr(Memory, "get_task_record")
    for name in (
        "FINISHED_PUBLICATION_STATUSES", "DuplicateProposalError",
        "ArtifactReview", "PublicationProposal",
    ):
        assert not hasattr(memory_mod, name), name
    assert not hasattr(types_mod, "Verdict")
    assert not hasattr(types_mod, "ProposalStatus")
    assert hasattr(types_mod, "EvolutionProposalStatus")


def test_migration_drops_the_retired_ledgers() -> None:
    tracked = {cls.__name__ for cls in _TRACKED_CLASSES}
    assert "ArtifactReview" not in tracked
    assert "PublicationProposal" not in tracked
    assert "EvolutionProposal" in tracked
    assert "artifact_reviews.jsonl" not in _STATE_FILES
    assert "publication_proposals.jsonl" not in _STATE_FILES


def test_ensure_schema_advances_fingerprint_without_rewriting(
    mem_fs: dict[str, str],
) -> None:
    tasks = _FAKE / "task_history.jsonl"
    row = json.dumps({"task_id": "t1", "goal": "g", "legacy": "kept"}) + "\n"
    mem_fs[str(tasks)] = row
    mem_fs[str(_FAKE / _SCHEMA_FILE)] = json.dumps({"fingerprint": "stale"})
    ensure_schema(_FAKE)
    assert json.loads(mem_fs[str(_FAKE / _SCHEMA_FILE)])["fingerprint"] != "stale"
    assert mem_fs[str(tasks)] == row


# --- archive hold --------------------------------------------------------------


def _old_task(task_id: str) -> TaskRecord:
    ts = (datetime.now(UTC) - timedelta(days=60)).isoformat()
    return TaskRecord(
        task_id=task_id, goal="g", plan=[], outcome="success",
        result_summary="s", errors=[], duration_secs=0.0, timestamp=ts,
    )


def test_archive_holds_only_the_plan_cited_task(mem_fs: dict[str, str]) -> None:
    mem = Memory(_FAKE)
    mem.record_task(_old_task("t_cited"))
    mem.record_task(_old_task("t_free"))
    plan = EvolutionPlan(
        plan_id="p1", title="t", category="capability", rationale="r",
        proposed_changes=[], files_affected=[], expected_impact="",
        created_at=datetime.now(UTC).isoformat(), status="approved",
    )
    plan.source_task_id = "t_cited"
    mem.save_evolution_plan(plan)

    mem.archive(threshold_days=30)

    tasks = str(_FAKE / "task_history.jsonl")
    hot = [json.loads(line)["task_id"] for line in mem_fs[tasks].splitlines()]
    cold = [
        json.loads(line)["task_id"]
        for line in mem_fs[tasks + ".archive.jsonl"].splitlines()
    ]
    assert hot == ["t_cited"]
    assert cold == ["t_free"]


# --- retired-concept control ---------------------------------------------------


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("class Publisher: ...\n", "def Publisher"),
        ("start_approval_polling(a, b, on_publication_approve=f)\n", "on_publication_approve="),
        ('x = "review_artifacts"\n', "'review_artifacts'"),
        ('"""queues a publication proposal"""\n', "prose 'publication proposal'"),
    ],
)
def test_publication_row_flags_each_reference_shape(source: str, expected: str) -> None:
    hits = [hit for _, hit in retired_concept_hits(source, _PUBLICATION, "agent.py")]
    assert hits == [expected]


def test_publication_row_spares_clean_source() -> None:
    clean = 'def f(plan: Any) -> str:\n    return "plan approved"\n'
    assert retired_concept_hits(clean, _PUBLICATION, "agent.py") == []


def test_publication_row_is_registered_with_two_cost_exemptions() -> None:
    assert _PUBLICATION in RETIRED_CONCEPTS
    modules: list[Any] = [site[0] for site in _PUBLICATION.exempt_literal_sites]
    assert modules == ["cost_tracking.py", "cost_tracking.py"]
