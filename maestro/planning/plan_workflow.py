"""The mint workflow: frame, author, validate with one second turn (proposal 163).

Turns one admitted gap into a plan draft, read-only:

- **M1 frame ($0).** :func:`build_concern_frame` renders the fenced gap block
  (exactly :func:`~maestro.evolution_fuel.render_gap_block`) and mines capped
  noun tuples from the raw title and body. An operator gap too short to plan
  from abstains as :class:`NoPlan` ``needs_human`` before any model call.
- **M2 lenses and B1 route ($0).** Given a :class:`MintEvidence`,
  :func:`~maestro.planning.lenses.run_lenses` builds a capped evidence brief and
  :func:`~maestro.planning.lenses.route_b1` verifies its citations; detector
  fuel with a verified ``already_shipped`` ground returns
  a :class:`~maestro.planning.lenses.B1Abstention` before any call, else the
  fenced brief is appended to the author prompt.
- **V3 priors ($0).** With ``MintEvidence.lineage_gate`` set, an open lineage
  appends its fenced priors to the author prompt; nothing is refused for
  closure (deleted on G-C evidence). Whenever the first draft's own lineage is
  open the fix turn re-renders the draft's priors (regardless of the first
  refusal's defect kind), and the terminal V3 check binds only to priors the
  author was shown — a prior reached only through a fix-turn edit is never a
  terminal refusal.
- **M3 author (1 call).** One ``plan_author`` node through
  :func:`~maestro.workflows.engine.fan_out` against the flat
  :data:`AUTHOR_OUTPUT_FORMAT`, whose ``decision`` may be ``no_plan``. With
  ``allow_proposal`` (``[loop] multi_pr_proposals_enabled``) the schema is
  :data:`AUTHOR_PROPOSAL_OUTPUT_FORMAT` and ``decision`` may also be
  ``proposal``: an ordered chain of 2 to ``PROPOSAL_MAX_SLICES`` per-plan
  drafts, each judged like a lone plan against its predecessors' edits (else
  V5 ``slices``) and returned as :attr:`MintVerdict.PROPOSAL`; a chain refused
  twice falls back to ``INVALID`` with its first refused slice. With
  ``allow_gap_survey`` (``[loop] plan_gap_survey_enabled``) the instructions
  call the gap's file list a survey, not a boundary.
- **M4 validate ($0).** The caller's *validate* callback judges the draft; a
  refusal earns exactly one ``author_fix`` turn, and a second refusal is
  returned as :attr:`MintVerdict.INVALID`. There is never a third call. With a
  lineage gate the V3 ``answers_prior`` draft check runs ahead of V4-V6. A
  criterion longer than ``ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS`` (the schema's
  bound, which a seam may not enforce) is a V6 ``criterion-length`` defect,
  never silently truncated.
- **Reference closure and sweep ($0).** With :class:`MintEvidence`, the author
  prompt carries the fenced files that reference the symbols the gap names
  (:func:`~maestro.tree_retrieval.reference_closure`). The second turn carries
  the undeclared reference *sites* of the draft's delete and modify edits
  (:func:`~maestro.planning.reference_sweep.sweep_references`): a refused
  draft's fix turn always, and an accepted first draft with undeclared sites
  earns one ``author_fix`` review turn, still inside :data:`MINT_MAX_CALLS`.
  An accepted revision replaces the draft and a ``no_plan`` revision abstains;
  a refused, halted or unusable revision keeps the accepted first draft (the
  review is advisory). The validator refuses a delete whose references a plan
  does not list.
- **Per-node options.** :class:`OptionsSeam` resolves its options per node id,
  so the author and fix turns never share a tree-read budget.

This module never writes: persistence, gate rows and journal events belong to
``EvolutionEngine.mint_gap_plan``, which consumes the :class:`MintOutcome`.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol

from maestro.call_policy import single_use_call
from maestro.evolution_fuel import EvolutionFuel, GapContextInputs, render_gap_block
from maestro.flag_lifecycle import _flag_token_re
from maestro.plan_review_message import VERIFY_REF_MAX_CHARS
from maestro.planning.evidence_tools import EvidenceSources
from maestro.planning.framing import planner_system
from maestro.planning.lenses import (
    B1Abstention,
    B1Route,
    RouteVerdict,
    render_evidence_brief,
    route_b1,
    run_lenses,
)
from maestro.planning.plan_edits import (
    EDIT_MODES,
    FORCED_CALLSITES_MAX_ITEMS,
    SIGNATURE_CHANGES,
    UNAFFECTED_REASON_MAX_CHARS,
    UNAFFECTED_SITES_MAX_ITEMS,
    PlanEdit,
    UnaffectedSite,
    coerce_edits,
    coerce_unaffected_sites,
)
from maestro.planning.plan_lineage import LINEAGE_PRIOR_CAP, LineageVerdict, PlanLineage
from maestro.planning.plan_validity import (
    MANIFESTED_FLAGS,
    MAX_CODE_FILES,
    MAX_FORCED_CALLSITE_FILES,
    Defect,
    ValidityVerdict,
)
from maestro.planning.reference_sweep import ReferenceSweep, render_sweep, sweep_references
from maestro.sdk import ErrorCategory, SDKError
from maestro.taint import decode_untrusted_json, mark_untrusted, render_untrusted
from maestro.tree_retrieval import ReferenceHits, TreeView, reference_closure
from maestro.types import (
    ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS,
    ACCEPTANCE_CRITERIA_MAX_ITEMS,
    PROPOSAL_GOAL_MAX_CHARS,
    PROPOSAL_MAX_SLICES,
)
from maestro.workflows.citations import CitationContext
from maestro.workflows.engine import (
    HaltReason,
    NodeOutcome,
    NodeStatus,
    WorkflowNode,
    WorkflowRun,
    WorkflowSeam,
    fan_out,
)

if TYPE_CHECKING:
    from maestro.memory import EvolutionPlan, EvolutionProposal
    from maestro.sdk import QueryOptions, QueryResult

logger = logging.getLogger(__name__)

#: An operator gap with fewer words than this abstains ``needs_human``.
MIN_CONCERN_WORDS = 8
#: Cap on each frame noun tuple.
MAX_FRAME_NOUNS = 8
#: The author turn plus at most one second turn (a refusal's fix, or a review).
MINT_MAX_CALLS = 2
#: The run's spend ceiling, in USD.
MINT_BUDGET_USD = 3.0
#: Cap on the refusal detail quoted into the fix turn: room for one V6
#: ``verify-ref`` reason per criterion at the cap, plus V4/V5 headroom.
MINT_FIX_DETAIL_CHARS = 2400
#: The one caller the workflow's nodes run as.
AUTHOR_CALLER = "plan_author"


def fix_detail(defects: Sequence[Defect]) -> str:
    """Join whole defect reasons within :data:`MINT_FIX_DETAIL_CHARS`.

    A reason is never cut mid-subject; any that do not fit are counted in a
    ``(+N more)`` suffix so the fix turn knows the list is incomplete.
    """
    reasons = [d.reason for d in defects]
    kept: list[str] = []
    for i, reason in enumerate(reasons):
        suffix = f" (+{len(reasons) - i - 1} more)" if i + 1 < len(reasons) else ""
        if len(" ".join([*kept, reason])) + len(suffix) > MINT_FIX_DETAIL_CHARS:
            break
        kept.append(reason)
    dropped = len(reasons) - len(kept)
    text = " ".join(kept)
    return f"{text} (+{dropped} more)".lstrip() if dropped else text

_OPERATOR_TRUSTS = ("operator", "operator_opened")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_SYMBOL_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_.]*)`")
_CLI_TICK_RE = re.compile(r"`maestro ([a-z][a-z0-9-]*)`")
_CLI_PROSE_RE = re.compile(r"\bmaestro ([a-z][a-z0-9]*(?:-[a-z0-9]+)+)\b")
_CONFIG_KEY_RE = re.compile(r"\[([a-z_][a-z0-9_.]*)\] ([a-z_][a-z0-9_]*)")
_PATH_RE = re.compile(
    r"(?<![\w/.])((?:[\w.-]+/)+[\w.-]+\.[A-Za-z0-9]+|[\w.-]+\.(?:toml|md))(?![\w/])"
)


@dataclass(frozen=True)
class NoPlan:
    """An abstention before any model call."""

    reason: str


@dataclass(frozen=True)
class ConcernFrame:
    """The gap as the author sees it: the fenced block plus capped nouns."""

    issue_number: int
    block: str
    symbols: tuple[str, ...]
    cli_tokens: tuple[str, ...]
    config_keys: tuple[str, ...]
    flags: tuple[str, ...]
    paths: tuple[str, ...]


def _capped_unique(items: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(items))[:MAX_FRAME_NOUNS]


def _raw_text(fuel: EvolutionFuel) -> str:
    return f"{fuel.issue.title}\n{fuel.issue.body}"


def _named_flags(text: str) -> list[str]:
    return [flag for flag in sorted(MANIFESTED_FLAGS) if _flag_token_re(flag).search(text)]


def build_concern_frame(
    fuel: EvolutionFuel, inputs: GapContextInputs, *, invited: bool = False,
) -> ConcernFrame | NoPlan:
    """Frame *fuel* at $0, or abstain ``needs_human`` on a too-short operator gap.

    Rederived detector gaps and red gates are never vague, and neither is a
    gap Thomas *invited* (a ``build`` after a park).
    """
    text = _raw_text(fuel)
    if (
        not invited
        and fuel.trust in _OPERATOR_TRUSTS
        and not fuel.bypasses_gates
        and len(_WORD_RE.findall(text)) < MIN_CONCERN_WORDS
    ):
        return NoPlan(reason="needs_human")
    cli = [m.group(1) for m in _CLI_TICK_RE.finditer(text)]
    cli += [m.group(1) for m in _CLI_PROSE_RE.finditer(text)]
    return ConcernFrame(
        issue_number=fuel.issue.number,
        block=render_gap_block(fuel, inputs),
        symbols=_capped_unique(_SYMBOL_RE.findall(text)),
        cli_tokens=_capped_unique(cli),
        config_keys=_capped_unique(
            [f"[{m.group(1)}] {m.group(2)}" for m in _CONFIG_KEY_RE.finditer(text)],
        ),
        flags=_capped_unique(_named_flags(text)),
        paths=_capped_unique(_PATH_RE.findall(text)),
    )


def operator_admitted_flags(fuel: EvolutionFuel) -> frozenset[str]:
    """V5 admission (iii): the flags an operator-class gap names, else empty."""
    if fuel.fuel_class != 2:
        return frozenset()
    return frozenset(_named_flags(_raw_text(fuel)))


# ── M3: the author ───────────────────────────────────────────────────────────

#: Count bound on each free list in the author draft (edits, answers_prior,
#: out_of_scope, evidence). With :data:`MINT_DRAFT_STR_MAX_CHARS` it bounds the
#: first draft at the source, since the fix turn re-embeds it whole (slicing
#: the fenced ``UntrustedText`` would break the fence).
MINT_DRAFT_LIST_MAX_ITEMS = 20
#: Length bound on every string in the author draft except a criterion's text,
#: ``no_plan_reason`` (bounded by :data:`NO_PLAN_REASON_MAX_CHARS`) and
#: ``proposal_goal`` (bounded by :data:`~maestro.types.PROPOSAL_GOAL_MAX_CHARS`,
#: its stored cap); a criterion's text is bounded by :data:`~maestro.types.ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS`
#: so the persisted criterion (and the ``verify_refs`` keyed by it) is never cut.
MINT_DRAFT_STR_MAX_CHARS = 400
#: Length bound on ``no_plan_reason``. Wider than :data:`MINT_DRAFT_STR_MAX_CHARS`
#: because every rendered or prompt-facing consumer caps it again (only the
#: ``evolution_note`` in ``events.jsonl``, which no prompt reads, keeps it
#: whole): the ``plan_workflow`` gate row's
#: ``detail[:200]``, ``park_abstained_gap``'s ``evidence_brief`` grounds and
#: 300-char audit line, and the gap-decision ask carries no free text. It is
#: still finite since the fix and review turns re-embed the first draft whole.
NO_PLAN_REASON_MAX_CHARS = 1200

_BOUNDED_STR: dict[str, Any] = {"type": "string", "maxLength": MINT_DRAFT_STR_MAX_CHARS}


def _bounded_list(items: dict[str, Any], max_items: int = MINT_DRAFT_LIST_MAX_ITEMS) -> dict[str, Any]:
    return {"type": "array", "items": items, "maxItems": max_items}


#: The per-plan draft fields: the lone-plan schema's and each chain slice's.
_DRAFT_PROPERTIES: dict[str, Any] = {
    "title": _BOUNDED_STR,
    "edits": _bounded_list({
        "type": "object",
        "properties": {
            "path": _BOUNDED_STR,
            "symbol": _BOUNDED_STR,
            "mode": {"type": "string", "enum": list(EDIT_MODES)},
        },
        "required": ["path", "mode"],
    }),
    "existing_owner": {"type": ["string", "null"], "maxLength": MINT_DRAFT_STR_MAX_CHARS},
    "answers_prior": _bounded_list(_BOUNDED_STR),
    "acceptance_criteria": _bounded_list({
        "type": "object",
        "properties": {
            "text": {"type": "string", "maxLength": ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS},
            "verify_ref": {"type": ["string", "null"], "maxLength": VERIFY_REF_MAX_CHARS},
        },
        "required": ["text"],
    }, ACCEPTANCE_CRITERIA_MAX_ITEMS),
    "out_of_scope": _bounded_list(_BOUNDED_STR),
}

#: One author disclaim of a same-named reference site
#: (``[loop] plan_unaffected_sites_enabled``).
_UNAFFECTED_SITES: dict[str, Any] = _bounded_list({
    "type": "object",
    "properties": {
        "path": _BOUNDED_STR,
        "site": _BOUNDED_STR,
        "reason": {"type": "string", "maxLength": UNAFFECTED_REASON_MAX_CHARS},
    },
    "required": ["path", "reason"],
}, UNAFFECTED_SITES_MAX_ITEMS)

#: One forced call-site file (``[loop] plan_forced_callsites_enabled``).
_FORCED_CALLSITES: dict[str, Any] = _bounded_list({
    "type": "object",
    "properties": {
        "path": _BOUNDED_STR,
        "forced_by": _BOUNDED_STR,
        "change": {"type": "string", "enum": list(SIGNATURE_CHANGES)},
    },
    "required": ["path", "forced_by", "change"],
}, FORCED_CALLSITES_MAX_ITEMS)


def author_output_format(
    *, proposal: bool, disclaim: bool, forced: bool = False,
) -> dict[str, Any]:
    """The author schema: with *proposal* (``[loop] multi_pr_proposals_enabled``)
    a third ``proposal`` decision carrying an ordered slice chain; with
    *disclaim* (``[loop] plan_unaffected_sites_enabled``) the lone draft and
    each slice also carry ``unaffected_sites``, and with *forced* (``[loop]
    plan_forced_callsites_enabled``) ``forced_callsites``. Without either the
    schema is exactly the pre-disclaim one."""
    draft = {
        **_DRAFT_PROPERTIES,
        **({"unaffected_sites": _UNAFFECTED_SITES} if disclaim else {}),
        **({"forced_callsites": _FORCED_CALLSITES} if forced else {}),
    }
    properties: dict[str, Any] = {
        "decision": {
            "type": "string", "enum": ["plan", "no_plan", *(["proposal"] if proposal else [])],
        },
        **draft,
        "no_plan_reason": {"type": "string", "maxLength": NO_PLAN_REASON_MAX_CHARS},
        "evidence": _bounded_list(_BOUNDED_STR),
    }
    if proposal:
        properties |= {
            "proposal_title": _BOUNDED_STR,
            "proposal_goal": {"type": "string", "maxLength": PROPOSAL_GOAL_MAX_CHARS},
            "slices": _bounded_list({
                "type": "object",
                "properties": {**draft, "evidence": _bounded_list(_BOUNDED_STR)},
                "required": ["title", "edits", "acceptance_criteria"],
            }, PROPOSAL_MAX_SLICES),
        }
    return {
        "type": "json_schema",
        "schema": {"type": "object", "properties": properties, "required": ["decision"]},
    }


AUTHOR_OUTPUT_FORMAT: dict[str, Any] = author_output_format(proposal=False, disclaim=False)
#: The author schema under ``[loop] multi_pr_proposals_enabled``.
AUTHOR_PROPOSAL_OUTPUT_FORMAT: dict[str, Any] = author_output_format(proposal=True, disclaim=False)

AUTHOR_INSTRUCTIONS = f"""Decide whether this repository needs a change to close the gap.

