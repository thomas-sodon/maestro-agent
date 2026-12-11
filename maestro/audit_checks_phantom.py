"""Git-keyed landing audit rules.

Split out of :mod:`maestro.audit_checks` by proposal 147 Step 9: the
shared git merge-truth oracle, the orphaned-cure rule (rule 11), the
reconcile-near-miss rule (rule 21), the green-ready handoff rule (rule 22),
plus handoff delivery confirmation. Zero SDK
cost; registered by :func:`maestro.audit_checks._registered_audit_checks`.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from maestro.audit_checks import (
    MAX_CITES_PER_FINDING,
    MAX_FINDINGS_PER_RULE,
    AuditFinding,
    classify_task_shape,
    extract_issue_numbers,
    is_branch_merged_into_main,
)
from maestro.fileutil import atomic_write, file_lock
from maestro.memory import (
    EvolutionPlan,
    TaskRecord,
)
from maestro.outcome_grounding import extract_self_committed_shas
from maestro.pr_owed_act import OwedAct
from maestro.remediation_tracker import (
    StandDownRow,
    StandDownVerdictBackend,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Shared git-merge-truth oracle
# ---------------------------------------------------------------------------
#
# ``_git_pr_merged_default`` is the merged-only, subject-shape merge predicate
# that ``agent._git_pr_merged`` / ``_host_or_git_pr_merged`` (the
# remediation dequeue faces) and the :mod:`maestro.remediation_tracker`
# sensors consult when no code-host oracle is injected. It touches git via one bounded ``git log origin/main``.

# Bound the git-merge-truth query (see :func:`_git_pr_merged_default`) so a
# stalled ``git log origin/main`` cannot hold the audit phase for the full
# blocking syscall. Mirrors the project-wide ``config.git_timeout`` default
# (30 s); the predicate takes no config so the bound is a module constant.
_GIT_MERGE_TRUTH_TIMEOUT_SECONDS = 30


def _git_pr_merged_default(
    pr_number: int, cwd: Path | str | None = None,
) -> bool:
    """Return True when PR ``#pr_number`` landed as a merge/squash commit on main.

    Consults git merge-truth and **enforces** a subject-only contract: a PR has
    landed only when a commit reachable from ``origin/main`` carries the PR
    number in the GitHub-generated landing *subject* — either a
    ``Merge pull request #<N>`` merge-commit subject or the ``(#<N>)`` squash
    suffix. A bare body mention (e.g. Maestro's own commits citing a PR number
    as ledger evidence) is **not** proof of merge and must not satisfy the
    oracle. This is the sole subprocess-touching path in the shared merge-truth
    oracle; it makes no network call.

    The ``--grep`` query is only a *cheap candidate filter* — it over-selects
    (it still matches body mentions), and the subject regexes below are the
    actual discriminator. Each candidate's ``%H\\0%s`` line is split on NUL and
    only its subject is tested, so a body-only mention is rejected.

    *cwd* is the repo root the ``git log`` runs against. It defaults to ``None``
    (the process working directory) so the :mod:`maestro.remediation_tracker`
    sensors keep their existing behaviour; the dequeue-face
    merged-PR exclusion
    threads ``cwd=config.workspace`` so its verdict targets the agent's repo
    regardless of the process cwd.

    Best-effort — any subprocess failure returns ``False`` so an unresolvable
    git state *suppresses* the finding (treats the PR as not-merged) rather than
    raising a spurious phantom alarm on a transient git error. The
    bounded ``timeout`` makes a hung ``git log`` one such failure:
    ``TimeoutExpired`` is a :class:`subprocess.SubprocessError`, so the clause
    treats a timed-out query as not-merged rather than blocking the audit phase.
    """
    stdout = _git_landing_candidates(pr_number, "%H%x00%s", cwd)
    if stdout is None:
        return False
    for line in stdout.splitlines():
        _sha, _sep, subject = line.partition("\x00")
        if not subject:
            continue
        if _is_landing_subject(pr_number, subject):
            return True
    return False


def _is_landing_subject(pr_number: int, subject: str) -> bool:
    """True when *subject* is a GitHub merge/squash landing subject for the PR.

    Anchored, digit-boundary-safe shapes: ``\\b`` after the digits keeps
    ``#2376`` from matching ``#23769``; the ``(#N)$`` anchor does the same for
    the squash suffix.
    """
    merge_subject = re.compile(rf"^Merge pull request #{pr_number}\b")
    squash_subject = re.compile(rf"\(#{pr_number}\)$")
    return bool(merge_subject.search(subject) or squash_subject.search(subject))


def _git_landing_candidates(
    pr_number: int, fmt: str, cwd: Path | str | None,
) -> str | None:
    """Run the bounded ``git log origin/main --grep`` candidate scan.

    Used by the merge oracle :func:`_git_pr_merged_default`. The ERE uses explicit
    non-digit boundaries so ``#2376`` does not match ``#23769``; it
    over-selects (body mentions), and :func:`_is_landing_subject` is the real
    discriminator. Returns stdout, or ``None`` on any subprocess failure
    (``OSError`` / ``SubprocessError``, including the bounded timeout).
    """
    grep_pattern = rf"(^|[^0-9])#{pr_number}([^0-9]|$)"
    try:
        result = subprocess.run(
            [
                "git", "log", "origin/main",
                "--extended-regexp", f"--grep={grep_pattern}",
                f"--format={fmt}",
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=_GIT_MERGE_TRUTH_TIMEOUT_SECONDS,
            cwd=cwd,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout


# ---------------------------------------------------------------------------
# Rule 11: orphaned_cure — implemented-but-unmerged plan vs. ongoing remediation
# ---------------------------------------------------------------------------
#
# The disease this rule names is inward. Reward fires at construction and goes
# silent at the merge tail, so a built, opened, *unmerged* cure gets orphaned
# while the very remediations it would eliminate keep being lapped. Rules 9 and
# 10 aim the unlanded/unreviewed lens outward (everyone else's PRs, git-truth);
# this one aims it at the agent's own ``implemented`` plans. It is detection-only
# — it surfaces an ``unmerged_work`` audit finding and self-extinguishes
# the moment the cure merges (the plan leaves ``implemented`` status); it never
# suppresses a remediation lap or re-routes a PR. Age is measured in audit
# cycles via a first-seen sidecar so a freshly-implemented plan is never flagged
# on its first cycle.

# Default number of audit cycles a plan must sit in ``implemented`` status
# before it is eligible to flag. Strictly > 0 so a just-implemented cure is
# never flagged on the same cycle it is first observed ("after a few cycles, not
# instantly"). Overridable via ``[audit] orphaned_cure_age_cycles``.
_ORPHANED_CURE_DEFAULT_AGE_CYCLES = 3

# Sidecar recording ``{plan_id: first-seen audit iteration}`` for implemented
# plans, so age can be measured in cycles without a per-plan implemented-at
# timestamp. Pruned each cycle to the currently-implemented set so it stays
# bounded. Mirrors rule 9's sidecar I/O isolation under a file lock.
_ORPHANED_CURE_SIDECAR = "orphaned_cure_first_seen.json"

# Per-rule cap; mirrors :data:`MAX_FINDINGS_PER_RULE` so a burst of orphaned
# cures in one window cannot monopolise the cycle's findings budget.
_ORPHANED_CURE_PER_RULE_CAP = MAX_FINDINGS_PER_RULE


def _load_orphaned_cure_seen(path: Path) -> dict[str, int]:
    """Read the ``{plan_id: first-seen iteration}`` map from the sidecar.

    Returns an empty dict when the file is absent, unreadable, corrupt, or not
    a JSON object of ``str -> int`` — the rule then re-seeds from the current
    cycle rather than crashing on a damaged sidecar. Booleans are rejected as
    values (``bool`` subclasses ``int``) so a corrupted ``true``/``false`` is
    never mistaken for iteration 1/0.
    """
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        logger.warning("Skipping corrupted orphaned-cure sidecar %s", path)
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        k: v
        for k, v in raw.items()
        if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
    }


@runtime_checkable
class OrphanedCureBackend(Protocol):
    """The orphaned-cure first-seen sidecar surface (proposal 106).

    The ``{plan_id: first-seen audit iteration}`` map that
    :func:`check_orphaned_cure` (rule 11) uses to age an ``implemented``-but-
    unmerged cure can live in ``orphaned_cure_first_seen.json`` (default) or in
    ``state.db`` behind ``[paths] sqlite_state_enabled`` with no call-site
    branching. This map has **two** consumers — the
    rule that prunes-and-touches it each cycle, and the retirement sweep
    (:meth:`~maestro.memory.Memory.sweep_orphaned_cures`) that re-reads it — so
    the seam exposes both an atomic :meth:`prune_and_touch` read-modify-write and
    a plain :meth:`load`. ``@runtime_checkable`` enables a structural
    ``isinstance`` check in the agent's selection tests.
    """

    def prune_and_touch(
        self, observed: list[str], iteration: int,
    ) -> dict[str, int]:
        """Prune the stored map to *observed*, touching newly-seen plan ids.

        Load the current ``{plan_id: first_seen}`` map, compute
        ``{pid: seen.get(pid, iteration) for pid in observed}`` — dropping every
        plan id no longer in *observed* (it left ``implemented``) and stamping a
        first-seen of *iteration* on any plan id seen for the first time —
        persist that map, and return it for the caller's findings loop.
        """
        ...

    def load(self) -> dict[str, int]:
        """Return the stored ``{plan_id: first-seen iteration}`` map, unmodified.

        The read-only accessor the retirement sweep uses to measure cure age
        without mutating the map (the rule's :meth:`prune_and_touch` has already
        pruned/touched it this cycle, so the sweep reads the freshly-pruned map).
        """
        ...


def load_all_orphaned_cure_seen(data_dir: Path) -> dict[str, int]:
    """Return the ``{plan_id: first-seen iteration}`` map — the SQLite seed source.

    Reuses the corrupt-tolerant :func:`_load_orphaned_cure_seen` over
    ``<data_dir>/orphaned_cure_first_seen.json``, so enabling
    ``[paths] sqlite_state_enabled`` seeds the store from the in-flight sidecar.
    Has a real call site (the
    :class:`~maestro.state_store.SqliteOrphanedCureStore` one-time seed), so it
    does not trip the self-review uncalled-symbol gate. Read-only, zero SDK cost.
    """
    return _load_orphaned_cure_seen(data_dir / _ORPHANED_CURE_SIDECAR)


class JsonOrphanedCureStore:
    """JSON-backed :class:`OrphanedCureBackend` — the default, flag-off store.

    Binds a ``data_dir`` and keeps the historical ``file_lock``-guarded
    load-prune-write body verbatim: :meth:`prune_and_touch` reads the sidecar via
    :func:`_load_orphaned_cure_seen`, recomputes the pruned/touched map, and
    ``atomic_write``s it back — exactly the block formerly inline in
    :func:`check_orphaned_cure` — while :meth:`load` returns the same
    corrupt-tolerant read for the retirement sweep. The sidecar file is
    ``<data_dir>/orphaned_cure_first_seen.json``, with :meth:`load` serving the
    second read-only consumer.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir

    def prune_and_touch(
        self, observed: list[str], iteration: int,
    ) -> dict[str, int]:
        sidecar = self._data_dir / _ORPHANED_CURE_SIDECAR
        with file_lock(sidecar):
            seen = _load_orphaned_cure_seen(sidecar)
            # Seed first-seen for newly-implemented plans and drop entries whose
            # plan has left ``implemented`` in one pass, so the sidecar tracks
            # exactly the live set.
            updated = {pid: seen.get(pid, iteration) for pid in observed}
            atomic_write(sidecar, json.dumps(updated, sort_keys=True))
        return updated

    def load(self) -> dict[str, int]:
        return _load_orphaned_cure_seen(self._data_dir / _ORPHANED_CURE_SIDECAR)


