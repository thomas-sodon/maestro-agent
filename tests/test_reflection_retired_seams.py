"""Seams the priced-reflection deletion (proposal 169 step 2) left in place.

Covers the surviving branches whose only previous drivers were reflection
tests: the slot-B session-id capture, the iteration-end slot-B disconnect,
the minutes-only downtime render, the legacy settled-verdict reader, the
journal blank-line skip, and the reality-inventory problem filters.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro.audit_checks import AuditFinding
from maestro.audit_checks_settlement import JsonlSettledVerdictsLedger
from maestro.journal import Journal
from maestro.memory import AuditResult, RejectionRecord
from maestro.reality_inventory import InventorySources, build_reality_inventory
from tests.test_agent_lifecycle import _stub_loop_externals

_ITER = "maestro.loop.iteration"


def test_capture_session_id_records_slot_b(make_agent) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    client = MagicMock()
    client._maestro_last_session_id = "ses_b_live"
    agent._capture_session_id("b", client)
    assert agent._iter_session_b_id == "ses_b_live"


@pytest.mark.asyncio
async def test_iteration_end_disconnects_a_live_slot_b(make_agent, mem_fs) -> None:  # type: ignore[no-untyped-def]
    """A slot-B session left open by a phase is disconnected, and a failing
    disconnect is suppressed so the iteration still completes."""
    agent = make_agent()
    _stub_loop_externals(agent)
    session = MagicMock()

    async def _open_slot_b() -> str:
        agent._session_b = session
        return ""

    agent._process_messages = AsyncMock(side_effect=_open_slot_b)  # type: ignore[method-assign]
    disconnect = AsyncMock(side_effect=RuntimeError("teardown failed"))
    with patch(f"{_ITER}.disconnect_session", disconnect):
        await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)
    disconnect.assert_awaited_once_with(session)
    assert agent._session_b is None


@pytest.mark.asyncio
async def test_startup_renders_minutes_only_downtime(make_agent, mem_fs) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    mem_fs[str(agent.config.lifecycle_path)] = json.dumps(
        {"last_shutdown": "2026-03-31T10:00:00+00:00"},
    )
    _stub_loop_externals(agent)
    with patch(f"{_ITER}.datetime") as mock_dt:
        mock_dt.now.return_value = datetime(2026, 3, 31, 10, 5, 7, tzinfo=UTC)
        mock_dt.fromisoformat = datetime.fromisoformat
        await agent.run_loop(interval=0, max_iters=1, task_every=0, evolve_every=999)
    startup = [
        e for e in agent.journal.read_recent_events(10) if e.triggered_by == "startup"
    ]
    assert len(startup) == 1
    assert "5m 7s" in startup[0].content


def test_merged_settled_prs_folds_settles_and_retractions(mem_fs: dict[str, str]) -> None:
    data = Path("/fake/settled")
    data.mkdir(parents=True, exist_ok=True)
    rows = [
        "not json",
        json.dumps([1, 2]),
        json.dumps({"pr_number": True, "kind": "merged"}),
        json.dumps({"pr_number": 1, "kind": "merged"}),
        json.dumps({"pr_number": 2, "kind": "merged"}),
        json.dumps({"pr_number": 2, "retracted_at_iteration": 5}),
        json.dumps({"pr_number": 3, "kind": "merged"}),
        json.dumps({"pr_number": 3, "retracted_at_iteration": "bad"}),
        json.dumps({"pr_number": 4}),
    ]
    (data / "settled_verdicts.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    assert JsonlSettledVerdictsLedger(data).merged_settled_prs() == {1, 3}


def test_merged_settled_prs_missing_file_is_empty(mem_fs: dict[str, str]) -> None:
    assert JsonlSettledVerdictsLedger(Path("/fake/none")).merged_settled_prs() == set()


def test_journal_reader_skips_blank_lines(mem_fs: dict[str, str]) -> None:
    root = Path("/fake/journal_blank")
    journal = Journal(root)
    entry = journal.record_event("hello", entry_type="milestone", triggered_by="startup")
    path = root / "events.jsonl"
    path.write_text(path.read_text(encoding="utf-8") + "   \n" + path.read_text(encoding="utf-8"), encoding="utf-8")
    ids = [e.entry_id for e in journal.read_recent_events(10)]
    assert ids == [entry.entry_id, entry.entry_id]


def test_inventory_skips_ruleless_findings_and_other_rejections() -> None:
    sources = InventorySources(
        latest_audit=AuditResult(
            iteration=1, timestamp="t",
            findings=[
                AuditFinding(kind="contradicted_claim", statement="no rule"),
                AuditFinding(kind="contradicted_claim", statement="ruled", rule="orphan"),
            ],
        ),
        rejections=(
            RejectionRecord(
                plan_id="p", title="t", category="capability", priority="medium",
                rejection_reason="r", timestamp="t", rejection_category="other",
            ),
        ),
    )
    ids = [p.id for p in build_reality_inventory(sources).measured_problems]
    assert ids == ["audit:orphan"]
