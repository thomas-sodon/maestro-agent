"""Tests for ``maestro plan-eval`` (proposal 160 step 4)."""

from __future__ import annotations

import argparse
import json
from collections.abc import Iterator
from pathlib import Path
from typing import ClassVar
from unittest.mock import MagicMock, patch

import pytest

from maestro.cli import cmd_plan_eval, main
from maestro.memory import EvolutionPlan, Memory
from maestro.messaging import Message, MessageStore
from maestro.planning import plan_replay
from maestro.tree_retrieval import TreeView
from tests.conftest import capture_stdout
from tests.test_cli import _make_config


def _args(**overrides: object) -> argparse.Namespace:
    values: dict[str, object] = {
        "validator": "keep-all", "split": "both", "cutoff": "reviewed_at",
        "record": False, "json": False,
    }
    values.update(overrides)
    return argparse.Namespace(**values)


def _seed(config: object) -> None:
    memory = Memory(config.memory_dir)  # type: ignore[attr-defined]
    for plan_id, status, created, files in [
        ("t1", "merged", "2026-09-01T00:00:00+00:00", ["maestro/x.py"]),
        ("t2", "rejected", "2026-09-02T00:00:00+00:00", ["missing.py"]),
        ("h1", "merged", "2026-10-02T00:00:00+00:00", ["maestro/x.py"]),
    ]:
        memory.save_evolution_plan(EvolutionPlan(
            plan_id=plan_id, title=plan_id, category="capability", rationale="r",
            proposed_changes=["c"], files_affected=files, expected_impact="i",
            status=status, created_at=created,  # type: ignore[arg-type]
            rejection_reason="already exists" if status == "rejected" else None,
        ))
    MessageStore(config.memory_dir).save_message(Message(  # type: ignore[attr-defined]
        message_id="m1", timestamp="2026-08-20T00:00:00+00:00", sender="maestro",
        content="Pre-deploy notice: deployment starting (ref=abcdef1, run=1).",
        message_type="status_update",  # type: ignore[arg-type]
    ))


class _FakeSource:
    instances: ClassVar[list[_FakeSource]] = []

    def __init__(self, repo: Path, scratch_root: Path) -> None:
        self.repo = repo
        self.scratch_root = scratch_root
        _FakeSource.instances.append(self)

    def view_at(self, sha: str) -> TreeView:
        return TreeView(root=Path("/t"), tracked=frozenset({"maestro/x.py"}))

    def head_sha(self) -> str:
        return "headsha"


@pytest.fixture
def fake_source() -> Iterator[type[_FakeSource]]:
    _FakeSource.instances = []
    tmp = MagicMock()
    tmp.return_value.__enter__.return_value = "/scratch"
    with patch.object(plan_replay, "GitArchiveTreeSource", _FakeSource), \
         patch("tempfile.TemporaryDirectory", tmp):
        yield _FakeSource


@pytest.mark.parametrize("argv", [
    ["plan-eval"],
    ["plan-eval", "--validator", "files-exist", "--split", "heldout",
     "--cutoff", "reviewed_at", "--record", "--json"],
])
def test_main_routes_plan_eval(mem_fs: dict[str, str], argv: list[str]) -> None:
    with patch("sys.argv", ["maestro", *argv]), \
         patch("maestro.cli.cmd_plan_eval") as mock_cmd:
        main()
    mock_cmd.assert_called_once()


def test_parser_defaults_to_reviewed_at_over_both_splits(mem_fs: dict[str, str]) -> None:
    with patch("sys.argv", ["maestro", "plan-eval"]), \
         patch("maestro.cli.cmd_plan_eval") as mock_cmd:
        main()
    parsed = mock_cmd.call_args.args[0]
    assert parsed.cutoff == "reviewed_at"
    assert parsed.split == "both"


def test_baseline_split_scores_september_onward(
    mem_fs: dict[str, str], fake_source: type[_FakeSource],
) -> None:
    config = _make_config()
    config.ensure_dirs()
    _seed(config)
    output = capture_stdout(
        cmd_plan_eval, _args(split="baseline", cutoff="reviewed_at", json=True), config,
    )
    data = json.loads(output)
    assert [d["split"] for d in data] == ["baseline"]
    # All three seeded plans are created from 2026-09-01 on, spanning tune and heldout.
    assert data[0]["kept"] == {"ACCEPT": 2, "REJECT": 1}
    assert data[0]["cutoff_mode"] == "reviewed_at"


def test_unknown_validator_is_a_usage_error(mem_fs: dict[str, str]) -> None:
    with patch("sys.argv", ["maestro", "plan-eval", "--validator", "llm"]), \
         pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2


def test_both_splits_human_output_read_only(
    mem_fs: dict[str, str], fake_source: type[_FakeSource],
) -> None:
    config = _make_config()
    config.ensure_dirs()
    _seed(config)
    before = dict(mem_fs)
    output = capture_stdout(cmd_plan_eval, _args(), config)
    assert "Plan Eval - keep-all on tune" in output
    assert "Plan Eval - keep-all on heldout" in output
    assert mem_fs == before
    source = fake_source.instances[0]
    assert source.repo == config.work_target().repo_workspace
    assert source.scratch_root == Path("/scratch")


def test_json_files_exist_one_split(
    mem_fs: dict[str, str], fake_source: type[_FakeSource],
) -> None:
    config = _make_config()
    config.ensure_dirs()
    _seed(config)
    output = capture_stdout(
        cmd_plan_eval,
        _args(validator="files-exist", split="tune", cutoff="reviewed_at", json=True),
        config,
    )
    data = json.loads(output)
    assert [d["split"] for d in data] == ["tune"]
    assert data[0]["kept"] == {"ACCEPT": 1}
    assert data[0]["refused"] == {"REJECT": 1}
    assert data[0]["cutoff_mode"] == "reviewed_at"


def test_record_appends_one_row_per_split(
    mem_fs: dict[str, str], fake_source: type[_FakeSource],
) -> None:
    config = _make_config()
    config.ensure_dirs()
    _seed(config)
    capture_stdout(cmd_plan_eval, _args(record=True, json=True), config)
    path = str(config.memory_dir / "replay_results.jsonl")
    rows = [json.loads(line) for line in mem_fs[path].splitlines()]
    assert [r["split"] for r in rows] == ["tune", "heldout"]
    assert {r["kind"] for r in rows} == {"replay_result"}
    assert {r["workspace_head_sha"] for r in rows} == {"headsha"}
