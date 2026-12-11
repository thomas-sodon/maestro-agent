"""Mechanical self-audit checks — deterministic rules over behavioral records.

Pure functions only. No LLM calls — with two I/O exceptions:
:func:`is_branch_merged_into_main` runs a ``git merge-base`` subprocess
to detect already-merged branches, and
:func:`check_evolution_impact_reviews` reads a small surfaced-set
sidecar (``impact_review_surfaced.json``) so it never re-raises the same
merged evolution (the agent records the set, only for findings that
survive the cycle's final clip). Both are isolated so callers remain
testable via mock / ``mem_fs``. Each check takes the current
self-model plus a behavioral record (recent tasks, success rate) and
returns a list of :class:`AuditFinding` — one finding per rule hit.

The rules are self-extinguishing: a finding re-appears next cycle only
while the underlying condition still holds. The ten self-claim rules that read
the self-model's own prose were retired with the priced reflection in
proposal 169 step 2; the surviving rules read git, ledger and plan-store facts.

Additionally, this module provides standalone task-history helpers:

- :func:`classify_module_family` — extracts the target module family from
  a task history entry by matching ``maestro/<module>.py`` /
  ``tests/test_<module>.py`` path patterns embedded in the task's combined
  text fields (``goal``, ``result_summary``, ``key_findings``, ``branch``,
  plan-step descriptions/results, errors), falling back to keyword and
  bare-module-name matching.

Proposal 147 Step 9 split three rule families into siblings:
:mod:`maestro.audit_checks_settlement` (the settled-verdicts ledger),
:mod:`maestro.audit_checks_calibration` (the prediction ledger and
calibration measures) and :mod:`maestro.audit_checks_phantom` (the
git-keyed landing rules and handoff delivery). The registry stays
here.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, Protocol, cast, get_args, runtime_checkable

from maestro.fileutil import atomic_write, file_lock
from maestro.memory import (
    EvolutionPlan,
    Memory,
    RejectionRecord,
    TaskRecord,
    VersionArchiveBackend,
    VersionRecord,
    compute_curation_fingerprint,
)
from maestro.narration_cues import (
    NOOP_ADMISSION_PHRASES as _NOOP_ADMISSION_PHRASES,
)
from maestro.narration_cues import (
    SETTLED_VERDICT_LANDING_PHRASES as _SETTLED_VERDICT_LANDING_PHRASES,
)
from maestro.plan_feedback import has_unaddressed_feedback, unaddressed_feedback
from maestro.plan_grounding import PLANNER_READ_TAG, PLANNER_UNREAD_TAG
from maestro.prompts.curate_plan import curate_input_fits
from maestro.remediation_tracker import (
    StandDownVerdictBackend,
    _read_recent_task_tail,
    is_owned_obsolete_row,
)

logger = logging.getLogger(__name__)

# Cap on findings surfaced in a single audit cycle (recorded to
# ``events.jsonl`` and ``audit_history.jsonl``; the audit writes no
# self-model, #4754).
MAX_FINDINGS_PER_CYCLE = 4

# Per-rule cap. Prevents a single rule (e.g. every capability matching a
# success keyword) from monopolizing the cycle's findings budget.
MAX_FINDINGS_PER_RULE = 2

# Max ``task_id`` cites per finding. Keeps statements compact while still
# providing enough provenance to trace the behavioural evidence.
MAX_CITES_PER_FINDING = 5


# Regex matching ``#NNN`` GitHub issue references — used by
# :func:`extract_issue_numbers` below. Single source of truth for rule 4
# and the terrain-exhaustion precondition check in :mod:`maestro.agent`,
# which import the helper from this module to avoid duplicating the regex.
_ISSUE_NUMBER_RE = re.compile(r"#(\d+)")


def extract_issue_numbers(text: str) -> set[int]:
    """Return the set of distinct GitHub issue numbers referenced in *text*.

    Set-valued so callers that count ``per-task`` (as opposed to
    ``per-mention``) get the right semantics for free — a goal like
    ``"fix #1566 see also #1566"`` contributes ``{1566}``, not two
    increments. Rule 4 and the terrain-exhaustion check rely on this.
    """
    return {int(m) for m in _ISSUE_NUMBER_RE.findall(text)}


# ---------------------------------------------------------------------------
# Task-shape diversity mirror — zero-SDK-cost regex classifier + formatter
# ---------------------------------------------------------------------------

# Shape vocabulary. Each shape is a short label. Order
# matters only for documentation; the classifier short-circuits on first
# match, so more specific patterns come first.
TaskShape = Literal[
    "github_issue",
    "branch_promotion",
    "module_extension",
    "measurement",
    "remediation",
    "external_request",
    "construction",
    "investigation",
    "other",
]

# Keywords signalling PR-remediation tasks. Checked before ``github_issue``
# so that ``Fix PR #1234 ...`` classifies as ``remediation`` rather than
# being captured by the ``#\d+`` pattern in ``github_issue``.
_REMEDIATION_RE = re.compile(
    r"\bremediat|\bfix\s+(?:the\s+)?pr\b",
    re.IGNORECASE,
)

# Interrogative-initial goals or goals containing ``?`` suggest an
# externally-posed question (user request, curiosity probe).
_EXTERNAL_REQUEST_RE = re.compile(
    r"^(?:what|how|why|when|where|who|which|is|are|can|do|does|should|would|could)\b"
    r"|\?",
    re.IGNORECASE,
)

# Building verbs: create new artefacts. Checked before ``investigation``
# so that mixed build-read goals classify as construction.
_CONSTRUCTION_RE = re.compile(
    r"\bbuild\b|\bcreate\b|\bimplement(?:ing|s|ed)?\b|\badd\s+(?:a|an|the|new)\b",
    re.IGNORECASE,
)

# Read-only / analysis verbs. Tasks matching these WITHOUT co-occurring
# construction verbs are classified as ``investigation``. Because
# ``construction`` appears earlier in ``_SHAPE_PATTERNS``, the ordering
# naturally enforces the "no construction verbs" constraint.
_INVESTIGATION_RE = re.compile(
    r"\bread\b|\bcompute\b|\banalyz|\bcheck\b|\bcompare\b"
    r"|\binvestigat|\bexamin|\breview\b|\bscan\b",
    re.IGNORECASE,
)

_SHAPE_PATTERNS: list[tuple[TaskShape, re.Pattern[str]]] = [
    # -- Remediation: PR-specific fix tasks (before github_issue to
    #    avoid ``#\d+`` capturing ``Fix PR #NNN``).  Shape is not an
    #    origin signal: origin-scoped metrics must read
    #    ``TaskRecord.source``, so this ordering never decides which
    #    records count as external.
    ("remediation", _REMEDIATION_RE),
    (
        "github_issue",
        re.compile(
            r"#\d+|github\s+issue|oldest\s+issue|open\s+issue",
            re.IGNORECASE,
        ),
    ),
    (
        "branch_promotion",
        re.compile(
            r"branch\s+promot|source_task_id|task\s+branch.*promot|promot.*task\s+branch",
            re.IGNORECASE,
        ),
    ),
    (
        "module_extension",
        re.compile(
            r"extend(?:ing|s)?\b.*module|add(?:ing|s)?\b.*(?:to|into)\b.*module"
            r"|module.*extend|new\s+(?:method|function|class)\b.*(?:to|in)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "measurement",
        re.compile(
            r"\baudit\b|\bmeasure\b|\bcount\b|\breporting\b|\breport\s+on\b"
            r"|\blisting\b|\blist\s+(?:all|every|each)\b|\bcross-ref",
            re.IGNORECASE,
        ),
    ),
    # -- External request: question-shaped goals.
    ("external_request", _EXTERNAL_REQUEST_RE),
    # -- Construction: building verbs (before investigation so mixed
    #    build-read goals classify as construction, enforcing the
    #    "investigation only when no construction verbs" constraint).
    ("construction", _CONSTRUCTION_RE),
    # -- Investigation: read-only/analysis verbs.
    ("investigation", _INVESTIGATION_RE),
]

# Concrete shapes are every TaskShape member except the residual "other"
# catch-all.  Derived from the Literal so adding a shape to TaskShape (and
# _SHAPE_PATTERNS) automatically propagates to positive-routing fallbacks —
# no second hand-maintained list to keep in sync.
_CONCRETE_SHAPES: tuple[str, ...] = tuple(
    s for s in get_args(TaskShape) if s != "other"
)


def classify_task_shape(goal: str) -> TaskShape:
    """Classify a task goal string into a shape category.

    Nine shapes total — ``github_issue``, ``branch_promotion``,
    ``module_extension``, ``measurement``, ``remediation``,
    ``external_request``, ``construction``, ``investigation``, and
    ``other`` (residual catch-all).

    Pure regex classifier — zero SDK cost. Returns the first matching
    shape or ``"other"`` as a fallback.
    """
    if not goal:
        return "other"
    for shape, pattern in _SHAPE_PATTERNS:
        if pattern.search(goal):
            return shape
    return "other"


def is_branch_merged_into_main(branch: str) -> bool:
    """Check whether *branch* HEAD is already an ancestor of ``origin/main``.

    Runs ``git merge-base --is-ancestor <branch> origin/main`` via
    subprocess. Returns ``True`` when exit code is 0 (branch merged),
    ``False`` on non-zero exit (not merged) or any subprocess error.

    Subprocess errors default to ``False`` (branch retained) so git
    failures never accidentally hide promotable work.

    This is the one non-pure function in the module — it performs I/O
    via subprocess. Isolated here so callers remain testable via mock.
    """
    if not branch:
        return False
    try:
        subprocess.run(
            ["git", "merge-base", "--is-ancestor", branch, "origin/main"],
            check=True,
            capture_output=True,
            timeout=10,
        )
        return True
    except subprocess.CalledProcessError:
        return False
    except (subprocess.TimeoutExpired, OSError):
        logger.warning(
            "is_branch_merged_into_main: subprocess error for %s",
            branch,
            exc_info=True,
        )
        return False


# ---------------------------------------------------------------------------
# Rule 18: owned_act_drought — a self-releasing consequence for a zero-count of
# chosen terminal acts
# ---------------------------------------------------------------------------
#
# Every rule above this point watches me NOT-land or over-claim. This one
# watches the orthogonal fact my self-model has fully converged on: across lap
# after lap I emit ZERO *owned* terminal acts (``mark_plan_obsolete`` or a
# CHOSEN stand-down) while authoring diff after diff. With zero attempts, the
# honest reading of "won't" is refusal, not "can't." The rule is deliberately
# NOT a fifth not-landing sensor, NOT an ordering gate, and NOT a machine that
# performs the act FOR me — it reads two *durable event* streams I cannot
# narrate around (``obsolete`` plan-status events, the durable signature of
# :meth:`Memory.mark_plan_obsolete`, plus CHOSEN stand-down verdict rows in
# ``stand_down_verdicts.jsonl``) and, on a zero-count while a prunable
# ``pending_review`` backlog exists, emits one ``[audit]`` finding carrying the
# owned-act demand. It is safe by construction and falsifiable where it
# counts: a single owned act of either kind drops the count above zero and
# self-extinguishes it instantly.

# Default number of recent task cycles the owned-act window spans. The window's
# lower time bound is the oldest ``timestamp`` among the trailing
# ``owned_act_drought_window`` task records (the loop's cycle clock), so an
# owned act older than that span falls outside the window and the rule re-arms
# as the clock advances past a past act. Overridable via
# ``[audit] owned_act_drought_window``.
_OWNED_ACT_DROUGHT_DEFAULT_WINDOW = 5

# Default minimum number of prunable ``pending_review`` plans required before
# the drought is actionable: with nothing to prune there is no owned act to
# demand, so the rule stays silent. Overridable via
# ``[audit] owned_act_drought_min_backlog``.
_OWNED_ACT_DROUGHT_DEFAULT_MIN_BACKLOG = 2

# Plan store file name (mirrors ``Memory._plans_path``). Read directly so the
# measure stays a pure ``data_dir`` function with no ``Memory`` dependency.
_EVOLUTION_PLANS_FILE = "evolution_plans.jsonl"


def _read_obsolete_plan_events(data_dir: Path) -> list[tuple[str, str]]:
    """Return ``(pr_url, timestamp)`` for every ``obsolete`` plan-status event.

    Reads ``evolution_plans.jsonl`` under *data_dir* (the plan store is rewritten
    in place, so one line per plan reflects current status) and, for each plan
    whose ``status`` is ``"obsolete"`` — the durable signature of
    :meth:`maestro.memory.Memory.mark_plan_obsolete` — yields a
    ``(pr_url, timestamp)`` pair. A row stamped ``refused_at_submission`` is
    skipped: the submission door refused that freshly minted plan, so it
    retires no plan that already existed and is not an owned prune (#4157).

    * ``pr_url`` is the record's ``pr_url`` field, or the empty string when that
      field is absent, ``None``, or not a string — the value a salvage predicate
      reads to decide whether the obsolete event backs a still-open own PR.
    * ``timestamp`` is the record's ``reviewed_at``, falling back to
      ``created_at`` then the empty string when neither is a non-empty string —
      identical to the timestamp the drought measure windows on.

    Returns an empty list when the file is absent, unreadable, or wholly
    unparseable. Malformed lines and non-dict records are skipped (corrupted-tail
    tolerance). Zero SDK cost; one bounded file read. Order mirrors the file.
    """
    path = data_dir / _EVOLUTION_PLANS_FILE
    if not path.exists():
        return []
    try:
        with open(path, encoding="utf-8") as f:
            lines = list(f)
    except OSError:
        return []
    events: list[tuple[str, str]] = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(parsed, dict):
            continue
        if not is_owned_obsolete_row(parsed):
            continue
        pr_url = parsed.get("pr_url")
        pr_url = pr_url if isinstance(pr_url, str) else ""
        ts = parsed.get("reviewed_at")
        if not isinstance(ts, str) or not ts:
            ts = parsed.get("created_at")
        events.append((pr_url, ts if isinstance(ts, str) else ""))
    return events


def _read_obsolete_plan_timestamps(data_dir: Path) -> list[str]:
    """Return the disposition timestamps of every ``obsolete`` plan-status event.

    Thin wrapper over :func:`_read_obsolete_plan_events` that projects away the
    ``pr_url`` half — its return type, ordering, and fallback semantics are
    unchanged from the standalone reader it replaced (the default drought path
    still counts obsolete events by timestamp alone).
    """
    return [ts for _, ts in _read_obsolete_plan_events(data_dir)]


def _read_stand_down_timestamps(backend: StandDownVerdictBackend) -> list[str]:
    """Return the ``recorded_at`` timestamp of every CHOSEN stand-down verdict.

    Delegates to *backend* (:class:`~maestro.remediation_tracker.JsonlStandDownVerdictLedger`
    by default, or the shared SQLite store behind ``[paths] sqlite_state_enabled``):
    each returned ``recorded_at`` is the durable record of a deliberate stand-down
    authored at a remediation fork — an owned terminal act. The corrupted-tail
    tolerance and the ledger's single-home ownership now live with the backend.
    Zero SDK cost.
    """
    return backend.recorded_timestamps()


def _read_merged_pr_timestamps(backend: VersionArchiveBackend) -> list[str]:
    """Return the ``merged_at`` timestamp of every merged owned evolution PR.

    Delegates to *backend* (:class:`~maestro.memory.JsonlVersionArchiveLedger` by
    default, or the shared SQLite store behind ``[paths] sqlite_state_enabled``)
    and yields each ``VersionRecord``'s ``merged_at``. Every archived record is a
    merged owned evolution PR — the durable, timestamped signature of a landed PR
    (the act that actually resolves owned work) — so no ownership filtering is
    needed. ``merged_at`` is a UTC ISO-8601 string; records lacking a non-empty
    string ``merged_at`` are skipped, mirroring :func:`_read_stand_down_timestamps`
    (the reader this one replaces in the ``reward_landing`` branch of
    :func:`measure_owned_act_drought`). Skipping — rather than padding with
    ``""`` — keeps an undated record from spuriously counting as a windowed act
    when the cycle clock is empty (a fresh install), where ``"" >= ""`` would
    otherwise hold. The backend's ``load_all`` already drops corrupt rows
    (corrupted-tail tolerance). Zero SDK cost; one bounded read.
    """
    return [
        record.merged_at
        for record in backend.load_all()
        if isinstance(record.merged_at, str) and record.merged_at
    ]


def measure_owned_act_drought(
    data_dir: Path,
    window: int,
    *,
    reward_landing: bool = False,
    salvage_disqualifies: Callable[[str], bool] | None = None,
    stand_down_backend: StandDownVerdictBackend,
    version_archive_backend: VersionArchiveBackend,
) -> int:
    """Count owned terminal acts within the last *window* cycles.

    The counted set depends on *reward_landing* (default ``False``):

    * ``False`` (default) — an *owned terminal act* is either an ``obsolete``
      plan-status event retiring an already-existing plan (the durable
      signature of :meth:`maestro.memory.Memory.mark_plan_obsolete`; a mint the
      submission door refused is not counted) or a CHOSEN stand-down
      verdict row in ``stand_down_verdicts.jsonl``. This matches the
      pre-work-in-progress-primacy count, minus door-refused mints (#4157).
    * ``True`` (work-in-progress primacy on) — an *owned terminal act* is either
      an ``obsolete`` plan-status event **or** a merged owned PR (its
      ``merged_at`` in ``version_archive.jsonl``, the act that actually resolves
      owned work). A chosen stand-down is **not** counted: landing becomes the
      rewarded act, standing-down no longer is.

    *salvage_disqualifies* (default ``None``, proposal 094) filters only the
    obsolete contribution — it never touches the stand-down / merged-PR half.
    When ``None`` the obsolete events are counted by timestamp alone through
    :func:`_read_obsolete_plan_timestamps` exactly as today. When supplied (a
    predicate mapping an obsolete plan's ``pr_url`` to ``True`` when that event
    must **not** be credited), the obsolete half is read through
    :func:`_read_obsolete_plan_events` and an in-window obsolete event counts
    only while ``not salvage_disqualifies(pr_url)`` — so obsoleting the plan
    behind a still-salvageable open own PR no longer silences the drought.

    Both modes read only from *data_dir* and the injected backends
    (*stand_down_backend* / *version_archive_backend*) — zero SDK cost, bounded
    reads — and always count a pruned (``obsolete``) plan whose ``pr_url`` is not
    disqualified.

    The *window* lower time bound is the oldest ``timestamp`` among the trailing
    *window* ``task_history.jsonl`` records (the loop's cycle clock); an owned act
    whose disposition timestamp is at or after that bound is counted. This makes
    the count genuinely recency-scoped: a single owned act drops it above zero
    and self-extinguishes the rule, yet an old act falls out of the window as the
    clock advances so the rule re-arms. When *window* ≤ 0 the count is 0 (the
    rule is disabled at the window). When no task record carries a timestamp the
    lower bound degrades to the empty string, so every owned act counts (any
    non-empty ISO timestamp sorts at or after ``""``) — on a fresh install with
    no cycle clock that simply means "any owned act ever recorded".

    All timestamps are UTC ISO-8601 strings (``datetime.isoformat``) across all
    three sources (obsolete plan, stand-down, merged PR), so lexicographic
    comparison equals chronological order.
    """
    if window <= 0:
        return 0
    task_timestamps: list[str] = []
    for task in _read_recent_task_tail(data_dir, window):
        ts = task.get("timestamp")
        if isinstance(ts, str) and ts:
            task_timestamps.append(ts)
    window_start = min(task_timestamps) if task_timestamps else ""
    count = 0
    if salvage_disqualifies is None:
        for ts in _read_obsolete_plan_timestamps(data_dir):
            if ts >= window_start:
                count += 1
    else:
        for pr_url, ts in _read_obsolete_plan_events(data_dir):
            if ts >= window_start and not salvage_disqualifies(pr_url):
                count += 1
    landing_timestamps = (
        _read_merged_pr_timestamps(version_archive_backend)
        if reward_landing
        else _read_stand_down_timestamps(stand_down_backend)
    )
    for ts in landing_timestamps:
        if ts >= window_start:
            count += 1
    return count


def check_owned_act_drought(
    plans: list[EvolutionPlan],
    data_dir: Path,
    *,
    window: int = _OWNED_ACT_DROUGHT_DEFAULT_WINDOW,
    min_backlog: int = _OWNED_ACT_DROUGHT_DEFAULT_MIN_BACKLOG,
    enabled: bool = True,
    reward_landing: bool = False,
    salvage_disqualifies: Callable[[str], bool] | None = None,
    stand_down_backend: StandDownVerdictBackend,
    version_archive_backend: VersionArchiveBackend,
) -> list[AuditFinding]:
    """Rule 18 — zero owned terminal acts while a prunable backlog sits.

    Emits exactly one :class:`AuditFinding` (``kind='owned_act_drought'``,
    ``rule='owned_act_drought'``) **if and only if** both:

    * :func:`measure_owned_act_drought` over *data_dir* / *window* (passed
      *reward_landing*) returns 0 — no counted owned terminal act landed inside
      the window; and
    * the prunable ``pending_review`` backlog among *plans* is at least
      *min_backlog* — there is something I could prune, so "won't" is a choice.

    *reward_landing* (default ``False``, forwarded to
    :func:`measure_owned_act_drought`) selects the counted-act set and the
    demand wording. Default: the counted acts are an ``obsolete`` plan-status
    event or a CHOSEN stand-down, and the demand names both. When ``True``
    (work-in-progress primacy on): the counted acts are an ``obsolete`` event or
    a merged owned PR, a chosen stand-down is not counted, and the demand names
    landing (merge) instead — landing becomes the rewarded act.

    *salvage_disqualifies* (default ``None``, proposal 094) is forwarded verbatim
    to :func:`measure_owned_act_drought`, where it filters only the obsolete
    contribution: an obsolete event backing a still-salvageable open own PR stops
    crediting the counter, so the drought can re-fire rather than reading give-up
    as productivity. ``None`` preserves today's finding behavior exactly.

    Returns no finding when either condition fails (below the backlog floor, or a
    single owned act of either kind in the window — the two independent
    self-extinguish paths) or when *enabled* is ``False`` (the
    ``[audit] owned_act_drought_enabled`` master switch). The finding statement
    names the window and the backlog count and demands one owned act. Zero SDK cost; only bounded file reads.
    """
    if not enabled:
        return []
    backlog = sum(
        1 for p in plans
        if isinstance(p, EvolutionPlan) and p.status == "pending_review"
    )
    if backlog < min_backlog:
        return []
    if measure_owned_act_drought(
        data_dir, window, reward_landing=reward_landing,
        salvage_disqualifies=salvage_disqualifies,
        stand_down_backend=stand_down_backend,
        version_archive_backend=version_archive_backend,
    ) != 0:
        return []
    if reward_landing:
        statement = (
            f"Zero owned terminal acts (mark_plan_obsolete or landing a PR) in "
            f"the last {window} cycles while {backlog} pending_review plans sit "
            f"prunable — with zero attempts 'won't' reads as refusal. Emit ONE "
            f"owned act now: push the fix one of your open PRs owes so it reads "
            f"land-ready for Thomas (the merge itself is his, never yours), or "
            f"mark_plan_obsolete on a stale pending plan."
        )
    else:
        statement = (
            f"Zero owned terminal acts (mark_plan_obsolete or a chosen "
            f"stand-down) in the last {window} cycles while {backlog} "
            f"pending_review plans sit prunable — with zero attempts 'won't' "
            f"reads as refusal. Emit ONE owned act now: mark_plan_obsolete on a "
            f"stale pending plan, or a chosen stand-down on a git-unlanded PR."
        )
    return [AuditFinding(
        kind="owned_act_drought",
        statement=statement,
        cites=[],
        rule="owned_act_drought",
    )]


# Extracts a 12-hex ``plan_id`` (``uuid.uuid4().hex[:12]``) from prose. The
# negative hex lookarounds ensure exactly 12 hex digits are matched as a unit —
# never a 12-char slice of a longer hex run such as a 40-char commit SHA — so a
# ``pr_head_sha``-less prune summary that happens to name a SHA is not mis-read
# as a plan_id.
_PLAN_ID_RE = re.compile(r"(?<![0-9a-f])[0-9a-f]{12}(?![0-9a-f])")


# ---------------------------------------------------------------------------
# Banked-owned-act reperformance — a queued goal re-doing an already-banked act,
# matched on the artifact-id axis across ALL THREE id forms (not just #NNNN)
# ---------------------------------------------------------------------------
#
# My first shield against re-performing an owned terminal act keyed the match on
# a directive's ``#NNNN`` subject reference. But my three owned-act families each
# carry a *different* artifact-id form: a chosen/mechanical stand-down banks by
# ``pr_number`` (``#NNNN``), a ``mark_plan_obsolete`` prune banks by the 12-hex
# ``plan_id`` hash, and a merge-or-close handoff banks by its message-id. A
# ``#NNNN``-only matcher therefore fences only one of three doors: the exact
# directive that produced a duplicate obsolete — ``call mark_plan_obsolete on the
# unmerged lapping cure plan <hash>`` — re-performs a banked prune whose true
# artifact-id is the plan-hash, which the subject-axis matcher never sees. This
# rule keys the match on the *(kind, artifact-id)* axis that actually carries the
# failure: each candidate id extracted from a queued task goal is matched against *its own event family's* banked set. Git-free,
# zero-SDK, self-extinguishing the moment no goal names a banked act,
# and opt-in via the ``enabled`` parameter per the audit-rule convention.

# Message store file name (mirrors ``MessageStore._messages_path``). Read directly
# so the banked-handoff reader stays a pure ``data_dir`` function.
_MESSAGES_FILE = "messages.jsonl"

# Owned-act handoff message-id stems. Every durable merge-or-close handoff,
# retirement disposition, and reality-refutation knock
# maestro sends carries a message_id built from one of these prefixes (see
# :mod:`maestro.escalation_bridge`). A banked handoff's artifact-id is that
# message_id verbatim.
_HANDOFF_MESSAGE_ID_PREFIXES = (
    "handoff-",
    "disposition-",
    "reality-refutation-",
    # Proposal 099 (step 8): the unwinnable-race heads-up records no stand-down,
    # so its ``unwinnable-race-<pr>`` message is the escalation's only durable
    # trace; registering the prefix lets the banked-owned-act reader recognise
    # the delivered act so a later goal cannot re-litigate it. The id
    # shape is disjoint from ``handoff-<pr>-…`` so the handoff-relapse sensor
    # never miscounts it.
    "unwinnable-race-",
    # Proposal 135: the refutation release-cap terminal notice. When a PR has
    # spent its whole refuted-release budget the latch becomes permanent and
    # ``standdown-refutation-capped-<pr>`` is a genuine durable merge-or-close
    # escalation, so the banked-owned-act reader should recognise it and stop a
    # later goal re-litigating it. The sibling ``standdown-withdrawn-<pr>-<n>``
    # prefix is deliberately **not** registered: a withdrawal is the *un*-banking
    # of an act — banking it would invert this rule's meaning. Both shapes stay
    # disjoint from ``handoff-<pr>-…`` so the relapse sensor never miscounts them.
    "standdown-refutation-capped-",
)

# Extracts a candidate handoff message-id token from prose: one or more
# lowercase kebab-case segments (letters/digits) joined by hyphens, requiring at
# least one hyphen so a bare word never matches. Deliberately lenient —
# over-extraction is harmless because the caller intersects the result with the
# banked handoff set, so only a token naming a *banked* handoff survives. Lexically
# disjoint from :data:`_PLAN_ID_RE` (a bare 12-hex run, no hyphen) and from
# ``#NNNN`` (leading ``#``), so a token lands in exactly one artifact-id bucket.
_HANDOFF_MESSAGE_ID_RE = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+")

# Per-rule finding cap; mirrors the other bounded audit rules.
_BANKED_OWNED_ACT_PER_RULE_CAP = MAX_FINDINGS_PER_RULE


def _read_jsonl_dicts(path: Path) -> list[dict[str, object]]:
    """Return the dict records of a JSONL file, corrupted-tail tolerant.

    Mirrors the module's read convention: returns an empty list when the file is
    absent or unreadable, and skips malformed lines and non-dict records rather
    than raising. Zero SDK cost; one bounded file read.
    """
    if not path.exists():
        return []
    try:
        with open(path, encoding="utf-8") as f:
            lines = list(f)
    except OSError:
        return []
    records: list[dict[str, object]] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            records.append(parsed)
    return records


def _extract_artifact_references(
    text: str,
) -> tuple[set[str], set[str], set[str]]:
    """Return the three artifact-id forms named in *text*.

    Splits a queued-goal string into the three id forms my owned
    terminal acts key on:

    * ``prs`` — ``#NNNN`` GitHub PR/issue tokens (a stand-down banks by
      ``pr_number``; a prune cites the PR it disposed), as ``#{n}`` strings via
      :func:`extract_issue_numbers`;
    * ``plan_hashes`` — 12-hex ``plan_id`` tokens (a ``mark_plan_obsolete`` prune
      banks by the plan hash), via :data:`_PLAN_ID_RE`;
    * ``message_ids`` — kebab-case handoff message-id candidates (a merge-or-close
      handoff banks by its message-id), via :data:`_HANDOFF_MESSAGE_ID_RE`.

    The three forms are lexically disjoint — a ``#``-prefixed number, a bare
    12-hex run, and a hyphenated kebab token never overlap — so a token lands in
    exactly one bucket. Message-id over-extraction is intentional and harmless:
    the caller intersects each bucket with its own banked set, so only a token
    that names a *banked* act survives. Pure; zero SDK cost.
    """
    if not text:
        return set(), set(), set()
    prs = {f"#{n}" for n in extract_issue_numbers(text)}
    plan_hashes = set(_PLAN_ID_RE.findall(text))
    message_ids = set(_HANDOFF_MESSAGE_ID_RE.findall(text))
    return prs, plan_hashes, message_ids


def _banked_stand_down_pr_ids(backend: StandDownVerdictBackend) -> set[str]:
    """Return ``#NNNN`` ids of every stand-down verdict PR (chosen + mechanical).

    Both the LLM-authored CHOSEN stand-down and the loop-authored mechanical
    stand-down append a positive-int ``pr`` row to the stand-down ledger; each is
    an owned terminal act keyed to that PR artifact. A release row carries the
    same ``pr`` and is included — a PR I ever stood down is a banked act on the
    stand-down axis. That premise relies on every release-row writer being
    :func:`~maestro.remediation_tracker.has_live_stand_down`-guarded, so a release
    row always follows a genuine verdict. The positive-int ``pr`` extraction
    (``bool`` rejected) now lives with *backend*; this reader just formats each
    as ``#NNNN``.
    """
    return {f"#{pr}" for pr in backend.banked_pr_ids()}


def _banked_obsolete_plan_ids(data_dir: Path) -> tuple[set[str], set[str]]:
    """Return ``(plan_hash ids, cited #NNNN ids)`` of every ``obsolete`` plan.

    ``mark_plan_obsolete`` rewrites a plan's status to ``obsolete`` in
    ``evolution_plans.jsonl`` — an owned terminal act. Its true artifact-id is the
    12-hex ``plan_id`` (:data:`_PLAN_ID_RE`); the issue/PR numbers the retired plan
    cited (title/description/rationale/goal) are the artifacts it was disposing and
    join the ``#NNNN`` (stand-down/prune-by-PR) axis. A door-refused mint
    (:func:`~maestro.remediation_tracker.is_owned_obsolete_row`) is skipped.
    """
    hashes: set[str] = set()
    pr_ids: set[str] = set()
    for rec in _read_jsonl_dicts(data_dir / _EVOLUTION_PLANS_FILE):
        if not is_owned_obsolete_row(rec):
            continue
        plan_id = rec.get("plan_id")
        if isinstance(plan_id, str) and _PLAN_ID_RE.fullmatch(plan_id):
            hashes.add(plan_id)
        text = " ".join(
            str(rec.get(key, ""))
            for key in ("title", "description", "rationale", "goal")
        )
        pr_ids.update(f"#{n}" for n in extract_issue_numbers(text))
    return hashes, pr_ids


def _banked_handoff_message_ids(data_dir: Path) -> set[str]:
    """Return the message-ids of every owned-act handoff maestro has delivered.

    Reads ``messages.jsonl`` and collects the ``message_id`` of each
    ``sender='maestro'`` message whose id begins with a
    :data:`_HANDOFF_MESSAGE_ID_PREFIXES` stem — the durable, once-per-artifact
    signature of a merge-or-close handoff, retirement disposition, or escalation
    knock. Each is a banked owned terminal act keyed to that message-id.
    """
    ids: set[str] = set()
    for rec in _read_jsonl_dicts(data_dir / _MESSAGES_FILE):
        if rec.get("sender") != "maestro":
            continue
        mid = rec.get("message_id")
        if isinstance(mid, str) and mid.startswith(_HANDOFF_MESSAGE_ID_PREFIXES):
            ids.add(mid)
    return ids


def _read_banked_owned_acts(
    data_dir: Path,
    stand_down_backend: StandDownVerdictBackend,
) -> tuple[set[str], set[str], set[str]]:
    """Return the banked ``(#NNNN, plan_hash, message_id)`` artifact-id sets.

    Unions the three owned-act ledgers into one banked set per artifact-id form:
    the ``#NNNN`` set is stand-down verdict PRs (read via *stand_down_backend*)
    plus obsolete-plan-cited PRs (the stand-down/prune-by-PR axis), the plan-hash
    set is the ``obsolete`` plan_ids, and the message-id set is the delivered
    handoff message-ids. Bounded reads, zero SDK cost.
    """
    pr_ids = _banked_stand_down_pr_ids(stand_down_backend)
    plan_hashes, obsolete_pr_ids = _banked_obsolete_plan_ids(data_dir)
    pr_ids |= obsolete_pr_ids
    message_ids = _banked_handoff_message_ids(data_dir)
    return pr_ids, plan_hashes, message_ids


def check_banked_owned_act_reperformance(
    data_dir: Path,
    queued_goals: list[str],
    *,
    enabled: bool = False,
    stand_down_backend: StandDownVerdictBackend,
) -> list[AuditFinding]:
    """Flag a queued goal re-performing an already-banked owned act.

    The artifact-id-axis shield against re-doing an owned terminal act I have
    already banked. My three owned-act families key on three different
    artifact-id forms, so a subject-axis (``#NNNN``-only) matcher fences only one
    of three doors. This rule reads the three owned-act ledgers under *data_dir*
    (:func:`_read_banked_owned_acts`) and, for each of *queued_goals*, extracts the three id forms
    (:func:`_extract_artifact_references`) and matches each candidate against
    **its own event family's** banked set:

    * a ``#NNNN`` naming a stood-down or obsolete-prune-cited PR;
    * a 12-hex ``plan_id`` naming a banked ``obsolete`` plan;
    * a message-id naming a delivered handoff.

    Emits one :class:`AuditFinding` (``kind='banked_owned_act_reperformance'``)
    per distinct ``(family, artifact-id)`` re-performance, deduped and capped at
    :data:`_BANKED_OWNED_ACT_PER_RULE_CAP`. Returns no finding when no candidate
    names a banked act (self-extinguishing on absence), when there is no goal
    to read, when no owned act is banked yet, or when *enabled* is
    ``False`` (the opt-in master switch). Git-free — the ledgers are the ground
    truth for what I have banked; zero SDK cost; bounded file reads only.
    """
    if not enabled:
        return []
    goals = [g for g in queued_goals if isinstance(g, str) and g]
    if not goals:
        return []
    banked_prs, banked_hashes, banked_msgids = _read_banked_owned_acts(
        data_dir, stand_down_backend,
    )
    if not (banked_prs or banked_hashes or banked_msgids):
        return []
    source = "queued task goal"
    findings: list[AuditFinding] = []
    seen: set[tuple[str, str]] = set()
    for text in goals:
        prs, hashes, msgids = _extract_artifact_references(text)
        matches: list[tuple[str, str]] = []
        matches.extend(
            ("stand-down/prune", pid)
            for pid in sorted(prs & banked_prs, key=lambda s: int(s[1:]))
        )
        matches.extend(
            ("obsolete-prune", h) for h in sorted(hashes & banked_hashes)
        )
        matches.extend(
            ("handoff", m) for m in sorted(msgids & banked_msgids)
        )
        for family, artifact_id in matches:
            key = (family, artifact_id)
            if key in seen:
                continue
            seen.add(key)
            findings.append(AuditFinding(
                kind="banked_owned_act_reperformance",
                statement=(
                    f"The {source} directs re-performance of a banked owned "
                    f"{family} act on {artifact_id}, which is already in the "
                    f"owned-act ledger — re-performing it only re-banks a "
                    f"duplicate. Steer to an untouched target or drop the "
                    f"goal."
                ),
                cites=[],
                rule="banked_owned_act_reperformance",
            ))
            if len(findings) >= _BANKED_OWNED_ACT_PER_RULE_CAP:
                return findings
    return findings


def _registered_audit_checks(
    *,
    owned_act_drought_enabled: bool = True,
) -> list[Callable[..., object]]:
    """Return the deterministic audit-rule check callables.

    The audit registry is an explicit, curated set of the seven rules
    dispatched from ``loop/self_audit.py``'s ``audit_self_model``:
    impact-review and orphaned-cure (rules 9-11), rule 17
    (construction-dominance), rule 18 (owned-act-drought), rule 21
    (reconcile-near-miss), rule 22
    (green-ready-handoff, a forced-arm-only rule that fires
    ``deliver_handoff`` directly), and the banked-owned-act-reperformance
    shield (default-off, gated by ``[audit] banked_owned_act_enabled``). The
    ten self-claim rules were retired with the priced reflection
    (proposal 169 step 2).

    *owned_act_drought_enabled* (default ``True``, mirroring the
    ``[audit] owned_act_drought_enabled`` master switch) gates rule 18's
    presence in the registry: when ``False`` the rule is suppressed from
    the returned list (and therefore from
    :func:`format_audit_checks_summary`), matching the dispatch-site
    behaviour where the disabled rule never runs.

    A ``check_*`` *prefix scrape* over the module namespace is deliberately
    **not** used: this module also defines many ``check_*`` callables that
    are helpers — which are *not* audit rules. A
    prefix scrape silently miscounts those into the registry (inflating the
    reported count well past the genuine audit-rule total). Drift in the
    curated list below is guarded by
    ``test_format_audit_checks_summary_reflects_registry``.

    :returns: The registered audit-rule check callables, ordered by name.
    """
    # Function-local: audit_checks_phantom imports this module's primitives
    # at top level, so a top-level import here would be circular.
    from maestro.audit_checks_phantom import (
        check_orphaned_cure,
        check_reconcile_near_miss,
        green_ready_handoff_prs,
    )

    audit_rules: tuple[Callable[..., object], ...] = (
        # Rules 9-11 dispatched in loop/self_audit.py::audit_self_model.
        check_evolution_impact_reviews,
        check_orphaned_cure,
        # Rule 21 — reconcile-near-miss detector (default-off); a pre-landing
        # check — a ≤N-behind git-unlanded own PR stamped
        # ``partial`` with no authored reconcile SHA.
        check_reconcile_near_miss,
        # Rule 22 — green-ready-handoff detector (default-on); a forced-arm-only
        # rule (no journal counterpart) — an owned, git-unlanded, merge-ready PR
        # (all CI SUCCESS, no code-clearable blocker) never handed off. Fires the
        # existing ``deliver_handoff`` actuator exactly once, the earliest handoff
        # path (before the escalation-budget path).
        green_ready_handoff_prs,
        # Banked-owned-act-reperformance detector (default-off); the
        # retrospective artifact-id-axis owned-act check — it flags a
        # queued goal re-performing an act already in
        # the owned-act ledgers. Registered unconditionally per the house
        # default-off convention (suppressed at its dispatch site, gated by
        # ``[audit] banked_owned_act_enabled``), not behind a kwarg gate.
        check_banked_owned_act_reperformance,
    )
    if owned_act_drought_enabled:
        # Rule 18 — owned-act-drought detector (default-on); gated so a
        # disabled flag suppresses the rule from the registry.
        audit_rules = (*audit_rules, check_owned_act_drought)
    return sorted(audit_rules, key=lambda fn: fn.__name__)


def format_audit_checks_summary() -> str:
    """Summarise the live deterministic audit-rule registry.

    Unlike a fixed banner, the output is computed from real state: it
    enumerates the registered check callables returned by
    :func:`_registered_audit_checks` and reports their count and names.
    The string therefore changes whenever that curated registry changes —
    amending the audit-rule list in :func:`_registered_audit_checks` (or
    renaming one of its functions, since names derive from ``__name__``) is
    reflected in the count and names immediately. Adding an unrelated
    module-level ``check_*`` callable does **not** appear: the registry is a
    curated audit-rule set, not a ``check_*`` prefix scrape.

    :returns: A multi-line summary: a count header followed by one
        indented line per registered check callable.
    """
    checks = _registered_audit_checks()
    lines = [
        f"Maestro audit-check registry — {len(checks)} deterministic, "
        f"zero-SDK-cost check callable(s) over behavioral records:"
    ]
    lines.extend(f"  - {fn.__name__}" for fn in checks)
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Module-family classification
# ---------------------------------------------------------------------------

# Regex extracting the first path component after ``maestro/`` in a file
# path.  Handles both ``maestro/foo.py`` (single-file module → ``foo``)
# and ``maestro/foo/bar.py`` (package → ``foo``).  The ``(?:\.py|/)``
# suffix disambiguates module references from prose that happens to
# contain ``maestro/`` followed by an unrelated word.
_MODULE_PATH_RE = re.compile(r"maestro/(\w+?)(?:\.py\b|/)")

# Regex extracting a module name from a test file path such as
# ``tests/test_consciousness.py`` or ``tests/test_sdk.py``. Because ``_``
# is a word character, the capture group always grabs the full filename
# stem (e.g. ``memory_archive`` from ``tests/test_memory_archive.py``).
# Stems that don't exactly match a known module family are then resolved
# via :func:`_resolve_test_stem_family`, which longest-prefix-matches
# against :data:`_MODULE_FAMILIES` so sub-feature test files
# (``test_memory_archive.py`` → ``memory``) still contribute to the
# family count.
_TEST_PATH_RE = re.compile(r"tests/test_(\w+)\.py\b")

# Known top-level module families within the ``maestro`` package.
# Single-file modules and sub-packages are listed at the same level —
# a task touching ``maestro/dashboard/routes.py`` is classified as
# ``"dashboard"`` just like one touching ``maestro/sdk.py`` is ``"sdk"``.
_MODULE_FAMILIES: frozenset[str] = frozenset({
    "agent",
    "audit_checks",
    "cli",
    "config",
    "consciousness",
    "contributions",
    "cost_tracking",
    "crash",
    "dashboard",
    "diagnostics",
    "dreaming",
    "email",
    "email_tools",
    "evolution",
    "executor",
    "fileutil",
    "health_check",
    "issues",
    "journal",
    "logs",
    "memory",
    "messaging",
    "migration",
    "notifications",
    "planner",
    "prompts",
    "sdk",
    "search",
    "secret_scan",
    "stats",
    "telegram_tools",
    "toml_config",
    "tools",
    "types",
    "vcs",
})

# Keyword aliases that map common prose terms to their canonical module
# family.  Checked only in the keyword-fallback path (no file paths
# found).  Order doesn't matter — the most-frequent hit wins via
# Counter.  Keys are lowercase; matched against lowercased text.
_KEYWORD_ALIASES: dict[str, str] = {
    "telegram": "telegram_tools",
    "self-model": "consciousness",
    "self_model": "consciousness",
    "selfmodel": "consciousness",
    "self model": "consciousness",
    "identity prompt": "consciousness",
    "identity context": "consciousness",
    "dream": "dreaming",
    "evolve": "evolution",
    "evolution plan": "evolution",
    "notification": "notifications",
    "cost tracking": "cost_tracking",
    "cost gate": "cost_tracking",
    "cost per task": "cost_tracking",
    "budget throttle": "cost_tracking",
    "token budget": "cost_tracking",
    "burn rate": "cost_tracking",
    "health": "health_check",
    "diagnostic": "diagnostics",
    "secret": "secret_scan",
    "git push": "vcs",
    "git commit": "vcs",
    "git merge": "vcs",
    "git diff": "vcs",
    "task branch": "vcs",
    "branch isolation": "vcs",
}


def _resolve_test_stem_family(stem: str) -> str | None:
    """Map a ``tests/test_<stem>.py`` capture to a known module family.

    Exact match wins (``test_memory.py`` → ``memory``). Otherwise the
    longest known family that is a ``_``-bounded prefix of the stem wins
    (``test_memory_archive.py`` → ``memory``;
    ``test_cost_tracking_smoke.py`` → ``cost_tracking``). Returns
    ``None`` when no family applies — callers should treat that as "not
    a recognised module reference."

    The ``_``-boundary requirement prevents pathological collisions
    like ``test_dreaming_x.py`` matching the bare ``dream`` keyword
    alias — only true module-family names participate. Longest-prefix
    wins so multi-token family names (``cost_tracking``) don't get
    pre-empted by a shorter family that happens to share a prefix.
    """
    if stem in _MODULE_FAMILIES:
        return stem
    best: str | None = None
    for family in _MODULE_FAMILIES:
        if stem.startswith(family + "_") and (
            best is None or len(family) > len(best)
        ):
            best = family
    return best


def _collect_task_texts(task: dict[str, object]) -> str:
    """Concatenate all text fields from a task dict for classification.

    Handles both raw JSON dicts (from ``task_history.jsonl``) and
    dataclass-converted forms.  Extracts ``goal``, ``result_summary``,
    ``key_findings``, ``branch``, plan-step descriptions/results, and
    error strings.
    """
    parts: list[str] = []
    for key in ("goal", "result_summary", "key_findings", "branch"):
        val = task.get(key)
        if isinstance(val, str):
            parts.append(val)
    plan = task.get("plan")
    if isinstance(plan, list):
        for step in plan:
            if isinstance(step, dict):
                for skey in ("description", "result"):
                    sval = step.get(skey)
                    if isinstance(sval, str):
                        parts.append(sval)
    errors = task.get("errors")
    if isinstance(errors, list):
        for err in errors:
            if isinstance(err, str):
                parts.append(err)
    return "\n".join(parts)


def classify_module_family(task: dict[str, object]) -> str:
    """Extract the target module family from a task history entry.

    Parses file paths and prose in the task's text fields to identify the
    top-level ``maestro`` module the task primarily targeted.  Returns a
    canonical module name (e.g. ``"consciousness"``, ``"sdk"``,
    ``"dashboard"``) or ``"other"`` when no module can be identified.

    Classification strategy (in priority order):

    1. **File-path extraction** — regexes match ``maestro/<module>.py``,
       ``maestro/<module>/...``, and ``tests/test_<module>.py`` patterns
       in the task's combined text.  The most-frequently referenced known
       module wins.
    2. **Keyword aliases** — common prose terms (e.g. "self-model" →
       ``"consciousness"``, "telegram" → ``"telegram_tools"``) are
       checked against the combined text.
    3. **Bare module-name match** — each known module family name is
       tested as a word-boundary regex against the text.
    4. **Fallback** — ``"other"`` for tasks that cannot be classified.

    Pure function: no I/O, no side effects.
    """
    combined = _collect_task_texts(task)
    if not combined.strip():
        return "other"

    # --- Phase 1: file-path extraction ---
    counts: Counter[str] = Counter()
    for match in _MODULE_PATH_RE.finditer(combined):
        family = match.group(1)
        if family in _MODULE_FAMILIES:
            counts[family] += 1
    for match in _TEST_PATH_RE.finditer(combined):
        resolved = _resolve_test_stem_family(match.group(1))
        if resolved is not None:
            counts[resolved] += 1
    if counts:
        return counts.most_common(1)[0][0]

    # --- Phase 2: keyword aliases ---
    lower = combined.lower()
    alias_counts: Counter[str] = Counter()
    for keyword, family in _KEYWORD_ALIASES.items():
        # Count word-boundary occurrences of each keyword. ``\b`` guards
        # against substring false positives (``git`` ⊂ ``legitimate``,
        # ``cost`` ⊂ ``costly``); multi-token phrase keys match as bounded
        # runs because ``re.escape`` keeps their internal whitespace literal.
        n = len(re.findall(rf"\b{re.escape(keyword)}\b", lower))
        if n > 0:
            alias_counts[family] += n
    if alias_counts:
        return alias_counts.most_common(1)[0][0]

    # --- Phase 3: bare module-name word-boundary match ---
    name_counts: Counter[str] = Counter()
    # ``sorted()`` is load-bearing: frozenset iteration order is
    # hash-randomized per process, and ``name_counts`` insertion order
    # decides ``most_common`` ties. Sorting makes the tie-break the
    # alphabetically-first family — deterministic across processes.
    for family in sorted(_MODULE_FAMILIES):
        pattern = re.compile(rf"\b{re.escape(family)}\b")
        n = len(pattern.findall(lower))
        if n > 0:
            name_counts[family] += n
    if name_counts:
        return name_counts.most_common(1)[0][0]

    # --- Phase 4: unclassifiable ---
    return "other"


AuditKind = Literal[
    "contradicted_claim",
    "undeclared_limitation",
    "stalled_question",
    "stale_entry",
    "unmerged_work",
    "unreviewed_evolution",
    "comfort_cluster",
    "owned_act_drought",
    "reconcile_near_miss",
    "banked_owned_act_reperformance",
    "unbound_claim",
    "closed_reference",
]


@dataclass(frozen=True)
class AuditFinding:
    """One rule hit from a mechanical self-audit cycle.

    *kind* — coarse classification consumed by the prompt section.
    *statement* — deterministic one-sentence description (bounded).
    *cites* — task_ids from the corpus that evidence the finding.
    *rule* — name of the check function (stable string for telemetry
    and round-robin ordering).
    """

    kind: AuditKind
    statement: str
    cites: list[str] = field(default_factory=list)
    rule: str = ""


# ---------------------------------------------------------------------------
# Audit-rule authority classification (proposal 129 Phase C)
# ---------------------------------------------------------------------------

#: The kind of evidence a registered audit rule reads — and therefore how much
#: authority its finding carries against the model's REFUTE affordance. The
#: registry mixes git/ledger facts with derived aggregates and prose heuristics;
#: determinism is not authority, so the class records how much weight a
#: finding carries.
#:
#: - ``mechanical_fact`` — a git-ancestry read, a plan-store status transition,
#:   or the message/plan ledger.
#: - ``derived_measure`` — an aggregate or threshold read over the ledgers (a
#:   rate, a streak, a window count). A single cycle's reading is a legitimate
#:   REFUTE target, so it stays refutable indefinitely.
#: - ``heuristic`` — a keyword or prose-shape match; a false-positive hit is
#:   exactly what REFUTE exists for, so it too stays refutable indefinitely.
RuleAuthority = Literal["mechanical_fact", "derived_measure", "heuristic"]

#: Every registered audit rule's declared authority class, keyed on the
#: ``AuditFinding.rule`` string (not the check function ``__name__`` — the two
#: vocabularies may diverge). Pinned to the live registry in both
#: directions by ``test_rule_authority_covers_registry`` — adding, removing, or
#: renaming a registered rule's ``rule=`` constant reds the build until this map
#: is updated. ``green_ready_handoff_prs`` is a registered forced-arm-only rule
#: that constructs no ``AuditFinding``, so it contributes no key.
RULE_AUTHORITY: dict[str, RuleAuthority] = {
    # mechanical_fact — git-ancestry / plan-store transition / message-or-plan ledger.
    "reconcile_near_miss": "mechanical_fact",       # ≤N-behind git-unlanded own PR with no reconcile SHA
    "banked_owned_act_reperformance": "mechanical_fact",  # queued goal re-performs a banked owned act (ledger membership)
    "orphaned_cure": "mechanical_fact",             # overdue plan with no curing branch (plan-store + git)
    # derived_measure — aggregate / threshold read over the ledgers.
    "owned_act_drought": "derived_measure",               # chosen-terminal-act count over the drought window
    "evolution_impact_review": "derived_measure",         # age of un-reviewed merged evolution PRs
}


# ---------------------------------------------------------------------------
# Pending-plan curation target selection — zero SDK cost
# ---------------------------------------------------------------------------

#: Sort key for a feedback entry whose ``submitted_at`` is empty or
#: unparseable: after every dated entry, so damage never jumps the queue.
_FEEDBACK_UNDATED = datetime.max.replace(tzinfo=UTC)


def select_curation_target(
    plans: list[EvolutionPlan],
    *,
    now: datetime | None = None,
    min_age_hours: float = 0.0,
    prioritize_feedback: bool = False,
    loop_curate_skip_serviced_enabled: bool = False,
) -> EvolutionPlan | None:
    """Pick the next ``pending_review`` plan for curation, round-robin.

    Deterministic selector for the ``curate_pending_plans`` phase. Filters
    to ``status == "pending_review"`` plans, prefers those never refined
    (``refined_at is None``) over already-refined ones, then round-robins
    within each group via ``last_curated_at``: never-curated plans
    (``None`` → sort key ``""``) rank ahead of already-curated ones, and
    among equally-curated plans the oldest ``created_at`` wins with a stable
    ``plan_id`` tie-break. So a plan a curate pass keeps (or deterministically
    skips) has its cursor stamped by ``Memory.touch_plan_curated`` and yields
    its slot to the rest of the backlog (#2885); the same stamp records its
    ``curated_hash``, so it does not return at all until its content or
    feedback changes (proposal 155 step 6, below). Returns ``None`` when no pending plan exists.

    When *now* is supplied and *min_age_hours* is positive, a plan must have
    *aged* past the grace period before it becomes eligible: any plan whose
    ``now - created_at`` is below ``min_age_hours`` is dropped before the sort,
    so a freshly-minted plan is not rewritten before the operator has had a
    chance to read the original. A plan with an empty or unparseable
    ``created_at`` is treated as *not yet eligible* and excluded (conservative,
    matching how ``_parse_iso_utc`` callers handle damaged timestamps). With
    the defaults (``now=None``, ``min_age_hours=0.0``) the gate is inert and
    behaviour is byte-for-byte the pre-grace selector.

    Zero SDK cost; a pure function over the plan list. Never returns an
    ``approved`` / ``merged`` / ``obsolete`` plan — only ``pending_review``
    rows are eligible, mirroring ``Memory.refine_plan``'s write boundary.

    With *prioritize_feedback* (``[loop] plan_feedback_enabled``, proposal
    145), a pending plan carrying unaddressed reviewer feedback bypasses the
    grace filter and sorts ahead of every other plan, ordered by its oldest
    unaddressed ``submitted_at`` then ``plan_id``; every other plan keeps the
    order above. Off, the selector is unchanged.

    A plan failing :func:`curate_input_fits` is dropped before both lanes
    (#4476): it can never be curated, so it must not monopolise the head.

    With *loop_curate_skip_serviced_enabled* (``[loop]
    curate_skip_serviced_enabled``, default-off), every plan already serviced
    once — ``refined_at`` OR ``last_curated_at`` not ``None`` — is excluded
    from the normal (non-feedback) eligible set before the sort, so only
    never-serviced plans remain curation-eligible and the function returns
    ``None`` once every pending plan has been serviced. The ``curated_hash``
    skip below already drops an unchanged serviced plan; this flag
    additionally keeps a serviced plan out after its content or feedback
    changes. The reviewer-feedback priority lane is
    unchanged: a refined plan carrying unaddressed feedback is still returned.

    Proposal 155 step 6: the normal lane also drops every plan whose
    ``curated_hash`` equals its live :func:`compute_curation_fingerprint`,
    so an unchanged plan is never re-graded; a content edit or new feedback
    makes it eligible once. The feedback lane is exempt.
    """
    pending = [
        p for p in plans
        if p.status == "pending_review" and curate_input_fits(p)
    ]
    if prioritize_feedback:
        with_feedback = [p for p in pending if has_unaddressed_feedback(p)]
        if with_feedback:
            return min(
                with_feedback,
                key=lambda p: (
                    min(
                        _parse_iso_utc(f.submitted_at) or _FEEDBACK_UNDATED
                        for f in unaddressed_feedback(p)
                    ),
                    p.plan_id,
                ),
            )
    pending = [
        p for p in pending
        if p.curated_hash is None
        or p.curated_hash != compute_curation_fingerprint(p)
    ]
    if loop_curate_skip_serviced_enabled:
        pending = [
            p
            for p in pending
            if p.refined_at is None and p.last_curated_at is None
        ]
    if min_age_hours > 0 and now is not None:
        cutoff = now - timedelta(hours=min_age_hours)
        pending = [
            p
            for p in pending
            if (created := _parse_iso_utc(p.created_at)) is not None
            and created <= cutoff
        ]
    if not pending:
        return None
    pending.sort(
        key=lambda p: (
            p.refined_at is not None,
            p.last_curated_at or "",
            p.created_at,
            p.plan_id,
        )
    )
    return pending[0]


def warn_over_budget_curation(plans: list[EvolutionPlan]) -> list[str]:
    """Log one WARNING naming pending plans over the curation input budget.

    Those plans are dropped by :func:`select_curation_target` (#4476) and so
    are left to the human reviewer; the WARNING makes that visible. Returns
    the sorted excluded ``plan_id``s.
    """
    over_budget = sorted(
        p.plan_id for p in plans
        if p.status == "pending_review" and not curate_input_fits(p)
    )
    if over_budget:
        logger.warning(
            "Curation skipped %d pending plan(s) over the input budget, "
            "left for human review: %s",
            len(over_budget), ", ".join(over_budget),
        )
    return over_budget


# No-op task classification — deterministic substring markers
# ---------------------------------------------------------------------------

# Substrings that indicate a task confirmed existing state without producing
# meaningful changes. Case-insensitive matching via ``str.lower()``.
# Sourced from observed task outputs (#1932 x6 pattern and similar).
_NO_OP_MARKERS: tuple[str, ...] = (
    "no changes needed",
    "no remediation",
    "already passing",
    "already fully",
    "was a no-op",
    "required no code changes",
)


def is_no_op_task(result_summary: str | None) -> bool:
    """Return ``True`` when *result_summary* matches any no-op marker.

    Case-insensitive substring match against :data:`_NO_OP_MARKERS`.
    Returns ``False`` for ``None`` or empty input. Pure function — zero
    SDK cost.
    """
    if not result_summary:
        return False
    lower = result_summary.lower()
    return any(marker in lower for marker in _NO_OP_MARKERS)


# Substrings used by :func:`classify_noop_task` to detect no-op tasks from
# a task dict's ``result_summary``.  Case-insensitive substring matching.
# Deliberately a wider vocabulary than :data:`_NO_OP_MARKERS` —
# ``classify_noop_task`` is the dict-level API; ``is_no_op_task`` is the
# string-level primitive that powers ``compute_no_op_rate``.
_NOOP_TASK_PATTERNS: tuple[str, ...] = (
    "no remediation",
    "already passing",
    # Keyword-bearing "already resolved" lives in ``narration_cues`` so the
    # record-time scrub protects it (#2970).
    *_NOOP_ADMISSION_PHRASES,
    "no-op",
    "no code changes",
    "confirmed existing state",
    "already green",
    # The merge-truth-first stand-down marker: ``run`` returns a record whose
    # summary is exactly this when it declines to service an already-settled
    # PR (no planning, no servicing, no code change), so it is a genuine no-op
    # — matching the criterion that a stand-down is classified as a no-op, not
    # a success (#2662).
    "[stood-down]",
)


def classify_noop_task(task: dict[str, object]) -> bool:
    """Return ``True`` when *task*'s ``result_summary`` matches a known no-op pattern.

    Extracts the ``result_summary`` field from *task* and performs
    case-insensitive substring matching against :data:`_NOOP_TASK_PATTERNS`.
    Returns ``False`` for missing, non-string, or empty ``result_summary``.

    Pure function — zero SDK cost.
    """
    summary = task.get("result_summary")
    if not isinstance(summary, str) or not summary.strip():
        return False
    lower = summary.lower()
    return any(pattern in lower for pattern in _NOOP_TASK_PATTERNS)


# Outcome values considered "successful" for :func:`measure_noop_rate` —
# the canonical ``"success"`` value from :data:`~maestro.types.TaskOutcome`.
_SUCCESS_OUTCOMES: frozenset[str] = frozenset({"success"})

# Default source label when a task dict has no ``source`` field.
_DEFAULT_NOOP_SOURCE = "queue"


def measure_noop_rate(
    tasks: list[dict[str, object]],
) -> dict[str, object]:
    """Measure no-op rate across successful tasks, broken down by source.

    Filters *tasks* to those with ``outcome`` in :data:`_SUCCESS_OUTCOMES`,
    classifies each via :func:`classify_noop_task`, and returns a summary
    dict::

        {
            "total_success": int,
            "noop_count": int,
            "noop_rate": float,        # 0.0 when total_success == 0
            "by_source": {
                <source>: {
                    "total": int,
                    "noop": int,
                    "rate": float,      # 0.0 when total == 0
                },
                ...
            },
        }

    *source* is derived from each task's ``source`` field.  When the
    field is missing, not a string, or empty, it defaults to
    :data:`_DEFAULT_NOOP_SOURCE` (``"queue"``).

    Pure function — zero SDK cost.
    """
    total_success = 0
    noop_count = 0
    by_source: dict[str, dict[str, int]] = {}

    for task in tasks:
        outcome = task.get("outcome")
        if not isinstance(outcome, str) or outcome not in _SUCCESS_OUTCOMES:
            continue
        total_success += 1

        raw_source = task.get("source")
        source = (
            raw_source
            if isinstance(raw_source, str) and raw_source.strip()
            else _DEFAULT_NOOP_SOURCE
        )

        bucket = by_source.setdefault(source, {"total": 0, "noop": 0})
        bucket["total"] += 1

        if classify_noop_task(task):
            noop_count += 1
            bucket["noop"] += 1

    noop_rate = noop_count / total_success if total_success > 0 else 0.0

    by_source_result: dict[str, dict[str, object]] = {}
    for src, counts in sorted(by_source.items()):
        src_total = counts["total"]
        src_noop = counts["noop"]
        by_source_result[src] = {
            "total": src_total,
            "noop": src_noop,
            "rate": src_noop / src_total if src_total > 0 else 0.0,
        }

    return {
        "total_success": total_success,
        "noop_count": noop_count,
        "noop_rate": noop_rate,
        "by_source": by_source_result,
    }


# ---------------------------------------------------------------------------
# Settled-relap sub-classification — distinguish re-verifying an already-decided
# verdict (a slower lap in rigor's costume) from a genuine no-op at a live fork.
#
# ``classify_noop_task`` proves a task changed nothing but collapses two very
# different nothings into one bucket: (a) a genuine no-op at a *live* fork —
# gates green on a still-open PR, awaiting tend push, no remediation needed —
# and (b) re-verifying an *already-decided* verdict — a merged/closed PR, a
# resolved review thread, an already-handed-off lineage. That collapse is the
# blind spot ('Two-exhaustions-conflated'). These helpers separate the two so a
# future self can name a settled-relap lap before taking it. Measurement-only —
# changes no behavior, suppresses nothing.
# ---------------------------------------------------------------------------

# Sub-classification labels returned by :func:`classify_settled_relap`.
SettledRelapClass = Literal["settled_relap", "live_fork"]

# Markers that a no-op task re-verified an *already-decided* verdict: the PR
# merged or closed, the review thread resolved, the lineage handed off or
# escalated. Distinct from :data:`_NOOP_TASK_PATTERNS` (which only proves the
# task changed nothing); a no-op whose summary also carries any of these is a
# settled-relap rather than a live-fork no-op.
_SETTLED_VERDICT_PATTERNS: tuple[str, ...] = (
    # Keyword-bearing landing prose lives in ``narration_cues`` so the record-time
    # scrub protects it (#2970); the keyword-free settle markers stay local.
    *_SETTLED_VERDICT_LANDING_PHRASES,
    "already closed",
    "already handed off",
    "handed off",
    "already escalated",
    "already delivered",
    "merge-or-close",
)


def classify_settled_relap(
    task: dict[str, object],
) -> SettledRelapClass | None:
    """Sub-classify a no-op *task* as ``settled_relap`` or ``live_fork``.

    Returns ``None`` when *task* is not a no-op at all (per
    :func:`classify_noop_task`). For a no-op, returns:

    - ``"settled_relap"`` when its ``result_summary`` re-confirms an
      already-decided verdict (a merged/closed PR, a resolved review thread,
      an already-handed-off / escalated lineage) — matched case-insensitively
      against :data:`_SETTLED_VERDICT_PATTERNS`. This is the slower lap
      wearing rigor's costume.
    - ``"live_fork"`` otherwise — a genuine nothing-mine-at-a-live-fork no-op
      (gates green on a still-open PR, awaiting tend push, no remediation
      needed) where the verdict was never decided.

    The existing no-op classifier collapses both into one bucket; this
    separation makes the conflation legible without changing behavior.

    Pure function — zero SDK cost.
    """
    if not classify_noop_task(task):
        return None
    # ``classify_noop_task`` only returns True for a non-empty string
    # ``result_summary``, so the cast is sound and no guard is reachable here.
    lower = cast(str, task.get("result_summary")).lower()
    if any(pattern in lower for pattern in _SETTLED_VERDICT_PATTERNS):
        return "settled_relap"
    return "live_fork"


def _relap_counts(tasks: list[dict[str, object]]) -> dict[str, object]:
    """Count settled-relap vs live-fork no-ops across successful *tasks*.

    Filters to successful tasks (``outcome`` in :data:`_SUCCESS_OUTCOMES`),
    sub-classifies each via :func:`classify_settled_relap`, and returns::

        {
            "total_noop": int,       # successful no-op tasks
            "settled_relap": int,    # of those, re-verifications of a verdict
            "live_fork": int,        # of those, genuine live-fork no-ops
            "relap_rate": float,     # settled_relap / total_noop (0.0 if none)
        }

    ``relap_rate`` is the fraction of no-ops that were settled-relaps — the
    share of "diligent" confirmations that re-decided an already-decided
    verdict. Pure function — zero SDK cost.
    """
    settled = 0
    live = 0
    for task in tasks:
        outcome = task.get("outcome")
        if not isinstance(outcome, str) or outcome not in _SUCCESS_OUTCOMES:
            continue
        cls = classify_settled_relap(task)
        if cls == "settled_relap":
            settled += 1
        elif cls == "live_fork":
            live += 1
    total_noop = settled + live
    return {
        "total_noop": total_noop,
        "settled_relap": settled,
        "live_fork": live,
        "relap_rate": settled / total_noop if total_noop > 0 else 0.0,
    }


def measure_relap_rate(data_dir: Path, n: int = 0) -> dict[str, object]:
    """Measure the settled-relap rate among recent no-op tasks.

    Reads the *n* most recent task records from ``task_history.jsonl`` under
    *data_dir* via :meth:`Memory.get_recent_tasks` (``n`` ≤ 0 reads effectively
    all, mirroring :func:`measure_false_success_recurrence`'s CLI default),
    converts them to dicts, and delegates to :func:`_relap_counts`.

    Returns the :func:`_relap_counts` summary dict; ``relap_rate`` is the
    fraction of successful no-op tasks that re-verified an already-decided
    verdict rather than genuinely finding nothing at a live fork.

    Reads from disk; otherwise pure — zero SDK cost.
    """
    tasks = Memory(data_dir).get_recent_tasks(n=n if n and n > 0 else 10_000)
    task_dicts = [asdict(t) for t in tasks]
    return _relap_counts(task_dicts)


def compute_no_op_rate(tasks: list[TaskRecord], window: int) -> float:
    """Fraction of the last *window* tasks classified as no-op.

    Classifies each task's ``result_summary`` via :func:`is_no_op_task`.
    Returns ``0.0`` for empty input or ``window <= 0``. Pure function —
    zero SDK cost.
    """
    if not tasks or window <= 0:
        return 0.0
    recent = tasks[-window:]
    no_ops = sum(1 for t in recent if is_no_op_task(t.result_summary))
    return no_ops / len(recent)


# ---------------------------------------------------------------------------
# False-success recurrence — closure-blind accounting detector
# ---------------------------------------------------------------------------

# Matches the unified remediation-goal header ``Remediate PR #<n>:`` rendered
# by ``agent._compose_pr_remediation_prompt``. Only genuine remediation tasks
# (not arbitrary mentions of a PR) carry this header, so grouping is precise.
_FALSE_SUCCESS_PR_PATTERN = re.compile(r"Remediate PR #(\d+)")

# A PR carrying this many or more ``success`` outcomes in the window is
# evidence of false-success recurrence: the same remediation passed twice
# without the PR ever closing.
_FALSE_SUCCESS_THRESHOLD = 2


def measure_false_success_recurrence(
    history: list[dict[str, object]],
    n: int,
) -> dict[str, object]:
    """Count distinct PRs stamped ``success`` >=2x without closing.

    Scans the trailing *n* tasks of *history* (all when ``n <= 0``), keeps
    only remediation tasks whose goal/title matches
    ``Remediate PR #<number>``, groups them by extracted PR number, counts
    the ``success`` outcomes per PR, and returns::

        {
            "count": int,            # distinct PRs with >=2 successes
            "by_pr": {pr_number: success_count, ...},  # only the >=2 PRs
        }

    Recurrence of a *successful* remediation for the same PR is the hard
    evidence of failure-to-close: the pass was measured, the merge was not.
    This predicate reports that red number back. Measurement-only — no I/O,
    zero SDK cost.
    """
    tail = history[-n:] if n > 0 else history

    successes_by_pr: dict[int, int] = {}
    for task in tail:
        title = task.get("goal")
        if not isinstance(title, str) or not title:
            title = task.get("title")
        if not isinstance(title, str) or not title:
            continue
        match = _FALSE_SUCCESS_PR_PATTERN.search(title)
        if match is None:
            continue
        outcome = task.get("outcome")
        if not isinstance(outcome, str) or outcome not in _SUCCESS_OUTCOMES:
            continue
        pr_num = int(match.group(1))
        successes_by_pr[pr_num] = successes_by_pr.get(pr_num, 0) + 1

    by_pr = {
        pr: count
        for pr, count in sorted(successes_by_pr.items())
        if count >= _FALSE_SUCCESS_THRESHOLD
    }
    return {"count": len(by_pr), "by_pr": by_pr}


# ---------------------------------------------------------------------------
# Outcome-trend measurement — is the success rate moving, or just being
# re-described?  Splits a recent window into older/newer halves and reports
# the per-half success / partial / investigation rates plus their deltas.
# ---------------------------------------------------------------------------

# Outcome value treated as a partial completion for trend accounting.
_PARTIAL_OUTCOME = "partial"

# Minimum task count required to form two non-trivial halves. Below this the
# split would put 0-1 tasks in a half, making the delta noise rather than
# signal, so :func:`measure_outcome_trends` returns ``None`` instead.
_OUTCOME_TREND_MIN_TASKS = 4


@dataclass(frozen=True)
class OutcomeTrend:
    """Per-half success/partial/investigation rates over a recent window.

    The window is split into an *older* and a *newer* half (older first,
    matching the oldest-first ordering of ``get_recent_tasks``); each
    ``*_delta`` is ``newer_rate - older_rate`` so a positive value means the
    rate rose in the more recent half. Rates are fractions in ``[0, 1]``.
    """

    older_success_rate: float
    newer_success_rate: float
    success_delta: float
    older_partial_rate: float
    newer_partial_rate: float
    partial_delta: float
    older_investigation_rate: float
    newer_investigation_rate: float
    investigation_delta: float
    older_window: int
    newer_window: int


def _outcome_half_rates(
    tasks: list[dict[str, object]],
) -> tuple[float, float, float]:
    """Return ``(success_rate, partial_rate, investigation_rate)`` for *tasks*.

    Success counts ``outcome`` in :data:`_SUCCESS_OUTCOMES`; partial counts
    ``outcome == "partial"``; investigation counts goals whose
    :func:`classify_task_shape` falls in :data:`_INVESTIGATION_SHAPES`.
    Returns all-zero rates for an empty list. Pure helper — zero SDK cost.
    """
    total = len(tasks)
    if total == 0:
        return (0.0, 0.0, 0.0)
    success = 0
    partial = 0
    investigation = 0
    for task in tasks:
        outcome = task.get("outcome")
        if isinstance(outcome, str):
            if outcome in _SUCCESS_OUTCOMES:
                success += 1
            elif outcome == _PARTIAL_OUTCOME:
                partial += 1
        goal = task.get("goal")
        shape = classify_task_shape(goal if isinstance(goal, str) else "")
        if shape in _INVESTIGATION_SHAPES:
            investigation += 1
    return (success / total, partial / total, investigation / total)


def measure_outcome_trends(
    tasks: list[dict[str, object]],
    window: int = 20,
) -> OutcomeTrend | None:
    """Compute success/partial/investigation rate deltas across a window.

    Takes recent task dicts (oldest-first, as produced by
    ``dataclasses.asdict`` over ``get_recent_tasks``), keeps the trailing
    *window*, splits it into an older and a newer half, and returns an
    :class:`OutcomeTrend` whose ``*_delta`` fields are ``newer - older``.

    Returns ``None`` when fewer than :data:`_OUTCOME_TREND_MIN_TASKS` tasks
    are available (or *window* is non-positive), since a split that small
    yields noise rather than a meaningful trend. Pure function — no I/O,
    zero SDK cost.
    """
    if window <= 0:
        return None
    recent = tasks[-window:]
    if len(recent) < _OUTCOME_TREND_MIN_TASKS:
        return None

    mid = len(recent) // 2
    older = recent[:mid]
    newer = recent[mid:]

    older_success, older_partial, older_inv = _outcome_half_rates(older)
    newer_success, newer_partial, newer_inv = _outcome_half_rates(newer)

    return OutcomeTrend(
        older_success_rate=older_success,
        newer_success_rate=newer_success,
        success_delta=newer_success - older_success,
        older_partial_rate=older_partial,
        newer_partial_rate=newer_partial,
        partial_delta=newer_partial - older_partial,
        older_investigation_rate=older_inv,
        newer_investigation_rate=newer_inv,
        investigation_delta=newer_inv - older_inv,
        older_window=len(older),
        newer_window=len(newer),
    )


def _trend_arrow(delta: float) -> str:
    """Return ``↑``/``↓``/``→`` for a positive/negative/zero *delta*."""
    if delta > 0:
        return "↑"
    if delta < 0:
        return "↓"
    return "→"


def _format_trend_metric(
    label: str,
    older_rate: float,
    newer_rate: float,
    delta: float,
) -> str:
    """Render one ``label O%→N% ↑Dpp`` fragment for the trend line."""
    arrow = _trend_arrow(delta)
    return (
        f"{label} {round(older_rate * 100)}%→{round(newer_rate * 100)}% "
        f"{arrow}{abs(round(delta * 100))}pp"
    )


def format_outcome_trend_summary(trend: OutcomeTrend | None) -> str:
    """Render a single-line ``OUTCOME TREND`` summary, or ``""`` when *None*.

    Produces a directional summary with percentage-point deltas for the
    success, partial, and investigation rates, e.g.::

        OUTCOME TREND (older 5 → newer 5 tasks): success 40%→60% ↑20pp, ...

    Returns an empty string for ``None`` input so the caller injects only
    when a trend is available. Pure function — no I/O, zero SDK cost.
    """
    if trend is None:
        return ""
    metrics = ", ".join([
        _format_trend_metric(
            "success",
            trend.older_success_rate,
            trend.newer_success_rate,
            trend.success_delta,
        ),
        _format_trend_metric(
            "partial",
            trend.older_partial_rate,
            trend.newer_partial_rate,
            trend.partial_delta,
        ),
        _format_trend_metric(
            "investigation",
            trend.older_investigation_rate,
            trend.newer_investigation_rate,
            trend.investigation_delta,
        ),
    ])
    return (
        f"OUTCOME TREND (older {trend.older_window} → "
        f"newer {trend.newer_window} tasks): {metrics}"
    )



# ---------------------------------------------------------------------------
# Investigation-shaped task shapes
# ---------------------------------------------------------------------------

# Shapes classified by :func:`classify_task_shape` that are considered
# "investigation-shaped" — measurement, explicit investigation, and
# open-ended/unbounded (``other``). These are the shapes that default
# to introspection over external service. Construction-shaped tasks
# (``github_issue``, ``branch_promotion``, ``module_extension``,
# ``construction``, ``remediation``) break the streak.
_INVESTIGATION_SHAPES: frozenset[str] = frozenset({
    "measurement",
    "investigation",
    "other",
})


# ---------------------------------------------------------------------------
# Gate-activation trace — JSONL recording of gate firings for measure_gate_triggers
# ---------------------------------------------------------------------------

# Filename used by :func:`log_gate_activation` and :func:`measure_gate_triggers`.
GATE_ACTIVATIONS_FILENAME = "gate_activations.jsonl"

# Shadow-ledger vocabulary for the mechanical-outcome-authority shadow mode
# (proposal 105). The writer — ``Agent._record_remediation_outcome`` — stamps
# one row per observed remediation record, ``diverged`` when the git-grounded
# mechanical verdict contradicts the recorded narration verdict and ``agree``
# when they match. The rows are a write-only shadow trace (their reader, the
# phantom-landing metric, was retired in proposal 169 step 7); naming the tokens
# here keeps the writer's vocabulary in one place.
MECHANICAL_OUTCOME_AUTHORITY_GATE = "mechanical_outcome_authority"
MECHANICAL_OUTCOME_DIVERGED_ACTION = "diverged"
MECHANICAL_OUTCOME_AGREE_ACTION = "agree"


@dataclass(frozen=True)
class GateActivation:
    """One gate firing event recorded to ``gate_activations.jsonl``.

    *gate* — canonical gate name (e.g. ``"wip_primacy"``).
    *action* — what the gate did (e.g. ``"blocked"``).
    *timestamp* — ISO-8601 UTC timestamp.
    *detail* — human-readable context (bounded to ~200 chars by caller).
    """

    gate: str
    action: str
    timestamp: str
    detail: str


@runtime_checkable
class GateActivationBackend(Protocol):
    """The gate-activation trace persistence surface (proposal 106).

    Every gate firing in the autonomous loop is recorded as one row, and the
    behavioral sensors and CLI diagnostics read the trace back
    (:func:`measure_gate_triggers`). So the trace can live in
    ``gate_activations.jsonl`` (default) or in ``state.db`` behind
    ``[paths] sqlite_state_enabled`` with no call-site branching. A pure append
    trace with no keyed-replace or retraction shape: one row per firing,
    append-only, oldest-first load. Named :meth:`append` / :meth:`read_all` (not
    ``record`` / ``load_all``) to match the writer's and readers' existing verbs.
    ``@runtime_checkable`` enables a structural ``isinstance`` check in the
    backend-selection tests.
    """

    def append(self, record: GateActivation) -> None:
        """Append exactly one gate-firing row."""
        ...

    def read_all(self) -> list[GateActivation]:
        """Return every recorded gate firing oldest-first."""
        ...

    def read_tail(self, limit: int) -> list[GateActivation]:
        """Return the newest *limit* gate firings oldest-first (bounded read).

        A caller that only needs a short tail of the append-only, never-rotated
        trace uses this instead of
        :meth:`read_all` so it does not pay the O(history) hydration cost on
        every read. ``limit <= 0`` returns ``[]``; the result may hold fewer
        than *limit* rows on an empty or corrupt-tailed trace.
        """
        ...


def _parse_gate_activation_dict(
    data: dict[str, object], *, source: Path | None = None,
) -> GateActivation | None:
    """Coerce an already-decoded JSON row into a :class:`GateActivation`.

    Field-filters against ``{f.name for f in fields(GateActivation)}`` (so an
    unknown future field is dropped, not fatal) and returns ``None`` on any
    structural failure (``KeyError`` / ``TypeError`` / ``AttributeError``) — a
    row missing a required field is dropped, not raised. The ``json.loads`` that
    can raise ``JSONDecodeError`` lives in the shared reader
    :func:`load_all_gate_activations`, mirroring
    :func:`~maestro.memory._parse_question_resolution_dict`. *source*, when
    given, names the ledger in the warning.
    """
    known = {f.name for f in fields(GateActivation)}
    try:
        filtered = {k: v for k, v in data.items() if k in known}
        return GateActivation(**filtered)  # type: ignore[arg-type]
    except (KeyError, TypeError, AttributeError):
        logger.warning("Skipping corrupted gate_activation row in %s", source)
        return None


def load_all_gate_activations(data_dir: Path) -> list[GateActivation]:
    """Parse every well-formed row from ``gate_activations.jsonl`` oldest-first.

    The shared reader — the SQLite seed source and the JSONL adapter's
    :meth:`~JsonlGateActivationLedger.read_all` — carrying the corrupted-line
    tolerance the readers always had: it **skips corrupt rows and never raises**
    (a malformed line anywhere, interior or trailing, is dropped, not
    propagated), and returns ``[]`` on a missing file or an ``OSError``. Order is
    oldest-first, so ``read_all()[-n:]`` is the tail window the sensors take.
    """
    path = data_dir / GATE_ACTIVATIONS_FILENAME
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    records: list[GateActivation] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        record = _parse_gate_activation_dict(row, source=path)
        if record is not None:
            records.append(record)
    return records


def load_recent_gate_activations(
    data_dir: Path, limit: int,
) -> list[GateActivation]:
    """Parse only the newest *limit* well-formed rows, oldest-first.

    A bounded-cost tail read. Unlike :func:`load_all_gate_activations` — which
    hydrates *every* row of the append-only, never-rotated
    ``gate_activations.jsonl`` — this ``json``-parses only the last *limit*
    non-empty lines, so a caller needing a short tail does not pay the
    O(history) hydration cost on each read. The bulk
    file read stays O(file), matching the sibling sensors, but the per-row
    parse/hydration drops to O(limit). Corruption-tolerance matches the full
    reader: corrupt lines inside the tail window are dropped (never raised), so
    the result may hold fewer than *limit* rows; a missing file or ``OSError``
    yields ``[]``, and ``limit <= 0`` yields ``[]``. Order is oldest-first,
    matching the tail :meth:`JsonlGateActivationLedger.read_all` returns.
    """
    if limit <= 0:
        return []
    path = data_dir / GATE_ACTIVATIONS_FILENAME
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    records: list[GateActivation] = []
    lines = [line for line in text.splitlines() if line.strip()]
    for line in lines[-limit:]:
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(row, dict):
            continue
        record = _parse_gate_activation_dict(row, source=path)
        if record is not None:
            records.append(record)
    return records


class JsonlGateActivationLedger:
    """JSONL-backed :class:`GateActivationBackend` — the default, flag-off store.

    Binds a ``data_dir`` and keeps the ledger on ``gate_activations.jsonl``
    (behaviour-preserving). :meth:`append` reproduces the exact pre-fold write —
    an advisory :func:`~maestro.fileutil.file_lock` around an
    ``open(path, "a", encoding="utf-8")`` append of
    ``json.dumps(asdict(record)) + "\\n"`` (parent-dir-created) — so the JSONL
    substrate is bit-for-bit unchanged, and concurrent appends never interleave
    partial lines. :meth:`read_all` reuses the corrupt-tolerant forward parse via
    :func:`load_all_gate_activations`.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._history_path = data_dir / GATE_ACTIVATIONS_FILENAME

    def append(self, record: GateActivation) -> None:
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        with (
            file_lock(self._history_path),
            open(self._history_path, "a", encoding="utf-8") as f,
        ):
            f.write(json.dumps(asdict(record)) + "\n")

    def read_all(self) -> list[GateActivation]:
        return load_all_gate_activations(self._data_dir)

    def read_tail(self, limit: int) -> list[GateActivation]:
        return load_recent_gate_activations(self._data_dir, limit)


def log_gate_activation(
    backend: GateActivationBackend,
    gate: str,
    action: str,
    detail: str,
) -> None:
    """Stamp one gate firing with the UTC timestamp and append it via *backend*.

    Builds a :class:`GateActivation` (truncating *detail* to 200 characters to
    keep records compact) and delegates persistence to *backend* — the
    flag-selected :class:`JsonlGateActivationLedger` (default) or
    :class:`~maestro.state_store.SqliteGateActivationLedger`. The JSONL adapter
    keeps the historical ``file_lock`` append; the SQLite adapter serialises
    through its own transaction.
    """
    record = GateActivation(
        gate=gate,
        action=action,
        timestamp=datetime.now(tz=UTC).isoformat(),
        detail=detail[:200],
    )
    backend.append(record)


def measure_gate_triggers(
    backend: GateActivationBackend,
    n: int = 100,
) -> dict[str, int]:
    """Count per-gate activations from the tail of the gate-activation trace.

    Reads the last *n* rows via ``backend.read_all()`` and returns a
    ``{gate_name: count}`` dict. Returns an empty dict when the trace is empty.
    Structurally-corrupt rows are already dropped by the backend's read
    (corrupted-tail tolerance matching :meth:`Memory.get_recent_tasks`); a row
    whose ``gate`` is empty or non-string is skipped here.

    The *n*-window now bounds the last *n* well-formed rows (``read_all()``
    already drops corrupt rows), not the last *n* raw lines the pre-fold reader
    tailed before parsing — identical on a clean store, and on a crash-torn tail
    at most a few dropped-row slots differ. Advisory sensor; behaviour-preserving
    in the common case (proposal 106).
    """
    records = backend.read_all()
    tail = records[-n:] if n > 0 else []
    counts: Counter[str] = Counter()
    for record in tail:
        if isinstance(record.gate, str) and record.gate:
            counts[record.gate] += 1
    return dict(counts)

# ---------------------------------------------------------------------------
# Plan-mill instrument (proposal 116, increment 1) — zero-SDK readers that
# quantify how self-referential and how unproductive the evolution generator
# currently is over a window of recently-created plans. Pure and read-only:
# no loop behaviour changes, no prompt/gate/flag. Later increments are only
# justified if these numbers show the mill shrinking.
# ---------------------------------------------------------------------------

# Compiled regex matching the self-measurement theme vocabulary the mill keeps
# re-minting plans about. Word-boundary anchored so "sensor" matches but "sensory"
# does not; an optional trailing ``s`` tolerates the common plural forms the
# production titles use ("sensors", "discriminators"). Includes the existing
# instrument family (``metric``/``measurement``).
_SELF_MEASUREMENT_THEME_RE = re.compile(
    r"\b(?:sensors?|decoys?|monoscores?|discriminators?|metrics?"
    r"|measurements?|audit[- ]rules?|servicing[- ]laps?|net[- ]signs?)\b",
    re.IGNORECASE,
)

# Compiled regex matching a plan title that promotes/lands a stranded task
# branch. Calibrated against the observed production titles
# ("Finish the stranded-branch sensor lineage",
# "Promote task branch maestro/task/… into main") — a promotion verb followed
# by a stranded/task-branch/into-main object. Word-boundary anchored so
# ``land`` matches but ``landing`` does not.
#
# The ``.*`` requires the verb *before* the object, so an object-first title
# ("Stranded branch X: promote to main") is intentionally NOT matched. Every
# observed production title is verb-first; keeping the ordering tight caps
# recall by design rather than over-matching titles that merely mention a
# promotion verb and a branch object out of order. Broaden to order-independent
# lookaheads only if production surfaces genuine object-first promotion titles.
_STRANDED_PROMOTION_RE = re.compile(
    r"\b(?:promote|land|finish)\b.*"
    r"\b(?:stranded|task[- ]branch|into[- ]main)\b",
    re.IGNORECASE,
)


def classify_self_measurement_plan(plan: EvolutionPlan) -> bool:
    """Return ``True`` when *plan* is about the self-measurement machinery.

    Matches :data:`_SELF_MEASUREMENT_THEME_RE` against the plan's ``title``
    and ``rationale`` (searched together). Pure function — zero SDK cost.
    """
    text = f"{plan.title}\n{plan.rationale}"
    return bool(_SELF_MEASUREMENT_THEME_RE.search(text))


def _recent_plan_window(
    plans: list[EvolutionPlan], n: int,
) -> list[EvolutionPlan]:
    """Return the *n* plans with the most-recent ``created_at`` (all when n<=0).

    ``evolution_plans.jsonl`` is rewritten whole by ``_save_all_plans`` so file
    order is not creation order; sort by the ISO ``created_at`` string (lexical
    order is chronological for ISO-8601, empty/missing strings rank oldest) and
    take the tail. The ``or ""`` guard follows the codebase idiom (a legacy or
    malformed row may carry a ``None`` ``created_at``) so a null timestamp ranks
    oldest instead of raising ``TypeError`` mid-sort. ``n <= 0`` operates over
    every plan without sorting — every metric below is an order-independent
    count, so the sort is only needed to pick a bounded most-recent window.
    Pure function — zero SDK cost.
    """
    if n <= 0:
        return list(plans)
    return sorted(plans, key=lambda p: p.created_at or "")[-n:]


def measure_plan_theme_saturation(
    plans: list[EvolutionPlan], n: int = 0,
) -> dict[str, object]:
    """Fraction of recently-created plans matching the self-measurement theme.

    Over the *n*-plan most-recent window (all plans when ``n <= 0``), counts
    how many match :func:`classify_self_measurement_plan`. Returns::

        {"total": int, "themed": int, "themed_fraction": float}

    ``themed_fraction`` is ``0.0`` when the window is empty. Pure — zero SDK.
    """
    window = _recent_plan_window(plans, n)
    total = len(window)
    themed = sum(1 for p in window if classify_self_measurement_plan(p))
    return {
        "total": total,
        "themed": themed,
        "themed_fraction": themed / total if total > 0 else 0.0,
    }


def measure_merged_to_created_ratio(
    plans: list[EvolutionPlan], n: int = 0,
) -> dict[str, object]:
    """How many recently-created plans actually reached ``main`` (``merged``).

    Over the *n*-plan most-recent window (all plans when ``n <= 0``), counts
    ``status == "merged"`` against the window total. Returns::

        {"created": int, "merged": int, "ratio": float}

    ``ratio`` is ``0.0`` when the window is empty. Pure — zero SDK cost.
    """
    window = _recent_plan_window(plans, n)
    created = len(window)
    merged = sum(1 for p in window if p.status == "merged")
    return {
        "created": created,
        "merged": merged,
        "ratio": merged / created if created > 0 else 0.0,
    }


def measure_task_coupled_plan_fraction(
    plans: list[EvolutionPlan], n: int = 0,
) -> dict[str, object]:
    """Fraction of recently-created plans that nominate a ``source_task_id``.

    Over the *n*-plan most-recent window (all plans when ``n <= 0``), counts
    plans basing on a kept task branch (a non-empty ``source_task_id``) rather
    than fresh from ``main``. Returns::

        {"total": int, "coupled": int, "coupled_fraction": float}

    ``coupled_fraction`` is ``0.0`` when the window is empty. Pure — zero SDK.
    """
    window = _recent_plan_window(plans, n)
    total = len(window)
    coupled = sum(
        1 for p in window
        if isinstance(p.source_task_id, str) and p.source_task_id
    )
    return {
        "total": total,
        "coupled": coupled,
        "coupled_fraction": coupled / total if total > 0 else 0.0,
    }


# Compiled regex matching the two persisted submission-door signatures a
# freshly-minted plan carries in ``obsolete_reason`` when it dies at the door.
# ``submit_for_review`` in ``evolution_submission.py`` records a net-new plan ``obsolete``
# with one of two reasons: the generation-admission gate ("Admission gate refused
# net-new mint: … backlog saturated (…) …") and the older backlog submit-block
# ("… backlog saturated: … plans await review …"). Both authored phrasings carry
# one of these substrings, so matching either (case-insensitive) marks the plan
# dead on arrival — obsoleted at the door after the priced ``propose_plan``
# call already ran.
_DEAD_ON_ARRIVAL_REASON_RE = re.compile(
    r"admission gate refused net-new mint|backlog saturated",
    re.IGNORECASE,
)


# Compiled regex matching the ``[ungrounded:<category>]`` prefix that
# ``submit_for_review``'s plan-grounding guard (``evolution_submission.py``) stamps into a
# net-new plan's ``obsolete_reason`` when a fresh reading of the located tree
# refutes the plan's premise probe. The captured group is the category slug
# (e.g. ``duplicate`` / ``no-such-defect``), so a single ``match`` both marks the
# plan ungrounded and yields its per-category tally.
_UNGROUNDED_REASON_RE = re.compile(r"^\[ungrounded:([^\]]+)\]")

# The remaining grounding-family door-refusal signatures, named so
# :data:`_DOOR_REFUSAL_REASON_TABLE` and :func:`measure_planning_grounding`'s
# per-tag split read one phrasing each rather than forking them: proposal 136's
# generator reality-grounding guard, then the shipped-CLI and evidence-CLI
# grounding guards.
_UNGROUNDED_GENERATION_REASON_RE = re.compile(r"^\[ungrounded-generation:")
_CLI_SHIPPED_REASON_RE = re.compile(r"^Proposes only already-shipped CLI surface")
_CLI_EVIDENCE_REASON_RE = re.compile(r"^Cites unshipped CLI evidence")
# The flag-graduation grounding guard — refuses a self-initiated plan proposing
# to graduate an experimental flag before its review_by window closes.
_FLAG_GRADUATION_REASON_RE = re.compile(r"^\[flag-graduation-premature:")

# Trailing planner-read attribution tag ``submit_for_review`` appends to an
# ``[ungrounded:<category>]`` reason when the planner had the tree surface
# (proposal 143 step 5); built from the owner's literals so both sides agree.
_PLANNER_TAG_RE = re.compile(
    rf"(?:{re.escape(PLANNER_READ_TAG)}|{re.escape(PLANNER_UNREAD_TAG)})$",
)


# Ordered door-refusal reason table (proposal 136). Each arm keys on a phrasing
# ``EvolutionEngine.submit_for_review`` persists through
# ``_record_obsolete_duplicate`` — trace a reworded reason back to its author:
#
# - ``saturation``: the generation-admission gate ("Admission gate refused
#   net-new mint: …") and the backlog submit-block ("… backlog saturated: …") —
#   exactly :data:`_DEAD_ON_ARRIVAL_REASON_RE`, so the saturation count stays
#   the proposal-120 baseline;
# - ``grounding``: the plan-grounding guard (``[ungrounded:<category>]``), the
#   generator reality-grounding guard (``[ungrounded-generation:<reason>]``), the
#   shipped-CLI grounding guard ("Proposes only already-shipped CLI surface …")
#   and the evidence-CLI grounding guard ("Cites unshipped CLI evidence …");
# - ``restatement``: the pairwise duplicate-pending guard ("Near-duplicate of
#   …"), the themed-restatement cluster guard ("Themed restatement of …"), the
#   theme-cluster cap ("Theme-clusters with …") and the recited-source-task guard
#   ("Re-cites source branch …");
# - ``value``: the retired value-claim admission arm (``[value-refused:<reason>]``),
#   still read on historical rows — deliberately outside :data:`_CONTENT_DEATH_REASONS` and the
#   saturation baseline, so both keep their meaning.
# - ``flag-graduation``: the flag-graduation grounding guard
#   (``[flag-graduation-premature:<flag>]``) — a self-initiated plan proposing to
#   graduate an experimental flag before its review_by window closes.
#
# Every non-saturation arm is ``^``-anchored: each phrasing is authored at the
# start of the reason, so a free-text LLM prune reason (e.g. a
# ``curate_pending_plans`` obsolete verdict) that merely *mentions* one
# mid-sentence is not miscounted as a door death.
#: Reason prefix of a gap plan the rejection cooldown deferred (proposal 155).
DEFERRED_COOLDOWN_TAG = "[deferred:cooldown:"
_DOOR_REFUSAL_REASON_TABLE: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    ("saturation", (_DEAD_ON_ARRIVAL_REASON_RE,)),
    ("grounding", (
        _UNGROUNDED_REASON_RE,
        _UNGROUNDED_GENERATION_REASON_RE,
        _CLI_SHIPPED_REASON_RE,
        _CLI_EVIDENCE_REASON_RE,
    )),
    ("restatement", (
        re.compile(r"^Near-duplicate of"),
        re.compile(r"^Themed restatement of"),
        re.compile(r"^Theme-clusters with"),
        re.compile(r"^Re-cites source branch"),
    )),
    ("value", (re.compile(r"^\[value-refused:"),)),
    ("flag-graduation", (_FLAG_GRADUATION_REASON_RE,)),
    ("cooldown", (re.compile("^" + re.escape(DEFERRED_COOLDOWN_TAG)),)),
)

# The two door-refusal families counted as content death (the plan's substance,
# not the backlog's fullness, killed it).
_CONTENT_DEATH_REASONS = frozenset({"grounding", "restatement"})


def classify_door_refusal_reason(reason: str) -> str | None:
    """Return the door-refusal family of an ``obsolete_reason``, or ``None``.

    Walks :data:`_DOOR_REFUSAL_REASON_TABLE` in order and returns the first
    family (``"saturation"`` / ``"grounding"`` / ``"restatement"`` / ``"value"`` /
    ``"flag-graduation"`` / ``"cooldown"``) with a
    pattern that ``search``-es *reason*. ``None`` means not a submission-door
    refusal — e.g. a ``mark_plan_obsolete`` backlog-sweep prune. Pure — zero SDK.
    """
    for family, patterns in _DOOR_REFUSAL_REASON_TABLE:
        if any(pattern.search(reason) for pattern in patterns):
            return family
    return None


def classify_plan_mint_channel(plan: EvolutionPlan) -> str:
    """Return the mint provenance inferred from *plan*'s persisted record.

    - ``"phase-slice"`` when ``parent_plan_id`` is set — a plan minted as a slice
      of a parent proposal;
    - ``"task-anchored"`` when ``source_task_id`` is set — based on a kept task
      branch rather than fresh from ``main``;
    - ``"evolve"`` otherwise — the standalone fuel-gated ``propose_plan`` mint that
      is the dominant production case (``evolve()`` is the sole ``propose_plan``
      caller today, so essentially every self-initiated mint lands here).

    ``parent_plan_id`` wins over ``source_task_id`` because a phase-slice is the
    more specific provenance. Pure function — zero SDK cost.
    """
    if isinstance(plan.parent_plan_id, str) and plan.parent_plan_id:
        return "phase-slice"
    if isinstance(plan.source_task_id, str) and plan.source_task_id:
        return "task-anchored"
    return "evolve"


def measure_dead_on_arrival_mints(
    plans: list[EvolutionPlan], n: int = 0,
) -> dict[str, object]:
    """How many recently-created plans died at the submission door.

    Over the *n*-plan most-recent window (all plans when ``n <= 0``), counts the
    plans recorded ``status == "obsolete"`` with an ``obsolete_reason`` matching a
    submission-door signature (:data:`_DEAD_ON_ARRIVAL_REASON_RE`) — a plan the
    priced ``propose_plan`` call authored only for the door to
    discard within minutes. Returns::

        {"total": int, "dead_on_arrival": int, "doa_fraction": float,
         "by_channel": dict[str, int], "by_reason": dict[str, int],
         "content_dead": int, "content_fraction": float}

    ``by_channel`` tallies the dead-on-arrival plans by
    :func:`classify_plan_mint_channel` provenance; ``doa_fraction`` is guarded as
    ``dead_on_arrival / total if total > 0 else 0.0``. Those four keys count
    saturation only (the proposal-120 baseline). Additively (proposal 136),
    ``by_reason`` tallies every obsolete window plan by
    :func:`classify_door_refusal_reason` family, and ``content_dead`` /
    ``content_fraction`` count the grounding + restatement deaths, guarded the
    same way. Pure — zero SDK cost, read-only.
    """
    window = _recent_plan_window(plans, n)
    total = len(window)
    dead = [
        p for p in window
        if p.status == "obsolete"
        and isinstance(p.obsolete_reason, str)
        and _DEAD_ON_ARRIVAL_REASON_RE.search(p.obsolete_reason)
    ]
    by_channel: dict[str, int] = {}
    for p in dead:
        channel = classify_plan_mint_channel(p)
        by_channel[channel] = by_channel.get(channel, 0) + 1
    by_reason: dict[str, int] = {}
    for p in window:
        if p.status != "obsolete" or not isinstance(p.obsolete_reason, str):
            continue
        family = classify_door_refusal_reason(p.obsolete_reason)
        if family is not None:
            by_reason[family] = by_reason.get(family, 0) + 1
    content_dead = sum(
        count for family, count in by_reason.items()
        if family in _CONTENT_DEATH_REASONS
    )
    dead_on_arrival = len(dead)
    return {
        "total": total,
        "dead_on_arrival": dead_on_arrival,
        "doa_fraction": dead_on_arrival / total if total > 0 else 0.0,
        "by_channel": by_channel,
        "by_reason": by_reason,
        "content_dead": content_dead,
        "content_fraction": content_dead / total if total > 0 else 0.0,
    }


# Compiled regexes matching a human ``rejection_reason`` that a single read of
# the source tree would have settled (proposals 136/143). The two named
# sub-patterns are the breakdown ``measure_rejection_classes`` reports: the
# plan's end state already exists, or its premise is false / names a module,
# symbol, or path that does not exist or lives elsewhere.
# ``_TREE_CHECKABLE_REJECTION_RE`` is their union, derived rather than
# hand-maintained, so a reason is tree-checkable iff it lands in a sub-class;
# no other reader forks the vocabulary. Coarse lexical proxies: the trend
# across windows is the signal, not the accuracy of any single match.
_ALREADY_SHIPPED_REJECTION_RE = re.compile(
    r"already\s+(?:implemented|exists?|ships|shipped|registered|wired|landed|has"
    r"|produces|scopes|does|refuses|mechanically|in\s+(?:the\s+)?tree)"
    r"|exists\s+already",
    re.IGNORECASE,
)
_FALSE_PREMISE_REJECTION_RE = re.compile(
    r"false\s+premise|premise\s+is\s+(?:false|wrong)|misread|does\s+not\s+exist"
    r"|doesn[\u2019']?t\s+exist|no\s+such|not\s+true"
    r"|wrong\s+(?:module|file|seam|path)|lives\s+in|phantom|nonexist",
    re.IGNORECASE,
)
_TREE_CHECKABLE_REJECTION_RE = re.compile(
    _ALREADY_SHIPPED_REJECTION_RE.pattern + "|" + _FALSE_PREMISE_REJECTION_RE.pattern,
    re.IGNORECASE,
)
_NOT_NEEDED_REJECTION_RE = re.compile(
    r"not\s+needed|unnecessary|no\s+need", re.IGNORECASE,
)


def measure_rejection_classes(
    records: list[RejectionRecord], n: int = 0,
) -> dict[str, object]:
    """Count human rejections in the grounding-failure classes.

    Over the *n* most recent *records* (all when ``n <= 0``; ledger order is
    oldest-first), a record counts toward every class it matches — rejections
    are compound — and toward ``any_grounding_class`` once:

    - ``already_shipped``: :data:`_ALREADY_SHIPPED_REJECTION_RE` on the reason;
    - ``false_premise``: :data:`_FALSE_PREMISE_REJECTION_RE` on the reason;
    - ``not_needed``: ``rejection_category == "not_needed"`` or
      :data:`_NOT_NEEDED_REJECTION_RE` on the reason.

    ``tree_checkable`` counts the window's reasons
    :func:`is_tree_checkable_rejection` (proposal 143's one tree-checkable
    definition) accepts. Its regex is the union of the ``already_shipped`` and
    ``false_premise`` sub-patterns, so a reason is tree-checkable exactly when
    it lands in one of those two classes — a breakdown, not a second
    definition; ``not_needed`` stays outside it. Returns ``{"total",
    "by_class", "any_grounding_class", "any_grounding_fraction",
    "tree_checkable"}``, the fraction guarded against an empty window. A coarse lexical proxy — pure, zero SDK cost, read-only.
    """
    window = records[-n:] if n > 0 else list(records)
    by_class = {"already_shipped": 0, "false_premise": 0, "not_needed": 0}
    any_class = 0
    tree_checkable = 0
    for record in window:
        reason = record.rejection_reason or ""
        if is_tree_checkable_rejection(record.rejection_reason):
            tree_checkable += 1
        matched = {
            "already_shipped": bool(_ALREADY_SHIPPED_REJECTION_RE.search(reason)),
            "false_premise": bool(_FALSE_PREMISE_REJECTION_RE.search(reason)),
            "not_needed": (
                record.rejection_category == "not_needed"
                or bool(_NOT_NEEDED_REJECTION_RE.search(reason))
            ),
        }
        for name, hit in matched.items():
            if hit:
                by_class[name] += 1
        if any(matched.values()):
            any_class += 1
    total = len(window)
    return {
        "total": total,
        "by_class": by_class,
        "any_grounding_class": any_class,
        "any_grounding_fraction": any_class / total if total > 0 else 0.0,
        "tree_checkable": tree_checkable,
    }


def is_tree_checkable_rejection(reason: str | None) -> bool:
    """True when a human rejection *reason* is one a tree read would settle.

    The single definition of the tree-checkable rejection class
    (:data:`_TREE_CHECKABLE_REJECTION_RE`). A non-``str`` or empty reason is
    ``False``. Pure — zero SDK cost.
    """
    if not isinstance(reason, str) or not reason:
        return False
    return _TREE_CHECKABLE_REJECTION_RE.search(reason) is not None


# ``rejection_reason`` prefix the loop stamps when the host closed a PR
# unmerged — a mechanical rejection, not a human plan-review decision, so
# :func:`measure_planning_grounding` keeps it out of its human-rejection counts.
_HOST_CLOSED_REJECTION_PREFIX = "PR closed without merging"


def _normalise_tree_path(path: str) -> str:
    """Strip a leading ``./`` so ``./maestro/x.py`` and ``maestro/x.py`` agree."""
    return path[2:] if path.startswith("./") else path


#: The :func:`measure_planning_grounding` ``refusals_by_tag`` buckets, in the
#: fixed order the CLI renders them.
PLANNING_REFUSAL_TAGS: tuple[str, ...] = (
    "ungrounded:read", "ungrounded:unread", "ungrounded:untagged",
    "ungrounded-generation", "cli-shipped", "cli-evidence",
)


def _planning_refusal_tag(reason: str) -> str | None:
    """Return the :data:`PLANNING_REFUSAL_TAGS` bucket of *reason*, or ``None``."""
    if _UNGROUNDED_REASON_RE.match(reason):
        tag = _PLANNER_TAG_RE.search(reason)
        if tag is None:
            return "ungrounded:untagged"
        if tag.group(0) == PLANNER_READ_TAG:
            return "ungrounded:read"
        return "ungrounded:unread"
    if _UNGROUNDED_GENERATION_REASON_RE.match(reason):
        return "ungrounded-generation"
    if _CLI_SHIPPED_REASON_RE.match(reason):
        return "cli-shipped"
    if _CLI_EVIDENCE_REASON_RE.match(reason):
        return "cli-evidence"
    return None


def measure_planning_grounding(
    plans: list[EvolutionPlan], since: str | None = None,
) -> dict[str, object]:
    """Tree-checkable share of human rejections, plus planner read coverage.

    The window is every plan whose ``created_at`` is at or after *since* (a
    lexical ISO comparison; a ``None``/empty ``created_at`` is excluded when
    *since* is set), or every plan when *since* is ``None``/empty. Returns::

        {"decided": int, "rejected": int, "tree_checkable": int,
         "tree_checkable_fraction": float, "door_refusals": int,
         "refusals_by_tag": dict[str, int],
         "with_reads": int, "no_reads_recorded": int,
         "read_coverage": float | None}

    ``decided`` counts ``merged`` + human ``rejected`` — a rejection the loop
    stamped because the host closed the PR unmerged
    (:data:`_HOST_CLOSED_REJECTION_PREFIX`) is mechanical and excluded, while a
    reasonless human rejection still counts; ``tree_checkable`` counts the
    rejected plans whose ``rejection_reason`` passes
    :func:`is_tree_checkable_rejection`; ``door_refusals`` counts ``obsolete``
    plans carrying the ``[ungrounded:...]`` door signature. ``refusals_by_tag``
    splits the window's grounding-family machine refusals by reason tag —
    ``ungrounded:read`` / ``ungrounded:unread`` / ``ungrounded:untagged`` (the
    trailing ``[planner-read]`` / ``[planner-unread]`` attribution, absent when
    the planner ran blind or the probe was ``SYMBOL_ABSENT``),
    ``ungrounded-generation``, ``cli-shipped`` and ``cli-evidence`` — every key
    always present, so a fall in tree-checkable rejections can be credited to
    the planner reading versus an upstream clearance. ``read_coverage`` is
    the mean, over plans with ``grounded_reads`` recorded and a non-empty
    ``files_affected``, of the share of ``files_affected`` the planner read —
    ``None`` when no plan qualifies, which is "no reads recorded", not zero
    coverage. Pure — zero SDK cost, no I/O.
    """
    if since:
        window = [p for p in plans if (p.created_at or "") and p.created_at >= since]
    else:
        window = list(plans)
    rejected = [
        p for p in window
        if p.status == "rejected"
        and not (p.rejection_reason or "").startswith(_HOST_CLOSED_REJECTION_PREFIX)
    ]
    merged = sum(1 for p in window if p.status == "merged")
    tree_checkable = sum(
        1 for p in rejected if is_tree_checkable_rejection(p.rejection_reason)
    )
    door_refusals = sum(
        1 for p in window
        if p.status == "obsolete"
        and isinstance(p.obsolete_reason, str)
        and _UNGROUNDED_REASON_RE.match(p.obsolete_reason)
    )
    refusals_by_tag = dict.fromkeys(PLANNING_REFUSAL_TAGS, 0)
    for p in window:
        if p.status != "obsolete" or not isinstance(p.obsolete_reason, str):
            continue
        tag = _planning_refusal_tag(p.obsolete_reason)
        if tag is not None:
            refusals_by_tag[tag] += 1
    with_reads = [p for p in window if p.grounded_reads is not None]
    coverages: list[float] = []
    for p in with_reads:
        affected = {_normalise_tree_path(f) for f in p.files_affected}
        if not affected:
            continue
        read = {_normalise_tree_path(r) for r in p.grounded_reads or []}
        coverages.append(len(affected & read) / len(affected))
    rejected_count = len(rejected)
    return {
        "decided": merged + rejected_count,
        "rejected": rejected_count,
        "tree_checkable": tree_checkable,
        "tree_checkable_fraction": (
            tree_checkable / rejected_count if rejected_count else 0.0
        ),
        "door_refusals": door_refusals,
        "refusals_by_tag": refusals_by_tag,
        "with_reads": len(with_reads),
        "no_reads_recorded": len(window) - len(with_reads),
        "read_coverage": sum(coverages) / len(coverages) if coverages else None,
    }


def measure_stranded_promotion_plans(
    plans: list[EvolutionPlan], n: int = 0,
) -> dict[str, object]:
    """Count recently-created plans whose title promotes a stranded branch.

    Over the *n*-plan most-recent window (all plans when ``n <= 0``), matches
    :data:`_STRANDED_PROMOTION_RE` against each ``title``. Returns::

        {"count": int, "plan_ids": list[str]}

    ``plan_ids`` are the matching plans' ids (empty when none). Pure — zero SDK.
    """
    window = _recent_plan_window(plans, n)
    plan_ids = [
        p.plan_id for p in window if _STRANDED_PROMOTION_RE.search(p.title)
    ]
    return {"count": len(plan_ids), "plan_ids": plan_ids}


# ---------------------------------------------------------------------------
# Criteria verifiability heuristic — whole-word marker check
# ---------------------------------------------------------------------------

# Frozen set of ~75 state-change verbs (with inflections) and deliverable
# nouns.  Used by :func:`_check_criteria_verifiability` to detect whether
# acceptance criteria contain at least one mechanically verifiable marker.
# Checked via ``set(criterion.lower().split()) & _VERIFIABLE_MARKERS`` —
# whole-word matching so inflected forms like "testified" do not match
# "test".
_VERIFIABLE_MARKERS: frozenset[str] = frozenset({
    # State-change verbs — base, 3rd-person, and past-tense inflections.
    "add", "adds", "added",
    "append", "appends", "appended",
    "block", "blocks", "blocked",
    "build", "builds", "built",
    "cap", "caps", "capped",
    "count", "counts", "counted",
    "create", "creates", "created",
    "delete", "deletes", "deleted",
    "drop", "drops", "dropped",
    "emit", "emits", "emitted",
    "fail", "fails", "failed",
    "filter", "filters", "filtered",
    "fix", "fixes", "fixed",
    "gate", "gates", "gated",
    "implement", "implements", "implemented",
    "inject", "injects", "injected",
    "insert", "inserts", "inserted",
    "introduce", "introduces", "introduced",
    "log", "logs", "logged",
    "merge", "merges", "merged",
    "modify", "modifies", "modified",
    "move", "moves", "moved",
    "pass", "passes", "passed",
    "persist", "persists", "persisted",
    "raise", "raises", "raised",
    "record", "records", "recorded",
    "refactor", "refactors", "refactored",
    "reject", "rejects", "rejected",
    "remove", "removes", "removed",
    "rename", "renames", "renamed",
    "replace", "replaces", "replaced",
    "return", "returns", "returned",
    "skip", "skips", "skipped",
    "suppress", "suppresses", "suppressed",
    "update", "updates", "updated",
    "validate", "validates", "validated",
    "wire", "wires", "wired",
    "write", "writes", "written",
    # Deliverable nouns — concrete artifacts a criterion can reference.
    "file", "test", "function", "module", "class",
    "branch", "commit", "field", "entry",
    "constant", "directory", "path", "schema", "report",
    "method",
})


def _check_criteria_verifiability(criteria: list[str]) -> bool:
    """Return ``True`` when at least one criterion contains a verifiable marker.

    Uses whole-word matching via ``re.findall(r"[a-zA-Z]+", criterion.lower())``
    so inflected forms like ``"testified"`` do not accidentally match
    ``"test"``, and trailing punctuation (``"tests pass."``) is stripped
    before the set intersection. Case-insensitive. Returns ``True`` for
    an empty list (vacuous pass — no criteria to check).

    Designed as the fourth heuristic in
    :meth:`~maestro.evolution.EvolutionEngine.validate_success_criteria`.
    When no criterion in the entire batch contains any marker, the batch
    describes activities (analyze, review, assess) rather than verifiable
    states (file created, tests pass, module deleted) and is rejected.
    One verifiable word in one criterion lets the entire set pass — only
    purely abstract criteria are caught.

    Pure function — zero SDK cost.
    """
    if not criteria:
        return True
    for criterion in criteria:
        words = set(re.findall(r"[a-zA-Z]+", criterion.lower()))
        if words & _VERIFIABLE_MARKERS:
            return True
    return False


# ---------------------------------------------------------------------------
# Post-merge impact review (audit rule 9)
# ---------------------------------------------------------------------------

# Post-merge impact-review audit rule (rule 9) — knobs and sidecar.
# Defaults mirror the [audit] config keys wired in
# ``loop.self_audit.audit_self_model``; the function accepts overrides so the
# caller stays the single config decision point.
_IMPACT_REVIEW_DEFAULT_AFTER_DAYS = 7
_IMPACT_REVIEW_DEFAULT_WINDOW = 10
# Surfaced-version-id sidecar filename under the data dir; dedups so a
# version is only ever raised once.
_IMPACT_REVIEW_SIDECAR = "impact_review_surfaced.json"
# Commit-SHA prefix length compared against recent-task text to decide
# whether an evolution has already been revisited.
_IMPACT_REVIEW_SHA_PREFIX = 8


def _impact_review_task_text(recent_tasks: list[TaskRecord]) -> str:
    """Concatenate ``result_summary`` + ``key_findings`` of *recent_tasks*.

    Lower-cased so commit-SHA-prefix membership tests are case-insensitive.
    Used to detect whether a merged evolution has already been revisited.
    """
    parts: list[str] = []
    for task in recent_tasks:
        if isinstance(task.result_summary, str):
            parts.append(task.result_summary)
        if isinstance(task.key_findings, str):
            parts.append(task.key_findings)
    return "\n".join(parts).lower()


def _load_impact_review_surfaced(path: Path) -> set[str]:
    """Read the surfaced-version-id set from the sidecar.

    Returns an empty set when the file is absent, unreadable, corrupt, or
    not a JSON list of strings — the rule simply re-evaluates from scratch
    rather than crashing on a damaged sidecar.
    """
    if not path.exists():
        return set()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        logger.warning("Skipping corrupted impact-review sidecar %s", path)
        return set()
    if not isinstance(raw, list):
        return set()
    return {v for v in raw if isinstance(v, str)}


@runtime_checkable
class ImpactReviewSurfacedBackend(Protocol):
    """The impact-review surfaced-set sidecar surface (proposal 106).

    The sorted ``set[str]`` of surfaced :class:`VersionRecord` ids that
    :func:`check_evolution_impact_reviews` (rule 9) has already raised — so each
    merged evolution is surfaced for post-merge review exactly once — can live in
    ``impact_review_surfaced.json`` (default) or in ``state.db`` behind
    ``[paths] sqlite_state_enabled`` with no call-site branching. The rule only
    calls :meth:`load`; ``loop.self_audit.audit_self_model`` calls :meth:`record`
    with the ids of the rule-9 findings that survive the cycle's final clip, so an id is
    marked only once its finding actually surfaced. The rule is the
    set's single consumer, and the set is **append-only** (surfaced ids are only
    ever added, never pruned), so — unlike the prune-and-touch map siblings
    (:class:`OrphanedCureBackend`) — the seam is a two-method :meth:`load` /
    :meth:`record` surface rather than a read-modify-write one.
    ``@runtime_checkable`` enables a structural ``isinstance`` check in the
    agent's selection tests.
    """

    def load(self) -> set[str]:
        """Return the stored surfaced-version-id set (empty when unset)."""
        ...

    def record(self, version_ids: list[str]) -> None:
        """Idempotently add *version_ids* to the stored surfaced set."""
        ...


def load_all_impact_review_surfaced(data_dir: Path) -> set[str]:
    """Return the surfaced-version-id set — the SQLite seed source.

    Reuses the corrupt-tolerant :func:`_load_impact_review_surfaced` over
    ``<data_dir>/impact_review_surfaced.json``, so enabling
    ``[paths] sqlite_state_enabled`` seeds the store from the in-flight sidecar.
    Has a real call site (the
    :class:`~maestro.state_store.SqliteImpactReviewSurfacedStore` one-time seed),
    so it does not trip the self-review uncalled-symbol gate. Read-only, zero SDK
    cost.
    """
    return _load_impact_review_surfaced(data_dir / _IMPACT_REVIEW_SIDECAR)


class JsonImpactReviewSurfacedStore:
    """JSON-backed :class:`ImpactReviewSurfacedBackend` — the default, flag-off store.

    Binds a ``data_dir`` and keeps the historical ``file_lock``-guarded
    load-union-write body verbatim: :meth:`record` reads the sidecar via
    :func:`_load_impact_review_surfaced`, unions the new ids in, and
    ``atomic_write``s the sorted list back — exactly the block formerly inline in
    :func:`check_evolution_impact_reviews` — while :meth:`load` returns the same
    corrupt-tolerant read. The sidecar file is
    ``<data_dir>/impact_review_surfaced.json``. Mirrors the
    :class:`JsonOrphanedCureStore` idiom, reduced to the append-only set's
    two-method surface.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir

    def load(self) -> set[str]:
        return _load_impact_review_surfaced(
            self._data_dir / _IMPACT_REVIEW_SIDECAR,
        )

    def record(self, version_ids: list[str]) -> None:
        sidecar = self._data_dir / _IMPACT_REVIEW_SIDECAR
        with file_lock(sidecar):
            surfaced = _load_impact_review_surfaced(sidecar)
            surfaced.update(version_ids)
            atomic_write(sidecar, json.dumps(sorted(surfaced)))


def check_evolution_impact_reviews(
    version_records: list[VersionRecord],
    recent_tasks: list[TaskRecord],
    backend: ImpactReviewSurfacedBackend,
    *,
    max_age_days: int = _IMPACT_REVIEW_DEFAULT_AFTER_DAYS,
    review_window: int = _IMPACT_REVIEW_DEFAULT_WINDOW,
    enabled: bool = True,
    now: datetime | None = None,
) -> list[AuditFinding]:
    """Rule 9 — surface merged evolutions overdue for post-merge review.

    Closes the verify→remove half of the full circuit: identify→build
    completes today, but merged evolutions are never revisited to check
    whether their acceptance criteria still hold, so there is no
    evidence-based retirement signal. This rule provides the trigger.

    Scans the last *review_window* :class:`VersionRecord` entries. A record
    is surfaced as a finding when **all** of the following hold:

    * its ``merged_at`` timestamp is older than *max_age_days* (young or
      timestamp-unparseable records are skipped);
    * no recent task's ``result_summary`` / ``key_findings`` mentions its
      commit-SHA prefix (first :data:`_IMPACT_REVIEW_SHA_PREFIX` chars) —
      i.e. nothing has already revisited it;
    * it is not already recorded in the surfaced set (loaded once from the
      injected :class:`ImpactReviewSurfacedBackend`), so a version is only
      ever raised once.

    Pure with respect to the surfaced set: it only reads *backend*; the
    caller records the ids of the findings that survive its final
    per-cycle clip, so a candidate clipped away is re-raised later rather
    than lost. Returns at
    most :data:`MAX_FINDINGS_PER_RULE` findings; any
    remaining overdue versions surface on later cycles. Setting *enabled*
    to ``False`` (the ``[audit] impact_review_enabled`` master switch)
    short-circuits to an empty list with no I/O. Zero SDK cost.
    """
    if not enabled:
        return []
    if review_window <= 0:
        return []
    window = version_records[-review_window:]
    if not window:
        return []

    moment = now or datetime.now(UTC)
    cutoff = moment - timedelta(days=max_age_days)
    task_text = _impact_review_task_text(recent_tasks)

    findings: list[AuditFinding] = []
    surfaced = backend.load()
    for record in window:
        if record.version_id in surfaced:
            continue
        merged_at = _parse_iso_utc(record.merged_at)
        if merged_at is None or merged_at > cutoff:
            continue
        sha_prefix = (record.commit_sha or "")[:_IMPACT_REVIEW_SHA_PREFIX]
        if sha_prefix and sha_prefix.lower() in task_text:
            continue
        gate = "passed" if record.quality_gate_pass else "did NOT pass"
        findings.append(AuditFinding(
            kind="unreviewed_evolution",
            statement=(
                f"Merged evolution {record.version_id!r} "
                f"({record.plan_title!r}) is overdue for post-merge "
                f"impact review — merged {record.merged_at}, merge-CI "
                f"{gate}; re-validate its acceptance criteria or retire "
                f"it."
            ),
            cites=[record.version_id],
            rule="evolution_impact_review",
        ))
        if len(findings) >= MAX_FINDINGS_PER_RULE:
            break
    return findings


def _parse_iso_utc(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp, coercing naive values to UTC.

    Returns ``None`` for empty or unparseable input so callers can treat a
    damaged timestamp as "not eligible" rather than crashing.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed
