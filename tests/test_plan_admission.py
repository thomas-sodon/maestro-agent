"""Mint admission before the priced call (proposal 165): ``admit_mint`` and its ledger."""

from __future__ import annotations

import ast
import dataclasses
import inspect
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import pytest

from maestro.evolution_fuel import EvolutionFuel, FuelSelection, TrippedGap
from maestro.loop import self_health
from maestro.memory import EvolutionPlan
from maestro.planning import plan_admission
from maestro.planning.plan_admission import (
    FUEL_SELECTIONS_FILENAME,
    REPLAY_MINT_CAP,
    MintAdmission,
    MintRefusal,
    admit_mint,
    load_fuel_selections,
    record_fuel_selection,
    replay_admission,
)
from maestro.planning.plan_corpus import draft_of
from maestro.planning.plan_replay import VALIDATORS, ReplayContext
from tests.support.gap_fuel import make_fuel

NOW = datetime(2026, 12, 1, tzinfo=UTC)
GATE = make_fuel(42)
BUDGET = make_fuel(43, "maestro:source_budget:maestro/a.py")
SOURCE = Path(plan_admission.__file__).read_text(encoding="utf-8")


def _plan(
    plan_id: str, status: str = "pending_review", issue_number: int | None = None,
    **over: Any,
) -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id, title=plan_id, category="maintenance", rationale="r",
        proposed_changes=["c"], files_affected=[], expected_impact="e",
        status=status, issue_number=issue_number, **over,  # type: ignore[arg-type]
    )


def _admit(
    fuel: EvolutionFuel, plans: list[EvolutionPlan], *, cap: int = 1,
    throttled: bool = False, wip: Any = None,
) -> MintAdmission:
    return admit_mint(
        fuel, plans=plans, cap=cap, retry_budget=2, throttled=throttled,
        wip_owns_slot=wip if wip is not None else MagicMock(return_value=False),
    )


# --- AC1: module shape and purity --------------------------------------------


def test_module_shape() -> None:
    assert set(get_args(MintRefusal)) == {"throttled", "gap-live", "slots-full", "wip-primacy"}
    assert [f.name for f in dataclasses.fields(MintAdmission)] == [
        "admitted", "reason", "live_slots",
    ]
    assert MintAdmission.__dataclass_params__.frozen  # type: ignore[attr-defined]
    params = inspect.signature(admit_mint).parameters
    assert list(params) == [
        "fuel", "plans", "cap", "retry_budget", "throttled", "wip_owns_slot",
    ]


def _runtime_imports(tree: ast.Module) -> list[str]:
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.If):
            continue  # the ``if TYPE_CHECKING:`` block
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
    return names


def test_no_forbidden_runtime_import() -> None:
    imports = _runtime_imports(ast.parse(SOURCE))
    assert "maestro.evolution" not in imports
    assert "maestro.planning.plan_lineage" not in imports
    assert "maestro.planning.plan_replay" not in imports


def test_admit_mint_body_does_no_io() -> None:
    fn = next(
        n for n in ast.walk(ast.parse(SOURCE))
        if isinstance(n, ast.FunctionDef) and n.name == "admit_mint"
    )
    called = {
        n.func.id for n in ast.walk(fn)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
    }
    assert not called & {"open", "Path", "subprocess"}
    attrs = {
        n.value.id for n in ast.walk(fn)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
    }
    assert "subprocess" not in attrs


# --- AC2 / AC3: the slot count and the red-gate +1 ---------------------------


@pytest.mark.parametrize(
    ("live", "budget_admitted", "gate_admitted"),
    [(0, True, True), (1, True, True), (2, False, True), (3, False, False)],
)
def test_slot_count_at_cap_two(live: int, budget_admitted: bool, gate_admitted: bool) -> None:
    plans = [_plan(f"p{i}", issue_number=100 + i) for i in range(live)]
    wip = MagicMock(return_value=False)
    budget = _admit(BUDGET, plans, cap=2, wip=wip)
    assert budget.admitted is budget_admitted
    assert budget.live_slots == live
    if not budget_admitted:
        assert budget.reason == "slots-full"
        wip.assert_not_called()
    gate_wip = MagicMock(return_value=True)
    gate = _admit(GATE, plans, cap=2, wip=gate_wip)
    assert gate.admitted is gate_admitted
    gate_wip.assert_not_called()
    if not gate_admitted:
        assert gate.reason == "slots-full"


