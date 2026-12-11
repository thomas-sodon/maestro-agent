"""Tests for the stand-down validity oracle (proposal 135).

The oracle names one contradiction and nothing more: a ``handoff-ready`` latch
standing over a live reading that says owned code work is owed. Its whole truth
table is pinned here — including every combination that must read ``HOLDS``,
since failing toward "the latch is doing its job" is the safety property a later
release path will lean on.
"""

from __future__ import annotations

import ast
import inspect

import pytest

from maestro import standdown_validity
from maestro.pr_owed_act import OwedAct
from maestro.standdown_validity import (
    StanddownClaim,
    StanddownValidity,
    assess_standdown_validity,
    parse_standdown_claim,
)
from tests.support.structural_guard import imported_modules


@pytest.mark.parametrize("raw", ["handoff-ready", "HANDOFF-READY", "  handoff-ready  "])
def test_parse_standdown_claim_reads_a_known_value(raw: str) -> None:
    """A known claim string parses to its member, case- and space-normalised."""
    assert parse_standdown_claim(raw) is StanddownClaim.HANDOFF_READY


@pytest.mark.parametrize("raw", [None, "", "   ", "not-a-claim", "handoff_ready"])
def test_parse_standdown_claim_degrades_to_unclaimed(raw: str | None) -> None:
    """An absent, empty or unrecognised value reads unclaimed, never defaulted."""
    assert parse_standdown_claim(raw) is None


def test_assess_refutes_a_handoff_claim_against_owned_code_work() -> None:
    """The single contradiction: handoff-ready latch, code owed live."""
    verdict = assess_standdown_validity(
        StanddownClaim.HANDOFF_READY, OwedAct.CODE_OWED,
    )
    assert verdict is StanddownValidity.REFUTED


@pytest.mark.parametrize(
    "live_act",
    [OwedAct.HANDOFF_READY, OwedAct.WAIT_CI, OwedAct.EXTERNAL_BLOCKED, None],
)
def test_assess_holds_a_handoff_claim_against_every_other_reading(
    live_act: OwedAct | None,
) -> None:
    """Still green, still on the CI clock, externally blocked, or settled — all hold."""
    verdict = assess_standdown_validity(StanddownClaim.HANDOFF_READY, live_act)
    assert verdict is StanddownValidity.HOLDS


#: Timestamps framing one latch: a snapshot before it, the latch, one after.


def test_oracle_module_is_a_pure_leaf() -> None:
    """``ast``: the module reaches no I/O and never imports the ledger.

    Its only ``maestro`` import is the owed-act composer — so the dependency
    still runs one way and nothing new is coupled. Importing
    ``escalation_bridge`` would invite the sensor to *release* the latch, which
    is deliberately out of scope; the structural guard pins the same two
    properties from the registry, and this asserts them where the oracle is
    specified.
    """
    tree = ast.parse(inspect.getsource(standdown_validity))
    resolved = imported_modules(tree, "maestro")
    assert "maestro.escalation_bridge" not in resolved
    # Every spelling resolves to ``maestro.<module>[.<name>]``; compare at module
    # granularity so an imported symbol does not read as a new dependency.
    maestro_imports = {
        ".".join(module.split(".")[:2])
        for module in resolved
        if module.startswith("maestro.")
    }
    assert maestro_imports == {
        "maestro.pr_owed_act",
    }
    forbidden = {"open", "read_text", "write_text", "Path", "urlopen", "run"}
    named = {
        node.id for node in ast.walk(tree) if isinstance(node, ast.Name)
    } | {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    assert named & forbidden == set()


def test_lap_budget_exhausted_claim_holds_under_code_owed() -> None:
    """An exhaustion latch expects owned work to remain, so it holds (#4110)."""
    assert assess_standdown_validity(
        StanddownClaim.LAP_BUDGET_EXHAUSTED, OwedAct.CODE_OWED,
    ) is StanddownValidity.HOLDS
    assert parse_standdown_claim(
        "lap-budget-exhausted",
    ) is StanddownClaim.LAP_BUDGET_EXHAUSTED
