"""Plan-critic trigger edge cases: dotted module refs, `[x]` checkboxes, 100.0%, plural "invariants", guarded owner paths (proposal 166)."""

from __future__ import annotations

import pytest

from maestro.memory import EvolutionPlan
from maestro.planning.plan_critics import needs_mechanism, needs_premise


def _plan() -> EvolutionPlan:
    return EvolutionPlan(
        plan_id="p1", title="t", category="maintenance", rationale="r", proposed_changes=[],
        files_affected=[], expected_impact="",
    )


@pytest.mark.parametrize("text", [
    "plan_validity.check_targets misses X", "- [x] done item", "100.0% of runs", "100% of runs",
])
def test_premise_ignores_non_metric_text(text: str) -> None:
    assert needs_premise(text) is False


def test_premise_still_fires_on_section_key_and_percent() -> None:
    assert needs_premise("[loop] foo_bar") is True
    assert needs_premise("37.5% of runs") is True


@pytest.mark.parametrize("text", [
    "preserves the CLAUDE.md invariants", "edit maestro/pr_facts.py", "edit maestro/taint.py",
])
def test_mechanism_fires_on_plural_invariant_and_guarded_owner(text: str) -> None:
    assert needs_mechanism(_plan(), text) is True


def test_mechanism_quiet_on_plain_text() -> None:
    assert needs_mechanism(_plan(), "rename a local variable in maestro/stats.py") is False
