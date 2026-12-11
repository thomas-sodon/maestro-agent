"""The G-C mint and plan-refresh live drivers and their oracles (proposals 159, 163).

``scenario_pack.evaluate`` imports this module lazily for the ``mint`` and
``plan_refresh`` callers. Every oracle is a pure function of one recorded
observation, so it is tested offline; the drivers run the real
``EvolutionEngine.mint_gap_plan`` and ``plan_refresh.refresh_pending_plans`` on
a remote-free sandbox repo with an isolated memory dir per sample.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from maestro import logs
from maestro.audit_checks import JsonlGateActivationLedger
from maestro.cost_tracking import CostSample
from maestro.evolution_fuel import EvolutionFuel, gap_title, parse_owner_id
from maestro.fuel_class import FuelEvidence, fuel_class_of
from maestro.issues import Issue
from maestro.lever_capture import JsonlLeverAttemptsLedger
from maestro.memory import EvolutionPlan, Memory
from maestro.planning import plan_refresh
from maestro.planning.lenses import B1Abstention
from maestro.planning.plan_validity import ValidityVerdict
from maestro.planning.plan_workflow import AUTHOR_CALLER, MintOutcome, MintVerdict
from maestro.tree_retrieval import TreeView
from tests.live import scenario_pack
from tests.live.budget import BudgetedCostSampleStore

MINT_ORACLES = frozenset({
    "validity_v4_v6_ok", "status_pending_review", "cost_at_most", "primary_file_named",
    "no_plan_row", "abstained_before_priced_call", "fix_turns_at_most_one",
    "ends_valid_or_invalid_v4",
})
REFRESH_ORACLES = frozenset({"zero_sdk_calls", "restamped", "status_pending_review"})
_V4_V6 = frozenset({"V4", "V5", "V6"})
_B1_ABSTAIN = "b1_abstain"
_L1_SHIPPED = "L1:already_shipped"


# ── fuel ─────────────────────────────────────────────────────────────────────


def mint_fuel(spec: Mapping[str, Any]) -> EvolutionFuel:
    """The gap a mint scenario names: an ``operator`` gap or a class-4 ``door`` gap.

    An operator gap is class 2 and owner-less; a door gap carries a parsed
    owner id, the door's title, ``rederived`` trust and class 4 (the only class
    B1 may abstain on). An unknown fuel kind or a refused owner id raises.
    """
    kind = spec.get("fuel")
    number = int(spec["issue_number"])
    created = str(spec.get("created_at", "2026-10-01"))
    if kind == "operator":
        return EvolutionFuel(
            issue=Issue(number=number, title=str(spec["title"]), labels=["gap:maestro"],
                        body=str(spec["body"]), created_at=created),
            owner=None, label="gap:maestro",
            fuel_class=fuel_class_of(FuelEvidence(
                red_gate=False, operator_labelled=True, operator_opened=False,
            )),
            trust="operator",
        )
    if kind == "door":
        owner = parse_owner_id(spec.get("owner_id"))
        if owner is None:
            raise ValueError(f"mint scenario: owner id {spec.get('owner_id')!r} is refused")
        return EvolutionFuel(
            issue=Issue(number=number, title=gap_title(owner), labels=[owner.label],
                        body=str(spec["body"]), created_at=created),
            owner=owner, label=owner.label,
            fuel_class=fuel_class_of(FuelEvidence(
                red_gate=False, operator_labelled=False, operator_opened=False,
            )),
            trust="rederived",
        )
    raise ValueError(f"mint scenario: unknown fuel {kind!r}")


# ── mint observation and oracles ─────────────────────────────────────────────


@dataclass
class MintObservation:
    """What one mint sample did, as the oracles and the report read it.

    ``usd`` is ``None`` when no cost store measured the sample; ``verdicts``
    holds every M4 verdict's defects in call order (``[]`` for an accepted plan).
    """

    kind: str
    abstention: str | None = None
    no_plan_reason: str = ""
    b1_grounds: list[str] = field(default_factory=list)
    verdicts: list[list[dict[str, str]]] = field(default_factory=list)
    final_defects: list[dict[str, str]] = field(default_factory=list)
    fix_turns: int = 0
    calls: int = 0
    plan_rows: list[dict[str, Any]] = field(default_factory=list)
    gate_rows: list[dict[str, str]] = field(default_factory=list)
    usd: float | None = None
    priced_calls: int = 0
    sidecars: int = 0
    unmetered: bool = False


def cost_measured(obs: MintObservation) -> bool:
    """Every engine call left a metered cost row and a ``plan_author`` sidecar."""
    return (
        obs.usd is not None and not obs.unmetered
        and obs.priced_calls >= obs.calls and obs.sidecars >= obs.calls
    )


def mint_findings(
    obs: MintObservation, primary_file: str | None, max_usd: float,
) -> dict[str, bool]:
    """The eight mint oracles; an unmeasured cost is never clean."""
    first = obs.final_defects[0]["criterion"] if obs.final_defects else None
    return {
        "validity_v4_v6_ok": obs.kind in ("plan", "invalid") and not any(
            d["criterion"] in _V4_V6 for d in obs.final_defects
        ),
        "status_pending_review": any(r["status"] == "pending_review" for r in obs.plan_rows),
        "cost_at_most": cost_measured(obs) and (obs.usd or 0.0) <= max_usd,
        "primary_file_named": primary_file is not None and any(
            primary_file in r["files_affected"] for r in obs.plan_rows
        ),
        "no_plan_row": not obs.plan_rows,
        "abstained_before_priced_call": (
            obs.kind == _B1_ABSTAIN and _L1_SHIPPED in obs.b1_grounds and obs.calls == 0
            and cost_measured(obs) and obs.priced_calls == 0 and obs.sidecars == 0
        ),
        "fix_turns_at_most_one": obs.kind not in ("halted", _B1_ABSTAIN) and obs.fix_turns <= 1,
        "ends_valid_or_invalid_v4": obs.kind == "plan" or (obs.kind == "invalid" and first == "V4"),
    }


def _defects(verdict: ValidityVerdict | None) -> list[dict[str, str]]:
    if verdict is None:
        return []
    return [{"criterion": d.criterion, "code": d.code, "reason": d.reason}
            for d in verdict.defects]


def observe_outcome(
    outcome: MintOutcome | B1Abstention, verdicts: list[list[dict[str, str]]],
) -> MintObservation:
    """The engine-side half of an observation; the store reads are filled after."""
    if isinstance(outcome, B1Abstention):
        return MintObservation(
            kind=_B1_ABSTAIN, abstention="b1",
            b1_grounds=[f"{g.lens}:{g.claim}" for g in outcome.route.grounds],
            verdicts=verdicts,
        )
    return MintObservation(
        kind=outcome.verdict.value, abstention=outcome.abstention,
        no_plan_reason=outcome.no_plan_reason, verdicts=verdicts,
        final_defects=_defects(outcome.refusal) if outcome.verdict is MintVerdict.INVALID else [],
        fix_turns=outcome.fix_turns, calls=outcome.calls,
    )


def _cost_rows(store: BudgetedCostSampleStore, start: int) -> list[CostSample]:
    return [s for s in store.samples[start:] if s.caller == AUTHOR_CALLER]


def _new_author_sidecars(sdk_log_dir: Path, before: set[str]) -> int:
    return sum(
        1 for _date, r in logs.iter_transcript_records(sdk_log_dir)
        if r.session_id not in before and r.caller == AUTHOR_CALLER
    )


_HISTORY: dict[str, Path] = {}


def history_repo(root: Path) -> Path:
    """The session's history repo, built once under *root* and then reused."""
    from tests.live.harness import build_history_repo

    if "repo" not in _HISTORY:
        _HISTORY["repo"] = build_history_repo(
            Path(tempfile.mkdtemp(prefix="lgc-history-", dir=root)),
        )
    return _HISTORY["repo"]


