"""Labelled evolution-plan corpus for offline replay (proposal 160 step 4).

Turns the plan ledger into :class:`LabelledPlan` rows a replay can score a
validator against. The label is derived from the plan's final record; the
validator only ever sees the :class:`PlanDraft` - mint-time content with no
status, reason or review stamp - so it cannot read the answer.

Labels:

- ``ACCEPT`` - ``merged`` / ``approved`` / ``implemented`` / ``blocked``: a human
  approved the plan.
- ``ACCEPT_IMPL_FAIL`` - ``failed``, or a ``rejected`` row the loop stamped when
  the host closed the PR unmerged: approved, then the implementation failed.
- ``REJECT`` - every other ``rejected`` row (a human rejection), tagged A-G by
  :func:`reject_tags`.
- ``DOOR_REFUSED`` - an ``obsolete`` row the submission door refused for its
  content (the ``grounding`` / ``restatement`` door families).
- ``EXCLUDED`` - everything else, with the reason recorded.

The A-G tags are a coarse, multi-label lexical proxy. A and B import the
existing rejection vocabulary from :mod:`maestro.audit_checks` (its single
owner); C-G are owned here. Pure - no I/O; the CLI injects the inputs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Literal

from maestro.audit_checks import (
    _ALREADY_SHIPPED_REJECTION_RE,
    _FALSE_PREMISE_REJECTION_RE,
    _HOST_CLOSED_REJECTION_PREFIX,
    classify_door_refusal_reason,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from maestro.memory import EvolutionPlan
    from maestro.messaging import Message

CorpusLabel = Literal["ACCEPT", "ACCEPT_IMPL_FAIL", "REJECT", "DOOR_REFUSED", "EXCLUDED"]
RejectTag = Literal["A", "B", "C", "D", "E", "F", "G"]

_ACCEPT_STATUSES = frozenset({"merged", "approved", "implemented", "blocked"})
#: ``rejection_reason`` prefix the loop stamps when the host closed a PR
#: unmerged - owned by :mod:`maestro.audit_checks`, re-exported so the corpus
#: labels and the plan-validity decided split cannot drift apart.
HOST_CLOSED_PREFIX = _HOST_CLOSED_REJECTION_PREFIX
_DOOR_REFUSED_FAMILIES = frozenset({"grounding", "restatement"})

#: C - the plan re-mints one already decided (cites a 12-hex plan id, "re-mint",
#: "rejected twice/before/again", "already rejected", "resubmit…").
REMINT_REJECTION_RE = re.compile(
    r"\b[0-9a-f]{12}\b|re-?mint|rejected\s+(?:twice|before|again)"
    r"|already\s+rejected|resubmi",
    re.IGNORECASE,
)
#: D - wrong module / nonexistent symbol.
_WRONG_TARGET_REJECTION_RE = re.compile(
    r"wrong\s+(?:module|file|function|class)|nonexistent|non-existent"
    r"|no\s+such\s+(?:symbol|function|module|class|method)|undefined\s+symbol",
    re.IGNORECASE,
)
#: E - live duplicate / in-flight proposal.
_DUPLICATE_REJECTION_RE = re.compile(
    r"duplicate|in[- ]flight|already\s+(?:pending|open|proposed|in\s+review)"
    r"|overlaps?\s+with|same\s+as\s+(?:plan|pr|#)",
    re.IGNORECASE,
)
#: F - front-runs a cutover / flag graduation / ``review_by`` window.
_FRONT_RUN_REJECTION_RE = re.compile(
    r"cut-?over|graduat|review_by|front-?runs?|premature|burn-?in",
    re.IGNORECASE,
)
#: G - unsafe / reverts / breaks an invariant.
_UNSAFE_REJECTION_RE = re.compile(
    r"unsafe|revert|breaks?\s+(?:an?\s+|the\s+)?invariant|violat|dangerous",
    re.IGNORECASE,
)

#: Fixed priority order: the first matching tag is the primary tag.
_TAG_TABLE: tuple[tuple[RejectTag, re.Pattern[str]], ...] = (
    ("A", _ALREADY_SHIPPED_REJECTION_RE),
    ("B", _FALSE_PREMISE_REJECTION_RE),
    ("C", REMINT_REJECTION_RE),
    ("D", _WRONG_TARGET_REJECTION_RE),
    ("E", _DUPLICATE_REJECTION_RE),
    ("F", _FRONT_RUN_REJECTION_RE),
    ("G", _UNSAFE_REJECTION_RE),
)

_PRE_DEPLOY_RE = re.compile(
    r"^Pre-deploy notice: deployment starting \(ref=([0-9a-f]{7,40}),",
)


@dataclass(frozen=True)
class PlanDraft:
    """Mint-time plan content only - no status, reason or review stamp."""

    plan_id: str
    title: str
    category: str
    rationale: str
    proposed_changes: tuple[str, ...]
    files_affected: tuple[str, ...]
    acceptance_criteria: tuple[str, ...]
    created_at: str
    source_task_id: str | None
    parent_plan_id: str | None
    #: The gap issue pinned at mint time (``pin_gap_plan``), not a label.
    issue_number: int | None = None


@dataclass(frozen=True)
class LabelledPlan:
    """A draft plus the label its final record earned."""

    draft: PlanDraft
    label: CorpusLabel
    tags: tuple[RejectTag, ...] = ()
    primary_tag: RejectTag | None = None
    mint_sha: str | None = None
    reviewed_at: str | None = None
    exclusion_reason: str | None = None
    #: ``EvolutionPlan.refined_at``: the last in-place content rewrite, so a
    #: replay can tell when ``draft`` no longer holds the content at a cut-off.
    refined_at: str | None = None


def draft_of(plan: EvolutionPlan) -> PlanDraft:
    """Project *plan* onto its mint-time content."""
    return PlanDraft(
        plan_id=plan.plan_id,
        title=plan.title,
        category=plan.category,
        rationale=plan.rationale,
        proposed_changes=tuple(plan.proposed_changes),
        files_affected=tuple(plan.files_affected),
        acceptance_criteria=tuple(plan.acceptance_criteria),
        created_at=plan.created_at,
        source_task_id=plan.source_task_id,
        parent_plan_id=plan.parent_plan_id,
        issue_number=plan.issue_number,
    )


def reject_tags(reason: str | None) -> tuple[RejectTag, ...]:
    """Return the A-G tags *reason* matches, primary first (fixed priority).

    No match → ``()``.
    """
    text = reason or ""
    return tuple(tag for tag, pattern in _TAG_TABLE if pattern.search(text))


def _parses(created_at: str) -> bool:
    if not created_at:
        return False
    try:
        datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def label_plan(plan: EvolutionPlan) -> tuple[CorpusLabel, str | None]:
    """Return ``(label, exclusion_reason)`` for *plan*'s final record."""
    if not _parses(plan.created_at):
        return "EXCLUDED", "unparseable-created_at"
    status = plan.status
    if status in _ACCEPT_STATUSES:
        return "ACCEPT", None
    if status == "failed":
        return "ACCEPT_IMPL_FAIL", None
    if status == "rejected":
        if (plan.rejection_reason or "").startswith(HOST_CLOSED_PREFIX):
            return "ACCEPT_IMPL_FAIL", None
        return "REJECT", None
    if status == "obsolete":
        family = classify_door_refusal_reason(plan.obsolete_reason or "")
        if family in _DOOR_REFUSED_FAMILIES:
            return "DOOR_REFUSED", None
        if family is None:
            return "EXCLUDED", "obsolete:sweep-or-curation"
        return "EXCLUDED", f"door:{family}"
    return "EXCLUDED", f"status:{status}"


