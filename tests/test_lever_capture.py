"""Tests for the owned-lever capture ledger.

Covers :mod:`maestro.lever_capture`:

* :func:`fire_and_capture` records a post-fire persistence-verified boolean
  (when a ``verify`` callable is supplied) rather than the lever's raw return,
  and stays backward-compatible (raw return) when none is.
* :func:`verify_obsolete_persisted` reads the plan store fresh and only
  affirms a literal ``obsolete`` status.

Fully mocked I/O via ``mem_fs``.
"""

from __future__ import annotations

import json
from pathlib import Path

from maestro.lever_capture import (
    JsonlLeverAttemptsLedger,
    build_lever_attempt,
    fire_and_capture,
    load_all_lever_attempts,
    verify_obsolete_persisted,
)
from maestro.memory import EvolutionPlan, Memory

FAKE_DIR = Path("/fake/mem")
_LEDGER = FAKE_DIR / "lever_attempts.jsonl"


def _make_memory() -> Memory:
    return Memory(FAKE_DIR)


def _ledger() -> JsonlLeverAttemptsLedger:
    """The default JSONL backend over the shared fake memory dir.

    Reads/writes the same ``FAKE_DIR / lever_attempts.jsonl`` that
    :func:`_seed_ledger` seeds and the row assertions read, so swapping the old
    ``_LEDGER`` path argument for this backend is behaviour-preserving.
    """
    return JsonlLeverAttemptsLedger(FAKE_DIR)


def _plan(plan_id: str, created_at: str, status: str = "pending_review") -> EvolutionPlan:
    return EvolutionPlan(
        plan_id=plan_id,
        title=f"Plan {plan_id}",
        category="capability",
        rationale=f"Rationale for {plan_id}",
        proposed_changes=[],
        files_affected=[],
        expected_impact="",
        status=status,  # type: ignore[arg-type]
        created_at=created_at,
    )


def _seed_ledger(mem_fs: dict[str, str], rows: list[dict[str, object]]) -> None:
    mem_fs[str(_LEDGER)] = "".join(json.dumps(r) + "\n" for r in rows)


def _true_row(plan_id: str) -> dict[str, object]:
    return {
        "lever": "mark_plan_obsolete",
        "args": [plan_id, "disposal reason"],
        "verified": True,
        "result": True,
    }


# ---------------------------------------------------------------------------
# verify_obsolete_persisted
# ---------------------------------------------------------------------------


def test_verify_true_on_flipped_status(mem_fs: dict[str, str]) -> None:
    """(d) A plan whose status was flipped to obsolete verifies True."""
    mem = _make_memory()
    mem.save_evolution_plan(_plan("p", "2025-01-01T00:00:00Z"))
    assert mem.mark_plan_obsolete("p", "disposed") is True

    assert verify_obsolete_persisted(mem, "p") is True


def test_verify_false_on_unchanged_status(mem_fs: dict[str, str]) -> None:
    """(d) A still-pending plan verifies False."""
    mem = _make_memory()
    mem.save_evolution_plan(_plan("p", "2025-01-01T00:00:00Z"))

    assert verify_obsolete_persisted(mem, "p") is False


def test_verify_false_on_missing_plan(mem_fs: dict[str, str]) -> None:
    """An unknown plan id verifies False, never raises."""
    mem = _make_memory()
    assert verify_obsolete_persisted(mem, "ghost") is False


# ---------------------------------------------------------------------------
# fire_and_capture
# ---------------------------------------------------------------------------


def test_fire_and_capture_records_verified_result_over_raw(
    mem_fs: dict[str, str],
) -> None:
    """(e) With a verify callable, the recorded result is the verified boolean.

    A lever that returns ``True`` but whose change did not persist (verify
    ``False``) must record ``False`` — the null act cannot stamp success.
    """
    calls: list[str] = []

    def fake_lever(plan_id: str, reason: str) -> bool:
        calls.append(plan_id)
        return True  # raw return claims success...

    result = fire_and_capture(
        _ledger(),
        "mark_plan_obsolete",
        fake_lever,
        "p",
        "reason",
        verify=lambda: False,  # ...but persistence says otherwise
    )

    assert result is False
    assert calls == ["p"]
    rows = [json.loads(line) for line in mem_fs[str(_LEDGER)].strip().splitlines()]
    assert len(rows) == 1
    assert rows[0]["result"] is False
    assert rows[0]["verified"] is True
    assert rows[0]["args"] == ["p", "reason"]


def test_fire_and_capture_verify_true_but_raw_false_records_false(
    mem_fs: dict[str, str],
) -> None:
    """A refused lever is recorded False even when the target already reads obsolete.

    Another path may have made the plan ``obsolete`` already; the re-read then
    says ``True`` but this fire changed nothing, so the recorded result is the
    conjunction ``raw and verify`` — ``False`` — and verify is never consulted.
    """
    verify_calls: list[bool] = []

    def verify() -> bool:
        verify_calls.append(True)
        return True

    result = fire_and_capture(
        _ledger(),
        "mark_plan_obsolete",
        lambda pid, reason: False,
        "p",
        "reason",
        verify=verify,
    )

    assert result is False
    assert verify_calls == []
    rows = [json.loads(line) for line in mem_fs[str(_LEDGER)].strip().splitlines()]
    assert rows[0]["result"] is False
    # No re-read ran, so the row does not claim one.
    assert rows[0]["verified"] is False


