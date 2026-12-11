"""Citation verifier for workflow-node output (proposal 161).

Every citation a node returns is re-checked against the tree, the plan store or
git before anything downstream acts on it. A citation that cannot be confirmed
is ``UNVERIFIED`` and still KEEPs (the claim is not refuted, only unproven); an
infrastructure failure is ``VERIFIER_ERROR`` and :func:`verify_citations`
fails loud on it with :class:`CitationVerifierError`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

from maestro.tree_retrieval import (
    TreeView,
    find_definition,
    grep_source,
    list_cli_surface,
    read_source,
)
from maestro.vcs import VCSError

logger = logging.getLogger(__name__)


class CitationKind(StrEnum):
    """What a citation points at."""

    SYMBOL = "symbol"
    PLAN = "plan"
    COMMIT = "commit"
    READER = "reader"


class CitationVerdict(StrEnum):
    """The verifier's reading of one citation."""

    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    VERIFIER_ERROR = "verifier_error"


@dataclass(frozen=True)
class Citation:
    """One claim a node made about the world."""

    kind: CitationKind
    target: str
    path: str | None = None
    quote: str | None = None
    reader: str | None = None
    args: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CitationCheck:
    """One citation and its verdict."""

    citation: Citation
    verdict: CitationVerdict
    detail: str


@dataclass(frozen=True)
class CitationReport:
    """Every check of one :func:`verify_citations` call, in citation order."""

    checks: tuple[CitationCheck, ...]

    @staticmethod
    def keeps(check: CitationCheck) -> bool:
        """``True`` for a verified or merely unverified citation."""
        return check.verdict in (CitationVerdict.VERIFIED, CitationVerdict.UNVERIFIED)

    @property
    def errors(self) -> tuple[CitationCheck, ...]:
        return tuple(
            c for c in self.checks if c.verdict is CitationVerdict.VERIFIER_ERROR
        )


class CitationVerifierError(Exception):
    """Raised when any citation hit a verifier infrastructure failure."""

    def __init__(self, report: CitationReport) -> None:
        super().__init__(
            f"{len(report.errors)} citation(s) could not be verified: "
            + "; ".join(c.detail for c in report.errors)
        )
        self.report = report


class PlanText(Protocol):
    """The plan fields a quote is matched against."""

    title: str
    rationale: str
    expected_impact: str
    proposed_changes: list[str]


class PlanLookup(Protocol):
    """Plan lookup by id; ``maestro.memory.Memory`` satisfies it structurally."""

    def get_plan(self, plan_id: str) -> PlanText | None: ...


class CommitReader(Protocol):
    """The ``VCSClient`` reads the verifier needs."""

    def commit_exists(self, sha: str) -> bool: ...

    def show_path(self, sha: str, path: str) -> str | None: ...


@dataclass(frozen=True)
class CitationContext:
    """Where citations are checked."""

    tree: TreeView
    plans: PlanLookup
    commits: CommitReader


#: The closed allowlist of readers a READER citation may re-run. The
#: corpus-injected tools (rejection search, reality inventory) are excluded.
_READERS: dict[str, Callable[..., str]] = {
    "read_source": read_source,
    "grep_source": grep_source,
    "find_definition": find_definition,
    "list_cli_surface": list_cli_surface,
}

#: Each allowlisted reader's accepted keyword arguments and their exact types.
#: The args come from node (model) output, so they are checked before the call:
#: a wrong type (``symbol=5``) would otherwise escape as an unclassified error.
_READER_ARG_TYPES: dict[str, dict[str, type]] = {
    "read_source": {"path": str, "offset": int, "limit": int},
    "grep_source": {"pattern": str, "path_glob": str, "regex": bool},
    "find_definition": {"symbol": str},
    "list_cli_surface": {},
}

#: Reader output that reports a refusal or an empty result, never evidence.
_NON_EVIDENCE_PREFIXES = ("refused:", "no matches", "no definition", "[no lines]")


