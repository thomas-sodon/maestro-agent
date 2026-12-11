"""Replay representative recorded B5w findings against rebuilt evidence packs.

Spend values are copied from the three recorded runs; the finding texts are the
minimal recorded shapes of each drop class (A: n-ary share, B: uncited call
count, C: a second computed number, D: an uncounted count, E: uncited window).
"""

from __future__ import annotations

from typing import Any

import pytest

from maestro.caller_spend import CallerWindowSpend, SpendReading
from maestro.workflows import operational_review as ops
from tests.test_operational_review import _finding, _inputs

_RUN1 = (3.4543, [
    ("execute_step", 1.0935, 13), ("propose_plan", 0.9397, 3),
    ("respond_to_messages", 0.6352, 3), ("planner", 0.5590, 6),
    ("rejection_classifier", 0.2269, 3),
])
_RUN2 = (4.7258, _RUN1[1] + [("ops_review_lens", 1.0016, 4), ("ops_review_synth", 0.2699, 1)])
_RUN3 = (6.0202, _RUN1[1] + [("ops_review_lens", 2.0271, 8), ("ops_review_synth", 0.5388, 2)])


def _run_inputs(run: tuple[float, list[tuple[str, float, int]]]) -> ops.EvidenceInputs:
    total, callers = run
    spend = SpendReading(7, 7, 0, total, total / 7, None, tuple(
        CallerWindowSpend(name, "Evolution", usd, calls, None) for name, usd, calls in callers
    ))
    inputs = _inputs(spend=spend, versions=[])
    pack = ops.build_evidence_pack(inputs)
    assert pack.figures["spend.total_usd"].value == total
    for name, usd, calls in callers:
        assert pack.figures[f"caller.{name}.usd"].value == usd
        assert pack.figures[f"caller.{name}.calls"].value == calls
    return inputs


def _pct(ops_ids: list[str], value: float) -> dict[str, Any]:
    return {"op": "percent", "operands": ops_ids, "value": value}


_SELF = ["caller.ops_review_lens.usd", "caller.ops_review_synth.usd"]
_CASES: list[tuple[str, tuple[float, list[tuple[str, float, int]]], dict[str, Any], str | None]] = [
    ("A-75fd91-19.4", _RUN3, _finding(
        "Evolution self-machinery took $1.1666, roughly 19.4% of spend.",
        ["caller.propose_plan.usd", "caller.rejection_classifier.usd"],
        _pct(["caller.propose_plan.usd", "caller.rejection_classifier.usd", "spend.total_usd"], 19.4),
    ), None),
    ("A-75fd91-28.7", _RUN3, _finding(
        "Only execute_step and respond_to_messages touch operator work: $1.7287 — about "
        "28.7% of the $6.0202 spend.",
        ["caller.execute_step.usd", "caller.respond_to_messages.usd", "spend.total_usd"],
        _pct(["caller.execute_step.usd", "caller.respond_to_messages.usd", "spend.total_usd"], 28.7),
    ), None),
    ("A-12f2fb-0.516", _RUN2, _finding(
        "Inward-facing spend totals $2.4381 of the $4.7258 week, a 0.516 share.", ["spend.total_usd"],
        {"op": "ratio", "operands": [
            "caller.ops_review_lens.usd", "caller.ops_review_synth.usd",
            "caller.propose_plan.usd", "caller.rejection_classifier.usd",
            "spend.total_usd"], "value": 0.516},
    ), None),
    ("A-5473b3-33.77", _RUN1, _finding(
        "Plan minting totals $1.1666, about 33.8% of the $3.4543 week, over all 3 "
        "propose_plan and 3 rejection_classifier calls.",
        ["spend.total_usd", "caller.propose_plan.calls", "caller.rejection_classifier.calls"],
        _pct(["caller.propose_plan.usd", "caller.rejection_classifier.usd", "spend.total_usd"], 33.77),
    ), None),
    ("E-6ef3e0", _RUN3, _finding(
        "Self-review took 2.5659 USD, about 43% of the 6.0202 USD 7-day spend.",
        ["spend.total_usd"], _pct([*_SELF, "spend.total_usd"], 42.6),
    ), "unbacked_numeral"),
    ("E-6ef3e0-fixed", _RUN3, _finding(
        "Self-review took 2.5659 USD, about 43% of the 6.0202 USD spent over 10 iterations.",
        ["spend.total_usd", "window.iterations"], _pct([*_SELF, "spend.total_usd"], 42.6),
    ), None),
    ("B-2d4376", _RUN1, _finding(
        "propose_plan spent 0.9397 USD over 3 calls.", ["caller.propose_plan.usd"],
    ), "unbacked_numeral"),
    ("B-2d4376-fixed", _RUN1, _finding(
        "propose_plan spent 0.9397 USD over 3 calls.",
        ["caller.propose_plan.usd", "caller.propose_plan.calls"],
    ), None),
    ("C-5473b3-18.4", _RUN1, _finding(
        "propose_plan and rejection_classifier took 33.77% of spend, respond_to_messages 18.4%.",
        [], _pct(["caller.propose_plan.usd", "caller.rejection_classifier.usd", "spend.total_usd"], 33.77),
    ), "unbacked_numeral"),
    ("C-11fa41-0.0841", _RUN1, _finding(
        "execute_step spent 1.0935 USD at $0.0841/call.", ["caller.execute_step.usd"],
    ), "unbacked_numeral"),
    ("C-2e791c-10", _RUN3, _finding(
        "The lens and synth nodes spent 2.5659 USD across 10 calls — 42.6% of spend.",
        [], _pct([*_SELF, "spend.total_usd"], 42.6),
    ), "unbacked_numeral"),
    ("D-f0d9d3", _RUN1, _finding(
        "PR 4712 handoff re-fired 3 times.", [],
    ), "unbacked_numeral"),
]


@pytest.mark.parametrize(("run", "raw", "reason"), [c[1:] for c in _CASES], ids=[c[0] for c in _CASES])
def test_recorded_finding_verdict(
    run: tuple[float, list[tuple[str, float, int]]], raw: dict[str, Any], reason: str | None,
) -> None:
    inputs = _run_inputs(run)
    findings, bad = ops.parse_findings("lens.x", {"findings": [raw]})
    assert bad == []
    kept, dropped = ops.critique(findings, inputs, ops.build_evidence_pack(inputs))
    got = dropped[0].reason if dropped else None
    assert got == reason
    assert len(kept) == (1 if reason is None else 0)
