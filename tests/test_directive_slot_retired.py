"""The next-task directive slot stays retired (proposal 169 step 5, lane r3b).

``SelfModel.next_task_directive``, every bridge that wrote into it, the
dropped-directive ledger, the obsolete-directive actuator, the split-due and
merge-clean promotion directives, their flags and the ``wip_primacy`` structural
guard were deleted. These tests assert *absence* of that machinery, that the
``directive_slot`` concept ban bites on a seeded reference while leaving the
surviving ``directive`` vocabulary alone, and that a legacy self-model file
carrying the key still loads and sheds it on save.
"""

from __future__ import annotations

import ast
import dataclasses
import importlib.util
import json
import tomllib
from pathlib import Path

from maestro import flag_lifecycle
from maestro.agent import MaestroAgent
from maestro.config import Config
from maestro.config_settings import _AuditSettings, _LoopSettings
from maestro.consciousness import Consciousness, SelfModel
from maestro.loop import task_record
from tests.structural_guards import (
    CHOKEPOINT_GUARDS,
    RETIRED_CONCEPTS,
    RetiredConcept,
    retired_concept_hits,
)

_REPO = Path(__file__).resolve().parent.parent
_MAESTRO = _REPO / "maestro"
_RETIRED_FLAGS = (
    "loop_obsolete_directive_actuator_enabled",
    "dropped_directive_replay_enabled",
    "audit_split_due_directive_enabled",
)
_RETIRED_TOML_KEYS = (
    "obsolete_directive_actuator_enabled",
    "dropped_directive_replay_enabled",
    "split_due_directive_enabled",
    "branch_promotion_pressure_enabled",
)


def _concept() -> RetiredConcept:
    (concept,) = [c for c in RETIRED_CONCEPTS if c.name == "directive_slot"]
    return concept


def _settings_names() -> set[str]:
    names: set[str] = set()
    for model in (_LoopSettings, _AuditSettings):
        for name, info in model.model_fields.items():
            names.add(name)
            if info.alias:
                names.add(info.alias)
    return names


def test_directive_slot_concept_sets_are_disjoint() -> None:
    concept = _concept()
    assert concept.identifiers & concept.keyword_args == frozenset()
    assert concept.identifiers & concept.literals == frozenset()
    assert concept.keyword_args & concept.literals == frozenset()


def test_seeded_directive_slot_references_are_flagged() -> None:
    source = (
        "def bridge(model, finding):\n"
        '    """Route through the audit directive bridge."""\n'
        "    model.next_task_directive = finding_to_directive(finding)\n"
        "    offer_directive(model, GENERATION_STANDDOWN_DIRECTIVE)\n"
        "    return 'dropped_directives.jsonl'\n"
    )
    hits = [hit for _line, hit in retired_concept_hits(source, _concept(), "x.py")]
    assert "next_task_directive" in hits
    assert "finding_to_directive" in hits
    assert "offer_directive" in hits
    assert "GENERATION_STANDDOWN_DIRECTIVE" in hits
    assert "'dropped_directives.jsonl'" in hits
    assert any("directive bridge" in hit for hit in hits)


def test_clean_directive_vocabulary_is_not_flagged() -> None:
    source = (
        "from maestro.source_budget import SPLIT_DIRECTIVE_CLUSTERS\n"
        "def route(goal):\n"
        "    request = PendingPRRequest(directive=goal)\n"
        "    if _is_pure_quality_gates_directive(goal):\n"
        "        return 'directive_set', SPLIT_DIRECTIVE_CLUSTERS\n"
        "    return request\n"
    )
    assert retired_concept_hits(source, _concept(), "x.py") == []


def test_self_model_has_no_directive_field() -> None:
    names = {f.name for f in dataclasses.fields(SelfModel)}
    assert "next_task_directive" not in names
    assert hasattr(Consciousness, "MAX_DIRECTIVE_CHARS") is False


def test_legacy_directive_key_loads_and_is_shed_on_save(
    mem_fs: dict[str, str],
) -> None:
    data_dir = Path("/fake/directive-slot")
    model_path = str(data_dir / "self_model.json")
    mem_fs[model_path] = json.dumps({
        "open_questions": ["Is the slot gone?"],
        "next_task_directive": "Fire: a legacy directive",
    })
    consciousness = Consciousness(data_dir)
    model = consciousness.load_self_model()
    assert model.open_questions == ["Is the slot gone?"]
    consciousness.save_self_model(model)
    persisted = json.loads(mem_fs[model_path])
    assert "next_task_directive" not in persisted
    assert persisted["open_questions"] == ["Is the slot gone?"]


def test_wip_primacy_guard_retired() -> None:
    names = {guard.name for guard in CHOKEPOINT_GUARDS}
    assert "wip_primacy" not in names
    assert "wip_definition" in names


def test_branch_promotion_pressure_surface_is_gone() -> None:
    flag = "branch_promotion_pressure_enabled"
    assert flag not in {f.name for f in dataclasses.fields(Config)}
    assert flag not in _settings_names()
    lifecycle_flags = {
        entry.flag
        for group in (
            flag_lifecycle.EXPERIMENTAL_FLAGS,
            flag_lifecycle.CUTOVER_FLAGS,
            flag_lifecycle.PROD_ONLY_CANARIES,
            flag_lifecycle.PROD_ONLY_DISABLED,
        )
        for entry in group
    }
    assert flag not in lifecycle_flags
    assert hasattr(task_record, "apply_merge_clean_promotion_directive") is False


def test_retired_flags_absent() -> None:
    config_fields = {f.name for f in dataclasses.fields(Config)}
    settings = _settings_names()
    experimental = {entry.flag for entry in flag_lifecycle.EXPERIMENTAL_FLAGS}
    for flag in _RETIRED_FLAGS:
        assert flag not in config_fields
        assert flag not in settings
        assert flag not in experimental
    for toml_name in ("maestro.toml", "maestro.production.toml"):
        parsed = tomllib.loads((_REPO / toml_name).read_text(encoding="utf-8"))
        for section in parsed.values():
            if not isinstance(section, dict):
                continue
            for key in _RETIRED_TOML_KEYS:
                assert key not in section, f"{toml_name}: {key}"


def test_agent_and_assembly_carry_no_dropped_directive_backend() -> None:
    assert "dropped_directives" not in MaestroAgent.__annotations__
    tree = ast.parse(
        (_MAESTRO / "loop" / "assembly.py").read_text(encoding="utf-8"),
    )
    written = {
        target.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        for target in node.targets
        if isinstance(target, ast.Attribute)
    }
    assert "dropped_directives" not in written
    assert "settled_verdicts" in written


def test_directive_modules_deleted() -> None:
    for name in ("maestro.directive_ledger", "maestro.loop.obsolete_directive"):
        relative = Path(*name.split(".")).with_suffix(".py")
        assert not (_REPO / relative).exists()
        spec = importlib.util.find_spec(name)
        # A sibling checkout's editable install may still resolve the name;
        # it must never resolve inside this tree.
        origin = "" if spec is None else str(spec.origin)
        assert not origin.startswith(str(_MAESTRO))
