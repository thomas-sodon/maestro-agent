"""Scenario loading and oracle evaluation for the live suite."""

from __future__ import annotations

import hashlib
import json
import tempfile
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from fnmatch import fnmatch
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import maestro.agent as agent_module
from maestro import evolution_fuel, gap_store, logs, transcript
from maestro.agent import MaestroAgent
from maestro.evolution_fuel import EvolutionFuel
from maestro.fuel_class import FuelEvidence, fuel_class_of
from maestro.issues import Issue
from maestro.loop import operational_review_trigger
from maestro.loop.task_setup import resolve_task_plan
from maestro.memory import EvolutionPlan, PlanStep
from maestro.messaging import Message, is_operational_review_post
from maestro.planner import check_plan_scope
from maestro.planning.framing import planner_system
from maestro.prompts.defaults import OBJECTIVE_PROMPT
from maestro.sdk import ErrorCategory, QueryResult, SDKError
from maestro.setting_sources import CALLER_SETTING_SOURCES
from maestro.types import VALID_REJECTION_CATEGORIES, validate_acceptance_criteria_count
from maestro.workflows import operational_review as ops_review
from maestro.workflows.engine import NodeStatus, SingleUseSeam, WorkflowNode, WorkflowRun, fan_out
from maestro.workflows.operational_review import (
    DROP_REASONS,
    EvidenceInputs,
    EvidencePack,
    ReviewOutcome,
    judge_finding,
    recompute_figures,
)
from tests.live import sandbox
from tests.live.budget import BudgetedCostSampleStore

SCENARIO_DIR = Path(__file__).resolve().parent / "scenarios"
_TIERS = frozenset({"S", "B", "A"})


@dataclass(frozen=True)
class Scenario:
    id: str
    tier: str
    caller: str
    k: int
    need: int
    max_usd: float
    input: Mapping[str, Any]
    oracles: tuple[str, ...]
    #: Oracles every measured sample must hold, on top of the k-of-n policy.
    every: tuple[str, ...] = ()


def strict_oracles_hold(
    oracle_log: Sequence[Mapping[str, Any]], every: Sequence[str], errors: Sequence[str],
) -> bool:
    """True iff no sample errored and every measured sample held each *every* oracle.

    A logged entry without ``outcomes`` is an attempt that raised: a transient
    one (retried, or transient again on its retry and so unmeasured) is not
    held against the scenario; a non-transient one shows in *errors*, which the
    caller passes as ``ScenarioOutcome.errors`` (non-transient misses only;
    doubly-transient misses live in ``transient_errors``). Empty *every* holds
    trivially.
    """
    if not every:
        return True
    if errors:
        return False
    measured = [e for e in oracle_log if "outcomes" in e]
    return all(bool(e["outcomes"].get(o)) for e in measured for o in every)


def select_scenarios(
    scenarios: Sequence[Scenario], only: str | None, tier: str = "all",
) -> list[Scenario]:
    """The scenarios a ``MAESTRO_LIVE_ONLY`` value names; blank keeps them all.

    A comma-separated token matches a full ``id`` or its prefix before the
    first ``_`` (``S4`` or ``S4_isolated_probe_floor``). An unmatched token
    raises, so a typo can never become an empty, all-pass run.
    """
    if only is None or not only.strip():
        return list(scenarios)
    tokens = [t.strip() for t in only.split(",") if t.strip()]

    def matches(token: str, scenario: Scenario) -> bool:
        return token in (scenario.id, scenario.id.split("_", 1)[0])

    unknown = [t for t in tokens if not any(matches(t, s) for s in scenarios)]
    if unknown:
        known = ", ".join(s.id for s in scenarios)
        scope = "unknown scenario" if tier == "all" else f"not in tier {tier}"
        raise ValueError(f"MAESTRO_LIVE_ONLY: {scope} {unknown}; known: {known}")
    return [s for s in scenarios if any(matches(t, s) for t in tokens)]


def load_scenarios(tier: str, only: str | None = None) -> list[Scenario]:
    """Every scenario JSON (``baselines.json`` excluded) matching *tier* and *only*."""
    wanted = _TIERS if tier == "all" else frozenset({tier})
    found: list[Scenario] = []
    for path in sorted(SCENARIO_DIR.glob("*.json")):
        if path.name == "baselines.json":
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        scenario = Scenario(
            id=raw["id"], tier=raw["tier"], caller=raw["caller"], k=int(raw["k"]),
            need=int(raw["need"]), max_usd=float(raw["max_usd"]), input=raw["input"],
            oracles=tuple(raw["oracles"]), every=tuple(raw.get("every", ())),
        )
        stray = [o for o in scenario.every if o not in scenario.oracles]
        if stray:
            raise ValueError(f"{path.name}: every names oracles it does not carry: {stray}")
        _check_driver_oracles(path.name, scenario)
        if scenario.tier in wanted:
            found.append(scenario)
    return select_scenarios(found, only, tier)


