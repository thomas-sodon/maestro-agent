"""The Decisions tab's open-ask fold (``maestro/gap_decision_inbox.py``)."""

from __future__ import annotations

import functools
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from maestro.evolution_fuel import (
    GapDecision,
    apply_gap_decision,
    closed_decision_question_id,
    format_gap_decision_ask,
    format_gap_decision_followup,
    gap_decision_closed_row,
    gap_decision_note,
    is_gap_decision_ask,
    parse_gap_decision_reply,
)
from maestro.gap_decision_inbox import OpenGapDecision, open_gap_decisions
from maestro.journal import Journal
from maestro.messaging import Message

REPO = "o/r"


def _ask(mid: str, number: int, stamp: str = "2026-12-07T00:00:00+00:00") -> Message:
    return Message(
        message_id=mid, timestamp=stamp, sender="maestro",
        content=format_gap_decision_ask(number, f"https://github.com/{REPO}/issues/{number}"),
        message_type="question",
    )


def _followup(mid: str, number: int) -> Message:
    return Message(
        message_id=mid, timestamp="2026-12-07T01:00:00+00:00", sender="maestro",
        content=format_gap_decision_followup(number, "Reply with build or park."),
        message_type="question",
    )


def _reply(mid: str, to: str, text: str, *, read: bool = False) -> Message:
    return Message(
        message_id=mid, timestamp="2026-12-07T02:00:00+00:00", sender="thomas",
        content=text, message_type="answer", reply_to=to, read=read,
    )


def _applied(*calls: tuple[int, GapDecision, str], removed: bool = True) -> list[str]:
    """The rows the real applier journals, read back from a mem_fs Journal."""
    tracker = MagicMock()
    tracker.remove_label.return_value = removed
    journal = Journal(Path("/fake/inbox"))
    for number, decision, reply_id in calls:
        apply_gap_decision(tracker, journal, number, decision, reply_id=reply_id)
    return [e.content for e in journal.read_events_by_type("audit_observation")]


def test_open_ask_is_listed() -> None:
    (row,) = open_gap_decisions([_ask("q1", 7)], lambda: [], repo=REPO)
    assert row == OpenGapDecision(
        issue_number=7, question_id="q1", asked_at="2026-12-07T00:00:00+00:00",
        question=_ask("q1", 7).content,
        issue_url="https://github.com/o/r/issues/7", pending=False,
    )


@pytest.mark.parametrize("decision", ["build", "park"])
def test_applied_decision_closes(mem_fs: dict[str, str], decision: GapDecision) -> None:
    messages = [_ask("q1", 7), _reply("r1", "q1", decision, read=True)]
    assert open_gap_decisions(messages, lambda: _applied((7, decision, "r1")), repo=REPO) == []


def test_failed_build_stays_open(mem_fs: dict[str, str]) -> None:
    messages = [_ask("q1", 7), _reply("r1", "q1", "build", read=True), _followup("q2", 7)]
    rows = functools.partial(_applied, (7, "build", "r1"), removed=False)
    (row,) = open_gap_decisions(messages, rows, repo=REPO)
    assert row.question_id == "q2"
    assert row.pending is False


def test_drop_leaves_the_followup_as_the_latest_question(mem_fs: dict[str, str]) -> None:
    messages = [_ask("q1", 7), _reply("r1", "q1", "drop", read=True), _followup("q2", 7)]
    (row,) = open_gap_decisions(messages, lambda: _applied((7, "drop", "r1")), repo=REPO)
    assert row.question_id == "q2"


@pytest.mark.parametrize("word", ["build", "park", "buy"])
def test_unread_reply_is_pending(word: str) -> None:
    messages = [_ask("q1", 7), _reply("r1", "q1", f"{word}: split it")]
    (row,) = open_gap_decisions(messages, lambda: [], repo=REPO)
    assert row.pending is True


def test_read_but_unapplied_is_not_pending() -> None:
    messages = [_ask("q1", 7), _reply("r1", "q1", "build", read=True)]
    (row,) = open_gap_decisions(messages, lambda: [], repo=REPO)
    assert row.pending is False


def test_unparseable_reply_is_not_pending() -> None:
    messages = [_ask("q1", 7), _reply("r1", "q1", "thanks"), _reply("r2", "q1", "drop")]
    (row,) = open_gap_decisions(messages, lambda: [], repo=REPO)
    assert row.pending is False


def test_reply_threaded_elsewhere_is_not_pending() -> None:
    messages = [_ask("q1", 7), _reply("r1", "other", "build")]
    (row,) = open_gap_decisions(messages, lambda: [], repo=REPO)
    assert row.pending is False


def test_repeat_question_uses_the_latest_question_id() -> None:
    messages = [_ask("q1", 7), _followup("q2", 7)]
    (row,) = open_gap_decisions(messages, lambda: [], repo=REPO)
    assert row.question_id == "q2"
    assert row.asked_at == "2026-12-07T01:00:00+00:00"


def test_reply_to_an_older_question_after_a_followup_is_answered(mem_fs: dict[str, str]) -> None:
    messages = [_ask("q1", 7), _followup("q2", 7), _reply("r1", "q1", "park", read=True)]
    assert open_gap_decisions(messages, lambda: _applied((7, "park", "r1")), repo=REPO) == []


def test_retrip_after_an_applied_build_reopens(mem_fs: dict[str, str]) -> None:
    messages = [
        _ask("q1", 7), _reply("r1", "q1", "build", read=True), _ask("q3", 7),
    ]
    (row,) = open_gap_decisions(messages, lambda: _applied((7, "build", "r1")), repo=REPO)
    assert row.question_id == "q3"


