"""Single owner of the plan-critic rubric (proposal 166, step 1).

The bar a plan must clear — criterion V8 of the plan-validity definition — is
applied in two places: by hand, by an operator running ``/review-plan``, and
(in later increments) by the in-loop K1-K3 plan critics. This module holds that
rubric once, as structured data, plus a deterministic Markdown rendering so the
human-side command doc can embed it verbatim and a byte-parity test
(``tests/test_plan_critic_rubric_parity.py``) fails the moment the doc and this
owner disagree.

Pure, stdlib-only leaf: no I/O, no SDK, no ``maestro`` imports.

Regenerate the embedded block with::

    python3.14 -c "from maestro.prompts.plan_critic import render_block; print(render_block(), end='')"
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Final

RUBRIC_VERSION: Final = "1"

#: The (doc, heading) pair the V1-V9 plan-validity definition lives under.
VALIDITY_ANCHOR: Final = (
    "docs/proposals/core/159-overhaul-valid-plans-on-workflow-core.md",
    "## V1\u2013V9",
)


@dataclass(frozen=True)
class RejectionClass:
    """One reason no body edit can fix — a REJECT class."""

    code: str
    label: str
    signal: str


REJECTION_CLASSES: tuple[RejectionClass, ...] = (
    RejectionClass(
        "A",
        "Already shipped",
        "the described change already exists in the tree or is already an invariant; "
        "cite the file/symbol or the merge that implements it",
    ),
    RejectionClass(
        "B",
        "False premise",
        "a cited metric, config value or ledger fact is wrong; read the effective "
        "`Config` and the cited ledger, not the TOML text",
    ),
    RejectionClass(
        "C",
        "Re-mint of a closed lineage",
        "re-proposes an idea already rejected, obsoleted or failed; cite the "
        "rejected, obsolete or failed plan row",
    ),
    RejectionClass(
        "D",
        "Wrong file / unresolved owner",
        "targets a file or symbol that does not exist, or a concern whose owner "
        "module is elsewhere",
    ),
    RejectionClass(
        "E",
        "Live duplicate",
        "overlaps another live plan (pending, approved or implemented); cite the "
        "sibling plan id",
    ),
    RejectionClass(
        "F",
        "Front-runs a cutover",
        "pre-empts a cutover or burn-in direction a proposal has not yet licensed",
    ),
    RejectionClass(
        "G",
        "Unsafe mechanism",
        "breaks a load-bearing invariant, an AST guard owner, human-in-the-loop "
        "evolution, or fail-loud error handling",
    ),
    RejectionClass(
        "N",
        "Not needed / inward churn",
        "solves a non-problem, or only touches its own measurement or scaffolding "
        "with no capability or clarity gain",
    ),
)


@dataclass(frozen=True)
class CriticLens:
    """One critic lens (K1-K3) judging criterion V8."""

    key: str
    caller: str
    tier: str
    criterion: str
    question: str
    trigger: str
    classes: tuple[str, ...]
    evidence: str


CRITIC_LENSES: tuple[CriticLens, ...] = (
    CriticLens(
        key="K1",
        caller="plan_critic_needed",
        tier="PLANNING",
        criterion="V8",
        question="Is the change needed — not shipped, not closed, not duplicated?",
        trigger="always",
        classes=("A", "C", "E", "N"),
        evidence=(
            "`git log -S<symbol>` since the plan's `created_at`, the version archive, "
            "live plans, the rejected/obsolete/failed lineage rows"
        ),
    ),
    CriticLens(
        key="K2",
        caller="plan_critic_premise",
        tier="REVIEW (never `low`)",
        criterion="V8",
        question="Does every cited fact hold?",
        trigger="when a metric or config value is cited",
        classes=("B",),
        evidence="the effective config, the cited ledger",
    ),
    CriticLens(
        key="K3",
        caller="plan_critic_mechanism",
        tier="REVIEW",
        criterion="V8",
        question="Is the mechanism sound and correctly placed?",
        trigger="for guarded owners, flags, invariants and every proposal",
        classes=("D", "F", "G"),
        evidence=(
            "CLAUDE.md invariant lines, `tests/structural_guards.py` owners, flag "
            "manifests, the proposals README status"
        ),
    ),
)


@dataclass(frozen=True)
class Verdict:
    """One verdict the critic may return."""

    name: str
    effect: str


VERDICTS: tuple[Verdict, ...] = (
    Verdict("KEEP", "needed, valid and an improvement; left for the human to approve"),
    Verdict(
        "REQUEST_CHANGES",
        "a body-fixable defect: over-broad scope, a vacuous criterion, a wrong "
        "citation, a bundled change, or missing per-file verification",
    ),
    Verdict(
        "REJECT",
        "a class no body edit can fix; the reason begins with the tag `[V8:<K>:<class>]`",
    ),
)

DECISION_RULE: tuple[str, ...] = (
    "A refutation counts only when its citation verifies.",
    "An unverified refutation is a KEEP vote.",
    "Unsure → KEEP, and flag the doubt for the human.",
    "A body-only defect → REQUEST_CHANGES, not REJECT.",
    "The human decides (V9).",
)


def render_markdown() -> str:
    """Render the rubric as deterministic, ``\\n``-terminated Markdown."""
    lines = [
        "## Review rubric",
        "",
        f"Each lens judges criterion V8 of the plan-validity definition "
        f"(`{VALIDITY_ANCHOR[0]}`, `{VALIDITY_ANCHOR[1]}`).",
        "",
        "| Lens | Caller | Tier | Criterion | Question | When | Classes | Evidence |",
        "|---|---|---|---|---|---|---|---|",
    ]
    lines.extend(
        f"| {lens.key} | `{lens.caller}` | {lens.tier} | {lens.criterion} | "
        f"{lens.question} | {lens.trigger} | {', '.join(lens.classes)} | {lens.evidence} |"
        for lens in CRITIC_LENSES
    )
    lines += ["", "**Rejection classes:**", ""]
    lines.extend(f"- **{c.code} — {c.label}** — {c.signal}." for c in REJECTION_CLASSES)
    lines += ["", "**Verdicts:**", ""]
    lines.extend(f"- **{v.name}** — {v.effect}." for v in VERDICTS)
    lines += ["", "**Decision rule:**", ""]
    lines.extend(f"- {rule}" for rule in DECISION_RULE)
    return "\n".join(lines) + "\n"


def rubric_digest() -> str:
    """First 12 hex chars of the SHA-256 of :func:`render_markdown`."""
    return hashlib.sha256(render_markdown().encode("utf-8")).hexdigest()[:12]


def render_block() -> str:
    """The sentinel-wrapped rendering a maintainer pastes into the command doc."""
    return (
        f"<!-- plan_critic:rubric v={RUBRIC_VERSION} sha={rubric_digest()} -->\n"
        f"{render_markdown()}"
        "<!-- /plan_critic:rubric -->"
    )