def _read_source_content(output: str) -> str:
    """Return only the content column of a ``read_source`` rendering.

    The ``<n>\\t`` line-number prefix and the trailing ``[truncated]`` line
    are scaffolding the reader writes, never evidence a quote may match.
    """
    content: list[str] = []
    for line in output.splitlines():
        number, tab, rest = line.partition("\t")
        if tab and number.isdigit():
            content.append(rest)
    return "\n".join(content)


_GREP_HIT = re.compile(r"^.*?:\d+: (.*)$")
_CLIPPED_SUFFIX = " [clipped]"


def _grep_source_content(output: str) -> str:
    """Return only the hit text of a ``grep_source`` rendering.

    The ``path:line: `` prefix, the ``[truncated]`` budget lines and the
    `` [clipped]`` suffix are scaffolding the reader writes, never evidence.
    """
    content: list[str] = []
    for line in output.splitlines():
        if line.startswith("[truncated]"):
            continue
        match = _GREP_HIT.match(line)
        if match is None:
            continue
        text = match.group(1)
        content.append(text.removesuffix(_CLIPPED_SUFFIX))
    return "\n".join(content)


def _find_definition_content(output: str) -> str:
    """Return only the ``path:line`` hits of a ``find_definition`` rendering.

    The ``[truncated]`` budget line is scaffolding the reader writes.
    """
    return "\n".join(
        line for line in output.splitlines() if not line.startswith("[truncated]")
    )


_CLI_GLOBAL_LABEL = "global flags:"


def _cli_surface_content(output: str) -> str:
    """Return only the subcommand and flag tokens of a ``list_cli_surface`` rendering.

    The ``global flags:`` label, each ``<name>:`` separator and the ``-``
    empty-set placeholder are scaffolding the reader writes, never evidence.
    """
    content: list[str] = []
    for line in output.splitlines():
        if line.startswith(_CLI_GLOBAL_LABEL):
            tokens = line.removeprefix(_CLI_GLOBAL_LABEL).split()
        else:
            name, _sep, flags = line.partition(":")
            tokens = [name.strip(), *flags.split()]
        content.append(" ".join(t for t in tokens if t and t != "-"))
    return "\n".join(line for line in content if line)


_CONTENT_EXTRACTORS: dict[str, Callable[[str], str]] = {
    "read_source": _read_source_content,
    "grep_source": _grep_source_content,
    "find_definition": _find_definition_content,
    "list_cli_surface": _cli_surface_content,
}


def _bad_reader_args(name: str, args: dict[str, Any]) -> str | None:
    accepted = _READER_ARG_TYPES[name]
    for key, value in args.items():
        expected = accepted.get(key)
        if expected is None:
            return f"unexpected argument {key!r}"
        if type(value) is not expected:
            return f"argument {key!r} must be {expected.__name__}"
    return None


def _check(citation: Citation, verdict: CitationVerdict, detail: str) -> CitationCheck:
    return CitationCheck(citation, verdict, detail)


def _symbol(c: Citation, ctx: CitationContext) -> CitationCheck:
    hits = find_definition(ctx.tree, c.target)
    lines = [
        line for line in hits.splitlines()
        if not line.startswith(("refused:", "no definition"))
    ]
    if c.path is not None:
        lines = [line for line in lines if line.startswith(f"{c.path}:")]
    if lines:
        return _check(c, CitationVerdict.VERIFIED, lines[0])
    return _check(c, CitationVerdict.UNVERIFIED, f"no definition of {c.target!r}")


