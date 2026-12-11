"""The gap-unverified event names the authorship refusal (proposal 162)."""

from __future__ import annotations

from tests.test_fuel_trust_sources import BOT, OP, _issue, _journal, _select


def _heads(journal: object, number: int) -> list[str]:
    return [
        c.args[0] for c in journal.record_event.call_args_list  # type: ignore[attr-defined]
        if c.args[0].startswith(f"gap-unverified #{number}")
    ]


def test_operator_authored_refusal_names_the_label_actor() -> None:
    journal = _journal()
    _select([_issue(7, "x", author=OP.upper())], {7: BOT}, journal=journal)
    heads = _heads(journal, 7)
    assert len(heads) == 1
    assert "operator-authored but a gap label's latest actor" in heads[0]


def test_untrusted_author_keeps_the_plain_reason() -> None:
    journal = _journal()
    _select([_issue(7, "x", author="mallory")], {7: "mallory"}, journal=journal)
    heads = _heads(journal, 7)
    assert heads == [
        "gap-unverified #7: no operator label and no gap_opens row re-derives it"
    ]


def test_operator_authored_reason_names_an_unresolved_own_login() -> None:
    journal = _journal()
    _select([_issue(7, "x", author=OP)], {7: BOT}, journal=journal)
    assert "or the loop's own login is unresolved" in _heads(journal, 7)[0]
