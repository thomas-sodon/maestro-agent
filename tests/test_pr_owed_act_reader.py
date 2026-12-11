"""``pr_owed_act.read_open_pr_owed_acts`` — the shared open-PR owed-act reader."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from maestro import pr_owed_act
from maestro.pr_owed_act import OwedAct, read_open_pr_owed_acts
from maestro.vcs import PrMergeState, VCSError


def _state(number: int, status: str, mergeable: str = "MERGEABLE") -> PrMergeState:
    return PrMergeState(
        number=number, head_ref=f"maestro/evolve/{number}", title="t", body="b",
        state="OPEN", mergeable=mergeable, merge_state_status=status,
        review_decision="", created_at="", updated_at="", url="",
    )


def _host(states: dict[str, PrMergeState], conclusions: dict[int, str]) -> MagicMock:
    host = MagicMock()
    host.get_open_evolution_pr_states.return_value = states
    host.get_pr_check_conclusion.side_effect = lambda n: conclusions[n]
    return host


def _vcs(behind: int = 0, conflicts: bool = False) -> MagicMock:
    vcs = MagicMock()
    vcs.commits_ahead_behind.return_value = (0, behind)
    vcs.merge_tree_conflicts.return_value = ["f.py"] if conflicts else []
    vcs.rev_parse.return_value = "abc"
    return vcs


def _no_threads(_host: Any, _n: int) -> int:
    return 0


def test_sorted_tuples_with_each_verdict() -> None:
    states = {
        "maestro/evolve/13": _state(13, "BEHIND"),
        "maestro/evolve/10": _state(10, "CLEAN"),
        "maestro/evolve/12": _state(12, "BLOCKED"),
        "maestro/evolve/11": _state(11, "CLEAN"),
    }
    host = _host(states, {10: "", 11: "failure", 12: "success", 13: "success"})
    rows = read_open_pr_owed_acts(
        host, _vcs(), frozenset(), tend_catch_up=True, count_threads=_no_threads,
    )
    assert rows == [
        (10, "maestro/evolve/10", OwedAct.WAIT_CI),
        (11, "maestro/evolve/11", OwedAct.CODE_OWED),
        (12, "maestro/evolve/12", OwedAct.HANDOFF_READY),
        (13, "maestro/evolve/13", OwedAct.EXTERNAL_BLOCKED),
    ]
    host.get_open_evolution_pr_states.assert_called_once_with("maestro/evolve/", strict=True)


def test_settled_pr_skipped_before_any_per_pr_read() -> None:
    states = {"maestro/evolve/5": _state(5, "CLEAN"), "maestro/evolve/6": _state(6, "CLEAN")}
    host = _host(states, {6: "success"})
    vcs = _vcs()
    counted: list[int] = []

    def count(_h: Any, n: int) -> int:
        counted.append(n)
        return 0

    rows = read_open_pr_owed_acts(host, vcs, frozenset({5}), tend_catch_up=True, count_threads=count)
    assert [r[0] for r in rows] == [6]
    assert [c.args[0] for c in host.get_pr_check_conclusion.call_args_list] == [6]
    assert counted == [6]
    assert vcs.commits_ahead_behind.call_args_list[0].args == ("origin/maestro/evolve/6", "origin/main")


def test_measured_conflict_and_thread_count_make_code_owed() -> None:
    states = {"maestro/evolve/7": _state(7, "CLEAN"), "maestro/evolve/8": _state(8, "CLEAN")}
    host = _host(states, {7: "success", 8: "success"})
    conflict = read_open_pr_owed_acts(
        host, _vcs(behind=2, conflicts=True), frozenset({8}),
        tend_catch_up=True, count_threads=_no_threads,
    )
    assert conflict == [(7, "maestro/evolve/7", OwedAct.CODE_OWED)]
    threads = read_open_pr_owed_acts(
        host, _vcs(), frozenset({7}), tend_catch_up=True, count_threads=lambda _h, _n: 1,
    )
    assert threads == [(8, "maestro/evolve/8", OwedAct.CODE_OWED)]


def test_strict_listing_error_propagates() -> None:
    host = MagicMock()
    host.get_open_evolution_pr_states.side_effect = VCSError("gh down")
    with pytest.raises(VCSError, match="gh down"):
        read_open_pr_owed_acts(host, _vcs(), frozenset(), tend_catch_up=True, count_threads=_no_threads)


def test_module_imports_no_io_eagerly() -> None:
    tree = ast.parse(Path(pr_owed_act.__file__).read_text(encoding="utf-8"))
    eager: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            eager |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            eager.add(node.module)
            eager |= {f"{node.module}.{a.name}" for a in node.names}
    assert eager & {"maestro.vcs", "maestro.evolution_tend", "subprocess"} == set()