Answer decision "no_plan" with a no_plan_reason when the honest answer is that
no change is owed: the capability already ships, the premise is false, or the
change is not needed. "no_plan" is a first-class answer, not a failure.
no_plan_reason is at most {NO_PLAN_REASON_MAX_CHARS} characters; put each ground on its own line.

Otherwise answer decision "plan" with the smallest change that closes the gap.
- edits: one {{path, symbol, mode}} per edit. Every path and symbol must already
  exist in the tree, unless the mode is "create".
- removing a symbol is its own "delete" edit naming that symbol, never a
  "modify"; every file that references a deleted symbol (its tests and guards
  included) must be edited too.
- changing a symbol's behaviour or signature also edits each test and doc that
  pins the old behaviour; name each such test as its own edit (its path plus
  Class.name or name), or edit the whole file with no symbol, which covers
  every test in it.
- acceptance_criteria: each {{text, verify_ref}}. Give every criterion one
  verify_ref naming a test (tests/<module>.py::test_<name>) or a CLI
  invocation (maestro <subcommand>) that checks it. A verify_ref naming a test
  not yet in the tree needs a "create" edit naming that test (Class.name or
  name), its class, or the whole file. List each verify_ref once: two
  criteria never share one verify_ref. Each text is at most
  {ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS} characters, one complete sentence; a longer one is refused.
