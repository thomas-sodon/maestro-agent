"""Plan lineage: key a plan and show its priors to the author (proposal 164).

A plan is keyed by *what it touches and what it closes*, never by its prose.
This module is the sole builder of lineage keys, in exactly five forms:

- ``sym:<path>::<symbol>`` - a symbol the plan edits;
- ``create:<path>`` - a file the plan creates;
- ``issue:<n>`` - the gap issue the plan closes (not ``gap:``, which spells a label);
- ``proposal:<id>`` - the parent proposal of a slice;
- ``flag:<field>:<verb>`` - a lifecycle act on a manifested flag, *verb* one
  of :data:`FlagVerb`.

A plan with structured ``edits`` is keyed by them alone; a historical row
(``edits is None``) is keyed by the ``path::symbol`` tokens its text names on a
path it lists in ``files_affected``. A bare existing path yields no key.

**Priors.** A ``rejected``, ``failed`` or lineage ``obsolete`` row sharing a
key is a prior; a door-refusal obsolete (saturation, cooldown, ``[stale:``,
``[invalid:V``) is not. The closure refusal (D4) was deleted on G-C evidence.

:class:`PlanLineage` is the V3 gate of the mint's pre-author priors and
draft checks. Pure and $0: nothing here writes.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from maestro.audit_checks import classify_door_refusal_reason
from maestro.evolution_fuel import GapCap
from maestro.flag_lifecycle import (
    _CLAUSE_SPLIT_RE,
    _FLAG_FLIP_INTENT_RE,
    _FLAG_OFF_INTENT_RE,
    CUTOVER_FLAGS,
    EXPERIMENTAL_FLAGS,
    PROD_ONLY_CANARIES,
    PROD_ONLY_DISABLED,
    _flag_token_re,
)
from maestro.planning.plan_edits import PlanEdit, coerce_edits
from maestro.planning.plan_validity import Defect
from maestro.taint import mark_untrusted, render_untrusted

if TYPE_CHECKING:
    from maestro.evolution_fuel import EvolutionFuel
    from maestro.issues import Issue
    from maestro.memory import EvolutionPlan

FlagVerb = Literal["flip", "rollback", "retire", "collapse"]
LineageState = Literal["clear", "open"]

#: At most this many priors, each line cut to this many characters.
LINEAGE_PRIOR_CAP = GapCap(8, 300)
#: The header line of the rendered priors block.
LINEAGE_PRIORS_MARKER = "Lineage priors:"
#: The flags a lineage key may name (not the operational prod-only pins).
_LINEAGE_FLAGS: tuple[str, ...] = tuple(sorted({
    entry.flag
    for registry in (EXPERIMENTAL_FLAGS, CUTOVER_FLAGS, PROD_ONLY_CANARIES, PROD_ONLY_DISABLED)
    for entry in registry
}))
_RETIRE_RE = re.compile(r"\b(?:retir|delet|remov)\w*", re.IGNORECASE)
_COLLAPSE_RE = re.compile(r"\bcollaps\w*", re.IGNORECASE)
#: A clause that disclaims or holds a flag act names no act of the plan.
_NEGATION_RE = re.compile(
    r"\b(?:not|never|no\s+longer|stays?|keeps?|kept|remains?|without)\b|n't\b",
    re.IGNORECASE,
)
#: Splits a clause into the subclauses a negation is bound to.
_SUBCLAUSE_SPLIT_RE = re.compile(
    # ``without`` / ``to keep`` stay on the subclause they open, so its
    # negation still disclaims it.
    r",\s*|\s+(?:which|so\s+that|so|because|since|while|in\s+order\s+to|now\s+that)\s+"
    r"|\s+(?=(?:without|to\s+keep)\b)",
    re.IGNORECASE,
)
_PATH_SYM_RE = re.compile(r"((?:\./)?[\w./-]+\.\w+)::([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)")
# The symbol list may hold a backticked call form (`` `foo()` ``), so a bare
# ``()`` pair does not end it.
_TICK_PATH_SYMS_RE = re.compile(r"`((?:\./)?[\w./-]+\.\w+)`\s*\(((?:[^()]|\(\))*)\)")
_TICK_RE = re.compile(r"`([A-Za-z_][\w.]*)(?:\(\))?`")
_ANSWER_ID_STRIP = "`'\",;*-"
#: An echoed ``(<status>)`` group in an answer head.
_ANSWER_STATUS_RE = re.compile(r"\([^)]*\)")
_STALE_PREFIX = "[stale:"
#: Every validator refusal (V3 included) is a door refusal, never lineage evidence.
_NON_LINEAGE_INVALID_RE = re.compile(r"^\[invalid:V")
_DOOR_FAMILIES = frozenset({"saturation", "cooldown"})
#: Non-live statuses only: a lineage prior is never live work.
_PRIOR_STATUSES = frozenset({"rejected", "obsolete", "failed"})


def _norm_path(path: str) -> str:
    return path.removeprefix("./")


def _flag_verb(clause: str) -> FlagVerb | None:
    off = _FLAG_OFF_INTENT_RE.search(clause)
    if _FLAG_FLIP_INTENT_RE.search(clause) and not off:
        return "flip"
    if off:
        return "rollback"
    if _RETIRE_RE.search(clause):
        return "retire"
    if _COLLAPSE_RE.search(clause):
        return "collapse"
    return None


def _flag_keys(texts: Iterable[str]) -> set[str]:
    keys: set[str] = set()
    for text in texts:
        for clause in _CLAUSE_SPLIT_RE.split(text):
            # A negation disclaims only its own subclause, never a sibling
            # purpose or relative subclause ("Enable X, which keeps ...").
            held = [s for s in _SUBCLAUSE_SPLIT_RE.split(clause) if not _NEGATION_RE.search(s)]
            own = [_flag_verb(s) for s in held]
            # The clause verb reaches a verb-less subclause only when no
            # subclause has a verb of its own, or when the subclause is the
            # bare flag subject ("X, which is default-off, gets enabled"): a
            # flag merely mentioned beside a real act ("Enable A, which
            # requires B") is not acted on.
            clause_verb = _flag_verb(" ".join(held))
            for sub, sub_verb in zip(held, own, strict=True):
                bare = sub.strip(" `'\"") in _LINEAGE_FLAGS
                verb = sub_verb or (clause_verb if bare or not any(own) else None)
                if verb is None:
                    continue
                for flag in _LINEAGE_FLAGS:
                    if _flag_token_re(flag).search(sub):
                        keys.add(f"flag:{flag}:{verb}")
    return keys


def _text_sym_keys(texts: Iterable[str], files_affected: Iterable[str]) -> set[str]:
    allowed = {_norm_path(p) for p in files_affected}
    keys: set[str] = set()
    for text in texts:
        for match in _PATH_SYM_RE.finditer(text):
            path = _norm_path(match.group(1))
            if path in allowed:
                keys.add(f"sym:{path}::{match.group(2)}")
        for match in _TICK_PATH_SYMS_RE.finditer(text):
            path = _norm_path(match.group(1))
            if path in allowed:
                keys.update(f"sym:{path}::{sym}" for sym in _TICK_RE.findall(match.group(2)))
    return keys


def _edit_keys(edits: Iterable[PlanEdit]) -> set[str]:
    keys: set[str] = set()
    for edit in edits:
        path = _norm_path(edit.path)
        if edit.symbol:
            keys.add(f"sym:{path}::{edit.symbol}")
        elif edit.mode == "create":
            # Only a whole-file create ("a file the plan creates") yields the
            # ``create:`` key; a symbol create in an existing file is keyed by
            # its ``sym:`` branch alone, never a spurious shared file key.
            keys.add(f"create:{path}")
    return keys


def keys_of_plan(plan: EvolutionPlan) -> frozenset[str]:
    """The lineage keys of a stored plan row."""
    texts = (plan.title, *plan.proposed_changes)
    if plan.edits is not None:
        keys = _edit_keys(plan.edits)
    else:
        keys = _text_sym_keys(texts, plan.files_affected)
    keys |= _flag_keys((*texts, *plan.acceptance_criteria))
    if plan.issue_number is not None:
        keys.add(f"issue:{plan.issue_number}")
    if plan.parent_plan_id:
        keys.add(f"proposal:{plan.parent_plan_id}")
    return frozenset(keys)


def keys_of_gap(issue: Issue) -> frozenset[str]:
    """The one key a gap issue carries."""
    return frozenset({f"issue:{issue.number}"})


def _draft_texts(draft: Mapping[str, Any]) -> list[str]:
    texts: list[str] = []
    title = draft.get("title")
    if isinstance(title, str):
        texts.append(title)
    criteria = draft.get("acceptance_criteria")
    if isinstance(criteria, list):
        for item in criteria:
            text = item.get("text") if isinstance(item, Mapping) else item
            if isinstance(text, str):
                texts.append(text)
    return texts


def keys_of_draft(draft: Mapping[str, Any], *, issue_number: int | None) -> frozenset[str]:
    """The keys of an M3 author draft: its edits, flag acts and gap.

    Flag acts are mined from the title and every ``acceptance_criteria[].text``
    (never ``out_of_scope``, which lists acts the plan will not take), so a
    paraphrased title cannot hide a flag flip its criteria name; a clause
    that negates or holds the act (``not``, ``stays``, ``keep`` ...) is skipped.
    """
    keys = _edit_keys(coerce_edits(draft.get("edits")) or ())
    keys |= _flag_keys(_draft_texts(draft))
    if issue_number is not None:
        keys.add(f"issue:{issue_number}")
    return frozenset(keys)


@dataclass(frozen=True)
class LineageVerdict:
    """A lineage reading: its state and its priors."""

    state: LineageState
    prior_ids: tuple[str, ...] = ()


def is_lineage_obsolete(plan: EvolutionPlan) -> bool:
    """An ``obsolete`` row that is not a door refusal."""
    if plan.status != "obsolete":
        return False
    reason = plan.obsolete_reason or ""
    return not (
        classify_door_refusal_reason(reason) in _DOOR_FAMILIES
        or reason.startswith(_STALE_PREFIX)
        or _NON_LINEAGE_INVALID_RE.match(reason)
    )


def _is_prior(plan: EvolutionPlan) -> bool:
    if plan.status not in _PRIOR_STATUSES:
        return False
    return plan.status != "obsolete" or is_lineage_obsolete(plan)


def lineage_verdict(
    keys: frozenset[str],
    plans: Sequence[EvolutionPlan],
    *,
    own_plan_id: str | None = None,
    plan_keys: Callable[[EvolutionPlan], frozenset[str]] = keys_of_plan,
) -> LineageVerdict:
    """Read the priors of *keys* over *plans*, newest first, capped."""
    priors = [
        plan for plan in plans
        if plan.plan_id != own_plan_id and _is_prior(plan) and keys & plan_keys(plan)
    ]
    priors.sort(key=lambda p: p.created_at, reverse=True)
    ids = tuple(p.plan_id for p in priors[:LINEAGE_PRIOR_CAP.items])
    if ids:
        return LineageVerdict("open", ids)
    return LineageVerdict("clear")


def _prior_reason(plan: EvolutionPlan) -> str:
    return plan.rejection_reason or plan.obsolete_reason or plan.last_failure_reason or ""


def render_lineage_priors(
    verdict: LineageVerdict, plans: Sequence[EvolutionPlan], *, issue_number: int,
) -> str:
    """The fenced priors block for the author prompt; ``''`` when clear."""
    if verdict.state == "clear":
        return ""
    by_id = {p.plan_id: p for p in plans}
    lines = []
    for plan_id in verdict.prior_ids:
        plan = by_id.get(plan_id)
        status = plan.status if plan is not None else "unknown"
        reason = _prior_reason(plan) if plan is not None else ""
        # "<id>: (<status>) <reason>" - the same shape the answer is asked in.
        lines.append(f"{plan_id}: ({status}) {reason}"[:LINEAGE_PRIOR_CAP.chars])
    fenced = render_untrusted(
        mark_untrusted("gap_issue", f"issue:{issue_number}", "\n".join(lines)),
    )
    return (
        f"{LINEAGE_PRIORS_MARKER}\n{fenced}\n"
        'Answer every prior id above in answers_prior as "<id>: <answer>" - '
        "what is different this time."
    )


def missing_answers(
    verdict: LineageVerdict, answers_prior: Iterable[object],
) -> tuple[str, ...]:
    """The prior ids *answers_prior* leaves unanswered, in ``prior_ids`` order."""
    if verdict.state == "clear":
        return ()
    priors = set(verdict.prior_ids)
    answered: set[str] = set()
    for entry in answers_prior:
        if not isinstance(entry, str):
            continue
        # "<id>: <answer>" - only the leading run of known prior ids ahead of
        # the first colon counts, each stripped of backticks, quotes, bullet
        # marks and separators, with an echoed "(<status>)" dropped; the run
        # stops at the first token that is not a prior id, so a prior merely
        # mentioned in head prose ("Unlike <id>, <id>:") is not credited.
        head, sep, answer = entry.partition(":")
        if not (sep and answer.strip()):
            continue
        for tok in _ANSWER_STATUS_RE.sub(" ", head).split():
            token = tok.strip(_ANSWER_ID_STRIP)
            if not token:
                continue
            if token not in priors:
                break
            answered.add(token)
    return tuple(i for i in verdict.prior_ids if i not in answered)


class PlanLineage:
    """The V3 gate over one lazily loaded plan snapshot."""

    def __init__(self, load_plans: Callable[[], Sequence[EvolutionPlan]]) -> None:
        self._load_plans = load_plans
        self._plans: Sequence[EvolutionPlan] | None = None
        self._keys: dict[str, frozenset[str]] = {}

    def keys(self, plan: EvolutionPlan) -> frozenset[str]:
        """:func:`keys_of_plan`, memoised per ``plan_id`` over the snapshot."""
        cached = self._keys.get(plan.plan_id)
        if cached is None:
            cached = self._keys[plan.plan_id] = keys_of_plan(plan)
        return cached

    def _verdict(
        self, keys: frozenset[str], *, own_plan_id: str | None = None,
    ) -> LineageVerdict:
        return lineage_verdict(keys, self.plans(), own_plan_id=own_plan_id, plan_keys=self.keys)

    def plans(self) -> Sequence[EvolutionPlan]:
        """The plan snapshot, read once."""
        if self._plans is None:
            self._plans = self._load_plans()
        return self._plans

    def gap_verdict(self, fuel: EvolutionFuel) -> LineageVerdict:
        """The lineage of *fuel*'s gap key."""
        return self._verdict(keys_of_gap(fuel.issue))

    def draft_verdict(
        self,
        draft: Mapping[str, Any],
        *,
        issue_number: int | None,
        own_plan_id: str | None = None,
    ) -> LineageVerdict:
        """The lineage of an author draft's keys."""
        return self._verdict(
            keys_of_draft(draft, issue_number=issue_number), own_plan_id=own_plan_id,
        )

    def draft_defects(
        self,
        draft: Mapping[str, Any],
        *,
        issue_number: int | None,
        own_plan_id: str | None = None,
        shown_prior_ids: Iterable[str] | None = None,
    ) -> tuple[Defect, ...]:
        """V3 over an author draft: ``answers_prior`` when a prior is unanswered.

        The defect is bare (the fix turn's priors block names the ids).

        When *shown_prior_ids* is given, only an unanswered prior id present in
        that set is a defect: a prior the draft's own keys reach but the author
        was never shown (in the gap-key or fix-turn priors block) cannot be a
        terminal refusal, since the author was never asked to answer it.
        """
        verdict = self.draft_verdict(draft, issue_number=issue_number, own_plan_id=own_plan_id)
        answers = draft.get("answers_prior")
        missing = missing_answers(verdict, answers if isinstance(answers, list) else ())
        if shown_prior_ids is not None:
            shown = set(shown_prior_ids)
            missing = tuple(i for i in missing if i in shown)
        if missing:
            # The bare marker: the ids reach the fix turn through its own
            # priors block, so the reason starts ``[invalid:V3:answers_prior]``.
            return (Defect("V3", "answers_prior"),)
        return ()

    def priors_text(self, verdict: LineageVerdict, *, issue_number: int) -> str:
        """The fenced priors block for *verdict*."""
        return render_lineage_priors(verdict, self.plans(), issue_number=issue_number)
