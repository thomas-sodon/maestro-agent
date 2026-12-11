"""Bounded $0 evidence readers and the read-only ``evidence`` server (proposal 163).

The mint workflow's M2 lenses (:mod:`maestro.planning.lenses`) read the same
facts a planner would: a noun's pickaxe history on ``origin/main``, the merged
version archive, an effective config value, the live plans and a tracked
flag's lifecycle stage. Each reader is pure over injected sources, bounded,
and returns text; a ``refused:`` text is never evidence.

:func:`build_bounded_evidence_tool_set` serves the same readers as the
in-process ``evidence`` server, modelled on
:func:`maestro.tree_retrieval.build_bounded_tree_tool_set`: one shared call
budget per build, a per-result character cap and a receipt. The workflow
engine admits it as read-only; no caller attaches it yet. Passing
``plan_ledger=`` (a :func:`maestro.planning.plan_ledger_search.make_plan_ledger_loader`)
adds the optional ``search_plan_ledger`` tool over every plan status plus the
version archive, each hit fenced as ``plan_ledger``.

No subprocess, SDK or write API: git is reached only through the injected
:class:`LogSearcher` (``VCSClient`` satisfies it structurally).
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from maestro.flag_lifecycle import (
    CUTOVER_FLAGS,
    EXPERIMENTAL_FLAGS,
    _toml_location_by_field,
    cutover_lifecycle,
)
from maestro.planning.plan_ledger_search import (
    PLAN_LEDGER_MAX_HITS,
    SEARCH_PLAN_LEDGER_TOOL,
    PlanLedgerEntry,
    find_plan_ledger_hits,
    refuse_plan_ledger_query,
    render_plan_ledger_search,
)
from maestro.pr_facts import select_live_plans
from maestro.tree_retrieval import (
    GREP_MAX_PATTERN_CHARS,
    TREE_TOOL_RESULT_CHAR_CAP,
    TreeView,
    resolve_tool_path,
)
from maestro.vcs import GIT_LOG_SEARCH_TIME_CAP_SECONDS, GitLogSearch, NounSearch, VCSError
from maestro.workflows.citations import CommitReader

if TYPE_CHECKING:
    from maestro.config import Config
    from maestro.inproc_mcp import Handler
    from maestro.memory import EvolutionPlan, VersionRecord
    from maestro.providers.base import ToolRegistry

EVIDENCE_SERVER_NAME = "evidence"
READ_ONLY_EVIDENCE_TOOLS: frozenset[str] = frozenset({
    "git_log_search", "search_versions", "read_effective_config",
    "list_live_plans", "read_flag_status", SEARCH_PLAN_LEDGER_TOOL,
})
#: Calls one build of the server serves before answering "budget exhausted".
MAX_EVIDENCE_TOOL_CALLS = 12
#: Per-result character cap, shared with the ``tree`` server.
EVIDENCE_TOOL_RESULT_CHAR_CAP = TREE_TOOL_RESULT_CHAR_CAP
#: Cap on the rows any one reader renders.
EVIDENCE_MAX_HITS = 20
EVIDENCE_SESSION_MAX_TURNS = 2 * MAX_EVIDENCE_TOOL_CALLS + 2
#: The ref every history search reads.
EVIDENCE_REV = "origin/main"

_VERSION_WINDOW = 100
_SINCE_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?",
    re.ASCII,
)
_SECRET_FIELD_RE = re.compile(r"(^|_)(token|password|secret|chat_id)$")
_SECTION_KEY_RE = re.compile(r"\[([a-z_][a-z0-9_.]*)\] ([a-z_][a-z0-9_]*)")


class LogSearcher(Protocol):
    """The ``VCSClient`` pickaxe search."""

    def git_log_search(
        self,
        nouns: Sequence[str],
        *,
        since: str | None = ...,
        paths: Sequence[str] = ...,
        rev: str = ...,
        max_count: int = ...,
        time_cap_seconds: float = ...,
    ) -> GitLogSearch: ...


class EvidencePlans(Protocol):
    """Plan reads; ``maestro.memory.Memory`` satisfies it structurally."""

    def get_all_plans(self) -> list[EvolutionPlan]: ...

    def get_plan(self, plan_id: str) -> EvolutionPlan | None: ...


class VersionSource(Protocol):
    """Version-archive reads; ``maestro.memory.Memory`` satisfies it structurally."""

    def read_version_records(self, n: int = ...) -> list[VersionRecord]: ...


@dataclass(frozen=True)
class EvidenceSources:
    """Every source the evidence readers and lenses read."""

    tree: TreeView
    log: LogSearcher
    commits: CommitReader
    plans: EvidencePlans
    versions: VersionSource
    config: Config


def _capped_rows(rows: Sequence[str]) -> list[str]:
    kept = list(rows[:EVIDENCE_MAX_HITS])
    if len(rows) > EVIDENCE_MAX_HITS:
        kept.append(f"[+{len(rows) - EVIDENCE_MAX_HITS} more]")
    return kept


def search_noun(
    log: LogSearcher,
    tree: TreeView,
    noun: str,
    *,
    since: str | None = None,
    path: str | None = None,
    time_cap_seconds: float = GIT_LOG_SEARCH_TIME_CAP_SECONDS,
) -> NounSearch | str:
    """Search *noun*'s history on :data:`EVIDENCE_REV`; a ``refused:`` text when invalid.

    A refusal makes no VCS call. A :class:`VCSError` propagates.
    """
    if not noun.strip():
        return "refused: empty noun"
    if len(noun) > GREP_MAX_PATTERN_CHARS:
        return f"refused: noun longer than {GREP_MAX_PATTERN_CHARS} characters"
    if path is not None and resolve_tool_path(tree, path) is None:
        return f"refused: {path!r} is not a readable tracked source file"
    if since is not None and not _SINCE_RE.fullmatch(since):
        return "refused: since must be an ISO date"
    result = log.git_log_search(
        (noun,), since=since, paths=(path,) if path else (), rev=EVIDENCE_REV,
        time_cap_seconds=time_cap_seconds,
    )
    return result.searches[0]


def git_log_search(
    sources: EvidenceSources, noun: str, since: str | None = None, path: str | None = None,
) -> str:
    """Render :func:`search_noun` as ``sha committed_at subject`` rows."""
    found = search_noun(sources.log, sources.tree, noun, since=since, path=path)
    if isinstance(found, str):
        return found
    if found.outcome != "searched":
        return f"{found.outcome}: {noun}"
    if not found.hits:
        return "no matches"
    return "\n".join(_capped_rows([f"{h.sha} {h.committed_at} {h.subject}" for h in found.hits]))


def search_versions(sources: EvidenceSources, query: str) -> str:
    """Merged versions whose plan title contains *query* (case-insensitive)."""
    if not query.strip():
        return "refused: empty query"
    needle = query.casefold()
    rows = [
        f"{v.plan_id} {v.merged_at} {v.plan_title}"
        for v in sources.versions.read_version_records(_VERSION_WINDOW)
        if needle in v.plan_title.casefold()
    ]
    return "\n".join(_capped_rows(rows)) if rows else "no matches"


def list_live_plans(sources: EvidenceSources) -> str:
    """Every live plan as ``plan_id status title``."""
    live = select_live_plans(sources.plans.get_all_plans())
    rows = [f"{p.plan_id} {p.status} {p.title}" for p in live]
    return "\n".join(_capped_rows(rows)) if rows else "no live plans"


def _field_of(key: str) -> str:
    """Resolve a ``[section] key`` form to its Config field; a bare name passes through."""
    match = _SECTION_KEY_RE.fullmatch(key.strip())
    if match is None:
        return key.strip()
    location = (match.group(1), match.group(2))
    for name, loc in _toml_location_by_field().items():
        if loc == location:
            return name
    return ""


def read_flag_status(name: str) -> str:
    """The lifecycle stage of a tracked flag, from the flag registry only."""
    flag = _field_of(name)
    for exp in EXPERIMENTAL_FLAGS:
        if exp.flag == flag:
            return f"{flag}: stage=experimental proposal=- review_by={exp.review_by}"
    for cut in CUTOVER_FLAGS:
        if cut.flag == flag:
            proposal = "-" if cut.proposal is None else str(cut.proposal)
            lifecycle = cutover_lifecycle(cut)
            return (
                f"{flag}: stage={lifecycle} proposal={proposal} "
                f"review_by={cut.review_by or '-'}"
            )
    return "refused: not a tracked flag"


def read_effective_config(config: Config, key: str) -> str:
    """One scalar ``maestro.toml`` setting's effective value; secrets refused."""
    name = _field_of(key)
    if not name:
        return "refused: unknown config key"
    if _SECRET_FIELD_RE.search(name):
        return "refused: secret-shaped field"
    if name not in {f.name for f in dataclasses.fields(config)}:
        return "refused: unknown config key"
    if name not in _toml_location_by_field():
        return "refused: not a maestro.toml setting"
    value = getattr(config, name)
    if not isinstance(value, (bool, int, float, str)):
        return "refused: non-scalar value"
    return f"{name} = {value!r}"


