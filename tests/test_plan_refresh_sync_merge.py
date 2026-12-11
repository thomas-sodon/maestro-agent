"""`_shipping_commit` never names a branch-sync merge as the shipping commit."""

from __future__ import annotations

from unittest.mock import MagicMock

from maestro.memory import EvolutionPlan
from maestro.planning import plan_refresh
from maestro.vcs import CommitInfo

BASE = "b" * 40
HEAD = "h" * 40
SHIP = "1" * 40
SYNC = "2" * 40
REMOTE = "3" * 40


def _plan() -> EvolutionPlan:
    plan = EvolutionPlan(
        plan_id="p1", title="Tidy", category="capability", rationale="r",
        proposed_changes=["change a.py"], files_affected=["a.py", "b.py"],
        expected_impact="", acceptance_criteria=["a.py keeps working"],
        created_at="2026-11-30T00:00:00+00:00",
    )
    plan.base_sha = BASE
    return plan


def _vcs(commits: list[CommitInfo], table: dict[tuple[str, str], tuple[str, ...]]) -> MagicMock:
    vcs = MagicMock()
    vcs.changed_paths.side_effect = lambda b, h: table.get((b, h), ())
    vcs.get_commits_between.return_value = commits
    return vcs


def test_sync_merge_covering_both_paths_is_skipped() -> None:
    commits = [
        CommitInfo(SHIP, "Merge pull request #1 from x/y", "x"),
        CommitInfo(SYNC, "Merge branch 'main' into feat", "x"),
        CommitInfo(REMOTE, "Merge remote-tracking branch 'origin/main'", "x"),
    ]
    table = {
        (f"{SHIP}^", SHIP): ("a.py", "b.py"),
        (f"{SYNC}^", SYNC): ("a.py", "b.py"),
        (f"{REMOTE}^", REMOTE): ("a.py", "b.py"),
    }
    vcs = _vcs(commits, table)
    assert plan_refresh._shipping_commit(_plan(), vcs, HEAD) == SHIP
    assert vcs.changed_paths.call_count == 1


def test_only_sync_merges_cover_paths_gives_none() -> None:
    commits = [CommitInfo(SYNC, "Merge branch 'main' into feat", "x")]
    vcs = _vcs(commits, {(f"{SYNC}^", SYNC): ("a.py", "b.py")})
    assert plan_refresh._shipping_commit(_plan(), vcs, HEAD) is None
    vcs.changed_paths.assert_not_called()
