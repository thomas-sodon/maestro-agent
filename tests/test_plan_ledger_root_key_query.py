"""A ``create:`` key for a repo-root file is a lineage-key query (proposal 164)."""

from __future__ import annotations

from maestro.planning.plan_ledger_search import PlanLedgerEntry, find_plan_ledger_hits


def _entry(plan_id: str, *, title: str, keys: frozenset[str] = frozenset()) -> PlanLedgerEntry:
    return PlanLedgerEntry(
        plan_id=plan_id, title=title, status="rejected", created_at="2026-11-01", reason="",
        rationale="", files=(), issue_number=None, keys=keys, merged_sha=None,
    )


def test_root_create_key_matches_exactly() -> None:
    corpus = [
        _entry("a", title="create pyproject toml tweak"),
        _entry("b", title="unrelated", keys=frozenset({"create:pyproject.toml"})),
    ]
    found = find_plan_ledger_hits(corpus, "create:pyproject.toml")
    assert found.refusal is None
    assert [h.plan_id for h in found.hits] == ["b"]
    assert found.matched_total == 1