# --- AC4: slot statuses and one slot per proposal -----------------------------


@pytest.mark.parametrize(
    ("status", "failures", "slots"),
    [
        ("pending_review", 0, 1), ("approved", 0, 1), ("implemented", 0, 1),
        ("sliced", 0, 1), ("blocked", 0, 1), ("drafted", 0, 1),
        ("observing", 0, 0), ("rejected", 0, 0), ("merged", 0, 0), ("obsolete", 0, 0),
        ("failed", 1, 1), ("failed", 2, 0),
    ],
)
def test_slot_statuses(status: str, failures: int, slots: int) -> None:
    plans = [_plan("p", status, 100, failure_count=failures)]
    assert _admit(BUDGET, plans, cap=10).live_slots == slots


def test_slices_of_one_proposal_hold_one_slot() -> None:
    plans = [
        _plan("s1", "sliced", 100, parent_plan_id="prop-1"),
        _plan("s2", "approved", 101, parent_plan_id="prop-1"),
    ]
    result = _admit(BUDGET, plans, cap=2)
    assert result.live_slots == 1
    assert result.admitted is True


def test_pending_and_sliced_of_one_proposal_hold_one_slot() -> None:
    plans = [
        _plan("s1", "pending_review", 100, parent_plan_id="prop-1"),
        _plan("s2", "sliced", 101, parent_plan_id="prop-1"),
    ]
    assert _admit(BUDGET, plans, cap=2).live_slots == 1


def test_no_live_status_literal_compare() -> None:
    for node in ast.walk(ast.parse(SOURCE)):
        if isinstance(node, ast.Compare):
            for side in (node.left, *node.comparators):
                assert not (isinstance(side, ast.Name) and side.id == "LIVE_STATUSES")
                assert not (
                    isinstance(side, ast.Constant) and side.value in {
                        "pending_review", "approved", "implemented",
                    }
                )


# --- AC5: one per gap ------------------------------------------------------------


@pytest.mark.parametrize("fuel", [GATE, BUDGET])
def test_drafted_plan_on_the_gap_is_gap_live(fuel: EvolutionFuel) -> None:
    plans = [_plan("d", "drafted", fuel.issue.number)]
    result = _admit(fuel, plans, cap=10)
    assert result.reason == "gap-live"
    assert result.admitted is False


@pytest.mark.parametrize("fuel", [GATE, BUDGET])
def test_drafted_plan_on_another_gap_is_admitted(fuel: EvolutionFuel) -> None:
    result = _admit(fuel, [_plan("d", "drafted", 999)], cap=10)
    assert result.admitted is True
    assert result.reason is None
    assert result.live_slots == 1


# --- AC6 / AC7: the throttle first, WIP last ----------------------------------


@pytest.mark.parametrize("fuel", [GATE, BUDGET])
def test_throttle_refuses_first(fuel: EvolutionFuel) -> None:
    wip = MagicMock(return_value=True)
    plans = [_plan("d", "drafted", fuel.issue.number)]
    result = _admit(fuel, plans, throttled=True, wip=wip)
    assert result.reason == "throttled"
    wip.assert_not_called()


def test_wip_is_the_last_arm_called_once() -> None:
    wip = MagicMock(return_value=True)
    assert _admit(BUDGET, [], wip=wip).reason == "wip-primacy"
    wip.assert_called_once_with()
    admitted = MagicMock(return_value=False)
    assert _admit(BUDGET, [], wip=admitted).admitted is True
    admitted.assert_called_once_with()


def test_wip_not_called_for_refusal_or_red_gate() -> None:
    wip = MagicMock(return_value=True)
    _admit(BUDGET, [_plan("d", "approved", BUDGET.issue.number)], wip=wip)
    _admit(BUDGET, [_plan("x", "approved", 100)], wip=wip)
    assert _admit(GATE, [], wip=wip).admitted is True
    wip.assert_not_called()


