"""A multi-word query holding '/' or '::' stays a content-word search."""

from __future__ import annotations

import pytest

from maestro.planning.plan_ledger_search import PlanLedgerEntry, find_plan_ledger_hits


def _entry(plan_id: str, *, title: str = "t", files: tuple[str, ...] = ()) -> PlanLedgerEntry:
    return PlanLedgerEntry(
        plan_id=plan_id, title=title, status="rejected", created_at="2026-11-01", reason="",
        rationale="", files=files, issue_number=None, keys=frozenset(), merged_sha=None,
    )


@pytest.mark.parametrize(
    "query", ["dashboard approve/reject buttons", "gate a::b symbol"],
)
def test_multiword_slash_query_matches_content(query: str) -> None:
    corpus = [_entry("c", title="dashboard buttons gate symbol"), _entry("n", title="other")]
    assert [e.plan_id for e in find_plan_ledger_hits(corpus, query).hits] == ["c"]


def test_single_token_path_stays_key_query() -> None:
    corpus = [_entry("f", files=("maestro/x.py",)), _entry("n", title="maestro x py")]
    assert [e.plan_id for e in find_plan_ledger_hits(corpus, "maestro/x.py").hits] == ["f"]
