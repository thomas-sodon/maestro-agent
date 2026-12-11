"""The mint's M2 evidence lenses and its B1 abstention route (proposal 163).

M2 (:func:`run_lenses`) runs five $0 lenses over a framed gap and returns a
capped :class:`EvidenceBrief`:

- **L1** — every named symbol and CLI token resolves in the tree and each has
  pickaxe history on ``origin/main`` since the gap's current episode opened
  (its latest reopen, else creation) (``already_shipped``); a merged version
  for this issue since then is a ``prior_merge`` hint.
- **L2** — each named config key's effective value (``config_reading``).
- **L3** — retired (the lineage closure lens was deleted); L4-L6 keep their names.
- **L4** — each named symbol's definition sites (``existing_owner`` /
  ``owner_missing``).
- **L5** — each named tracked flag's lifecycle stage (``cutover_pending``).
- **L6** — live plans on this issue or naming a frame noun (``live_duplicate``).

B1 (:func:`route_b1`) checks every lens citation through one
:func:`~maestro.workflows.citations.verify_citations` call and, for detector
fuel only, abstains when a verified finding claims the gap already shipped.
Nothing here writes: the loop parks an abstention.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

from maestro.evolution_fuel import GAP_CONTEXT_CAPS, _cap_text
from maestro.flag_lifecycle import CUTOVER_FLAGS, EXPERIMENTAL_FLAGS
from maestro.planning.evidence_tools import (
    EvidenceSources,
    read_effective_config,
    read_flag_status,
    search_noun,
)
from maestro.pr_facts import select_live_plans
from maestro.taint import UNTRUSTED_DATA_RULE, mark_untrusted, render_untrusted
from maestro.tree_retrieval import TreeView, find_definition, list_cli_surface
from maestro.vcs import GIT_LOG_SEARCH_TIME_CAP_SECONDS, VCSError
from maestro.workflows.citations import (
    Citation,
    CitationContext,
    CitationKind,
    CitationReport,
    CitationVerdict,
    verify_citations,
)

if TYPE_CHECKING:
    from maestro.evolution_fuel import EvolutionFuel

logger = logging.getLogger(__name__)

#: Clock alias so tests can drive L1's shared search deadline.
_monotonic = time.monotonic

#: L1 runs only when the frame names between one and this many nouns.
LENS_MAX_NOUNS = 6
_CLI_PATH = "maestro/cli.py"
_VERSION_WINDOW = 100
_TREE_LENSES = ("L1", "L4", "L5")


class LensClaim(StrEnum):
    """What one lens finding asserts."""

    ALREADY_SHIPPED = "already_shipped"
    PRIOR_MERGE = "prior_merge"
    CONFIG_READING = "config_reading"
    EXISTING_OWNER = "existing_owner"
    OWNER_MISSING = "owner_missing"
    CUTOVER_PENDING = "cutover_pending"
    LIVE_DUPLICATE = "live_duplicate"


#: The claims a verified finding may abstain a detector gap on.
ABSTAIN_CLAIMS: frozenset[LensClaim] = frozenset({LensClaim.ALREADY_SHIPPED})


@dataclass(frozen=True)
class LensFinding:
    """One lens observation and the citations that ground it."""

    lens: str
    claim: LensClaim
    text: str
    citations: tuple[Citation, ...] = ()


@dataclass(frozen=True)
class EvidenceBrief:
    """Every lens finding in lens order, plus the lenses that were unavailable."""

    findings: tuple[LensFinding, ...] = ()
    unavailable: tuple[str, ...] = ()


class FrameNouns(Protocol):
    """The frame nouns the lenses read; ``ConcernFrame`` satisfies it."""

    @property
    def issue_number(self) -> int: ...
    @property
    def symbols(self) -> tuple[str, ...]: ...
    @property
    def cli_tokens(self) -> tuple[str, ...]: ...
    @property
    def config_keys(self) -> tuple[str, ...]: ...
    @property
    def flags(self) -> tuple[str, ...]: ...
    @property
    def paths(self) -> tuple[str, ...]: ...


class RouteVerdict(StrEnum):
    """B1's decision."""

    PROCEED = "proceed"
    ABSTAIN = "abstain"


