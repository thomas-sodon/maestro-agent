"""Bounded label reads and the remaining trust cases (proposal 162, AC3/AC6/AC13)."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from maestro.evolution_fuel import classify_gap_trust, select_evolution_fuel
from tests.test_fuel_trust_sources import (
    BOT,
    BUDGET,
    NOW,
    OP,
    _issue,
    _journal,
    _select,
    _store,
    _tracker,
)


@pytest.mark.parametrize(
    ("trip", "reason"),
    [
        ("relabelled", "needs-decision"),
        ("unread", "reset-unread"),
        (True, "tripped"),
        (False, "exhausted"),
    ],
)
def test_no_label_read_past_the_tripwire_arms(trip: object, reason: str) -> None:
    with patch("maestro.evolution_fuel.count_gap_attempts", return_value=5), \
         patch("maestro.evolution_fuel._trip_or_reset", return_value=(5, trip)):
        sel, tracker = _select([_issue(2, BUDGET)], {2: BOT}, rows={2})
    assert sel.selected is None
    assert (2, reason) in sel.skipped
    assert tracker.label_actor.call_count == 0


def test_relabelled_gap_stays_parked() -> None:
    with patch("maestro.evolution_fuel.count_gap_attempts", return_value=5), \
         patch("maestro.evolution_fuel._trip_or_reset", return_value=(5, "relabelled")):
        sel, _ = _select([_issue(2, BUDGET)], {2: BOT}, rows={2})
    assert sel.parked_gaps == frozenset({2})


def test_no_label_read_past_the_owner_unresolved_arm() -> None:
    tracker = _tracker([_issue(2, BUDGET)], {2: BOT})
    with patch("maestro.evolution_fuel.count_gap_attempts", return_value=5):
        sel = select_evolution_fuel(
            NOW, tracker=tracker, store=_store({2}), operator_logins=[OP],
            journal=_journal(), plans=[], max_attempts=2, own_login="",
        )
    assert (2, "owner-unresolved") in sel.skipped
    assert tracker.label_actor.call_count == 0


def test_operator_opened_adds_no_post_skip_read() -> None:
    sel, tracker = _select([_issue(5, "need a thing", author=OP)], {5: "carol"})
    assert sel.selected.trust == "operator_opened"
    assert tracker.label_actor.call_count == 1  # the classify read alone


def test_mixed_actors_with_own_login_is_unverified() -> None:
    issue = _issue(5, "x", ["gap:maestro", "gap:capability"], author=OP)
    tracker = _tracker([issue], {})
    tracker.label_actor.side_effect = lambda number, label: (
        "carol" if label == "gap:maestro" else BOT
    )
    trust = classify_gap_trust(
        issue, tracker=tracker, store=_store(), operator_logins=[OP], own_login=BOT,
    )
    assert trust == "unverified"


@pytest.mark.parametrize("actor", ["github-actions[bot]", "app/some-labeler"])
def test_automation_actor_never_vouches(actor: str) -> None:
    issue = _issue(5, "x", author=OP)
    trust = classify_gap_trust(
        issue, tracker=_tracker([issue], {5: actor}), store=_store(),
        operator_logins=[OP], own_login=BOT,
    )
    assert trust == "unverified"


def test_unverified_event_is_an_audit_observation() -> None:
    journal = _journal()
    _select([_issue(7, "x", author="mallory")], {7: "mallory"}, journal=journal)
    calls = [
        c for c in journal.record_event.call_args_list
        if c.args[0].startswith("gap-unverified #7")
    ]
    assert len(calls) == 1
    assert calls[0].kwargs["entry_type"] == "audit_observation"
