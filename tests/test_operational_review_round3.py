"""Round-3 review fixes for the operational review critic and trigger."""

from __future__ import annotations

from typing import Any

import pytest

from maestro.deed_ledger import Deed
from maestro.loop import operational_review_trigger as trig
from maestro.pr_owed_act import OwedAct
from maestro.reality_inventory import Problem
from maestro.workflows import operational_review as ops
from tests.test_operational_review_review_fixes import _inputs, _spend
from tests.test_operational_review_review_fixes import agent as agent


def _finding(text: str, *ids: str) -> ops.Finding:
    return ops.Finding(text, tuple(ids), None)


def _judge(inputs: ops.EvidenceInputs, finding: ops.Finding) -> str | None:
    pack = ops.build_evidence_pack(inputs)
    return ops.judge_finding(finding, ops.recompute_figures(inputs), pack)


def test_long_problem_summary_keeps_its_weight_visible() -> None:
    inputs = _inputs(measured_problems=[Problem("audit:check_phantom_escalation_0", "audit", "y" * 160, 7)])
    pack = ops.build_evidence_pack(inputs)
    assert "[problem.0.weight] 7 — audit:check_phantom_escalation_0" in pack.text
    assert _judge(inputs, _finding("weight is 7", "problem.0.weight")) is None


@pytest.mark.parametrize(
    ("over", "text", "fid"),
    [
        ({"spend": _spend()}, "total spend was 0 USD", "spend.total_usd"),
        ({}, "tasks succeed 0 times", "health.success_rate"),
    ],
)
def test_rounded_numeral_far_from_figure_is_unbacked(over: dict[str, Any], text: str, fid: str) -> None:
    inputs = _inputs(**over)
    assert _judge(inputs, _finding(text, fid)) == "unbacked_numeral"


def test_sub_unit_usd_stated_as_whole_is_dropped() -> None:
    from maestro.caller_spend import CallerWindowSpend, SpendReading

    spend = SpendReading(7, 7, 10, 0.4, 0.4 / 7, 0.2,
                         (CallerWindowSpend("propose_plan", "Evolution", 0.51, 3, None),))
    inputs = _inputs(spend=spend)
    assert _judge(inputs, _finding("propose_plan spent 1 USD", "caller.propose_plan.usd")) == "unbacked_numeral"
    assert _judge(inputs, _finding("total spend was 0 USD", "spend.total_usd")) == "unbacked_numeral"


def test_rounded_numeral_near_figure_is_kept() -> None:
    from maestro.caller_spend import CallerWindowSpend, SpendReading

    spend = SpendReading(7, 7, 10, 7.4, 1.0, 0.2, (CallerWindowSpend("p", "E", 7.4, 3, None),))
    assert _judge(_inputs(spend=spend), _finding("spent 7 USD", "spend.total_usd")) is None


def _production_shaped() -> ops.EvidenceInputs:
    detail = "host-closed terminal honored for PR #{n} on branch maestro/evolve/01415e4c82c6; stand-down"
    return _inputs(
        deeds=[Deed("pr_close", 4700 + i, detail.format(n=4700 + i), "2026-11-10T00:00:00Z")
               for i in range(20)],
        owed_acts=[(4800 + i, f"maestro/evolve/01415e4c82{i:02d}", OwedAct.CODE_OWED) for i in range(20)],
    )


def test_unused_budget_carries_to_truncated_sections() -> None:
    pack = ops.build_evidence_pack(_production_shaped())
    assert "more lines truncated]" not in pack.text
    assert pack.text.count(" pr_close PR ") == 20
    assert "- PR 4819 code-owed" in pack.text
    assert "PR PR" not in pack.text
    assert len(pack.text) <= ops.MAX_EVIDENCE_PACK_CHARS


def test_entity_only_for_rendered_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(ops.SECTION_BUDGETS, "owed acts", 120)
    orig = ops._section
    monkeypatch.setattr(ops, "_section", lambda name, lines, spare=0: orig(name, lines))
    inputs = _inputs(owed_acts=[(4800 + i, "b", OwedAct.CODE_OWED) for i in range(20)])
    pack = ops.build_evidence_pack(inputs)
    assert "4800" in pack.entity_ids
    assert "4819" not in pack.entity_ids


def test_rewrite_does_not_double_pr() -> None:
    assert ops.rewrite_hash_refs("PR #12 and #13") == "PR 12 and PR 13"


def test_footer_and_empty_findings_body() -> None:
    post = ops.render_nothing_recomputable(0, None, replied=4)
    assert "lenses returned no findings" in post
    assert "unrecomputable" not in post
    assert "(kept 0, dropped 0)" in post


@pytest.mark.asyncio
async def test_review_with_arguments_is_consumed_with_usage(agent: Any, mem_fs: dict[str, str]) -> None:
    assert await trig.handle_review_command(agent, "/review please") is True
    agent._notify_best_effort.assert_awaited_once()
    assert "Usage" in agent._notify_best_effort.call_args.args[0]
    assert str(agent.config.memory_dir / trig.SLOT_FILENAME) not in mem_fs
    assert await trig.handle_review_command(agent, "   ") is False


