"""Costume-signature partials, lap delivery, handoff relapse, landing attribution,
refusal and base-advance races; split out of
``tests/test_remediation_tracker.py``.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from maestro.messaging import Message
from maestro.pr_remediation_state import Marker
from maestro.remediation_tracker import (
    BranchReachability,
    classify_branch_reachability,
    classify_landing_attribution,
    classify_lap_delivery,
    count_branch_resolved_partials,
    format_handoff_relapse,
    measure_confirmed_landing_rate,
    measure_handoff_relapse,
    measure_unwinnable_race_re_entries,
)
from tests.test_remediation_tracker import (
    _seed_history,
)

# ──────────────────────────────────────────────────────────────────────
# count_branch_resolved_partials tests — costume-signature counter
# ──────────────────────────────────────────────────────────────────────


def _branch_resolved_task(
    pr_number: int,
    *,
    outcome: str = "partial",
    marker: bool = True,
    marker_text: str | None = None,
) -> dict[str, object]:
    """Build a ``Remediate PR #<n>`` history record for the gate tests.

    When *marker_text* is given it is embedded verbatim as the summary's
    on-branch signature — used to exercise the ``DELIVERED_AWAITING_MERGE`` vs
    ``AWAITING_TEND_PUSH`` marker split (proposal 091). Otherwise, when *marker*
    is True the ``result_summary`` carries the documented "awaiting tend push"
    costume signature; when False it is a generic summary.
    """
    if marker_text is not None:
        summary = f"Resolved on branch, {marker_text}"
    else:
        summary = (
            "Resolved on branch, awaiting tend push"
            if marker
            else "Genuinely fixed and landed"
        )
    return {
        "goal": f"Remediate PR #{pr_number}: Fix things",
        "outcome": outcome,
        "result_summary": summary,
    }


class TestCountBranchResolvedPartials:
    """Pure counting of the agent's documented resolved-on-branch costume."""

    def test_zero_when_no_tasks(self) -> None:
        assert count_branch_resolved_partials([], 2531) == 0

    def test_zero_when_no_matching_pr(self) -> None:
        tasks = [_branch_resolved_task(2538)]
        assert count_branch_resolved_partials(tasks, 2531) == 0

    def test_counts_one(self) -> None:
        tasks = [_branch_resolved_task(2531)]
        assert count_branch_resolved_partials(tasks, 2531) == 1

    def test_counts_at_threshold(self) -> None:
        tasks = [_branch_resolved_task(2531), _branch_resolved_task(2531)]
        assert count_branch_resolved_partials(tasks, 2531) == 2

    def test_counts_above_threshold(self) -> None:
        tasks = [_branch_resolved_task(2531) for _ in range(4)]
        assert count_branch_resolved_partials(tasks, 2531) == 4

    def test_marker_absent_partials_excluded(self) -> None:
        # A ``partial`` lap without the costume marker is an honest partial,
        # not the costume — it must not be counted.
        tasks = [_branch_resolved_task(2531, marker=False)]
        assert count_branch_resolved_partials(tasks, 2531) == 0

    def test_non_partial_outcomes_excluded(self) -> None:
        # ``success`` and ``failed`` laps carrying the marker are the wrong
        # shape — only ``partial`` counts.
        tasks = [
            _branch_resolved_task(2531, outcome="success"),
            _branch_resolved_task(2531, outcome="failed"),
        ]
        assert count_branch_resolved_partials(tasks, 2531) == 0

    def test_marker_is_case_insensitive(self) -> None:
        tasks = [{
            "goal": "Remediate PR #2531: Fix things",
            "outcome": "partial",
            "result_summary": "RESOLVED ON BRANCH, AWAITING TEND PUSH",
        }]
        assert count_branch_resolved_partials(tasks, 2531) == 1

    def test_title_fallback_when_goal_absent(self) -> None:
        tasks = [{
            "title": "Remediate PR #2531: Fix things",
            "outcome": "partial",
            "result_summary": "Resolved on branch, awaiting tend push",
        }]
        assert count_branch_resolved_partials(tasks, 2531) == 1

    def test_record_without_goal_or_title_excluded(self) -> None:
        # Neither ``goal`` nor ``title`` present (or both non-string) — the
        # record is skipped without raising.
        tasks: list[dict[str, object]] = [
            {"outcome": "partial", "result_summary": "awaiting tend push"},
            {"goal": 123, "title": None, "outcome": "partial"},
        ]
        assert count_branch_resolved_partials(tasks, 2531) == 0

    def test_non_remediation_goal_excluded(self) -> None:
        tasks = [{
            "goal": "Build a new sensor",
            "outcome": "partial",
            "result_summary": "Resolved on branch, awaiting tend push",
        }]
        assert count_branch_resolved_partials(tasks, 2531) == 0

    def test_non_string_summary_excluded(self) -> None:
        tasks = [{
            "goal": "Remediate PR #2531: Fix things",
            "outcome": "partial",
            "result_summary": None,
        }]
        assert count_branch_resolved_partials(tasks, 2531) == 0

    def test_mixed_history_counts_only_matching(self) -> None:
        tasks = [
            _branch_resolved_task(2531),
            _branch_resolved_task(2538),
            _branch_resolved_task(2531, marker=False),
            _branch_resolved_task(2531, outcome="success"),
            _branch_resolved_task(2531),
        ]
        assert count_branch_resolved_partials(tasks, 2531) == 2

    def test_delivered_marker_not_counted(self) -> None:
        # A lap carrying DELIVERED_AWAITING_MERGE pushed successfully — it is
        # not the on-branch costume, so it must not count (proposal 091 step 7).
        tasks = [_branch_resolved_task(
            2531, marker_text=str(Marker.DELIVERED_AWAITING_MERGE),
        )]
        assert count_branch_resolved_partials(tasks, 2531) == 0

    def test_awaiting_tend_push_marker_still_counted(self) -> None:
        # The un-delivered AWAITING_TEND_PUSH costume still counts, so the
        # marker split narrows the count to genuinely-undelivered laps.
        tasks = [_branch_resolved_task(
            2531, marker_text=str(Marker.AWAITING_TEND_PUSH),
        )]
        assert count_branch_resolved_partials(tasks, 2531) == 1

    def test_push_unconfirmed_marker_still_counted(self) -> None:
        # A PUSH_UNCONFIRMED lap (proposal 099) is an undelivered on-branch
        # partial — the push exited 0 but origin never advanced — so it is the
        # same non-delivery as OWNED_PUSH_AVAILABLE and must arm the cheap
        # costume-signature brake rather than let a no-op-push lineage burn full
        # laps to the escalation budget.
        tasks = [_branch_resolved_task(
            2531, marker_text=str(Marker.PUSH_UNCONFIRMED),
        )]
        assert count_branch_resolved_partials(tasks, 2531) == 1


