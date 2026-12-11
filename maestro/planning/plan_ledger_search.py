"""The ``search_plan_ledger`` evidence tool: every plan status plus the version archive (proposal 164).

A bounded, fenced, pure search over a caller-supplied corpus built from
``Memory.get_all_plans()`` and ``Memory.read_version_records``. Plan text is
model- and operator-authored ledger data that can carry a forged instruction,
so every hit's ledger text renders inside its own UNTRUSTED fence under the
``plan_ledger`` taint kind; only a validated header and the truncation footer
sit outside a fence. The output is capped by dropping whole hits, never by
cutting text, so no fence is ever split.

Pure: no file, subprocess, SDK or host I/O. The loader reads its source lazily
and once.
"""

from __future__ import annotations

import dataclasses
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, get_args

from maestro.taint import is_untrusted_ref, mark_untrusted, render_untrusted
from maestro.types import PlanStatus

if TYPE_CHECKING:
    from maestro.memory import EvolutionPlan, VersionRecord

SEARCH_PLAN_LEDGER_TOOL = "search_plan_ledger"
PLAN_LEDGER_SOURCE = "plan_ledger"
PLAN_LEDGER_QUERY_MAX_CHARS = 200
PLAN_LEDGER_MAX_HITS = 8
PLAN_LEDGER_REASON_CHARS = 2000
PLAN_LEDGER_RATIONALE_CHARS = 300
PLAN_LEDGER_TITLE_CHARS = 160
PLAN_LEDGER_MAX_FILES = 6
PLAN_LEDGER_RESULT_CHAR_CAP = 6000
PLAN_LEDGER_MAX_CORPUS = 5000
PLAN_LEDGER_MAX_VERSIONS = 500

#: Per rendered file path; bounds one hit at about 4 KB.
_FILE_CHARS = 200
_PLAN_ID_RE = re.compile(r"[0-9a-f]{12}")
#: ``plan_lineage.keys_of_plan`` emits ``issue:<n>`` for a gap issue, so no
#: gap-label prefix is needed (and only ``evolution_fuel`` may spell one).
_KEY_PREFIXES = ("flag:", "proposal:", "issue:", "create:", "sym:")
#: Mirrors ``tree_retrieval``'s private rejection tokenizer.
_TOKEN_RE = re.compile(r"[a-z]+")
_CREATED_RE = re.compile(r"[0-9T:.+Z-]{1,40}")
_SHA_RE = re.compile(r"[0-9a-f]{7,40}")
_FOOTER_RESERVE = 80


@dataclass(frozen=True)
class PlanLedgerEntry:
    """One searchable ledger row: a plan, or an orphan merged version."""

    plan_id: str
    title: str
    status: str
    created_at: str
    reason: str
    rationale: str
    files: tuple[str, ...]
    issue_number: int | None
    keys: frozenset[str]
    merged_sha: str | None = None
    merged_at: str | None = None


@dataclass(frozen=True)
class PlanLedgerSearch:
    """A search result: the kept hits, the total matched, or a refusal."""

    hits: tuple[PlanLedgerEntry, ...]
    matched_total: int
    refusal: str | None


class PlanLedgerSource(Protocol):
    """Plan and version reads; ``maestro.memory.Memory`` satisfies it structurally."""

    def get_all_plans(self) -> list[EvolutionPlan]: ...

    def read_version_records(self, n: int = ...) -> list[VersionRecord]: ...


def _reason_of(plan: EvolutionPlan) -> str:
    if plan.status == "rejected":
        return plan.rejection_reason or ""
    if plan.status == "obsolete":
        return plan.obsolete_reason or ""
    if plan.status == "failed":
        return plan.last_failure_reason or ""
    return ""


