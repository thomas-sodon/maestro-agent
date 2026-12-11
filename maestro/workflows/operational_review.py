"""On-demand ``operational_review`` workflow (proposal 170).

Answers one operator question from the ledgers: where is the money going,
what has it bought, what is stuck, and is the work drifting inward?

* **Stage 0** ($0) — :func:`build_evidence_pack` renders a capped pack in which
  every number carries a stable figure id.
* **Stage 1** — four lens nodes (:data:`LENS_CALLER`) run through
  :func:`~maestro.workflows.engine.fan_out` at :data:`LENS_WIDTH`.
* **Stage 2** ($0) — :func:`critique` recomputes every cited figure from the
  raw :class:`EvidenceInputs` and drops what it cannot recompute; one synth
  node (:data:`SYNTH_CALLER`) folds the survivors, and its output passes the
  same critic.
* **Stage 3** — one bounded post through the injected ``post`` callback.

Pure: this module performs no filesystem read or write. Every input arrives in
:class:`EvidenceInputs`, built by ``maestro/loop/operational_review_trigger.py``,
which also wires the ``post`` callback. Lens output is read back only through
:func:`~maestro.taint.decode_untrusted_json` and re-fenced before the synth
prompt carries it.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC
from typing import TYPE_CHECKING, Any

from maestro.prompts.defaults import select_objective_prompt
from maestro.prompts.operational_review import (
    LENS_OUTPUT_FORMAT,
    LENS_PROMPTS,
    MAX_FIGURE_IDS_PER_FINDING,
    MAX_FINDING_CHARS,
    MAX_FINDINGS_PER_NODE,
    SYNTH_OUTPUT_FORMAT,
    SYNTH_PROMPT,
)
from maestro.taint import decode_untrusted_json, mark_untrusted, render_untrusted
from maestro.workflows.engine import (
    HaltReason,
    NodeOutcome,
    NodeStatus,
    WorkflowNode,
    WorkflowRun,
    WorkflowSeam,
    fan_out,
)

if TYPE_CHECKING:
    from maestro.caller_spend import ActivityWindow, SpendReading
    from maestro.deed_ledger import Deed
    from maestro.health_check import HealthSummary
    from maestro.memory import VersionRecord
    from maestro.pr_owed_act import OwedAct
    from maestro.reality_inventory import Problem

MAX_CALLERS = 10
GATE_TRIGGER_TAIL = 100
MAX_GATE_TRIGGERS = 15
MAX_DEEDS = 20
MAX_OWED_ACTS = 20
MAX_VERSIONS = 15
MAX_PROBLEMS = 10
MAX_HEALTH_CONDITIONS = 8
MAX_LINE_CHARS = 160
MAX_EVIDENCE_PACK_CHARS = 12_500
MAX_BLIND_SPOTS = 8
#: Per-section char budgets; they sum to at most MAX_EVIDENCE_PACK_CHARS, so
#: no section (the tail ones included) is ever cut by the overall cap.
SECTION_BUDGETS: Mapping[str, int] = {
    "window": 720,
    "spend": 1_700,
    "gates": 1_200,
    "deeds": 200,
    "owed": 500,
    "versions": 2_500,
    "inventory": 1_600,
    "health": 400,
    "recent deeds": 2_100,
    "owed acts": 1_000,
    "health conditions": 550,
}
MAX_POST_CHARS = 3_500
LENS_WIDTH = 2
BUDGET_USD = 3.0
MAX_CALLS = 8
LENS_CALLER = "ops_review_lens"
SYNTH_CALLER = "ops_review_synth"
SYNTH_NODE_ID = "synth"
ALLOWED_OPS: frozenset[str] = frozenset({"ratio", "sum", "difference", "percent"})
# Every ``Dropped.reason`` the parser or the critic emits must be in this set.
DROP_REASONS: frozenset[str] = frozenset({
    "malformed", "overflow", "overlong",
    "unknown_figure", "value_mismatch", "bad_op", "unbacked_numeral",
    "cross_version_cost",
})

#: The window section's leading statement. None carries a digit, so the line
#: cap and the numeral scan never touch it, and it is always rendered first.
NO_ACTIVITY_NOTE = (
    "No metered iterations were recorded, so no figure below measures a running loop."
)
DOWNTIME_NOTE = (
    "The loop was paused or down for part of this window: spend and counts cover its uptime, "
    "not the whole span."
)
MOSTLY_DOWNTIME_NOTE = (
    "The loop was paused or down for most of this window: read every figure below as a short "
    "burst of activity, not a steady rate."
)
#: Stated once in the versions section. Version cost figures are the rolling SDK
#: spend read at merge detection (shared across a merge-detection batch), not the
#: plan's own cost, so summing two of them double-counts the overlapping window.
VERSION_COST_NOTE = (
    "Version cost figures below are rolling SDK spend read at merge detection, shared across a "
    "merge batch, not each plan's own cost; do not sum them."
)
#: Stated once in the gates section. Gate counts are tallied over the last
#: GATE_TRIGGER_TAIL gate rows, not this evidence window.
GATE_COUNT_NOTE = (
    f"Gate counts below are over the last {GATE_TRIGGER_TAIL} gate rows, not this evidence window."
)

_HASH_REF = re.compile(r"(?:\bPR\s+)?#(\d+)")
_HAS_WORD = re.compile(r"[A-Za-z]")
_NUMERAL = re.compile(r"(?<![A-Za-z_\d.])\d+(?:\.\d+)?")
_ID_UNSAFE = re.compile(r"[^A-Za-z0-9_-]+")
_VERSION_COST = re.compile(r"version\.\d+\.cost_usd$")


@dataclass(frozen=True)
class EvidenceInputs:
    """Every raw reading the pack and the critic derive from."""

    spend: SpendReading
    activity: ActivityWindow
    gate_triggers: Mapping[str, int]
    deeds: Sequence[Deed]
    deed_total: int
    owed_acts: Sequence[tuple[int, str, OwedAct]] | None
    owed_acts_error: str | None
    versions: Sequence[VersionRecord]
    shipped_capabilities: frozenset[str]
    measured_problems: Sequence[Problem]
    health: HealthSummary
    blind_spots: Sequence[str] = ()


@dataclass(frozen=True)
class Figure:
    """One numbered fact in the pack."""

    id: str
    value: float
    label: str
    #: A 0-1 rate: only such a figure may back a numeral stated as a percent.
    fraction: bool = False


@dataclass(frozen=True)
class EvidencePack:
    """The rendered Stage 0 pack: its figures, entity ids and text."""

    figures: Mapping[str, Figure]
    entity_ids: frozenset[str]
    text: str
    #: Verbatim strings a rendered line shows (branch heads, deed dates); a
    #: finding may quote them, so their digits are removed before the scan.
    verbatim: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Derived:
    """A value a finding computes from cited figures."""

    op: str
    operands: tuple[str, ...]
    value: float


@dataclass(frozen=True)
class Finding:
    """One node finding that cites figure ids."""

    text: str
    figure_ids: tuple[str, ...]
    derived: Derived | None


@dataclass(frozen=True)
class Dropped:
    """A finding (or a whole node reply) the critic refused, with its reason."""

    node_id: str
    reason: str
    text: str


@dataclass(frozen=True)
class ReviewOutcome:
    """What one run posted."""

    message_id: str
    kept: tuple[Finding, ...]
    dropped: tuple[Dropped, ...]
    halt: HaltReason | None
    posted_text: str


def _safe(part: str) -> str:
    return _ID_UNSAFE.sub("_", part).strip("_") or "x"


def _figures(inputs: EvidenceInputs) -> list[tuple[str, Figure]]:
    """Every figure as ``(section, Figure)``, capped per section, in pack order."""
    out: list[tuple[str, Figure]] = []

    def add(section: str, fid: str, value: float, label: str, *, fraction: bool = False) -> None:
        out.append((section, Figure(fid, float(value), label, fraction)))

    win = inputs.activity
    if win.start_iteration is not None:
        add("window", "window.start_iteration", win.start_iteration, "window start iteration")
    add("window", "window.iterations", win.iterations, "metered iteration rows in window")
    add("window", "window.priced_calls", win.priced_calls, "priced calls in window")
    add("window", "window.span_hours", win.span_seconds / 3600, "window span (hours)")
    add("window", "window.uptime_hours", win.uptime_seconds / 3600, "uptime in window (hours)")
    fraction = win.uptime_fraction
    if fraction is not None:
        add("window", "window.uptime_fraction", fraction, "uptime share of window (fraction)",
            fraction=True)
    add("window", "window.downtime_gaps", win.downtime_gaps, "downtime gaps in window")
    spend = inputs.spend
    add("spend", "spend.total_usd", spend.spend_usd, "spend in window (USD)")
    callers = sorted(spend.by_caller, key=lambda c: (-c.cost_usd, c.caller))[:MAX_CALLERS]
    for c in callers:
        tag = _safe(c.caller)
        add("spend", f"caller.{tag}.usd", c.cost_usd, f"{c.caller} ({c.group}) spend (USD)")
        add("spend", f"caller.{tag}.calls", c.calls, f"{c.caller} calls")
    gates = sorted(inputs.gate_triggers.items(), key=lambda kv: (-kv[1], kv[0]))
    for name, count in gates[:MAX_GATE_TRIGGERS]:
        add("gates", f"gate.{_safe(name)}.count", count, f"gate {name} count")
    add("deeds", "deeds.total", inputs.deed_total, "fired deeds (all time)")
    if inputs.owed_acts is not None:
        counts: dict[str, int] = {}
        for _, _, act in inputs.owed_acts:
            counts[act.value] = counts.get(act.value, 0) + 1
        add("owed", "owed.open_prs.count", len(inputs.owed_acts), "open own PRs")
        for value in sorted(counts):
            add("owed", f"owed.{_safe(value)}.count", counts[value], f"open PRs owing {value}")
    add("versions", "versions.count", len(inputs.versions), "recent shipped versions")
    for i, v in enumerate(list(reversed(inputs.versions))[:MAX_VERSIONS]):
        title = _rewrite(v.plan_title)[:60]
        add("versions", f"version.{i}.cost_usd", v.window_sdk_cost_usd, f"{title}: spend (USD)")
        add("versions", f"version.{i}.tasks_succeeded", v.window_tasks_succeeded,
            f"{title}: window tasks succeeded")
    add("inventory", "capabilities.count", len(inputs.shipped_capabilities), "shipped capabilities")
    add("inventory", "problems.count", len(inputs.measured_problems), "measured problems")
    for i, p in enumerate(list(inputs.measured_problems)[:MAX_PROBLEMS]):
        add("inventory", f"problem.{i}.weight", p.weight, f"{p.id}: {p.summary}")
    h = inputs.health
    add("health", "health.success_rate", h.success_rate, "task success rate (fraction)", fraction=True)
    add("health", "health.failure_streak", h.failure_streak, "consecutive non-success tasks")
    add("health", "health.error_count", h.error_count, "recent errors")
    return out


def recompute_figures(inputs: EvidenceInputs) -> Mapping[str, float]:
    """Re-derive every figure value from *inputs* (never from pack text)."""
    return {fig.id: fig.value for _, fig in _figures(inputs)}


def _fmt(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.4f}"


def _section(name: str, lines: Sequence[str], spare: int = 0) -> tuple[str, int]:
    """Render one section inside its budget (plus *spare* carried over from
    earlier sections), marking any truncation; also return the rendered line
    count."""
    budget = SECTION_BUDGETS[name] + spare
    out = f"## {name}"
    for i, line in enumerate(lines):
        line = _rewrite(line)[:MAX_LINE_CHARS]
        marker = f"\n[... {len(lines) - i} more lines truncated]"
        rest = len(lines) - i - 1
        if len(out) + 1 + len(line) + (len(marker) if rest else 0) > budget:
            return out + marker, i
        out += "\n" + line
    return out, len(lines)


def build_evidence_pack(inputs: EvidenceInputs) -> EvidencePack:
    """Stage 0: the capped, id-stamped evidence pack. Pure, $0."""
    figures = _figures(inputs)
    sections: dict[str, list[str]] = {}
    for sec, fig in figures:
        if fig.id.startswith("version.") and fig.id.endswith(".tasks_succeeded"):
            # One line per version, so its title is rendered once.
            sections[sec][-1] += f"; [{fig.id}] tasks succeeded: {_fmt(fig.value)}"
            continue
        if fig.id.startswith("problem."):
            # Value before the free-text label, so the line cap never cuts it.
            line = f"[{fig.id}] {_fmt(fig.value)} — {fig.label}"
        else:
            line = f"[{fig.id}] {fig.label}: {_fmt(fig.value)}"
        sections.setdefault(sec, []).append(line)
    # Section notes carry no figure id; they state once how to read the figures
    # that follow (rolling version spend, gate counts over a fixed row tail).
    if "versions" in sections:
        sections["versions"].insert(0, VERSION_COST_NOTE)
    if "gates" in sections:
        sections["gates"].insert(0, GATE_COUNT_NOTE)
    # PR numbers per section line; only a rendered line's PR backs a numeral.
    line_prs: dict[str, list[str | None]] = {}
    line_verbatim: dict[str, list[str]] = {"recent deeds": [], "owed acts": []}
    lead, stamps = _window_lead(inputs.activity)
    sections["window"] = [*lead, *sections.get("window", [])]
    line_verbatim["window"] = [""] * (len(lead) - len(stamps)) + stamps
    deeds = sections.setdefault("recent deeds", [])
    deed_prs = line_prs.setdefault("recent deeds", [])
    for d in list(inputs.deeds)[:MAX_DEEDS]:
        deed_prs.append(None if d.pr_number is None else str(d.pr_number))
        line_verbatim["recent deeds"].append(d.timestamp[:10])
        pr = f" PR {d.pr_number}" if d.pr_number is not None else ""
        deeds.append(f"- {d.timestamp[:10]} {d.deed_type}{pr}: {d.detail}")
    owed = sections.setdefault("owed acts", [])
    owed_prs = line_prs.setdefault("owed acts", [])
    if inputs.owed_acts is None:
        owed.append(f"owed acts: unavailable ({inputs.owed_acts_error or 'unknown error'})")
    else:
        for number, head_ref, act in list(inputs.owed_acts)[:MAX_OWED_ACTS]:
            owed_prs.append(str(number))
            line_verbatim["owed acts"].append(head_ref)
            owed.append(f"- PR {number} {act.value} [{head_ref}]")
    h = inputs.health
    sections.setdefault("health", []).append(
        f"outcome trend: {h.outcome_trend}; cost trend: {h.cost_trend or 'unknown'}; "
        f"noteworthy: {'yes' if h.is_noteworthy else 'no'}"
    )
    conditions = sections.setdefault("health conditions", [])
    conditions.extend(f"- {c}" for c in list(inputs.health.conditions)[:MAX_HEALTH_CONDITIONS])
    if inputs.blind_spots:
        spots = ", ".join(list(inputs.blind_spots)[:MAX_BLIND_SPOTS])
        conditions.append(f"- blind spots (not measured): {spots}")
    entity: set[str] = set()
    verbatim: set[str] = set()
    parts: list[str] = []
    spare = 0
    for name, lines in sections.items():
        # Budget a section leaves unused passes on, so the total stays capped.
        part, shown = _section(name, lines, spare)
        spare += SECTION_BUDGETS[name] - len(part)
        spare = max(spare, 0)
        parts.append(part)
        entity.update(pr for pr in line_prs.get(name, [])[:shown] if pr is not None)
        for v in line_verbatim.get(name, [])[:shown]:
            if v and v in part:
                verbatim.update({v, *v.split(" ")[:1]})
    text = "\n\n".join(parts)[:MAX_EVIDENCE_PACK_CHARS]
    # A rendered label's own digits (a window length, a plan title) are text the
    # lens saw, so quoting the label verbatim backs them.
    for _, fig in figures:
        label = _rewrite(fig.label)
        for piece in {label, *label.split(": ")}:
            # A bare-numeral fragment would erase that digit from every finding
            # before the numeral scan, so only a fragment carrying a word backs.
            if _NUMERAL.search(piece) and _HAS_WORD.search(piece) and piece in text:
                verbatim.add(piece)
    # A figure a section budget cut was never seen by a lens, so it backs nothing.
    return EvidencePack(
        figures={fig.id: fig for _, fig in figures if _rendered_whole(fig, text)},
        entity_ids=frozenset(entity),
        text=text,
        verbatim=frozenset(verbatim),
    )


def _window_lead(win: ActivityWindow) -> tuple[list[str], list[str]]:
    """The window section's opening lines, statement first, and the verbatim
    stamps the trailing "since" line shows (empty when the window is empty)."""
    if win.start_at is None:
        return [NO_ACTIVITY_NOTE], []
    lines: list[str] = []
    if win.mostly_downtime:
        lines.append(MOSTLY_DOWNTIME_NOTE)
    elif win.downtime_gaps > 0:
        lines.append(DOWNTIME_NOTE)
    stamp = win.start_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines.append(f"window since {stamp}")
    return lines, [stamp]


def _rendered_whole(fig: Figure, text: str) -> bool:
    """True when *fig*'s full ``[id] ...: value`` token survived every cut, so a
    line cap that clipped its value leaves it backing nothing."""
    if fig.id.startswith("problem."):
        token = f"[{fig.id}] {_fmt(fig.value)}"
    elif fig.id.startswith("version.") and fig.id.endswith(".tasks_succeeded"):
        token = f"[{fig.id}] tasks succeeded: {_fmt(fig.value)}"
    else:
        token = f"[{fig.id}] {_rewrite(fig.label)}: {_fmt(fig.value)}"
    return re.search(re.escape(token) + r"(?=[;\n ]|$)", text) is not None


def _parse_finding(raw: Any) -> Finding | None:
    if not isinstance(raw, dict):
        return None
    text, ids, derived = raw.get("text"), raw.get("figure_ids"), raw.get("derived")
    if not isinstance(text, str) or not isinstance(ids, list):
        return None
    if not all(isinstance(i, str) for i in ids):
        return None
    parsed: Derived | None = None
    if derived is not None:
        if not isinstance(derived, dict):
            return None
        op, operands, value = derived.get("op"), derived.get("operands"), derived.get("value")
        if not isinstance(op, str) or not isinstance(operands, list):
            return None
        if not all(isinstance(o, str) for o in operands):
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        parsed = Derived(op, tuple(operands), float(value))
    return Finding(text, tuple(ids), parsed)


def _too_many_ids(finding: Finding) -> bool:
    operands = finding.derived.operands if finding.derived is not None else ()
    return max(len(finding.figure_ids), len(operands)) > MAX_FIGURE_IDS_PER_FINDING


def parse_findings(node_id: str, value: Any) -> tuple[list[Finding], list[Dropped]]:
    """Read a decoded node reply into findings; a bad shape is dropped ``malformed``."""
    if not isinstance(value, dict) or not isinstance(value.get("findings"), list):
        return [], [Dropped(node_id, "malformed", "reply is not a findings object")]
    kept: list[Finding] = []
    dropped: list[Dropped] = []
    for i, raw in enumerate(value["findings"]):
        finding = _parse_finding(raw)
        if finding is None:
            dropped.append(Dropped(node_id, "malformed", str(raw)[:MAX_LINE_CHARS]))
        elif i >= MAX_FINDINGS_PER_NODE or _too_many_ids(finding):
            dropped.append(Dropped(node_id, "overflow", finding.text[:MAX_LINE_CHARS]))
        elif len(finding.text) > MAX_FINDING_CHARS:
            dropped.append(Dropped(node_id, "overlong", finding.text[:MAX_LINE_CHARS]))
        else:
            kept.append(finding)
    return kept, dropped


def _close(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=0.02, abs_tol=0.01)


def _apply(op: str, values: Sequence[float]) -> float | None:
    """Recompute a derived value; ratio/percent over [a, ..., z] is (a + ... + y) / z."""
    if op == "sum":
        return sum(values)
    if op == "difference":
        if len(values) != 2:
            return None
        return values[0] - values[1]
    if len(values) < 2 or values[-1] == 0:
        return None
    share = sum(values[:-1]) / values[-1]
    return share if op == "ratio" else 100.0 * share


def _backs(numeral: float, values: Sequence[tuple[float, bool]]) -> bool:
    # Prose writes a magnitude ("fell by 1.2"); a signed figure backs it. Only
    # a fraction figure backs its x100 ("80%" for 0.8): a USD amount or a count
    # stated 100x too large stays unbacked.
    for raw, fraction in values:
        v = abs(raw)
        scaled = (v, 100.0 * v) if fraction else (v,)
        for w in scaled:
            # A rounded integer is backed only within 10% of the figure, so
            # 0.51 USD is never "1 USD" and 0.4 never "0".
            rounded = numeral.is_integer() and math.floor(w + 0.5) == numeral
            if _close(numeral, w) or (rounded and abs(numeral - w) <= 0.1 * w):
                return True
    return False


def judge_finding(finding: Finding, recomputed: Mapping[str, float], pack: EvidencePack) -> str | None:
    """Return the drop reason for *finding*, or ``None`` to keep it."""
    cited = list(finding.figure_ids)
    if finding.derived is not None:
        cited += list(finding.derived.operands)
    for fid in cited:
        if fid not in pack.figures or fid not in recomputed:
            return "unknown_figure"
    values = [(recomputed[f], pack.figures[f].fraction) for f in cited]
    if finding.derived is not None:
        if finding.derived.op not in ALLOWED_OPS:
            return "bad_op"
        if sum(bool(_VERSION_COST.match(o)) for o in finding.derived.operands) > 1:
            # Version cost figures are overlapping rolling-window spend, so any op
            # over two of them (a sum double-counts; a ratio/difference compares
            # the same reused number) asserts a figure the pack never measured.
            return "cross_version_cost"
        if finding.derived.op in ("ratio", "percent") and len(set(finding.derived.operands)) != len(
            finding.derived.operands
        ):
            # A repeated operand would inflate a share ([a, a, total] -> 2a/total).
            return "bad_op"
        result = _apply(finding.derived.op, [recomputed[o] for o in finding.derived.operands])
        if result is None or not _close(finding.derived.value, result):
            return "value_mismatch"
        values.append((result, False))
        operands = finding.derived.operands
        if finding.derived.op in ("ratio", "percent") and len(operands) >= 3:
            # An n-ary share's numerator sum is a number the prose may state.
            values.append((sum(recomputed[o] for o in operands[:-1]), False))
    scan = finding.text
    for quoted in sorted(pack.verbatim, key=len, reverse=True):
        scan = scan.replace(quoted, " ")
    for match in _NUMERAL.finditer(scan):
        token = match.group(0)
        if token in pack.entity_ids:
            continue
        if not _backs(float(token), values):
            return "unbacked_numeral"
    return None


def critique(
    findings: Sequence[Finding],
    inputs: EvidenceInputs,
    pack: EvidencePack,
    *,
    node_id: str = "",
) -> tuple[list[Finding], list[Dropped]]:
    """Stage 2: keep each finding every cited figure of which recomputes. $0."""
    recomputed = recompute_figures(inputs)
    kept: list[Finding] = []
    dropped: list[Dropped] = []
    for finding in findings:
        reason = judge_finding(finding, recomputed, pack)
        if reason is None:
            kept.append(finding)
        else:
            dropped.append(Dropped(node_id, reason, finding.text[:MAX_LINE_CHARS]))
    return kept, dropped


def build_lens_nodes(pack: EvidencePack) -> list[WorkflowNode]:
    """The four Stage 1 lens nodes, framed by the objective prompt only."""
    return [
        WorkflowNode(
            f"lens.{name}",
            LENS_CALLER,
            template.format(pack=pack.text),
            system=select_objective_prompt(),
            output_format=LENS_OUTPUT_FORMAT,
        )
        for name, template in LENS_PROMPTS.items()
    ]


def _finding_dict(f: Finding) -> dict[str, Any]:
    derived = None
    if f.derived is not None:
        derived = {"op": f.derived.op, "operands": list(f.derived.operands), "value": f.derived.value}
    return {"text": f.text, "figure_ids": list(f.figure_ids), "derived": derived}


def build_synth_node(pack: EvidencePack, kept: Mapping[str, Sequence[Finding]]) -> WorkflowNode:
    """The synth node; each lens's kept findings are re-fenced before they enter."""
    fenced = "\n".join(
        render_untrusted(mark_untrusted(
            "workflow_node", node_id,
            json.dumps({"findings": [_finding_dict(f) for f in findings]}),
        ))
        for node_id, findings in kept.items()
    )
    return WorkflowNode(
        SYNTH_NODE_ID,
        SYNTH_CALLER,
        SYNTH_PROMPT.format(pack=pack.text, findings=fenced),
        system=select_objective_prompt(),
        output_format=SYNTH_OUTPUT_FORMAT,
    )


