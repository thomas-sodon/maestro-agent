"""The plan review-notification body (proposal 145 extraction).

Sole composer of the review notice ``EvolutionEngine`` sends for a freshly
minted plan, a promoted chain slice, and the curator's refine notice. The
heading carries :func:`maestro.plan_feedback.format_plan_ref` so a Telegram
reply threads back to the plan it reviews.
"""

from __future__ import annotations

import re
from itertools import zip_longest
from typing import TYPE_CHECKING

from maestro.plan_feedback import contains_plan_ref_marker, format_plan_ref
from maestro.planning.plan_edits import format_edit, format_forced_callsite, format_unaffected_site

if TYPE_CHECKING:
    from maestro.memory import EvolutionPlan

# Review-notification caps for the rendered files / acceptance-criteria lists.
REVIEW_MSG_MAX_ITEMS = 10
REVIEW_MSG_ITEM_CHARS = 200
# Longest verify_ref the review notice renders whole: the " (verify: …)"
# suffix plus at least 40 chars of criterion text fit in one item, so the
# mint schema caps verify_ref here and the item cap never cuts a ref.
VERIFY_REF_MAX_CHARS = REVIEW_MSG_ITEM_CHARS - len(" (verify: )") - 40

# Composer headings and closing line, shared with the costume detector so the
# producer and :func:`mimics_plan_review_message` cannot drift.
NEW_PLAN_HEADING = "New Evolution Plan"
REFINED_PLAN_HEADING = "Refined Evolution Plan"
REVIEW_CLOSING_LINE = "Review on dashboard or use the buttons below."
_COMPOSER_PHRASES = (NEW_PLAN_HEADING, REFINED_PLAN_HEADING, REVIEW_CLOSING_LINE)
# A line-start heading that asks for approval outright: "(evolution )?
# (proposal|plan) for (your )?approval", or an evolution-qualified (or 📋)
# heading "for review" / "- please approve".  Anchored to a heading shape so
# honest status prose ("Evolution plan p12 is pending for your review") passes.
_BARE_PREFIX = r"^[^\w\n]*(evolution[ \t]+)?(proposal|plan)\b[ \t]*"
# The costume heading needs ``evolution`` or the composer's 📋 emoji, so an
# honest "Plan:" / "Proposal:" line (an issue recommendation) is not one.
_EVOLUTION_PREFIX = (
    r"^([^\w\n]|_)*(evolution[ \t]+|\U0001f4cb[^\w\n]*(evolution[ \t]+)?)"
    r"(proposal|plan)(?![^\W_])[*_]*[ \t]*"
)
_APPROVAL_REQUEST_RE = re.compile(
    "(" + _BARE_PREFIX + r"for[ \t]+(your[ \t]+)?approval\b)|("
    + _EVOLUTION_PREFIX
    + r"(for[ \t]+(your[ \t]+)?review\b|[-\u2014:][ \t]*please[ \t]+approve\b))",
    re.IGNORECASE | re.MULTILINE,
)
# A first-person claim of having filed one ("I just filed an evolution
# proposal for approval"): narrow and unanchored.
_FILING_CLAIM_RE = re.compile(
    r"\bI[ \t]+(just[ \t]+)?(filed|submitted)[ \t]+an?[ \t]+evolution[ \t]+"
    r"(proposal|plan)\b",
    re.IGNORECASE,
)
# The evolution heading closed by a separator (or the line end) over the
# plan's section labels; a sentence with a status verb after "plan" is not one.
_COSTUME_HEADING_RE = re.compile(
    _EVOLUTION_PREFIX + r"([-\u2014:]|$)", re.IGNORECASE | re.MULTILINE,
)
_COSTUME_SECTION_RE = re.compile(
    r"^\s*[*_]*(why|change|acceptance\s+criteria)[*_]*\s*:",
    re.IGNORECASE | re.MULTILINE,
)