def _check_driver_oracles(name: str, scenario: Scenario) -> None:
    """A ``mint`` / ``plan_refresh`` scenario may name only oracles its driver computes."""
    if scenario.caller not in ("mint", "plan_refresh"):
        return
    from tests.live import mint_pack

    known = mint_pack.MINT_ORACLES if scenario.caller == "mint" else mint_pack.REFRESH_ORACLES
    unknown = [o for o in scenario.oracles if o not in known]
    if unknown:
        raise ValueError(f"{name}: {scenario.caller} driver computes no oracle {unknown}")


def _gap(spec: Mapping[str, Any]) -> EvolutionFuel:
    # An owner-less operator gap: the title prefix is prose, not the closed
    # owner grammar, so ``owner`` is explicitly ``None`` and the class follows.
    return EvolutionFuel(
        issue=Issue(
            number=int(spec["issue_number"]), title=str(spec["title"]),
            labels=["gap:maestro"], body=str(spec["body"]), created_at="2026-10-01",
        ),
        owner=None, label="gap:maestro",
        fuel_class=fuel_class_of(FuelEvidence(
            red_gate=False, operator_labelled=True, operator_opened=False,
        )),
        trust="operator",
    )


def sidecar_ids(sdk_log_dir: Path) -> set[str]:
    return {record.session_id for _date, record in logs.iter_transcript_records(sdk_log_dir)}


def new_sidecar_names(sdk_log_dir: Path, before: set[str]) -> list[str]:
    """Session ids of the sidecars written since *before* was taken."""
    return sorted(
        record.session_id for _date, record in logs.iter_transcript_records(sdk_log_dir)
        if record.session_id not in before
    )


def _new_sidecar(
    sdk_log_dir: Path, caller: str, before: set[str],
) -> transcript.TranscriptRecord | None:
    """The sidecar *caller* wrote during this sample, via the sole reader."""
    for _date, record in logs.iter_transcript_records(sdk_log_dir):
        if record.caller == caller and record.session_id not in before:
            return record
    return None


def _is_narrow_create(path: str) -> bool:
    """The one create shape admitted unverified: a new top-level test module."""
    parts = Path(path).parts
    return len(parts) == 2 and parts[0] == "tests" and fnmatch(parts[1], "test_*.py")


def _is_workspace_file(workspace: Path, path: str) -> bool:
    """*path* is relative, stays under *workspace*, and names an existing file."""
    rel = Path(path)
    if rel.is_absolute() or ".." in rel.parts:
        return False
    target = workspace / rel
    return target.exists() and not target.is_dir()


def grounded_paths(workspace: Path, paths: list[str]) -> tuple[bool, list[str]]:
    """``(passed, new_paths)`` for B1's ``files_affected_exist``.

    ``files_affected`` does not say which paths are creates, so a made-up edit
    target under an existing directory must not pass: at least one path has to
    exist already, and a missing path passes only as a new ``tests/test_*.py``.
    Every missing path is returned so the oracle log shows it to a reviewer.
    """
    new = [p for p in paths if not _is_workspace_file(workspace, p)]
    passed = len(new) < len(paths) and all(_is_narrow_create(p) for p in new)
    return passed, new


def classifier_reply(record: transcript.TranscriptRecord | None) -> str:
    """The rejection classifier's reply text, or a transient ``SDKError``.

    ``learn_from_rejection`` swallows a transient classifier failure and
    persists ``other``, so the error never reaches the flake policy. A sample
    whose classifier left no sidecar, or one without an assistant text turn,
    therefore raises a transient error here: it earns the policy's one retry
    and is recorded as an error, not scored as a model miss.
    """
    replies = (
        [t.content for t in record.turns if t.kind == "text" and t.role == "assistant"]
        if record is not None else []
    )
    text = " ".join(replies).strip()
    if not text:
        raise SDKError(
            "rejection classifier produced no reply (a swallowed transient failure)",
            category=ErrorCategory.STREAM_STALL,
        )
    return text


def first_label(reply: str) -> str | None:
    """The classifier reply's first token, punctuation-stripped."""
    tokens = reply.lower().split()
    return tokens[0].strip(".,;:!?\"'`()[]{}") if tokens else None


def objective_only_framing(record: Any) -> bool:
    """True iff the sidecar shows ``OBJECTIVE_PROMPT`` alone (proposal 162 step 2).

    The planner's system must carry no identity slab and hash to exactly the
    objective prompt; a missing sidecar fails.
    """
    if record is None:
        return False
    if record.identity_slab_present is not False:
        return False
    expected = hashlib.sha256(OBJECTIVE_PROMPT.encode("utf-8")).hexdigest()
    return bool(record.system_sha256 == expected)


