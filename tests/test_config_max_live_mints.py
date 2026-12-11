"""``[evolution_fuel] max_live_mints`` (proposal 165): the live mint slot cap."""

from __future__ import annotations

import tomllib
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from maestro.config import Config
from maestro.config_settings import _EvolutionFuelSettings

ROOT = Path(__file__).resolve().parents[1]


def _settings(**over: object) -> _EvolutionFuelSettings:
    base: dict[str, object] = {
        "max_plans_per_gap": 2, "max_live_mints": 1,
        "red_main_grace_hours": 12.0, "operator_github_logins": [],
    }
    return _EvolutionFuelSettings.model_validate({**base, **over})


def test_default_is_one() -> None:
    assert Config().evolution_fuel_max_live_mints == 1


def test_key_parses() -> None:
    assert _settings(max_live_mints=2).evolution_fuel_max_live_mints == 2


def test_zero_is_refused() -> None:
    with pytest.raises(ValidationError):
        _settings(max_live_mints=0)


def test_committed_tomls() -> None:
    base = tomllib.loads((ROOT / "maestro.toml").read_text(encoding="utf-8"))
    assert base["evolution_fuel"]["max_live_mints"] == 2
    prod = tomllib.loads((ROOT / "maestro.production.toml").read_text(encoding="utf-8"))
    assert "max_live_mints" not in prod.get("evolution_fuel", {})


@patch("dotenv.load_dotenv")
def test_toml_round_trip(mock_load: object, mem_fs: dict[str, str]) -> None:
    """``max_live_mints = 3`` in TOML loads to ``Config.evolution_fuel_max_live_mints == 3``."""
    base = (ROOT / "maestro.toml").read_text(encoding="utf-8")
    assert base.count("max_live_mints = 2") == 1
    mem_fs["/fake/toml/maestro.toml"] = base.replace("max_live_mints = 2", "max_live_mints = 3")
    config = Config.from_env(config_dir=Path("/fake/toml"))
    assert config.evolution_fuel_max_live_mints == 3
