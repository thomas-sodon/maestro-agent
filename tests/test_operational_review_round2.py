"""``operational_review`` (proposal 170): round-2 review findings.

Fraction-only x100 backing, per-finding id caps, the one-line-per-version
render with unseen figures excluded, the health trend line, and the
``/review`` refusal while messaging is disabled.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from maestro.caller_spend import CallerWindowSpend, SpendReading
from maestro.health_check import HealthSummary
from maestro.loop import operational_review_trigger as trig
from maestro.memory import VersionRecord
from maestro.prompts.operational_review import LENS_OUTPUT_FORMAT, MAX_FIGURE_IDS_PER_FINDING
from maestro.workflows import operational_review as ops
from tests.support.activity_window import steady_activity


def _inputs(**over: Any) -> ops.EvidenceInputs:
    spend = SpendReading(
        7, 7, 10, 2.0, 2.0 / 7, 0.2,
        (CallerWindowSpend("propose_plan", "Evolution", 1.5, 3, None),),
    )
    base: dict[str, Any] = {
        "spend": spend, "activity": steady_activity(), "gate_triggers": {}, "deeds": [], "deed_total": 0,
        "owed_acts": [], "owed_acts_error": None, "versions": [],
        "shipped_capabilities": frozenset(), "measured_problems": [],
        "health": HealthSummary(0.8, 1, "down", 2, "rising", True, []),
    }
    base.update(over)
    return ops.EvidenceInputs(**base)


def _crit(*raw: dict[str, Any], inputs: ops.EvidenceInputs | None = None) -> tuple[
    list[ops.Finding], list[ops.Dropped]
]:
    inputs = inputs or _inputs()
    findings, bad = ops.parse_findings("lens.x", {"findings": list(raw)})
    assert bad == []
    return ops.critique(findings, inputs, ops.build_evidence_pack(inputs), node_id="lens.x")


def _f(text: str, ids: list[str], derived: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"text": text, "figure_ids": ids, "derived": derived}


@pytest.mark.parametrize(
    ("text", "fid"),
    [("spend reached 200 USD", "spend.total_usd"),
     ("propose_plan spent 150 USD", "caller.propose_plan.usd")],
)
def test_usd_figure_stated_at_100x_is_unbacked(text: str, fid: str) -> None:
    kept, dropped = _crit(_f(text, [fid]))
    assert kept == []
    assert [d.reason for d in dropped] == ["unbacked_numeral"]


def test_fraction_figure_backs_its_percent() -> None:
    kept, dropped = _crit(_f("tasks succeed 80% of the time", ["health.success_rate"]))
    assert dropped == []
    assert len(kept) == 1


def test_percent_op_result_backs_without_rescaling() -> None:
    d = {"op": "percent", "operands": ["caller.propose_plan.usd", "spend.total_usd"], "value": 75}
    kept, _ = _crit(_f("propose_plan took 75% of spend", [], d))
    assert len(kept) == 1
    _, dropped = _crit(_f("propose_plan took 7500% of spend", [], d))
    assert [x.reason for x in dropped] == ["unbacked_numeral"]


def test_too_many_figure_ids_is_overflow() -> None:
    ids = ["spend.total_usd"] * (MAX_FIGURE_IDS_PER_FINDING + 1)
    kept, dropped = ops.parse_findings("n", {"findings": [_f("t", ids)]})
    assert kept == []
    assert [d.reason for d in dropped] == ["overflow"]


def test_too_many_operands_is_overflow() -> None:
    d = {"op": "sum", "operands": ["spend.total_usd"] * (MAX_FIGURE_IDS_PER_FINDING + 1),
         "value": 1}
    kept, dropped = ops.parse_findings("n", {"findings": [_f("t", [], d)]})
    assert kept == []
    assert [x.reason for x in dropped] == ["overflow"]


def test_ids_at_the_cap_are_kept() -> None:
    ids = ["spend.total_usd"] * MAX_FIGURE_IDS_PER_FINDING
    kept, dropped = ops.parse_findings("n", {"findings": [_f("t", ids)]})
    assert dropped == []
    assert len(kept) == 1


def test_schema_mirrors_the_id_cap() -> None:
    finding = LENS_OUTPUT_FORMAT["schema"]["properties"]["findings"]["items"]
    props = finding["properties"]
    assert props["figure_ids"]["maxItems"] == MAX_FIGURE_IDS_PER_FINDING
    operands = props["derived"]["anyOf"][1]["properties"]["operands"]
    assert operands["maxItems"] == MAX_FIGURE_IDS_PER_FINDING


def _version(i: int) -> VersionRecord:
    return VersionRecord(f"v{i}", f"p{i}", "t" * 90, "sha", "2026-11-01",
                         4, 3, 1, 0.5, 9, 0.1, 0, 0, True)


def test_one_line_per_version_title_once() -> None:
    pack = ops.build_evidence_pack(_inputs(versions=[_version(0)]))
    line = next(x for x in pack.text.splitlines() if "[version.0.cost_usd]" in x)
    assert "[version.0.tasks_succeeded] tasks succeeded: 3" in line
    assert pack.text.count("t" * 60) == 1


def test_figure_cut_by_its_section_budget_is_not_in_pack() -> None:
    from unittest.mock import patch
    versions = [_version(i) for i in range(5)]
    orig = ops._section
    no_spare = lambda name, lines, spare=0: orig(name, lines)  # noqa: E731
    with patch.dict(ops.SECTION_BUDGETS, {"versions": 400}), patch.object(ops, "_section", no_spare):
        inputs = _inputs(versions=versions)
        pack = ops.build_evidence_pack(inputs)
        assert "version.4.cost_usd" not in pack.figures
        assert "version.0.cost_usd" in pack.figures
        _, dropped = ops.critique(
            ops.parse_findings("n", {"findings": [_f("x", ["version.4.cost_usd"])]})[0],
            inputs, pack,
        )
    assert [d.reason for d in dropped] == ["unknown_figure"]


def test_health_renders_trends_and_noteworthy() -> None:
    pack = ops.build_evidence_pack(_inputs())
    assert "outcome trend: down; cost trend: rising; noteworthy: yes" in pack.text
    quiet = _inputs(health=HealthSummary(1.0, 0, "stable", 0, None, False, []))
    text = ops.build_evidence_pack(quiet).text
    assert "outcome trend: stable; cost trend: unknown; noteworthy: no" in text


@pytest.mark.asyncio
async def test_review_refused_without_message_store(make_agent: Any, mem_fs: dict[str, str]) -> None:
    agent = make_agent()
    agent.message_store = None
    agent._notify_best_effort = AsyncMock()
    assert await trig.handle_review_command(agent, "/review") is True
    assert "messaging is disabled" in agent._notify_best_effort.call_args.args[0]
    assert trig.read_slot(agent.config.memory_dir).get("requested_at") is None