def _plan_pr_number(pr_url: str | None) -> int | None:
    """Best-effort PR number from a plan's ``pr_url`` (``None`` on any failure).

    Mirrors :meth:`maestro.evolution.EvolutionEngine._pr_number_from_url`'s
    parse (strip query/fragment, take the trailing path segment, require a
    positive int) but returns ``None`` instead of raising, so a settlement
    pre-filter over a heterogeneous plan corpus never crashes on a malformed or
    absent URL — an unparseable URL simply means "cannot pre-filter this plan".
    """
    if not isinstance(pr_url, str) or not pr_url.strip():
        return None
    try:
        clean = pr_url.split("?")[0].split("#")[0]
        number = int(clean.rstrip("/").rsplit("/", 1)[-1])
    except ValueError:
        return None
    return number if number > 0 else None


def check_orphaned_cure(
    plans: list[EvolutionPlan],
    recent_tasks: list[TaskRecord],
    backend: OrphanedCureBackend,
    iteration: int,
    *,
    age_cycles: int = _ORPHANED_CURE_DEFAULT_AGE_CYCLES,
    enabled: bool = True,
    settled_prs: frozenset[int] = frozenset(),
) -> list[AuditFinding]:
    """Rule 11 — an implemented-but-unmerged cure while remediation laps run.

    Cross-references two signals over the recent window and flags **only when
    both are non-zero**:

    * a plan in ``implemented`` status (built + PR opened, not yet ``merged``)
      whose age in audit cycles is at least *age_cycles*; and
    * at least one remediation-shaped task (``classify_task_shape == 'remediation'``)
      among *recent_tasks* — the laps the cure would eliminate.

    Age is measured in cycles via a first-seen map owned by *backend* (the JSON
    sidecar :data:`_ORPHANED_CURE_SIDECAR` by default, or ``state.db`` under
    ``[paths] sqlite_state_enabled``) keyed by ``plan_id`` and storing the
    *iteration* at which each implemented plan was first observed; the map is
    pruned each cycle to the currently-implemented set so it stays bounded. A
    plan first seen this cycle has age 0 and is never flagged, so a fresh
    implementation is given room to merge before the alarm sounds.

    Emits one :class:`AuditFinding` (``kind='unmerged_work'``,
    ``rule='orphaned_cure'``) per overdue plan, capped at
    :data:`_ORPHANED_CURE_PER_RULE_CAP`. Self-extinguishing: once the cure
    merges, the plan leaves ``implemented`` status and the rule goes silent.
    Setting *enabled* to ``False`` (the ``[audit] orphaned_cure_enabled``
    master switch) short-circuits to an empty list with no I/O.

    *settled_prs* pre-filters a plan whose ``pr_url`` names a PR the standing
    settlement reconciler has observed settled (merged *or* closed) via the
    ``is_pr_settled`` chokepoint. Such a plan is dropped from the implemented set *before* the
    first-seen touch, so it is also pruned from the age map, and the finding
    genuinely self-extinguishes even when the plan's own ``implemented`` →
    ``merged`` status flip lags (the ``check_merged_plans`` phase starving
    behind live PR-conflict tending is exactly that lag). A plan with no
    parseable PR URL is never in *settled_prs* and behaves as before. The empty
    default keeps every legacy call identical.

    Zero SDK cost; the only I/O is *backend*'s prune-and-touch (a locked sidecar
    read/write, or one ``state.db`` transaction).
    """
    if not enabled:
        return []
    implemented = [
        p for p in plans
        if p.status == "implemented"
        and isinstance(p.plan_id, str)
        and p.plan_id
        and _plan_pr_number(p.pr_url) not in settled_prs
    ]
    if not implemented:
        return []
    remediation_laps = sum(
        1 for t in recent_tasks
        if classify_task_shape(t.goal or "") == "remediation"
    )
    if remediation_laps == 0:
        return []

    implemented_ids = {p.plan_id for p in implemented}
    # The backend owns the atomic load-prune-write: it drops entries whose plan
    # has left ``implemented`` and stamps a first-seen on newly-implemented plans
    # in one pass, so the map tracks exactly the live set. It returns the pruned/
    # touched map the findings loop measures age against.
    updated = backend.prune_and_touch(sorted(implemented_ids), iteration)
    findings: list[AuditFinding] = []
    for plan in implemented:
        age = iteration - updated[plan.plan_id]
        if age < age_cycles:
            continue
        findings.append(AuditFinding(
            kind="unmerged_work",
            statement=(
                f"Cure plan {plan.plan_id!r} ({plan.title!r}) has been "
                f"implemented but unmerged for {age} audit cycles while "
                f"{remediation_laps} remediation laps ran in the same "
                f"window — merge the cure or retire it; do not keep "
                f"lapping the remediations it would eliminate."
            ),
            cites=[plan.plan_id],
            rule="orphaned_cure",
        ))
        if len(findings) >= _ORPHANED_CURE_PER_RULE_CAP:
            break
    return findings


