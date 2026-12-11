"""I/O wiring for the on-demand ``operational_review`` workflow (proposal 170).

The pure workflow (:mod:`maestro.workflows.operational_review`) reads and
writes nothing; this module is the one place that does it for the workflow:

* the 24h slot file ``operational_review.json`` (``requested_at`` banked by a
  Telegram ``/review``, ``started_at`` stamped when a run claims the slot),
  read-modify-written under :func:`~maestro.fileutil.file_lock` +
  :func:`~maestro.fileutil.atomic_write`;
* :func:`collect_evidence_inputs`, the ledger reads both paths share;
* :func:`make_post`, the Stage 3 callback — one ``messages.jsonl`` row plus
  one ``events.jsonl`` record.

A Telegram ``/review`` only banks the request (:func:`handle_review_command`);
the run itself happens at the iteration boundary
(:func:`service_banked_review`), off the Telegram poll task. The CLI path
claims the slot and runs at once (:func:`run_cli_review`). The slot is claimed
before any read, so a crash afterwards leaves it consumed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from maestro import (
    caller_spend,
    cost_tracking,
    diagnostics,
    health_check,
    host_capacity,
    pr_owed_act,
)
from maestro.audit_checks import measure_gate_triggers
from maestro.audit_checks_settlement import load_settled_prs
from maestro.evolution_tend import count_eligible_threads_fail_safe
from maestro.fileutil import atomic_write, file_lock
from maestro.messaging import MessageStore, build_operational_review_message
from maestro.reality_inventory import load_reality_inventory
from maestro.sdk import latest_context_window
from maestro.vcs import CodeHost, SubprocessCodeHost, SubprocessVCS, VCSError
from maestro.workflows.engine import SingleUseSeam, WorkflowRun
from maestro.workflows.operational_review import (
    BUDGET_USD,
    GATE_TRIGGER_TAIL,
    MAX_CALLS,
    MAX_DEEDS,
    MAX_VERSIONS,
    EvidenceInputs,
    ReviewOutcome,
    run_operational_review,
)

if TYPE_CHECKING:
    from maestro.agent import MaestroAgent
    from maestro.audit_checks import GateActivationBackend
    from maestro.audit_checks_settlement import SettledVerdictsBackend
    from maestro.config import Config
    from maestro.cost_tracking import CostSampleBackend
    from maestro.deed_ledger import DeedLedgerBackend
    from maestro.journal import Journal
    from maestro.memory import Memory

SLOT_FILENAME = "operational_review.json"
WINDOW = timedelta(hours=24)
#: The evidence window covers this many of the latest metered iterations.
ACTIVITY_ITERATIONS = 100
RECENT_TASKS = 20
MAX_NOTIFY_CHARS = 600
REVIEW_COMMAND = "/review"


def slot_path(memory_dir: Path) -> Path:
    return memory_dir / SLOT_FILENAME


def read_slot(memory_dir: Path) -> dict[str, Any]:
    """Return the slot (``{}`` when absent)."""
    path = slot_path(memory_dir)
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    return data if isinstance(data, dict) else {}


def _mutate_slot(memory_dir: Path, fn: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """Read-modify-write the slot under its lock; return the slot.

    The write is skipped when *fn* left the slot unchanged, so a refusal
    neither rewrites nor creates the file.
    """
    path = slot_path(memory_dir)
    with file_lock(path):
        slot = read_slot(memory_dir)
        before = dict(slot)
        fn(slot)
        if slot != before:
            atomic_write(path, json.dumps(slot, sort_keys=True))
    return slot


def _parse(stamp: object) -> datetime | None:
    return datetime.fromisoformat(stamp) if isinstance(stamp, str) and stamp else None


def next_eligible(slot: dict[str, Any], now: datetime) -> datetime | None:
    """The UTC time a new run is allowed, or ``None`` when one is allowed now."""
    started = _parse(slot.get("started_at"))
    if started is None or now - started >= WINDOW:
        return None
    return started + WINDOW


def _fmt(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")


def build_evidence_host(config: Config) -> tuple[SubprocessCodeHost, SubprocessVCS]:
    """The host and git seams, built as ``maestro pr-owed-act`` builds them."""
    wt = config.work_target()
    code_host = SubprocessCodeHost(
        wt.github_repo,
        workspace=wt.repo_workspace,
        timeout=config.gh_timeout,
        pr_creation_timeout=config.pr_creation_timeout,
        reviewer=config.github_reviewer,
    )
    return code_host, build_evidence_vcs(config)


def build_evidence_vcs(config: Config) -> SubprocessVCS:
    return SubprocessVCS(
        config.work_target().repo_workspace,
        timeout=config.git_timeout,
        quick_timeout=config.git_quick_timeout,
        push_timeout=config.implement_timeout,
    )


def collect_evidence_inputs(
    *,
    config: Config,
    memory: Memory,
    cost_samples: CostSampleBackend,
    gate_activations: GateActivationBackend,
    deed_backend: DeedLedgerBackend,
    settled_backend: SettledVerdictsBackend,
    code_host: CodeHost,
    vcs: SubprocessVCS,
    now: datetime,
) -> EvidenceInputs:
    """Read every ledger the evidence pack derives from. Read-only."""
    horizon = (
        now - timedelta(days=config.archive_threshold_days)
        if config.archive_threshold_days > 0
        else datetime.min.replace(tzinfo=UTC)
    )
    activity, spend = caller_spend.read_activity_window(
        cost_samples,
        usage_stamps=cost_tracking.read_usage_stamps(config.usage_log_path, horizon),
        last_iterations=ACTIVITY_ITERATIONS,
        now=now,
    )
    inventory = load_reality_inventory(config, memory)
    gates = measure_gate_triggers(gate_activations, n=GATE_TRIGGER_TAIL)
    deeds = deed_backend.recent(MAX_DEEDS)
    deed_total = deed_backend.count()
    versions = memory.read_version_records(MAX_VERSIONS)
    owed: list[tuple[int, str, pr_owed_act.OwedAct]] | None
    owed_error: str | None = None
    try:
        owed = pr_owed_act.read_open_pr_owed_acts(
            code_host, vcs, load_settled_prs(settled_backend),
            tend_catch_up=config.tend_main_merge_enabled,
            count_threads=count_eligible_threads_fail_safe,
        )
    except VCSError as exc:
        owed, owed_error = None, str(exc)
    snapshot = diagnostics.build_diagnostic_snapshot(
        config.app_log_path,
        memory_dir=config.memory_dir,
        context_window=latest_context_window(),
        host_capacity=(
            host_capacity.read_host_capacity()
            if config.host_capacity_sensor_enabled
            else None
        ),
    )
    health = health_check.summarize_health(memory.get_recent_tasks(RECENT_TASKS), snapshot)
    return EvidenceInputs(
        spend=spend,
        activity=activity,
        gate_triggers=gates,
        deeds=deeds,
        deed_total=deed_total,
        owed_acts=owed,
        owed_acts_error=owed_error,
        versions=versions,
        shipped_capabilities=inventory.shipped_capabilities,
        measured_problems=inventory.measured_problems,
        health=health,
        blind_spots=tuple(snapshot.blind_spots()),
    )


def make_post(message_store: MessageStore, journal: Journal) -> Callable[[str], str]:
    """The Stage 3 callback: one messages row, one event record; returns the id."""

    def post(text: str) -> str:
        msg = build_operational_review_message(text)
        message_store.save_message(msg)
        journal.record_event(
            f"operational_review posted {msg.message_id} ({len(text)} chars)",
            entry_type="milestone",
            triggered_by="operational_review",
        )
        return msg.message_id

    return post


def _new_run(stamp: datetime, throttled: Callable[[], bool]) -> WorkflowRun:
    return WorkflowRun(
        label=f"operational_review:{stamp.strftime('%Y%m%dT%H%M%SZ')}",
        budget_usd=BUDGET_USD,
        max_calls=MAX_CALLS,
        throttled=throttled,
    )


def _claim(slot: dict[str, Any], now: datetime) -> None:
    """Consume a banked request and stamp the run (the loop path)."""
    slot["started_at"] = now.isoformat()
    slot["requested_at"] = None


async def handle_review_command(agent: MaestroAgent, text: str) -> bool:
    """Bank a Telegram ``/review``; return True iff *text* was that command.

    Refused under the throttle (slot untouched), inside 24h of the last run,
    or while a request is already banked. Makes no SDK call.
    """
    parts = text.strip().lower().split()
    if not parts or parts[0] != REVIEW_COMMAND:
        return False
    if len(parts) > 1:
        await agent._notify_best_effort(
            f"Usage: {REVIEW_COMMAND} (takes no arguments).",
            failure_log="Operational review usage reply failed",
        )
        return True
    if agent.budget_throttle_active:
        await agent._notify_best_effort(
            "Operational review refused: the budget throttle is active.",
            failure_log="Operational review refusal failed",
        )
        return True
    if agent.message_store is None:
        # The run posts through the store; a bank it can never serve would
        # crash every later iteration boundary.
        await agent._notify_best_effort(
            "Operational review refused: messaging is disabled.",
            failure_log="Operational review refusal failed",
        )
        return True
    memory_dir = agent.config.memory_dir
    now = datetime.now(UTC)
    reply: list[str] = []

    def bank(slot: dict[str, Any]) -> None:
        eligible = next_eligible(slot, now)
        if eligible is not None:
            reply.append(
                "Operational review refused: one ran in the last 24h; "
                f"next eligible {_fmt(eligible)}."
            )
        elif slot.get("requested_at"):
            reply.append(
                "Operational review refused: a request is already queued; "
                "it runs at the next iteration boundary."
            )
        else:
            slot["requested_at"] = now.isoformat()
            reply.append("Operational review queued; it runs at the next iteration boundary.")

    _mutate_slot(memory_dir, bank)
    await agent._notify_best_effort(reply[0], failure_log="Operational review reply failed")
    return True


def _served_since_request(slot: dict[str, Any]) -> bool:
    """True when a run started at or after the banked request, so it answered it."""
    started = _parse(slot.get("started_at"))
    requested = _parse(slot.get("requested_at"))
    return started is not None and requested is not None and started >= requested


async def service_banked_review(agent: MaestroAgent) -> ReviewOutcome | None:
    """Run a banked review at the iteration boundary, if one is due.

    Returns the run's outcome, or ``None`` when nothing ran.
    """
    if agent.budget_throttle_active:
        return None
    message_store = agent.message_store
    now = datetime.now(UTC)
    decision: list[str] = []

    def decide(slot: dict[str, Any]) -> None:
        # Decided inside the lock, so a concurrent CLI claim cannot slip in
        # between the eligibility read and this claim.
        if not slot.get("requested_at"):
            decision.append("idle")
        elif next_eligible(slot, now) is not None or _served_since_request(slot):
            slot["requested_at"] = None
            decision.append("superseded")
        elif message_store is None:
            # Checked before the claim, so a missing store never consumes it.
            raise RuntimeError("operational review needs a message store")
        else:
            _claim(slot, now)
            decision.append("run")

    _mutate_slot(agent.config.memory_dir, decide)
    if decision[0] == "idle":
        return None
    if decision[0] == "superseded":
        await agent._notify_best_effort(
            "Operational review request superseded: one ran in the last 24h.",
            failure_log="Operational review superseded notice failed",
        )
        return None
    assert message_store is not None  # refused inside ``decide`` otherwise
    inputs = collect_evidence_inputs(
        config=agent.config,
        memory=agent.memory,
        cost_samples=agent.cost_samples,
        gate_activations=agent.gate_activations,
        deed_backend=agent.deed_ledger,
        settled_backend=agent.settled_verdicts,
        code_host=agent.evolution.code_host,
        vcs=build_evidence_vcs(agent.config),
        now=now,
    )
    outcome = await run_operational_review(
        inputs,
        seam=SingleUseSeam(),
        run=_new_run(now, lambda: agent.budget_throttle_active),
        post=make_post(message_store, agent.journal),
        untrusted_input=False,
    )
    await agent._notify_best_effort(
        f"{outcome.posted_text[:MAX_NOTIFY_CHARS]}\n[{outcome.message_id}]",
        failure_log="Operational review relay failed",
    )
    return outcome


@dataclass(frozen=True)
class Refusal:
    """Why the CLI path refused to run."""

    reason: str


async def run_cli_review(
    config: Config,
    *,
    throttled: Callable[[], bool],
    memory: Memory,
    cost_samples: CostSampleBackend,
    gate_activations: GateActivationBackend,
    deed_backend: DeedLedgerBackend,
    settled_backend: SettledVerdictsBackend,
    message_store: MessageStore,
    journal: Journal,
) -> ReviewOutcome | Refusal:
    """Claim the slot and run now (the CLI path), or return a :class:`Refusal`."""
    if throttled():
        return Refusal("the budget throttle is active")
    now = datetime.now(UTC)
    refused: list[Refusal] = []

    def claim(slot: dict[str, Any]) -> None:
        eligible = next_eligible(slot, now)
        if eligible is not None:
            refused.append(Refusal(f"one ran in the last 24h; next eligible {_fmt(eligible)}"))
        else:
            # Only ``started_at``: a banked Telegram request is left for the
            # loop, which clears it with a "superseded" notice.
            slot["started_at"] = now.isoformat()

    _mutate_slot(config.memory_dir, claim)
    if refused:
        return refused[0]
    code_host, vcs = build_evidence_host(config)
    inputs = collect_evidence_inputs(
        config=config,
        memory=memory,
        cost_samples=cost_samples,
        gate_activations=gate_activations,
        deed_backend=deed_backend,
        settled_backend=settled_backend,
        code_host=code_host,
        vcs=vcs,
        now=now,
    )
    return await run_operational_review(
        inputs,
        seam=SingleUseSeam(),
        run=_new_run(now, throttled),
        post=make_post(message_store, journal),
        untrusted_input=False,
    )
