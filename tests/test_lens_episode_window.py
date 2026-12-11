"""L1 anchors to the gap's current episode, not the issue's creation (PR #4786)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from maestro.evolution_fuel import EvolutionFuel, parse_owner_id, select_evolution_fuel
from maestro.issues import Issue
from maestro.planning import lenses
from maestro.planning.lenses import LensClaim, run_lenses
from maestro.tree_retrieval import TreeView
from tests.test_mint_lenses import (
    CLI,
    CREATED,
    FLAGS,
    MOD,
    ROOT,
    SHIPPED,
    FakeLog,
    FakeMemory,
    Frame,
    _plan,
    _sources,
    _version,
)


@pytest.fixture
def view(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    mem_fs[str(ROOT / "maestro/mod.py")] = MOD
    mem_fs[str(ROOT / "maestro/cli.py")] = CLI
    mem_fs[str(ROOT / "maestro/flag_lifecycle.py")] = FLAGS
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(
            root=ROOT,
            tracked=frozenset({"maestro/mod.py", "maestro/cli.py", "maestro/flag_lifecycle.py"}),
        )

REOPENED = datetime(2026, 3, 1, tzinfo=UTC)


def _fuel(episode_start: datetime | None) -> EvolutionFuel:
    return EvolutionFuel(
        issue=Issue(number=9, title="gap", labels=["gap:maestro"], body="", created_at=CREATED),
        owner=parse_owner_id("maestro:gate"), label="gap:maestro", fuel_class=4,
        trust="rederived", episode_start=episode_start,
    )


def test_episode_since_falls_back_to_creation() -> None:
    assert _fuel(None).episode_since == CREATED
    assert _fuel(REOPENED).episode_since == "2026-03-01T00:00:00+00:00"


@pytest.mark.asyncio
async def test_reopened_gap_searches_from_reopen(view: TreeView) -> None:
    log = FakeLog()
    clock = iter([0.0, 1.0, 5.0])
    with patch.object(lenses, "_monotonic", lambda: next(clock)):
        await run_lenses(SHIPPED, _fuel(REOPENED), _sources(view, log=log))
    assert [c["since"] for c in log.calls] == [REOPENED.isoformat()] * 2


@pytest.mark.asyncio
async def test_prior_merge_before_reopen_is_not_a_hint(view: TreeView) -> None:
    memory = FakeMemory(
        plans=[_plan("p1", status="merged", title="Old fix", issue_number=9)],
        versions=[_version("p1", "Old fix", "2026-02-01T00:00:00+00:00")],
    )
    first = await run_lenses(Frame(), _fuel(None), _sources(view, memory=memory))
    assert [f.claim for f in first.findings] == [LensClaim.PRIOR_MERGE]
    again = await run_lenses(Frame(), _fuel(REOPENED), _sources(view, memory=memory))
    assert again.findings == ()


def test_selection_stamps_episode_start() -> None:
    store = MagicMock()
    store.connection.execute.return_value.fetchone.return_value = ("2026-03-01T00:00:00.000000Z",)
    tracker = MagicMock()
    issue = Issue(number=9, title="gap", labels=["gap:maestro"], body="", created_at=CREATED)
    tracker.list_open_or_none.side_effect = lambda labels, page_size: (
        [issue] if labels == ["gap:maestro"] else []
    )
    tracker.label_actor.return_value = "op"
    tracker.label_removed_at.return_value = None
    journal = MagicMock()
    journal.read_events_by_type.return_value = []
    selection = select_evolution_fuel(
        datetime(2026, 4, 1, tzinfo=UTC), tracker=tracker, store=store,
        operator_logins=["op"], journal=journal, plans=[], max_attempts=2,
        failed_excerpt="", own_login="maestro-bot",
    )
    assert selection.selected is not None
    assert selection.selected.episode_start == REOPENED