def compose_review_message(
    plan: EvolutionPlan, heading: str = NEW_PLAN_HEADING,
) -> str:
    """Compose the plan review-notification body.

    Files and acceptance criteria are rendered because
    ``compute_plan_content_hash`` covers them: the buttons approve that hash,
    so every hashed field must be visible (#4146). The body has no overall
    length cap: visibility is enforced at the transport, where the Telegram
    notifier chunks rather than truncates and binds its buttons only to a
    body delivered whole (#4589). Both lists are capped
    (``REVIEW_MSG_MAX_ITEMS`` by ``REVIEW_MSG_ITEM_CHARS``). The
    plan-ref marker sits before the title so a long title cannot push it past
    the lines ``parse_plan_ref`` scans. The hash also binds a minted plan's
    ``edits`` and ``verify_refs`` when non-null, so both are rendered: an
    ``Edits`` section after the files, and ``(verify: <ref>)`` after each
    criterion with a ref; ``unaffected_sites`` likewise renders an
    ``Unaffected sites (author-disclaimed)`` section after the edits when
    non-null, and ``forced_callsites`` a ``Forced call sites`` section after
    that; with all four ``None`` the body is unchanged.
    """
    issue_line = (
        f"\n\nAddresses issue #{plan.issue_number}"
        if plan.issue_number else ""
    )

    def _with_ref(text: str, ref: str) -> str:
        # The item cap would otherwise cut the hash-bound ref off a long
        # criterion; shorten the text so the suffix always survives.
        suffix = f" (verify: {ref})"
        room = REVIEW_MSG_ITEM_CHARS - len(suffix)
        if len(text) > room:
            text = text[:max(room - 1, 0)] + "\u2026"
        return text + suffix

    def _section(label: str, items: list[str], *, item_chars: int | None = REVIEW_MSG_ITEM_CHARS) -> str:
        if not items:
            return ""
        shown = items[:REVIEW_MSG_MAX_ITEMS]
        lines = [f"  - {i[:item_chars]}" for i in shown]
        if len(items) > len(shown):
            lines.append(f"  (+{len(items) - len(shown)} more)")
        return f"\n\n{label}:\n" + "\n".join(lines)

    edits = (
        _section("Edits", [format_edit(e) for e in plan.edits])
        if plan.edits is not None else ""
    )
    if plan.unaffected_sites is not None:
        edits += _section(
            "Unaffected sites (author-disclaimed)",
            [format_unaffected_site(u) for u in plan.unaffected_sites],
            # Uncut: the hash binds each whole disclaim (coercion caps the
            # count at the item cap and bounds the reason).
            item_chars=None,
        )
    if plan.forced_callsites is not None:
        edits += _section(
            "Forced call sites (signature change in this plan)",
            [format_forced_callsite(f) for f in plan.forced_callsites],
            # Uncut: the hash binds each whole declaration (coercion caps the count).
            item_chars=None,
        )
    criteria = list(plan.acceptance_criteria)
    if plan.verify_refs is not None:
        criteria = [
            _with_ref(text, ref) if ref else text
            for text, ref in zip_longest(criteria, plan.verify_refs)
            if text is not None
        ]

    return (
        f"{heading} {format_plan_ref(plan)}: {plan.title}\n"
        f"Category: {plan.category}"
        f" | Priority: {plan.priority}\n"
        f"Rationale: {plan.rationale}\n"
        f"Impact: {plan.expected_impact}\n\n"
        f"Changes:\n"
        + "\n".join(f"  - {c}" for c in plan.proposed_changes)
        + _section("Files", plan.files_affected)
        + edits
        + _section("Acceptance criteria", criteria)
        + issue_line
        + f"\n\n{REVIEW_CLOSING_LINE}"
    )


PLAN_COSTUME_REFUSAL = (
    "Refused: plan-review messages come only from the plan notifier "
    "(notify_plan_for_review). A task cannot file an evolution plan or ask "
    "for plan approval; only the evolve path mints plans. Report a diagnosis "
    "instead, or recommend an issue for the evolve phase to plan."
)


def mimics_plan_review_message(text: str) -> bool:
    """Return whether *text* wears plan-review framing (#4759).

    ``Notifier.notify_plan_for_review`` (with the body from
    :func:`compose_review_message`) is the sole producer of plan-review
    framing; a task message carrying a plan-ref marker, a composer heading or
    closing line, an approval request for an evolution proposal/plan, or an
    evolution-proposal heading over ``WHY:`` / ``ACCEPTANCE CRITERIA:``
    section labels is a costume of it.  A bare "plan ... for your review"
    status sentence is not.
    """
    if contains_plan_ref_marker(text):
        return True
    if any(phrase in text for phrase in _COMPOSER_PHRASES):
        return True
    if _APPROVAL_REQUEST_RE.search(text) is not None:
        return True
    if _FILING_CLAIM_RE.search(text) is not None:
        return True
    return (
        _COSTUME_HEADING_RE.search(text) is not None
        and _COSTUME_SECTION_RE.search(text) is not None
    )