def test_applied_row_on_another_gap_does_not_close(mem_fs: dict[str, str]) -> None:
    messages = [_ask("q1", 7), _reply("r1", "q1", "build", read=True)]
    (row,) = open_gap_decisions(messages, lambda: _applied((70, "build", "r1")), repo=REPO)
    assert row.issue_number == 7


def test_multiple_gaps_newest_asked_first() -> None:
    messages = [_ask("q1", 7), _ask("q2", 9), _followup("q3", 7)]
    rows = open_gap_decisions(messages, lambda: [], repo=REPO)
    assert [r.issue_number for r in rows] == [7, 9]


def test_no_repo_gives_a_null_url() -> None:
    (row,) = open_gap_decisions([_ask("q1", 7)], lambda: [], repo="")
    assert row.issue_url is None


def test_unmarked_questions_are_ignored() -> None:
    messages = [
        Message(
            message_id="q1", timestamp="t", sender="maestro",
            content="Should I refactor?", message_type="question",
        ),
        Message(
            message_id="t1", timestamp="t", sender="thomas",
            content="[gap-decision #7] spoofed", message_type="instruction",
        ),
    ]
    audit_rows = MagicMock(return_value=[])
    assert open_gap_decisions(messages, audit_rows, repo=REPO) == []
    audit_rows.assert_not_called()


@pytest.mark.parametrize(
    ("decision", "note"),
    [("build", ""), ("build", "split it by subcommand"), ("park", ""), ("park", "we license X")],
)
def test_panel_reply_round_trips_through_real_parser(decision: str, note: str) -> None:
    """The content index.js posts (``note ? `${d}: ${note}` : d``) parses back."""
    content = f"{decision}: {note}" if note else decision
    assert parse_gap_decision_reply(content) == decision
    assert gap_decision_note(content) == note


def test_an_unanswered_ask_reads_the_journal_once() -> None:
    """A closed row needs no reply, so an unanswered ask still reads the journal."""
    audit_rows = MagicMock(return_value=[])
    (row,) = open_gap_decisions([_ask("q1", 7)], audit_rows, repo=REPO)
    assert row.question_id == "q1"
    audit_rows.assert_called_once()


def test_applied_reply_before_a_drain_followup_is_answered(mem_fs: dict[str, str]) -> None:
    """Review 4829146760: 'drop' then 'build' to q1, drained after the follow-up q2."""
    messages = [
        _ask("q1", 7), _reply("r1", "q1", "drop", read=True),
        _reply("r2", "q1", "build", read=True), _followup("q2", 7),
    ]
    rows = functools.partial(_applied, (7, "drop", "r1"), (7, "build", "r2"))
    assert open_gap_decisions(messages, rows, repo=REPO) == []


def test_followup_only_gap_anchors_on_its_first_question(mem_fs: dict[str, str]) -> None:
    messages = [_followup("q1", 7), _reply("r1", "q1", "park", read=True), _followup("q2", 7)]
    assert open_gap_decisions(messages, lambda: _applied((7, "park", "r1")), repo=REPO) == []


def test_applied_reply_from_an_earlier_episode_does_not_answer(mem_fs: dict[str, str]) -> None:
    messages = [
        _ask("q1", 7), _reply("r1", "q1", "build", read=True), _followup("q2", 7),
        _ask("q3", 7),
    ]
    (row,) = open_gap_decisions(messages, lambda: _applied((7, "build", "r1")), repo=REPO)
    assert row.question_id == "q3"


@pytest.mark.parametrize("closed_ask", ["q1", "q2"])
def test_closed_gap_is_withdrawn(closed_ask: str) -> None:
    """Review 4829146742: a drop or resolve the loop journalled leaves the tab."""
    messages = [_ask("q1", 7), _followup("q2", 7)]
    rows = [gap_decision_closed_row(7, closed_ask)]
    assert open_gap_decisions(messages, lambda: rows, repo=REPO) == []


def test_closed_row_from_an_earlier_episode_does_not_withdraw() -> None:
    messages = [_ask("q1", 7), _ask("q3", 7)]
    rows = [gap_decision_closed_row(7, "q1"), gap_decision_closed_row(70, "q3")]
    (row,) = open_gap_decisions(messages, lambda: rows, repo=REPO)
    assert row.question_id == "q3"


def test_closed_row_parser_rejects_malformed_rows() -> None:
    assert closed_decision_question_id(gap_decision_closed_row(7, "q1"), 7) == "q1"
    assert closed_decision_question_id(gap_decision_closed_row(7, "q1"), 70) is None
    assert closed_decision_question_id("gap-decision-closed #7: (ask q1", 7) is None
    assert closed_decision_question_id("gap-decision-closed #7: (ask )", 7) is None


def test_followup_is_not_an_original_ask() -> None:
    assert is_gap_decision_ask(_ask("q1", 7).content) is True
    assert is_gap_decision_ask(_followup("q1", 7).content) is False
    assert is_gap_decision_ask("no marker") is False


def test_legacy_buy_row_still_answers_the_gap() -> None:
    """A 'buy' row persisted before the park rename still answers its reply."""
    legacy = (
        "gap-decision #7: buy (reply r1) — stays parked until its opener's "
        "closer closes it"
    )
    messages = [_ask("q1", 7), _reply("r1", "q1", "buy", read=True)]
    assert open_gap_decisions(messages, lambda: [legacy], repo=REPO) == []
