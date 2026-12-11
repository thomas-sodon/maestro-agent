"""A V3 gate refusal is a door refusal: it is never a lineage prior.

Historical ``[invalid:V3:closed]`` rows (the deleted closure check) stay non-priors.
"""

from __future__ import annotations

import pytest

from maestro.planning import plan_lineage as pl
from tests._lineage_fixtures import plan_row

GAP = frozenset({"issue:42"})


@pytest.mark.parametrize(
    "reason",
    ["[invalid:V3:answers_prior]", "[invalid:V3:closed]", "[invalid:V3:closed] sym:maestro/x.py::f priors:p"],
)
def test_v3_refusal_is_not_lineage_obsolete(reason: str) -> None:
    assert pl.is_lineage_obsolete(plan_row("b", "obsolete", obsolete=reason)) is False


def test_v3_refusals_are_not_priors() -> None:
    plans = [
        plan_row("a", issue=42),
        plan_row("b", "obsolete", issue=42, obsolete="[invalid:V3:answers_prior]"),
        plan_row("c", "obsolete", issue=42, obsolete="[invalid:V3:closed] sym:maestro/x.py::f"),
    ]
    v = pl.lineage_verdict(GAP, plans)
    assert v.state == "open"
    assert v.prior_ids == ("a",)
