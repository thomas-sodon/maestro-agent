"""Self-directed task generation stays retired (proposal 169 step 4, lane r3).

The ``generate_task`` phase, its curator, the task-gate registry, the cost gate,
the criteria-anchored outcome override, the task-premise ledger and the
``list-gates`` CLI were deleted. These tests assert *absence* of that machinery
and that the behaviour which survives it still works: a legacy queue head is
still served with its advisory premise report, the reality inventory still
lists the dequeue gates, the cluster and restatement prunes still run from
PR-remediation preemption, and legacy state still loads. No absolute counts
are pinned.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib
import importlib.util
import inspect
import json
import re
import sqlite3
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import cli
from maestro.call_policy import CALL_POLICIES, SESSION_LINEAGES, tier_of
from maestro.config import SDK_PHASE_NAMES, Config
from maestro.cost_tracking import CALLER_GROUPS, RETIRED_CALLERS
from maestro.lexicon import load_lexicon
from maestro.loop import iteration as iteration_module
from maestro.loop.lifecycle import (
    _BUDGET_GATED_PHASES,
    _FOCUS_SUPPRESSED_PHASES,
)
from maestro.loop.phases import REGISTERED_PHASE_NAMES
from maestro.loop.pr_remediation import _DEQUEUE_GATE_TABLE, gate_order
from maestro.loop.step_execution import execute_step_groups
from maestro.loop.task_outcome import classify_task_outcome
from maestro.loop.task_record import assemble_task_record
from maestro.memory import Memory, PlanStep, TaskCheckpoint, TaskRecord
from maestro.reality_inventory import InventorySources, build_reality_inventory
from maestro.state_store import StateStore
from maestro.task_queue import QueuedTask, TaskQueue
from maestro.tool_surface import TOOL_FREE
from tests.structural_guards import RETIRED_CONCEPTS, retired_concept_hits

_REPO = Path(__file__).resolve().parent.parent
_MAESTRO = _REPO / "maestro"
_RETIRED_MODULES = (
    "maestro.loop.task_generation",
    "maestro.task_gates",
    "maestro.task_cost_gate",
)
_RETIRED_CALLER_TAGS = (
    "generate_task",
    "task_generation_session",
    "assess_criteria_outcome",
)


def test_retired_modules_are_gone() -> None:
    for name in _RETIRED_MODULES:
        relative = Path(*name.split(".")).with_suffix(".py")
        assert not (_REPO / relative).exists()
        spec = importlib.util.find_spec(name)
        # A sibling checkout's editable install may still resolve the name;
        # it must never resolve inside this tree.
        assert spec is None or not str(spec.origin).startswith(str(_MAESTRO))


def test_file_path_extractor_lives_in_agent() -> None:
    from maestro import agent

    assert agent._extract_file_paths("fix maestro/a.py and maestro/a.py") == [
        "maestro/a.py",
    ]
    assert agent._FILE_PATH_RE.pattern == r"(?:[\w.-]+/)+[\w.-]+\.py"
    assert not hasattr(agent.MaestroAgent, "_check_issue_preconditions")


@pytest.mark.asyncio
async def test_legacy_queue_head_gets_premise_report(make_agent) -> None:  # type: ignore[no-untyped-def]
    """A popped legacy head naming a missing ``.py`` reaches ``run`` with the report."""
    agent = make_agent()
    agent.task_queue.save([
        QueuedTask(task_id="q1", goal="Repair maestro/nope.py handling"),
    ])
    agent.run = AsyncMock(return_value=MagicMock())  # type: ignore[method-assign]
    with patch("maestro.agent.finish_task_phase", new=AsyncMock()):
        await agent._run_task_phase()

    agent.run.assert_awaited_once()
    args, kwargs = agent.run.await_args
    assert args[0] == "Repair maestro/nope.py handling"
    assert kwargs["source"] == "self_directed"
    assert "## PREMISE REPORT" in kwargs["context"]
    assert "- maestro/nope.py" in kwargs["context"]
    assert "acceptance_criteria" not in kwargs
    assert agent.task_queue.load() == []


@pytest.mark.asyncio
async def test_empty_queue_runs_nothing(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.run = AsyncMock()  # type: ignore[method-assign]
    await agent._run_task_phase()
    agent.run.assert_not_awaited()


def test_gate_order_reads_dequeue_table() -> None:
    assert gate_order() == [state.value for state, _fn in _DEQUEUE_GATE_TABLE]
    assert gate_order()


def test_inventory_emits_dequeue_gate_capabilities() -> None:
    sources = InventorySources(gate_names=frozenset(gate_order()))
    capabilities = build_reality_inventory(sources).shipped_capabilities
    for name in gate_order():
        assert f"gate:{name}" in capabilities


def test_generate_task_phase_and_master_switch_are_gone(make_agent) -> None:  # type: ignore[no-untyped-def]
    """AC4: the phase is out of every phase set, the surfaces and the switch."""
    agent = make_agent()
    assert "generate_task" not in iteration_module._LOOP_PHASES
    assert "generate_task" not in REGISTERED_PHASE_NAMES
    assert "generate_task" not in _BUDGET_GATED_PHASES
    assert "generate_task" not in _FOCUS_SUPPRESSED_PHASES
    assert "generate_task" not in agent._phase_runners
    for attr in ("generate_task", "_phase_generate_task", "_task_generator"):
        assert not hasattr(agent, attr)
    static = _MAESTRO / "dashboard" / "static"
    assert "generate_task" not in (static / "public.js").read_text(encoding="utf-8")
    assert "generate_task" not in (static / "public.css").read_text(encoding="utf-8")
    assert "task_generation" not in SDK_PHASE_NAMES
    field_names = {f.name for f in dataclasses.fields(Config)}
    assert "self_directed_tasks_enabled" not in field_names
    lifecycle_src = (_MAESTRO / "loop" / "lifecycle.py").read_text(encoding="utf-8")
    phase_will_run = next(
        node for node in ast.walk(ast.parse(lifecycle_src))
        if isinstance(node, ast.FunctionDef) and node.name == "phase_will_run"
    )
    literals = {
        node.value for node in ast.walk(phase_will_run)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }
    assert "generate_task" not in literals


def test_legacy_generate_task_cursor_resumes_at_run_task() -> None:
    successors = iteration_module._RETIRED_PHASE_SUCCESSORS
    assert successors["generate_task"] == "run_task"
    assert successors["generate_task"] in iteration_module._LOOP_PHASES


def test_retired_callers_keep_their_groups() -> None:
    for caller in _RETIRED_CALLER_TAGS:
        assert caller not in CALL_POLICIES
        assert caller in RETIRED_CALLERS
        assert caller in CALLER_GROUPS
    for opener, members in SESSION_LINEAGES.items():
        assert opener not in _RETIRED_CALLER_TAGS
        assert members.isdisjoint(_RETIRED_CALLER_TAGS)
    assert CALLER_GROUPS["generate_task"] == "Task Generation"


def test_seam_caller_is_a_live_tool_free_default_caller() -> None:
    from tests.support.seam_tags import SEAM_CALLER

    policy = CALL_POLICIES[SEAM_CALLER]
    assert policy.surface == TOOL_FREE
    assert tier_of(SEAM_CALLER) == tier_of("rejection_classifier")
    assert SEAM_CALLER not in _RETIRED_CALLER_TAGS


@pytest.mark.parametrize("argv", [["list-gates"], ["plan-validity", "--last", "5"]])
def test_list_gates_and_premise_backend_are_gone(
    mem_fs: dict[str, str], argv: list[str],
) -> None:
    with patch("sys.argv", ["maestro", *argv]), pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2
    assert not hasattr(cli, "cmd_list_gates")
    assert not hasattr(cli, "_build_premise_backend")


def test_plan_validity_payload_has_no_task_premise() -> None:
    from maestro.planning.plan_validity_report import (
        build_plan_validity_report,
        report_payload,
    )

    report = build_plan_validity_report(
        plans=[], rejections=[], cost_samples=[], history=[],
    )
    payload = report_payload(report)
    assert "premise_accuracy" not in payload
    folded = payload["folded"]
    assert isinstance(folded, dict)
    assert "premise_accuracy" not in folded
    assert "plan_premise_accuracy" in payload


def test_no_acceptance_criteria_plumbing() -> None:
    from maestro.agent import MaestroAgent

    for func in (
        classify_task_outcome, MaestroAgent.run, MaestroAgent.resume_task,
        execute_step_groups, assemble_task_record,
    ):
        params = inspect.signature(func).parameters
        assert "acceptance_criteria" not in params
        assert "criteria_verdicts" not in params
    for cls in (TaskRecord, TaskCheckpoint, QueuedTask):
        names = {f.name for f in dataclasses.fields(cls)}
        assert "acceptance_criteria" not in names
        assert "criteria_verdicts" not in names
    assert not hasattr(MaestroAgent, "_assess_criteria_outcome")


def test_legacy_rows_load(mem_fs: dict[str, str]) -> None:
    data = Path("/fake/legacy")
    mem_fs[str(data / "task_history.jsonl")] = json.dumps({
        "task_id": "t1", "goal": "g", "plan": [], "outcome": "success",
        "result_summary": "ok", "errors": [], "duration_secs": 1.0,
        "timestamp": "2026-08-01T00:00:00+00:00",
        "criteria_verdicts": [{"criterion": "c", "verdict": "MET"}],
    }) + "\n"
    mem_fs[str(data / "checkpoints" / "t2.json")] = json.dumps({
        "task_id": "t2", "goal": "resume", "branch": "maestro/task/t2",
        "acceptance_criteria": ["legacy"],
    })
    memory = Memory(data)
    tasks = memory.get_recent_tasks(5)
    assert [t.task_id for t in tasks] == ["t1"]
    checkpoint = memory.load_checkpoint("t2")
    assert checkpoint is not None
    assert checkpoint.goal == "resume"

    queue_path = data / "task_queue.json"
    mem_fs[str(queue_path)] = json.dumps([
        {"task_id": "q1", "goal": "legacy head", "acceptance_criteria": ["a"]},
    ])
    assert [q.goal for q in TaskQueue(queue_path).load()] == ["legacy head"]


def test_legacy_sqlite_task_queue_loads() -> None:
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE task_queue ("
        "position INTEGER PRIMARY KEY, task_id TEXT NOT NULL, goal TEXT NOT NULL, "
        "linked_question TEXT, rationale TEXT, created_at TEXT NOT NULL, "
        "last_touched_at TEXT NOT NULL, acceptance_criteria TEXT)",
    )
    conn.execute(
        "INSERT INTO task_queue VALUES (0, 'q1', 'legacy', NULL, NULL, 'a', 'b', ?)",
        (json.dumps(["c"]),),
    )
    conn.commit()
    store = StateStore(connection=conn)
    loaded = store.load_task_queue()
    assert [q.task_id for q in loaded] == ["q1"]
    store.replace_task_queue([QueuedTask(task_id="q2", goal="new", created_at="a",
                                         last_touched_at="b")])
    assert [q.task_id for q in store.load_task_queue()] == ["q2"]


_DELETED_FIELDS = (
    "self_directed_tasks_enabled", "task_queue_max",
    "loop_pending_cluster_sweep_enabled", "loop_restatement_sweep_enabled",
    "loop_plan_review_expiry_days", "experiment_cadence",
    "promotable_backlog_directive_enabled", "promotable_backlog_threshold",
    "promotable_branch_hint_enabled", "promotable_branch_max_shown",
    "prior_task_context_enabled", "integration_cadence",
    "investigation_streak_enabled", "investigation_streak_threshold",
    "investigation_rate_enabled", "investigation_rate_window",
    "investigation_rate_threshold", "branchless_streak_threshold",
    "readmission_construction_directive_enabled",
    "readmission_construction_ratio_threshold", "quiet_skip_enabled",
    "compound_scope_gate_enabled", "investigation_observable_gate_enabled",
    "phantom_premise_gate_enabled", "audit_stall_threshold",
    "audit_stall_block_enabled", "audit_stale_entry_enabled", "work_task_framing",
)
_DELETED_TOML_KEYS = (
    "task_framing", "task_queue_max", "pending_cluster_sweep_enabled",
    "restatement_sweep_enabled", "plan_review_expiry_days",
    "self_directed_tasks_enabled", "quiet_skip_enabled",
    "phantom_premise_gate_enabled", "stall_threshold", "stall_block_enabled",
    "stale_entry_enabled", "experiment_cadence",
)


def test_deleted_config_fields_and_toml_keys_are_gone() -> None:
    field_names = {f.name for f in dataclasses.fields(Config)}
    for name in _DELETED_FIELDS:
        assert name not in field_names
    for toml in ("maestro.toml", "maestro.production.toml"):
        text = (_REPO / toml).read_text(encoding="utf-8")
        keys = set(re.findall(r"^(\w+)\s*=", text, re.MULTILINE))
        for key in _DELETED_TOML_KEYS:
            assert key not in keys, f"{toml}: {key}"


def test_archive_floor_ignores_review_expiry() -> None:
    assert "loop_plan_review_expiry_days" not in {
        f.name for f in dataclasses.fields(Config)
    }
    # The 168h dashboard window is the floor: 8 days clears it, 7 does not.
    Config(archive_threshold_days=8).validate()
    with pytest.raises(ValueError, match="archive_threshold_days"):
        Config(archive_threshold_days=7).validate()


def test_self_directed_generation_concept_bites() -> None:
    concept = next(
        c for c in RETIRED_CONCEPTS if c.name == "self_directed_generation"
    )
    for name in sorted(concept.identifiers):
        assert retired_concept_hits(f"x = {name}\n", concept, "agent.py")
    for literal in sorted(concept.literals):
        assert retired_concept_hits(f"x = {literal!r}\n", concept, "agent.py")
    assert retired_concept_hits(
        "x = 'see the task-gate registry'\n", concept, "agent.py",
    )
    assert retired_concept_hits(
        "x = 'generate_task'\n", concept, "cost_tracking.py",
    ) == []
    assert retired_concept_hits("x = 'wip_primacy'\n", concept, "agent.py") == []


def _scope_names(body: list[ast.stmt]) -> set[str]:
    """Names one module or class body defines, recursing into nested classes.

    Function bodies are never entered, so a local variable cannot pass for a
    defined sensor symbol.
    """
    names: set[str] = set()
    for node in body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.ClassDef):
            names.add(node.name)
            names |= _scope_names(node.body)
        elif isinstance(node, ast.Assign):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return names


def _defined_names() -> set[str]:
    names: set[str] = set()
    for path in _MAESTRO.rglob("*.py"):
        names |= _scope_names(ast.parse(path.read_text(encoding="utf-8")).body)
    return names


def test_defined_names_skips_function_locals() -> None:
    tree = ast.parse(
        "X = 1\nY: int = 2\nclass C:\n    Z = 3\n    def m(self):\n"
        "        local_a = 4\ndef f():\n    local_b = 5\n",
    )
    assert _scope_names(tree.body) == {"X", "Y", "C", "Z", "m", "f"}


def test_every_tag_map_sensor_names_a_live_symbol() -> None:
    entries = load_lexicon(_REPO / "docs" / "lexicon.md")
    rows = [e for e in entries if e.minted == "behavioral-sensor tag map"]
    assert rows
    defined = _defined_names()
    for entry in rows:
        spans = re.findall(r"`([^`]+)`", entry.anchor)
        assert spans, entry.term
        for span in spans:
            for symbol in re.findall(r"[A-Za-z_]\w*", span):
                assert symbol in defined, f"{entry.term}: {span}"


def test_sweeps_still_wired_from_preemption() -> None:
    source = (_MAESTRO / "loop" / "pr_remediation.py").read_text(encoding="utf-8")
    func = next(
        node for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.FunctionDef)
        and node.name == "_preempt_yielded_slot_with_owned_prune"
    )
    calls = {
        node.func.attr: {kw.arg for kw in node.keywords}
        for node in ast.walk(func)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert {"threshold", "min_cluster_size"} <= calls["sweep_clustered_pending_plans"]
    assert "threshold" in calls["sweep_restatement_pending_plans"]
    assert not hasattr(Memory, "sweep_expired_pending_plans")


def test_owed_act_divergence_island_is_gone() -> None:
    """The WIP-handoff divergence measure died with its only consumer.

    ``HANDOFF_DIRECTIVE_GATE`` and its detail parser fed only
    ``measure_owed_act_divergence`` (read by the deleted known-state
    formatter), never ``owned-acts``, whose handoff rows come from
    ``HANDOFF_DELIVERED`` deeds. The island is deleted and ``owned-acts``
    still renders from its own readers.
    """
    from maestro import remediation_tracker

    for name in (
        "HANDOFF_DIRECTIVE_GATE", "measure_owed_act_divergence",
        "format_owed_act_divergence", "OwedActDivergence",
    ):
        assert not hasattr(remediation_tracker, name)
    assert callable(remediation_tracker.read_handoff_deed_acts)
    assert callable(remediation_tracker.format_owned_acts_report)


def test_task_outcome_is_step_derived_without_a_criteria_override() -> None:
    """With the 4b override gone the outcome follows the steps alone.

    ``classify_task_outcome`` is pure, so this pins the shape of its verdict,
    not the absence of an SDK call: that is guaranteed by the unregistered
    ``assess_criteria_outcome`` caller and the retired-literal ban pinned above.
    """
    step = PlanStep(step_id="s1", description="do it", status="done")
    assert classify_task_outcome(steps=[step], all_output=["ok"]) == (
        "success", 0,
    )


def test_prediction_rows_reader_tolerates_bad_input(mem_fs: dict[str, str]) -> None:
    from maestro.audit_checks_calibration import (
        PREDICTIONS_FILENAME,
        load_all_predictions,
    )

    data = Path("/fake/predictions")
    assert load_all_predictions(data) == []
    mem_fs[str(data / PREDICTIONS_FILENAME)] = (
        '{"task_id": "a"}\n\nnot json\n[1, 2]\n'
    )
    assert load_all_predictions(data) == [{"task_id": "a"}]
    with patch("builtins.open", side_effect=OSError("boom")):
        assert load_all_predictions(data) == []
