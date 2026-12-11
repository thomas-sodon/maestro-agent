"""Closed registry of pure, ``as_of``-cut observation readers (proposal 166).

Planning critics cite measured facts about the loop through these readers
rather than raw ledgers. Every reader is pure and zero-I/O (no file, host, git,
SDK or network access): it takes injected rows (:class:`ReaderSources`) and a
required keyword ``as_of`` (ISO-8601 UTC), and drops every row stamped strictly
after it (lexical ISO compare, ``stamp <= as_of`` kept; an undated row cannot be
proven earlier, so it is dropped too). A plan's status is read as it stood at
``as_of`` (``plan_status_history.status_as_of``), so a decision recorded later
never counts. A plan with no history row at or before ``as_of`` has no
visible merge time there, so its approval-family status cannot read as
``merged``; to keep ``decided`` unbiased, ``accept_rate`` counts as undecided
every such plan and every plan created before the earliest history row at or
before ``as_of`` (a pre-history decision is seen only when a later merge row
exists, never when it was a rejection). Only ``accept_rate`` withholds them: ``remint_rate`` is a ratio over
rejected plans only, so it keeps those rejections (dated by ``reviewed_at``),
and ``usd_per_accepted`` counts every merge the history can see, including a
plan created before the earliest history row whose merge row came after it;
its spend is restricted to cost samples stamped at or after that same earliest
history row (none without history). Each registered reader declares its
argument types and an integer ``reader_version`` that a pin test binds to the
reader's AST, so a semantic change without a version bump fails.

:func:`read_ledger_metric` is the one entry point: it returns a
:class:`Reading` only for a registered name with well-typed arguments and a
``"refused: ..."`` string otherwise; it never raises on bad input. It
normalises ``as_of`` to the writers' ``datetime.isoformat`` UTC form (with
microseconds), so a ``Z``-form cutoff compares correctly against the
``+00:00``-form stamps the ledgers hold. The readers themselves compare
``as_of`` lexically and do not normalise it: a direct call must pass ``as_of``
already in that form. No caller attaches it yet.
"""

from __future__ import annotations

import dataclasses
import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING

from maestro.planning.plan_status_history import status_as_of
from maestro.planning.plan_validity import INVALID_ACTION, PLAN_VALIDITY_GATE
from maestro.planning.plan_validity_report import build_plan_validity_report

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    from maestro.audit_checks import GateActivation
    from maestro.cost_tracking import CostSample
    from maestro.memory import EvolutionPlan, RejectionRecord
    from maestro.planning.plan_status_history import PlanStatusChange


@dataclass(frozen=True)
class Reading:
    """One measured figure: its value, the row count behind it, and its unit."""

    value: float | None
    n: int
    unit: str
    interval: tuple[float, float] | None = None


@dataclass(frozen=True)
class ReaderRef:
    """The stable citation of one reading: reader name, arguments, version."""

    name: str
    args: Mapping[str, object]
    reader_version: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "args", MappingProxyType(dict(self.args)))


@dataclass(frozen=True)
class ReaderSources:
    """The injected-rows bundle every reader reads."""

    plans: Sequence[EvolutionPlan] = ()
    rejections: Sequence[RejectionRecord] = ()
    cost_samples: Sequence[CostSample] = ()
    history: Sequence[PlanStatusChange] = ()
    gate_activations: Sequence[GateActivation] = ()


@dataclass(frozen=True)
class ReaderEntry:
    """One registered reader with its declared argument types and version."""

    reader: Callable[..., Reading]
    arg_types: Mapping[str, type]
    reader_version: int
    arg_choices: Mapping[str, frozenset[str]] = field(
        default_factory=lambda: MappingProxyType({}),
    )


#: The gate ``evolution.py`` passes to ``record_invalid`` for a V3 defect (a
#: literal: ``maestro.evolution`` is outside workflow import purity).
_LINEAGE_GATE = "plan_lineage"
_REFUSAL_GATES: frozenset[str] = frozenset({PLAN_VALIDITY_GATE, _LINEAGE_GATE})
_VTAG_RE = re.compile(r"^\[invalid:(V\d+):")
PLAN_VALIDITY_METRICS: frozenset[str] = frozenset(
    {"accept_rate", "usd_per_accepted", "remint_rate"},
)


def _cut[T](rows: Iterable[T], stamp: Callable[[T], str | None], as_of: str) -> list[T]:
    """Keep rows whose non-empty stamp is at or before *as_of*."""
    kept = []
    for row in rows:
        value = stamp(row)
        if value and value <= as_of:
            kept.append(row)
    return kept


def _refusal_rows(sources: ReaderSources, as_of: str) -> list[GateActivation]:
    return [
        row for row in _cut(sources.gate_activations, lambda r: r.timestamp, as_of)
        if row.action == INVALID_ACTION and row.gate in _REFUSAL_GATES
    ]


def vtag_counts(rows: Iterable[GateActivation]) -> dict[str, int]:
    """Count refusal rows by the ``V<n>`` tag of their ``[invalid:V<n>:`` detail."""
    counts: Counter[str] = Counter()
    for row in rows:
        match = _VTAG_RE.match(row.detail)
        if match:
            counts[match.group(1)] += 1
    return dict(counts)