- existing_owner: "<path>::<symbol>" of the code that already owns this
  concern (e.g. maestro/memory.py::Memory.refine_plan), or null.
- a plan touching two or more code files must pair every code file with an
  edit to its tests/test_<stem>.py, or the scope gate refuses it.
- evidence: the facts the plan rests on, one per line.
- limits: title, each path and symbol, existing_owner, and each answers_prior,
  out_of_scope and evidence entry are at most {MINT_DRAFT_STR_MAX_CHARS} characters;
  edits, answers_prior, out_of_scope and evidence hold at most
  {MINT_DRAFT_LIST_MAX_ITEMS} entries; at most {ACCEPTANCE_CRITERIA_MAX_ITEMS}
  acceptance_criteria; each verify_ref is at most {VERIFY_REF_MAX_CHARS}
  characters. A longer value is refused and the whole answer is lost."""

#: The disclaim bullet under ``[loop] plan_unaffected_sites_enabled``.
_DISCLAIM_BULLET = f"""
- unaffected_sites: when a site shown for a deleted symbol is a different
  symbol that only shares its name (another class's field, another function's
  parameter), list it as {{path, site, reason}}. When the file names only the
  other symbol, prefer an empty site: it covers every site in the file,
  including any the sweep could not show. Otherwise site is the enclosing name
  exactly as the sweep shows it (Class.member or function); a module-level line,
  shown as the bare path, is covered only by an empty site. A disclaim belongs
  to the slice that deletes the symbol. A listed site covers every
  deleted name there, so the reason names each other symbol, e.g. "different
  symbol: QueryResult.untrusted_input". Every listed site must exist and name
  a deleted word, and the reviewer sees each one. A real reference is edited,
  never listed. At most {UNAFFECTED_SITES_MAX_ITEMS} sites; each path and site
  at most {MINT_DRAFT_STR_MAX_CHARS} characters; each reason at most
  {UNAFFECTED_REASON_MAX_CHARS} characters."""

#: The forced call-site bullet under ``[loop] plan_forced_callsites_enabled``.
_FORCED_CALLSITE_BULLET = f"""
- forced_callsites: a plan may touch up to {MAX_FORCED_CALLSITE_FILES} caller
  files beyond the {MAX_CODE_FILES}-code-file cap only when a delete, rename or
  required-parameter removal in another file of the same plan breaks them. List
  each such file as {{path, forced_by: "<path>::<symbol>", change}}, with
  change one of "delete", "rename", "remove-parameter". Such a file may carry
  only "modify" edits naming the enclosing function or method of each call
  site (still paired with its tests for the scope gate); any other edit on it,
  or a false declaration, refuses the plan, and the reviewer sees each one. A
  file whose own signature change forces another file stays counted; never
  list it. A required-parameter removal is one plan, never split across slices."""

#: The gap-survey bullet under ``[loop] plan_gap_survey_enabled``.
_GAP_SURVEY_BULLET = """
- the gap's file list, Scope and Evidence are the filer's survey, not a
  boundary: edit every file the change provably requires (every rule above
  still binds), and for each edited file the gap does not list, say why in
  evidence. "no_plan" because a required file is missing from the gap's list
  is not an honest answer. What binds is the gap's Acceptance (what must be
  true): never widen the goal beyond it. An explicit exclusion the gap states
  anywhere (a file or behaviour it says not to touch) still binds."""

#: The ``_named_nouns`` heading; flag-off it is today's string unchanged.
NAMED_NOUNS_HEADING = "Named in the gap (anchor edits and verify_refs to these)"
#: The heading under ``[loop] plan_gap_survey_enabled``.
NAMED_NOUNS_HEADING_SURVEY = (
    "Named in the gap (the filer's survey: anchor edits and verify_refs to these, "
    "and edit any other file the change requires)"
)

_PROPOSAL_PARAGRAPH = f"""

