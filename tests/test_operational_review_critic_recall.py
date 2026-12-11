"""Critic recall and pack-fidelity fixes for ``operational_review`` (proposal 170)."""

from __future__ import annotations

import dataclasses
from typing import Any

from maestro.deed_ledger import Deed
from maestro.pr_owed_act import OwedAct
from maestro.workflows import operational_review as ops
from tests.test_operational_review import _inputs, _version


def _judge(text: str, ids: list[str], inputs: ops.EvidenceInputs) -> str | None:
    pack = ops.build_evidence_pack(inputs)
    return ops.judge_finding(ops.Finding(text, tuple(ids), None), ops.recompute_figures(inputs), pack)


def _owed_inputs() -> ops.EvidenceInputs:
    return _inputs(
        owed_acts=[(4801, "maestro/evolve/01415e4c82c6", OwedAct.CODE_OWED)],
        deeds=[Deed("closed", 4700, "closed", "2026-11-10T00:00:00Z")],
    )


def test_quoted_branch_head_is_not_an_unbacked_numeral() -> None:
    text = "PR 4801 on maestro/evolve/01415e4c82c6 owes code"
    assert _judge(text, [], _owed_inputs()) is None


def test_quoted_deed_date_is_not_an_unbacked_numeral() -> None:
    assert _judge("PR 4700 was closed on 2026-11-10", [], _owed_inputs()) is None


def test_unrendered_number_still_dropped() -> None:
    assert _judge("PR 4801 owes 77 fixes", [], _owed_inputs()) == "unbacked_numeral"


def test_prompt_names_pr_and_verbatim_rule() -> None:
    from maestro.prompts import operational_review as prompts

    assert "Name a PR only as PR N" in prompts._FINDING_RULES


def test_half_rounds_up() -> None:
    assert ops._backs(13.0, [(12.5, False)]) is True
    assert ops._backs(12.0, [(12.5, False)]) is False


def test_clipped_value_backs_nothing() -> None:
    fig = ops.Figure("version.0.tasks_succeeded", 123.0, "t")
    clipped = "[version.0.cost_usd] t: 1; [version.0.tasks_succeeded] tasks succeeded: 1"
    assert ops._rendered_whole(fig, clipped) is False
    assert ops._rendered_whole(fig, clipped + "23") is True


def test_title_rewritten_before_cut() -> None:
    title = ("#4701 " * 10)[:60]
    v = dataclasses.replace(_version(0), plan_title=title, window_tasks_succeeded=123)
    pack = ops.build_evidence_pack(_inputs(versions=[v]))
    assert "version.0.tasks_succeeded" in pack.figures
    assert "[version.0.tasks_succeeded] tasks succeeded: 123" in pack.text


def test_spend_in_days_is_an_unbacked_numeral() -> None:
    inputs = _inputs()
    total = ops._fmt(ops.recompute_figures(inputs)["spend.total_usd"])
    text = f"spend over the last 7 days was {total} USD"
    assert _judge(text, ["spend.total_usd"], inputs) == "unbacked_numeral"


def test_spend_window_cited_as_figure_is_kept() -> None:
    inputs = _inputs()
    total = ops._fmt(ops.recompute_figures(inputs)["spend.total_usd"])
    text = f"spend over the last 10 iterations was {total} USD"
    assert _judge(text, ["spend.total_usd", "window.iterations"], inputs) is None


def test_version_title_digits_quoted_verbatim_are_kept() -> None:
    v = dataclasses.replace(_version(0), plan_title="proposal 170 step 2")
    inputs = _inputs(versions=[v])
    assert _judge("proposal 170 step 2 shipped", [], inputs) is None
    assert _judge("proposal 171 shipped", [], inputs) == "unbacked_numeral"


def test_bare_numeral_label_fragment_does_not_back_other_numerals() -> None:
    v = dataclasses.replace(_version(0), plan_title="feat(x): 4")
    inputs = _inputs(versions=[v])
    assert _judge("spend was 44 USD", [], inputs) == "unbacked_numeral"


def test_prompt_states_nary_operands_and_citation_rules() -> None:
    from maestro.prompts import operational_review as prompts

    rules = prompts._FINDING_RULES
    assert "(a + ... + y) / z" in rules
    assert "the window.* figures for the window" in rules
    assert "never in days" in rules
    assert "at most one computed number" in rules
    schema: Any = prompts._FINDING_SCHEMA
    derived = schema["properties"]["derived"]["anyOf"][1]["properties"]
    assert "(a + ... + y) / z" in derived["op"]["description"]
    assert "denominator" in derived["operands"]["description"]