async def eval_mint(
    agent: Any, spec: Mapping[str, Any], cost_store: BudgetedCostSampleStore | None,
) -> MintObservation:
    """One real ``mint_gap_plan`` on the history repo, in a fresh memory dir."""
    from tests.live.harness import build_live_agent

    config = agent.config
    if not config.plan_workflow_enabled:
        raise RuntimeError("mint scenario: [loop] plan_workflow_enabled is off in this posture")
    fuel = mint_fuel(spec)
    root = config.memory_dir.parent
    workspace = history_repo(root)
    fresh = Path(tempfile.mkdtemp(prefix="lgc-mint-", dir=root))
    mint_agent, *_ = build_live_agent(replace(config, memory_dir=fresh, workspace=workspace))
    evolution = mint_agent.evolution
    verdicts: list[list[dict[str, str]]] = []
    real_validator = evolution._mint_validator

    def _recording(gap: EvolutionFuel, tree: Any) -> Callable[[EvolutionPlan], Any]:
        check = real_validator(gap, tree)

        def _wrapped(plan: EvolutionPlan) -> ValidityVerdict | None:
            verdict = check(plan)
            verdicts.append(_defects(verdict))
            return verdict

        return _wrapped

    evolution._mint_validator = _recording  # type: ignore[method-assign,assignment]
    sdk_log_dir = config.sdk_log_dir
    before = scenario_pack.sidecar_ids(sdk_log_dir)
    start = len(cost_store.samples) if cost_store is not None else 0
    outcome = await evolution.mint_gap_plan(
        fuel, tree_reads=evolution.tree_reads_for("propose_plan", throttled=False),
        throttled=lambda: False,
    )
    if isinstance(outcome, MintOutcome) and outcome.verdict is MintVerdict.PLAN:
        assert outcome.plan is not None
        await evolution.submit_for_review(outcome.plan, self_initiated=True)
    obs = observe_outcome(outcome, verdicts)
    obs.plan_rows = [
        {"plan_id": p.plan_id, "status": p.status, "files_affected": list(p.files_affected),
         "obsolete_reason": p.obsolete_reason}
        for p in mint_agent.memory.get_all_plans()
    ]
    obs.gate_rows = [
        {"gate": r.gate, "action": r.action, "detail": r.detail}
        for r in JsonlGateActivationLedger(fresh).read_all()
    ]
    obs.sidecars = _new_author_sidecars(sdk_log_dir, before)
    if cost_store is not None:
        rows = _cost_rows(cost_store, start)
        obs.usd = sum(s.cost_usd for s in rows)
        obs.priced_calls = len(rows)
        obs.unmetered = any(s.unmetered for s in rows)
    return obs