# ── The ``evidence`` server ──────────────────────────────────────────────────


@dataclass
class EvidenceReadReceipt:
    """Ordered ``(tool, target, admitted)`` record of the evidence reads served."""

    entries: list[tuple[str, str, bool]] = field(default_factory=list)


class _BadArgument(Exception):
    """A tool argument of the wrong type; rendered as a ``refused:`` text."""


def _str_arg(args: dict[str, Any], key: str) -> str:
    value: object = args.get(key, "")
    if not isinstance(value, str):
        raise _BadArgument(key)
    return value


def _opt_str_arg(args: dict[str, Any], key: str) -> str | None:
    value: object = args.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise _BadArgument(key)
    return value


def _cap_result(text: str) -> str:
    if len(text) <= EVIDENCE_TOOL_RESULT_CHAR_CAP:
        return text
    extra = len(text) - EVIDENCE_TOOL_RESULT_CHAR_CAP
    marker = f"\n[truncated — {extra} more chars]"
    return text[: EVIDENCE_TOOL_RESULT_CHAR_CAP - len(marker)] + marker


_EvidenceCall = Callable[[dict[str, Any]], tuple[str, str]]
_STR = {"type": "string"}


def _evidence_tool_specs(
    sources: EvidenceSources,
    plan_ledger: Callable[[], Sequence[PlanLedgerEntry]] | None = None,
) -> list[tuple[str, str, dict[str, Any], _EvidenceCall]]:
    def _log(args: dict[str, Any]) -> tuple[str, str]:
        noun = _str_arg(args, "noun")
        since = _opt_str_arg(args, "since")
        path = _opt_str_arg(args, "path")
        return noun, git_log_search(sources, noun, since, path)

    def _versions(args: dict[str, Any]) -> tuple[str, str]:
        query = _str_arg(args, "query")
        return query, search_versions(sources, query)

    def _config(args: dict[str, Any]) -> tuple[str, str]:
        key = _str_arg(args, "key")
        return key, read_effective_config(sources.config, key)

    def _live(_args: dict[str, Any]) -> tuple[str, str]:
        return "live_plans", list_live_plans(sources)

    def _flag(args: dict[str, Any]) -> tuple[str, str]:
        name = _str_arg(args, "name")
        return name, read_flag_status(name)

    def _schema(**props: dict[str, str]) -> dict[str, Any]:
        return {"type": "object", "properties": props, "required": list(props)[:1]}

    def _ledger(args: dict[str, Any]) -> tuple[str, str]:
        assert plan_ledger is not None
        query = _str_arg(args, "query")
        status = _opt_str_arg(args, "status") or None
        refusal = refuse_plan_ledger_query(query, status)
        if refusal is not None:
            return query, refusal
        found = find_plan_ledger_hits(plan_ledger(), query, status=status)
        return query, render_plan_ledger_search(found)

    specs: list[tuple[str, str, dict[str, Any], _EvidenceCall]] = [
        ("git_log_search", "Commits on origin/main whose diff added or removed a "
         "noun (optional ISO since, optional tracked path).",
         _schema(noun=_STR, since=_STR, path=_STR), _log),
        ("search_versions", "Merged versions whose plan title contains a query.",
         _schema(query=_STR), _versions),
        ("read_effective_config", "The effective value of one scalar maestro.toml "
         "setting (field name or '[section] key'); secrets refused.",
         _schema(key=_STR), _config),
        ("list_live_plans", "Every live plan: id, status, title.",
         {"type": "object", "properties": {}}, _live),
        ("read_flag_status", "A tracked flag's lifecycle stage and review date.",
         _schema(name=_STR), _flag),
    ]
    if plan_ledger is not None:
        specs.append((
            SEARCH_PLAN_LEDGER_TOOL,
            "Search every plan in any status (live, rejected, obsolete, failed, "
            "sliced, merged) plus the merged version archive by plan id, lineage "
            "key / file path, or content words; optional status filter. Each hit's "
            f"ledger text is fenced UNTRUSTED; at most {PLAN_LEDGER_MAX_HITS} hits.",
            {"type": "object", "properties": {"query": _STR, "status": _STR},
             "required": ["query"]},
            _ledger,
        ))
    return specs