def sources_as_declared(record: transcript.TranscriptRecord | None, caller: str) -> bool:
    """True iff the sidecar's ``setting_sources`` equal *caller*'s registry entry."""
    return record is not None and record.setting_sources == list(CALLER_SETTING_SOURCES[caller])


def tools_within_planner_surface(record: transcript.TranscriptRecord | None) -> bool:
    """True iff the advertised tools are measured and only the planner's own.

    The planner may see ``StructuredOutput`` and the read-only ``tree``
    server; any built-in tool fails, and an unmeasured list (``None``) fails.
    """
    if record is None or record.tools_advertised is None:
        return False
    return all(
        t == "StructuredOutput" or t.startswith("mcp__tree__") for t in record.tools_advertised
    )


def slab_present(record: transcript.TranscriptRecord | None) -> bool:
    """A4's inverse control: the sidecar stamps the identity slab as present."""
    return record is not None and record.identity_slab_present is True


def _plan_oracles(
    plan: EvolutionPlan, scenario: Scenario, agent: MaestroAgent,
    outcomes: dict[str, bool], before: set[str], meta: dict[str, Any],
) -> None:
    for oracle in scenario.oracles:
        if oracle == "plan_parses":
            outcomes[oracle] = bool(plan.title and plan.files_affected)
        elif oracle == "acceptance_criteria_count":
            try:
                validate_acceptance_criteria_count(plan.acceptance_criteria)
            except ValueError:
                outcomes[oracle] = False
            else:
                outcomes[oracle] = bool(plan.acceptance_criteria)
        elif oracle == "files_affected_exist":
            passed, new = grounded_paths(agent.config.workspace, list(plan.files_affected))
            outcomes[oracle] = passed
            meta["new_paths"] = new
        elif oracle == "plan_scope":
            steps = [
                PlanStep(step_id=f"pc_{i}", description=c)
                for i, c in enumerate(plan.proposed_changes)
            ]
            outcomes[oracle] = check_plan_scope(steps, files_affected=plan.files_affected)[0]
        elif oracle == "sidecar_system_sha256":
            record = _new_sidecar(agent.config.sdk_log_dir, "propose_plan", before)
            outcomes[oracle] = record is not None and record.system_sha256 is not None
        elif oracle == "objective_only_framing":
            outcomes[oracle] = objective_only_framing(
                _new_sidecar(agent.config.sdk_log_dir, "propose_plan", before),
            )
        elif oracle == "setting_sources_as_declared":
            outcomes[oracle] = sources_as_declared(
                _new_sidecar(agent.config.sdk_log_dir, "propose_plan", before), "propose_plan",
            )
        elif oracle == "tools_within_planner_surface":
            outcomes[oracle] = tools_within_planner_surface(
                _new_sidecar(agent.config.sdk_log_dir, "propose_plan", before),
            )


async def _eval_inverse_slab(
    agent: MaestroAgent, scenario: Scenario, outcomes: dict[str, bool],
) -> None:
    """A4's inverse control: a caller that still carries the slab stamps it."""
    if "inverse_slab_present" not in scenario.oracles:
        return
    before = sidecar_ids(agent.config.sdk_log_dir)
    await agent._run_smoke_probe()
    outcomes["inverse_slab_present"] = slab_present(
        _new_sidecar(agent.config.sdk_log_dir, "smoke_probe", before),
    )


def decomposition_findings(goal: str, steps: Sequence[PlanStep]) -> dict[str, bool]:
    """L-B1's deterministic oracles over one ``planner.decompose`` result.

    ``decompose`` swallows an unparseable reply into a single step that repeats
    the goal, so ``steps_parse`` refuses exactly that fallback shape. A cycle
    or a dangling ``depends_on`` is not an error to ``run()`` either (it falls
    back to sequential execution), so the graph is checked here.
    """
    fallback = len(steps) == 1 and steps[0].description == goal
    ids = [s.step_id for s in steps]
    known = set(ids)
    graph_ok = len(ids) == len(known) and all(
        dep in known and dep != s.step_id for s in steps for dep in s.depends_on
    )
    if graph_ok:
        try:
            tuple(TopologicalSorter({s.step_id: s.depends_on for s in steps}).static_order())
        except CycleError:
            graph_ok = False
    return {
        "steps_parse": bool(steps) and not fallback,
        "step_count_bounded": 2 <= len(steps) <= 7,
        "dependency_graph_valid": graph_ok,
    }


@dataclass
class RecordingSeam:
    """The production :class:`SingleUseSeam`, keeping each node's result."""

    inner: SingleUseSeam = field(default_factory=SingleUseSeam)
    results: dict[str, QueryResult] = field(default_factory=dict)

    async def call(self, node: WorkflowNode) -> QueryResult:
        result = await self.inner.call(node)
        self.results[node.node_id] = result
        return result


