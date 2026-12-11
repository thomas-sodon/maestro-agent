"""A needs-decision removal answering only an abstention park buys no attempts."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from maestro.evolution_fuel import _removal_answered_abstention, _trip_or_reset

REMOVED = datetime(2026, 10, 15, 12, 0, tzinfo=UTC)
ABSTAIN_ROW = SimpleNamespace(
    content="gap-abstained #5: abstained at B1 (x)", timestamp="2026-10-14T12:00:00+00:00",
)
TRIP_ROW = SimpleNamespace(
    content="gap-tripwire #5: 3 plan attempt(s) spent", timestamp="2026-10-14T12:00:00+00:00",
)
LATE_TRIP_ROW = SimpleNamespace(
    content="gap-tripwire #5: 3 plan attempt(s) spent", timestamp="2026-10-16T12:00:00+00:00",
)
BAD_STAMP_ROW = SimpleNamespace(content="gap-tripwire #5: x", timestamp="garbage")
EARLY_TRIP_ROW = SimpleNamespace(
    content="gap-tripwire #5: x", timestamp="2026-10-14T13:00:00+00:00",
)
LATE_ABSTAIN_ROW = SimpleNamespace(
    content="gap-abstained #5: x", timestamp="2026-10-14T11:00:00+00:00",
)


def _journal(*rows: SimpleNamespace) -> MagicMock:
    journal = MagicMock()
    journal.read_events_by_type.return_value = list(rows)
    return journal


def _run(journal: MagicMock, tracker: MagicMock) -> tuple[int, object]:
    with patch("maestro.evolution_fuel._reset_point", return_value=REMOVED), \
         patch("maestro.evolution_fuel._episode_start", return_value=None), \
         patch("maestro.evolution_fuel.count_gap_attempts", return_value=1):
        return _trip_or_reset(
            5, 3, [], retry_budget=1, max_attempts=3, tracker=tracker,
            journal=journal, store=MagicMock(), operators=frozenset(),
            own_login="bot", operator="Thomas",
        )


def test_abstention_build_reply_does_not_reset_attempts() -> None:
    tracker = MagicMock()
    attempts, tripped = _run(_journal(ABSTAIN_ROW), tracker)
    assert attempts == 3
    assert tripped is True
    tracker.comment.assert_called_once()


def test_tripwire_removal_still_resets_attempts() -> None:
    attempts, tripped = _run(_journal(ABSTAIN_ROW, EARLY_TRIP_ROW), MagicMock())
    assert attempts == 1
    assert tripped is None


def test_no_park_row_keeps_the_reset() -> None:
    attempts, tripped = _run(_journal(), MagicMock())
    assert attempts == 1
    assert tripped is None


def test_removal_answered_abstention_edges() -> None:
    store = MagicMock()
    answered = _removal_answered_abstention
    with patch("maestro.evolution_fuel._episode_start", return_value=None):
        assert answered(_journal(TRIP_ROW, ABSTAIN_ROW), 5, REMOVED, store=store) is True
        assert answered(_journal(ABSTAIN_ROW, LATE_TRIP_ROW), 5, REMOVED, store=store) is True
        assert answered(_journal(BAD_STAMP_ROW), 5, REMOVED, store=store) is False
        assert answered(_journal(LATE_ABSTAIN_ROW, EARLY_TRIP_ROW), 5, REMOVED, store=store) is False
    start = datetime(2026, 10, 1, tzinfo=UTC)
    old_abstain = SimpleNamespace(content="gap-abstained #5: x", timestamp="2026-09-01T00:00:00+00:00")
    with patch("maestro.evolution_fuel._episode_start", return_value=start):
        assert answered(_journal(old_abstain), 5, REMOVED, store=store) is False