Answer decision "proposal" only when one plan would touch more than
{MAX_CODE_FILES} code files and an ordered sequence of slices exists, each
small enough and green on its own (a staged removal: give a parameter a
default, migrate its callers, then delete it). "no_plan" for size alone is
wrong when such a sequence exists. A proposal carries proposal_title,
proposal_goal and 2 to {PROPOSAL_MAX_SLICES} slices in order; each slice is a
full plan draft (title, edits, existing_owner, answers_prior,
acceptance_criteria, out_of_scope, evidence) following every rule above. A
slice may build on what earlier slices create or edit. proposal_title is at
most {MINT_DRAFT_STR_MAX_CHARS} characters and proposal_goal at most
{PROPOSAL_GOAL_MAX_CHARS} characters."""

AUTHOR_PROPOSAL_INSTRUCTIONS = f"{AUTHOR_INSTRUCTIONS}{_PROPOSAL_PARAGRAPH}"


def _output_format(*, proposal: bool, disclaim: bool, forced: bool = False) -> dict[str, Any]:
    """The author schema; flag-off it is the very constant, not a rebuilt copy."""
    if disclaim or forced:
        return author_output_format(proposal=proposal, disclaim=disclaim, forced=forced)
    return AUTHOR_PROPOSAL_OUTPUT_FORMAT if proposal else AUTHOR_OUTPUT_FORMAT


def author_instructions(
    *, proposal: bool, disclaim: bool, forced: bool = False, survey: bool = False,
) -> str:
    """The author instructions; without *disclaim*, *forced* and *survey*
    exactly :data:`AUTHOR_INSTRUCTIONS` / :data:`AUTHOR_PROPOSAL_INSTRUCTIONS`."""
    disclaim_text = _DISCLAIM_BULLET if disclaim else ""
    forced_text = _FORCED_CALLSITE_BULLET if forced else ""
    survey_text = _GAP_SURVEY_BULLET if survey else ""
    return (
        f"{AUTHOR_INSTRUCTIONS}{disclaim_text}{forced_text}{survey_text}"
        f"{_PROPOSAL_PARAGRAPH if proposal else ''}"
    )


def criterion_length_defects(draft: dict[str, Any]) -> tuple[Defect, ...]:
    """V6 ``criterion-length`` for each draft criterion over the persisted cap.

    ``to_plan`` would otherwise cut the text silently, so the reviewer would
    approve a criterion no author wrote.
    """
    cap = ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS
    defects: list[Defect] = []
    raw = draft.get("acceptance_criteria")
    items = raw if isinstance(raw, list) else ()
    for i, item in enumerate(items):
        text = item.get("text") if isinstance(item, dict) else None
        if isinstance(text, str) and len(text) > cap:
            defects.append(Defect("V6", "criterion-length", f"{i}:{len(text)}>{cap}"))
    return tuple(defects)


class MintParseError(Exception):
    """The author's reply was not a usable draft."""