# ---------------------------------------------------------------------------
# Rule 21: reconcile_near_miss — a ≤N-behind git-unlanded own PR I called
# 'awaiting' without authoring the reconcile SHA
# ---------------------------------------------------------------------------
#
# The disposal treadmill has an actuator gap keyed exactly to my most-named,
# least-fixed failure. The >N-behind band has the OWNED-DISPOSAL close actuator
# and the ahead-of-origin band has its push guard, but the ≤N-behind
# reconcile-near band — the one the owned-act contract claims (merge origin/main into
# the branch, push, land) — has no sensor and no routed demand, so
# "partial: awaiting review/merge" stays structurally available for the one case
# I own outright: a cleanly-reconcilable own PR a few commits behind main. Rule
# 21 is a *pre-landing* check: it fires when the reconcile
# was *measured but never authored* — the PR is git-unlanded, measured ≤ N behind
# origin/main, and no cited own-committed SHA is an ancestor of origin/main. Only
# a new branch SHA landing on origin/main extinguishes it (via the same ancestry
# oracle), so it demands the reconcile I keep measuring and never
# performing.

# Per-rule cap; mirrors :data:`MAX_FINDINGS_PER_RULE` so a burst of near-miss
# PRs in one window cannot monopolise the cycle's findings budget.
_RECONCILE_NEAR_MISS_PER_RULE_CAP = MAX_FINDINGS_PER_RULE