@dataclass(frozen=True)
class B1Route:
    """B1's verdict, its verified abstain grounds and the citation report."""

    verdict: RouteVerdict
    grounds: tuple[LensFinding, ...]
    report: CitationReport


@dataclass(frozen=True)
class B1Abstention:
    """A mint that stopped at B1, before any model call."""

    route: B1Route
    brief: EvidenceBrief


# ── The lenses ───────────────────────────────────────────────────────────────


def _definitions(tree: TreeView, symbol: str) -> list[str]:
    """The ``path`` of each definition site of *symbol*."""
    return [
        line.rsplit(":", 1)[0]
        for line in find_definition(tree, symbol).splitlines()
        if not line.startswith(("refused:", "no definition", "[truncated]"))
    ]


SiteMap = dict[str, list[str]]
"""``symbol -> definition sites``, scanned once per mint and shared by L1 and L4."""


def _definition_map(frame: FrameNouns, tree: TreeView) -> SiteMap:
    return {symbol: _definitions(tree, symbol) for symbol in dict.fromkeys(frame.symbols)}


def _cli_subcommands(tree: TreeView) -> set[str]:
    output = list_cli_surface(tree)
    if output.startswith("refused:"):
        return set()
    return {
        line.partition(":")[0].strip()
        for line in output.splitlines()[1:]
    }


def _resolve_nouns(
    frame: FrameNouns, tree: TreeView, sites_by_symbol: SiteMap,
) -> list[tuple[str, str, Citation]] | None:
    """``(noun, path, citation)`` for every noun, or ``None`` when any fails to resolve."""
    resolved: list[tuple[str, str, Citation]] = []
    subcommands: set[str] | None = None
    for noun in dict.fromkeys(frame.symbols):
        sites = sites_by_symbol[noun]
        if not sites:
            return None
        cite = Citation(CitationKind.SYMBOL, target=noun, path=sites[0])
        resolved.append((noun, sites[0], cite))
    for token in dict.fromkeys(frame.cli_tokens):
        if token in frame.symbols:
            continue
        if subcommands is None:
            subcommands = _cli_subcommands(tree)
        if token not in subcommands:
            return None
        cite = Citation(
            CitationKind.READER, target=token, path=_CLI_PATH,
            quote=token, reader="list_cli_surface",
        )
        resolved.append((token, _CLI_PATH, cite))
    return resolved


def _shipped(
    frame: FrameNouns, fuel: EvolutionFuel, sources: EvidenceSources,
    sites_by_symbol: SiteMap,
) -> LensFinding | None:
    nouns = list(dict.fromkeys((*frame.symbols, *frame.cli_tokens)))
    if not 1 <= len(nouns) <= LENS_MAX_NOUNS:
        return None
    resolved = _resolve_nouns(frame, sources.tree, sites_by_symbol)
    if resolved is None:
        return None
    citations: list[Citation] = []
    deadline = _monotonic() + GIT_LOG_SEARCH_TIME_CAP_SECONDS
    for noun, path, cite in resolved:
        remaining = deadline - _monotonic()
        if remaining <= 0:
            return None
        found = search_noun(
            sources.log, sources.tree, noun,
            since=fuel.episode_since, path=path, time_cap_seconds=remaining,
        )
        if isinstance(found, str) or found.outcome != "searched" or not found.hits:
            return None
        citations.append(cite)
        citations.append(Citation(
            CitationKind.COMMIT, target=found.hits[0].sha, path=path, quote=noun,
        ))
    return LensFinding(
        "L1", LensClaim.ALREADY_SHIPPED,
        f"{', '.join(nouns)} resolve in the tree and changed on origin/main "
        "since the gap's current episode opened",
        tuple(citations),
    )


