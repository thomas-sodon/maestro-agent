"""Answer-head parsing of ``plan_lineage.missing_answers`` (grouped and bulleted)."""

from __future__ import annotations

from maestro.planning import plan_lineage as pl

_OPEN = pl.LineageVerdict("open", ("p1", "p2"))


def test_grouped_head_answers_every_id() -> None:
    assert pl.missing_answers(_OPEN, ["p1, p2: same reason"]) == ()
    assert pl.missing_answers(_OPEN, ["p1; p2: same reason"]) == ()


def test_bullet_prefixed_heads_answer() -> None:
    assert pl.missing_answers(_OPEN, ["- p1: x", "* p2: y"]) == ()
    assert pl.missing_answers(_OPEN, ["-p1: x"]) == ("p2",)


def test_bare_bullet_head_answers_nothing() -> None:
    assert pl.missing_answers(_OPEN, ["- : x", "*, : y"]) == ("p1", "p2")


def test_prior_mentioned_in_head_prose_is_not_credited() -> None:
    verdict = pl.LineageVerdict("open", ("rej1", "rej2"))
    entries = ["Unlike rej2, rej1: we now guard the path"]
    assert pl.missing_answers(verdict, entries) == ("rej1", "rej2")


def test_echoed_status_and_trailing_prose_stop_the_run() -> None:
    assert pl.missing_answers(_OPEN, ["p1 (rejected): x"]) == ("p2",)
    assert pl.missing_answers(_OPEN, ["`p1` (human rejected), p2: x"]) == ()
    assert pl.missing_answers(_OPEN, ["p1 unlike p2: x"]) == ("p2",)


def test_non_string_entry_is_ignored() -> None:
    assert pl.missing_answers(_OPEN, [3, "p1: x"]) == ("p2",)