def _rewrite(text: str) -> str:
    return _HASH_REF.sub(r"PR \1", text)


def rewrite_hash_refs(text: str) -> str:
    """Replace every ``#NNN`` with ``PR NNN`` so the post names no issue."""
    return _rewrite(text)


def _footer(kept: int, dropped: int, halt: HaltReason | None) -> str:
    line = f"\n\n(kept {kept}, dropped {dropped})"
    if halt is not None:
        line += f"\nRun halted: {halt.value}."
    return line


def _bound(body: str, footer: str) -> str:
    room = MAX_POST_CHARS - len(footer)
    if len(body) > room:
        body = body[: max(room - 1, 0)] + "…"
    return body + footer


def render_findings(title: str, kept: Sequence[Finding], dropped: int, halt: HaltReason | None) -> str:
    """Render *kept* under *title*, bounded by :data:`MAX_POST_CHARS`."""
    body = title + "\n" + "\n".join(f"- {f.text}" for f in kept)
    return _bound(_rewrite(body), _footer(len(kept), dropped, halt))


def render_mechanical(kept: Sequence[Finding], dropped: Sequence[Dropped], halt: HaltReason | None) -> str:
    """The fallback post: the kept lens findings, verbatim."""
    return render_findings("Operational review (lens findings, unsynthesised)", kept, len(dropped), halt)