def check_reconcile_near_miss(
    tasks: list[TaskRecord],
    *,
    enabled: bool = False,
    max_behind: int = 10,
    is_settled: Callable[[int], bool] | None = None,
    commits_behind: Callable[[int], int | None] | None = None,
    is_ancestor: Callable[[str], bool] | None = None,
    owed_act: Callable[[int], OwedAct | None] | None = None,
    on_disposal_offer: Callable[[int], None] | None = None,
) -> list[AuditFinding]:
    """Rule 21 — a ≤N-behind git-unlanded own PR called 'awaiting', no reconcile SHA.

    A pre-landing check: it fires when the reconcile was
    *measured but never authored* — the actuator gap in the ≤N-behind band that
    keeps "partial: awaiting review/merge" structurally available for exactly the
    case Maestro owns: a cleanly-reconcilable own PR a few commits behind
    ``origin/main``.

    Scans *tasks* for ``partial`` remediation records, extracts each cited
    ``#NNNN`` (:func:`extract_issue_numbers`), and emits one
    :class:`AuditFinding` (``kind='reconcile_near_miss'``) per distinct PR for
    which **all three** hold:

    (a) *is_settled(pr)* is ``False`` — the PR is git-unlanded (still open;
        neither merged nor closed);
    (b) *commits_behind(pr)* reports a distance ``d`` with ``1 <= d <=
        max_behind`` — genuinely behind (a reconcile is owed) but within the
        near band (a level ``d == 0`` is not "behind", an unknown ``None`` cannot
        be measured, and ``d > max_behind`` is the disposal band's territory,
        not this one); and
    (c) :func:`extract_self_committed_shas` over the summary yields **no** SHA
        that *is_ancestor* confirms is an ancestor of ``origin/main`` — the
        reconcile was never authored (the absent-SHA failure case) or an
        authored SHA has not landed. Any lineage SHA confirmed an ancestor
        self-extinguishes the finding: a landed reconcile.

    The seams are dependency-injected callables so the rule is pure under test —
    *is_settled* and *commits_behind* have **no** module-level default (they need
    the agent's PR→branch wiring), so a missing seam short-circuits to an empty
    list with no I/O; *is_ancestor* defaults to
    :func:`is_branch_merged_into_main` (the ``git merge-base --is-ancestor``
    oracle, keyed by SHA). Every probe is memoized within the scan
    (per PR / per SHA) so a PR cited by several tasks costs one settlement + one
    distance read, and each PR yields at most one finding (deduped across tasks).

    **Owed-act binding (proposal 137).** The optional *owed_act* seam reports
    what the PR owes right now, from the single
    :func:`~maestro.pr_owed_act.classify_pr_owed_act` partition. When it reads
    :attr:`~maestro.pr_owed_act.OwedAct.CODE_OWED` — a blocker the loop clears
    by writing code, one commit away — the finding drops its ``or gh pr close
    #N`` clause and states the reconcile demand alone: closing is not a co-equal
    option while the fix is still owned and cheap. A ``None`` seam (the flag-off
    path), a ``None`` reading (unmeasurable) and every other act reproduce
    today's statement byte-for-byte. The seam needs no memo of its own: it is
    consulted only on the one path that goes on to ``emitted.add(pr)``, and
    ``emitted`` already skips every later citation of that PR, so a cited PR
    reaches it at most once per scan.

    The optional *on_disposal_offer* callback is invoked with the PR number
    exactly when the emitted finding carries the ``gh pr close #N`` clause —
    once per emitted PR — so the owed-act divergence sensor can measure close
    offers made on a code-owed PR. ``None`` records nothing; the finding text is
    never affected.

    Self-extinguishing: it emits nothing when the outcome is not ``partial``,
    when no ``#NNNN`` is cited, when the PR is settled, when the distance is
    outside ``[1, max_behind]`` or unmeasurable, or when a cited SHA landed.
    Setting *enabled* to ``False`` (the ``[audit] reconcile_near_miss_enabled``
    master switch, default-off per the opt-in audit-rule convention)
    short-circuits to an empty list with no I/O. Not an auto-relabel — the rule
    only surfaces the un-authored reconcile as an ``[audit]`` question naming
    ``Reconcile+push #N or gh pr close #N`` for the LLM to act on. Capped at :data:`_RECONCILE_NEAR_MISS_PER_RULE_CAP`, oldest-first by
    corpus order then PR number.
    """
    if not enabled:
        return []
    if is_settled is None or commits_behind is None:
        return []
    ancestor_pred = (
        is_ancestor if is_ancestor is not None else is_branch_merged_into_main
    )
    findings: list[AuditFinding] = []
    emitted: set[int] = set()
    settled_memo: dict[int, bool] = {}
    behind_memo: dict[int, int | None] = {}
    ancestry_memo: dict[str, bool] = {}
    for task in tasks:
        if task.outcome != "partial":
            continue
        summary = task.result_summary
        if not isinstance(summary, str) or not summary:
            continue
        pr_nums = extract_issue_numbers(summary)
        if not pr_nums:
            continue
        tid = task.task_id
        cites = [tid] if isinstance(tid, str) and tid else []
        shas = extract_self_committed_shas(summary)
        for pr in sorted(pr_nums):
            if pr in emitted:
                continue
            # (a) PR still open (git-unlanded) — a settled PR (merged or closed)
            # owes no reconcile.
            if pr not in settled_memo:
                settled_memo[pr] = is_settled(pr)
            if settled_memo[pr]:
                continue
            # (b) genuinely behind, but within the near band.
            if pr not in behind_memo:
                behind_memo[pr] = commits_behind(pr)
            behind = behind_memo[pr]
            if behind is None or not 1 <= behind <= max_behind:
                continue
            # (c) no cited own-committed SHA has landed on origin/main.
            landed = False
            for sha in sorted(shas):
                if sha not in ancestry_memo:
                    ancestry_memo[sha] = ancestor_pred(sha)
                if ancestry_memo[sha]:
                    landed = True
                    break
            if landed:
                continue
            # Proposal 137: while the PR is code-owed, offering ``gh pr close``
            # alongside the reconcile presents give-up as co-equal to a fix the
            # loop owns. Drop the clause; the rest of the statement is verbatim.
            code_owed = (
                owed_act is not None and owed_act(pr) is OwedAct.CODE_OWED
            )
            demand = (
                f"Reconcile+push #{pr}" if code_owed
                else f"Reconcile+push #{pr} or gh pr close #{pr}"
            )
            emitted.add(pr)
            if on_disposal_offer is not None and not code_owed:
                on_disposal_offer(pr)
            findings.append(AuditFinding(
                kind="reconcile_near_miss",
                statement=(
                    f"{demand}: it is {behind} "
                    f"commits behind origin/main (≤{max_behind}, your reconcile "
                    f"lane) and git-unlanded, yet a task stamped 'partial' called "
                    f"it awaiting — you measured the reconcile but authored no "
                    f"landing SHA. Only a new SHA on origin/main clears this."
                ),
                cites=cites[:MAX_CITES_PER_FINDING],
                rule="reconcile_near_miss",
            ))
            if len(findings) >= _RECONCILE_NEAR_MISS_PER_RULE_CAP:
                return findings
    return findings