# ──────────────────────────────────────────────────────────────────────
# classify_lap_delivery —
# a delivered owed-head is not make-work (proposal 116)
# ──────────────────────────────────────────────────────────────────────


class TestClassifyLapDelivery:
    """DELIVERING/NULL classification of a finished remediation lap."""

    def test_delivered_marker_is_delivering(self) -> None:
        assert (
            classify_lap_delivery(str(Marker.DELIVERED_AWAITING_MERGE))
            == "DELIVERING"
        )

    @pytest.mark.parametrize(
        "marker",
        [
            Marker.AWAITING_TEND_PUSH,
            Marker.OWNED_PUSH_AVAILABLE,
            Marker.PUSH_UNCONFIRMED,
            Marker.MERGE_BLOCK,
            Marker.UNCOMMITTED_RED,
            Marker.COMMITTED_RED,
        ],
    )
    def test_non_delivery_markers_are_null(self, marker: Marker) -> None:
        # Every non-delivery push-family marker advanced no owed remote head.
        assert classify_lap_delivery(f"Lap done — {marker}") == "NULL"

    def test_no_marker_summary_is_null(self) -> None:
        assert classify_lap_delivery("Genuinely fixed and landed") == "NULL"

    def test_empty_summary_is_null(self) -> None:
        assert classify_lap_delivery("") == "NULL"

    def test_delivered_marker_is_case_insensitive(self) -> None:
        assert (
            classify_lap_delivery("DELIVERED TO PR, AWAITING REVIEW/MERGE")
            == "DELIVERING"
        )

    def test_no_filesystem_side_effects(self, mem_fs: dict[str, str]) -> None:
        # The classifier takes one string and performs no I/O: no file write, no
        # git/host/SDK call. With mem_fs active the in-memory filesystem must
        # stay untouched.
        before = dict(mem_fs)
        classify_lap_delivery(str(Marker.DELIVERED_AWAITING_MERGE))
        classify_lap_delivery("awaiting tend push")
        assert mem_fs == before


# ──────────────────────────────────────────────────────────────────────
# count_branch_resolved_partials — self-stamp exclusion (#2595)
# ──────────────────────────────────────────────────────────────────────


