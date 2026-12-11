"""Citation evidence: COMMIT path existence and grep_source scaffolding."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from maestro.tree_retrieval import TreeView
from maestro.workflows import citations
from maestro.workflows.citations import (
    Citation,
    CitationContext,
    CitationKind,
    CitationVerdict,
    _grep_source_content,
    verify_citations,
)

_ROOT = Path("/fake/repo")


class _Plans:
    def get_plan(self, plan_id: str) -> object:
        return SimpleNamespace(
            title="t", rationale="r", expected_impact="e", proposed_changes=["c"],
        )


class _Commits:
    def __init__(self) -> None:
        self.shown: list[str] = []

    def commit_exists(self, sha: str) -> bool:
        return True

    def show_path(self, sha: str, path: str) -> str | None:
        self.shown.append(path)
        return "content" if path == "maestro/mod.py" else None


@pytest.fixture
def commits() -> _Commits:
    return _Commits()


@pytest.fixture
def ctx(mem_fs: dict[str, str], commits: _Commits) -> Iterator[CitationContext]:
    mem_fs[str(_ROOT / "maestro/mod.py")] = "alpha budget\nbeta\n"
    with patch.object(Path, "is_dir", lambda self: str(self) == str(_ROOT)):
        tree = TreeView(root=_ROOT, tracked=frozenset({"maestro/mod.py"}))
        yield CitationContext(tree, _Plans(), commits)


def _verdict(citation: Citation, ctx: CitationContext) -> CitationVerdict:
    return verify_citations([citation], ctx).checks[0].verdict


def test_commit_path_without_quote_missing_is_unverified(
    ctx: CitationContext, commits: _Commits,
) -> None:
    citation = Citation(CitationKind.COMMIT, "abcdef1234", path="no/such/file.py")
    assert _verdict(citation, ctx) == CitationVerdict.UNVERIFIED
    assert commits.shown == ["no/such/file.py"]


def test_commit_path_without_quote_present_is_verified(ctx: CitationContext) -> None:
    citation = Citation(CitationKind.COMMIT, "abcdef1234", path="maestro/mod.py")
    assert _verdict(citation, ctx) == CitationVerdict.VERIFIED


def test_commit_without_path_skips_show(
    ctx: CitationContext, commits: _Commits,
) -> None:
    citation = Citation(CitationKind.COMMIT, "abcdef1234")
    assert _verdict(citation, ctx) == CitationVerdict.VERIFIED
    assert commits.shown == []


def test_grep_content_drops_scaffolding() -> None:
    output = (
        "a.py:3: hit one [clipped]\n"
        "[truncated] match budget reached\n"
        "garbage line\n"
        "b:c.py:10: two"
    )
    assert _grep_source_content(output) == "hit one\ntwo"


@pytest.mark.parametrize("quote", ["maestro/mod.py:1: ", "mod.py:1"])
def test_grep_prefix_never_verifies(ctx: CitationContext, quote: str) -> None:
    citation = Citation(
        CitationKind.READER, "x", reader="grep_source",
        args={"pattern": "alpha"}, quote=quote,
    )
    assert _verdict(citation, ctx) == CitationVerdict.UNVERIFIED


def test_grep_hit_text_verifies(ctx: CitationContext) -> None:
    citation = Citation(
        CitationKind.READER, "x", reader="grep_source",
        args={"pattern": "alpha"}, quote="alpha budget",
    )
    assert _verdict(citation, ctx) == CitationVerdict.VERIFIED


def test_every_allowlisted_reader_strips_its_scaffolding() -> None:
    # A reader without an extractor would let a quote match text it wrote.
    assert set(citations._CONTENT_EXTRACTORS) == set(citations._READERS)


def test_find_definition_content_drops_budget_line() -> None:
    output = "maestro/a.py:3\nmaestro/b.py:9\n[truncated] match budget reached"
    assert citations._find_definition_content(output) == "maestro/a.py:3\nmaestro/b.py:9"


def test_cli_surface_content_keeps_only_tokens() -> None:
    output = "global flags: --env --verbose\ncost-report: --by-run-label --json\nplan-eval: -"
    assert citations._cli_surface_content(output) == (
        "--env --verbose\ncost-report --by-run-label --json\nplan-eval"
    )


def test_cli_surface_content_drops_empty_global_flags() -> None:
    assert citations._cli_surface_content("global flags: -\nplan-eval: --json") == "plan-eval --json"


_FIND_OUT = "maestro/mod.py:1\n[truncated] match budget reached"
_CLI_OUT = "global flags: -\ncost-report: --json\nplan-eval: -"


@pytest.mark.parametrize(
    ("reader", "args", "quote"),
    [
        ("find_definition", {"symbol": "alpha"}, "match budget"),
        ("find_definition", {"symbol": "alpha"}, "[truncated]"),
        ("list_cli_surface", {}, "global flags"),
        ("list_cli_surface", {}, ": -"),
        ("list_cli_surface", {}, "cost-report:"),
    ],
)
def test_reader_scaffolding_never_verifies(
    ctx: CitationContext, reader: str, args: dict[str, object], quote: str,
) -> None:
    fakes = {"find_definition": lambda _tree, **_kw: _FIND_OUT, "list_cli_surface": lambda _tree, **_kw: _CLI_OUT}
    citation = Citation(CitationKind.READER, "x", reader=reader, args=args, quote=quote)
    with patch.dict(citations._READERS, fakes):
        assert _verdict(citation, ctx) == CitationVerdict.UNVERIFIED


@pytest.mark.parametrize(
    ("reader", "args", "quote"),
    [
        ("find_definition", {"symbol": "alpha"}, "maestro/mod.py:1"),
        ("list_cli_surface", {}, "cost-report --json"),
        ("list_cli_surface", {}, "plan-eval"),
    ],
)
def test_reader_evidence_still_verifies(
    ctx: CitationContext, reader: str, args: dict[str, object], quote: str,
) -> None:
    fakes = {"find_definition": lambda _tree, **_kw: _FIND_OUT, "list_cli_surface": lambda _tree, **_kw: _CLI_OUT}
    citation = Citation(CitationKind.READER, "x", reader=reader, args=args, quote=quote)
    with patch.dict(citations._READERS, fakes):
        assert _verdict(citation, ctx) == CitationVerdict.VERIFIED
