"""Proposal 169 step 7 (r5): the phantom audit rules 12, 14, 19 and 20 are retired.

Pins the deletion: the four rule callables, their ``AuditKind`` literals and
``RULE_AUTHORITY`` keys, the phantom-landing metric and its CLI subcommand, the
claimed-escalation writer, the unconfirmed-landing store migration and the seven
``[audit]`` flags are gone from every surface, while rule 21
(``check_reconcile_near_miss``) survives end to end.
"""

from __future__ import annotations

import dataclasses
import tomllib
from pathlib import Path
from typing import get_args
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from maestro import audit_checks, audit_checks_phantom, escalation_bridge
from maestro.audit_checks import RULE_AUTHORITY, AuditKind, _registered_audit_checks
from maestro.config import Config
from maestro.config_settings import _AuditSettings, build_config_via_pydantic
from maestro.flag_lifecycle import (
    EXPERIMENTAL_FLAGS,
    PROD_ONLY_CANARIES,
    PROD_ONLY_CANARY_BASELINE,
)
from maestro.state_store import StateStore
from tests.structural_guards import _PHANTOM_AUDIT_RULES, RETIRED_CONCEPTS

_REPO_ROOT = Path(__file__).resolve().parent.parent
_BASE_TOML_TEXT = (_REPO_ROOT / "maestro.toml").read_text(encoding="utf-8")
_PROD_TOML_TEXT = (_REPO_ROOT / "maestro.production.toml").read_text(encoding="utf-8")
_CONFIG_DIR = Path("/fake/phantom-retired")

_RETIRED_RULES = (
    "check_phantom_escalation",
    "check_unconfirmed_own_landing",
    "check_phantom_partial_prune",
    "check_undercredited_landing",
)
_RETIRED_RULE_KEYS = (
    "phantom_escalation",
    "unconfirmed_own_landing",
    "phantom_partial_prune",
    "undercredited_landing",
)
_RETIRED_KINDS = (
    "phantom_escalation",
    "unconfirmed_landing",
    "phantom_partial_prune",
    "undercredited_landing",
)
_RETIRED_FLAGS = (
    "phantom_escalation_enabled",
    "phantom_escalation_delivery_enabled",
    "unconfirmed_landing_enabled",
    "unconfirmed_landing_age_cycles",
    "unconfirmed_landing_forced_enabled",
    "phantom_partial_prune_enabled",
    "undercredited_landing_enabled",
)


def _registered_names() -> set[str]:
    return {fn.__name__ for fn in _registered_audit_checks(owned_act_drought_enabled=True)}


def _config_field_names() -> set[str]:
    return {f.name for f in dataclasses.fields(Config)}


def _audit_table(text: str) -> dict[str, object]:
    table = tomllib.loads(text).get("audit", {})
    assert isinstance(table, dict)
    return table


@pytest.mark.parametrize("rule", _RETIRED_RULES)
def test_rule_absent_from_registry(rule: str) -> None:
    assert rule not in _registered_names()
    assert not hasattr(audit_checks_phantom, rule)


def test_rule_21_survives_in_registry() -> None:
    assert "check_reconcile_near_miss" in _registered_names()


@pytest.mark.parametrize("key", _RETIRED_RULE_KEYS)
def test_rule_authority_key_absent(key: str) -> None:
    assert key not in RULE_AUTHORITY


@pytest.mark.parametrize("kind", _RETIRED_KINDS)
def test_audit_kind_absent(kind: str) -> None:
    assert kind not in get_args(AuditKind)


def test_rule_21_authority_and_kind_survive() -> None:
    assert RULE_AUTHORITY["reconcile_near_miss"] == "mechanical_fact"
    assert "reconcile_near_miss" in get_args(AuditKind)


def test_reality_grounded_rule_set_deleted() -> None:
    assert not hasattr(audit_checks, "_REALITY_GROUNDED_RULES")


def test_claimed_escalation_handoff_prefix_deleted() -> None:
    assert "claimed-escalation-" not in audit_checks._HANDOFF_MESSAGE_ID_PREFIXES


def test_phantom_landing_metric_and_writer_deleted() -> None:
    assert not hasattr(audit_checks_phantom, "measure_phantom_landing_rate")
    assert not hasattr(escalation_bridge, "deliver_claimed_escalation")
    assert not hasattr(escalation_bridge, "ClaimedEscalationDelivery")


def test_measure_phantom_landings_subcommand_unregistered(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """argparse rejects the retired subcommand as an invalid choice (exit 2)."""
    from maestro.cli import main

    with patch("sys.argv", ["maestro", "measure-phantom-landings"]), \
            pytest.raises(SystemExit) as excinfo:
        main()
    assert excinfo.value.code == 2
    assert "invalid choice: 'measure-phantom-landings'" in capsys.readouterr().err


def test_unconfirmed_landing_migration_entry_deleted() -> None:
    store = StateStore(":memory:")
    names = [entry.store_name for entry in store._migration_entries(_CONFIG_DIR)]
    assert "unconfirmed_landing" not in names
    assert "orphaned_cure" in names


def test_retired_concept_registered() -> None:
    assert _PHANTOM_AUDIT_RULES in RETIRED_CONCEPTS
    names = _PHANTOM_AUDIT_RULES.identifiers | _PHANTOM_AUDIT_RULES.literals
    assert [n for n in names if n.startswith("reconcile_near_miss")] == []
    assert "escalation-claimed" not in names


@pytest.mark.parametrize("flag", _RETIRED_FLAGS)
def test_retired_flag_absent_from_every_surface(flag: str) -> None:
    assert flag not in _config_field_names()
    assert flag not in _AuditSettings.model_fields
    assert flag not in _audit_table(_BASE_TOML_TEXT)
    assert flag not in _audit_table(_PROD_TOML_TEXT)
    assert flag not in {entry.flag for entry in EXPERIMENTAL_FLAGS}
    assert flag not in {entry.flag for entry in PROD_ONLY_CANARIES}
    assert flag not in PROD_ONLY_CANARY_BASELINE


@pytest.mark.parametrize("flag", _RETIRED_FLAGS)
def test_retired_flag_rejected_in_audit_table(
    flag: str, mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MAESTRO_ENV", raising=False)
    base_path = str(_CONFIG_DIR / "maestro.toml")
    # Negative control: the committed base builds clean.
    mem_fs[base_path] = _BASE_TOML_TEXT
    build_config_via_pydantic(_CONFIG_DIR, None)
    mem_fs[base_path] = _BASE_TOML_TEXT.replace(
        "[audit]\n", f"[audit]\n{flag} = true\n", 1,
    )
    with pytest.raises(ValidationError, match=flag):
        build_config_via_pydantic(_CONFIG_DIR, None)


@pytest.mark.parametrize(
    "flag", ["reconcile_near_miss_enabled", "reconcile_near_max_behind"],
)
def test_rule_21_flags_survive(flag: str) -> None:
    assert flag in _config_field_names()
    assert flag in _AuditSettings.model_fields
    assert flag in _audit_table(_BASE_TOML_TEXT)


def test_rule_21_production_canary_survives() -> None:
    assert _audit_table(_PROD_TOML_TEXT)["reconcile_near_miss_enabled"] is True
    assert "reconcile_near_miss_enabled" in {entry.flag for entry in PROD_ONLY_CANARIES}