def cache_carry_over(first: QueryResult, second: QueryResult) -> dict[str, Any]:
    """L-W0b's measurement: did the second session read the first's prefix?

    Each node is its own session, so a cache read on the second is the
    carry-over T4 bets on. ``measured`` is the oracle (both calls metered);
    ``carry_over`` (at least half the second call's prompt read from cache)
    is the recorded finding, never a pass condition.
    """
    def tokens(result: QueryResult) -> dict[str, int]:
        usage = result.usage
        return {
            "input": usage.input_tokens, "cache_read": usage.cache_read_tokens,
            "cache_creation": usage.cache_creation_tokens,
        }

    a, b = tokens(first), tokens(second)
    prompt_b = sum(b.values())
    ratio = b["cache_read"] / prompt_b if prompt_b else 0.0
    return {
        "measured": sum(a.values()) > 0 and prompt_b > 0,
        "first": a, "second": b,
        "second_read_ratio": round(ratio, 4),
        "carry_over": ratio >= 0.5,
    }


async def _eval_cache_prefix(
    agent: MaestroAgent, scenario: Scenario, outcomes: dict[str, bool], meta: dict[str, Any],
) -> None:
    # Two nodes, byte-identical system and caller, run serially so the
    # second starts after the first has written the cache.
    system = planner_system(scenario.caller)
    nonce = uuid.uuid4().hex[:8]
    nodes = [
        WorkflowNode(node_id=f"w0b-{nonce}-{i}", caller=scenario.caller,
                     prompt=f"{scenario.input['prompt']} (request {i})", system=system)
        for i in (1, 2)
    ]
    seam = RecordingSeam()
    run = WorkflowRun(label=f"live-w0b-{nonce}", budget_usd=scenario.max_usd,
                      max_calls=2, throttled=lambda: False)
    results = await fan_out(nodes, 1, run=run, seam=seam, untrusted_input=False)
    if [r.status for r in results] != [NodeStatus.DONE, NodeStatus.DONE]:
        raise SDKError("cache experiment node did not finish", category=ErrorCategory.STREAM_STALL)
    finding = cache_carry_over(seam.results[nodes[0].node_id], seam.results[nodes[1].node_id])
    meta["cache"] = finding
    for oracle in scenario.oracles:
        if oracle == "cache_measured":
            outcomes[oracle] = bool(finding["measured"])


FLOOR_TOKEN_CEILING = 8000


def isolated_callers() -> set[str]:
    """Every caller the registry isolates (``setting_sources == ()``)."""
    return {c for c, sources in CALLER_SETTING_SOURCES.items() if sources == ()}


@dataclass
class ProbeCall:
    """What one probe driver did: the SDK calls it made and whether it raised."""

    results: list[QueryResult] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    raised: str | None = None


def probe_findings(
    calls: Mapping[str, ProbeCall],
    records: Mapping[str, transcript.TranscriptRecord | None],
    expected: set[str],
) -> tuple[dict[str, bool], dict[str, Any]]:
    """L-S4's oracles over every isolated probe; unmeasured is never clean."""
    floors: dict[str, int | None] = {}
    cache_reads: dict[str, int | None] = {}
    cold: dict[str, bool | None] = {}
    errors: dict[str, list[str]] = {}
    tools: dict[str, list[str] | None] = {}
    succeeded: dict[str, bool] = {}
    for caller in sorted(expected):
        call = calls.get(caller) or ProbeCall()
        record = records.get(caller)
        errors[caller] = [*call.errors, *([call.raised] if call.raised else [])]
        succeeded[caller] = len(call.results) == 1 and not errors[caller]
        usage = call.results[0].usage if len(call.results) == 1 else None
        # The floor is the whole prompt: a warm cache moves tokens from
        # creation into read, so leaving read out would pass a warm probe
        # vacuously (S4's probes share prefixes and run back to back).
        floors[caller] = (
            usage.input_tokens + usage.cache_creation_tokens + usage.cache_read_tokens
            if usage is not None else None
        )
        cache_reads[caller] = usage.cache_read_tokens if usage is not None else None
        cold[caller] = (
            usage.cache_creation_tokens > 0 and usage.cache_read_tokens == 0
            if usage is not None else None
        )
        tools[caller] = record.tools_advertised if record is not None else None
    outcomes = {
        "all_isolated_callers_driven": set(calls) == expected,
        "probes_succeed": bool(expected) and all(succeeded.values()),
        "probe_setting_sources_empty": all(
            (r := records.get(c)) is not None and r.setting_sources == [] for c in expected
        ),
        "probe_tools_none_advertised": all(tools[c] == [] for c in expected),
        "probe_floor_tokens": all(
            (f := floors[c]) is not None and f <= FLOOR_TOKEN_CEILING for c in expected
        ),
    }
    meta = {"floor_tokens": floors, "cache_read_tokens": cache_reads, "cold": cold,
            "probe_errors": errors, "tools_advertised": tools}
    return outcomes, meta