def _gate_stamp(pr_number: int, count: int = 2) -> dict[str, object]:
    """Build the exact stamp shape ``gate_branch_resolved`` records.

    Uses the real wording the gate writes so wording drift is caught
    by this test instead of silently re-poisoning the count.
    """
    finding = (
        f"[branch-resolved] PR #{pr_number} remediation skipped at zero SDK "
        f"cost on branch maestro/evolve/ep{pr_number} — {count} undelivered "
        f"Tend-clearable laps landed nothing on main; escalating instead of "
        f"re-lapping"
    )
    return {
        "goal": f"Remediate PR #{pr_number}: Fix things",
        "outcome": "partial",
        "result_summary": finding,
    }


class TestSelfStampExclusion:
    """Gate's own ``[branch-resolved]`` skip stamp must never count (#2595)."""

    def test_gate_stamp_contributes_zero(self) -> None:
        # Directly inverts the issue's verified repro (was ``== 1`` before fix).
        tasks = [_gate_stamp(2564)]
        assert count_branch_resolved_partials(tasks, 2564) == 0

    def test_gate_stamp_case_insensitive(self) -> None:
        stamp = _gate_stamp(2564)
        stamp["result_summary"] = str(stamp["result_summary"]).upper()
        assert count_branch_resolved_partials([stamp], 2564) == 0

    def test_gate_stamp_mixed_with_real_laps(self) -> None:
        # One real costume lap + one gate stamp → only the real lap counts.
        tasks = [_branch_resolved_task(2564), _gate_stamp(2564)]
        assert count_branch_resolved_partials(tasks, 2564) == 1

    def test_gate_stamp_does_not_raise_count_on_re_invocation(self) -> None:
        # Two real laps (threshold = 2) → gate fires, writes a stamp.
        # The stamp is in the window on the next invocation; count must
        # stay at 2 (the two real laps), not grow to 3.
        tasks = [
            _branch_resolved_task(2564),
            _branch_resolved_task(2564),
            _gate_stamp(2564, count=2),
        ]
        assert count_branch_resolved_partials(tasks, 2564) == 2


# ──────────────────────────────────────────────────────────────────────
# count_branch_resolved_partials — progress-aware discounting (#2595)
# ──────────────────────────────────────────────────────────────────────

_OLD_HEAD = "a" * 40
_NEW_HEAD = "b" * 40


def _stamped_task(
    pr_number: int, sha: str | None,
) -> dict[str, object]:
    """Costume lap with an optional ``pr_head_sha`` delivery watermark."""
    task = _branch_resolved_task(pr_number)
    task["pr_head_sha"] = sha
    return task


