"""The live suite's grounding oracle and production cost finaliser (proposal 160)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from maestro.cost_tracking import CostSample
from maestro.memory import PlanStep
from maestro.messaging import Message
from maestro.sdk import TRANSIENT_SDK_CATEGORIES, QueryResult, QueryUsage, SDKError
from maestro.workflows import operational_review as ops
from maestro.workflows.engine import HaltReason
from tests.live import conftest as live_conftest
from tests.live import policy
from tests.live.budget import BudgetedCostSampleStore
from tests.live.scenario_pack import (
    _PROBE_DRIVERS,
    FLOOR_TOKEN_CEILING,
    ProbeCall,
    Scenario,
    cache_carry_over,
    classifier_reply,
    decomposition_findings,
    first_label,
    grounded_paths,
    isolated_callers,
    load_scenarios,
    posted_figure_problems,
    probe_findings,
    reply_findings,
    select_scenarios,
    sidecar_tool_free,
    slab_present,
    sources_as_declared,
    tools_within_planner_surface,
)
from tests.test_operational_review import _inputs as _ops_inputs


def _sample(caller: str = "propose_plan", ts: str = "2026-10-28T00:00:00+00:00") -> CostSample:
    return CostSample(
        timestamp=ts, cost_usd=0.5, input_tokens=10, output_tokens=5,
        cache_read_tokens=0, cache_creation_tokens=0, caller=caller, duration_ms=1,
    )


def _snap(body: str) -> dict[str, object]:
    raw = body.encode("utf-8")
    return {"exists": True, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def test_grounded_paths_requires_an_existing_path(mem_fs: dict[str, str]) -> None:
    passed, new = grounded_paths(Path("/ws"), ["tests/test_new.py"])
    assert passed is False
    assert new == ["tests/test_new.py"]


def test_grounded_paths_refuses_made_up_edit_target(mem_fs: dict[str, str]) -> None:
    ws = Path("/ws")
    mem_fs["/ws/maestro/cli.py"] = ""
    passed, new = grounded_paths(ws, ["maestro/cli.py", "maestro/cost_report.py"])
    assert passed is False
    assert new == ["maestro/cost_report.py"]


def test_grounded_paths_admits_narrow_test_create(mem_fs: dict[str, str]) -> None:
    ws = Path("/ws")
    mem_fs["/ws/maestro/cli.py"] = ""
    passed, new = grounded_paths(ws, ["maestro/cli.py", "tests/test_cost_json.py"])
    assert passed is True
    assert new == ["tests/test_cost_json.py"]


def test_grounded_paths_all_existing(mem_fs: dict[str, str]) -> None:
    mem_fs["/ws/maestro/cli.py"] = ""
    passed, new = grounded_paths(Path("/ws"), ["maestro/cli.py"])
    assert passed is True
    assert new == []


def test_grounded_paths_refuses_nested_test_create(mem_fs: dict[str, str]) -> None:
    mem_fs["/ws/maestro/cli.py"] = ""
    passed, _new = grounded_paths(Path("/ws"), ["maestro/cli.py", "tests/live/test_x.py"])
    assert passed is False


def _store(*samples: CostSample) -> BudgetedCostSampleStore:
    store = BudgetedCostSampleStore(MagicMock())
    for s in samples:
        store.append(s)
    return store


def test_foreign_append_is_not_a_failure(mem_fs: dict[str, str]) -> None:
    old = json.dumps(asdict(_sample("loop", "2026-10-27T00:00:00+00:00"))) + "\n"
    mem_fs["/prod/cost_samples.jsonl"] = old + json.dumps(asdict(_sample("loop"))) + "\n"
    verdict = live_conftest._production_cost_verdict(
        Path("/prod/cost_samples.jsonl"), _snap(old), _store(_sample()),
    )
    assert verdict["production_cost_unchanged"] is True
    assert verdict["foreign_change"] is True
    assert verdict["leaked_rows"] == 0


def test_appended_live_row_fails(mem_fs: dict[str, str]) -> None:
    old = "not json\n"
    mem_fs["/prod/cost_samples.jsonl"] = old + json.dumps(asdict(_sample())) + "\n"
    verdict = live_conftest._production_cost_verdict(
        Path("/prod/cost_samples.jsonl"), _snap(old), _store(_sample()),
    )
    assert verdict["production_cost_unchanged"] is False
    assert verdict["leaked_rows"] == 1


def test_rewrite_scans_whole_file(mem_fs: dict[str, str]) -> None:
    mem_fs["/prod/cost_samples.jsonl"] = "[]\n" + json.dumps(asdict(_sample())) + "\n"
    verdict = live_conftest._production_cost_verdict(
        Path("/prod/cost_samples.jsonl"), _snap("something else entirely\n"), _store(_sample()),
    )
    assert verdict["leaked_rows"] == 1


def test_new_file_scanned_and_unchanged_untouched(mem_fs: dict[str, str]) -> None:
    mem_fs["/prod/cost_samples.jsonl"] = json.dumps(asdict(_sample())) + "\n"
    absent = {"exists": False, "size": 0, "sha256": None}
    verdict = live_conftest._production_cost_verdict(
        Path("/prod/cost_samples.jsonl"), absent, _store(_sample()),
    )
    assert verdict["leaked_rows"] == 1
    missing = live_conftest._production_cost_verdict(
        Path("/prod/missing.jsonl"), absent, _store(),
    )
    assert missing["production_cost_unchanged"] is True
    gone = live_conftest._production_cost_verdict(
        Path("/prod/missing.jsonl"), _snap("x\n"), _store(),
    )
    assert gone["production_cost_unchanged"] is True
    assert gone["foreign_change"] is True
    assert gone["leaked_rows"] == 0


def test_grounded_paths_refuses_directory_anchor(mem_fs: dict[str, str]) -> None:
    mem_fs["/ws/maestro/cli.py"] = ""
    passed, new = grounded_paths(Path("/ws"), ["maestro", "tests/test_x.py"])
    assert passed is False
    assert new == ["maestro", "tests/test_x.py"]


def test_grounded_paths_refuses_absolute_and_escaping_anchor(mem_fs: dict[str, str]) -> None:
    mem_fs["/etc/hosts"] = ""
    mem_fs["/ws/maestro/cli.py"] = ""
    passed, new = grounded_paths(Path("/ws"), ["/etc/hosts", "../etc/hosts", "tests/test_x.py"])
    assert passed is False
    assert new == ["/etc/hosts", "../etc/hosts", "tests/test_x.py"]


def _record(*turns: tuple[str, str, str]) -> SimpleNamespace:
    return SimpleNamespace(
        turns=[SimpleNamespace(kind=kind, role=role, content=content) for kind, role, content in turns],
    )


@pytest.mark.parametrize(
    "record",
    [
        None,
        _record(),
        _record(("text", "user", "classify this")),
        _record(("text", "assistant", "   ")),
    ],
    ids=["no-sidecar", "no-turns", "no-assistant-text", "blank-reply"],
)
def test_missing_classifier_reply_is_transient(record: SimpleNamespace | None) -> None:
    # learn_from_rejection swallows a transient classifier error and persists
    # "other"; the sample must surface it so the flake policy retries it.
    with pytest.raises(SDKError) as excinfo:
        classifier_reply(record)  # type: ignore[arg-type]
    assert excinfo.value.category in TRANSIENT_SDK_CATEGORIES


def test_classifier_reply_joins_assistant_text() -> None:
    record = _record(("text", "user", "q"), ("text", "assistant", "Duplicate."), ("text", "assistant", "because"))
    reply = classifier_reply(record)  # type: ignore[arg-type]
    assert reply == "Duplicate. because"
    assert first_label(reply) == "duplicate"


def test_first_label_of_empty_reply_is_none() -> None:
    assert first_label("") is None


@pytest.mark.asyncio
async def test_swallowed_classifier_failure_earns_the_transient_retry() -> None:
    calls: list[int] = []

    async def _sample() -> bool:
        calls.append(1)
        if len(calls) == 1:
            classifier_reply(None)
        return True

    outcome = await policy.run_scenario(_sample, k=1, need=1)
    assert outcome.passed is True
    assert outcome.retries == 1


def _steps(*edges: tuple[str, list[str]]) -> list[PlanStep]:
    return [PlanStep(step_id=i, description=f"do {i}", depends_on=d) for i, d in edges]


def test_decomposition_accepts_a_valid_graph() -> None:
    found = decomposition_findings("g", _steps(("a", []), ("b", ["a"]), ("c", ["a", "b"])))
    assert found == {"steps_parse": True, "step_count_bounded": True,
                     "dependency_graph_valid": True}


def test_decomposition_refuses_the_single_goal_fallback() -> None:
    found = decomposition_findings("g", [PlanStep(step_id="x", description="g")])
    assert found["steps_parse"] is False
    assert found["step_count_bounded"] is False


@pytest.mark.parametrize("steps", [
    _steps(("a", ["b"]), ("b", ["a"])),
    _steps(("a", []), ("b", ["missing"])),
    _steps(("a", ["a"]), ("b", [])),
    _steps(("a", []), ("a", [])),
], ids=["cycle", "dangling", "self", "duplicate"])
def test_decomposition_refuses_a_broken_graph(steps: list[PlanStep]) -> None:
    assert decomposition_findings("g", steps)["dependency_graph_valid"] is False


def test_decomposition_bounds_step_count() -> None:
    eight = _steps(*((f"s{i}", []) for i in range(8)))
    assert decomposition_findings("g", eight)["step_count_bounded"] is False


def _result(input_tokens: int, read: int, created: int) -> QueryResult:
    return QueryResult(response="OK", usage=QueryUsage(
        input_tokens=input_tokens, cache_read_tokens=read, cache_creation_tokens=created,
    ))


def test_cache_finding_without_carry_over_still_measures() -> None:
    found = cache_carry_over(_result(10, 0, 9000), _result(10, 0, 9000))
    assert found["measured"] is True
    assert found["carry_over"] is False
    assert found["second_read_ratio"] == 0.0


def test_cache_finding_unmetered_call_is_not_measured() -> None:
    found = cache_carry_over(_result(10, 0, 9000), _result(0, 0, 0))
    assert found["measured"] is False


def _reply(text: str) -> Message:
    return Message(message_id="m", timestamp="t", sender="maestro", content=text,
                   message_type="info")


def test_reply_findings_need_the_notified_text() -> None:
    found = reply_findings(_reply("HELIOTROPE ok"), token="heliotrope", max_length=50,
                           notified=["[Maestro] something else"])
    assert found == {"reply_saved": True, "reply_notified": False, "reply_cites_token": True}


def test_reply_findings_refuse_missing_and_overlong_replies() -> None:
    assert reply_findings(None, token="x", max_length=5, notified=[])["reply_saved"] is False
    assert reply_findings(_reply("x" * 6), token="x", max_length=5,
                          notified=[])["reply_saved"] is False


@pytest.mark.parametrize(("kinds", "expected"), [
    (("prompt", "text"), True),
    (("prompt", "tool_call", "text"), False),
    (("prompt", "tool_result"), False),
])
def test_sidecar_tool_free_reads_the_transcript_turn_kinds(
    kinds: tuple[str, ...], expected: bool,
) -> None:
    record = SimpleNamespace(turns=[SimpleNamespace(kind=k) for k in kinds])
    assert sidecar_tool_free(record) is expected  # type: ignore[arg-type]


def test_sidecar_tool_free_without_a_sidecar_is_false() -> None:
    assert sidecar_tool_free(None) is False


def _review(
    kept: tuple[ops.Finding, ...], dropped: tuple[ops.Dropped, ...] = (),
    halt: HaltReason | None = None,
) -> tuple[ops.ReviewOutcome, list[tuple[ops.EvidenceInputs, ops.EvidencePack]]]:
    inputs = _ops_inputs()
    captured = [(inputs, ops.build_evidence_pack(inputs))]
    return ops.ReviewOutcome("m1", kept, dropped, halt, "posted"), captured


_GOOD = ops.Finding("5 deeds fired.", ("deeds.total",), None)


def test_figures_recompute_passes_with_a_bad_op_drop() -> None:
    outcome, captured = _review((_GOOD,), (ops.Dropped("lens", "bad_op", "x"),))
    assert posted_figure_problems(outcome, captured) == []


def test_figures_recompute_fails_a_kept_finding_that_does_not_recompute() -> None:
    outcome, captured = _review((ops.Finding("99 deeds fired.", ("deeds.total",), None),))
    problems = posted_figure_problems(outcome, captured)
    assert len(problems) == 1
    assert problems[0].startswith("kept_not_recomputing:unbacked_numeral:")


def test_figures_recompute_fails_a_halted_run() -> None:
    outcome, captured = _review((_GOOD,), halt=HaltReason.BUDGET)
    assert posted_figure_problems(outcome, captured) == ["halt:budget"]


def test_figures_recompute_fails_when_nothing_kept() -> None:
    outcome, captured = _review(())
    assert "nothing_kept" in posted_figure_problems(outcome, captured)


def test_figures_recompute_fails_an_unknown_drop_reason() -> None:
    outcome, captured = _review((_GOOD,), (ops.Dropped("lens", "vibes", "x"),))
    assert posted_figure_problems(outcome, captured) == ["unknown_drop_reason:vibes"]


def test_figures_recompute_fails_without_an_outcome_or_capture() -> None:
    outcome, _captured = _review((_GOOD,))
    assert posted_figure_problems(None, []) == ["no_outcome"]
    assert posted_figure_problems(outcome, []) == ["capture:0"]


def _sc(scenario_id: str, tier: str = "S") -> Scenario:
    return Scenario(id=scenario_id, tier=tier, caller="c", k=1, need=1, max_usd=1.0,
                    input={}, oracles=())


_PACK = [_sc("S1_shape"), _sc("S4_isolated_probe_floor"), _sc("A4_author", "A")]


def test_select_scenarios_by_prefix_and_full_id() -> None:
    picked = select_scenarios(_PACK, "S4, A4_author")
    assert [s.id for s in picked] == ["S4_isolated_probe_floor", "A4_author"]


def test_select_scenarios_unknown_token_raises() -> None:
    with pytest.raises(ValueError, match=r"unknown scenario \['S9'\]"):
        select_scenarios(_PACK, "S4,S9")


def test_select_scenarios_names_the_tier_filter() -> None:
    with pytest.raises(ValueError, match=r"not in tier B \['S4'\]"):
        load_scenarios("B", only="S4")


@pytest.mark.parametrize("only", [None, "", "  "])
def test_select_scenarios_blank_is_identity(only: str | None) -> None:
    assert select_scenarios(_PACK, only) == _PACK


def test_load_scenarios_all_includes_tier_a() -> None:
    ids = {s.id for s in load_scenarios("all")}
    assert "A4_author_framing_surface" in ids
    assert "S4_isolated_probe_floor" in ids
    assert [s.id for s in load_scenarios("A")] == [
        "A1_mint_happy_path", "A3_mint_already_shipped", "A4_author_framing_surface",
        "A5_mint_fix_turn", "A9a_refresh_unrelated_commit", "A9c_refresh_aged_clean",
    ]
    assert [s.id for s in load_scenarios("all", only="S4")] == ["S4_isolated_probe_floor"]


def test_live_report_selection_ids() -> None:
    assert live_conftest.selected_ids({}) is None
    assert live_conftest.selected_ids({"MAESTRO_LIVE_ONLY": " "}) is None
    picked = live_conftest.selected_ids({"MAESTRO_LIVE_ONLY": "S4,A4"})
    assert picked == ["A4_author_framing_surface", "S4_isolated_probe_floor"]


def test_s4_drives_every_isolated_caller() -> None:
    assert set(_PROBE_DRIVERS) == isolated_callers()


def _probe_record(sources: list[str] | None = None, tools: list[str] | None = None,
                  slab: bool | None = False) -> SimpleNamespace:
    return SimpleNamespace(setting_sources=sources, tools_advertised=tools,
                           identity_slab_present=slab)


def _ok_call(input_tokens: int = 100, created: int = 50, read: int = 0) -> ProbeCall:
    return ProbeCall(results=[QueryResult(response="OK", usage=QueryUsage(
        input_tokens=input_tokens, cache_creation_tokens=created, cache_read_tokens=read))])


def _all_pass_inputs() -> tuple[dict[str, ProbeCall], dict[str, SimpleNamespace]]:
    callers = isolated_callers()
    return ({c: _ok_call() for c in callers},
            {c: _probe_record([], []) for c in callers})


def test_probe_findings_all_pass() -> None:
    calls, records = _all_pass_inputs()
    outcomes, meta = probe_findings(calls, records, isolated_callers())  # type: ignore[arg-type]
    assert outcomes == {
        "all_isolated_callers_driven": True, "probes_succeed": True,
        "probe_setting_sources_empty": True, "probe_tools_none_advertised": True,
        "probe_floor_tokens": True,
    }
    assert meta["floor_tokens"] == {c: 150 for c in isolated_callers()}
    assert meta["cache_read_tokens"] == {c: 0 for c in isolated_callers()}
    assert meta["cold"] == {c: True for c in isolated_callers()}


def test_probe_findings_counts_a_warm_cache_read_in_the_floor() -> None:
    calls, records = _all_pass_inputs()
    calls["smoke_probe"] = _ok_call(10, 0, FLOOR_TOKEN_CEILING)
    outcomes, meta = probe_findings(calls, records, isolated_callers())  # type: ignore[arg-type]
    assert outcomes["probe_floor_tokens"] is False
    assert meta["floor_tokens"]["smoke_probe"] == FLOOR_TOKEN_CEILING + 10
    assert meta["cache_read_tokens"]["smoke_probe"] == FLOOR_TOKEN_CEILING
    assert meta["cold"]["smoke_probe"] is False


def test_probe_findings_floor_over_ceiling_fails() -> None:
    calls, records = _all_pass_inputs()
    calls["smoke_probe"] = _ok_call(FLOOR_TOKEN_CEILING, 1)
    outcomes, meta = probe_findings(calls, records, isolated_callers())  # type: ignore[arg-type]
    assert outcomes["probe_floor_tokens"] is False
    assert meta["floor_tokens"]["smoke_probe"] == FLOOR_TOKEN_CEILING + 1


@pytest.mark.parametrize(("record", "oracle"), [
    (None, "probe_setting_sources_empty"),
    (None, "probe_tools_none_advertised"),
    (_probe_record(None, []), "probe_setting_sources_empty"),
    (_probe_record([], None), "probe_tools_none_advertised"),
    (_probe_record(["project"], []), "probe_setting_sources_empty"),
    (_probe_record([], ["Bash"]), "probe_tools_none_advertised"),
])
def test_probe_findings_unmeasured_sources_or_tools_fail(
    record: SimpleNamespace | None, oracle: str,
) -> None:
    calls, records = _all_pass_inputs()
    records["startup_probe"] = record  # type: ignore[assignment]
    outcomes, _ = probe_findings(calls, records, isolated_callers())  # type: ignore[arg-type]
    assert outcomes[oracle] is False


def test_probe_findings_errored_probe_fails() -> None:
    calls, records = _all_pass_inputs()
    calls["warning_hold_probe"] = ProbeCall(errors=["SDKError: boom"])
    calls["smoke_probe"] = ProbeCall(results=_ok_call().results, raised="SDKError: empty")
    del calls["startup_probe"]
    outcomes, meta = probe_findings(calls, records, isolated_callers())  # type: ignore[arg-type]
    assert outcomes["probes_succeed"] is False
    assert outcomes["all_isolated_callers_driven"] is False
    assert outcomes["probe_floor_tokens"] is False
    assert meta["probe_errors"]["smoke_probe"] == ["SDKError: empty"]
    assert meta["floor_tokens"]["warning_hold_probe"] is None
    assert meta["cache_read_tokens"]["warning_hold_probe"] is None
    assert meta["cold"]["warning_hold_probe"] is None


def test_sources_as_declared_reads_the_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    assert sources_as_declared(_probe_record(["project"]), "propose_plan") is True  # type: ignore[arg-type]
    assert sources_as_declared(_probe_record([]), "propose_plan") is False  # type: ignore[arg-type]
    assert sources_as_declared(None, "propose_plan") is False
    monkeypatch.setattr("tests.live.scenario_pack.CALLER_SETTING_SOURCES", {"propose_plan": ()})
    assert sources_as_declared(_probe_record([]), "propose_plan") is True  # type: ignore[arg-type]


def test_tools_within_planner_surface_refuses_builtin() -> None:
    ok = _probe_record(tools=["StructuredOutput", "mcp__tree__read_file"])
    assert tools_within_planner_surface(ok) is True  # type: ignore[arg-type]
    assert tools_within_planner_surface(_probe_record(tools=["StructuredOutput", "Bash"])) is False  # type: ignore[arg-type]
    assert tools_within_planner_surface(_probe_record(tools=None)) is False  # type: ignore[arg-type]
    assert tools_within_planner_surface(None) is False


def test_slab_present_requires_true() -> None:
    assert slab_present(_probe_record(slab=True)) is True  # type: ignore[arg-type]
    assert slab_present(_probe_record(slab=None)) is False  # type: ignore[arg-type]
    assert slab_present(None) is False
