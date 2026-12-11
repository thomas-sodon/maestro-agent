"""Calibration and prediction measures for the mechanical self-audit.

Split out of :mod:`maestro.audit_checks` by proposal 147 Step 9: the
task-outcome predictions ledger (the task-premise ledger, the prediction
accuracy measure and the data-sufficiency context were retired with
self-directed generation, proposal 169).
Zero SDK cost.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, runtime_checkable

from maestro.audit_checks import classify_task_shape
from maestro.fileutil import file_lock
from maestro.types import TaskOutcome

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Outcome prediction tracker — shape-based predictions with calibration
# ---------------------------------------------------------------------------

# Filename used by :func:`record_prediction` and :func:`load_all_predictions`.
PREDICTIONS_FILENAME = "predictions.jsonl"


# Thresholds for :func:`predict_task_outcome`. Shape-specific success rate
# determines the predicted outcome: ≥0.7 → success, ≥0.4 → partial, else failure.
_PREDICTION_SUCCESS_THRESHOLD = 0.70
_PREDICTION_PARTIAL_THRESHOLD = 0.40


def predict_task_outcome(
    tasks: list[dict[str, object]],
    goal: str,
) -> TaskOutcome:
    """Predict task outcome based on shape-specific historical success rate.

    Classifies *goal* via :func:`classify_task_shape`, computes the
    success rate for that shape across *tasks* (fraction whose ``outcome``
    equals ``"success"``), and returns:

    - ``"success"`` when rate ≥ 0.7
    - ``"partial"`` when rate ≥ 0.4
    - ``"failure"`` otherwise

    Falls back to ``"partial"`` when no historical tasks match the shape
    (empty history or no tasks with that shape). Pure function — no I/O.

    The return type is bound to :data:`~maestro.types.TaskOutcome` rather
    than a free-form ``str`` so mypy rejects a literal outside the recorded
    outcome vocabulary: a later join of this value against
    ``TaskRecord.outcome`` is by bare equality, so a spelling that production
    never writes would score every correct prediction as wrong (#2919).
    """
    shape = classify_task_shape(goal)
    shape_tasks = []
    for t in tasks:
        g = t.get("goal")
        t_shape = classify_task_shape(g if isinstance(g, str) else "")
        if t_shape == shape:
            shape_tasks.append(t)
    if not shape_tasks:
        return "partial"
    successes = sum(
        1 for t in shape_tasks if t.get("outcome") == "success"
    )
    rate = successes / len(shape_tasks)
    if rate >= _PREDICTION_SUCCESS_THRESHOLD:
        return "success"
    if rate >= _PREDICTION_PARTIAL_THRESHOLD:
        return "partial"
    return "failure"


def record_prediction(
    backend: PredictionBackend,
    task_id: str,
    predicted: TaskOutcome,
) -> None:
    """Append a task-outcome prediction row via *backend*.

    *predicted* is bound to :data:`~maestro.types.TaskOutcome` — the same
    vocabulary :func:`predict_task_outcome` returns — so mypy rejects an
    off-vocabulary literal at the seam that makes the value durable, where a
    bare-equality join against ``TaskRecord.outcome`` would silently score it
    wrong forever (#2919).

    Builds the JSON row ``{task_id, predicted_outcome, timestamp}`` (the
    ``datetime.now(tz=UTC)`` stamp is authored here) and delegates persistence to
    the flag-selected :class:`JsonlPredictionLedger` (default) or
    :class:`~maestro.state_store.SqlitePredictionLedger`. The JSONL adapter keeps
    the historical ``file_lock`` append; the SQLite adapter serialises through its
    own transaction.
    """
    record: dict[str, object] = {
        "task_id": task_id,
        "predicted_outcome": predicted,
        "timestamp": datetime.now(tz=UTC).isoformat(),
    }
    backend.append(record)


def _read_prediction_rows(path: Path) -> list[dict[str, object]]:
    """Read and JSON-decode every row of ``predictions.jsonl``.

    Skips blank and malformed lines. Returns ``[]`` on a missing file or read
    error. Pure read — no mutations.
    """
    if not path.exists():
        return []
    rows: list[dict[str, object]] = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    record = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, dict):
                    rows.append(record)
    except OSError:
        return []
    return rows


@runtime_checkable
class PredictionBackend(Protocol):
    """The prediction-ledger persistence surface (proposal 106).

    Task-outcome predictions (:func:`record_prediction`), plus any legacy
    priced-reflection rows, are read back by :func:`load_all_predictions`. So
    the ledger can live in ``predictions.jsonl`` (default) or in ``state.db``
    behind ``[paths] sqlite_state_enabled`` with no call-site branching. A pure
    append trace with no keyed-replace or retraction shape: one row per write,
    append-only, oldest-first load. Each row is stored verbatim as a JSON object
    (``dict[str, object]``) — not a fixed dataclass — so additive fields never
    force a schema migration. Named :meth:`append` / :meth:`read_all` to match the
    gate-activation trace fold this one mirrors verb-for-verb.
    ``@runtime_checkable`` enables a structural ``isinstance`` check in the
    backend-selection tests.
    """

    def append(self, record: dict[str, object]) -> None:
        """Append exactly one prediction row."""
        ...

    def read_all(self) -> list[dict[str, object]]:
        """Return every recorded prediction row oldest-first."""
        ...


def load_all_predictions(data_dir: Path) -> list[dict[str, object]]:
    """Parse every well-formed row from ``predictions.jsonl`` oldest-first.

    The shared reader — the SQLite seed source and the JSONL adapter's
    :meth:`~JsonlPredictionLedger.read_all` — delegating to the existing
    corrupt-tolerant :func:`_read_prediction_rows`: it **skips corrupt rows and
    never raises** (a malformed line anywhere, interior or trailing, is dropped,
    not propagated), and returns ``[]`` on a missing file or an ``OSError``. Order
    is oldest-first, so ``read_all()[-n:]`` is the tail window.
    """
    return _read_prediction_rows(data_dir / PREDICTIONS_FILENAME)


class JsonlPredictionLedger:
    """JSONL-backed :class:`PredictionBackend` — the default, flag-off store.

    Binds a ``data_dir`` and keeps the ledger on ``predictions.jsonl``
    (behaviour-preserving). :meth:`append` reproduces the exact pre-fold write —
    an advisory :func:`~maestro.fileutil.file_lock` around an
    ``open(path, "a", encoding="utf-8")`` append of ``json.dumps(record) + "\\n"``
    (parent-dir-created) — so the JSONL substrate is bit-for-bit unchanged, and
    concurrent appends never interleave partial lines. :meth:`read_all` reuses the
    corrupt-tolerant forward parse via :func:`load_all_predictions`.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._history_path = data_dir / PREDICTIONS_FILENAME

    def append(self, record: dict[str, object]) -> None:
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        with (
            file_lock(self._history_path),
            open(self._history_path, "a", encoding="utf-8") as f,
        ):
            f.write(json.dumps(record) + "\n")

    def read_all(self) -> list[dict[str, object]]:
        return load_all_predictions(self._data_dir)