class TestProgressAwareDiscounting:
    """Laps whose resolution Tend already pushed must not count (#2595)."""

    def test_delivered_lap_not_counted(self) -> None:
        # Lap recorded at OLD_HEAD; current head has advanced → delivered.
        tasks = [_stamped_task(2564, _OLD_HEAD)]

        def is_delivered_old(sha: str) -> bool:
            return sha == _OLD_HEAD

        assert count_branch_resolved_partials(
            tasks, 2564, is_delivered=is_delivered_old,
        ) == 0

    def test_undelivered_lap_counted(self) -> None:
        # Lap recorded at the *current* head → not yet outrun by a Tend push.
        tasks = [_stamped_task(2564, _NEW_HEAD)]

        def is_delivered_not_new(sha: str) -> bool:
            return sha != _NEW_HEAD

        assert count_branch_resolved_partials(
            tasks, 2564, is_delivered=is_delivered_not_new,
        ) == 1

    def test_legacy_no_sha_counted(self) -> None:
        # No ``pr_head_sha`` field (old record) → keep counting.
        tasks = [_stamped_task(2564, None)]

        def is_delivered_always(_sha: str) -> bool:
            return True

        assert count_branch_resolved_partials(
            tasks, 2564, is_delivered=is_delivered_always,
        ) == 1

    def test_blank_sha_counted(self) -> None:
        # Empty string SHA (corrupt write path) → not delivered; keeps counting.
        tasks = [_stamped_task(2564, "")]

        def is_delivered_always2(_sha: str) -> bool:
            return True

        assert count_branch_resolved_partials(
            tasks, 2564, is_delivered=is_delivered_always2,
        ) == 1

    def test_mixed_delivered_and_undelivered(self) -> None:
        # Three laps: one delivered (SHA0), one undelivered (SHA1), one legacy.
        # Only the undelivered and legacy laps count (== 2).
        sha_delivered = "c" * 40
        sha_undelivered = "d" * 40
        tasks = [
            _stamped_task(2564, sha_delivered),
            _stamped_task(2564, sha_undelivered),
            _stamped_task(2564, None),
        ]

        def is_delivered(sha: str) -> bool:
            return sha == sha_delivered

        assert count_branch_resolved_partials(
            tasks, 2564, is_delivered=is_delivered,
        ) == 2

    def test_no_is_delivered_preserves_original_behavior(self) -> None:
        # Omitting is_delivered (the default) keeps all matching laps counting,
        # regardless of whether they have a sha — backward-compatible.
        tasks = [
            _stamped_task(2564, _OLD_HEAD),
            _stamped_task(2564, _NEW_HEAD),
            _stamped_task(2564, None),
        ]
        assert count_branch_resolved_partials(tasks, 2564) == 3

    def test_delivered_marker_uncounted_regardless_of_is_delivered(self) -> None:
        # The marker split is the WRITE-time classification: a
        # DELIVERED_AWAITING_MERGE lap is never a costume, so it is uncounted
        # even when is_delivered reports it undelivered — the predicate never
        # even sees it (proposal 091 step 7).
        delivered_lap = _branch_resolved_task(
            2564, marker_text=str(Marker.DELIVERED_AWAITING_MERGE),
        )
        delivered_lap["pr_head_sha"] = _NEW_HEAD

        def is_delivered_never(_sha: str) -> bool:
            return False

        assert count_branch_resolved_partials(
            [delivered_lap], 2564, is_delivered=is_delivered_never,
        ) == 0

    def test_legacy_awaiting_push_relies_on_is_delivered(self) -> None:
        # A pre-split legacy AWAITING_TEND_PUSH lap that WAS delivered is
        # discounted only by the is_delivered read-time backstop — the predicate
        # is what covers records written before the marker split existed.
        legacy_lap = _branch_resolved_task(
            2564, marker_text=str(Marker.AWAITING_TEND_PUSH),
        )
        legacy_lap["pr_head_sha"] = _OLD_HEAD

        def is_delivered_old(sha: str) -> bool:
            return sha == _OLD_HEAD

        assert count_branch_resolved_partials(
            [legacy_lap], 2564, is_delivered=is_delivered_old,
        ) == 0


# ──────────────────────────────────────────────────────────────────────
# measure_handoff_relapse / format_handoff_relapse tests
# ──────────────────────────────────────────────────────────────────────


def _handoff_msg(pr: int, head: str = "abc12345def") -> Message:
    """Build a delivered escalation_bridge handoff message for *pr*.

    Mirrors ``escalation_bridge._message_id`` (``handoff-<pr>-<head_tag>``);
    the id is the structural signature the relapse sensor keys on.
    """
    head_tag = head[:8] if head else "nohead"
    return Message(
        message_id=f"handoff-{pr}-{head_tag}",
        timestamp="2026-06-13T00:00:00+00:00",
        sender="maestro",
        content=f"Handoff — PR #{pr} carries an implemented cure ...",
        message_type="question",
    )


def _task(
    *,
    goal: str | None = None,
    result_summary: str | None = None,
    title: str | None = None,
    timestamp: str | None = "2026-06-13T10:00:00+00:00",
) -> dict[str, object]:
    """Build a task-history record with optional goal/summary/title/timestamp.

    The default *timestamp* (10:00 UTC) is strictly after :func:`_handoff_msg`'s
    default delivery time (00:00 UTC), so a relapse is counted unless a test
    overrides the ordering. Passing ``timestamp=None`` omits the field.
    """
    record: dict[str, object] = {}
    if goal is not None:
        record["goal"] = goal
    if result_summary is not None:
        record["result_summary"] = result_summary
    if title is not None:
        record["title"] = title
    if timestamp is not None:
        record["timestamp"] = timestamp
    return record