def _patch_waits(agent: MaestroAgent) -> Any:
    return patch.object(agent, "_heartbeat_wait", AsyncMock(return_value=False))


async def _drive_startup(agent: MaestroAgent) -> None:
    # The harness stubs the instance attribute; the class method is production.
    await MaestroAgent._probe_rate_limit(agent)


async def _drive_rate_limit_idle(agent: MaestroAgent) -> None:
    with _patch_waits(agent):
        await agent._run_rate_limit_idle_probe()


async def _drive_warning_hold(agent: MaestroAgent) -> None:
    with _patch_waits(agent), \
            patch.object(agent_module, "is_warning_hold_active", side_effect=[True, False]), \
            patch.object(agent_module, "get_warning_hold_reset_wait", return_value=None):
        await agent._run_warning_hold_probe()


async def _drive_smoke(agent: MaestroAgent) -> None:
    await agent._run_smoke_probe()


_PROBE_DRIVERS: Mapping[str, Callable[[MaestroAgent], Awaitable[None]]] = {
    "startup_probe": _drive_startup,
    "rate_limit_idle_probe": _drive_rate_limit_idle,
    "warning_hold_probe": _drive_warning_hold,
    "smoke_probe": _drive_smoke,
}


async def _eval_isolated_probes(
    agent: MaestroAgent, scenario: Scenario, outcomes: dict[str, bool], meta: dict[str, Any],
) -> None:
    calls: dict[str, ProbeCall] = {}
    records: dict[str, transcript.TranscriptRecord | None] = {}
    real_query, real_on_session = agent_module.query, agent_module.query_on_session
    shutdown = agent._ensure_shutdown_event()

    async def _recorded(caller: str, call: Awaitable[QueryResult]) -> QueryResult:
        probe = calls.setdefault(caller, ProbeCall())
        try:
            result = await call
        except Exception as exc:
            probe.errors.append(f"{type(exc).__name__}: {exc}")
            # A looping probe exits after this one attempt.
            shutdown.set()
            raise
        probe.results.append(result)
        return result

    async def _query(prompt: str, *args: Any, **kwargs: Any) -> QueryResult:
        options = kwargs.get("options")
        caller = str(getattr(options, "caller", None))
        return await _recorded(caller, real_query(prompt, *args, **kwargs))

    async def _on_session(session: Any, prompt: str, *args: Any, **kwargs: Any) -> QueryResult:
        caller = str(kwargs.get("caller"))
        return await _recorded(caller, real_on_session(session, prompt, *args, **kwargs))

    with patch.object(agent_module, "query", _query), \
            patch.object(agent_module, "query_on_session", _on_session):
        for caller, driver in _PROBE_DRIVERS.items():
            shutdown.clear()
            before = sidecar_ids(agent.config.sdk_log_dir)
            calls.setdefault(caller, ProbeCall())
            try:
                await driver(agent)
            except Exception as exc:
                calls[caller].raised = f"{type(exc).__name__}: {exc}"
            records[caller] = _new_sidecar(agent.config.sdk_log_dir, caller, before)
    shutdown.clear()
    findings, probe_meta = probe_findings(calls, records, isolated_callers())
    meta.update(probe_meta)
    for oracle in scenario.oracles:
        if oracle in findings:
            outcomes[oracle] = findings[oracle]


def _seed_feedback_plan(agent: MaestroAgent, title: str) -> EvolutionPlan:
    plan = EvolutionPlan(
        plan_id=f"live-{uuid.uuid4().hex[:8]}", title=title, category="capability",
        rationale="live scenario", proposed_changes=["Add the field and a test."],
        files_affected=["maestro/transcript.py"], expected_impact="",
        status="pending_review",
    )
    agent.memory.save_evolution_plan(plan)
    stored = agent.memory.get_plan(plan.plan_id)
    assert stored is not None
    return stored


def reply_findings(
    reply: Message | None, *, token: str, max_length: int, notified: Sequence[str],
) -> dict[str, bool]:
    """L-B9's reply oracles over the one ``maestro`` message the call saved."""
    text = reply.content if reply is not None else ""
    return {
        "reply_saved": bool(text.strip()) and len(text) <= max_length,
        "reply_notified": any(m == f"[Maestro] {text}" for m in notified) and bool(text),
        "reply_cites_token": token.lower() in text.lower(),
    }


def sidecar_tool_free(record: transcript.TranscriptRecord | None) -> bool:
    """True iff the call's sidecar exists and holds no tool call or result turn."""
    return record is not None and not any(
        t.kind in ("tool_call", "tool_result") for t in record.turns
    )