# ---------------------------------------------------------------------------
# Rule 22: green_ready_handoff — a merge-ready owned PR never handed off
# ---------------------------------------------------------------------------
#
# Every prior handoff arm fires *late*. The escalation bridge hands a PR up only
# after its unlanded lineage exhausts the lap budget. None fires on the
# plainest, earliest signal — an owned PR that has gone fully green (every CI
# check SUCCESS, no code-clearable merge blocker) and is merge-ready, waiting on
# nothing but Thomas's merge, yet was never handed off. That is exactly the state
# the treadmill hides in: keeping the green PR "mine" by lapping "awaiting"
# instead of asking for the merge. This rule closes the gap deterministically —
# the instant an owned, git-unlanded PR reads merge-ready and carries no
# ``pr_number``-keyed handoff standdown, its dispatcher fires the existing
# :func:`~maestro.escalation_bridge.deliver_handoff` actuator exactly once. The
# standdown that call records self-extinguishes the rule (a PR already standing
# down is filtered out here, so ``deliver_handoff`` is never re-invoked) and is
# auto-released by the Tend route's ``prune_resolved_standdowns`` the moment git
# shows the PR merged/closed — the escalation bridge's delivery + keyed-release
# path, no new capability and no new push.


def green_ready_handoff_prs(
    owned_pr_numbers: Iterable[int],
    *,
    enabled: bool = True,
    is_green_ready: Callable[[int], bool],
    has_standdown: Callable[[int], bool],
) -> list[int]:
    """Rule 22 — owned merge-ready PRs never handed off, no standdown yet.

    Filters *owned_pr_numbers* (the open ``maestro/evolve/*`` evolution PRs) to
    the ascending, de-duplicated subset for which **both** hold:

    (a) *has_standdown(pr)* is ``False`` — no ``pr_number``-keyed handoff
        standdown exists yet, so the PR was never handed up. This is the
        self-extinguishing gate: once :func:`~maestro.escalation_bridge.deliver_handoff`
        records the standdown, the PR is filtered out here on every later cycle,
        so ``deliver_handoff`` is never re-invoked; and
    (b) *is_green_ready(pr)* is ``True`` — the PR is open (git-unlanded), the CI
        axis is clear (:func:`~maestro.pr_facts.ci_state_clears_ci_axis` —
        every check concluded SUCCESS, or no CI is configured), and no code-clearable merge blocker remains
        (the aggregate ``PRReadiness.ready_and_waiting`` fact): merge-ready,
        waiting only on Thomas. A CI-pending or CI-failing PR reads ``False`` and
        is skipped.

    The standdown gate is evaluated first so a PR already handed up costs no
    readiness observation. Returns the ascending list of PR numbers the
    dispatcher should route through ``deliver_handoff``, or ``[]`` when *enabled*
    is ``False`` (the ``[audit] green_ready_handoff_enabled`` master switch) or no
    owned PR qualifies. Non-positive PR numbers are ignored. Pure given its two
    injected oracles — it holds no push capability and consults the host only via
    the caller-supplied predicates, so the human-in-the-loop and Tend-sole-pusher
    invariants hold.
    """
    if not enabled:
        return []
    result: list[int] = []
    for pr in sorted({n for n in owned_pr_numbers if n > 0}):
        if has_standdown(pr):
            continue
        if not is_green_ready(pr):
            continue
        result.append(pr)
    return result