@pytest.mark.asyncio
async def test_throttled_evolve_never_awaits_propose(make_agent, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    monkeypatch.setattr(self_health, "run_evolve_prestep", MagicMock(return_value=None))
    monkeypatch.setattr(
        self_health, "select_fuel", MagicMock(return_value=FuelSelection(selected=GATE)),
    )
    agent.evolution.propose_plan = AsyncMock()  # type: ignore[method-assign]
    with patch.object(
        type(agent), "budget_throttle_active", new_callable=PropertyMock, return_value=True,
    ):
        assert self_health.admitted_evolution_fuel(agent, NOW) is None
        await agent.evolve()
    agent.evolution.propose_plan.assert_not_awaited()


# --- AC8 / AC9: no lineage input; the tripwire owns max_plans_per_gap --------


def test_no_lineage_input_or_refusal() -> None:
    """Admission takes no lineage input and has no lineage refusal."""
    assert not [m for m in get_args(MintRefusal) if "lineage" in m]
    assert not [p for p in inspect.signature(admit_mint).parameters if "lineage" in p]
    doc = admit_mint.__doc__ or ""
    assert "max_plans_per_gap" in doc
    assert "tripwire" in doc


def test_capped_gap_never_reaches_admission(make_agent, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    monkeypatch.setattr(self_health, "run_evolve_prestep", MagicMock(return_value=None))
    monkeypatch.setattr(self_health, "select_fuel", MagicMock(return_value=FuelSelection(
        tripped=(TrippedGap(issue_number=42, attempts=2),),
    )))
    with patch("maestro.loop.self_health.admit_mint") as spy:
        assert self_health.admitted_evolution_fuel(agent, NOW) is None
    spy.assert_not_called()


# --- AC12: the ledger -------------------------------------------------------------


_ROW_KEYS = {
    "timestamp", "issue_number", "gap_label", "fuel_class", "trust",
    "label_actor", "admitted", "reason",
}


def test_ledger_appends_and_reads(mem_fs: dict[str, str]) -> None:
    path = Path("/fake/agent") / FUEL_SELECTIONS_FILENAME
    assert load_fuel_selections(path) == []
    record_fuel_selection(path, GATE, label_actor="op", admitted=True, reason=None, now=NOW)
    first = mem_fs[str(path)]
    record_fuel_selection(
        path, BUDGET, label_actor=None, admitted=False, reason="slots-full", now=NOW,
    )
    assert mem_fs[str(path)].startswith(first)
    rows = load_fuel_selections(path)
    assert len(rows) == 2
    assert set(rows[0]) == _ROW_KEYS
    assert rows[0]["issue_number"] == 42
    assert rows[0]["timestamp"] == NOW.isoformat()
    assert rows[1]["reason"] == "slots-full"


def test_ledger_skips_bad_lines(mem_fs: dict[str, str]) -> None:
    path = Path("/fake/agent") / FUEL_SELECTIONS_FILENAME
    mem_fs[str(path)] = "not json\n[1]\n" + json.dumps({"issue_number": 1}) + "\n"
    assert load_fuel_selections(path) == [{"issue_number": 1}]


def test_ledger_name_has_two_owners() -> None:
    root = Path(plan_admission.__file__).parents[1]
    owners = sorted(
        str(p.relative_to(root)) for p in root.rglob("*.py")
        if "fuel_selections" in p.read_text(encoding="utf-8")
    )
    assert owners == ["loop/self_health.py", "planning/plan_admission.py"]


def test_archive_leaves_the_ledger(make_agent, mem_fs: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    path = agent.config.memory_dir / FUEL_SELECTIONS_FILENAME
    record_fuel_selection(path, GATE, label_actor=None, admitted=True, reason=None, now=NOW)
    before = mem_fs[str(path)]
    agent.memory.archive(threshold_days=1)
    assert mem_fs[str(path)] == before


# --- AC13: wiring in admitted_evolution_fuel ----------------------------------


def _drive(agent, monkeypatch, fuel: EvolutionFuel):  # type: ignore[no-untyped-def]
    monkeypatch.setattr(self_health, "run_evolve_prestep", MagicMock(return_value=None))
    monkeypatch.setattr(
        self_health, "select_fuel", MagicMock(return_value=FuelSelection(selected=fuel)),
    )
    return self_health.admitted_evolution_fuel(agent, NOW)


@pytest.mark.parametrize(
    "reason",
    [None, "throttled", "gap-live", "slots-full", "wip-primacy"],
)
def test_each_reason_writes_one_row(make_agent, monkeypatch, reason: str | None) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.issues = MagicMock()
    agent.issues.label_actor.return_value = MagicMock()  # a non-str actor → null
    agent._wip_owns_slot = MagicMock(return_value=reason == "wip-primacy")  # type: ignore[method-assign]
    agent._current_task_focus = MagicMock(return_value="pr")  # type: ignore[method-assign]
    plans: list[EvolutionPlan] = []
    if reason == "gap-live":
        plans = [_plan("g", "approved", BUDGET.issue.number)]
    elif reason == "slots-full":
        plans = [_plan("s", "approved", 100)]
    monkeypatch.setattr(agent.memory, "get_all_plans", MagicMock(return_value=plans))
    with patch.object(
        type(agent), "budget_throttle_active", new_callable=PropertyMock,
        return_value=reason == "throttled",
    ):
        result = _drive(agent, monkeypatch, BUDGET)
    assert (result is None) == (reason is not None)
    rows = load_fuel_selections(agent.config.memory_dir / FUEL_SELECTIONS_FILENAME)
    assert len(rows) == 1
    assert rows[0]["reason"] == reason
    assert rows[0]["admitted"] == (reason is None)
    assert rows[0]["label_actor"] is None
    agent.issues.label_actor.assert_called_once_with(BUDGET.issue.number, BUDGET.label)


def test_string_actor_written_verbatim_and_config_read(make_agent, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    agent.config.evolution_fuel_max_live_mints = 3
    agent.config.max_implementation_attempts = 4
    agent.issues = MagicMock()
    agent.issues.label_actor.return_value = "thomas-sodon"
    real = admit_mint
    with patch("maestro.loop.self_health.admit_mint", side_effect=real) as spy:
        assert _drive(agent, monkeypatch, GATE) is not None
    assert spy.call_args.kwargs["cap"] == 3
    assert spy.call_args.kwargs["retry_budget"] == 4
    rows = load_fuel_selections(agent.config.memory_dir / FUEL_SELECTIONS_FILENAME)
    assert rows[0]["label_actor"] == "thomas-sodon"


def test_no_selection_writes_no_row(make_agent, monkeypatch, mem_fs: dict[str, str]) -> None:  # type: ignore[no-untyped-def]
    agent = make_agent()
    monkeypatch.setattr(self_health, "run_evolve_prestep", MagicMock(return_value=None))
    monkeypatch.setattr(self_health, "select_fuel", MagicMock(return_value=FuelSelection()))
    assert self_health.admitted_evolution_fuel(agent, NOW) is None
    assert str(agent.config.memory_dir / FUEL_SELECTIONS_FILENAME) not in mem_fs


# --- AC17: the replay validator -------------------------------------------------


def _replay_ctx(
    priors: list[tuple[str, str, str | None]] | list[tuple[str, str, str | None, int | None]],
) -> ReplayContext:
    plans = [
        _plan(
            row[0], parent_plan_id=row[2],
            issue_number=row[3] if len(row) > 3 else 100,  # type: ignore[misc]
        )
        for row in priors
    ]
    return ReplayContext(
        cutoff="c", tree=None, prior_plans=tuple(draft_of(p) for p in plans),
        prior_status={row[0]: row[1] for row in priors},  # type: ignore[misc]
        prior_rejections=(),
    )


def _replay(
    priors: list[tuple[str, str, str | None]] | list[tuple[str, str, str | None, int | None]],
) -> str:
    return replay_admission(draft_of(_plan("new")), _replay_ctx(priors))


def test_replay_admission() -> None:
    assert REPLAY_MINT_CAP == 2
    assert _replay([("a", "approved", None), ("b", "pending_review", None)]) == "refuse"
    assert _replay([("a", "approved", None)]) == "keep"
    assert _replay([("a", "sliced", "p1"), ("b", "approved", "p1")]) == "keep"
    assert _replay([("a", "merged", None), ("b", "rejected", None)]) == "keep"
    assert VALIDATORS["admission"] is replay_admission


def test_replay_admission_ignores_unpinned_priors() -> None:
    assert _replay([("a", "blocked", None, None), ("b", "approved", None, None)]) == "keep"
    assert _replay([("a", "blocked", None, 100), ("b", "approved", None, 101)]) == "refuse"
    assert _replay([("a", "blocked", None, 100), ("b", "approved", None, None)]) == "keep"


def test_live_and_replay_agree_on_pinning() -> None:
    # One pinned live slot beside unpinned live plans: the pre-pinning rule
    # would count 4 keys and refuse at cap 2 on both sides.
    plans = [
        _plan("s1", "sliced", 100, parent_plan_id="prop-1"),
        _plan("s2", "approved", 100, parent_plan_id="prop-1"),
        _plan("u1", "blocked"),
        _plan("u2", "pending_review"),
        _plan("u3", "sliced", parent_plan_id="prop-2"),
        _plan("dead", "merged", 102),
    ]
    live = _admit(BUDGET, plans, cap=2)
    ctx = ReplayContext(
        cutoff="c", tree=None, prior_plans=tuple(draft_of(p) for p in plans),
        prior_status={p.plan_id: p.status for p in plans},  # type: ignore[misc]
        prior_rejections=(),
    )
    assert live.admitted is True
    assert live.live_slots == 1
    assert replay_admission(draft_of(_plan("new")), ctx) == "keep"


# --- gap pinning: only a plan with an issue_number holds a mint slot ---------


@pytest.mark.parametrize(
    ("status", "failures"),
    [
        ("pending_review", 0), ("approved", 0), ("implemented", 0), ("sliced", 0),
        ("blocked", 0), ("drafted", 0), ("failed", 1),
    ],
)
def test_unpinned_live_plan_holds_no_slot(status: str, failures: int) -> None:
    plans = [_plan("p", status, None, failure_count=failures)]
    assert _admit(BUDGET, plans, cap=10).live_slots == 0


def test_unpinned_blocked_plans_do_not_fill_slots() -> None:
    plans = [_plan("7cc6182899d1", "blocked"), _plan("70ab579c26d6", "blocked")]
    result = _admit(BUDGET, plans, cap=2)
    assert result.admitted is True
    assert result.live_slots == 0
    assert result.reason is None


def test_pinned_blocked_plan_still_holds_a_slot() -> None:
    assert _admit(BUDGET, [_plan("b", "blocked", 100)], cap=10).live_slots == 1


def test_unpinned_slices_hold_no_slot_pinned_share_one() -> None:
    plans = [
        _plan("s1", "sliced", 100, parent_plan_id="prop-1"),
        _plan("s2", "approved", 100, parent_plan_id="prop-1"),
        _plan("t1", "sliced", None, parent_plan_id="prop-2"),
        _plan("t2", "approved", None, parent_plan_id="prop-2"),
    ]
    assert _admit(BUDGET, plans, cap=10).live_slots == 1


def test_red_gate_headroom_ignores_unpinned() -> None:
    pinned = [_plan("p0", "approved", 100), _plan("p1", "blocked", 101)]
    unpinned = [_plan(f"u{i}", "blocked") for i in range(3)]
    gate = _admit(GATE, pinned + unpinned, cap=2)
    assert gate.admitted is True
    assert gate.live_slots == 2
    budget = _admit(BUDGET, pinned + unpinned, cap=2)
    assert budget.reason == "slots-full"
    three = [*pinned, _plan("p2", "approved", 102)]
    assert _admit(GATE, three, cap=2).reason == "slots-full"