def _plan(c: Citation, ctx: CitationContext) -> CitationCheck:
    try:
        plan = ctx.plans.get_plan(c.target)
    except (OSError, ValueError) as exc:
        return _check(c, CitationVerdict.VERIFIER_ERROR, f"plan store: {exc!r}")
    if plan is None:
        return _check(c, CitationVerdict.UNVERIFIED, f"no plan {c.target!r}")
    if c.quote == "":
        return _check(c, CitationVerdict.UNVERIFIED, "empty quote")
    if c.quote is not None:
        body = "\n".join(
            [plan.title, plan.rationale, plan.expected_impact, *plan.proposed_changes],
        )
        if c.quote not in body:
            return _check(c, CitationVerdict.UNVERIFIED, "quote not in plan")
    return _check(c, CitationVerdict.VERIFIED, f"plan {c.target}")


def _commit(c: Citation, ctx: CitationContext) -> CitationCheck:
    if c.quote == "":
        return _check(c, CitationVerdict.UNVERIFIED, "empty quote")
    try:
        if not ctx.commits.commit_exists(c.target):
            return _check(c, CitationVerdict.UNVERIFIED, f"no commit {c.target!r}")
        if c.path is None:
            # Nothing to match a quote against: never stamp it confirmed.
            if c.quote is not None:
                return _check(c, CitationVerdict.UNVERIFIED, "quote without path")
        else:
            content = ctx.commits.show_path(c.target, c.path)
            if content is None:
                return _check(c, CitationVerdict.UNVERIFIED, "path not at commit")
            if c.quote is not None and c.quote not in content:
                return _check(c, CitationVerdict.UNVERIFIED, "quote not at commit")
    except VCSError as exc:
        return _check(c, CitationVerdict.VERIFIER_ERROR, f"git: {exc}")
    return _check(c, CitationVerdict.VERIFIED, f"commit {c.target}")


def _reader(c: Citation, ctx: CitationContext) -> CitationCheck:
    reader = _READERS.get(c.reader or "")
    if reader is None:
        return _check(c, CitationVerdict.UNVERIFIED, f"reader {c.reader!r} not allowed")
    bad = _bad_reader_args(c.reader or "", dict(c.args))
    if bad is not None:
        return _check(c, CitationVerdict.UNVERIFIED, f"bad reader args: {bad}")
    try:
        output = reader(ctx.tree, **c.args)
    except TypeError as exc:
        # A missing required argument.
        return _check(c, CitationVerdict.UNVERIFIED, f"bad reader args: {exc}")
    if output.startswith(_NON_EVIDENCE_PREFIXES):
        return _check(c, CitationVerdict.UNVERIFIED, f"{c.reader} returned no evidence")
    output = _CONTENT_EXTRACTORS[c.reader or ""](output)
    if c.quote and c.quote in output:
        return _check(c, CitationVerdict.VERIFIED, f"{c.reader} re-run matched")
    return _check(c, CitationVerdict.UNVERIFIED, f"{c.reader} re-run did not match")


_CHECKERS: dict[CitationKind, Callable[[Citation, CitationContext], CitationCheck]] = {
    CitationKind.SYMBOL: _symbol,
    CitationKind.PLAN: _plan,
    CitationKind.COMMIT: _commit,
    CitationKind.READER: _reader,
}


def verify_citations(
    citations: Sequence[Citation], ctx: CitationContext,
) -> CitationReport:
    """Check every citation; raise :class:`CitationVerifierError` on any error.

    A missing tree root is a verifier error for the tree-backed kinds.
    """
    checks: list[CitationCheck] = []
    tree_ok = ctx.tree.root.is_dir()
    for citation in citations:
        if not tree_ok and citation.kind in (CitationKind.SYMBOL, CitationKind.READER):
            checks.append(_check(
                citation, CitationVerdict.VERIFIER_ERROR,
                f"tree root missing: {ctx.tree.root}",
            ))
            continue
        checks.append(_CHECKERS[citation.kind](citation, ctx))
    report = CitationReport(tuple(checks))
    for check in report.errors:
        logger.error(
            "Citation verifier error: kind=%s target=%s: %s",
            check.citation.kind, check.citation.target, check.detail,
        )
    if report.errors:
        raise CitationVerifierError(report)
    return report