class TestMeasureHandoffRelapse:
    """The mirror: re-engaging a lineage already handed off to Thomas."""

    def test_relapse_after_delivered_handoff_counts_one(self) -> None:
        # A #2579 task following a delivered handoff for #2579 is one relapse.
        tasks = [_task(result_summary="Re-read PR #2579 merge blocker again")]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {2579: 1}

    def test_no_prior_handoff_counts_zero(self) -> None:
        # Same task, but no handoff was ever delivered → no relapse.
        tasks = [_task(result_summary="Re-read PR #2579 merge blocker again")]
        assert measure_handoff_relapse(tasks, [], 50) == {}

    def test_title_reference_counts(self) -> None:
        # The lineage reference may live in the title rather than the summary.
        tasks = [_task(title="Remediate PR #2579: resolve conflicts")]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {2579: 1}

    def test_goal_reference_counts(self) -> None:
        # Remediation tasks carry their #NNNN deterministically in ``goal``
        # (``Remediate PR #<n>: ...``); a free-form summary that omits the
        # number must not hide the relapse.
        tasks = [_task(goal="Remediate PR #2579: redo", result_summary="done")]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {2579: 1}

    def test_unrelated_lineage_not_counted(self) -> None:
        # A handoff exists for #2579, but the task references a different PR.
        tasks = [_task(result_summary="Working on PR #1234")]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {}

    def test_non_handoff_messages_ignored(self) -> None:
        # An ordinary maestro message that happens to name #2579 is not a
        # delivered handoff, so re-engaging #2579 is not a relapse.
        tasks = [_task(result_summary="Re-read PR #2579")]
        other = Message(
            message_id="note-1",
            timestamp="2026-06-13T00:00:00+00:00",
            sender="maestro",
            content="Some thought about PR #2579",
            message_type="info",
        )
        assert measure_handoff_relapse(tasks, [other], 50) == {}

    def test_multiple_relapses_accumulate(self) -> None:
        # Two recent tasks each re-engage the handed-off lineage → count 2.
        tasks = [
            _task(result_summary="Re-read PR #2579 again"),
            _task(title="Remediate PR #2579: still conflicting"),
        ]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {2579: 2}

    def test_window_bounds_scan(self) -> None:
        # Only the trailing ``n`` tasks are scanned; an older relapse drops off.
        tasks = [
            _task(result_summary="Old relapse on PR #2579"),
            _task(result_summary="Newer unrelated task"),
        ]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 1) == {}

    def test_nonpositive_window_returns_empty(self) -> None:
        tasks = [_task(result_summary="Re-read PR #2579")]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 0) == {}

    def test_sorted_ascending(self) -> None:
        tasks = [
            _task(result_summary="PR #2591 redux"),
            _task(result_summary="PR #2579 redux"),
        ]
        messages = [_handoff_msg(2579), _handoff_msg(2591)]
        result = measure_handoff_relapse(tasks, messages, 50)
        assert list(result.keys()) == [2579, 2591]

    def test_task_before_handoff_not_counted(self) -> None:
        # A lap that PRECEDED the handoff (it is what triggered it) references
        # the lineage but is not a relapse — relapse is re-engagement *after*
        # standing down. Handoff at 05:00; this task at 02:00.
        tasks = [
            _task(
                result_summary="Remediation lap on PR #2579",
                timestamp="2026-06-13T02:00:00+00:00",
            ),
        ]
        messages = [_handoff_msg(2579, head="head0500")]
        # Handoff default time is 00:00; override to 05:00 so the task precedes.
        messages[0].timestamp = "2026-06-13T05:00:00+00:00"
        assert measure_handoff_relapse(tasks, messages, 50) == {}

    def test_task_after_handoff_counted(self) -> None:
        # The mirror image of the precedence test: same lineage, but the task
        # post-dates the handoff → a genuine relapse.
        tasks = [
            _task(
                result_summary="Re-read PR #2579 again",
                timestamp="2026-06-13T08:00:00+00:00",
            ),
        ]
        messages = [_handoff_msg(2579)]
        messages[0].timestamp = "2026-06-13T05:00:00+00:00"
        assert measure_handoff_relapse(tasks, messages, 50) == {2579: 1}

    def test_naive_task_timestamp_treated_as_utc(self) -> None:
        # A naive task timestamp (no offset) compares safely against the
        # offset-aware handoff time, read as UTC.
        tasks = [
            _task(
                result_summary="Re-read PR #2579",
                timestamp="2026-06-13T10:00:00",
            ),
        ]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {2579: 1}

    def test_task_without_timestamp_skipped(self) -> None:
        # No timestamp → cannot be placed after the handoff → not counted.
        tasks = [_task(result_summary="Re-read PR #2579", timestamp=None)]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {}

    def test_task_with_malformed_timestamp_skipped(self) -> None:
        # Unparseable timestamp → skipped, never crashes the scan.
        tasks = [_task(result_summary="Re-read PR #2579", timestamp="bad")]
        messages = [_handoff_msg(2579)]
        assert measure_handoff_relapse(tasks, messages, 50) == {}

    def test_handoff_with_malformed_timestamp_ignored(self) -> None:
        # A handoff whose timestamp is unparseable yields no delivery boundary,
        # so nothing can relapse against it.
        tasks = [_task(result_summary="Re-read PR #2579")]
        msg = _handoff_msg(2579)
        msg.timestamp = "not-a-date"
        assert measure_handoff_relapse(tasks, [msg], 50) == {}

    def test_earliest_handoff_time_is_the_boundary(self) -> None:
        # Two handoffs for the same PR (different heads) at 05:00 then 02:00;
        # the earliest (02:00) is the boundary. A task at 03:00 is after the
        # first knock and counts — proving the min-time selection.
        tasks = [
            _task(
                result_summary="Re-read PR #2579",
                timestamp="2026-06-13T03:00:00+00:00",
            ),
        ]
        late = _handoff_msg(2579, head="late0500")
        late.timestamp = "2026-06-13T05:00:00+00:00"
        early = _handoff_msg(2579, head="erly0200")
        early.timestamp = "2026-06-13T02:00:00+00:00"
        # Processed late-then-early so the ``< existing`` branch updates.
        assert measure_handoff_relapse(tasks, [late, early], 50) == {2579: 1}

    def test_no_filesystem_or_message_side_effects(
        self, mem_fs: dict[str, str],
    ) -> None:
        # The sensor takes in-memory lists and performs no I/O: no file write,
        # no task minting, no message emission. With mem_fs active the
        # in-memory filesystem must stay untouched.
        before = dict(mem_fs)
        tasks = [_task(result_summary="Re-read PR #2579")]
        messages = [_handoff_msg(2579)]
        measure_handoff_relapse(tasks, messages, 50)
        format_handoff_relapse(tasks, messages, 50)
        assert mem_fs == before


