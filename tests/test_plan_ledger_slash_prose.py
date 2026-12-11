"""A single slash/'::' prose token with no exact key hit falls back to content words."""

from __future__ import annotations

from maestro.planning.plan_ledger_search import PlanLedgerEntry, find_plan_ledger_hits


def _entry(
    plan_id: str, *, title: str = "t", keys: frozenset[str] = frozenset(),
) -> PlanLedgerEntry:
    return PlanLedgerEntry(
        plan_id=plan_id, title=title, status="rejected", created_at="2026-11-01", reason="",
        rationale="", files=(), issue_number=None, keys=keys, merged_sha=None,
    )


def test_single_slash_token_falls_back_to_content() -> None:
    corpus = [_entry("c", title="dashboard approve reject buttons"), _entry("n", title="other")]
    assert [e.plan_id for e in find_plan_ledger_hits(corpus, "approve/reject").hits] == ["c"]


def test_lineage_prefixed_key_never_falls_back() -> None:
    corpus = [_entry("c", title="flag foo enabled")]
    assert find_plan_ledger_hits(corpus, "flag:foo/enabled").hits == ()


def test_exact_key_hit_skips_fallback() -> None:
    corpus = [_entry("k", keys=frozenset({"a::b"})), _entry("c", title="aaa bbb")]
    assert [e.plan_id for e in find_plan_ledger_hits(corpus, "a::b").hits] == ["k"]
