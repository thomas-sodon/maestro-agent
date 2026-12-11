"""Offline replay of deterministic plan validators (proposal 160 step 4).

Scores a validator against the labelled corpus (:mod:`maestro.planning.plan_corpus`)
at each plan's deployed sha, over a tune split, a held-out split and the G-A
``baseline`` window (September onward, the window ``plan-validity --since
2026-09-01`` reads), with Wilson 80% intervals.

**Leakage boundary.** A validator sees a :class:`ReplayContext` built only by
:func:`cut_ledgers`: plans created strictly before the cut-off (never the target
itself), rejections strictly before it, and prior plans' statuses as of the
cut-off via :func:`~maestro.planning.plan_status_history.status_as_of`. The
cut-off is the target's ``reviewed_at`` by default (else its ``created_at``), or
its ``created_at`` under ``cutoff_mode="created_at"`` - the target's own
decision is never visible. ``reviewed_at`` is the default because a human
judges a plan as it stands at review, and a plan refined after creation is
unscorable at ``created_at`` (see below), which drops most of the corpus.

``Memory.refine_plan`` rewrites a plan's content in place and the history keeps
only a ``content_hash``, so a plan refined after the cut-off has no recoverable
as-of-cut-off content: such a target is not scored (counted in
``ReplayReport.refined_after_cutoff``) and such a prior is withheld from
``prior_plans`` (counted in ``ReplayContext.prior_plans_refined``).

The ``v4-targets`` / ``v5-shape`` / ``v6-criteria`` / ``v4-v6`` validators are
the :mod:`maestro.planning.plan_validity` V4-V6 checks over a legacy projection.

The tree is pinned via ``git archive`` (:class:`GitArchiveTreeSource`). Zero SDK;
no push, merge or host seam. The only write is :func:`record_replay_result`.
"""

from __future__ import annotations

import io
import math
import shutil
import subprocess
import tarfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from maestro.fileutil import append_jsonl_row
from maestro.planning.plan_admission import replay_admission
from maestro.planning.plan_corpus import LabelledPlan, PlanDraft, draft_of
from maestro.planning.plan_status_history import status_as_of
from maestro.planning.plan_validity import v4_targets, v4_v6, v5_shape, v6_criteria
from maestro.tree_retrieval import TreeView

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

    from maestro.memory import EvolutionPlan, RejectionRecord
    from maestro.planning.plan_status_history import PlanStatusChange
    from maestro.types import PlanStatus

    #: History rows grouped by ``plan_id`` (each group oldest-first).
    HistoryIndex = Mapping[str, Sequence[PlanStatusChange]]

#: Inclusive ``created_at`` date ranges of the evaluation splits. ``baseline``
#: is open-ended: it is the G-A reference window (11.7% from September on),
#: matching ``plan-validity --since 2026-09-01``, so it grows with the ledger.
SPLITS: dict[str, tuple[str, str]] = {
    "tune": ("2026-08-16", "2026-09-30"),
    "heldout": ("2026-10-01", "2026-10-10"),
    "baseline": ("2026-09-01", "9999-12-31"),
}
WILSON_Z80 = 1.2815515655446004

CutoffMode = Literal["created_at", "reviewed_at"]
Verdict = Literal["keep", "refuse"]


def in_split(lp: LabelledPlan, split: str) -> bool:
    """Whether *lp*'s ``created_at`` date falls inside *split* (inclusive)."""
    start, end = SPLITS[split]
    return start <= lp.draft.created_at[:10] <= end


def wilson_interval(
    successes: int, n: int, z: float = WILSON_Z80,
) -> tuple[float, float]:
    """Wilson score interval for ``successes / n``; ``n == 0`` → ``(0.0, 1.0)``."""
    if n <= 0:
        return (0.0, 1.0)
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


class TreeSource(Protocol):
    """Where a replay reads the tree a plan was minted against."""

    def view_at(self, sha: str) -> TreeView:
        """Return the tree at *sha*."""
        ...

    def head_sha(self) -> str:
        """Return the current ``HEAD`` sha."""
        ...