def parse_draft(outcome: NodeOutcome, *, allow_proposal: bool = False) -> dict[str, Any]:
    """Decode *outcome*'s fenced draft; :class:`MintParseError` when unusable.

    ``proposal`` is a usable decision only with *allow_proposal*, and then its
    ``slices`` must be a list of objects.
    """
    if outcome.output is None:
        raise MintParseError(f"node {outcome.node_id!r} produced no output")
    try:
        draft = decode_untrusted_json(outcome.output)
    except ValueError as exc:
        raise MintParseError(str(exc)) from exc
    if not isinstance(draft, dict):
        raise MintParseError(f"draft is a {type(draft).__name__}, expected an object")
    decision = draft.get("decision")
    if allow_proposal and decision == "proposal":
        slices = draft.get("slices")
        if not isinstance(slices, list) or not all(isinstance(x, dict) for x in slices):
            raise MintParseError("proposal draft slices is not a list of objects")
        return draft
    if decision not in ("plan", "no_plan"):
        raise MintParseError(f"draft decision {decision!r} is not plan/no_plan")
    return draft


# ── M4 and the run ───────────────────────────────────────────────────────────


class MintVerdict(StrEnum):
    """How one mint ended."""

    PLAN = "plan"
    PROPOSAL = "proposal"
    NO_PLAN = "no_plan"
    INVALID = "invalid"
    HALTED = "halted"


@dataclass(frozen=True)
class MintOutcome:
    """The result of :func:`run_mint`; the caller does every write.

    *grounding_nodes* names the nodes whose tree reads ground *plan*; ``None``
    means every node the run called (a review turn whose revision was not kept
    names only ``author``).

    A :attr:`MintVerdict.PROPOSAL` carries the accepted chain in *slices*
    (unlinked; *plan* is its head) with *proposal_title* / *proposal_goal*;
    the caller links it and sets *proposal*.
    """

    verdict: MintVerdict
    plan: EvolutionPlan | None = None
    refusal: ValidityVerdict | None = None
    abstention: str | None = None
    no_plan_reason: str = ""
    fix_turns: int = 0
    halt: HaltReason | None = None
    calls: int = 0
    error_category: ErrorCategory | None = None
    grounding_nodes: tuple[str, ...] | None = None
    slices: tuple[EvolutionPlan, ...] = ()
    proposal_title: str = ""
    proposal_goal: str = ""
    proposal: EvolutionProposal | None = None


class MintValidator(Protocol):
    """The M4 callback: ``None`` for an accepted plan, else its refusal."""

    def __call__(
        self, plan: EvolutionPlan, /, *, predecessors: tuple[EvolutionPlan, ...] = (),
    ) -> ValidityVerdict | None: ...


def new_mint_run(label: str, throttled: Callable[[], bool]) -> WorkflowRun:
    """A run bounded by :data:`MINT_BUDGET_USD` and :data:`MINT_MAX_CALLS`."""
    return WorkflowRun(
        label=label, budget_usd=MINT_BUDGET_USD,
        max_calls=MINT_MAX_CALLS, throttled=throttled,
    )


@dataclass(frozen=True)
class MintEvidence:
    """What M2 and B1 read; *invited* is evaluated lazily, at most when needed."""

    sources: EvidenceSources
    ctx: CitationContext
    lineage_gate: PlanLineage | None = None
    invited: Callable[[], bool] = lambda: False


def _named_nouns(frame: ConcernFrame, *, survey: bool = False) -> str:
    """Render the capped nouns, fenced: they are mined from host-editable text."""
    rows = [
        (label, values) for label, values in (
            ("symbols", frame.symbols), ("paths", frame.paths),
            ("cli tokens", frame.cli_tokens), ("config keys", frame.config_keys),
            ("flags", frame.flags),
        ) if values
    ]
    if not rows:
        return ""
    body = "\n".join(f"{label}: {', '.join(values)}" for label, values in rows)
    fenced = render_untrusted(
        mark_untrusted("gap_issue", f"issue:{frame.issue_number}", body),
    )
    heading = NAMED_NOUNS_HEADING_SURVEY if survey else NAMED_NOUNS_HEADING
    return f"\n\n{heading}:\n{fenced}"


async def _closure_block(
    view: TreeView, words: list[str], *, source: str, provenance: str, heading: str,
) -> str:
    """The fenced reference closure of *words*, or ``""`` when nothing references them."""
    if not words:
        return ""
    hits = await asyncio.to_thread(reference_closure, view, words)
    rows = [_closure_row(hit) for hit in hits if hit.total or hit.docs_total]
    if not rows:
        return ""
    fenced = render_untrusted(mark_untrusted(source, provenance, "\n".join(rows)))
    return f"{heading}:\n{fenced}"


def _closure_row(hit: ReferenceHits) -> str:
    if hit.total > len(hit.paths):
        return f"{hit.word} ({hit.total} files): too common to list"
    if not hit.total:
        return f"{hit.word}: {_docs_segment(hit)}"
    row = f"{hit.word} ({hit.total} files): {', '.join(hit.paths)}"
    if hit.docs_total:
        row += f"; {_docs_segment(hit)}"
    return row


def _docs_segment(hit: ReferenceHits) -> str:
    more = hit.docs_total - len(hit.docs)
    tail = f", +{more} more" if more > 0 else ""
    return f"docs ({hit.docs_total}): {', '.join(hit.docs)}{tail}"


#: Backticked file names (``evolution.py``) leave an extension as a last segment.
_FILE_EXTENSION_WORDS = frozenset(
    {"py", "pyi", "toml", "md", "json", "jsonl", "txt", "yml", "yaml", "js", "ts",
     "sh", "cfg", "ini", "db", "html", "css", "lock"},
)


def _frame_closure_words(symbols: Sequence[str]) -> list[str]:
    return [
        word for s in symbols
        if (word := s.rpartition(".")[2]) not in _FILE_EXTENSION_WORDS
    ]


#: The heading of the fenced sweep block in the second turn.
SWEEP_HEADING = (
    "Reference sites your edits may break (declare each as an edit, or say in "
    "evidence why it is unaffected; an edit naming a file with no symbol covers "
    "every site in that file)"
)
#: :data:`SWEEP_HEADING` under ``[loop] plan_unaffected_sites_enabled``.
SWEEP_HEADING_DISCLAIM = (
    "Reference sites your edits may break (declare each as an edit, or say in "
    "evidence why it is unaffected; an edit naming a file with no symbol covers "
    "every site in that file; a site of a deleted symbol that is a different "
    "symbol sharing the name may instead be listed in unaffected_sites with a reason naming that symbol)"
)
#: The closing line of the review turn, and its disclaim variant.
REVIEW_CLOSING = (
    "Return the revised draft, or the same draft with evidence for each "
    "site it leaves alone, or no_plan."
)
REVIEW_CLOSING_DISCLAIM = (
    "Return the revised draft, or the same draft with evidence for each "
    "site it leaves alone (a site of a deleted symbol that is a different "
    "symbol sharing the name may be listed in unaffected_sites with a reason naming that symbol), or no_plan."
)
#: The closing line of the fix turn, and its disclaim variant.
FIX_CLOSING = "Return a corrected draft, or no_plan."
FIX_CLOSING_DISCLAIM = (
    "Return a corrected draft (a site of a deleted symbol that is a different "
    "symbol sharing the name may instead be listed in unaffected_sites with a reason "
    "naming that symbol), or no_plan."
)