def render_nothing_recomputable(
    dropped_count: int, halt: HaltReason | None, *, replied: int = 1,
) -> str:
    """The post when no finding survived the critic.

    *replied* counts the lens nodes that returned a reply; at zero the post
    names that cause instead of blaming the critic.
    """
    if replied == 0:
        body = "Operational review: no lens returned a reply, so there is nothing to report."
    elif dropped_count == 0:
        body = "Operational review: the lenses returned no findings, so there is nothing to report."
    else:
        body = (
            "Operational review: nothing recomputable. "
            f"All {dropped_count} findings were dropped by the critic "
            "(malformed, over a cap, or a cited figure that did not recompute)."
        )
    return _bound(body, _footer(0, dropped_count, halt))


def _read_outcome(
    outcome: NodeOutcome, inputs: EvidenceInputs, pack: EvidencePack,
) -> tuple[list[Finding], list[Dropped]]:
    if outcome.status is not NodeStatus.DONE or outcome.output is None:
        return [], []
    try:
        value = decode_untrusted_json(outcome.output)
    except ValueError:
        return [], [Dropped(outcome.node_id, "malformed", "reply is not JSON")]
    findings, dropped = parse_findings(outcome.node_id, value)
    kept, refused = critique(findings, inputs, pack, node_id=outcome.node_id)
    return kept, dropped + refused


