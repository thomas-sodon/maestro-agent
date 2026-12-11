"""Review hardening for proposal 161 steps 1-3: verifier, engine, metering, CLI."""

from __future__ import annotations

import argparse
import subprocess
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from maestro import sdk as sdk_module
from maestro.call_policy import CallPolicy, SessionScope
from maestro.cli import cmd_cost_report
from maestro.cost_tracking import CostSample, aggregate_by_run_label
from maestro.model_profiles import CACHE_WRITE_1H_INPUT_MULTIPLIER
from maestro.sdk import QueryUsage, _estimate_cost_usd, configure_sdk_pricing
from maestro.tool_surface import ToolSurface
from maestro.tree_retrieval import TreeView
from maestro.vcs import SubprocessVCS
from maestro.workflows import engine
from maestro.workflows.citations import (
    Citation,
    CitationContext,
    CitationKind,
    CitationVerdict,
    verify_citations,
)
from maestro.workflows.engine import WorkflowNode, WorkflowRun, fan_out
from tests.conftest import capture_stdout
from tests.support.workflow_seam_fake import FakeWorkflowSeam
from tests.test_cli import _make_config
from tests.test_workflow_import_purity import _BASE, _violations

_ROOT = Path("/fake/repo")
_SOURCE = "def target_fn():\n    return 'needle text'\n"
_SHA = "abc1234"


# ── commit reads ────────────────────────────────────────────────────────────


def _proc(rc: int, stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], rc, stdout=stdout, stderr="")


def test_missing_commit_is_rev_parse_exit_1_not_infra_error() -> None:
    # cat-file -e <sha>^{commit} exits 128 for a missing object; rev-parse
    # --verify --quiet exits 1, so a hallucinated SHA reads False, not an error.
    with patch("maestro.vcs.subprocess.run", return_value=_proc(1)) as run:
        assert SubprocessVCS(Path("/repo")).commit_exists(_SHA) is False
    argv = run.call_args.args[0]
    assert argv[:4] == ["git", "rev-parse", "--verify", "--quiet"]


def test_show_path_uses_cat_file_blob_so_a_tree_is_none() -> None:
    with patch(
        "maestro.vcs.subprocess.run", side_effect=[_proc(0), _proc(128)],
    ) as run:
        assert SubprocessVCS(Path("/repo")).show_path(_SHA, "maestro") is None
    assert run.call_args.args[0] == ["git", "cat-file", "blob", f"{_SHA}:maestro"]


# ── reader citations ────────────────────────────────────────────────────────


class _Plans:
    def get_plan(self, plan_id: str) -> None:
        return None


class _Commits:
    def commit_exists(self, sha: str) -> bool:
        return False

    def show_path(self, sha: str, path: str) -> str | None:
        return None


@pytest.fixture
def ctx(mem_fs: dict[str, str]) -> Iterator[CitationContext]:
    mem_fs[str(_ROOT / "maestro/mod.py")] = _SOURCE
    with patch.object(Path, "is_dir", lambda self: str(self) == str(_ROOT)):
        tree = TreeView(root=_ROOT, tracked=frozenset({"maestro/mod.py"}))
        yield CitationContext(tree, _Plans(), _Commits())


def _verdict(citation: Citation, ctx: CitationContext) -> tuple[CitationVerdict, str]:
    check = verify_citations([citation], ctx).checks[0]
    return check.verdict, check.detail


@pytest.mark.parametrize(
    ("reader", "args"),
    [
        ("find_definition", {"symbol": 5}),
        ("find_definition", {"symbol": None}),
        ("read_source", {"path": "maestro/mod.py", "offset": "1"}),
        ("read_source", {"path": "maestro/mod.py", "limit": True}),
        ("grep_source", {"pattern": "needle", "regex": 1}),
    ],
)
def test_wrongly_typed_reader_args_unverified(
    ctx: CitationContext, reader: str, args: dict[str, object],
) -> None:
    citation = Citation(CitationKind.READER, "x", reader=reader, args=args, quote="needle")
    verdict, detail = _verdict(citation, ctx)
    assert verdict == CitationVerdict.UNVERIFIED
    assert detail.startswith("bad reader args: argument")


def test_missing_required_reader_arg_unverified(ctx: CitationContext) -> None:
    citation = Citation(CitationKind.READER, "x", reader="find_definition", quote="a")
    verdict, detail = _verdict(citation, ctx)
    assert verdict == CitationVerdict.UNVERIFIED
    assert detail.startswith("bad reader args:")


@pytest.mark.parametrize(
    ("reader", "args", "quote"),
    [
        ("read_source", {"path": "nope.py"}, "is not a readable"),
        ("grep_source", {"pattern": "absent-text"}, "no matches"),
        ("find_definition", {"symbol": "missing_fn"}, "no definition"),
    ],
)
def test_refusal_or_empty_output_is_not_evidence(
    ctx: CitationContext, reader: str, args: dict[str, object], quote: str,
) -> None:
    citation = Citation(CitationKind.READER, "x", reader=reader, args=args, quote=quote)
    verdict, detail = _verdict(citation, ctx)
    assert verdict == CitationVerdict.UNVERIFIED
    assert detail.endswith("returned no evidence")