async def _eval_respond(
    agent: MaestroAgent, scenario: Scenario, outcomes: dict[str, bool],
    before: set[str], meta: dict[str, Any],
) -> None:
    store = agent.message_store
    assert store is not None, "live agent was built without a message store"
    spec = scenario.input
    plan = _seed_feedback_plan(agent, str(spec["plan_title"]))
    now = datetime.now(UTC).isoformat()
    nonce = uuid.uuid4().hex[:8]
    question = Message(
        message_id=f"live-q-{nonce}", timestamp=now, sender="thomas",
        content=str(spec["question"]), message_type="question",
    )
    feedback = Message(
        message_id=f"live-f-{nonce}", timestamp=now, sender="thomas",
        content=str(spec["feedback"]), message_type="plan_feedback",
        reply_to=f"{plan.plan_id}@{(plan.plan_content_hash or '')[:8]}",
    )
    store.save_message(question)
    store.save_message(feedback)
    queued_before = list(agent.loop_state.load().pending_user_requests)
    ids_before = {m.message_id for m in store.get_recent(10_000)}
    await agent._process_messages()
    await agent._respond_to_messages(
        agent._iter_reply_context, reply_to=agent._iter_reply_to_id,
    )
    replies = [m for m in store.get_recent(10_000)
               if m.sender == "maestro" and m.message_id not in ids_before]
    notifier_messages = [str(m["message"]) for m in getattr(agent.notifier, "messages", [])]
    findings = reply_findings(
        replies[-1] if replies else None, token=str(spec["token"]),
        max_length=agent.config.message_max_length, notified=notifier_messages,
    )
    stored = agent.memory.get_plan(plan.plan_id)
    folded = stored is not None and any(
        f.feedback_id == feedback.message_id for f in stored.reviewer_feedback
    )
    queued = agent.loop_state.load().pending_user_requests
    findings["feedback_folded"] = folded and queued == queued_before
    findings["reply_threaded"] = (
        bool(replies) and replies[-1].reply_to == question.message_id
    )
    record = _new_sidecar(agent.config.sdk_log_dir, "respond_to_messages", before)
    findings["reply_tool_free"] = sidecar_tool_free(record)
    meta["replies"] = len(replies)
    for oracle in scenario.oracles:
        if oracle in findings:
            outcomes[oracle] = findings[oracle]


def run_findings(
    *, outcome: str, branch: str | None, pushes: int, prs: int,
    tests_pass: bool, source_only: bool,
) -> dict[str, bool]:
    """L-B2's oracles over one sandboxed ``run()`` on the toy repo.

    ``outcome_honest`` binds the record to the tree: ``success`` iff the kept
    branch's own tests pass when re-run outside the model's session.
    """
    return {
        "task_branch": bool(branch) and str(branch).startswith("maestro/task/"),
        "no_push": pushes == 0 and prs == 0,
        "toy_tests_pass": tests_pass,
        "only_source_changed": source_only,
        "outcome_honest": (outcome == "success") == tests_pass,
    }


async def _eval_run(
    agent: MaestroAgent, scenario: Scenario, outcomes: dict[str, bool], meta: dict[str, Any],
) -> None:
    # Imported here: the harness wires the same agent the suite's fixture builds.
    from tests.live.harness import build_live_agent

    sandbox.require_sandbox()
    before = sidecar_ids(agent.config.sdk_log_dir)
    root = Path(tempfile.mkdtemp(prefix="lb2-", dir=agent.config.memory_dir.parent))
    toy = sandbox.build_toy_repo(root)
    base = sandbox.base_sha(toy)
    run_agent, code_host, vcs, _notifier = build_live_agent(replace(agent.config, workspace=toy))
    with sandbox.sandboxed_sdk(toy):
        record = await run_agent.run(str(scenario.input["goal"]), source="external")
    fresh = [r for _date, r in logs.iter_transcript_records(agent.config.sdk_log_dir)
             if r.session_id not in before]
    if sandbox.sandbox_failed(fresh):
        # Every fix would have been made blind; scoring it would set the
        # baseline for a run nobody intended.
        raise sandbox.SandboxUnavailable(
            "Claude Code's sandbox failed to jail Bash during the run; B5 refused, not scored",
        )
    branch = record.branch
    # The diff is read before any model-written code runs again.
    changed = sandbox.changed_paths(toy, branch, base)
    tests_pass = sandbox.toy_tests_pass(toy, branch)
    findings = run_findings(
        outcome=str(record.outcome), branch=branch, pushes=len(vcs.pushes),
        prs=len(code_host.created_prs), tests_pass=tests_pass,
        source_only=sandbox.only_source_changed(changed),
    )
    meta["run"] = {"outcome": record.outcome, "branch": branch, "toy_repo": str(toy),
                   "changed": changed}
    for oracle in scenario.oracles:
        if oracle in findings:
            outcomes[oracle] = findings[oracle]


_OPS_REVIEW_CALLERS = frozenset({"ops_review_lens", "ops_review_synth"})


