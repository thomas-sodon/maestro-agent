"""An abstention park row must not silence a later attempts-exhausted trip."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from maestro.evolution_fuel import (
    NEEDS_DECISION_LABEL,
    _already_tripped,
    _trip_or_reset,
    gap_parked_this_episode,
)

ABSTAIN_ROW = SimpleNamespace(
    content="gap-abstained #5: abstained at B1 (x)", timestamp="2026-10-14T12:00:00+00:00",
)
TRIP_ROW = SimpleNamespace(
    content="gap-tripwire #5: 3 plan attempt(s) spent", timestamp="2026-10-14T12:00:00+00:00",
)


def _journal(*rows: SimpleNamespace) -> MagicMock:
    journal = MagicMock()
    journal.read_events_by_type.return_value = list(rows)
    return journal


def _trip(journal: MagicMock, tracker: MagicMock) -> object:
    with patch("maestro.evolution_fuel._reset_point", return_value=None), \
         patch("maestro.evolution_fuel._episode_start", return_value=None):
        return _trip_or_reset(
            5, 3, [], retry_budget=1, max_attempts=3, tracker=tracker,
            journal=journal, store=MagicMock(), operators=frozenset(),
            own_login="bot", operator="Thomas",
        )[1]


def test_abstention_then_exhausted_attempts_still_trips() -> None:
    tracker = MagicMock()
    journal = _journal(ABSTAIN_ROW)
    assert _trip(journal, tracker) is True
    tracker.add_label.assert_called_once_with(5, NEEDS_DECISION_LABEL)
    tracker.comment.assert_called_once()
    trips = [c for c in journal.record_event.call_args_list
             if c.args[0].startswith("gap-tripwire #5: 3 plan attempt(s) spent")]
    assert len(trips) == 1


def test_prior_tripwire_row_still_relabels_silently() -> None:
    tracker = MagicMock()
    assert _trip(_journal(TRIP_ROW), tracker) == "relabelled"
    tracker.comment.assert_not_called()


def test_park_fence_counts_either_head() -> None:
    with patch("maestro.evolution_fuel._episode_start", return_value=None):
        assert gap_parked_this_episode(_journal(ABSTAIN_ROW), 5, store=MagicMock()) is True
        assert gap_parked_this_episode(_journal(TRIP_ROW), 5, store=MagicMock()) is True
        assert _already_tripped(_journal(ABSTAIN_ROW), 5, store=MagicMock()) is False
