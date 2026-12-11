"""Proposal 161 step 4 — the three SDK-seam canaries collapsed to unconditional.

Single-use evolution calls (139), call-policy effort resolution (140) and
enforced tool surfaces (142) no longer have a flag: the fields, TOML keys and
configure toggles are gone, and the seam resolves effort and tools on every
call. Mocked providers and seams only; ``mem_fs`` for every file read.
"""

from __future__ import annotations

import dataclasses
import json
import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import sdk
from maestro.call_policy import CALL_POLICIES, SessionScope, tier_effort
from maestro.config import Config
from maestro.config_settings import _SdkSettings
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import EvolutionPlan, Memory
from maestro.notifications.base import NullNotifier
from maestro.sdk import QueryOptions, QueryResult
from tests.conftest import MockQueryResult
from tests.structural_guards import RETIRED_CONCEPTS
from tests.support.gap_fuel import GAP

_ROOT = Path(__file__).resolve().parent.parent
_BASE_TOML = (_ROOT / "maestro.toml").read_text(encoding="utf-8")
_PROD_TOML = (_ROOT / "maestro.production.toml").read_text(encoding="utf-8")

_FIELDS = (
    "sdk_single_use_evolution_calls_enabled",
    "sdk_call_policy_resolution_enabled",
    "sdk_enforced_tool_surface_enabled",
)
_KEYS = (
    "single_use_evolution_calls_enabled",
    "call_policy_resolution_enabled",
    "enforced_tool_surface_enabled",
)
_FAKE_DIR = Path("/fake/t2_collapse")


# ── AC2: the flags are gone ─────────────────────────────────────────────────


def test_config_has_no_canary_fields() -> None:
    names = {f.name for f in dataclasses.fields(Config)}
    assert names & set(_FIELDS) == set()


def test_sdk_section_has_no_canary_aliases() -> None:
    aliases = {f.alias for f in _SdkSettings.model_fields.values()}
    names = set(_SdkSettings.model_fields)
    assert aliases & set(_KEYS) == set()
    assert names & set(_FIELDS) == set()


@pytest.mark.parametrize("text", [_BASE_TOML, _PROD_TOML], ids=["base", "production"])
def test_toml_files_carry_no_canary_keys(text: str) -> None:
    sdk_table = tomllib.loads(text).get("sdk", {})
    assert set(sdk_table) & set(_KEYS) == set()


def test_stale_overlay_key_fails_to_load(mem_fs: dict[str, str]) -> None:
    mem_fs["/fake/toml/maestro.toml"] = _BASE_TOML.replace(
        "[sdk]\n", "[sdk]\nenforced_tool_surface_enabled = true\n", 1,
    )
    with pytest.raises(ValueError, match="enforced_tool_surface_enabled"):
        Config.from_env(env_file=None, config_dir=Path("/fake/toml"))


def test_concept_is_retired() -> None:
    concept = next(c for c in RETIRED_CONCEPTS if c.name == "sdk_seam_canaries")
    assert set(_FIELDS) <= concept.identifiers
    assert concept.keyword_args == frozenset(_KEYS)


# ── self-review must stay on its own session ────────────────────────────────


def test_self_review_own_session_defaults_on() -> None:
    assert Config().self_review_own_session_enabled is True


def test_self_review_own_session_off_is_refused() -> None:
    with pytest.raises(ValueError, match="self_review_own_session_enabled"):
        Config(self_review_own_session_enabled=False).validate()


# ── AC1: the seam enforces unconditionally ──────────────────────────────────


class _Session:
    """A plain session double whose instance ``__dict__`` holds real tags."""


@pytest.fixture
def provider() -> Iterator[MagicMock]:
    mock = MagicMock()
    mock.query = AsyncMock(return_value=QueryResult(response="result"))
    mock.create_session = AsyncMock(side_effect=lambda *a, **k: _Session())
    mock.query_on_session = AsyncMock(return_value=QueryResult(response="turn"))
    with (
        patch("maestro.providers.registry.get_phase_provider", return_value=mock),
        patch("maestro.providers.registry.get_active_provider", return_value=mock),
    ):
        yield mock


def test_sdk_exposes_no_flag_toggles() -> None:
    assert not hasattr(sdk, "configure_call_policy_resolution")
    assert not hasattr(sdk, "configure_enforced_tool_surface")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "options", [QueryOptions(), QueryOptions(caller="not_a_registered_caller")],
)
async def test_query_refuses_untagged_or_unregistered(
    provider: MagicMock, options: QueryOptions,
) -> None:
    with pytest.raises(ValueError, match="call_policy"):
        await sdk.query("p", options=options)
    provider.query.assert_not_called()


@pytest.mark.asyncio
async def test_query_stamps_tier_effort_and_surface_tools(provider: MagicMock) -> None:
    await sdk.query("p", options=QueryOptions(caller="rejection_classifier", effort="max"))
    sent = provider.query.call_args.kwargs["options"]
    assert sent.effort == "low"
    assert sent.tools == []


@pytest.mark.asyncio
async def test_mismatched_tier_turn_is_refused(provider: MagicMock) -> None:
    session = await sdk.create_session(options=QueryOptions(caller="propose_plan"))
    with pytest.raises(ValueError, match="call_policy"):
        await sdk.query_on_session(session, "p", caller="rejection_classifier")
    provider.query_on_session.assert_not_called()


# ── AC1: evolution callers never ride a passed session ──────────────────────


def _engine() -> EvolutionEngine:
    c = Consciousness(_FAKE_DIR)
    c.load_self_model()
    return EvolutionEngine(
        Memory(_FAKE_DIR), c, Journal(_FAKE_DIR), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="owner/repo",
        config=Config(),
    )


_PLAN_JSON = json.dumps({
    "multi_pr": False, "title": "T", "category": "capability",
    "priority": "capability", "rationale": "r",
    "proposed_changes": ["Edit maestro/foo.py and verify it"],
    "acceptance_criteria": ["foo() returns 1"],
    "files_affected": ["maestro/foo.py"], "expected_impact": "x",
})


async def _invoke(method: str, session: Any) -> None:
    engine = _engine()
    if method == "propose_plan":
        await engine.propose_plan(gap=GAP, session=session)
    elif method == "propose_plan_chain":
        await engine.propose_plan_chain("intent", session=session)
    else:
        target = EvolutionPlan(
            plan_id="c1", title="Old", category="capability", rationale="r",
            proposed_changes=["c"], files_affected=["maestro/a.py"],
            expected_impact="x", status="pending_review",
            created_at="2026-01-01T00:00:00Z",
        )
        with patch("maestro.evolution.select_curation_target", return_value=target):
            await engine.curate_pending_plans(session=session)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method", ["propose_plan", "propose_plan_chain", "curate_pending_plans"],
)
async def test_passed_session_never_receives_a_turn(
    mem_fs: dict[str, str], method: str,
) -> None:
    response = _PLAN_JSON if method != "curate_pending_plans" else '{"action": "keep"}'
    call = AsyncMock(return_value=MockQueryResult(response=response))
    turn = AsyncMock()
    session = MagicMock(name="slot_b")
    with (
        patch("maestro.evolution.single_use_call", call),
        patch("maestro.evolution.query_on_session", turn),
    ):
        await _invoke(method, session)
    call.assert_awaited_once()
    assert call.await_args.args[0] == method
    turn.assert_not_awaited()


# ── AC3: single-use effort declarations match their tier ────────────────────


def test_single_use_effort_matches_tier() -> None:
    for caller, policy in CALL_POLICIES.items():
        if policy.scope is SessionScope.SINGLE_USE:
            assert policy.effort == tier_effort(caller), caller
