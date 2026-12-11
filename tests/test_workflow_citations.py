"""Tests for the workflow citation verifier (proposal 161 step 2)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from unittest.mock import patch

import pytest

from maestro.tree_retrieval import TreeView
from maestro.vcs import VCSError
from maestro.workflows.citations import (
    Citation,
    CitationContext,
    CitationKind,
    CitationReport,
    CitationVerdict,
    CitationVerifierError,
    verify_citations,
)

_ROOT = Path("/fake/repo")
_SOURCE = "def target_fn():\n    return 'needle text'\n"


@dataclass
class _Plan:
    title: str = "Plan title"
    rationale: str = "because reasons"
    expected_impact: str = "fewer bugs"
    proposed_changes: list[str] = field(default_factory=lambda: ["edit engine"])


class _Plans:
    def __init__(self, *, raises: BaseException | None = None) -> None:
        self._raises = raises

    def get_plan(self, plan_id: str) -> _Plan | None:
        if self._raises is not None:
            raise self._raises
        return _Plan() if plan_id == "p1" else None


class _Commits:
    def __init__(self, *, raises: bool = False) -> None:
        self._raises = raises

    def commit_exists(self, sha: str) -> bool:
        if self._raises:
            raise VCSError("git broke")
        return sha == "abc1234"

    def show_path(self, sha: str, path: str) -> str | None:
        return _SOURCE if path == "maestro/mod.py" else None


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    mem_fs[str(_ROOT / "maestro/mod.py")] = _SOURCE
    with patch.object(Path, "is_dir", lambda self: str(self) == str(_ROOT)):
        yield TreeView(root=_ROOT, tracked=frozenset({"maestro/mod.py"}))


def _ctx(
    tree: TreeView, *, plans: _Plans | None = None, commits: _Commits | None = None,
) -> CitationContext:
    return CitationContext(tree, plans or _Plans(), commits or _Commits())


def _one(citation: Citation, ctx: CitationContext) -> CitationVerdict:
    return verify_citations([citation], ctx).checks[0].verdict


@pytest.mark.parametrize(
    ("citation", "expected"),
    [
        (Citation(CitationKind.SYMBOL, "target_fn"), CitationVerdict.VERIFIED),
        (Citation(CitationKind.SYMBOL, "target_fn", path="maestro/mod.py"), CitationVerdict.VERIFIED),
        (Citation(CitationKind.SYMBOL, "target_fn", path="maestro/other.py"), CitationVerdict.UNVERIFIED),
        (Citation(CitationKind.SYMBOL, "missing_fn"), CitationVerdict.UNVERIFIED),
        (Citation(CitationKind.SYMBOL, "  "), CitationVerdict.UNVERIFIED),
        (Citation(CitationKind.PLAN, "p1"), CitationVerdict.VERIFIED),
        (Citation(CitationKind.PLAN, "p1", quote="reasons"), CitationVerdict.VERIFIED),
        (Citation(CitationKind.PLAN, "p1", quote="edit engine"), CitationVerdict.VERIFIED),
        (Citation(CitationKind.PLAN, "p1", quote="absent"), CitationVerdict.UNVERIFIED),
        (Citation(CitationKind.PLAN, "p2"), CitationVerdict.UNVERIFIED),
        (Citation(CitationKind.COMMIT, "abc1234"), CitationVerdict.VERIFIED),
        (
            Citation(CitationKind.COMMIT, "abc1234", quote="invented text"),
            CitationVerdict.UNVERIFIED,
        ),
        (
            Citation(CitationKind.COMMIT, "abc1234", path="maestro/mod.py", quote="needle"),
            CitationVerdict.VERIFIED,
        ),
        (
            Citation(CitationKind.COMMIT, "abc1234", path="maestro/mod.py", quote="hay"),
            CitationVerdict.UNVERIFIED,
        ),
        (
            Citation(CitationKind.COMMIT, "abc1234", path="maestro/no.py", quote="needle"),
            CitationVerdict.UNVERIFIED,
        ),
        (Citation(CitationKind.COMMIT, "fff0000"), CitationVerdict.UNVERIFIED),
        (
            Citation(
                CitationKind.READER, "x", reader="read_source",
                args={"path": "maestro/mod.py"}, quote="needle text",
            ),
            CitationVerdict.VERIFIED,
        ),
        (
            Citation(
                CitationKind.READER, "x", reader="grep_source",
                args={"pattern": "needle"}, quote="needle text",
            ),
            CitationVerdict.VERIFIED,
        ),
        (
            Citation(
                CitationKind.READER, "x", reader="read_source",
                args={"path": "maestro/mod.py"}, quote="not there",
            ),
            CitationVerdict.UNVERIFIED,
        ),
        (
            Citation(CitationKind.READER, "x", reader="read_source", args={"path": "maestro/mod.py"}),
            CitationVerdict.UNVERIFIED,
        ),
        (
            Citation(CitationKind.READER, "x", reader="search_rejections", quote="a"),
            CitationVerdict.UNVERIFIED,
        ),
        (Citation(CitationKind.READER, "x", quote="a"), CitationVerdict.UNVERIFIED),
        (
            Citation(CitationKind.READER, "x", reader="read_source", args={"bogus": 1}, quote="a"),
            CitationVerdict.UNVERIFIED,
        ),
    ],
)
def test_verdicts(tree: TreeView, citation: Citation, expected: CitationVerdict) -> None:
    assert _one(citation, _ctx(tree)) == expected


def test_unverified_keeps(tree: TreeView) -> None:
    report = verify_citations([Citation(CitationKind.SYMBOL, "missing_fn")], _ctx(tree))
    assert CitationReport.keeps(report.checks[0]) is True
    assert report.errors == ()


def _raises(ctx: CitationContext, citation: Citation, caplog: pytest.LogCaptureFixture) -> CitationVerifierError:
    caplog.set_level(logging.ERROR, logger="maestro.workflows.citations")
    with pytest.raises(CitationVerifierError) as info:
        verify_citations([Citation(CitationKind.PLAN, "p2"), citation], ctx)
    assert "Citation verifier error" in caplog.text
    return info.value


@pytest.mark.parametrize("exc", [OSError("disk"), ValueError("bad row")])
def test_plan_store_failure_is_verifier_error(
    tree: TreeView, exc: BaseException, caplog: pytest.LogCaptureFixture,
) -> None:
    ctx = _ctx(tree, plans=_Plans(raises=exc))
    err = _raises(ctx, Citation(CitationKind.SYMBOL, "target_fn"), caplog)
    verdicts = [c.verdict for c in err.report.checks]
    assert verdicts == [CitationVerdict.VERIFIER_ERROR, CitationVerdict.VERIFIED]
    assert CitationReport.keeps(err.report.checks[0]) is False


def test_vcs_failure_is_verifier_error(tree: TreeView, caplog: pytest.LogCaptureFixture) -> None:
    ctx = _ctx(tree, commits=_Commits(raises=True))
    err = _raises(ctx, Citation(CitationKind.COMMIT, "abc1234"), caplog)
    assert err.report.checks[1].verdict == CitationVerdict.VERIFIER_ERROR
    assert "git broke" in str(err)


@pytest.mark.parametrize("kind", [CitationKind.SYMBOL, CitationKind.READER])
def test_missing_tree_root_is_verifier_error(
    mem_fs: dict[str, str], kind: CitationKind, caplog: pytest.LogCaptureFixture,
) -> None:
    view = TreeView(root=Path("/nowhere/at/all"), tracked=frozenset())
    ctx = CitationContext(view, _Plans(), _Commits())
    err = _raises(ctx, Citation(kind, "target_fn", reader="read_source"), caplog)
    assert err.report.checks[1].verdict == CitationVerdict.VERIFIER_ERROR
    assert err.report.checks[0].verdict == CitationVerdict.UNVERIFIED