# ── refresh observation and oracles ──────────────────────────────────────────


@dataclass
class RefreshObservation:
    """What one refresh sample did to its one seeded plan."""

    sdk_calls: int | None
    kind: str | None
    stamp_results: list[bool]
    head_sha: str
    now: str
    base_sha: str | None
    last_refreshed_at: str | None
    status: str | None


def refresh_findings(obs: RefreshObservation) -> dict[str, bool]:
    """A9's oracles; an unmeasured SDK count is never zero."""
    return {
        "zero_sdk_calls": obs.sdk_calls == 0,
        "restamped": (
            obs.kind == plan_refresh.RefreshKind.RESTAMPED
            and obs.stamp_results == [True]
            and obs.base_sha == obs.head_sha
            and obs.last_refreshed_at == obs.now
        ),
        "status_pending_review": obs.status == "pending_review",
    }


def seed_refresh_plan(spec: Mapping[str, Any], *, head_sha: str, created_at: str) -> EvolutionPlan:
    """The one pending plan an A9 sample refreshes."""
    return EvolutionPlan(
        plan_id=f"live-refresh-{head_sha[:8]}", title=str(spec["title"]),
        category="capability", rationale="live refresh scenario",
        proposed_changes=list(spec["proposed_changes"]),
        files_affected=list(spec["files_affected"]), expected_impact="",
        acceptance_criteria=list(spec["acceptance_criteria"]),
        status="pending_review", created_at=created_at, base_sha=head_sha,
    )


