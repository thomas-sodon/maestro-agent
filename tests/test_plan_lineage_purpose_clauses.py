"""A purpose or manner clause's negation never disclaims the flag act (proposal 164)."""

from __future__ import annotations

import pytest

from maestro.planning import plan_lineage as pl

FLAG = "refutable_standdown_enabled"


@pytest.mark.parametrize(
    ("text", "key"),
    [
        (f"Graduate {FLAG} to keep stale stand-downs from latching", f"flag:{FLAG}:flip"),
        (f"Enable {FLAG} without a restart", f"flag:{FLAG}:flip"),
        (f"Enable {FLAG} in order to keep latches honest", f"flag:{FLAG}:flip"),
        (f"Retire {FLAG} now that it is no longer read", f"flag:{FLAG}:retire"),
    ],
)
def test_purpose_clause_negation_keeps_act(text: str, key: str) -> None:
    assert key in pl._flag_keys([text])


def test_negated_act_itself_still_disclaimed() -> None:
    assert pl._flag_keys([f"Do not enable {FLAG}"]) == set()