def build_bounded_evidence_tool_set(
    sources: EvidenceSources,
    *,
    plan_ledger: Callable[[], Sequence[PlanLedgerEntry]] | None = None,
) -> tuple[ToolRegistry, EvidenceReadReceipt]:
    """Return the bounded read-only ``evidence`` server plus its receipt.

    Every tool shares one call counter per build; past
    :data:`MAX_EVIDENCE_TOOL_CALLS` a call returns an ``is_error`` result without
    reading. A wrongly-typed argument is a ``refused:`` text that still spends a
    slot; a git failure is an ``is_error`` text. ``search_plan_ledger`` is served
    only when *plan_ledger* is passed; a refused query never invokes the loader.
    """
    from maestro.inproc_mcp import InprocTool

    receipt = EvidenceReadReceipt()
    calls_made = [0]

    def _wrap(name: str, call: _EvidenceCall) -> Handler:
        async def _handler(tool_input: Any) -> dict[str, Any]:
            if calls_made[0] >= MAX_EVIDENCE_TOOL_CALLS:
                return {
                    "type": "text",
                    "text": "<evidence read budget exhausted; finish your answer now>",
                    "is_error": True,
                }
            calls_made[0] += 1
            args = tool_input if isinstance(tool_input, dict) else {}
            try:
                target, text = await asyncio.to_thread(call, args)
            except _BadArgument as exc:
                return {"type": "text", "text": f"refused: bad argument {exc.args[0]!r}"}
            except VCSError as exc:
                return {"type": "text", "text": _cap_result(f"git error: {exc}"), "is_error": True}
            receipt.entries.append((name, target, not text.startswith("refused:")))
            return {"type": "text", "text": _cap_result(text)}

        return _handler

    tools = [
        InprocTool(name=name, description=desc, input_schema=schema, handler=_wrap(name, call))
        for name, desc, schema, call in _evidence_tool_specs(sources, plan_ledger)
    ]
    return {EVIDENCE_SERVER_NAME: tools}, receipt
