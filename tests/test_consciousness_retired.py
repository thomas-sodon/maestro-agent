"""Pins the retirement of the conscious-access workspace (proposal 169 step 3).

The workspace (the ``attend`` phase, the moment broadcast, the citation
provenance, the episode ledger, the ``read_conscious_*`` tools), its two CLIs
(``consciousness-report`` / ``workspace-counterfactual``) and the proposal-101
undefined-coinage sensor were deleted together. Every check here is an absence
check, written so a later lane that deletes reflection itself keeps it green:
reflection internals are inspected only behind ``hasattr`` guards.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.machinery
import inspect
import json
import logging
import pkgutil
import sqlite3
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pydantic import ValidationError

import maestro
from maestro import call_policy, cli, cost_tracking, state_store
from maestro.config import Config
from maestro.config_settings import build_config_via_pydantic
from maestro.consciousness import Consciousness
from maestro.flag_lifecycle import CUTOVER_FLAGS, EXPERIMENTAL_FLAGS
from maestro.loop.iteration import _LOOP_PHASES
from maestro.loop.phases import REGISTERED_PHASE_NAMES, validate_registered_phase_order
from maestro.memory import (
    EvolutionPlan,
    Memory,
    TaskCheckpoint,
    TaskRecord,
    compute_plan_content_hash,
)
from maestro.state_store import StateStore
from maestro.task_queue import QueuedTask, TaskQueue
from maestro.tools import self_awareness_tools
from tests.structural_guards import RETIRED_CONCEPTS, retired_concept_hits

_REPO = Path(__file__).resolve().parent.parent
# Read at import time, before any ``mem_fs`` fixture patches file I/O.
_BASE_TOML = (_REPO / "maestro.toml").read_text(encoding="utf-8")
_PUBLIC_JS = (_REPO / "maestro" / "dashboard" / "static" / "public.js").read_text(
    encoding="utf-8",
)
_RETIRED_PATHS_PRESENT = {
    rel: (_REPO / rel).exists()
    for rel in (
        "docs/conscious-access.md",
        "tests/test_attend_phase.py",
        "tests/test_conscious_workspace.py",
        "tests/test_consciousness_eval.py",
        "tests/test_counterfactual_probe.py",
        "tests/test_workspace_candidates.py",
        "tests/test_workspace_observer_off.py",
        "tests/test_cli_consciousness.py",
    )
}

_FAKE = Path("/fake/retired")
_RETIRED_MODULES = (
    "maestro.conscious_workspace",
    "maestro.workspace_candidates",
    "maestro.consciousness_eval",
    "maestro.counterfactual_probe",
)
_CITATION_KEYS = {"workspace_moment_id": "cm-1", "workspace_item_ids": ["wi-1"]}
_STALE_FLAGS = (
    ("loop", "conscious_workspace_observe_enabled"),
    ("loop", "conscious_workspace_broadcast_enabled"),
    ("audit", "undefined_coinage_display_enabled"),
    ("audit", "undefined_coinage_directive_enabled"),
)


# ── AC1: the CLI surface is gone ─────────────────────────────────────────────


@pytest.mark.parametrize("argv", [
    ["consciousness-report"],
    ["workspace-counterfactual"],
    ["lexicon", "--undefined"],
])
def test_retired_cli_invocations_do_not_parse(
    mem_fs: dict[str, str], argv: list[str],
) -> None:
    with patch("sys.argv", ["maestro", *argv]), \
            patch("maestro.cli.cmd_lexicon") as mock_cmd, \
            pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    mock_cmd.assert_not_called()


@pytest.mark.parametrize(("flag", "attr"), [
    ("--list", "list"), ("--lint", "lint"), ("--tag-map", "tag_map"),
])
def test_surviving_lexicon_views_still_parse(
    mem_fs: dict[str, str], flag: str, attr: str,
) -> None:
    with patch("sys.argv", ["maestro", "lexicon", flag]), \
            patch("maestro.cli.cmd_lexicon") as mock_cmd:
        cli.main()
    parsed = mock_cmd.call_args.args[0]
    assert getattr(parsed, attr) is True
    assert not hasattr(parsed, "undefined")


def test_cmd_lexicon_runs_without_undefined_view(
    mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    config = Config(memory_dir=_FAKE, workspace=_FAKE)
    cli.cmd_lexicon(argparse.Namespace(list=True, lint=False), config)
    assert "no lexicon entries found" in capsys.readouterr().out


def test_retired_commands_absent_from_sdk_running_set() -> None:
    assert "workspace-counterfactual" not in cli._SDK_RUNNING_COMMANDS
    assert "consciousness-report" not in cli._SDK_RUNNING_COMMANDS
    assert not hasattr(cli, "cmd_consciousness_report")
    assert not hasattr(cli, "cmd_workspace_counterfactual")
    assert not hasattr(cli, "_lexicon_print_undefined")


# ── AC2: the modules, doc and test modules are deleted ──────────────────────


def test_retired_modules_are_absent_from_the_package() -> None:
    present = {m.name for m in pkgutil.iter_modules(maestro.__path__)}
    assert present
    for module in _RETIRED_MODULES:
        assert module.rsplit(".", 1)[1] not in present
        assert not (_REPO / (module.replace(".", "/") + ".py")).exists()
        # Pinned to this checkout's package dir: an editable install elsewhere
        # must not answer for the tree under test.
        leaf = module.rsplit(".", 1)[1]
        assert importlib.machinery.PathFinder.find_spec(leaf, [str(_REPO / "maestro")]) is None


@pytest.mark.parametrize("rel", sorted(_RETIRED_PATHS_PRESENT))
def test_retired_file_is_absent(rel: str) -> None:
    assert _RETIRED_PATHS_PRESENT[rel] is False


# ── AC4: the attend phase and its agent machinery are deleted ───────────────


def test_attend_absent_from_every_phase_table(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    assert "attend" not in _LOOP_PHASES
    assert "attend" not in REGISTERED_PHASE_NAMES
    assert "attend" not in agent._phase_runners
    assert "attend:" not in _PUBLIC_JS
    validate_registered_phase_order(_LOOP_PHASES)


@pytest.mark.parametrize("attr", [
    "_phase_attend",
    "_resolve_active_moment",
    "_deliver_moment_to_consumer",
    "_broadcast_moment_prefix",
    "_finalize_conscious_episode",
    "_active_conscious_moment_id",
    "_active_conscious_moment",
    "_active_broadcast_receipts",
    "_active_cited_plan_ids",
    "_active_cited_task_ids",
    "_pending_crash_gap",
    "conscious_episodes",
])
def test_agent_carries_no_workspace_attribute(make_agent, attr: str) -> None:  # type: ignore[no-untyped-def]
    assert not hasattr(make_agent(), attr)


def test_lifecycle_writers_omit_the_moment_key(
    make_agent, mem_fs: dict[str, str],  # type: ignore[no-untyped-def]
) -> None:
    agent = make_agent()
    path = str(agent.config.lifecycle_path)
    agent._persist_progress(2, "contemplate")
    assert "active_conscious_moment_id" not in json.loads(mem_fs[path])
    agent._write_lifecycle_shutdown()
    assert "active_conscious_moment_id" not in json.loads(mem_fs[path])
    assert not hasattr(agent._lifecycle, "read_active_conscious_moment_id")


@pytest.mark.asyncio
async def test_stale_attend_resume_cursor_restarts_the_iteration(
    make_agent, caplog: pytest.LogCaptureFixture,  # type: ignore[no-untyped-def]
) -> None:
    """A lifecycle file written mid-``attend`` by an older build resumes through
    the unknown-phase fallback instead of raising."""
    agent = make_agent()
    agent._persist_progress(3, "attend")
    agent._install_signal_handlers = MagicMock()
    agent._write_pid_file = MagicMock()
    agent._implement_approved_plans = AsyncMock()
    agent.evolve = AsyncMock()
    agent.shutdown = AsyncMock()
    agent._process_messages = AsyncMock(return_value="")
    agent._respond_to_messages = AsyncMock()
    agent._run_task_phase = AsyncMock()
    agent._audit_self_model = AsyncMock()
    agent.contributions.check_for_contributions = MagicMock()

    with caplog.at_level(logging.WARNING):
        await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)

    assert "Unknown resume phase 'attend'" in caplog.text
    # The restarted iteration ran to completion and the loop shut down cleanly;
    # anchored on shutdown rather than a phase a later lane may retire.
    agent.shutdown.assert_awaited_once()


# ── AC5: the self-awareness server serves only the self-model ───────────────


def test_self_awareness_server_serves_only_read_self_model(mem_fs: dict[str, str]) -> None:
    names = [t.name for t in self_awareness_tools(Consciousness(_FAKE))]
    assert names == ["read_self_model"]
    assert "conscious_episodes" not in inspect.signature(self_awareness_tools).parameters


def test_registry_builders_take_no_episode_backend(mem_fs: dict[str, str]) -> None:
    assert "conscious_episodes" not in inspect.signature(cli._build_agent_tools).parameters
    assert "conscious_episodes" not in inspect.signature(
        cli._build_mcp_serve_registry,
    ).parameters
    registry = cli._build_mcp_serve_registry(Config(memory_dir=_FAKE, workspace=_FAKE))
    names = [t.name for tools in registry.values() for t in tools]
    assert names
    assert not [n for n in names if "read_conscious" in n]


# ── AC6: no signature threads the citation ──────────────────────────────────


def _signatures() -> list[inspect.Signature]:
    from maestro.agent import MaestroAgent
    from maestro.evolution import EvolutionEngine
    from maestro.loop import lifecycle, step_execution, task_record
    from maestro.planner import Planner

    return [
        inspect.signature(EvolutionEngine.propose_plan),
        inspect.signature(EvolutionEngine._plan_from_spec),
        inspect.signature(Planner.decompose),
        inspect.signature(MaestroAgent.run),
        inspect.signature(lifecycle.resolve_preflight_standdown),
        inspect.signature(step_execution.execute_step_groups),
        inspect.signature(task_record.assemble_task_record),
    ]


def test_no_signature_carries_a_workspace_parameter() -> None:
    retired = {
        "workspace_moment", "workspace_moment_id", "workspace_item_ids",
        "admitted_item_ids", "conscious_episodes",
    }
    for sig in _signatures():
        assert retired.isdisjoint(sig.parameters), sig


@pytest.mark.asyncio
async def test_evolve_with_fuel_proposes_without_citation_kwargs(make_agent) -> None:  # type: ignore[no-untyped-def]
    from maestro.evolution_fuel import FuelSelection
    from maestro.loop import self_health

    agent = make_agent()
    agent.config.multi_pr_proposals_enabled = False
    fuel = MagicMock(bypasses_gates=False)
    plan = EvolutionPlan(
        plan_id="p1", title="t", category="maintenance", rationale="r",
        proposed_changes=["c"], files_affected=[], expected_impact="",
    )
    agent.evolution.propose_plan = AsyncMock(return_value=plan)  # type: ignore[method-assign]
    agent.evolution.submit_for_review = AsyncMock()  # type: ignore[method-assign]
    pinned = MagicMock(name="pinned")
    with patch.object(self_health, "pin_gap_plan", return_value=pinned):
        await self_health.evolve_with_fuel(agent, FuelSelection(selected=fuel), None)

    kwargs = agent.evolution.propose_plan.await_args.kwargs
    assert set(kwargs) == {"gap", "session", "tree_reads"}
    assert kwargs["gap"] is fuel
    assert agent.evolution.submit_for_review.await_args.args[0] is pinned


# ── AC7: contemplation and the audit carry no workspace or coinage arm ──────


@pytest.mark.asyncio
async def test_finding_free_audit_does_not_persist_the_self_model(make_agent) -> None:  # type: ignore[no-untyped-def]
    from maestro.loop import self_audit

    agent = make_agent()
    agent.config.audit_impact_review_enabled = False
    agent.config.orphaned_cure_enabled = False
    agent.config.green_ready_handoff_enabled = False
    agent.consciousness.save_self_model = MagicMock()  # type: ignore[method-assign]
    with patch.object(
        self_audit.audit_checks, "check_evolution_impact_reviews", return_value=[],
    ):
        await agent._audit_self_model(1)
    agent.consciousness.save_self_model.assert_not_called()


# ── AC8: legacy rows carrying the citation keys still load ──────────────────


def test_legacy_plan_row_loads_and_hashes_unchanged(mem_fs: dict[str, str]) -> None:
    row = {
        "plan_id": "ep1", "title": "legacy", "category": "capability",
        "rationale": "r", "proposed_changes": ["c"], "files_affected": [],
        "expected_impact": "", "status": "pending_review",
        "created_at": "2026-01-01T00:00:00Z",
    }
    mem_fs[str(_FAKE / "evolution_plans.jsonl")] = (
        json.dumps({**row, **_CITATION_KEYS}) + "\n"
    )
    plan = Memory(_FAKE).get_plan("ep1")
    assert plan is not None
    assert not hasattr(plan, "workspace_moment_id")
    assert not hasattr(plan, "workspace_item_ids")

    mem_fs[str(_FAKE / "evolution_plans.jsonl")] = json.dumps(row) + "\n"
    bare = Memory(_FAKE).get_plan("ep1")
    assert bare is not None
    assert compute_plan_content_hash(plan) == compute_plan_content_hash(bare)


def test_legacy_task_row_loads(mem_fs: dict[str, str]) -> None:
    row = {
        "task_id": "t1", "goal": "g", "plan": [], "outcome": "success",
        "result_summary": "ok", "errors": [], "duration_secs": 1.0,
        "timestamp": "2026-01-01T00:00:00Z", **_CITATION_KEYS,
    }
    mem_fs[str(_FAKE / "task_history.jsonl")] = json.dumps(row) + "\n"
    record = Memory(_FAKE).get_task_record("t1")
    assert isinstance(record, TaskRecord)
    assert not hasattr(record, "workspace_moment_id")


def test_legacy_queue_entry_loads(mem_fs: dict[str, str]) -> None:
    path = _FAKE / "task_queue.json"
    mem_fs[str(path)] = json.dumps([{"task_id": "q1", "goal": "g", **_CITATION_KEYS}])
    [task] = TaskQueue(path).load()
    assert isinstance(task, QueuedTask)
    assert task.task_id == "q1"
    assert not hasattr(task, "workspace_item_ids")


def test_legacy_checkpoint_loads(mem_fs: dict[str, str]) -> None:
    payload = {
        "task_id": "c1", "goal": "g", "source": "self_directed",
        "branch": "maestro/task/c1", "steps": [], **_CITATION_KEYS,
    }
    mem_fs[str(_FAKE / "checkpoints" / "c1.json")] = json.dumps(payload)
    checkpoint = Memory(_FAKE).load_checkpoint("c1")
    assert isinstance(checkpoint, TaskCheckpoint)
    assert not hasattr(checkpoint, "workspace_moment_id")


def test_legacy_sqlite_queue_with_citation_columns_loads() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE task_queue ("
        "position INTEGER PRIMARY KEY, task_id TEXT NOT NULL, goal TEXT NOT NULL, "
        "linked_question TEXT, rationale TEXT, created_at TEXT NOT NULL, "
        "last_touched_at TEXT NOT NULL, acceptance_criteria TEXT, "
        "workspace_moment_id TEXT, workspace_item_ids TEXT)",
    )
    conn.execute(
        "INSERT INTO task_queue VALUES (0, 't1', 'g', NULL, NULL, 'a', 'b', NULL, "
        "'cm-1', '[\"wi-1\"]')",
    )
    conn.commit()
    store = StateStore(connection=conn)
    [task] = store.load_task_queue()
    assert task.task_id == "t1"
    assert not hasattr(task, "workspace_moment_id")
    # INSERT names its columns, so the nullable legacy columns are harmless.
    store.replace_task_queue([QueuedTask(task_id="t2", goal="g2")])
    assert [t.task_id for t in store.load_task_queue()] == ["t2"]


# ── AC9: the four flags are rejected and unregistered ───────────────────────


@pytest.mark.parametrize(("section", "key"), _STALE_FLAGS)
def test_stale_flag_key_is_rejected(
    mem_fs: dict[str, str], section: str, key: str,
) -> None:
    mem_fs["/fake/toml/maestro.toml"] = _BASE_TOML.replace(
        f"[{section}]\n", f"[{section}]\n{key} = false\n", 1,
    )
    with pytest.raises(ValidationError, match=key):
        build_config_via_pydantic(Path("/fake/toml"))


def test_stale_flags_have_no_field_or_manifest_entry() -> None:
    config = Config()
    registered = {f.flag for f in EXPERIMENTAL_FLAGS} | {f.flag for f in CUTOVER_FLAGS}
    for field in (
        "conscious_workspace_observe_enabled",
        "conscious_workspace_broadcast_enabled",
        "audit_undefined_coinage_display_enabled",
        "audit_undefined_coinage_directive_enabled",
    ):
        assert not hasattr(config, field)
        assert field not in registered
    # Control: a surviving flag is still registered, so the check is not vacuous.
    assert "gate_lease_enabled" in registered


# ── AC10: the counterfactual caller is unregistered ─────────────────────────


def test_counterfactual_caller_unregistered() -> None:
    assert "workspace_counterfactual" not in call_policy.CALL_POLICIES
    assert "workspace_counterfactual" not in call_policy.SESSION_LINEAGES
    assert "workspace_counterfactual" not in cost_tracking.CALLER_GROUPS
    assert (
        set(cost_tracking.CALLER_GROUPS) - set(call_policy.CALL_POLICIES)
        == cost_tracking.RETIRED_CALLERS
    )


# ── AC11: the episode table and queue columns are gone ──────────────────────


def test_state_store_has_no_episode_table_or_citation_column() -> None:
    store = StateStore(":memory:")
    tables = {
        row[0]
        for row in store._conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    assert "conscious_episodes" not in tables
    assert not [c for c in state_store._TASK_QUEUE_COLUMNS if "workspace" in c]
    assert not hasattr(state_store, "SqliteConsciousEpisodeLedger")
    assert not hasattr(store, "is_conscious_episodes_seeded")


def test_migration_registry_has_no_episode_entry() -> None:
    store = StateStore(":memory:")
    names = [entry.store_name for entry in store._migration_entries(_FAKE)]
    assert names
    assert "conscious_episodes" not in names


# ── AC12: the retired-concept row bans the concept from coming back ─────────


def _concept() -> Any:
    [concept] = [c for c in RETIRED_CONCEPTS if c.name == "conscious_workspace"]
    return concept


@pytest.mark.parametrize("source", [
    "agent._broadcast_moment_prefix('x')\n",
    "x: ConsciousMoment | None = None\n",
    "COMMANDS = {'consciousness-report'}\n",
    "planner.decompose(goal, workspace_moment=block)\n",
    "rows = self_calibration.CONSCIOUSNESS_CRITERIA\n",
    'def f() -> None:\n    """Read the conscious-access moment."""\n',
])
def test_seeded_reference_is_flagged(source: str) -> None:
    assert retired_concept_hits(source, _concept(), "seeded.py")


def test_unrelated_source_is_not_flagged() -> None:
    source = "def attend_to(x: int) -> int:\n    return x\n"
    assert retired_concept_hits(source, _concept(), "seeded.py") == []