class TestFormatHandoffRelapse:
    """Rendering of the HANDOFF-RELAPSE contemplation line."""

    def test_renders_line_when_relapse(self) -> None:
        tasks = [_task(result_summary="Re-read PR #2579 again")]
        messages = [_handoff_msg(2579)]
        line = format_handoff_relapse(tasks, messages, 50)
        assert line.startswith("HANDOFF-RELAPSE:")
        assert "#2579 (x1)" in line

    def test_empty_when_no_relapse(self) -> None:
        tasks = [_task(result_summary="Unrelated work")]
        messages = [_handoff_msg(2579)]
        assert format_handoff_relapse(tasks, messages, 50) == ""


# ──────────────────────────────────────────────────────────────────────
# classify_landing_attribution / measure_confirmed_landing_rate tests
# ──────────────────────────────────────────────────────────────────────


def test_landing_success_outcomes_subset_of_task_outcome() -> None:
    """_LANDING_SUCCESS_OUTCOMES must never drift from the canonical TaskOutcome."""
    from typing import get_args

    from maestro.remediation_tracker import _LANDING_SUCCESS_OUTCOMES
    from maestro.types import TaskOutcome

    assert _LANDING_SUCCESS_OUTCOMES.issubset(set(get_args(TaskOutcome)))


class TestClassifyLandingAttribution:
    """CAUSED / CONFIRMED / NA attribution of a success task's landing."""

    def test_caused_when_task_merged_origin_main(self) -> None:
        task = {
            "outcome": "success",
            "result_summary": "Merged origin/main into the branch and "
            "resolved the conflict, committed the fix on-branch.",
        }
        assert classify_landing_attribution(task) == "CAUSED"

    def test_confirmed_when_already_merged(self) -> None:
        task = {
            "outcome": "success",
            "result_summary": "PR was already merged before this task; "
            "git-merge-truth shows merged. Nothing to do.",
        }
        assert classify_landing_attribution(task) == "CONFIRMED"

    def test_confirmed_wins_when_both_markers_present(self) -> None:
        # A summary that both says 'already merged' and uses merge/commit words
        # must read CONFIRMED — never over-claim CAUSED (the disease this
        # sensor exists to expose).
        task = {
            "outcome": "success",
            "result_summary": "Already merged; I would have merged origin/main "
            "but it was unnecessary.",
        }
        assert classify_landing_attribution(task) == "CONFIRMED"

    def test_na_when_outcome_not_success(self) -> None:
        task = {
            "outcome": "partial",
            "result_summary": "Merged origin/main into the branch.",
        }
        assert classify_landing_attribution(task) == "NA"

    def test_na_when_no_marker(self) -> None:
        task = {
            "outcome": "success",
            "result_summary": "Refactored the helper and added type hints.",
        }
        assert classify_landing_attribution(task) == "NA"

    def test_na_when_summary_missing_or_blank(self) -> None:
        assert classify_landing_attribution({"outcome": "success"}) == "NA"
        assert classify_landing_attribution(
            {"outcome": "success", "result_summary": "   "},
        ) == "NA"

    def test_na_when_summary_not_string(self) -> None:
        task = {"outcome": "success", "result_summary": 123}
        assert classify_landing_attribution(task) == "NA"

    def test_case_insensitive(self) -> None:
        task = {
            "outcome": "success",
            "result_summary": "ALREADY MERGED into main per git.",
        }
        assert classify_landing_attribution(task) == "CONFIRMED"