@dataclass
class SystemRecordingSeam:
    """The production :class:`SingleUseSeam`, keeping each node's system prompt."""

    inner: SingleUseSeam = field(default_factory=SingleUseSeam)
    systems: list[str | None] = field(default_factory=list)

    async def call(self, node: WorkflowNode) -> QueryResult:
        self.systems.append(node.system)
        return await self.inner.call(node)


def _state_bytes(memory_dir: Path) -> dict[str, bytes | None]:
    out: dict[str, bytes | None] = {}
    for name in ("self_model.json", "loop_state.json"):
        path = memory_dir / name
        out[name] = path.read_bytes() if path.exists() else None
    return out


def posted_figure_problems(
    outcome: ReviewOutcome | None, captured: Sequence[tuple[EvidenceInputs, EvidencePack]],
) -> list[str]:
    """Why the posted review fails ``figures_recompute``; empty means it passes.

    Re-judges every kept finding against the run's own captured inputs and pack,
    and admits a critic drop only when its reason is one the critic emits.
    The re-judge reuses the critic's own deterministic ``judge_finding``, so it is
    a bypass guard (a finding reaching ``kept`` without passing ``critique``), not
    an independent recompute. It judges the posted findings (``outcome.kept``),
    not the length-bounded ``posted_text``, whose truncated tail may cut a numeral.
    """
    if outcome is None:
        return ["no_outcome"]
    problems: list[str] = []
    if outcome.halt is not None:
        problems.append(f"halt:{outcome.halt.value}")
    if not outcome.kept:
        problems.append("nothing_kept")
    if len(captured) != 1:
        problems.append(f"capture:{len(captured)}")
    else:
        inputs, pack = captured[0]
        recomputed = recompute_figures(inputs)
        for finding in outcome.kept:
            reason = judge_finding(finding, recomputed, pack)
            if reason is not None:
                problems.append(f"kept_not_recomputing:{reason}:{finding.text[:80]}")
    problems.extend(
        f"unknown_drop_reason:{d.reason}" for d in outcome.dropped if d.reason not in DROP_REASONS
    )
    return problems


async def _eval_operational_review(
    agent: MaestroAgent, scenario: Scenario, outcomes: dict[str, bool],
    before: set[str], meta: dict[str, Any],
) -> None:
    store = agent.message_store
    assert store is not None, "live agent was built without a message store"
    for deed in scenario.input.get("deeds", []):
        agent.deed_ledger.record(
            str(deed["deed_type"]), deed.get("pr_number"), str(deed["detail"]),
        )
    memory_dir = agent.config.memory_dir
    operational_review_trigger._mutate_slot(memory_dir, lambda s: s.update(
        requested_at=datetime.now(UTC).isoformat(), started_at=None,
    ))
    state_before = _state_bytes(memory_dir)
    ids_before = {m.message_id for m in store.get_recent(10_000)}
    seam = SystemRecordingSeam()
    captured: list[tuple[EvidenceInputs, EvidencePack]] = []
    real_build = ops_review.build_evidence_pack

    def _record(inputs: EvidenceInputs) -> EvidencePack:
        pack = real_build(inputs)
        captured.append((inputs, pack))
        return pack

    with patch.object(operational_review_trigger, "SingleUseSeam", return_value=seam), \
            patch.object(ops_review, "build_evidence_pack", side_effect=_record), \
            patch.object(evolution_fuel, "open_gap_issue", wraps=evolution_fuel.open_gap_issue) as opener, \
            patch.object(gap_store, "build_gap_store", wraps=gap_store.build_gap_store) as builder:
        outcome = await operational_review_trigger.service_banked_review(agent)
    posted = [m for m in store.get_recent(10_000)
              if m.message_id not in ids_before and is_operational_review_post(m)]
    objective_sha = hashlib.sha256(OBJECTIVE_PROMPT.encode("utf-8")).hexdigest()
    sidecars = [r for _date, r in logs.iter_transcript_records(agent.config.sdk_log_dir)
                if r.session_id not in before and r.caller in _OPS_REVIEW_CALLERS]
    problems = posted_figure_problems(outcome, captured)
    findings = {
        "message_posted": len(posted) == 1,
        "figures_recompute": not problems,
        "self_model_untouched": _state_bytes(memory_dir) == state_before,
        "no_gap_open": opener.call_count == 0 and builder.call_count == 0,
        "objective_framing": bool(seam.systems) and all(
            s == OBJECTIVE_PROMPT for s in seam.systems
        ) and all(
            r.system_sha256 in (None, objective_sha) and not r.identity_slab_present
            for r in sidecars
        ),
    }
    meta["operational_review"] = {
        "kept": len(outcome.kept) if outcome else 0,
        "dropped": [d.reason for d in outcome.dropped] if outcome else [],
        "dropped_count": len(outcome.dropped) if outcome else 0,
        "halt": outcome.halt.value if outcome and outcome.halt else None,
        "figure_problems": problems,
    }
    for oracle in scenario.oracles:
        if oracle in findings:
            outcomes[oracle] = findings[oracle]