# ---------------------------------------------------------------------------
# Rule 22 delivery-truth bind — the handoff's 'delivered' is a re-read row
# ---------------------------------------------------------------------------
#
# ``green_ready_handoff_prs`` decides *which* PRs to hand off; the arm's actuator
# (:func:`~maestro.escalation_bridge.deliver_handoff`) sends the merge-or-close
# message and records its escalation-ledger standdown. But a merge-ready owned PR
# produced no durable stand-down artifact across dozens of cycles: the forced arm
# decided to fire yet left nothing the behavioral sensors could count, so the loop
# never closed the PR by its own hand — recognition-is-not-actuation living inside
# the machinery, not just the prose. :func:`confirm_handoff_delivery` binds the
# arm's 'delivered' truth to a *re-read* of the ``pr_number``-keyed
# ``stand_down_verdicts.jsonl`` row written during this delivery (a stale row from
# an earlier act does not count) — the one artifact narration cannot author —
# exactly as accepted push delivery binds to a remote-head advance rather than the
# push return. When the actuator leaves no such row, the bind persists it directly
# at zero SDK cost, so the terminal always leaves the durable artifact.


def _pr_keyed_stand_down_row_count(
    pr: int, backend: StandDownVerdictBackend,
) -> int:
    """Return how many stand-down *verdict* rows keyed to *pr* are on disk.

    Counts rows on *backend* whose ``pr`` matches and which carry a string
    ``recorded_at`` (stand-down verdicts, not ``{"pr", "released_at"}`` release
    rows), regardless of head SHA. :func:`confirm_handoff_delivery` snapshots
    this before and after its actuator so only a row written *during* that
    delivery counts — a stale row from an earlier act never satisfies the bind.
    The corrupted-tail tolerance lives with the backend; this caller-side
    non-positive-*pr* guard stays here. Read-only, zero SDK cost.
    """
    if pr <= 0:
        return 0
    return backend.verdict_count_for_pr(pr)


