"""A merely-mentioned flag is not lineage evidence (proposal 164)."""

from __future__ import annotations

from maestro.planning import plan_lineage as pl

A = "refutable_standdown_enabled"
B = "ci_pending_green_handoff_enabled"


def test_mentioned_flag_beside_act_gets_no_verb() -> None:
    assert pl._flag_keys([f"Enable {A}, which requires {B}"]) == {f"flag:{A}:flip"}
    assert pl._flag_keys([f"Enable {A} while {B} is unchanged"]) == {f"flag:{A}:flip"}


def test_verbless_subclause_inherits_clause_verb_when_none_has_its_own() -> None:
    assert pl._flag_keys([f"{A}, which is default-off, is graduated"]) == {f"flag:{A}:flip"}
