"""An abstention-answering removal keeps the reset of an earlier answered trip."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from maestro.evolution_fuel import _prior_trip_stamp, _trip_or_reset

R2 = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
TRIP = SimpleNamespace(content="gap-tripwire #5: 3 spent", timestamp="2026-10-10T12:00:00+00:00")
ABSTAIN = SimpleNamespace(content="gap-abstained #5: no_plan", timestamp="2026-10-15T12:00:00+00:00")


def _journal(*rows: SimpleNamespace) -> MagicMock:
    journal = MagicMock()
    journal.read_events_by_type.return_value = list(rows)
    return journal


def test_trip_then_abstain_then_build_keeps_forgiven_attempts() -> None:
    tracker = MagicMock()
    counter = MagicMock(return_value=1)
    with patch("maestro.evolution_fuel._reset_point", return_value=R2), \
         patch("maestro.evolution_fuel._episode_start", return_value=None), \
         patch("maestro.evolution_fuel.count_gap_attempts", counter):
        result = _trip_or_reset(
            5, 4, [], retry_budget=1, max_attempts=3, tracker=tracker,
            journal=_journal(TRIP, ABSTAIN), store=MagicMock(),
            operators=frozenset(), own_login="bot", operator="Thomas",
        )
    assert result == (1, None)
    assert counter.call_args.kwargs["since"] == datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
    tracker.add_label.assert_not_called()


def test_prior_trip_stamp_edges() -> None:
    store = MagicMock()
    late = SimpleNamespace(content="gap-tripwire #5: x", timestamp="2026-10-25T00:00:00+00:00")
    bad = SimpleNamespace(content="gap-tripwire #5: x", timestamp="garbage")
    older = SimpleNamespace(content="gap-tripwire #5: x", timestamp="2026-10-01T00:00:00+00:00")
    with patch("maestro.evolution_fuel._episode_start", return_value=None):
        assert _prior_trip_stamp(_journal(ABSTAIN, late, bad), 5, R2, store=store) is None
        got = _prior_trip_stamp(_journal(TRIP, older), 5, R2, store=store)
        assert got == datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
    with patch("maestro.evolution_fuel._episode_start",
               return_value=datetime(2026, 10, 12, tzinfo=UTC)):
        assert _prior_trip_stamp(_journal(TRIP), 5, R2, store=store) is None
