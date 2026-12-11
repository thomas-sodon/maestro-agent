"""Round-2 review hardening: reader scaffolding, short SHAs, empty quotes, JSON clamp."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from maestro.cli import cmd_cost_report
from maestro.tree_retrieval import TreeView
from maestro.vcs import SubprocessVCS
from maestro.workflows.citations import (
    Citation,
    CitationContext,
    CitationKind,
    CitationVerdict,
    verify_citations,
)
from tests.conftest import capture_stdout
from tests.test_cli import _make_config

_ROOT = Path("/fake/repo")


class _Plans:
    def get_plan(self, plan_id: str) -> object:
        return SimpleNamespace(
            title="t", rationale="r", expected_impact="e", proposed_changes=["c"],
        )


class _Commits:
    def commit_exists(self, sha: str) -> bool:
        return True

    def show_path(self, sha: str, path: str) -> str | None:
        return "content"


@pytest.fixture
def ctx(mem_fs: dict[str, str]) -> Iterator[CitationContext]:
    mem_fs[str(_ROOT / "maestro/mod.py")] = "alpha\nbeta\n"
    with patch.object(Path, "is_dir", lambda self: str(self) == str(_ROOT)):
        tree = TreeView(root=_ROOT, tracked=frozenset({"maestro/mod.py"}))
        yield CitationContext(tree, _Plans(), _Commits())


def _verdict(citation: Citation, ctx: CitationContext) -> CitationVerdict:
    return verify_citations([citation], ctx).checks[0].verdict


@pytest.mark.parametrize(
    ("args", "quote"),
    [
        ({"path": "maestro/mod.py", "offset": 99}, "lines total"),
        ({"path": "maestro/mod.py"}, "1\t"),
        ({"path": "maestro/mod.py", "limit": 1}, "lines total"),
        ({"path": "maestro/mod.py", "limit": 1}, "beta"),
    ],
)
def test_read_source_scaffolding_never_verifies(
    ctx: CitationContext, args: dict[str, object], quote: str,
) -> None:
    citation = Citation(
        CitationKind.READER, "x", reader="read_source", args=args, quote=quote,
    )
    assert _verdict(citation, ctx) == CitationVerdict.UNVERIFIED


def test_read_source_content_still_verifies(ctx: CitationContext) -> None:
    citation = Citation(
        CitationKind.READER, "x", reader="read_source",
        args={"path": "maestro/mod.py"}, quote="alpha\nbeta",
    )
    assert _verdict(citation, ctx) == CitationVerdict.VERIFIED


@pytest.mark.parametrize(
    "citation",
    [
        Citation(CitationKind.PLAN, "p1", quote=""),
        Citation(CitationKind.COMMIT, "abcdef1", path="maestro/mod.py", quote=""),
    ],
)
def test_empty_quote_unverified_for_every_kind(
    ctx: CitationContext, citation: Citation,
) -> None:
    assert _verdict(citation, ctx) == CitationVerdict.UNVERIFIED


@pytest.mark.parametrize(
    "citation",
    [
        Citation(CitationKind.PLAN, "p1", quote="r"),
        Citation(CitationKind.COMMIT, "abcdef1", path="maestro/mod.py", quote="cont"),
    ],
)
def test_nonempty_quote_still_verifies(
    ctx: CitationContext, citation: Citation,
) -> None:
    assert _verdict(citation, ctx) == CitationVerdict.VERIFIED


@pytest.mark.parametrize("sha", ["abcd", "abcde", "abcdef"])
def test_short_sha_prefix_never_reaches_git(sha: str) -> None:
    with patch("maestro.vcs.subprocess.run") as run:
        assert SubprocessVCS(Path("/repo")).commit_exists(sha) is False
    run.assert_not_called()


class _Backend:
    def samples_in_window(self, window_hours: float, **_: object) -> list[object]:
        return []


def test_run_label_json_reports_clamped_window(mem_fs: dict[str, str]) -> None:
    config = _make_config()
    config.archive_threshold_days = 3
    args = argparse.Namespace(days=10, json=True, by_caller=False, by_run_label=True)
    with patch("maestro.cli._build_cost_sample_backend", return_value=_Backend()):
        data = json.loads(capture_stdout(cmd_cost_report, args, config))
    assert data["run_label_spend"] == []
    assert data["run_label_requested_window_days"] == 10
    assert data["run_label_window_days"] < 10