class TestMeasureConfirmedLandingRate:
    """Confirmed-vs-caused ratio arithmetic over recent task history."""

    def test_mixed_history_ratio(self, mem_fs: dict[str, str]) -> None:
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"outcome": "success",
             "result_summary": "Merged origin/main and resolved the conflict."},
            {"outcome": "success",
             "result_summary": "Already merged before this task."},
            {"outcome": "success",
             "result_summary": "git shows merged; confirmed merged."},
            {"outcome": "success",
             "result_summary": "Refactored helpers, no landing claim."},
            {"outcome": "failed",
             "result_summary": "Already merged — but failed, excluded."},
        ])
        result = measure_confirmed_landing_rate(data_dir, n=0)
        assert result["caused"] == 1
        assert result["confirmed"] == 2
        assert result["total"] == 3
        assert result["confirmed_rate"] == 2 / 3

    def test_empty_denominator_when_no_history(
        self, mem_fs: dict[str, str],
    ) -> None:
        data_dir = Path("/fake/data")
        result = measure_confirmed_landing_rate(data_dir, n=0)
        assert result["caused"] == 0
        assert result["confirmed"] == 0
        assert result["total"] == 0
        assert result["confirmed_rate"] == 0.0

    def test_all_na_yields_zero_rate(self, mem_fs: dict[str, str]) -> None:
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"outcome": "success", "result_summary": "Refactored a module."},
            {"outcome": "partial", "result_summary": "Already merged."},
        ])
        result = measure_confirmed_landing_rate(data_dir, n=0)
        assert result["total"] == 0
        assert result["confirmed_rate"] == 0.0

    def test_window_limits_scan(self, mem_fs: dict[str, str]) -> None:
        data_dir = Path("/fake/data")
        _seed_history(mem_fs, data_dir, [
            {"outcome": "success",
             "result_summary": "Merged origin/main into branch."},
            {"outcome": "success",
             "result_summary": "Already merged before this task."},
        ])
        # Only the last record is in-window.
        result = measure_confirmed_landing_rate(data_dir, n=1)
        assert result["caused"] == 0
        assert result["confirmed"] == 1
        assert result["total"] == 1


# ──────────────────────────────────────────────────────────────────────
# measure_base_advance_races / format_base_advance_races — base-advance
# re-entry convergence sensor (proposal 099)
# ──────────────────────────────────────────────────────────────────────


def _race_lap(
    pr: int | None,
    base: object,
    *,
    outcome: str = "partial",
) -> dict[str, object]:
    """A remediation lap carrying only the fields the race sensor reads.

    *pr* ``None`` builds a non-remediation goal (no PR number); *base* is written
    verbatim as ``base_head_sha`` so a test can pass a non-string or empty value
    to exercise the missing-watermark path.
    """
    goal = (
        f"Remediate PR #{pr}: resolve conflict"
        if pr is not None
        else "Build a sensor"
    )
    return {"goal": goal, "outcome": outcome, "base_head_sha": base}


# The base-advance sensor's merged-set read moved behind a
# ``SettledVerdictsBackend`` (proposal 106). These thin wrappers bind the
# production-default :class:`JsonlSettledVerdictsLedger` over the shared test
# ``data_dir``, so the ``mem_fs`` bodies below keep exercising the real sensor
# through its flag-off JSONL path without threading a backend at every call site.


class TestMeasureBaseAdvanceRaces:
    """Race-run-vs-race-won matrix over (base moved?, landed?)."""

    _DIR = Path("/fake/data")


class TestFormatBaseAdvanceRaces:
    """The BASE-ADVANCE-RACES line renders above the floor, omits below it."""

    _DIR = Path("/fake/data")