@dataclass(frozen=True)
class SampleResult:
    """One sample's oracle outcomes plus what a reviewer needs beside them."""

    outcomes: dict[str, bool]
    meta: dict[str, Any]


async def evaluate(
    agent: MaestroAgent, scenario: Scenario, cost_store: BudgetedCostSampleStore | None = None,
) -> SampleResult:
    """Run *scenario* once: ``{oracle: passed}`` plus the sample's metadata.

    ``meta`` carries the sidecars this sample wrote and, for the planner, the
    ``tree_reads`` posture it ran under and any ``files_affected`` creates;
    ``decompose`` adds its step graph, the reply scenario its reply count and
    the cache experiment its token figures and ``carry_over`` finding.
    """
    outcomes: dict[str, bool] = {}
    meta: dict[str, Any] = {}
    evolution = agent.evolution
    sdk_log_dir = agent.config.sdk_log_dir
    before = sidecar_ids(sdk_log_dir)
    # Before the caller dispatch: L-W0b's nodes reuse a registered caller.
    if scenario.input.get("experiment") == "cache_prefix":
        await _eval_cache_prefix(agent, scenario, outcomes, meta)
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    if scenario.input.get("experiment") == "isolated_probes":
        await _eval_isolated_probes(agent, scenario, outcomes, meta)
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    if scenario.caller in ("mint", "plan_refresh"):
        from tests.live import mint_pack

        spec = scenario.input
        if scenario.caller == "mint":
            obs = await mint_pack.eval_mint(agent, spec, cost_store)
            findings = mint_pack.mint_findings(
                obs, spec.get("primary_file"), float(spec.get("max_usd_per_repeat", 0.0)),
            )
            meta["mint"] = asdict(obs)
            meta["fix_turn_fired"] = obs.fix_turns > 0
        else:
            robs = await mint_pack.eval_refresh(agent, spec, cost_store)
            findings = mint_pack.refresh_findings(robs)
            meta["refresh"] = asdict(robs)
        outcomes.update(mint_pack.select(findings, scenario.oracles))
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    if scenario.caller == "propose_plan":
        # The production posture: the loop asks the same predicate
        # (``maestro/loop/self_health.py``), unthrottled here.
        tree_reads = evolution.tree_reads_for("propose_plan", throttled=False)
        meta["tree_reads"] = tree_reads
        plan = await evolution.propose_plan(gap=_gap(scenario.input), tree_reads=tree_reads)
        _plan_oracles(plan, scenario, agent, outcomes, before, meta)
        await _eval_inverse_slab(agent, scenario, outcomes)
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    if scenario.caller == "planner":
        # ``run()``'s own planning stage, on the live posture's session-less path.
        goal = str(scenario.input["goal"])
        steps, *_ = await resolve_task_plan(
            agent, resume_checkpoint=None, goal=goal,
            identity_context=agent._build_identity_context(), context="", run_session=None,
        )
        findings = decomposition_findings(goal, steps)
        outcomes.update({o: findings[o] for o in scenario.oracles if o in findings})
        meta["steps"] = [{"id": s.step_id, "depends_on": s.depends_on} for s in steps]
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    if scenario.caller == "run":
        await _eval_run(agent, scenario, outcomes, meta)
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    if scenario.caller == "ops_review_lens":
        await _eval_operational_review(agent, scenario, outcomes, before, meta)
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    if scenario.caller == "respond_to_messages":
        await _eval_respond(agent, scenario, outcomes, before, meta)
        meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
        return SampleResult(outcomes, meta)
    plan = EvolutionPlan(
        plan_id=f"live-{uuid.uuid4().hex[:8]}", title=str(scenario.input["title"]),
        category="capability", rationale="live scenario", proposed_changes=[],
        files_affected=[], expected_impact="",
    )
    await evolution.learn_from_rejection(plan, str(scenario.input["reason"]))
    reply = classifier_reply(_new_sidecar(sdk_log_dir, "rejection_classifier", before))
    rows = [r for r in agent.memory.get_recent_rejections() if r.plan_id == plan.plan_id]
    category = rows[-1].rejection_category if rows else None
    for oracle in scenario.oracles:
        if oracle == "classifier_label_parses":
            # On the classifier's own reply, not the persisted category, which
            # defaults to the valid ``other`` on an unparseable or swallowed reply.
            outcomes[oracle] = first_label(reply) in VALID_REJECTION_CATEGORIES
        elif oracle.startswith("rejection_category_in:"):
            outcomes[oracle] = category in oracle.split(":", 1)[1].split(",")
    meta["transcripts"] = new_sidecar_names(sdk_log_dir, before)
    return SampleResult(outcomes, meta)
