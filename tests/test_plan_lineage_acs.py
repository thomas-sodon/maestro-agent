"""Plan lineage: the AC-named fixtures the review asked for (proposal 164).

The flag defaults through the pydantic build, and the engine-level
``answers_prior`` INVALID retired through the real ``record_invalid``.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.config import Config
from maestro.config_settings import build_config_via_pydantic
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.issues import IssueTracker
from maestro.journal import Journal
from maestro.memory import Memory
from maestro.notifications.base import NullNotifier
from maestro.planning.plan_validity import Defect, ValidityVerdict
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from tests._lineage_fixtures import plan_row
from tests._mint_fixtures import mint_fuel

VAGUE = "Please make the planner remember earlier rejected plans better."
_REPO = Path(__file__).resolve().parent.parent
_BASE_TOML = (_REPO / "maestro.toml").read_text(encoding="utf-8")
_PROD_TOML = (_REPO / "maestro.production.toml").read_text(encoding="utf-8")
_CONFIG_DIR = Path("/fake/lineage-config")


# ── AC12: defaults through the pydantic build ────────────────────────────────


@pytest.mark.parametrize(("env_name", "expected"), [(None, False), ("production", True)])
def test_pydantic_build_lineage_flag_per_env(
    env_name: str | None, expected: bool, mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MAESTRO_ENV", raising=False)
    mem_fs[str(_CONFIG_DIR / "maestro.toml")] = _BASE_TOML
    mem_fs[str(_CONFIG_DIR / "maestro.production.toml")] = _PROD_TOML
    config = build_config_via_pydantic(_CONFIG_DIR, env_name=env_name)
    assert config.plan_lineage_enabled is expected


# ── AC9: engine-level answers_prior INVALID through the real record_invalid ──

MEM = Path("/fake/lineage-acs/mem")


def _engine() -> EvolutionEngine:
    consciousness = Consciousness(MEM)
    consciousness.load_self_model()
    config = Config(memory_dir=MEM, workspace=Path("/fake/lineage-acs/repo"), plan_lineage_enabled=True)
    return EvolutionEngine(
        Memory(MEM), consciousness, Journal(MEM), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="o/r", config=config, vcs=MagicMock(),
    )


@pytest.mark.asyncio
async def test_engine_answers_prior_invalid_retired_under_plan_lineage(mem_fs: dict[str, str]) -> None:
    engine = _engine()
    plan = plan_row("minted", "pending_review")
    outcome = MintOutcome(
        MintVerdict.INVALID, plan=plan,
        refusal=ValidityVerdict(defects=(Defect("V3", "answers_prior"),)),
    )
    with (
        patch.object(evolution_module, "run_mint", AsyncMock(return_value=outcome)),
        patch.object(engine._notifier, "notify_plan_for_review") as notify,
    ):
        await engine.mint_gap_plan(mint_fuel(2, VAGUE), tree_reads=False, throttled=lambda: False)
    notify.assert_not_called()
    stored = engine._memory.get_plan("minted")
    assert stored is not None
    assert stored.status == "obsolete"
    assert stored.refused_at_submission is True
    assert (stored.obsolete_reason or "").startswith("[invalid:V3:answers_prior]")
    text = mem_fs.get(str(MEM / "gate_activations.jsonl"), "")
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    assert [(r["gate"], r["action"]) for r in rows] == [("plan_lineage", "invalid")]