class TestMeasureUnwinnableRaceReEntries:
    """Per-PR base-advance re-entry counter (proposal 099 step 8).

    The count depends **only** on base movement (never head), reads no ledger,
    and mirrors ``measure_base_advance_races``'s per-lineage base walk.
    """

    def test_counts_each_base_move(self) -> None:
        # Three distinct bases in order → two transitions → count 2.
        tasks = [
            _race_lap(100, "a" * 40),
            _race_lap(100, "b" * 40),
            _race_lap(100, "c" * 40),
        ]
        assert measure_unwinnable_race_re_entries(tasks) == {100: 2}

    def test_stable_base_is_zero(self) -> None:
        # Same base across every lap → the race was never re-entered.
        tasks = [_race_lap(101, "a" * 40) for _ in range(4)]
        assert measure_unwinnable_race_re_entries(tasks) == {101: 0}

    def test_single_lap_is_zero(self) -> None:
        # A lineage with one lap has no prior base to move from.
        assert measure_unwinnable_race_re_entries([_race_lap(102, "a" * 40)]) == {
            102: 0,
        }

    def test_head_movement_is_irrelevant_only_base_counts(self) -> None:
        # (head moved?, base moved?) matrix: the counter reads base_head_sha
        # alone, so a moving pr_head_sha over a *stable* base still counts 0,
        # while a stable head over a *moving* base counts the base moves.
        stable_base_moving_head = [
            {"goal": "Remediate PR #103: fix", "base_head_sha": "a" * 40,
             "pr_head_sha": "h1"},
            {"goal": "Remediate PR #103: fix", "base_head_sha": "a" * 40,
             "pr_head_sha": "h2"},
        ]
        moving_base_stable_head = [
            {"goal": "Remediate PR #104: fix", "base_head_sha": "a" * 40,
             "pr_head_sha": "h1"},
            {"goal": "Remediate PR #104: fix", "base_head_sha": "b" * 40,
             "pr_head_sha": "h1"},
        ]
        assert measure_unwinnable_race_re_entries(stable_base_moving_head) == {
            103: 0,
        }
        assert measure_unwinnable_race_re_entries(moving_base_stable_head) == {
            104: 1,
        }

    def test_missing_base_lap_is_transparent(self) -> None:
        # A legacy/None/empty/non-string base carries no watermark: it neither
        # counts nor resets, so A → gap → A stays a single stable base (count 0).
        tasks = [
            _race_lap(105, "a" * 40),
            _race_lap(105, None),
            _race_lap(105, ""),
            _race_lap(105, 123),
            _race_lap(105, "a" * 40),
        ]
        assert measure_unwinnable_race_re_entries(tasks) == {105: 0}

    def test_gap_between_differing_bases_still_counts(self) -> None:
        # A → (missing) → B: the gap is transparent and B differs from the last
        # base that carried a watermark, so it counts one re-entry.
        tasks = [
            _race_lap(106, "a" * 40),
            _race_lap(106, None),
            _race_lap(106, "b" * 40),
        ]
        assert measure_unwinnable_race_re_entries(tasks) == {106: 1}

    def test_per_pr_isolation_and_non_remediation_ignored(self) -> None:
        # Distinct PR lineages are counted independently; a non-remediation goal
        # (no PR number) and a non-string goal are skipped entirely.
        tasks: list[dict[str, object]] = [
            _race_lap(None, "a" * 40),
            {"goal": None, "base_head_sha": "b" * 40},
            _race_lap(200, "a" * 40),
            _race_lap(201, "x" * 40),
            _race_lap(200, "b" * 40),
            _race_lap(201, "x" * 40),
            _race_lap(200, "c" * 40),
        ]
        assert measure_unwinnable_race_re_entries(tasks) == {200: 2, 201: 0}

    def test_empty_history_is_empty_mapping(self) -> None:
        assert measure_unwinnable_race_re_entries([]) == {}


# ──────────────────────────────────────────────────────────────────────
# Branch-reachability classifier tests
# ──────────────────────────────────────────────────────────────────────


class TestClassifyBranchReachability:
    """The pure ahead_count → owned-vs-external boundary classifier."""

    def test_zero_is_external(self) -> None:
        # No local commit off origin — nothing to push, so genuinely external.
        assert classify_branch_reachability(0) is BranchReachability.EXTERNAL

    @pytest.mark.parametrize("ahead", [1, 2, 5, 99])
    def test_positive_is_owned_ahead(self, ahead: int) -> None:
        # One or more commits absent from every origin ref — a pushable act.
        assert (
            classify_branch_reachability(ahead)
            is BranchReachability.OWNED_AHEAD
        )