def _stamp(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _prior_merges(
    frame: FrameNouns, fuel: EvolutionFuel, sources: EvidenceSources,
) -> list[LensFinding]:
    opened = _stamp(fuel.episode_since)
    if opened is None or opened.tzinfo is None:  # a zone-less stamp cannot be ordered
        return []
    by_id = {plan.plan_id: plan for plan in sources.plans.get_all_plans()}
    hints: list[LensFinding] = []
    for version in sources.versions.read_version_records(_VERSION_WINDOW):
        merged = _stamp(version.merged_at)
        if merged is None or merged.tzinfo is None or merged <= opened:
            continue
        plan = by_id.get(version.plan_id)
        if plan is None or plan.issue_number != frame.issue_number:
            continue
        hints.append(LensFinding(
            "L1", LensClaim.PRIOR_MERGE,
            f"plan {version.plan_id} merged at {version.merged_at}: {version.plan_title}",
            (Citation(CitationKind.PLAN, target=version.plan_id, quote=version.plan_title),),
        ))
    return hints


def _l1_shipped(
    frame: FrameNouns, fuel: EvolutionFuel, sources: EvidenceSources,
    sites_by_symbol: SiteMap,
) -> list[LensFinding]:
    shipped = _shipped(frame, fuel, sources, sites_by_symbol)
    return [*([shipped] if shipped else []), *_prior_merges(frame, fuel, sources)]


def _l2_config(frame: FrameNouns, sources: EvidenceSources) -> list[LensFinding]:
    return [
        LensFinding("L2", LensClaim.CONFIG_READING, read_effective_config(sources.config, key))
        for key in frame.config_keys
    ]


L4_CITED_SITES = 3
"""Definition sites L4 cites per symbol; the full count stays in the text."""


def _l4_owner(
    frame: FrameNouns, sources: EvidenceSources, sites_by_symbol: SiteMap,
) -> list[LensFinding]:
    findings: list[LensFinding] = []
    for symbol in frame.symbols:
        sites = sites_by_symbol[symbol]
        if not sites:
            findings.append(LensFinding(
                "L4", LensClaim.OWNER_MISSING, f"no definition of {symbol}",
            ))
            continue
        unique = list(dict.fromkeys(sites))
        # Each SYMBOL citation re-scans the tree in verify_citations: cite a few.
        findings.append(LensFinding(
            "L4", LensClaim.EXISTING_OWNER,
            f"{symbol} is defined in {len(unique)} site(s): "
            f"{', '.join(unique[:L4_CITED_SITES])}"
            + (f" [+{len(unique) - L4_CITED_SITES} more]" if len(unique) > L4_CITED_SITES else ""),
            tuple(
                Citation(CitationKind.SYMBOL, target=symbol, path=p)
                for p in unique[:L4_CITED_SITES]
            ),
        ))
    return findings


def _l5_flags(frame: FrameNouns) -> list[LensFinding]:
    tracked = {f.flag for f in EXPERIMENTAL_FLAGS} | {f.flag for f in CUTOVER_FLAGS}
    return [
        LensFinding(
            "L5", LensClaim.CUTOVER_PENDING, read_flag_status(flag),
            (Citation(
                CitationKind.READER, target=flag, quote=flag, reader="grep_source",
                args={"pattern": flag, "path_glob": "maestro/flag_lifecycle.py"},
            ),),
        )
        for flag in frame.flags if flag in tracked
    ]


def _l6_duplicates(frame: FrameNouns, sources: EvidenceSources) -> list[LensFinding]:
    nouns = [
        n.casefold()
        for n in (*frame.symbols, *frame.cli_tokens, *frame.config_keys, *frame.flags, *frame.paths)
    ]
    plans = sources.plans.get_all_plans()
    by_id = {plan.plan_id: plan for plan in plans}
    findings: list[LensFinding] = []
    for live in select_live_plans(plans):
        plan = by_id.get(live.plan_id)
        same_issue = plan is not None and plan.issue_number == frame.issue_number
        title = live.title.casefold()
        if same_issue or any(n in title for n in nouns):
            findings.append(LensFinding(
                "L6", LensClaim.LIVE_DUPLICATE,
                f"live plan {live.plan_id} ({live.status}): {live.title}",
                (Citation(CitationKind.PLAN, target=live.plan_id, quote=live.title),),
            ))
    return findings


def _capped(findings: Sequence[LensFinding]) -> list[LensFinding]:
    return list(findings[:GAP_CONTEXT_CAPS["evidence_brief"].items])


async def run_lenses(
    frame: FrameNouns,
    fuel: EvolutionFuel,
    sources: EvidenceSources,
) -> EvidenceBrief:
    """Run L1, L2 and L4 to L6 in order at $0; each lens's findings are capped."""
    findings: list[LensFinding] = []
    unavailable: list[str] = []
    tree_ok = bool(sources.tree.tracked)
    if not tree_ok:
        unavailable.extend(_TREE_LENSES)
    sites_by_symbol: SiteMap = {}
    if tree_ok:
        # One tree scan per symbol, shared by L1 and L4.
        sites_by_symbol = await asyncio.to_thread(_definition_map, frame, sources.tree)
        try:
            findings += _capped(
                await asyncio.to_thread(_l1_shipped, frame, fuel, sources, sites_by_symbol),
            )
        except VCSError:
            logger.warning(
                "Mint L1 lens unavailable for gap #%d: git history read failed",
                frame.issue_number, exc_info=True,
            )
            unavailable.append("L1")
    findings += _capped(_l2_config(frame, sources))
    if tree_ok:
        findings += _capped(await asyncio.to_thread(_l4_owner, frame, sources, sites_by_symbol))
        findings += _capped(_l5_flags(frame))
    findings += _capped(await asyncio.to_thread(_l6_duplicates, frame, sources))
    return EvidenceBrief(tuple(findings), tuple(unavailable))


# ── B1 ───────────────────────────────────────────────────────────────────────


def _verified_flags(brief: EvidenceBrief, report: CitationReport) -> tuple[bool, ...]:
    flags: list[bool] = []
    index = 0
    for finding in brief.findings:
        checks = report.checks[index:index + len(finding.citations)]
        index += len(finding.citations)
        flags.append(bool(checks) and all(c.verdict is CitationVerdict.VERIFIED for c in checks))
    return tuple(flags)


def route_b1(
    brief: EvidenceBrief, ctx: CitationContext, *, fuel_class: int, invited: bool,
) -> B1Route:
    """Verify every lens citation once; abstain only class-4, uninvited fuel.

    A :class:`~maestro.workflows.citations.CitationVerifierError` propagates.
    """
    citations = [c for f in brief.findings for c in f.citations]
    report = verify_citations(citations, ctx)
    verified = _verified_flags(brief, report)
    grounds = tuple(
        f for f, ok in zip(brief.findings, verified, strict=True)
        if ok and f.claim in ABSTAIN_CLAIMS
    )
    if fuel_class == 4 and not invited and grounds:
        return B1Route(RouteVerdict.ABSTAIN, grounds, report)
    return B1Route(RouteVerdict.PROCEED, (), report)


def finding_verified(route: B1Route, brief: EvidenceBrief) -> tuple[bool, ...]:
    """Per finding of *brief*: every citation verified (a citation-less one is not)."""
    return _verified_flags(brief, route.report)


def render_evidence_brief(brief: EvidenceBrief, route: B1Route, *, issue_number: int) -> str:
    """The capped, fenced ``Evidence brief:`` block the author prompt carries."""
    cap = GAP_CONTEXT_CAPS["evidence_brief"]
    verified = finding_verified(route, brief)
    lines = [
        f"{f.lens} {f.claim} [{'verified' if ok else 'unverified'}]: "
        f"{_cap_text(f.text, cap.chars)}"
        for f, ok in zip(brief.findings, verified, strict=True)
    ]
    if len(lines) > cap.items:
        lines = [*lines[:cap.items], f"[+{len(lines) - cap.items} more]"]
    body = "\n".join(lines) if lines else "(none)"
    fenced = render_untrusted(mark_untrusted("gap_issue", f"issue:{issue_number}", body))
    return f"Evidence brief:\n{fenced}\n{UNTRUSTED_DATA_RULE}"


def describe_grounds(route: B1Route) -> str:
    """One line per abstain ground: its claim and citation targets."""
    return "\n".join(
        f"{g.claim}: {', '.join(c.target for c in g.citations)}" for g in route.grounds
    )
