"""A gap-label-headed query is content mode, not a lineage-key query (proposal 164, AC4 deviation)."""

from __future__ import annotations

import threading

from maestro.memory import EvolutionPlan, VersionRecord
from maestro.planning.plan_ledger_search import (
    PlanLedgerEntry,
    find_plan_ledger_hits,
    make_plan_ledger_loader,
)

_GAP_QUERY = "gap" + ":maestro"


def _entry(plan_id: str, *, title: str, keys: frozenset[str] = frozenset()) -> PlanLedgerEntry:
    return PlanLedgerEntry(
        plan_id=plan_id, title=title, status="rejected", created_at="2026-11-01", reason="",
        rationale="", files=(), issue_number=None, keys=keys, merged_sha=None,
    )


def test_gap_label_query_is_content_mode() -> None:
    corpus = [
        _entry("a", title="maestro loop"),
        _entry("b", title="unrelated", keys=frozenset({_GAP_QUERY})),
    ]
    found = find_plan_ledger_hits(corpus, _GAP_QUERY)
    assert found.refusal is None
    assert [h.plan_id for h in found.hits] == ["a"]
    assert found.matched_total == 1


class _Source:
    def __init__(self) -> None:
        self.calls = 0
        self.entered = threading.Event()
        self.release = threading.Event()

    def get_all_plans(self) -> list[EvolutionPlan]:
        self.calls += 1
        self.entered.set()
        # Hold the read open until every thread has started, so a loader
        # without its lock would let the others re-enter on the empty cache.
        self.release.wait(timeout=2)
        return []

    def read_version_records(self, n: int = 0) -> list[VersionRecord]:
        return []


def test_loader_reads_once_under_concurrency() -> None:
    source = _Source()
    load = make_plan_ledger_loader(source)
    results: list[object] = []

    started = threading.Barrier(5)

    def _call() -> None:
        started.wait(timeout=2)
        results.append(load())

    threads = [threading.Thread(target=_call) for _ in range(4)]
    for t in threads:
        t.start()
    started.wait(timeout=2)
    assert source.entered.wait(timeout=2)
    source.release.set()
    for t in threads:
        t.join()
    assert source.calls == 1
    assert len(results) == 4