def build_plan_ledger_corpus(
    plans: Iterable[EvolutionPlan],
    versions: Iterable[VersionRecord],
    *,
    keys_of: Callable[[EvolutionPlan], frozenset[str]],
) -> tuple[PlanLedgerEntry, ...]:
    """One entry per plan, merged versions folded in; newest first, capped."""
    by_id: dict[str, PlanLedgerEntry] = {}
    for plan in plans:
        by_id[plan.plan_id] = PlanLedgerEntry(
            plan_id=plan.plan_id, title=plan.title, status=plan.status,
            created_at=plan.created_at, reason=_reason_of(plan),
            rationale=plan.rationale, files=tuple(plan.files_affected),
            issue_number=plan.issue_number, keys=keys_of(plan),
        )
    newest: dict[str, VersionRecord] = {}
    for version in versions:
        held = newest.get(version.plan_id)
        if held is None or version.merged_at > held.merged_at:
            newest[version.plan_id] = version
    entries = dict(by_id)
    for plan_id, version in newest.items():
        if plan_id in by_id:
            entries[plan_id] = dataclasses.replace(
                by_id[plan_id], merged_sha=version.commit_sha, merged_at=version.merged_at,
            )
        else:
            entries[plan_id] = PlanLedgerEntry(
                plan_id=plan_id, title=version.plan_title, status="merged",
                created_at=version.merged_at, reason="", rationale="", files=(),
                issue_number=None, keys=frozenset(),
                merged_sha=version.commit_sha, merged_at=version.merged_at,
            )
    ordered = sorted(entries.values(), key=lambda e: e.plan_id)
    ordered.sort(key=lambda e: e.created_at, reverse=True)
    return tuple(ordered[:PLAN_LEDGER_MAX_CORPUS])


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN_RE.findall(text.lower()) if len(t) > 2}


def _is_key_query(query: str) -> bool:
    # Lineage keys and file paths never hold whitespace, so a multi-word query
    # is always a content-word search even when one of its words carries a '/'.
    if any(c.isspace() for c in query):
        return False
    return "/" in query or "::" in query or query.startswith(_KEY_PREFIXES)


def refuse_plan_ledger_query(query: object, status: object) -> str | None:
    """A ``refused:`` text for an invalid query or status; ``None`` when valid."""
    if not isinstance(query, str):
        return "refused: query must be a string"
    stripped = query.strip()
    if not stripped:
        return "refused: empty query"
    if len(query) > PLAN_LEDGER_QUERY_MAX_CHARS:
        return f"refused: query longer than {PLAN_LEDGER_QUERY_MAX_CHARS} characters"
    if status is not None and status not in get_args(PlanStatus):
        return "refused: unknown plan status"
    if (
        not _PLAN_ID_RE.fullmatch(stripped)
        and not _is_key_query(stripped)
        and not _tokens(stripped)
    ):
        return "refused: query has no content words"
    return None


def _content_scored(
    entries: Iterable[PlanLedgerEntry], words: set[str],
) -> list[tuple[PlanLedgerEntry, bool, int]]:
    scored: list[tuple[PlanLedgerEntry, bool, int]] = []
    for entry in entries:
        haystack = _tokens(
            " ".join((entry.title, entry.rationale, entry.reason, " ".join(entry.files))),
        )
        shared = len(words & haystack)
        if shared > 0:
            scored.append((entry, False, shared))
    return scored