def refusals_by_vtag(sources: ReaderSources, *, as_of: str, vtag: str) -> Reading:
    """Plan-validity refusals carrying *vtag* among the window's refusals."""
    rows = _refusal_rows(sources, as_of)
    return Reading(float(vtag_counts(rows).get(vtag, 0)), len(rows), "refusals")


def _plans_as_of(
    sources: ReaderSources, as_of: str, *, withhold_rejected: bool,
) -> list[EvolutionPlan]:
    """Plans created by *as_of*, each carrying the status it held at *as_of*."""
    plans = []
    history = _cut(sources.history, lambda h: h.timestamp, as_of)
    with_history = {row.plan_id for row in history}
    history_start = min((h.timestamp for h in history), default=None)
    for plan in _cut(sources.plans, lambda p: p.created_at, as_of):
        status = status_as_of(plan, sources.history, as_of)
        pre_history = history_start is None or plan.created_at < history_start
        orphan_rejection = plan.plan_id not in with_history and status == "rejected"
        if withhold_rejected and (pre_history or orphan_rejection):
            status = "pending_review"
        plans.append(plan if status == plan.status else dataclasses.replace(plan, status=status))
    return plans


def plan_validity(sources: ReaderSources, *, as_of: str, metric: str) -> Reading:
    """One ``maestro plan-validity`` headline figure over rows cut at *as_of*."""
    history = _cut(sources.history, lambda h: h.timestamp, as_of)
    history_start = min((h.timestamp for h in history), default=None)
    samples = [
        s for s in _cut(sources.cost_samples, lambda s: s.timestamp, as_of)
        if history_start is not None and s.timestamp >= history_start
    ]
    report = build_plan_validity_report(
        plans=_plans_as_of(sources, as_of, withhold_rejected=metric == "accept_rate"),
        rejections=_cut(sources.rejections, lambda r: r.timestamp, as_of),
        cost_samples=samples,
        history=history,
        since=None,
    )
    readings = {
        "accept_rate": Reading(
            report.accept_rate, report.decided, "ratio", report.accept_rate_interval,
        ),
        "usd_per_accepted": Reading(report.usd_per_accepted_plan, report.merged, "usd"),
        "remint_rate": Reading(report.remint_rate, report.rejected, "ratio"),
    }
    return readings[metric]


def cost_by_caller(sources: ReaderSources, *, as_of: str, caller: str) -> Reading:
    """Summed SDK spend of *caller* in the window."""
    matches = [
        s for s in _cut(sources.cost_samples, lambda s: s.timestamp, as_of)
        if s.caller == caller
    ]
    return Reading(sum(s.cost_usd for s in matches), len(matches), "usd")


def gate_rate(sources: ReaderSources, *, as_of: str, gate: str, action: str) -> Reading:
    """Firings of *gate* with *action*, out of all firings of *gate*."""
    rows = [
        r for r in _cut(sources.gate_activations, lambda r: r.timestamp, as_of)
        if r.gate == gate
    ]
    return Reading(float(sum(1 for r in rows if r.action == action)), len(rows), "activations")


READER_REGISTRY: Mapping[str, ReaderEntry] = MappingProxyType({
    "refusals_by_vtag": ReaderEntry(
        refusals_by_vtag, MappingProxyType({"vtag": str}), 1,
    ),
    "plan_validity": ReaderEntry(
        plan_validity, MappingProxyType({"metric": str}), 6,
        MappingProxyType({"metric": PLAN_VALIDITY_METRICS}),
    ),
    "cost_by_caller": ReaderEntry(
        cost_by_caller, MappingProxyType({"caller": str}), 1,
    ),
    "gate_rate": ReaderEntry(
        gate_rate, MappingProxyType({"gate": str, "action": str}), 1,
    ),
})


def _normalise_as_of(as_of: object) -> str | None:
    """*as_of* in the writers' UTC ``isoformat`` form, or ``None`` if unparsable."""
    if not isinstance(as_of, str):
        return None
    try:
        instant = datetime.fromisoformat(as_of)
    except ValueError:
        return None
    if instant.tzinfo is None:
        return None
    return instant.astimezone(UTC).isoformat(timespec="microseconds")


def read_ledger_metric(
    name: str, args: Mapping[str, object], sources: ReaderSources, *, as_of: str,
) -> Reading | str:
    """Dispatch one registered reader, or return a ``"refused: ..."`` string."""
    if not isinstance(name, str):
        return f"refused: reader name {name!r} is not a string"
    if not isinstance(args, Mapping):
        return f"refused: args {args!r} is not a mapping"
    cutoff = _normalise_as_of(as_of)
    if cutoff is None:
        return f"refused: as_of {as_of!r} is not a timezone-aware ISO-8601 instant"
    entry = READER_REGISTRY.get(name)
    if entry is None:
        return f"refused: unknown reader {name!r}"
    for arg in entry.arg_types:
        if arg not in args:
            return f"refused: {name} missing arg {arg!r}"
    for arg in args:
        if arg not in entry.arg_types:
            return f"refused: {name} unexpected arg {arg!r}"
    for arg, expected in entry.arg_types.items():
        if type(args[arg]) is not expected:
            return f"refused: {name} arg {arg!r} must be {expected.__name__}"
    for arg, choices in entry.arg_choices.items():
        if args[arg] not in choices:
            return f"refused: {name} arg {arg!r} not one of {sorted(choices)}"
    return entry.reader(sources, as_of=cutoff, **args)