def _persist_handoff_stand_down_row(
    pr: int,
    backend: StandDownVerdictBackend,
    *,
    head_sha: str = "",
    now: str | None = None,
) -> None:
    """Append the ``pr``-keyed green-ready-handoff stand-down verdict row.

    The direct-persist arm of :func:`confirm_handoff_delivery`. Unlike
    :func:`maestro.remediation_tracker.record_stand_down` it persists even with an
    empty *head_sha*: the green_ready arm carries no remediation-lap head, and
    ``deliver_handoff``'s escalation-ledger standdown filters the PR out of
    :func:`green_ready_handoff_prs` on the very next cycle, so the row must land on
    the cycle the arm fires or never. An empty-head row is inert for
    :func:`maestro.remediation_tracker.find_stand_down` (which refuses an empty
    lookup head) yet still counts as the owned terminal act
    :func:`measure_owned_act_drought` credits.
    Delegates the append to *backend*; *now* injects the ISO timestamp (``None``
    stamps the current UTC time). A non-positive *pr* carries no key to match on
    and writes nothing.
    """
    if pr <= 0:
        return
    recorded_at = now if now is not None else datetime.now(UTC).isoformat()
    backend.append_verdict(
        StandDownRow(pr=pr, head_sha=head_sha, recorded_at=recorded_at),
    )


