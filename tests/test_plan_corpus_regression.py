"""Frozen 40-row regression fixture for the plan corpus and replay (proposal 160).

``tests/fixtures/plan_corpus_40.json`` holds 40 plan rows spanning both splits
and every label and tag, a matching rejection ledger, pre-deploy message rows
and history rows. The exact label counts, tag counts, ``mint_sha`` assignment
and the ``plan-eval --json`` output are pinned: any drift turns this red.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from maestro.cli import cmd_plan_eval
from maestro.memory import EvolutionPlan
from maestro.messaging import Message
from maestro.planning import plan_replay
from maestro.planning.plan_corpus import build_labelled_corpus
from maestro.planning.plan_status_history import PLAN_STATUS_HISTORY_FILENAME
from maestro.tree_retrieval import TreeView
from tests.conftest import capture_stdout
from tests.test_cli import _make_config

_FIXTURE = json.loads(
    (Path(__file__).parent / "fixtures" / "plan_corpus_40.json").read_text(
        encoding="utf-8",
    ),
)


def _corpus() -> list:  # type: ignore[type-arg]
    plans = [EvolutionPlan(**p) for p in _FIXTURE["plans"]]
    messages = [Message(**m) for m in _FIXTURE["messages"]]
    return build_labelled_corpus(plans, messages)


def test_fixture_has_forty_plans() -> None:
    assert len(_FIXTURE["plans"]) == 40


def test_label_counts() -> None:
    assert Counter(lp.label for lp in _corpus()) == {
        "REJECT": 18, "ACCEPT": 8, "EXCLUDED": 7, "ACCEPT_IMPL_FAIL": 4,
        "DOOR_REFUSED": 3,
    }


def test_tag_and_exclusion_counts() -> None:
    corpus = _corpus()
    assert Counter(lp.primary_tag for lp in corpus if lp.label == "REJECT") == {
        "A": 4, "B": 2, "C": 2, "D": 2, "E": 2, "F": 2, "G": 2, None: 2,
    }
    assert Counter(lp.exclusion_reason for lp in corpus if lp.exclusion_reason) == {
        "obsolete:sweep-or-curation": 2, "status:sliced": 1, "door:saturation": 1,
        "door:value": 1, "status:pending_review": 1, "unparseable-created_at": 1,
    }


def test_mint_sha_assignment() -> None:
    assert Counter(lp.mint_sha for lp in _corpus()) == {
        "bbbbbbb": 24, "aaaaaaa": 15, None: 1,
    }


class _FakeSource:
    def __init__(self, repo: Path, scratch_root: Path) -> None:
        pass

    def view_at(self, sha: str) -> TreeView:
        return TreeView(root=Path("/t"), tracked=frozenset({"maestro/x.py"}))

    def head_sha(self) -> str:
        return "head"


def _seed(mem_fs: dict[str, str], memory_dir: Path) -> None:
    def jsonl(rows: list[dict[str, object]]) -> str:
        return "".join(json.dumps(r) + "\n" for r in rows)

    mem_fs[str(memory_dir / "evolution_plans.jsonl")] = jsonl(_FIXTURE["plans"])
    mem_fs[str(memory_dir / "rejection_history.jsonl")] = jsonl(_FIXTURE["rejections"])
    mem_fs[str(memory_dir / "messages.jsonl")] = jsonl(_FIXTURE["messages"])
    mem_fs[str(memory_dir / PLAN_STATUS_HISTORY_FILENAME)] = jsonl(_FIXTURE["history"])


#: The pinned ``plan-eval --json`` output per validator, frozen in the fixture.
EXPECTED = _FIXTURE["expected_plan_eval"]


@pytest.mark.parametrize("validator", ["keep-all", "files-exist"])
def test_plan_eval_json_is_pinned(mem_fs: dict[str, str], validator: str) -> None:
    config = _make_config()
    config.ensure_dirs()
    _seed(mem_fs, config.memory_dir)
    tmp = MagicMock()
    tmp.return_value.__enter__.return_value = "/scratch"
    args = argparse.Namespace(
        validator=validator, split="both", cutoff="created_at", record=False,
        json=True,
    )
    with patch.object(plan_replay, "GitArchiveTreeSource", _FakeSource), \
         patch("tempfile.TemporaryDirectory", tmp):
        output = capture_stdout(cmd_plan_eval, args, config)
    assert json.loads(output) == EXPECTED[validator]
