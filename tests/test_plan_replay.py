"""Tests for offline plan-validator replay (proposal 160 step 4)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from maestro.memory import EvolutionPlan, RejectionRecord
from maestro.planning import plan_replay
from maestro.planning.plan_corpus import LabelledPlan, PlanDraft, draft_of
from maestro.planning.plan_replay import (
    VALIDATORS,
    GitArchiveTreeSource,
    ReplayContext,
    cut_ledgers,
    cutoff_for,
    files_exist,
    in_split,
    keep_all,
    record_replay_result,
    render_replay,
    replay,
    replay_payload,
    wilson_interval,
)
from maestro.planning.plan_status_history import PlanStatusChange
from maestro.tree_retrieval import TreeView


def _plan(plan_id: str, created_at: str, **overrides: object) -> EvolutionPlan:
    fields: dict[str, object] = dict(
        plan_id=plan_id, title=f"title {plan_id}", category="capability",
        rationale="r", proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at=created_at,
    )
    fields.update(overrides)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


def _lp(
    plan: EvolutionPlan, label: str, *, tag: str | None = None,
    mint_sha: str | None = "sha1",
) -> LabelledPlan:
    return LabelledPlan(
        draft=draft_of(plan), label=label,  # type: ignore[arg-type]
        tags=(tag,) if tag else (), primary_tag=tag,  # type: ignore[arg-type]
        mint_sha=mint_sha, reviewed_at=plan.reviewed_at,
    )


class _FakeTrees:
    def __init__(self, tracked: frozenset[str]) -> None:
        self.tracked = tracked
        self.calls: list[str] = []

    def view_at(self, sha: str) -> TreeView:
        self.calls.append(sha)
        return TreeView(root=Path("/t") / sha, tracked=self.tracked)

    def head_sha(self) -> str:
        return "head"


def test_split_boundaries_are_inclusive() -> None:
    assert in_split(_lp(_plan("a", "2026-08-16T00:00:00"), "ACCEPT"), "tune")
    assert in_split(_lp(_plan("a", "2026-09-30T23:59:59"), "ACCEPT"), "tune")
    assert not in_split(_lp(_plan("a", "2026-10-01T00:00:00"), "ACCEPT"), "tune")
    assert in_split(_lp(_plan("a", "2026-10-10T12:00:00"), "ACCEPT"), "heldout")
    assert not in_split(_lp(_plan("a", "2026-10-11T00:00:00"), "ACCEPT"), "heldout")
    assert not in_split(_lp(_plan("a", "2026-08-15T00:00:00"), "ACCEPT"), "tune")


def test_baseline_split_is_september_onward() -> None:
    # The G-A reference window: the one plan-validity --since 2026-09-01 reads.
    assert not in_split(_lp(_plan("a", "2026-08-31T23:59:59"), "ACCEPT"), "baseline")
    assert in_split(_lp(_plan("a", "2026-09-01T00:00:00"), "ACCEPT"), "baseline")
    assert in_split(_lp(_plan("a", "2026-10-11T00:00:00"), "ACCEPT"), "baseline")
    assert in_split(_lp(_plan("a", "2027-03-01T00:00:00"), "ACCEPT"), "baseline")


def test_replay_defaults_to_the_reviewed_at_cutoff() -> None:
    report = replay("keep-all", [], split="tune", tree_source=_FakeTrees(frozenset()),
                    plans=[], rejections=[], history=[])
    assert report.cutoff_mode == "reviewed_at"


def test_wilson_interval_known_values() -> None:
    assert wilson_interval(0, 0) == (0.0, 1.0)
    low, high = wilson_interval(5, 10)
    assert round(low, 4) == 0.3122
    assert round(high, 4) == 0.6878
    low, high = wilson_interval(0, 10)
    assert low == 0.0
    assert round(high, 4) == 0.1411
    assert round(wilson_interval(10, 10)[1], 9) == 1.0


def _completed(stdout: bytes = b"") -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr=b"")


def test_git_archive_tree_source_argv_tracked_and_cache(mem_fs: dict[str, str]) -> None:
    source = GitArchiveTreeSource(Path("/repo"), Path("/scratch"))
    with patch.object(plan_replay.subprocess, "run") as run, \
         patch.object(Path, "mkdir"), \
         patch.object(plan_replay.tarfile, "open") as tar_open:
        run.side_effect = [
            _completed(b"maestro/a.py\0docs/b.md\0"),
            _completed(b"TARBYTES"),
            _completed(b"abc123\n"),
        ]
        view = source.view_at("deadbee")
        again = source.view_at("deadbee")
        head = source.head_sha()
    assert view is again
    assert view.tracked == frozenset({"maestro/a.py", "docs/b.md"})
    assert view.root == Path("/scratch/deadbee")
    assert head == "abc123"
    argvs = [c.args[0] for c in run.call_args_list]
    assert argvs[0] == ["git", "-C", "/repo", "ls-tree", "-r", "--name-only", "-z", "deadbee"]
    assert argvs[1] == ["git", "-C", "/repo", "archive", "--format=tar", "deadbee"]
    assert tar_open.call_args.kwargs["fileobj"].getvalue() == b"TARBYTES"
    tar_open.return_value.__enter__.return_value.extractall.assert_called_once_with(
        Path("/scratch/deadbee"), filter="data",
    )
    assert argvs[2] == ["git", "-C", "/repo", "rev-parse", "HEAD"]
    for call in run.call_args_list:
        assert call.kwargs["check"] is True


def test_git_archive_tree_source_evicts_previous_tree(mem_fs: dict[str, str]) -> None:
    source = GitArchiveTreeSource(Path("/repo"), Path("/scratch"))
    with patch.object(plan_replay.subprocess, "run") as run, \
         patch.object(Path, "mkdir"), \
         patch.object(plan_replay.tarfile, "open"), \
         patch.object(plan_replay.shutil, "rmtree") as rmtree:
        run.side_effect = [
            _completed(b"a.py\0"), _completed(b"T1"),
            _completed(b"b.py\0"), _completed(b"T2"),
        ]
        first = source.view_at("aaa")
        second = source.view_at("bbb")
    assert first.root == Path("/scratch/aaa")
    assert second.tracked == frozenset({"b.py"})
    rmtree.assert_called_once_with(Path("/scratch/aaa"), ignore_errors=True)


def test_git_archive_failure_propagates() -> None:
    source = GitArchiveTreeSource(Path("/repo"), Path("/scratch"))
    error = subprocess.CalledProcessError(128, ["git"])
    with patch.object(plan_replay.subprocess, "run", side_effect=error), \
         pytest.raises(subprocess.CalledProcessError):
        source.view_at("bad")


def _ctx(tree: TreeView | None) -> ReplayContext:
    return ReplayContext(
        cutoff="c", tree=tree, prior_plans=(), prior_status={}, prior_rejections=(),
    )


def test_validators() -> None:
    draft = draft_of(_plan("a", "2026-09-01", files_affected=["./maestro/x.py", "y.py"]))
    assert keep_all(draft, _ctx(None)) == "keep"
    assert files_exist(draft, _ctx(None)) == "keep"
    tree = TreeView(root=Path("/t"), tracked=frozenset({"maestro/x.py"}))
    assert files_exist(draft, _ctx(tree)) == "refuse"
    tree = TreeView(root=Path("/t"), tracked=frozenset({"maestro/x.py", "y.py"}))
    assert files_exist(draft, _ctx(tree)) == "keep"
    assert set(VALIDATORS) == {
        "keep-all", "files-exist", "v4-targets", "v5-shape", "v6-criteria", "v4-v6",
        "admission",
    }


def _corpus() -> tuple[list[EvolutionPlan], list[LabelledPlan]]:
    good = _plan("good", "2026-09-01T00:00:00", status="merged")
    bad = _plan("bad", "2026-09-02T00:00:00", status="rejected",
                files_affected=["missing.py"])
    bad2 = _plan("bad2", "2026-09-03T00:00:00", status="rejected",
                 files_affected=["maestro/x.py"])
    wrongly = _plan("wrong", "2026-09-04T00:00:00", status="merged",
                    files_affected=["new.py"])
    unpinned = _plan("unpinned", "2026-09-05T00:00:00", status="merged")
    excluded = _plan("ex", "2026-09-05T00:00:00", status="pending_review")
    outside = _plan("out", "2026-10-02T00:00:00", status="merged")
    plans = [good, bad, bad2, wrongly, unpinned, excluded, outside]
    corpus = [
        _lp(good, "ACCEPT"), _lp(bad, "REJECT", tag="B"),
        _lp(bad2, "REJECT", tag="A"), _lp(bad, "REJECT"),
        _lp(wrongly, "ACCEPT"), _lp(unpinned, "ACCEPT", mint_sha=None),
        _lp(excluded, "EXCLUDED"), _lp(outside, "ACCEPT"),
    ]
    return plans, corpus


def test_keep_all_runs_over_every_row() -> None:
    plans, corpus = _corpus()
    trees = _FakeTrees(frozenset({"maestro/x.py"}))
    report = replay("keep-all", corpus, split="tune", tree_source=trees,
                    plans=plans, rejections=[], history=[])
    assert report.kept == {"ACCEPT": 3, "REJECT": 3}
    assert report.refused == {}
    assert report.unpinned == 0
    assert trees.calls == []
    assert report.accept_rate == 0.5
    assert report.false_refusal_rate == 0.0


def test_files_exist_catch_rates_false_refusal_and_unpinned() -> None:
    plans, corpus = _corpus()
    trees = _FakeTrees(frozenset({"maestro/x.py"}))
    report = replay("files-exist", corpus, split="tune", tree_source=trees,
                    plans=plans, rejections=[], history=[])
    assert report.unpinned == 1
    assert report.kept == {"ACCEPT": 1, "REJECT": 1}
    assert report.refused == {"ACCEPT": 1, "REJECT": 2}
    assert report.catch_by_tag == {"B": (1, 1), "A": (0, 1)}
    assert report.false_refusal_rate == 0.5
    payload = replay_payload(report)
    assert payload["catch_rate_by_tag"] == {
        "A": {"caught": 0, "total": 1, "rate": 0.0},
        "B": {"caught": 1, "total": 1, "rate": 1.0},
    }
    text = render_replay(report)
    assert "False-refusal rate on ACCEPT: 50.0%" in text
    assert "catch B: 1/1" in text


def test_empty_split_renders_na() -> None:
    report = replay("keep-all", [], split="heldout", tree_source=_FakeTrees(frozenset()),
                    plans=[], rejections=[], history=[])
    assert report.accept_rate is None
    assert report.false_refusal_rate is None
    text = render_replay(report)
    assert "n/a" in text
    assert "False-refusal" not in text


def test_record_replay_result_appends_one_row(mem_fs: dict[str, str]) -> None:
    path = Path("/fake/mem/replay_results.jsonl")
    report = replay("keep-all", [], split="tune", tree_source=_FakeTrees(frozenset()),
                    plans=[], rejections=[], history=[])
    record_replay_result(path, report, validator="keep-all", split="tune",
                         workspace_head_sha="h", recorded_at="now")
    rows = [json.loads(line) for line in mem_fs[str(path)].splitlines()]
    assert len(rows) == 1
    assert rows[0]["kind"] == "replay_result"
    assert rows[0]["workspace_head_sha"] == "h"
    assert rows[0]["result"]["validator"] == "keep-all"


def test_cutoff_for_modes() -> None:
    reviewed = _lp(_plan("a", "2026-09-01", reviewed_at="2026-09-09"), "REJECT")
    unreviewed = _lp(_plan("b", "2026-09-01"), "REJECT")
    assert cutoff_for(reviewed, "created_at") == "2026-09-01"
    assert cutoff_for(reviewed, "reviewed_at") == "2026-09-09"
    assert cutoff_for(unreviewed, "reviewed_at") == "2026-09-01"


SENTINEL = "LEAKED-SENTINEL"


@pytest.mark.parametrize("mode", ["created_at", "reviewed_at"])
def test_no_ledger_row_after_the_cutoff_reaches_a_validator(mode: str) -> None:
    """AC4: the leakage test."""
    target = _plan("target", "2026-09-10T00:00:00", status="rejected",
                   reviewed_at="2026-09-12T00:00:00", rejection_reason=SENTINEL)
    prior = _plan("prior", "2026-09-01T00:00:00", status="rejected",
                  reviewed_at="2026-09-20T00:00:00")
    future = _plan("future", "2026-09-15T00:00:00", title=SENTINEL)
    # Approved before the cut-off; its only history row (the merge) lands after.
    late = _plan("late", "2026-09-02T00:00:00", status="merged",
                 reviewed_at="2026-09-03T00:00:00")
    # Minted before history began: approved before the cut-off, its final
    # (post-cut-off) merge carries no timestamp of its own.
    legacy = _plan("legacy", "2026-09-02T00:00:00", status="merged",
                   reviewed_at="2026-09-03T00:00:00")
    # Minted before the cut-off but approved after it; its first history row
    # (a same-status Tend rewrite) reads from_status "approved" yet lands
    # after the cut-off, so the plan was still pending_review then.
    undecided = _plan("undecided", "2026-09-05T00:00:00", status="approved",
                      reviewed_at="2026-09-14T00:00:00")
    plans = [target, prior, future, late, legacy, undecided]
    rejections = [
        RejectionRecord(plan_id="prior", title="t", category="capability",
                        priority="capability", rejection_reason=SENTINEL,
                        timestamp="2026-09-20T00:00:00"),
        RejectionRecord(plan_id="target", title="t", category="capability",
                        priority="capability", rejection_reason=SENTINEL,
                        timestamp="2026-09-12T00:00:00"),
    ]
    history = [
        PlanStatusChange(timestamp="2026-09-01T00:00:00", plan_id="prior",
                         kind="refine", from_status="pending_review",
                         to_status="pending_review"),
        PlanStatusChange(timestamp="2026-09-20T00:00:00", plan_id="prior",
                         kind="status", from_status="pending_review",
                         to_status="rejected", reason=SENTINEL),
        PlanStatusChange(timestamp="2026-09-12T00:00:00", plan_id="target",
                         kind="status", from_status="pending_review",
                         to_status="rejected", reason=SENTINEL),
        PlanStatusChange(timestamp="2026-09-25T00:00:00", plan_id="late",
                         kind="status", from_status="approved",
                         to_status="merged", reason=SENTINEL),
        PlanStatusChange(timestamp="2026-09-26T00:00:00", plan_id="undecided",
                         kind="status", from_status="approved",
                         to_status="approved", reason=SENTINEL),
    ]
    seen: list[tuple[PlanDraft, ReplayContext]] = []

    def spy(draft: PlanDraft, ctx: ReplayContext) -> str:
        seen.append((draft, ctx))
        return "keep"

    corpus = [_lp(target, "REJECT")]
    with patch.dict(VALIDATORS, {"spy": spy}):
        replay("spy", corpus, split="tune", tree_source=MagicMock(),
               plans=plans, rejections=rejections, history=history,
               cutoff_mode=mode)  # type: ignore[arg-type]
    assert len(seen) == 1
    draft, ctx = seen[0]
    assert SENTINEL not in repr(draft)
    assert SENTINEL not in repr(ctx)
    assert [p.plan_id for p in ctx.prior_plans] == ["prior", "late", "legacy", "undecided"]
    assert ctx.prior_status == {
        "prior": "pending_review", "late": "approved", "legacy": "approved",
        "undecided": "pending_review",
    }
    assert ctx.prior_rejections == ()
    assert "target" not in ctx.prior_status


def test_cut_ledgers_keeps_prior_rows_before_cutoff() -> None:
    target = _plan("t", "2026-09-10")
    prior = _plan("p", "2026-09-01", status="merged", reviewed_at="2026-09-02")
    undated = _plan("u", "")
    rej = RejectionRecord(plan_id="x", title="t", category="capability",
                          priority="capability", rejection_reason="r",
                          timestamp="2026-09-03")
    ctx = cut_ledgers(draft_of(target), [target, prior, undated], [rej], {}, "2026-09-10")
    assert ctx.prior_status == {"p": "approved"}
    assert ctx.prior_rejections == (rej,)
    assert ctx.tree is None


def _refine_row(plan_id: str, timestamp: str) -> PlanStatusChange:
    return PlanStatusChange(timestamp=timestamp, plan_id=plan_id, kind="refine",
                            from_status="pending_review", to_status="pending_review")


@pytest.mark.parametrize("via", ["refined_at", "history"])
def test_target_refined_after_cutoff_is_not_scored(via: str) -> None:
    # A post-mint refine rewrote files_affected in place: scoring the final
    # draft would leak the reviewer-driven fix past the created_at cut-off.
    refined_at = "2026-09-06T00:00:00" if via == "refined_at" else None
    target = _plan("t", "2026-09-05T00:00:00", status="rejected",
                   reviewed_at="2026-09-07T00:00:00", refined_at=refined_at)
    history = [_refine_row("t", "2026-09-06T00:00:00")] if via == "history" else []
    lp = LabelledPlan(draft=draft_of(target), label="REJECT", mint_sha="sha1",
                      reviewed_at=target.reviewed_at, refined_at=target.refined_at)
    seen: list[str] = []

    def spy(draft: PlanDraft, ctx: ReplayContext) -> str:
        seen.append(draft.plan_id)
        return "keep"

    with patch.dict(VALIDATORS, {"spy": spy}):
        created = replay("spy", [lp], split="tune", tree_source=MagicMock(),
                         plans=[target], rejections=[], history=history,
                         cutoff_mode="created_at")
        reviewed = replay("spy", [lp], split="tune", tree_source=MagicMock(),
                          plans=[target], rejections=[], history=history)
    assert created.refined_after_cutoff == 1
    assert created.kept == {}
    # The refine precedes the review, so the reviewed_at cut-off sees it legitimately.
    assert reviewed.refined_after_cutoff == 0
    assert seen == ["t"]
    assert replay_payload(created)["refined_after_cutoff"] == 1
    assert "Refined after cut-off (not scored): 1" in render_replay(created)


def test_prior_refined_after_cutoff_is_withheld_but_keeps_status() -> None:
    target = _plan("t", "2026-09-10")
    stable = _plan("s", "2026-09-01")
    late_refine = _plan("r", "2026-09-02", refined_at="2026-09-11",
                        status="rejected", reviewed_at="2026-09-03")
    history_refine = _plan("h", "2026-09-02")
    history = plan_replay.index_history([_refine_row("h", "2026-09-12")])
    ctx = cut_ledgers(draft_of(target), [target, stable, late_refine, history_refine],
                      [], history, "2026-09-10")
    assert [p.plan_id for p in ctx.prior_plans] == ["s"]
    assert ctx.prior_plans_refined == 2
    assert ctx.prior_status == {"s": "pending_review", "r": "rejected", "h": "pending_review"}


def test_refine_before_cutoff_keeps_the_prior() -> None:
    prior = _plan("p", "2026-09-01", refined_at="2026-09-02")
    history = plan_replay.index_history([_refine_row("p", "2026-09-02")])
    ctx = cut_ledgers(draft_of(_plan("t", "2026-09-10")), [prior], [], history, "2026-09-10")
    assert [p.plan_id for p in ctx.prior_plans] == ["p"]
    assert ctx.prior_plans_refined == 0


def test_status_lookup_reads_only_the_plans_own_history() -> None:
    # Grouping once means each prior's status read sees its rows, not the ledger.
    rows = [_refine_row(pid, "2026-08-20") for pid in ("a", "b", "b", "c")]
    by_plan = plan_replay.index_history(rows)
    assert {pid: len(group) for pid, group in by_plan.items()} == {"a": 1, "b": 2, "c": 1}
    plans = [_plan(pid, "2026-09-01") for pid in ("a", "b", "c")]
    passed: list[list[str]] = []

    def spy_status(plan: EvolutionPlan, own: object, cutoff: str) -> str:
        passed.append([row.plan_id for row in own])  # type: ignore[attr-defined]
        return "pending_review"

    with patch.object(plan_replay, "status_as_of", spy_status):
        cut_ledgers(draft_of(_plan("t", "2026-09-10")), plans, [], by_plan, "2026-09-10")
    assert passed == [["a"], ["b", "b"], ["c"]]