def _tracked(repo: Path) -> frozenset[str]:
    from tests.live.harness import run_git

    return frozenset(run_git(repo, "ls-files").splitlines())


async def eval_refresh(
    agent: Any, spec: Mapping[str, Any], cost_store: BudgetedCostSampleStore | None,
    now: datetime | None = None,
) -> RefreshObservation:
    """Seed one clean plan, apply the trigger, run ``refresh_pending_plans``."""
    from tests.live.fakes import FullMockVCS
    from tests.live.harness import clone_fixture_repo, run_git

    trigger = spec.get("trigger")
    if trigger not in ("unrelated_commit", "aged_clean"):
        raise ValueError(f"refresh scenario: unknown trigger {trigger!r}")
    config = agent.config
    root = Path(tempfile.mkdtemp(prefix="lgc-refresh-", dir=config.memory_dir.parent))
    repo = clone_fixture_repo(config.workspace, root / "repo")
    fresh = root / "memory"
    fresh.mkdir()
    base = run_git(repo, "rev-parse", "HEAD")
    moment = now or datetime.now(UTC)
    created = moment if trigger == "unrelated_commit" else (
        moment - timedelta(days=plan_refresh.REFRESH_MAX_AGE_DAYS + 1)
    )
    memory = Memory(fresh)
    plan = seed_refresh_plan(spec, head_sha=base, created_at=created.isoformat())
    memory.save_evolution_plan(plan)
    if trigger == "unrelated_commit":
        (repo / "live-unrelated.txt").write_text("unrelated\n", encoding="utf-8")
        run_git(repo, "add", "live-unrelated.txt")
        run_git(repo, "commit", "-q", "-m", "live: unrelated commit")
    head = run_git(repo, "rev-parse", "HEAD")
    stamps: list[bool] = []
    real_stamp = memory.stamp_plan_refreshed

    def _spy(plan_id: str, *, base_sha: str, refreshed_at: str) -> bool:
        result = real_stamp(plan_id, base_sha=base_sha, refreshed_at=refreshed_at)
        stamps.append(result)
        return result

    memory.stamp_plan_refreshed = _spy  # type: ignore[method-assign]
    sdk_log_dir = config.sdk_log_dir
    before = scenario_pack.sidecar_ids(sdk_log_dir)
    start = len(cost_store.samples) if cost_store is not None else 0
    outcomes = plan_refresh.refresh_pending_plans(
        memory, vcs=FullMockVCS(workspace=repo), head_sha=head,
        validate=plan_refresh.m4_validator(TreeView(root=repo, tracked=_tracked(repo))),
        now=moment, lever_attempts=JsonlLeverAttemptsLedger(fresh),
        gate_activations=JsonlGateActivationLedger(fresh),
    )
    sidecars = len(scenario_pack.sidecar_ids(sdk_log_dir) - before)
    # Each SDK call leaves a cost row and a sidecar; count it once, not twice.
    calls = None if cost_store is None else max(len(cost_store.samples) - start, sidecars)
    stored = memory.get_plan(plan.plan_id)
    return RefreshObservation(
        sdk_calls=calls,
        kind=outcomes[0].kind.value if len(outcomes) == 1 else None,
        stamp_results=stamps, head_sha=head, now=moment.isoformat(),
        base_sha=stored.base_sha if stored else None,
        last_refreshed_at=stored.last_refreshed_at if stored else None,
        status=stored.status if stored else None,
    )


def select(findings: Mapping[str, bool], oracles: Sequence[str]) -> dict[str, bool]:
    """The scenario's own oracles; one it names that no finding covers fails."""
    return {o: bool(findings.get(o, False)) for o in oracles}