def _slice_drafts(draft: dict[str, Any]) -> list[dict[str, Any]]:
    """A ``proposal`` draft's slices, else the draft itself as its one slice."""
    if draft.get("decision") == "proposal":
        return list(draft.get("slices") or [])
    return [draft]


def _draft_edits(draft: dict[str, Any]) -> list[PlanEdit]:
    """The edits of *draft*: for a chain, the union over its slices, in order."""
    return [e for d in _slice_drafts(draft) for e in coerce_edits(d.get("edits")) or []]


def _draft_unaffected(draft: dict[str, Any]) -> tuple[UnaffectedSite, ...]:
    """The disclaims of *draft*: for a chain, the union over its slices."""
    return tuple(
        u for d in _slice_drafts(draft) for u in coerce_unaffected_sites(d.get("unaffected_sites")) or []
    )


async def _sweep_block(
    view: TreeView, draft: dict[str, Any], *, allow_disclaim: bool = False,
) -> tuple[ReferenceSweep, str]:
    """The undeclared reference sites of *draft*'s edits (a chain's union), and
    their fenced block (``""`` when there is nothing to show). With
    *allow_disclaim* the draft's ``unaffected_sites`` are left out and the
    heading says a site may be disclaimed."""
    edits = _draft_edits(draft)
    unaffected = _draft_unaffected(draft) if allow_disclaim else ()
    sweep = await asyncio.to_thread(sweep_references, view, edits, unaffected=unaffected)
    body = render_sweep(sweep)
    if not body:
        return sweep, ""
    fenced = render_untrusted(mark_untrusted("workflow_node", "reference_sweep", body))
    heading = SWEEP_HEADING_DISCLAIM if allow_disclaim else SWEEP_HEADING
    return sweep, f"{heading}:\n{fenced}"


def _author_prompt(
    frame: ConcernFrame, brief_text: str = "", priors_text: str = "", closure_text: str = "",
    instructions: str = AUTHOR_INSTRUCTIONS, *, survey: bool = False,
) -> str:
    brief = "".join(f"\n\n{t}" for t in (brief_text, priors_text, closure_text) if t)
    return (
        f"Close this capability gap.\n{frame.block}{_named_nouns(frame, survey=survey)}{brief}"
        f"\n\n{instructions}"
    )


def _halted(outcome: NodeOutcome, run: WorkflowRun, fix_turns: int) -> MintOutcome | None:
    if outcome.status is NodeStatus.DONE:
        return None
    return MintOutcome(
        MintVerdict.HALTED, halt=outcome.halt, fix_turns=fix_turns, calls=run.calls,
        error_category=outcome.error_category,
    )


async def _one_node(
    node_id: str, prompt: str, run: WorkflowRun, seam: WorkflowSeam,
    output_format: dict[str, Any] = AUTHOR_OUTPUT_FORMAT,
) -> NodeOutcome:
    node = WorkflowNode(
        node_id=node_id,
        caller="plan_author",
        prompt=prompt,
        system=planner_system("plan_author"),
        output_format=output_format,
    )
    [outcome] = await fan_out([node], 1, run=run, seam=seam, untrusted_input=True)
    return outcome


def _no_plan(draft: dict[str, Any], run: WorkflowRun, fix_turns: int) -> MintOutcome:
    reason = draft.get("no_plan_reason")
    return MintOutcome(
        MintVerdict.NO_PLAN, abstention="no_plan",
        no_plan_reason=reason if isinstance(reason, str) else "",
        fix_turns=fix_turns, calls=run.calls,
    )