def test_empty_quote_never_verifies(ctx: CitationContext) -> None:
    citation = Citation(
        CitationKind.READER, "x", reader="read_source",
        args={"path": "maestro/mod.py"}, quote="",
    )
    assert _verdict(citation, ctx)[0] == CitationVerdict.UNVERIFIED


def test_well_typed_reader_still_verifies(ctx: CitationContext) -> None:
    citation = Citation(
        CitationKind.READER, "x", reader="read_source",
        args={"path": "maestro/mod.py", "offset": 0, "limit": 5}, quote="needle text",
    )
    assert _verdict(citation, ctx)[0] == CitationVerdict.VERIFIED


# ── engine server allowlist ─────────────────────────────────────────────────


def _run() -> WorkflowRun:
    return WorkflowRun("t", budget_usd=10.0, max_calls=10, throttled=lambda: False)


async def _fan_out_with(surface: ToolSurface) -> FakeWorkflowSeam:
    seam = FakeWorkflowSeam()
    policies = {"x": CallPolicy(None, surface, None, SessionScope.SINGLE_USE)}
    with (
        patch.object(engine, "CALL_POLICIES", policies),
        patch.object(engine, "effective_surface", return_value=surface),
    ):
        await fan_out(
            [WorkflowNode("n", "x", "p")], 1, run=_run(), seam=seam, untrusted_input=False,
        )
    return seam


@pytest.mark.asyncio
async def test_outward_in_process_server_refused() -> None:
    surface = ToolSurface(frozenset(), frozenset({"tree", "maestro_telegram"}), external_mcp=False)
    with pytest.raises(ValueError, match=r"non-read-only servers \['maestro_telegram'\]"):
        await _fan_out_with(surface)


@pytest.mark.asyncio
async def test_read_only_tree_server_admitted() -> None:
    seam = await _fan_out_with(ToolSurface(frozenset(), frozenset({"tree"}), external_mcp=False))
    assert len(seam.started) == 1


# ── cache TTL split clamp ───────────────────────────────────────────────────


def test_block_without_split_resets_stale_1h_count() -> None:
    usage = QueryUsage(cache_creation_tokens=100, cache_creation_1h_tokens=80)
    sdk_module._capture_cache_ttl_split(usage, {"cache_creation_input_tokens": 10})
    assert usage.cache_creation_1h_tokens == 0


def test_1h_bucket_priced_no_larger_than_total() -> None:
    model = "claude-opus-4-7"
    configure_sdk_pricing({model: {"input": 10.0, "output": 0.0, "cache_creation": 12.5}})
    usage = QueryUsage(
        model=model, cache_creation_tokens=1_000_000, cache_creation_1h_tokens=5_000_000,
    )
    assert _estimate_cost_usd(usage) == pytest.approx(10.0 * CACHE_WRITE_1H_INPUT_MULTIPLIER)


def test_aggregate_clamps_1h_to_total() -> None:
    sample = CostSample(
        datetime.now(UTC).isoformat(), 1.0, 1, 1, 0, 10, "c", 1,
        run_label="r", cache_creation_1h_tokens=50,
    )
    row = aggregate_by_run_label([sample])[0]
    assert row.cache_creation_1h_tokens == 10
    assert row.cache_creation_5m_tokens == 0


# ── run-label window clamp ──────────────────────────────────────────────────


class _Backend:
    def __init__(self) -> None:
        self.windows: list[float] = []

    def samples_in_window(self, window_hours: float, *, now: datetime | None = None) -> list[CostSample]:
        self.windows.append(window_hours)
        return []


def test_run_label_window_clamped_to_archive_threshold(mem_fs: dict[str, str]) -> None:
    config = _make_config()
    config.archive_threshold_days = 3
    backend = _Backend()
    args = argparse.Namespace(days=30, json=False, by_caller=False, by_run_label=True)
    with patch("maestro.cli._build_cost_sample_backend", return_value=backend):
        output = capture_stdout(cmd_cost_report, args, config)
    assert backend.windows == [72]
    assert "Spend by run label — last 3 days" in output
    assert "(clamped from 30 days" in output


# ── import purity: attribute reach and TYPE_CHECKING else ───────────────────


@pytest.mark.parametrize(
    "helper",
    [
        "from maestro import sdk\ndef f():\n    return sdk.query()\n",
        "import maestro.sdk as s\ndef f():\n    return s.query()\n",
    ],
)
def test_closure_attribute_reach_to_query_fires(helper: str) -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": "from maestro.helper import f\n",
        "maestro/helper.py": helper,
    }
    found = _violations(files)
    assert found == [
        "maestro/workflows: reaches a forbidden binding in maestro.helper: "
        "maestro.helper <- maestro.workflows.x",
    ]


def test_type_checking_else_branch_is_eager() -> None:
    files = {
        **_BASE,
        "maestro/workflows/x.py": (
            "from typing import TYPE_CHECKING\n"
            "if TYPE_CHECKING:\n    pass\nelse:\n    import maestro.executor\n"
        ),
        "maestro/executor.py": "",
    }
    found = _violations(files)
    assert found == [
        "maestro/workflows/x.py: imports maestro.executor",
        "maestro/workflows: reaches maestro.executor: "
        "maestro.executor <- maestro.workflows.x",
    ]
