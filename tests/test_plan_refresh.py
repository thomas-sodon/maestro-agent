"""Proposal 163 step 2 — the trigger-only plan refresh detector and its ownership pin."""

from __future__ import annotations

import ast
import inspect
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from maestro.audit_checks import GateActivation
from maestro.lever_capture import LeverAttempt
from maestro.memory import EvolutionPlan, Memory
from maestro.plan_feedback import PlanFeedback
from maestro.planning import plan_refresh
from maestro.planning.plan_refresh import (
    MAX_SHIPPED_SCAN_COMMITS,
    RefreshKind,
    detect_triggers,
    m4_validator,
    refresh_pending_plans,
    refresh_plan,
)
from maestro.planning.plan_validity import Defect
from maestro.tree_retrieval import TreeView
from maestro.vcs import CommitInfo
from tests.support.structural_guard import line_to_function
from tests.test_memory import FAKE_DIR

NOW = datetime(2026, 12, 1, tzinfo=UTC)
HEAD = "h" * 40
BASE = "a" * 40
REPO = Path(__file__).resolve().parents[1]
MODULE = REPO / "maestro" / "planning" / "plan_refresh.py"
DEFECT = "[invalid:V4:path-missing:x]"


class _Gates:
    def __init__(self) -> None:
        self.rows: list[GateActivation] = []

    def append(self, record: GateActivation) -> None:
        self.rows.append(record)

    def read_all(self) -> list[GateActivation]:
        return list(self.rows)

    def read_tail(self, limit: int) -> list[GateActivation]:
        return self.rows[-limit:]


class _Levers:
    def __init__(self) -> None:
        self.rows: list[LeverAttempt] = []

    def record(self, attempt: LeverAttempt) -> None:
        self.rows.append(attempt)

    def load_all(self) -> list[LeverAttempt]:
        return list(self.rows)