async def run_mint(
    fuel: EvolutionFuel,
    inputs: GapContextInputs,
    *,
    seam: WorkflowSeam,
    throttled: Callable[[], bool],
    to_plan: Callable[[dict[str, Any]], EvolutionPlan],
    validate: MintValidator,
    evidence: MintEvidence | None = None,
    allow_proposal: bool = False,
    allow_disclaim: bool = False,
    allow_forced_callsites: bool = False,
    allow_gap_survey: bool = False,
) -> MintOutcome | B1Abstention:
    """Frame, (with *evidence*) run M2/B1, author, validate; never a write.

    At most one second turn: a refusal's fix, or (with *evidence*) a review of
    an accepted draft's undeclared reference sites. *validate* returns ``None``
    for an accepted plan, else the refusal; for a chain slice it is called
    with ``predecessors=`` the earlier slices' plans. With *allow_proposal*
    (``[loop] multi_pr_proposals_enabled``) the author may answer
    ``proposal``: 2 to :data:`~maestro.types.PROPOSAL_MAX_SLICES` slices,
    each judged like a lone plan against its predecessors (else V5
    ``slices``), with the same single second turn. With *allow_disclaim*
    (``[loop] plan_unaffected_sites_enabled``) the schema, instructions, sweep
    and closing lines admit ``unaffected_sites``; with *allow_forced_callsites*
    (``[loop] plan_forced_callsites_enabled``) the schema and instructions
    admit ``forced_callsites``; with *allow_gap_survey*
    (``[loop] plan_gap_survey_enabled``) the instructions and the named-noun
    heading call the gap's file list a survey, not a boundary, which the fix
    and review turns inherit by re-embedding the prompt. A :class:`MintParseError`, a non-transient ``SDKError``
    or a ``CitationVerifierError`` propagates.
    """
    invite_memo: list[bool] = []

    async def _invited(ev: MintEvidence) -> bool:
        # The invitation reads the host and the store: at most once per run.
        if not invite_memo:
            invite_memo.append(await asyncio.to_thread(ev.invited))
        return invite_memo[0]

    frame = build_concern_frame(fuel, inputs)
    if isinstance(frame, NoPlan) and evidence is not None and await _invited(evidence):
        frame = build_concern_frame(fuel, inputs, invited=True)
    if isinstance(frame, NoPlan):
        return MintOutcome(MintVerdict.NO_PLAN, abstention=frame.reason)
    brief_text = ""
    if evidence is not None:
        brief = await run_lenses(frame, fuel, evidence.sources)
        # verify_citations re-runs tree scans and git subprocesses: off the loop.
        route = await asyncio.to_thread(
            route_b1, brief, evidence.ctx, fuel_class=fuel.fuel_class, invited=False,
        )
        # The invitation reads the host and the store: paid only to lift an abstention.
        if route.verdict is RouteVerdict.ABSTAIN and await _invited(evidence):
            route = B1Route(RouteVerdict.PROCEED, (), route.report)
        if route.verdict is RouteVerdict.ABSTAIN:
            return B1Abstention(route, brief)
        brief_text = render_evidence_brief(brief, route, issue_number=frame.issue_number)
    gate = evidence.lineage_gate if evidence is not None else None
    priors_text = ""
    # The prior ids the author was shown: the gap-key block up front, extended
    # by the fix-turn block below. A prior reached only through a later edit,
    # never surfaced, is bounded out of the terminal V3 check.
    shown_prior_ids: frozenset[str] = frozenset()
    if gate is not None:
        verdict = await asyncio.to_thread(gate.gap_verdict, fuel)
        priors_text = gate.priors_text(verdict, issue_number=frame.issue_number)
        shown_prior_ids = frozenset(verdict.prior_ids)
    closure_text = ""
    if evidence is not None:
        closure_text = await _closure_block(
            evidence.sources.tree, _frame_closure_words(frame.symbols),
            source="gap_issue", provenance=f"issue:{frame.issue_number}",
            heading="Files that reference the symbols the gap names",
        )

    async def _judge_one(
        draft: dict[str, Any], plan: EvolutionPlan, shown: frozenset[str] | None,
        predecessors: Sequence[EvolutionPlan] = (),
    ) -> tuple[Defect, ...]:
        lineage: tuple[Defect, ...] = ()
        if gate is not None:
            lineage = tuple(await asyncio.to_thread(
                gate.draft_defects, draft, issue_number=frame.issue_number,
                own_plan_id=plan.plan_id, shown_prior_ids=shown,
            ))
        length = criterion_length_defects(draft)
        # The validator scans the tree for references: off the loop.
        if predecessors:
            rest = await asyncio.to_thread(validate, plan, predecessors=tuple(predecessors))
        else:
            rest = await asyncio.to_thread(validate, plan)
        return (*lineage, *length, *(rest.defects if rest is not None else ()))

    async def _judge_chain(draft: dict[str, Any], shown: frozenset[str] | None) -> _Judged:
        specs = _slice_drafts(draft)
        if not 2 <= len(specs) <= PROPOSAL_MAX_SLICES:
            head_spec = specs[0] if specs else draft
            head = to_plan(head_spec)
            refusal = ValidityVerdict(defects=(Defect("V5", "slices", str(len(specs))),))
            return _Judged(draft, (head,), (head_spec,), refusal, head)
        plans = [to_plan(spec) for spec in specs]
        defects: list[Defect] = []
        refused: EvolutionPlan | None = None
        for i, (spec, plan) in enumerate(zip(specs, plans, strict=True)):
            own = await _judge_one(spec, plan, shown, plans[:i])
            if own and refused is None:
                refused = plan
            defects += [
                Defect(d.criterion, d.code, f"s{i}:{d.subject}" if d.subject else f"s{i}")
                for d in own
            ]
        verdict = ValidityVerdict(defects=tuple(defects)) if defects else None
        return _Judged(draft, tuple(plans), tuple(specs), verdict, refused or plans[0])

    async def _evaluate(draft: dict[str, Any], shown: frozenset[str] | None) -> _Judged:
        """Judge a ``plan`` or ``proposal`` draft (never ``no_plan``)."""
        if draft["decision"] == "proposal":
            return await _judge_chain(draft, shown)
        plan = to_plan(draft)
        defects = await _judge_one(draft, plan, shown)
        verdict = ValidityVerdict(defects=defects) if defects else None
        return _Judged(draft, (plan,), (draft,), verdict, plan)

    output_format = _output_format(
        proposal=allow_proposal, disclaim=allow_disclaim, forced=allow_forced_callsites,
    )
    run = new_mint_run(f"plan_workflow:{frame.issue_number}", throttled)
    prompt = _author_prompt(
        frame, brief_text, priors_text, closure_text,
        author_instructions(
            proposal=allow_proposal, disclaim=allow_disclaim, forced=allow_forced_callsites,
            survey=allow_gap_survey,
        ),
        survey=allow_gap_survey,
    )
    first = await _one_node("author", prompt, run, seam, output_format)
    if (halted := _halted(first, run, 0)) is not None:
        return halted
    draft = parse_draft(first, allow_proposal=allow_proposal)
    if draft["decision"] == "no_plan":
        return _no_plan(draft, run, 0)
    # The first judge is unbounded: an unanswered prior the first draft reaches
    # earns the fix turn, where that prior is shown. Only the terminal judge is
    # bounded to the priors actually surfaced, so a prior reached solely through
    # a fix-turn edit is never a terminal V3 refusal.
    judged = await _evaluate(draft, None)
    if judged.refusal is None:
        if evidence is None:
            return judged.accepted(run, 0)
        return await _review_turn(
            evidence.sources.tree, prompt, first, judged, run, seam,
            judge=lambda d: _evaluate(d, shown_prior_ids),
            allow_proposal=allow_proposal, allow_disclaim=allow_disclaim,
            allow_forced_callsites=allow_forced_callsites,
        )
    refusal = judged.refusal
    detail = render_untrusted(mark_untrusted(
        "workflow_node", "author_refusal",
        fix_detail(refusal.defects),
    ))
    fix_priors = ""
    if gate is not None:
        # The draft's own keys may reach priors the gap-key block never showed;
        # render them whenever the first draft's lineage is open, regardless of
        # the first refusal's defect kind, so the fix turn can answer each and
        # the terminal V3 check binds only to priors the author was shown.
        # Slices touching the same files share a lineage: merge their prior
        # ids into one block rather than repeating it per slice.
        open_ids: dict[str, None] = {}
        for spec, plan in zip(judged.specs, judged.plans, strict=False):
            draft_verdict = gate.draft_verdict(
                spec, issue_number=frame.issue_number, own_plan_id=plan.plan_id,
            )
            if draft_verdict.state == "open":
                open_ids.update(dict.fromkeys(draft_verdict.prior_ids))
        if open_ids:
            shown = tuple(open_ids)[:LINEAGE_PRIOR_CAP.items]
            merged = LineageVerdict("open", shown)
            fix_priors = "\n\n" + gate.priors_text(merged, issue_number=frame.issue_number)
            shown_prior_ids |= frozenset(shown)
    fix_sweep = ""
    if evidence is not None:
        _, block = await _sweep_block(evidence.sources.tree, draft, allow_disclaim=allow_disclaim)
        fix_sweep = f"\n\n{block}" if block else ""
    fix_prompt = (
        f"{prompt}\n\nYour previous draft:\n{first.output}\n\n"
        f"It was refused: {detail}{fix_priors}{fix_sweep}\n"
        f"{FIX_CLOSING_DISCLAIM if allow_disclaim else FIX_CLOSING}"
    )
    second = await _one_node("author_fix", fix_prompt, run, seam, output_format)
    if (halted := _halted(second, run, 1)) is not None:
        return halted
    fixed = parse_draft(second, allow_proposal=allow_proposal)
    if fixed["decision"] == "no_plan":
        return _no_plan(fixed, run, 1)
    judged = await _evaluate(fixed, shown_prior_ids)
    if judged.refusal is None:
        return judged.accepted(run, 1)
    # A refused chain falls back to today's path: its first refused slice,
    # unlinked to any proposal, is what record_invalid retires.
    return MintOutcome(
        MintVerdict.INVALID, plan=judged.refused, refusal=judged.refusal,
        fix_turns=1, calls=run.calls,
    )


