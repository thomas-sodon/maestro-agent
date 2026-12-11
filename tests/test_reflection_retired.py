"""Proposal 169 step 2 — the priced reflection loop is gone and stays gone.

Asserts absence only: retired modules, callers, the reflection surface, the
``contemplate`` phase, CLI subcommands, config fields, the self-model reflection
half and the ten self-claim audit rules. Legacy ``self_model.json`` and
``lifecycle.json`` files still load, and the next write drops the retired keys.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path
from unittest.mock import patch

import pydantic
import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent

_RETIRED_MODULES = (
    "maestro.loop.contemplation",
    "maestro.loop.known_state",
    "maestro.prompts.reflection",
    "maestro.self_calibration",
    "maestro.reflection_retrieval",
    "maestro.fork_authorship",
    "maestro.question_eviction",
)

_RETIRED_CALLERS = (
    "introspect",
    "update_self_model",
    "contemplation_session",
    "distill_findings",
    "rejection_self_model_session",
)

_RETIRED_FIELDS = (
    "loop_contemplate_every",
    "loop_restatement_concept_key_enabled",
    "self_model_external_anchor_enabled",
    "grounded_reflection_enabled",
    "stale_repeat_bet_guard_enabled",
    "retire_unlanded_limitations_enabled",
    "generative_debt_threshold",
    "audit_self_calibration_enabled",
    "audit_calibration_verdict_authority_enabled",
    "audit_evidence_bound_claims_enabled",
    "audit_refutation_accountability_enabled",
    "audit_refutation_rejection_cycles",
    "audit_reality_refutation_enabled",
    "audit_reality_refutation_display_enabled",
    "audit_reality_refutation_threshold",
    "audit_closed_reference_enabled",
    "audit_ungrounded_closure_enabled",
    "audit_costume_display_enabled",
    "audit_flag_horizon_display_enabled",
    "audit_split_due_sensor_enabled",
)

_RETIRED_RULES = (
    "check_success_claim_vs_rate",
    "check_stability_claim_vs_failure_streak",
    "check_repeated_error_without_limitation",
    "check_repeated_target_attempt",
    "check_stalled_question",
    "check_stale_self_model_entry",
    "check_unbound_capability_claim",
    "check_closed_reference_claim",
    "check_ungrounded_question_closure",
    "check_kept_task_not_promoted",
)

_RETIRED_RULE_KEYS = (
    "success_claim_vs_rate",
    "stability_claim_vs_failure_streak",
    "repeated_error_without_limitation",
    "repeated_target_attempt",
    "stalled_question",
    "stale_entry",
    "unbound_capability_claim",
    "closed_reference",
    "ungrounded_question_closure",
    "kept_task_not_promoted",
)


def _importable_from_this_tree(module: str) -> bool:
    """Whether *module* resolves to a file inside this checkout's ``maestro/``.

    A sibling checkout's editable-install finder can resolve a name this tree
    deleted; only a spec rooted in this tree counts as present.
    """
    import maestro

    root = Path(maestro.__file__).resolve().parent
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:
        return False
    if spec is None or spec.origin is None:
        return False
    return Path(spec.origin).resolve().is_relative_to(root)


def test_importable_from_this_tree_detects_live_module() -> None:
    assert _importable_from_this_tree("maestro.consciousness") is True
    assert _importable_from_this_tree("maestro.no_such_module_169") is False
    assert _importable_from_this_tree("no_such_package_169.child") is False


@pytest.mark.parametrize("module", _RETIRED_MODULES)
def test_retired_modules_absent(module: str) -> None:
    assert _importable_from_this_tree(module) is False


def test_calibration_modules_absent() -> None:
    from maestro import audit_checks, audit_checks_calibration

    assert _importable_from_this_tree("maestro.self_calibration") is False
    for name in (
        "record_reflection_prediction",
        "record_reflection_verdict",
        "load_open_reflection_bets",
        "build_calibration_evidence",
        "measure_self_calibration",
        "measure_narration_conversion",
    ):
        assert not hasattr(audit_checks_calibration, name)
    assert not hasattr(audit_checks, "CALIBRATION_VERDICT_AUTHORITY_GATE")


def test_retired_callers() -> None:
    from maestro.call_policy import CALL_POLICIES, SESSION_LINEAGES
    from maestro.config import SDK_PHASE_NAMES
    from maestro.cost_tracking import CALLER_GROUPS, RETIRED_CALLERS

    lineage_members = {m for members in SESSION_LINEAGES.values() for m in members}
    for caller in _RETIRED_CALLERS:
        assert caller not in CALL_POLICIES
        assert caller not in SESSION_LINEAGES
        assert caller not in lineage_members
        assert caller in RETIRED_CALLERS
        assert caller in CALLER_GROUPS
    assert "contemplation" not in SDK_PHASE_NAMES


def test_reflection_surface_unregistered() -> None:
    from maestro import tool_surface

    assert "reflection_read_only" not in tool_surface.NAMED_SURFACES
    assert frozenset(
        {tool_surface.TREE_READ_ONLY, tool_surface.PLANNING_READ_ONLY},
    ) == tool_surface.RUNTIME_GROUNDED_SURFACES
    assert not hasattr(tool_surface, "REFLECTION_READ_ONLY")


def test_contemplate_phase_unregistered(make_agent) -> None:  # type: ignore[no-untyped-def]
    from maestro.agent import MaestroAgent
    from maestro.loop.iteration import _LOOP_PHASES
    from maestro.loop.lifecycle import _BUDGET_GATED_PHASES
    from maestro.loop.phases import REGISTERED_PHASE_NAMES

    assert "contemplate" not in _LOOP_PHASES
    assert "contemplate" not in REGISTERED_PHASE_NAMES
    assert "contemplate" not in _BUDGET_GATED_PHASES
    agent = make_agent()
    assert "contemplate" not in agent._phase_runners
    js = (
        Path(__file__).resolve().parents[1]
        / "maestro" / "dashboard" / "static" / "public.js"
    ).read_text(encoding="utf-8")
    phase_keys = set(re.findall(r"^\s+([a-z_]+):\s+\{ label:", js, re.MULTILINE))
    assert "respond_to_messages" in phase_keys
    assert "contemplate" not in phase_keys
    for attr in ("contemplate", "_phase_contemplate", "_get_or_create_session", "_session_a"):
        assert not hasattr(MaestroAgent, attr)
        assert not hasattr(agent, attr)


@pytest.mark.parametrize(
    "command", ["contemplate", "list-limitations", "measure-fork-authorship"],
)
def test_cli_rejects_retired_subcommands(command: str) -> None:
    from maestro import cli

    with patch("sys.argv", ["maestro", command]), pytest.raises(SystemExit) as excinfo:
        cli.main()
    assert excinfo.value.code == 2
    assert "contemplate" not in cli._SDK_RUNNING_COMMANDS


@pytest.mark.parametrize("field", _RETIRED_FIELDS)
def test_config_fields_absent(field: str) -> None:
    from maestro.config import Config

    assert field not in Config.__dataclass_fields__


def test_overlay_carrying_retired_key_fails_to_load() -> None:
    from maestro.config_settings import _AuditSettings, _LoopSettings

    for model, key in (
        (_LoopSettings, "contemplate_every"),
        (_AuditSettings, "reality_refutation_enabled"),
    ):
        with pytest.raises(pydantic.ValidationError) as excinfo:
            model(**{key: 1})
        extra = [
            e["loc"] for e in excinfo.value.errors() if e["type"] == "extra_forbidden"
        ]
        assert extra == [(key,)]


def test_committed_tomls_load() -> None:
    from maestro.config import Config

    with patch.dict("os.environ", {"MAESTRO_ENV": ""}):
        base = Config.from_env(config_dir=_REPO_ROOT)
    with patch.dict("os.environ", {"MAESTRO_ENV": "production"}):
        prod = Config.from_env(config_dir=_REPO_ROOT)
    assert base.lifecycle_path.name == "lifecycle.json"
    assert prod.lifecycle_path.name == "lifecycle.json"


def test_consciousness_reflection_absent() -> None:
    from maestro import consciousness
    from maestro.consciousness import Consciousness, SelfModel

    for attr in (
        "introspect",
        "update_self_model",
        "surface_limitations_as_questions",
        "load_archived_items",
        "_is_compound_item",
    ):
        assert not hasattr(Consciousness, attr)
    assert "claim_evidence" not in SelfModel.__dataclass_fields__
    assert "surprise_count" not in SelfModel.__dataclass_fields__
    assert not hasattr(consciousness, "claim_key")


def test_legacy_self_model_drops_retired_keys(mem_fs: dict[str, str]) -> None:
    from maestro.consciousness import Consciousness

    root = Path("/fake/legacy")
    c = Consciousness(root)
    legacy = {
        "identity_statements": ["I build"],
        "values": ["care"],
        "surprise_count": 4,
        "claim_evidence": {"k": {"citation": "TASK t1"}},
    }
    (root / "self_model.json").write_text(json.dumps(legacy), encoding="utf-8")
    model = c.load_self_model()
    assert model.identity_statements == ["I build"]
    c.save_self_model(model)
    raw = json.loads((root / "self_model.json").read_text(encoding="utf-8"))
    assert "surprise_count" not in raw
    assert "claim_evidence" not in raw


def test_over_cap_save_writes_no_archive(mem_fs: dict[str, str]) -> None:
    from maestro.consciousness import Consciousness, SelfModel

    root = Path("/fake/cap")
    c = Consciousness(root)
    over = Consciousness.MAX_LIST_ITEMS + 3
    saved = c.save_self_model(SelfModel(values=[f"v{i}" for i in range(over)]))
    assert len(saved.values) == Consciousness.MAX_LIST_ITEMS
    assert not (root / "self_model_archive.jsonl").exists()


def test_seed_default_limitations_idempotent() -> None:
    from maestro.consciousness import Consciousness, SelfModel

    model = SelfModel()
    assert Consciousness.seed_default_limitations(model) is True
    snapshot = list(model.limitations_known)
    assert Consciousness.seed_default_limitations(model) is False
    assert model.limitations_known == snapshot


def test_legacy_lifecycle_resumes(make_agent) -> None:  # type: ignore[no-untyped-def]
    from maestro.loop.iteration import _LOOP_PHASES

    agent = make_agent()
    legacy = {
        "iteration": 4,
        "next_phase": "contemplate",
        "reflection": "old reflection",
        "message_context": "old message",
        "session_a_id": "ses_a",
        "session_b_id": "ses_b",
    }
    agent.config.lifecycle_path.write_text(json.dumps(legacy), encoding="utf-8")
    progress = agent._read_lifecycle_progress()
    assert progress[1] == 4
    assert progress[2] == "contemplate"
    assert progress[6] == "ses_b"
    # The unknown-phase restart branch fires: the cursor names no live phase.
    assert progress[2] not in _LOOP_PHASES
    agent._persist_progress(4, _LOOP_PHASES[0])
    data = json.loads(agent.config.lifecycle_path.read_text(encoding="utf-8"))
    for key in ("reflection", "session_a_id", "message_context"):
        assert key not in data
    assert "session_b_id" in data


def test_retired_audit_rules_unregistered() -> None:
    from maestro import audit_checks

    registered = {fn.__name__ for fn in audit_checks._registered_audit_checks()}
    for name in _RETIRED_RULES:
        assert name not in registered
        assert not hasattr(audit_checks, name)
    for key in _RETIRED_RULE_KEYS:
        assert key not in audit_checks.RULE_AUTHORITY
    assert not hasattr(audit_checks, "run_all_checks")


def test_reality_refuted_claim_unparsed() -> None:
    from maestro.standdown_validity import parse_standdown_claim

    assert parse_standdown_claim("reality-refuted") is None


def test_flag_manifests_name_no_deleted_flag() -> None:
    from maestro import flag_lifecycle
    from maestro.loop import lifecycle

    named = (
        {f.flag for f in flag_lifecycle.EXPERIMENTAL_FLAGS}
        | {f.flag for f in flag_lifecycle.PROD_ONLY_CANARIES}
        | set(flag_lifecycle.PROD_ONLY_CANARY_BASELINE)
        | {f.flag for f in flag_lifecycle.CUTOVER_FLAGS}
    )
    for field in _RETIRED_FIELDS:
        assert field not in named
    reuse = next(
        f for f in flag_lifecycle.CUTOVER_FLAGS if f.flag == "enable_session_reuse"
    )
    assert reuse.off_path_symbol == "open_run_session"
    assert hasattr(lifecycle, reuse.off_path_symbol)


def test_only_slot_b_session_id_is_settable(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent._set_slot_session_id("b", "ses_b")
    assert agent._iter_session_b_id == "ses_b"
    with pytest.raises(ValueError, match="unknown session slot: 'a'"):
        agent._set_slot_session_id("a", "ses_a")


@pytest.mark.asyncio
async def test_legacy_contemplate_cursor_resumes_at_its_successor(
    make_agent, caplog: pytest.LogCaptureFixture,  # type: ignore[no-untyped-def]
) -> None:
    """A lifecycle file written at the retired ``contemplate`` cursor resumes
    at ``respond_to_messages`` with the persisted reply context restored, so
    a message read before the deploy still gets its reply."""
    import logging
    from unittest.mock import AsyncMock, MagicMock

    agent = make_agent()
    agent._iter_reply_context = "Thomas: hello"
    agent._persist_progress(3, "contemplate")
    agent._iter_reply_context = ""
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

    with caplog.at_level(logging.INFO):
        await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)

    assert "Unknown resume phase" not in caplog.text
    assert "Resuming loop at iteration 3 phase contemplate" in caplog.text
    agent._process_messages.assert_not_awaited()
    agent._respond_to_messages.assert_awaited_once()
    assert agent._respond_to_messages.await_args.args[0] == "Thomas: hello"
    agent.shutdown.assert_awaited_once()
