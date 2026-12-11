"""Tests for the labelled plan corpus (proposal 160 step 4)."""

from __future__ import annotations

import dataclasses

import pytest

from maestro.memory import EvolutionPlan
from maestro.messaging import Message
from maestro.planning.plan_corpus import (
    PlanDraft,
    build_labelled_corpus,
    label_plan,
    parse_deploy_refs,
    reject_tags,
    resolve_mint_sha,
)


def _plan(plan_id: str = "p1", **overrides: object) -> EvolutionPlan:
    fields: dict[str, object] = dict(
        plan_id=plan_id, title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at="2026-09-01T00:00:00+00:00",
    )
    fields.update(overrides)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


def _msg(ts: str, content: str) -> Message:
    return Message(
        message_id=ts, timestamp=ts, sender="maestro", content=content,
        message_type="status_update",
    )


@pytest.mark.parametrize("status", ["merged", "approved", "implemented", "blocked"])
def test_accept_statuses(status: str) -> None:
    assert label_plan(_plan(status=status)) == ("ACCEPT", None)


def test_failed_and_host_closed_are_accept_impl_fail() -> None:
    assert label_plan(_plan(status="failed")) == ("ACCEPT_IMPL_FAIL", None)
    host_closed = _plan(status="rejected", rejection_reason="PR closed without merging (#1)")
    assert label_plan(host_closed) == ("ACCEPT_IMPL_FAIL", None)


def test_human_rejection_is_reject() -> None:
    assert label_plan(_plan(status="rejected", rejection_reason="meh")) == ("REJECT", None)
    assert label_plan(_plan(status="rejected")) == ("REJECT", None)


@pytest.mark.parametrize("reason", [
    "[ungrounded:duplicate] probe", "Near-duplicate of abc",
])
def test_content_door_refusal_is_door_refused(reason: str) -> None:
    assert label_plan(_plan(status="obsolete", obsolete_reason=reason)) == (
        "DOOR_REFUSED", None,
    )


@pytest.mark.parametrize(("reason", "expected"), [
    ("Admission gate refused net-new mint: full", "door:saturation"),
    ("[value-refused:low]", "door:value"),
    ("[flag-graduation-premature:x]", "door:flag-graduation"),
    ("[deferred:cooldown:abc]", "door:cooldown"),
    ("curator: stale", "obsolete:sweep-or-curation"),
    (None, "obsolete:sweep-or-curation"),
])
def test_other_obsoletes_are_excluded(reason: str | None, expected: str) -> None:
    assert label_plan(_plan(status="obsolete", obsolete_reason=reason)) == (
        "EXCLUDED", expected,
    )


@pytest.mark.parametrize("status", ["pending_review", "sliced"])
def test_undecided_statuses_are_excluded(status: str) -> None:
    assert label_plan(_plan(status=status)) == ("EXCLUDED", f"status:{status}")


@pytest.mark.parametrize("created_at", ["", "not-a-date"])
def test_unparseable_created_at_is_excluded(created_at: str) -> None:
    assert label_plan(_plan(status="merged", created_at=created_at)) == (
        "EXCLUDED", "unparseable-created_at",
    )


@pytest.mark.parametrize(("reason", "tag"), [
    ("this already exists", "A"),
    ("false premise", "B"),
    ("re-mint of a prior plan", "C"),
    ("cites an undefined symbol", "D"),
    ("duplicate of the in-flight PR", "E"),
    ("front-runs the cutover", "F"),
    ("unsafe change", "G"),
])
def test_each_tag(reason: str, tag: str) -> None:
    assert reject_tags(reason)[0] == tag


def test_multi_label_priority_and_no_tag() -> None:
    assert reject_tags("unsafe and already exists") == ("A", "G")
    assert reject_tags("I just do not like it") == ()
    assert reject_tags(None) == ()


def test_duplicate_reason_tags_e() -> None:
    assert reject_tags("duplicate") == ("E",)


def test_parse_deploy_refs_and_resolve() -> None:
    messages = [
        _msg("2026-09-05T00:00:00", "Pre-deploy notice: deployment starting (ref=bbbbbbbbbbbb, run=2)."),
        _msg("2026-09-01T00:00:00", "Pre-deploy notice: deployment starting (ref=aaaaaaa, run=1)."),
        _msg("2026-09-03T00:00:00", "Pre-deploy notice: deployment starting (ref=unknown, run=x)."),
        _msg("2026-09-04T00:00:00", "hello"),
    ]
    refs = parse_deploy_refs(messages)
    assert refs == [
        ("2026-09-01T00:00:00", "aaaaaaa"), ("2026-09-05T00:00:00", "bbbbbbbbbbbb"),
    ]
    assert resolve_mint_sha("2026-08-31T00:00:00", refs) is None
    assert resolve_mint_sha("2026-09-01T00:00:00", refs) == "aaaaaaa"
    assert resolve_mint_sha("2026-09-04T00:00:00", refs) == "aaaaaaa"
    assert resolve_mint_sha("2026-09-06T00:00:00", list(reversed(refs))) == "bbbbbbbbbbbb"


def test_plan_draft_exposes_no_label_field() -> None:
    names = {f.name for f in dataclasses.fields(PlanDraft)}
    assert names.isdisjoint({
        "status", "rejection_reason", "obsolete_reason", "reviewed_at", "label",
    })


def test_build_labelled_corpus_orders_and_tags() -> None:
    plans = [
        _plan("b", status="rejected", rejection_reason="already exists",
              created_at="2026-09-03T00:00:00", reviewed_at="2026-09-04"),
        _plan("a", status="merged", created_at="2026-09-02T00:00:00"),
    ]
    messages = [_msg("2026-09-01T00:00:00", "Pre-deploy notice: deployment starting (ref=abcdef1, run=1).")]
    corpus = build_labelled_corpus(plans, messages)
    assert [lp.draft.plan_id for lp in corpus] == ["a", "b"]
    assert corpus[0].label == "ACCEPT"
    assert corpus[0].primary_tag is None
    assert corpus[1].tags == ("A",)
    assert corpus[1].primary_tag == "A"
    assert corpus[1].reviewed_at == "2026-09-04"
    assert {lp.mint_sha for lp in corpus} == {"abcdef1"}


def test_build_labelled_corpus_carries_refined_at() -> None:
    plans = [_plan("r", status="merged", created_at="2026-09-02T00:00:00",
                   refined_at="2026-09-03T00:00:00")]
    corpus = build_labelled_corpus(plans, [])
    assert corpus[0].refined_at == "2026-09-03T00:00:00"