class GitArchiveTreeSource:
    """Materialise trees with ``git archive`` into *scratch_root*.

    Only the most recent sha's tree is kept on disk: a view for a new sha
    removes the previous extraction, so a replay over a chronological corpus
    (consecutive rows mostly share a deploy sha) holds one tree, not one per
    deploy. A view is valid until the next :meth:`view_at` for another sha.
    """

    def __init__(self, repo: Path, scratch_root: Path) -> None:
        self._repo = repo
        self._scratch = scratch_root
        self._current: tuple[str, TreeView] | None = None

    def view_at(self, sha: str) -> TreeView:
        if self._current is not None:
            current_sha, current_view = self._current
            if current_sha == sha:
                return current_view
            shutil.rmtree(current_view.root, ignore_errors=True)
            self._current = None
        listing = subprocess.run(
            ["git", "-C", str(self._repo), "ls-tree", "-r", "--name-only", "-z", sha],
            check=True, capture_output=True,
        )
        tracked = frozenset(
            name for name in listing.stdout.decode("utf-8").split("\0") if name
        )
        archive = subprocess.run(
            ["git", "-C", str(self._repo), "archive", "--format=tar", sha],
            check=True, capture_output=True,
        )
        root = self._scratch / sha
        root.mkdir(parents=True, exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(root, filter="data")
        view = TreeView(root=root, tracked=tracked)
        self._current = (sha, view)
        return view

    def head_sha(self) -> str:
        result = subprocess.run(
            ["git", "-C", str(self._repo), "rev-parse", "HEAD"],
            check=True, capture_output=True,
        )
        return result.stdout.decode("utf-8").strip()


@dataclass(frozen=True)
class ReplayContext:
    """What a validator may see: ledgers cut at *cutoff*, plus the pinned tree."""

    cutoff: str
    tree: TreeView | None
    prior_plans: tuple[PlanDraft, ...]
    prior_status: Mapping[str, PlanStatus]
    prior_rejections: tuple[RejectionRecord, ...]
    #: Priors withheld from ``prior_plans`` because they were refined after the cut-off.
    prior_plans_refined: int = 0


def cutoff_for(lp: LabelledPlan, mode: CutoffMode) -> str:
    """The target's cut-off instant: ``reviewed_at`` (else ``created_at``) or ``created_at``."""
    if mode == "reviewed_at" and lp.reviewed_at:
        return lp.reviewed_at
    return lp.draft.created_at


def index_history(history: Iterable[PlanStatusChange]) -> dict[str, list[PlanStatusChange]]:
    """Group *history* by ``plan_id`` once, so per-plan reads skip other plans' rows."""
    by_plan: dict[str, list[PlanStatusChange]] = {}
    for row in history:
        by_plan.setdefault(row.plan_id, []).append(row)
    return by_plan


def refined_after(
    refined_at: str | None, own_history: Iterable[PlanStatusChange], cutoff: str,
) -> bool:
    """Whether a plan's content was rewritten after *cutoff*.

    ``refined_at`` is the last refine; a ``kind="refine"`` history row after the
    cut-off is checked too, so either record alone suffices.
    """
    if refined_at and refined_at > cutoff:
        return True
    return any(row.kind == "refine" and row.timestamp > cutoff for row in own_history)


def cut_ledgers(
    target: PlanDraft,
    plans: Iterable[EvolutionPlan],
    rejections: Iterable[RejectionRecord],
    history: HistoryIndex,
    cutoff: str,
    tree: TreeView | None = None,
) -> ReplayContext:
    """The only :class:`ReplayContext` constructor - the leakage boundary.

    *history* is :func:`index_history`'s grouping. A prior refined after
    *cutoff* keeps its status (history-derived) but its draft is withheld: its
    final content is not its content at the cut-off.
    """
    prior = [
        p for p in plans
        if p.plan_id != target.plan_id and p.created_at and p.created_at < cutoff
    ]
    unchanged = [
        p for p in prior
        if not refined_after(p.refined_at, history.get(p.plan_id, ()), cutoff)
    ]
    return ReplayContext(
        cutoff=cutoff,
        tree=tree,
        prior_plans=tuple(draft_of(p) for p in unchanged),
        prior_plans_refined=len(prior) - len(unchanged),
        prior_status={
            p.plan_id: status_as_of(p, history.get(p.plan_id, ()), cutoff) for p in prior
        },
        prior_rejections=tuple(
            r for r in rejections
            if r.plan_id != target.plan_id and r.timestamp < cutoff
        ),
    )


Validator = Callable[[PlanDraft, ReplayContext], Verdict]


def keep_all(draft: PlanDraft, ctx: ReplayContext) -> Verdict:
    """Baseline: keep every plan (reproduces the decided corpus accept rate)."""
    return "keep"


def files_exist(draft: PlanDraft, ctx: ReplayContext) -> Verdict:
    """Refuse a plan naming a ``files_affected`` path absent from the pinned tree."""
    if ctx.tree is None:
        return "keep"
    tracked = ctx.tree.tracked
    for path in draft.files_affected:
        normalised = path[2:] if path.startswith("./") else path
        if normalised not in tracked:
            return "refuse"
    return "keep"


VALIDATORS: dict[str, Validator] = {
    "keep-all": keep_all,
    "files-exist": files_exist,
    "v4-targets": v4_targets,
    "v5-shape": v5_shape,
    "v6-criteria": v6_criteria,
    "v4-v6": v4_v6,
    "admission": replay_admission,
}
#: Validators that read ``ctx.tree`` and so skip rows with no ``mint_sha``.
TREE_VALIDATORS: frozenset[str] = frozenset(
    {"files-exist", "v4-targets", "v5-shape", "v4-v6"},
)


@dataclass
class ReplayReport:
    """One validator over one split."""

    validator: str
    split: str
    cutoff_mode: str
    kept: dict[str, int] = field(default_factory=dict)
    refused: dict[str, int] = field(default_factory=dict)
    unpinned: int = 0
    #: Targets not scored: refined after their cut-off, so ``draft`` is not
    #: the content the validator would have seen then.
    refined_after_cutoff: int = 0
    catch_by_tag: dict[str, tuple[int, int]] = field(default_factory=dict)

    @property
    def false_refusal_rate(self) -> float | None:
        refused = self.refused.get("ACCEPT", 0)
        total = refused + self.kept.get("ACCEPT", 0)
        return refused / total if total else None

    @property
    def kept_accept(self) -> int:
        return self.kept.get("ACCEPT", 0)

    @property
    def kept_decided(self) -> int:
        return self.kept.get("ACCEPT", 0) + self.kept.get("REJECT", 0)

    @property
    def accept_rate(self) -> float | None:
        decided = self.kept_decided
        return self.kept_accept / decided if decided else None

    @property
    def accept_interval(self) -> tuple[float, float]:
        return wilson_interval(self.kept_accept, self.kept_decided)


def replay(
    validator_name: str,
    corpus: Iterable[LabelledPlan],
    *,
    split: str,
    tree_source: TreeSource,
    plans: Sequence[EvolutionPlan],
    rejections: Sequence[RejectionRecord],
    history: Sequence[PlanStatusChange],
    cutoff_mode: CutoffMode = "reviewed_at",
) -> ReplayReport:
    """Run *validator_name* over the *split* rows of *corpus*."""
    validator = VALIDATORS[validator_name]
    needs_tree = validator_name in TREE_VALIDATORS
    report = ReplayReport(validator=validator_name, split=split, cutoff_mode=cutoff_mode)
    by_plan = index_history(history)
    for lp in corpus:
        if lp.label == "EXCLUDED" or not in_split(lp, split):
            continue
        cutoff = cutoff_for(lp, cutoff_mode)
        if refined_after(lp.refined_at, by_plan.get(lp.draft.plan_id, ()), cutoff):
            report.refined_after_cutoff += 1
            continue
        tree: TreeView | None = None
        if needs_tree:
            if lp.mint_sha is None:
                report.unpinned += 1
                continue
            tree = tree_source.view_at(lp.mint_sha)
        ctx = cut_ledgers(lp.draft, plans, rejections, by_plan, cutoff, tree)
        verdict = validator(lp.draft, ctx)
        bucket = report.kept if verdict == "keep" else report.refused
        bucket[lp.label] = bucket.get(lp.label, 0) + 1
        if lp.label == "REJECT" and lp.primary_tag is not None:
            caught, total = report.catch_by_tag.get(lp.primary_tag, (0, 0))
            report.catch_by_tag[lp.primary_tag] = (
                caught + (verdict == "refuse"), total + 1,
            )
    return report


def replay_payload(report: ReplayReport) -> dict[str, object]:
    """The JSON form of *report*."""
    low, high = report.accept_interval
    return {
        "validator": report.validator,
        "split": report.split,
        "cutoff_mode": report.cutoff_mode,
        "kept": dict(sorted(report.kept.items())),
        "refused": dict(sorted(report.refused.items())),
        "unpinned": report.unpinned,
        "refined_after_cutoff": report.refined_after_cutoff,
        "catch_rate_by_tag": {
            tag: {"caught": caught, "total": total, "rate": caught / total}
            for tag, (caught, total) in sorted(report.catch_by_tag.items())
        },
        "false_refusal_rate": report.false_refusal_rate,
        "accept_rate": report.accept_rate,
        "accept_rate_interval": [low, high],
    }


def render_replay(report: ReplayReport) -> str:
    """The human form of *report*."""
    low, high = report.accept_interval
    rate = report.accept_rate
    rate_text = f"{rate:.1%}" if rate is not None else "n/a"
    lines = [
        f"Plan Eval - {report.validator} on {report.split} "
        f"(cut-off: {report.cutoff_mode})",
        "=" * 40,
        f"Kept:     {dict(sorted(report.kept.items()))}",
        f"Refused:  {dict(sorted(report.refused.items()))}",
        f"Unpinned: {report.unpinned}",
        f"Refined after cut-off (not scored): {report.refined_after_cutoff}",
        f"Kept-set accept rate: {rate_text} "
        f"(Wilson 80%: {low:.1%}-{high:.1%}, n={report.kept_decided})",
    ]
    false_refusal = report.false_refusal_rate
    if false_refusal is not None:
        lines.append(f"False-refusal rate on ACCEPT: {false_refusal:.1%}")
    for tag, (caught, total) in sorted(report.catch_by_tag.items()):
        lines.append(f"  catch {tag}: {caught}/{total}")
    return "\n".join(lines)


def record_replay_result(
    path: Path,
    report: ReplayReport,
    *,
    validator: str,
    split: str,
    workspace_head_sha: str,
    recorded_at: str,
) -> None:
    """Append one ``replay_result`` row to *path* (``replay_results.jsonl``).

    *workspace_head_sha* is ``HEAD`` of the replayed repository workspace (the
    loop's work checkout, possibly on a task branch), not the version of the
    evaluator code that produced the result.
    """
    append_jsonl_row(path, {
        "kind": "replay_result",
        "recorded_at": recorded_at,
        "validator": validator,
        "split": split,
        "workspace_head_sha": workspace_head_sha,
        "result": replay_payload(report),
    })