def find_plan_ledger_hits(
    corpus: Iterable[PlanLedgerEntry], query: object, *, status: str | None = None,
) -> PlanLedgerSearch:
    """Match *query* by plan id, lineage key / file, or shared content words."""
    refusal = refuse_plan_ledger_query(query, status)
    if refusal is not None:
        return PlanLedgerSearch(hits=(), matched_total=0, refusal=refusal)
    assert isinstance(query, str)
    needle = query.strip()
    entries = [e for e in corpus if status is None or e.status == status]
    scored: list[tuple[PlanLedgerEntry, bool, int]] = []
    if _PLAN_ID_RE.fullmatch(needle):
        scored = [(e, True, 0) for e in entries if e.plan_id == needle]
    elif _is_key_query(needle):
        scored = [(e, True, 0) for e in entries if needle in e.keys or needle in e.files]
        # A bare slash/'::' token that is no lineage key may be prose
        # ('approve/reject'); with no exact hit, fall back to content words.
        if not scored and not needle.startswith(_KEY_PREFIXES):
            scored = _content_scored(entries, _tokens(needle))
    else:
        scored = _content_scored(entries, _tokens(needle))
    scored.sort(key=lambda s: s[0].plan_id)
    scored.sort(key=lambda s: s[0].created_at, reverse=True)
    scored.sort(key=lambda s: (not s[1], -s[2]))
    hits = tuple(s[0] for s in scored[:PLAN_LEDGER_MAX_HITS])
    return PlanLedgerSearch(hits=hits, matched_total=len(scored), refusal=None)


def _render_hit(entry: PlanLedgerEntry) -> str:
    valid_id = is_untrusted_ref(entry.plan_id)
    ref = entry.plan_id if valid_id else PLAN_LEDGER_SOURCE
    created = entry.created_at if _CREATED_RE.fullmatch(entry.created_at) else "-"
    sha = entry.merged_sha if entry.merged_sha and _SHA_RE.fullmatch(entry.merged_sha) else "-"
    header = f"plan {ref} created {created} merged {sha}"
    lines = [] if valid_id else [f"plan_id: {entry.plan_id[:PLAN_LEDGER_TITLE_CHARS]}"]
    files = ", ".join(f[:_FILE_CHARS] for f in entry.files[:PLAN_LEDGER_MAX_FILES])
    lines += [
        f"title: {entry.title[:PLAN_LEDGER_TITLE_CHARS]}",
        f"status: {entry.status[:PLAN_LEDGER_TITLE_CHARS]}",
        f"reason: {entry.reason[:PLAN_LEDGER_REASON_CHARS]}",
        f"files: {files}",
        f"rationale: {entry.rationale[:PLAN_LEDGER_RATIONALE_CHARS]}",
    ]
    fence = render_untrusted(mark_untrusted(PLAN_LEDGER_SOURCE, ref, "\n".join(lines)))
    return f"{header}\n{fence}"


def render_plan_ledger_search(result: PlanLedgerSearch) -> str:
    """Render hits as header + fence each, whole hits kept within the result cap."""
    if result.refusal is not None:
        return result.refusal
    if not result.hits:
        return "no matching plans"
    blocks: list[str] = []
    length = 0
    for entry in result.hits:
        block = _render_hit(entry)
        added = len(block) + (2 if blocks else 0)
        if length + added + _FOOTER_RESERVE > PLAN_LEDGER_RESULT_CHAR_CAP:
            break
        blocks.append(block)
        length += added
    out = "\n\n".join(blocks)
    rest = result.matched_total - len(blocks)
    if rest > 0:
        out += f"\n\n[truncated] {rest} more matching plans; narrow the query"
    return out


def make_plan_ledger_loader(
    source: PlanLedgerSource,
) -> Callable[[], tuple[PlanLedgerEntry, ...]]:
    """A lazy loader: the first call reads *source* once; later calls reuse it.

    The corpus is never refreshed for the loader's lifetime, so build one
    loader per evidence-server build, never once at agent scope.
    """
    cache: list[tuple[PlanLedgerEntry, ...]] = []
    # Tool calls run through ``asyncio.to_thread``; the lock keeps the read
    # to exactly once when two calls race on an empty cache.
    lock = threading.Lock()

    def _load() -> tuple[PlanLedgerEntry, ...]:
        with lock:
            if not cache:
                from maestro.planning.plan_lineage import keys_of_plan

                cache.append(build_plan_ledger_corpus(
                    source.get_all_plans(),
                    source.read_version_records(PLAN_LEDGER_MAX_VERSIONS),
                    keys_of=keys_of_plan,
                ))
            return cache[0]

    return _load
