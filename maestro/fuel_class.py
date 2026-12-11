"""The four evolution-fuel classes, ranked by who vouches for a gap.

1. a red gate — the loop's own hard evidence that ``main`` is broken;
2. a gap an operator login labelled or opened;
3. an observation-due gap;
4. any other detector gap.

Lowest class wins. This module is pure: stdlib only, no host, SDK or
``maestro`` import, so the rule is testable as a table.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FuelClass = Literal[1, 2, 3, 4]


@dataclass(frozen=True)
class FuelEvidence:
    """The trust facts one admitted gap carries into its class."""

    red_gate: bool
    operator_labelled: bool
    operator_opened: bool
    # No producer yet: set once the observation opener lands (proposal 168).
    observation_due: bool = False


def fuel_class_of(evidence: FuelEvidence) -> FuelClass:
    """Class 1 a red gate; 2 operator-vouched; 3 observation-due; 4 the rest."""
    if evidence.red_gate:
        return 1
    if evidence.operator_labelled or evidence.operator_opened:
        return 2
    if evidence.observation_due:
        return 3
    return 4