async def run_operational_review(
    inputs: EvidenceInputs,
    *,
    seam: WorkflowSeam,
    run: WorkflowRun,
    post: Callable[[str], str],
    untrusted_input: bool,
) -> ReviewOutcome:
    """Run Stages 0 to 3 on one :class:`WorkflowRun`; post exactly once.

    A non-transient node error propagates (no post).
    """
    pack = build_evidence_pack(inputs)
    lens_outcomes = await fan_out(
        build_lens_nodes(pack), LENS_WIDTH, run=run, seam=seam, untrusted_input=untrusted_input,
    )
    per_lens: dict[str, list[Finding]] = {}
    dropped: list[Dropped] = []
    for outcome in lens_outcomes:
        kept, refused = _read_outcome(outcome, inputs, pack)
        dropped.extend(refused)
        if kept:
            per_lens[outcome.node_id] = kept
    lens_kept = [f for fs in per_lens.values() for f in fs]
    final: list[Finding] = lens_kept
    if not lens_kept:
        replied = sum(o.status is NodeStatus.DONE for o in lens_outcomes)
        text = render_nothing_recomputable(len(dropped), run.halt, replied=replied)
    else:
        (synth,) = await fan_out(
            [build_synth_node(pack, per_lens)], 1, run=run, seam=seam, untrusted_input=True,
        )
        synth_kept, synth_dropped = _read_outcome(synth, inputs, pack)
        dropped.extend(synth_dropped)
        if synth_kept:
            final = synth_kept
            text = render_findings("Operational review", synth_kept, len(dropped), run.halt)
        else:
            text = render_mechanical(lens_kept, dropped, run.halt)
    text = rewrite_hash_refs(text)
    message_id = post(text)
    return ReviewOutcome(message_id, tuple(final), tuple(dropped), run.halt, text)
