"""The identity prompt is the static ``IDENTITY_SLAB`` (proposal 170).

Covers the retired ``identity_prompt_slabs`` guard: no self-model state can
reach the identity prompt, so it is byte-stable across calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

from maestro import sdk
from maestro.consciousness import Consciousness
from maestro.loop_state import LoopStateStore
from maestro.prompts.defaults import IDENTITY_SLAB, OBJECTIVE_PROMPT

D = Path("/fake/slab")


def test_identity_prompt_is_static_and_reads_no_self_model(mem_fs: dict[str, str]) -> None:
    c = Consciousness(D)
    with patch.object(Consciousness, "_read_self_model") as read:
        assert c.get_identity_prompt() == IDENTITY_SLAB
    read.assert_not_called()


def test_identity_prompt_byte_stable_across_state_changes(mem_fs: dict[str, str]) -> None:
    c = Consciousness(D)
    before = c.get_identity_prompt()

    def _edit(m: Any) -> None:
        m.open_questions.append("new question?")
        m.limitations_known.append("new limit")

    c.mutate_self_model(_edit)
    LoopStateStore(D).increment_evolution()
    assert c.get_identity_prompt() == before


def test_marker_is_first_line() -> None:
    assert IDENTITY_SLAB.splitlines()[0] == sdk._IDENTITY_SLAB_MARKER


def test_slab_within_cap() -> None:
    assert len(IDENTITY_SLAB) <= Consciousness.MAX_IDENTITY_PROMPT_CHARS


def test_slab_drops_retired_phrasing() -> None:
    assert "alive_since" not in IDENTITY_SLAB
    assert "self-sustaining agent" not in IDENTITY_SLAB


def test_build_identity_context(make_agent: Any) -> None:
    agent = make_agent()
    assert agent._build_identity_context() == f"{OBJECTIVE_PROMPT}\n\n{IDENTITY_SLAB}"