def _iso(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat()


def _plan(
    plan_id: str = "p1",
    *,
    files: tuple[str, ...] = ("a.py", "b.py"),
    created_days: float = 1,
    base_sha: str | None = BASE,
    status: str = "pending_review",
) -> EvolutionPlan:
    plan = EvolutionPlan(
        plan_id=plan_id, title="Tidy", category="capability", rationale="r",
        proposed_changes=["change a.py"], files_affected=list(files),
        expected_impact="", acceptance_criteria=["a.py keeps working"],
        created_at=_iso(created_days),
    )
    plan.status = status  # type: ignore[assignment]
    plan.base_sha = base_sha
    return plan


def _vcs(changed: dict[tuple[str, str], tuple[str, ...]] | None = None,
         commits: list[CommitInfo] | None = None) -> MagicMock:
    vcs = MagicMock()
    table = changed or {}
    vcs.changed_paths.side_effect = lambda b, h: table.get((b, h), ())
    vcs.get_commits_between.return_value = commits or []
    return vcs


def _run(plan: EvolutionPlan, memory: object, *, vcs: MagicMock | None = None,
         validate: object = None, gates: _Gates | None = None,
         levers: _Levers | None = None,
         explicit: frozenset[str] = frozenset()) -> plan_refresh.RefreshOutcome:
    return refresh_plan(
        plan, vcs=vcs or _vcs(), head_sha=HEAD,
        validate=validate or (lambda _p: None),  # type: ignore[arg-type]
        now=NOW, memory=memory,  # type: ignore[arg-type]
        lever_attempts=levers or _Levers(), gate_activations=gates or _Gates(),
        explicit=explicit,  # type: ignore[arg-type]
    )


def _real(mem_fs: dict[str, str], *plans: EvolutionPlan) -> Memory:
    mem = Memory(FAKE_DIR)
    for p in plans:
        mem.save_evolution_plan(p)
    return mem


# ── AC6: detect_triggers ─────────────────────────────────────────────────────


def test_overlap_trigger() -> None:
    plan = _plan()
    assert detect_triggers(plan, overlap=frozenset(), now=NOW) == frozenset()
    assert detect_triggers(plan, overlap=None, now=NOW) == frozenset()
    assert detect_triggers(plan, overlap=frozenset({"a.py"}), now=NOW) == {"overlap"}


def test_age_trigger_boundary_and_anchor() -> None:
    young = _plan(created_days=7 - 1 / 24)
    assert detect_triggers(young, overlap=None, now=NOW) == frozenset()
    old = _plan(created_days=7)
    assert detect_triggers(old, overlap=None, now=NOW) == {"age"}
    old.last_refreshed_at = _iso(1)
    assert detect_triggers(old, overlap=None, now=NOW) == frozenset()
    for created in ("", "not-a-date"):
        bad = _plan()
        bad.created_at = created
        assert detect_triggers(bad, overlap=None, now=NOW) == frozenset()


def test_feedback_and_explicit_triggers() -> None:
    plan = _plan()
    plan.reviewer_feedback = [PlanFeedback(feedback_id="f", text="t", addressed_at="x")]
    assert detect_triggers(plan, overlap=None, now=NOW) == frozenset()
    plan.reviewer_feedback.append(PlanFeedback(feedback_id="g", text="t"))
    assert detect_triggers(plan, overlap=None, now=NOW) == {"feedback"}
    got = detect_triggers(
        _plan(), overlap=None, now=NOW,
        explicit=frozenset({"promotion", "critic", "age", "overlap"}),  # type: ignore[arg-type]
    )
    assert got == {"promotion", "critic"}


# ── AC7: an unrelated commit is a NOOP ───────────────────────────────────────


def test_unrelated_commit_noop() -> None:
    # created_at is past the age bound, so only the last_refreshed_at anchor keeps it quiet.
    plan = _plan(files=("maestro/foo.py",), created_days=30)
    plan.last_refreshed_at = _iso(1)
    vcs = _vcs({(BASE, HEAD): ("maestro/bar.py",)})
    memory = MagicMock()
    validate = MagicMock()
    gates, levers = _Gates(), _Levers()
    out = _run(plan, memory, vcs=vcs, validate=validate, gates=gates, levers=levers)
    assert out.kind is RefreshKind.NOOP
    vcs.changed_paths.assert_called_once_with(BASE, HEAD)
    validate.assert_not_called()
    vcs.get_commits_between.assert_not_called()
    for name in ("stamp_plan_refreshed", "stamp_refresh_owed", "refine_plan", "mark_plan_obsolete"):
        getattr(memory, name).assert_not_called()
    assert gates.rows == []
    assert levers.rows == []


def test_module_imports_no_sdk_surface() -> None:
    banned = ("maestro.sdk", "maestro.call_policy", "maestro.providers", "maestro.workflows")
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
    offenders = [n for n in names if any(n == b or n.startswith(b + ".") for b in banned)]
    assert offenders == []


# ── AC8: aged clean plan is restamped ────────────────────────────────────────


def test_aged_clean_plan_restamped(mem_fs: dict[str, str]) -> None:
    plan = _plan(created_days=8, base_sha=None)
    mem = _real(mem_fs, plan)
    vcs, gates = _vcs(), _Gates()
    out = _run(plan, mem, vcs=vcs, gates=gates)
    assert out.kind is RefreshKind.RESTAMPED
    got = mem.get_plan("p1")
    assert got is not None
    assert got.base_sha == HEAD
    assert got.last_refreshed_at == NOW.isoformat()
    assert got.refresh_trigger is None
    assert got.plan_content_hash == plan.plan_content_hash
    assert got.status == "pending_review"
    vcs.changed_paths.assert_not_called()
    assert [(r.gate, r.action) for r in gates.rows] == [("plan_refresh", "restamped")]
    detail = gates.rows[0].detail
    assert "p1" in detail
    assert "age" in detail
    assert HEAD[:12] in detail


# ── AC9: ladder ordering and stale:shipped ───────────────────────────────────

C1, C2 = "1" * 40, "2" * 40
_SHIP_TABLE = {
    (BASE, HEAD): ("a.py",),
    (f"{C1}^", C1): ("a.py",),
    (f"{C2}^", C2): ("a.py", "b.py"),
}
_COMMITS = [CommitInfo(C1, "s", "x"), CommitInfo(C2, "s", "x")]


def test_clean_overlap_restamps_not_retires() -> None:
    memory = MagicMock()
    memory.stamp_plan_refreshed.return_value = True
    out = _run(_plan(), memory, vcs=_vcs(_SHIP_TABLE, _COMMITS))
    assert out.kind is RefreshKind.RESTAMPED
    memory.mark_plan_obsolete.assert_not_called()


def test_defective_shipped_plan_retired(mem_fs: dict[str, str]) -> None:
    plan = _plan()
    mem = _real(mem_fs, plan)
    gates, levers = _Gates(), _Levers()
    out = _run(plan, mem, vcs=_vcs(_SHIP_TABLE, _COMMITS), validate=lambda _p: DEFECT,
               gates=gates, levers=levers)
    assert out.kind is RefreshKind.STALE_SHIPPED
    assert out.reason == f"[stale:shipped:{C2}]"
    assert len(levers.rows) == 1
    row = levers.rows[0]
    assert row.lever == "mark_plan_obsolete"
    assert row.args == ["p1", f"[stale:shipped:{C2}]"]
    assert row.verified is True
    assert row.result is True
    got = mem.get_plan("p1")
    assert got is not None
    assert got.status == "obsolete"
    assert [r.action for r in gates.rows] == ["stale_shipped"]


def test_defective_without_covering_commit_owes_revise() -> None:
    table = {k: v for k, v in _SHIP_TABLE.items() if k[1] != C2}
    memory = MagicMock()
    memory.stamp_refresh_owed.return_value = True
    out = _run(_plan(), memory, vcs=_vcs(table, _COMMITS), validate=lambda _p: DEFECT)
    assert out.kind is RefreshKind.REVISE_OWED
    memory.stamp_refresh_owed.assert_called_once_with("p1", "overlap")


def test_empty_files_never_scans_commits() -> None:
    vcs = _vcs()
    memory = MagicMock()
    out = _run(_plan(files=(), created_days=8), memory, vcs=vcs, validate=lambda _p: DEFECT)
    assert out.kind is RefreshKind.REVISE_OWED
    vcs.get_commits_between.assert_not_called()


def test_shipping_commit_empty_paths_short_circuits() -> None:
    vcs = _vcs()
    assert plan_refresh._shipping_commit(_plan(files=()), vcs, HEAD) is None
    vcs.get_commits_between.assert_not_called()


def test_shipped_scan_bounded_to_newest() -> None:
    commits = [CommitInfo(f"{i:040d}", "s", "x") for i in range(60)]
    vcs = _vcs({(BASE, HEAD): ("a.py",)}, commits)
    out = _run(_plan(), MagicMock(), vcs=vcs, validate=lambda _p: DEFECT)
    assert out.kind is RefreshKind.REVISE_OWED
    assert vcs.changed_paths.call_count == 1 + MAX_SHIPPED_SCAN_COMMITS
    scanned = {c.args[1] for c in vcs.changed_paths.call_args_list[1:]}
    assert scanned == {c.hash for c in commits[-MAX_SHIPPED_SCAN_COMMITS:]}


def test_shipping_commit_none_without_base() -> None:
    assert plan_refresh._shipping_commit(_plan(base_sha=None), _vcs(), HEAD) is None


def test_failed_retire_writes_no_gate_row() -> None:
    memory = MagicMock()
    memory.mark_plan_obsolete.return_value = False
    gates, levers = _Gates(), _Levers()
    out = _run(_plan(), memory, vcs=_vcs(_SHIP_TABLE, _COMMITS), validate=lambda _p: DEFECT,
               gates=gates, levers=levers)
    assert out.kind is RefreshKind.NOOP
    assert gates.rows == []
    assert levers.rows[0].result is False


def test_failed_age_retire_is_noop() -> None:
    plan = _plan(base_sha=None, created_days=21)
    plan.refresh_trigger = "age"
    memory = MagicMock()
    memory.mark_plan_obsolete.return_value = False
    gates = _Gates()
    out = _run(plan, memory, validate=lambda _p: DEFECT, gates=gates)
    assert out.kind is RefreshKind.NOOP
    assert gates.rows == []


# ── AC10: revise rung is record-only ─────────────────────────────────────────


def test_feedback_with_clean_m4_owes_revise() -> None:
    plan = _plan(base_sha=None)
    plan.reviewer_feedback = [PlanFeedback(feedback_id="f", text="t")]
    memory = MagicMock()
    out = _run(plan, memory)
    assert out.kind is RefreshKind.REVISE_OWED
    memory.stamp_refresh_owed.assert_called_once_with("p1", "feedback")
    memory.refine_plan.assert_not_called()


def test_age_with_defect_owes_age() -> None:
    memory = MagicMock()
    out = _run(_plan(base_sha=None, created_days=8), memory, validate=lambda _p: DEFECT)
    assert out.kind is RefreshKind.REVISE_OWED
    assert out.reason == DEFECT
    memory.stamp_refresh_owed.assert_called_once_with("p1", "age")


@pytest.mark.parametrize(("triggers", "expected"), [
    ({"critic", "feedback", "promotion", "age"}, "critic"),
    ({"feedback", "promotion", "age"}, "feedback"),
    ({"promotion", "age"}, "promotion"),
    ({"overlap", "age"}, "overlap"),
    ({"age"}, "age"),
])
def test_trigger_precedence(
    monkeypatch: pytest.MonkeyPatch, triggers: set[str], expected: str,
) -> None:
    monkeypatch.setattr(plan_refresh, "detect_triggers", lambda *a, **k: frozenset(triggers))
    memory = MagicMock()
    _run(_plan(base_sha=None), memory, validate=lambda _p: DEFECT)
    memory.stamp_refresh_owed.assert_called_once_with("p1", expected)


def test_revise_owed_idempotent(mem_fs: dict[str, str]) -> None:
    plan = _plan(base_sha=None, created_days=8)
    mem = _real(mem_fs, plan)
    gates = _Gates()
    _run(plan, mem, validate=lambda _p: DEFECT, gates=gates)
    reloaded = mem.get_plan("p1")
    assert reloaded is not None
    reloaded.reviewer_feedback = [PlanFeedback(feedback_id="f", text="t")]
    out = _run(reloaded, mem, validate=lambda _p: DEFECT, gates=gates)
    assert out.kind is RefreshKind.REVISE_OWED
    assert [r.action for r in gates.rows] == ["revise_owed"]
    got = mem.get_plan("p1")
    assert got is not None
    assert got.refresh_trigger == "age"
    assert got.status == "pending_review"


def test_refresh_plan_has_no_reviser() -> None:
    assert "reviser" not in inspect.signature(refresh_plan).parameters


# ── AC11: stale:age backstop ─────────────────────────────────────────────────


def test_stale_age_at_21_days(mem_fs: dict[str, str]) -> None:
    plan = _plan(base_sha=None, created_days=21)
    plan.refresh_trigger = "age"
    mem = _real(mem_fs, plan)
    gates, levers = _Gates(), _Levers()
    out = _run(plan, mem, validate=lambda _p: DEFECT, gates=gates, levers=levers)
    assert out.kind is RefreshKind.STALE_AGE
    assert out.reason == "[stale:age]"
    assert len(levers.rows) == 1
    row = levers.rows[0]
    assert row.lever == "mark_plan_obsolete"
    assert row.args == ["p1", "[stale:age]"]
    assert row.verified is True
    assert row.result is True
    got = mem.get_plan("p1")
    assert got is not None
    assert got.status == "obsolete"
    assert [r.action for r in gates.rows] == ["stale_age"]


def test_first_sight_past_bound_owes_before_retiring(mem_fs: dict[str, str]) -> None:
    plan = _plan(base_sha=None, created_days=30)
    mem = _real(mem_fs, plan)
    levers = _Levers()
    out = _run(plan, mem, validate=lambda _p: DEFECT, levers=levers)
    assert out.kind is RefreshKind.REVISE_OWED
    assert levers.rows == []
    got = mem.get_plan("p1")
    assert got is not None
    assert got.refresh_trigger == "age"
    assert _run(got, mem, validate=lambda _p: DEFECT).kind is RefreshKind.STALE_AGE


def test_twenty_days_still_owes_revise() -> None:
    plan = _plan(base_sha=None, created_days=20)
    plan.refresh_trigger = "age"
    out = _run(plan, MagicMock(), validate=lambda _p: DEFECT)
    assert out.kind is RefreshKind.REVISE_OWED


def test_old_clean_plan_restamped() -> None:
    memory = MagicMock()
    memory.stamp_plan_refreshed.return_value = True
    assert _run(_plan(base_sha=None, created_days=30), memory).kind is RefreshKind.RESTAMPED


def test_restamp_race_is_noop() -> None:
    memory = MagicMock()
    memory.stamp_plan_refreshed.return_value = False
    gates = _Gates()
    out = _run(_plan(base_sha=None, created_days=8), memory, gates=gates)
    assert out.kind is RefreshKind.NOOP
    assert gates.rows == []


# ── AC12: m4_validator ───────────────────────────────────────────────────────


def _record(calls: list[tuple[str, dict[str, object]]], name: str,
            result: tuple[Defect, ...]) -> object:
    def fake(*_args: object, **kwargs: object) -> tuple[Defect, ...]:
        calls.append((name, kwargs))
        return result
    return fake


@pytest.mark.parametrize(("refusing", "expected_calls"), [
    ("targets", ["targets"]),
    ("shape", ["targets", "shape"]),
    ("criteria", ["targets", "shape", "criteria"]),
    (None, ["targets", "shape", "criteria"]),
])
def test_m4_validator_order(
    monkeypatch: pytest.MonkeyPatch, refusing: str | None, expected_calls: list[str],
) -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    codes = {"targets": "V4", "shape": "V5", "criteria": "V6"}
    for name in codes:
        result = (Defect(codes[name], "bad", name),) if name == refusing else ()  # type: ignore[arg-type]
        monkeypatch.setattr(plan_refresh, f"check_{name}", _record(calls, name, result))
    validate = m4_validator(TreeView(Path("/r"), frozenset({"a.py"})))
    got = validate(_plan())
    assert [c[0] for c in calls] == expected_calls
    if refusing is None:
        assert got is None
        reader = calls[0][1]["reader"]
        assert calls[0][1] == {"reader": reader}
        assert calls[1][1] == {"reader": reader}
        assert calls[2][1] == {
            "require_verify_ref": False, "scope_check": None, "reader": reader,
        }
    else:
        assert got == Defect(codes[refusing], "bad", refusing).reason  # type: ignore[arg-type]


def test_m4_validator_real_legacy_plan_clean(mem_fs: dict[str, str]) -> None:
    root = Path("/fake/repo")
    mem_fs[str(root / "a.py")] = "x = 1\n"
    mem_fs[str(root / "b.py")] = "y = 2\n"
    validate = m4_validator(TreeView(root, frozenset({"a.py", "b.py"})))
    assert validate(_plan()) is None


def test_m4_validator_refuses_empty_tree() -> None:
    with pytest.raises(ValueError):
        m4_validator(TreeView(Path("/r"), frozenset()))


# ── AC13: the sweep ──────────────────────────────────────────────────────────


def _sweep(mem: Memory, validate: object, **kwargs: object) -> tuple[plan_refresh.RefreshOutcome, ...]:
    return refresh_pending_plans(
        mem, vcs=_vcs(), head_sha=HEAD, validate=validate,  # type: ignore[arg-type]
        now=NOW, lever_attempts=_Levers(), gate_activations=_Gates(),
        **kwargs,  # type: ignore[arg-type]
    )


def test_sweep_visits_pending_oldest_first(mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    mem = _real(
        mem_fs,
        _plan("young", created_days=8, base_sha=None),
        _plan("old", created_days=9, base_sha=None),
        _plan("appr", created_days=10, base_sha=None, status="approved"),
        _plan("obs", created_days=10, base_sha=None, status="obsolete"),
    )
    before = {pid: mem.get_plan(pid) for pid in ("appr", "obs")}
    seen: list[str] = []
    out = _sweep(mem, lambda p: seen.append(p.plan_id))
    assert [o.plan_id for o in out] == ["old", "young"]
    assert seen == ["old", "young"]
    assert {pid: mem.get_plan(pid) for pid in ("appr", "obs")} == before
    monkeypatch.setattr(plan_refresh, "MAX_REFRESH_PLANS_PER_SWEEP", 1)
    assert [o.plan_id for o in _sweep(mem, lambda _p: None)] == ["old"]


def test_sweep_explicit_reaches_only_named(mem_fs: dict[str, str]) -> None:
    mem = _real(mem_fs, _plan("p1", base_sha=None), _plan("p2", base_sha=None))
    out = _sweep(mem, lambda _p: None, explicit={"p1": frozenset({"critic"})})
    assert [(o.plan_id, o.kind) for o in out] == [
        ("p1", RefreshKind.REVISE_OWED), ("p2", RefreshKind.NOOP),
    ]


def test_module_shape_no_try_status_or_gap() -> None:
    from typing import get_args

    from maestro.types import PlanStatus

    statuses = set(get_args(PlanStatus))
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    assert not any(isinstance(n, ast.Try) for n in ast.walk(tree))
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for operand in (node.left, *node.comparators):
                assert not (isinstance(operand, ast.Constant) and operand.value in statuses)
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            assert "gap:" not in node.value


# ── AC14: shrink-only ownership of Memory.refine_plan ────────────────────────

_OWNER = "maestro/planning/plan_refresh.py"
#: Shrink-only legacy callers of ``refine_plan`` outside the owner.
_REFINE_PLAN_LEGACY_CALLERS = frozenset({("maestro/evolution.py", "_apply_curate_refine")})


def _refine_plan_hits(rel_path: str, source: str) -> set[tuple[str, str]]:
    tree = ast.parse(source)
    funcs = line_to_function(tree)
    hits: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        is_attr = isinstance(node, ast.Attribute) and node.attr == "refine_plan"
        is_getattr = (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value == "refine_plan"
        )
        if is_attr or is_getattr:
            hits.add((rel_path, funcs.get(node.lineno, "<module>")))
    return hits


def _non_owner_hits(hits: set[tuple[str, str]]) -> set[tuple[str, str]]:
    return {h for h in hits if h[0] != _OWNER}


def _scan_tree() -> set[tuple[str, str]]:
    hits: set[tuple[str, str]] = set()
    for path in sorted((REPO / "maestro").rglob("*.py")):
        rel = path.relative_to(REPO).as_posix()
        hits |= _refine_plan_hits(rel, path.read_text(encoding="utf-8"))
    return hits


def test_refine_plan_callers_pinned() -> None:
    hits = _non_owner_hits(_scan_tree())
    assert hits <= _REFINE_PLAN_LEGACY_CALLERS
    assert hits >= _REFINE_PLAN_LEGACY_CALLERS


_SYNTHETIC = '''
def refine_plan(self):
    """Mentions refine_plan in a docstring."""

def f(m):
    m.refine_plan('p', rationale='x')

def g(m):
    return getattr(m, 'refine_plan')
'''


def test_refine_plan_pin_controls() -> None:
    hits = _refine_plan_hits("maestro/other.py", _SYNTHETIC)
    assert hits == {("maestro/other.py", "f"), ("maestro/other.py", "g")}
    owner_hits = _refine_plan_hits(_OWNER, _SYNTHETIC)
    assert owner_hits == {(_OWNER, "f"), (_OWNER, "g")}
    assert _non_owner_hits(owner_hits) == set()
    assert _non_owner_hits(hits) == hits
