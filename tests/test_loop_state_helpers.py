"""Shared helper (no tests) for seeding ``loop_state.json`` (proposal 170)."""

from __future__ import annotations

import dataclasses

from maestro.loop_state import LoopState, LoopStateStore


def save_loop_state(store: LoopStateStore, state: LoopState) -> None:
    """Replace the persisted loop state with *state* through ``mutate``."""

    def _replace(live: LoopState) -> None:
        for f in dataclasses.fields(LoopState):
            setattr(live, f.name, getattr(state, f.name))

    store.mutate(_replace)
