"""Shared builders for the mint park tests (proposal 163)."""

from __future__ import annotations

from maestro.evolution_fuel import EvolutionFuel, parse_owner_id
from maestro.issues import Issue
from maestro.planning.lenses import (
    B1Abstention,
    B1Route,
    EvidenceBrief,
    LensClaim,
    LensFinding,
    RouteVerdict,
)
from maestro.workflows.citations import Citation, CitationKind, CitationReport

CREATED = "2026-01-01T00:00:00Z"
SHIPPED_BODY = "The `target_fn` helper is missing and must be written for the loop to work."


def mint_fuel(fuel_class: int, body: str) -> EvolutionFuel:
    """Gap #9 as fuel of *fuel_class*; class 4 is a detector gap."""
    detector = fuel_class == 4
    return EvolutionFuel(
        issue=Issue(number=9, title="gap", labels=["gap:maestro"], body=body, created_at=CREATED),
        owner=parse_owner_id("maestro:gate") if detector else None, label="gap:maestro",
        fuel_class=fuel_class,  # type: ignore[arg-type]
        trust="rederived" if detector else "operator",
    )


def abstention() -> B1Abstention:
    """A B1 abstention on one already-shipped finding."""
    finding = LensFinding(
        "L1", LensClaim.ALREADY_SHIPPED, "x", (Citation(CitationKind.COMMIT, target="abc"),),
    )
    route = B1Route(RouteVerdict.ABSTAIN, (finding,), CitationReport(()))
    return B1Abstention(route, EvidenceBrief((finding,)))


#: A scope-ground ``no_plan`` reason (the gap omitted a required file).
INCIDENT_REASON = (
    "The gap names 4 files but omits maestro/planning/plan_critics.py, where the dead "
    "chain ends in ShadowCriticResult.untrusted_input; re-scope the gap to include it."
)