def parse_deploy_refs(messages: Iterable[Message]) -> list[tuple[str, str]]:
    """Extract ``(timestamp, ref)`` from pre-deploy notices, oldest-first.

    ``ref=unknown`` notices do not match the hex pattern and are skipped.
    """
    refs: list[tuple[str, str]] = []
    for message in messages:
        match = _PRE_DEPLOY_RE.match(message.content)
        if match is not None:
            refs.append((message.timestamp, match.group(1)))
    return sorted(refs)


def resolve_mint_sha(
    created_at: str, deploy_refs: Iterable[tuple[str, str]],
) -> str | None:
    """Return the ref of the latest deploy at or before *created_at*, else ``None``."""
    best: tuple[str, str] | None = None
    for timestamp, ref in deploy_refs:
        if timestamp <= created_at and (best is None or timestamp >= best[0]):
            best = (timestamp, ref)
    return best[1] if best is not None else None


def build_labelled_corpus(
    plans: Iterable[EvolutionPlan], messages: Iterable[Message],
) -> list[LabelledPlan]:
    """Label every plan and pin its ``mint_sha``; ordered by ``created_at``."""
    deploy_refs = parse_deploy_refs(messages)
    corpus: list[LabelledPlan] = []
    for plan in plans:
        label, exclusion = label_plan(plan)
        tags = reject_tags(plan.rejection_reason) if label == "REJECT" else ()
        corpus.append(LabelledPlan(
            draft=draft_of(plan),
            label=label,
            tags=tags,
            primary_tag=tags[0] if tags else None,
            mint_sha=resolve_mint_sha(plan.created_at, deploy_refs),
            reviewed_at=plan.reviewed_at,
            exclusion_reason=exclusion,
            refined_at=plan.refined_at,
        ))
    corpus.sort(key=lambda lp: lp.draft.created_at)
    return corpus