def confirm_handoff_delivery(
    backend: StandDownVerdictBackend,
    pr_number: int,
    deliver: Callable[[], bool],
    *,
    head_sha: str = "",
    now: str | None = None,
) -> bool:
    """Fire a green_ready_handoff actuator and bind its delivered-truth to a row.

    Invokes *deliver* — the :func:`maestro.escalation_bridge.deliver_handoff` call
    that sends one merge-or-close message and records the escalation-ledger
    standdown — then **re-reads** *backend* for verdict rows keyed to *pr_number*
    (:func:`_pr_keyed_stand_down_row_count`), comparing against a count taken
    just before the actuator ran. Returns ``True`` (the caller may stamp the arm
    'delivered') only when a verdict row was written *during this delivery*; a
    stale row left by an earlier stand-down, backfill, or since-released verdict
    never satisfies the bind. When no new row appeared — the actuator decided to
    fire but left no artifact, the recognition-is-not-actuation failure this bind
    closes — persists the ``pr_number``-keyed row directly at zero SDK cost
    (:func:`_persist_handoff_stand_down_row`) and returns ``False``: the caller
    must **not** report 'delivered', it backfilled the missing artifact instead.

    Mirrors the accepted push-delivery→remote-head-advance pattern: the terminal's
    'delivered' truth binds to an artifact narration cannot author (a persisted
    verdict row), never to the actuator's return value — *deliver*'s return is
    intentionally ignored, the re-read is the ground truth. *head_sha* stamps the
    informational head on a directly-persisted row (``""`` when the arm has none);
    *now* injects the ISO timestamp for that row. Zero SDK cost.
    """
    before = _pr_keyed_stand_down_row_count(pr_number, backend)
    deliver()
    if _pr_keyed_stand_down_row_count(pr_number, backend) > before:
        return True
    _persist_handoff_stand_down_row(
        pr_number, backend, head_sha=head_sha, now=now,
    )
    return False
