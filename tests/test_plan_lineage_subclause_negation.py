"""A ``without`` / ``to keep`` subclause keeps its own negation (PR #4787)."""

from __future__ import annotations

import pytest

from maestro.planning import plan_lineage as pl

_FLAG = pl._LINEAGE_FLAGS[0]


@pytest.mark.parametrize(
    "text",
    [
        f"Harden the release without enabling {_FLAG}",
        f"Add a guard to keep {_FLAG} disabled",
    ],
)
def test_disclaimed_subclause_keys_nothing(text: str) -> None:
    assert pl._flag_keys([text]) == set()


def test_negation_word_still_guards_only_its_own_subclause() -> None:
    assert pl._flag_keys([f"Enable {_FLAG} without a restart"]) == {f"flag:{_FLAG}:flip"}