@dataclass(frozen=True)
class _Judged:
    """One judged ``plan`` or ``proposal`` draft.

    *plans* / *specs* hold the lone plan, or a chain's slices in order;
    *refused* is the first refused slice's plan (the head when none is).
    """

    draft: dict[str, Any]
    plans: tuple[EvolutionPlan, ...]
    specs: tuple[dict[str, Any], ...]
    refusal: ValidityVerdict | None
    refused: EvolutionPlan

    def accepted(
        self, run: WorkflowRun, fix_turns: int,
        grounding_nodes: tuple[str, ...] | None = None,
    ) -> MintOutcome:
        """The accepted outcome: one plan, or a :attr:`MintVerdict.PROPOSAL` chain."""
        if self.draft.get("decision") != "proposal":
            return MintOutcome(
                MintVerdict.PLAN, plan=self.plans[0], fix_turns=fix_turns,
                calls=run.calls, grounding_nodes=grounding_nodes,
            )
        title, goal = self.draft.get("proposal_title"), self.draft.get("proposal_goal")
        return MintOutcome(
            MintVerdict.PROPOSAL, plan=self.plans[0], slices=self.plans,
            proposal_title=title if isinstance(title, str) else "",
            proposal_goal=goal if isinstance(goal, str) else "",
            fix_turns=fix_turns, calls=run.calls, grounding_nodes=grounding_nodes,
        )


async def _review_turn(
    view: TreeView,
    prompt: str,
    first: NodeOutcome,
    judged: _Judged,
    run: WorkflowRun,
    seam: WorkflowSeam,
    *,
    judge: Callable[[dict[str, Any]], Awaitable[_Judged]],
    allow_proposal: bool = False,
    allow_disclaim: bool = False,
    allow_forced_callsites: bool = False,
) -> MintOutcome:
    """Show an accepted first draft its undeclared reference sites, once.

    No sites: the draft stands on one call. Otherwise one ``author_fix`` node
    reviews it: an accepted revision replaces it and a ``no_plan`` revision
    abstains. The review is advisory, so a revision that halts, is refused, or
    is unusable (an unparseable reply, or a schema-rejected structured output)
    keeps the accepted draft, logged at INFO; any other ``SDKError``
    propagates. A chain is swept over the union of its slices' edits.
    """
    sweep, block = await _sweep_block(view, judged.draft, allow_disclaim=allow_disclaim)
    if not sweep.sites:
        return judged.accepted(run, 0)
    review_prompt = (
        f"{prompt}\n\nYour draft:\n{first.output}\n\n"
        f"It passed validation, but it may miss these.\n{block}\n"
        f"{REVIEW_CLOSING_DISCLAIM if allow_disclaim else REVIEW_CLOSING}"
    )

    def _keep_first(reason: str) -> MintOutcome:
        logger.info("Mint review turn: %s; keeping the accepted first draft", reason)
        return judged.accepted(run, 1, grounding_nodes=("author",))

    output_format = _output_format(
        proposal=allow_proposal, disclaim=allow_disclaim, forced=allow_forced_callsites,
    )
    try:
        second = await _one_node("author_fix", review_prompt, run, seam, output_format)
    except SDKError as exc:
        if exc.category is not ErrorCategory.STRUCTURED_OUTPUT_INVALID:
            raise
        return _keep_first(f"revision rejected by the schema validator ({exc})")
    if second.status is not NodeStatus.DONE:
        return _keep_first(f"review node halted ({second.halt}, {second.error_category})")
    try:
        revised = parse_draft(second, allow_proposal=allow_proposal)
    except MintParseError as exc:
        return _keep_first(f"revision unparseable ({exc})")
    if revised["decision"] == "no_plan":
        return _no_plan(revised, run, 1)
    rejudged = await judge(revised)
    if rejudged.refusal is not None:
        return _keep_first(f"revision refused ({fix_detail(rejudged.refusal.defects)})")
    return rejudged.accepted(run, 1)


class OptionsSeam:
    """A single-use seam resolving per-call options for each node by its id.

    *options_for* is called once per node, so each node (the author, then the
    fix turn) can carry its own fresh tree grant rather than a spent one.
    """

    def __init__(self, options_for: Callable[[str], QueryOptions | None]) -> None:
        self._options_for = options_for

    async def call(self, node: WorkflowNode) -> QueryResult:
        """Run *node* on its own single-use session with that node's options."""
        return await single_use_call(
            node.caller, node.prompt, system=node.system,
            output_format=node.output_format, options=self._options_for(node.node_id),
        )