def test_fire_and_capture_records_verified_true(mem_fs: dict[str, str]) -> None:
    """A genuinely-persisted flip records and returns True."""
    result = fire_and_capture(
        _ledger(),
        "mark_plan_obsolete",
        lambda pid, reason: True,
        "p",
        "reason",
        verify=lambda: True,
    )

    assert result is True
    rows = [json.loads(line) for line in mem_fs[str(_LEDGER)].strip().splitlines()]
    assert rows[0]["result"] is True
    assert rows[0]["verified"] is True


def test_fire_and_capture_without_verify_records_raw(
    mem_fs: dict[str, str],
) -> None:
    """Legacy path (no verify) records the lever's literal return unchanged."""
    result = fire_and_capture(
        _ledger(),
        "mark_plan_obsolete",
        lambda pid, reason: True,
        "p",
        "reason",
    )

    assert result is True
    rows = [json.loads(line) for line in mem_fs[str(_LEDGER)].strip().splitlines()]
    assert rows[0]["result"] is True
    assert rows[0]["verified"] is False


def test_fire_and_capture_verify_runs_after_lever(mem_fs: dict[str, str]) -> None:
    """The verify callable observes state produced by the fired lever."""
    mem = _make_memory()
    mem.save_evolution_plan(_plan("p", "2025-01-01T00:00:00Z"))

    result = fire_and_capture(
        _ledger(),
        "mark_plan_obsolete",
        mem.mark_plan_obsolete,
        "p",
        "disposed via distinct-target selector",
        verify=lambda: verify_obsolete_persisted(mem, "p"),
    )

    assert result is True
    assert mem.get_plan("p").status == "obsolete"  # type: ignore[union-attr]
    rows = [json.loads(line) for line in mem_fs[str(_LEDGER)].strip().splitlines()]
    assert rows[0]["result"] is True


def test_fire_and_capture_verify_false_on_terminal_target(
    mem_fs: dict[str, str],
) -> None:
    """Firing on an already-terminal plan: raw False, verify False, row False.

    The whole loop closes here — a fire that changes nothing is recorded
    ``False``, never as a successful fire.
    """
    mem = _make_memory()
    mem.save_evolution_plan(
        _plan("gone", "2025-01-01T00:00:00Z", status="merged"),
    )

    result = fire_and_capture(
        _ledger(),
        "mark_plan_obsolete",
        mem.mark_plan_obsolete,
        "gone",
        "attempted disposal",
        verify=lambda: verify_obsolete_persisted(mem, "gone"),
    )

    assert result is False
    rows = [json.loads(line) for line in mem_fs[str(_LEDGER)].strip().splitlines()]
    assert [row["result"] for row in rows] == [False]


# ---------------------------------------------------------------------------
# load_all_lever_attempts / _parse_lever_attempt shape tolerance
# ---------------------------------------------------------------------------


class TestLoadAllLeverAttempts:
    """The oldest-first seed-source read and its shapeless-row tolerance."""

    def test_returns_oldest_first(self, mem_fs: dict[str, str]) -> None:
        _seed_ledger(mem_fs, [_true_row("a"), _true_row("b"), _true_row("c")])
        attempts = load_all_lever_attempts(FAKE_DIR)
        # Forward (append) order — the seed order for the SQLite adapter.
        assert [at.args[0] for at in attempts] == ["a", "b", "c"]

    def test_absent_ledger_returns_empty(self, mem_fs: dict[str, str]) -> None:
        assert load_all_lever_attempts(Path("/fake/other")) == []

    def test_skips_shapeless_and_corrupt_rows(
        self, mem_fs: dict[str, str],
    ) -> None:
        """Blank, non-JSON, non-dict, and mis-shaped rows are all dropped."""
        mem_fs[str(_LEDGER)] = (
            "\n"  # blank
            + "not json at all\n"  # JSONDecodeError
            + json.dumps([1, 2, 3]) + "\n"  # valid JSON, not a dict
            + json.dumps({"args": ["x"], "result": True}) + "\n"  # no lever
            + json.dumps(
                {"lever": "y", "args": "nope", "result": True},
            ) + "\n"  # non-list args
            + json.dumps(_true_row("keep")) + "\n"  # the one valid row
        )
        attempts = load_all_lever_attempts(FAKE_DIR)
        assert len(attempts) == 1
        assert attempts[0].args[0] == "keep"

    def test_verified_and_result_coerce_to_literal_bool(
        self, mem_fs: dict[str, str],
    ) -> None:
        """A missing ``verified`` and a non-bool ``result`` coerce via ``is True``."""
        mem_fs[str(_LEDGER)] = (
            json.dumps({"lever": "l", "args": ["p"], "result": "truthy"}) + "\n"
        )
        attempts = load_all_lever_attempts(FAKE_DIR)
        assert len(attempts) == 1
        assert attempts[0].verified is False
        assert attempts[0].result is False


class TestJsonlLeverAttemptsAdapter:
    """The JSONL adapter round-trips one row through record → load_all."""

    def test_record_appends_and_load_all_round_trips(
        self, mem_fs: dict[str, str],
    ) -> None:
        ledger = JsonlLeverAttemptsLedger(FAKE_DIR)
        attempt = build_lever_attempt(
            "mark_plan_obsolete", ["p", "reason"], True, True,
        )
        ledger.record(attempt)
        lines = [ln for ln in mem_fs[str(_LEDGER)].splitlines() if ln.strip()]
        assert len(lines) == 1
        loaded = ledger.load_all()
        assert loaded == [attempt]
