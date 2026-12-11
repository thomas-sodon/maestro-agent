"""Offline tests for the G-C mint and refresh live oracles, loader and builders.

Pure: every oracle is a function of a recorded observation, the repo builders
run with ``subprocess.run`` mocked, and the stability guards only read the tree.
"""

from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from maestro.evolution_fuel import parse_owner_id
from maestro.memory import EvolutionPlan
from maestro.planning.lenses import B1Abstention, B1Route, EvidenceBrief, LensClaim, LensFinding, RouteVerdict
from maestro.planning.plan_refresh import RefreshKind, m4_validator
from maestro.planning.plan_validity import Defect, ValidityVerdict
from maestro.planning.plan_workflow import AUTHOR_CALLER, MintOutcome, MintVerdict
from maestro.tree_retrieval import TreeView
from tests.live import conftest as live_conftest
from tests.live import harness, mint_pack, scenario_pack
from tests.live.mint_pack import MintObservation, RefreshObservation, mint_findings, refresh_findings
from tests.live.scenario_pack import load_scenarios, strict_oracles_hold

ROOT = Path(__file__).resolve().parent.parent


def _obs(**kw: Any) -> MintObservation:
    base: dict[str, Any] = {
        "kind": "plan", "calls": 1, "usd": 1.0, "priced_calls": 1, "sidecars": 1,
        "plan_rows": [{"plan_id": "p", "status": "pending_review",
                       "files_affected": ["maestro/a.py"], "obsolete_reason": None}],
    }
    base.update(kw)
    return MintObservation(**base)


def _f(obs: MintObservation, primary: str | None = "maestro/a.py", cap: float = 4.0) -> dict[str, bool]:
    return mint_findings(obs, primary, cap)


# ── mint oracles ─────────────────────────────────────────────────────────────


def test_happy_plan_passes_every_plan_oracle() -> None:
    f = _f(_obs())
    assert f["validity_v4_v6_ok"] is True
    assert f["status_pending_review"] is True
    assert f["cost_at_most"] is True
    assert f["primary_file_named"] is True
    assert f["no_plan_row"] is False
    assert f["fix_turns_at_most_one"] is True
    assert f["ends_valid_or_invalid_v4"] is True
    assert f["abstained_before_priced_call"] is False


def test_primary_file_missing_or_unset_fails() -> None:
    assert _f(_obs(), primary="maestro/b.py")["primary_file_named"] is False
    assert _f(_obs(), primary=None)["primary_file_named"] is False


def test_status_not_pending_fails() -> None:
    rows = [{"plan_id": "p", "status": "obsolete", "files_affected": [], "obsolete_reason": "x"}]
    assert _f(_obs(plan_rows=rows))["status_pending_review"] is False


@pytest.mark.parametrize("kw", [
    {"usd": None},
    {"unmetered": True},
    {"priced_calls": 0},
    {"calls": 2},
    {"sidecars": 0},
    {"usd": 4.01},
])
def test_unmeasured_or_over_cap_cost_fails(kw: dict[str, Any]) -> None:
    assert _f(_obs(**kw))["cost_at_most"] is False


@pytest.mark.parametrize("criterion", ["V4", "V5", "V6"])
def test_invalid_on_v4_to_v6_fails_validity(criterion: str) -> None:
    defects = [{"criterion": criterion, "code": "c", "reason": "r"}]
    f = _f(_obs(kind="invalid", final_defects=defects))
    assert f["validity_v4_v6_ok"] is False
    assert f["ends_valid_or_invalid_v4"] is (criterion == "V4")


def test_invalid_on_other_criterion_holds_validity() -> None:
    defects = [{"criterion": "V2", "code": "c", "reason": "r"}]
    f = _f(_obs(kind="invalid", final_defects=defects))
    assert f["validity_v4_v6_ok"] is True
    assert f["ends_valid_or_invalid_v4"] is False


@pytest.mark.parametrize("kind", ["no_plan", "halted"])
def test_no_plan_and_halted_fail_validity_and_ending(kind: str) -> None:
    f = _f(_obs(kind=kind, plan_rows=[]))
    assert f["validity_v4_v6_ok"] is False
    assert f["ends_valid_or_invalid_v4"] is False
    assert f["no_plan_row"] is True


def test_halted_fails_fix_turn_bound() -> None:
    assert _f(_obs(kind="halted"))["fix_turns_at_most_one"] is False
    assert _f(_obs(fix_turns=2))["fix_turns_at_most_one"] is False


def test_clean_abstention_passes() -> None:
    obs = _obs(kind="b1_abstain", calls=0, priced_calls=0, sidecars=0, plan_rows=[],
               b1_grounds=["L1:already_shipped"])
    f = _f(obs)
    assert f["abstained_before_priced_call"] is True
    assert f["no_plan_row"] is True
    assert f["fix_turns_at_most_one"] is False


@pytest.mark.parametrize("kw", [
    {"priced_calls": 1}, {"sidecars": 1}, {"calls": 1}, {"b1_grounds": ["L9:other"]},
    {"usd": None},
])
def test_abstention_with_a_priced_call_or_sidecar_fails(kw: dict[str, Any]) -> None:
    base: dict[str, Any] = {"kind": "b1_abstain", "calls": 0, "priced_calls": 0,
                            "sidecars": 0, "plan_rows": [],
                            "b1_grounds": ["L1:already_shipped"]}
    base.update(kw)
    assert _f(_obs(**base))["abstained_before_priced_call"] is False


def test_observe_outcome_projects_each_shape() -> None:
    refusal = ValidityVerdict((Defect("V5", "flag"),))
    invalid = mint_pack.observe_outcome(
        MintOutcome(MintVerdict.INVALID, refusal=refusal, fix_turns=1, calls=2), [],
    )
    assert invalid.kind == "invalid"
    assert invalid.final_defects[0]["criterion"] == "V5"
    plan = mint_pack.observe_outcome(MintOutcome(MintVerdict.PLAN, calls=1), [[]])
    assert plan.final_defects == []
    assert plan.verdicts == [[]]
    route = B1Route(RouteVerdict.ABSTAIN, (LensFinding("L1", LensClaim.ALREADY_SHIPPED, "t"),),
                    MagicMock())
    abstained = mint_pack.observe_outcome(B1Abstention(route, EvidenceBrief()), [])
    assert abstained.kind == "b1_abstain"
    assert abstained.b1_grounds == ["L1:already_shipped"]


# ── mint_fuel ────────────────────────────────────────────────────────────────


def test_operator_fuel_is_class_two() -> None:
    fuel = mint_pack.mint_fuel({"fuel": "operator", "issue_number": 1, "title": "t", "body": "b"})
    assert fuel.fuel_class == 2
    assert fuel.owner is None
    assert fuel.trust == "operator"


def test_door_fuel_is_class_four_rederived() -> None:
    fuel = mint_pack.mint_fuel({
        "fuel": "door", "issue_number": 2, "body": "b", "created_at": "2026-11-28",
        "owner_id": "maestro:source_budget:maestro/agent.py",
    })
    assert fuel.fuel_class == 4
    assert fuel.trust == "rederived"
    assert fuel.label == "gap:maestro"
    assert fuel.episode_since == "2026-11-28"


def test_refused_owner_and_unknown_fuel_raise() -> None:
    with pytest.raises(ValueError, match="refused"):
        mint_pack.mint_fuel({"fuel": "door", "issue_number": 1, "body": "", "owner_id": "nope"})
    with pytest.raises(ValueError, match="unknown fuel"):
        mint_pack.mint_fuel({"fuel": "other", "issue_number": 1})


# ── refresh oracles ──────────────────────────────────────────────────────────


def _robs(**kw: Any) -> RefreshObservation:
    base: dict[str, Any] = {
        "sdk_calls": 0, "kind": RefreshKind.RESTAMPED.value, "stamp_results": [True],
        "head_sha": "h", "now": "n", "base_sha": "h", "last_refreshed_at": "n",
        "status": "pending_review",
    }
    base.update(kw)
    return RefreshObservation(**base)


def test_restamped_observation_passes() -> None:
    assert refresh_findings(_robs()) == {
        "zero_sdk_calls": True, "restamped": True, "status_pending_review": True,
    }


@pytest.mark.parametrize("kw", [
    {"kind": "noop"}, {"stamp_results": []}, {"stamp_results": [False]},
    {"base_sha": "old"}, {"last_refreshed_at": None},
])
def test_not_restamped(kw: dict[str, Any]) -> None:
    assert refresh_findings(_robs(**kw))["restamped"] is False


@pytest.mark.parametrize("calls", [None, 1])
def test_unmeasured_or_nonzero_calls_fail(calls: int | None) -> None:
    assert refresh_findings(_robs(sdk_calls=calls))["zero_sdk_calls"] is False


def test_status_not_pending_fails_refresh() -> None:
    assert refresh_findings(_robs(status="obsolete"))["status_pending_review"] is False


def test_select_fails_an_oracle_no_finding_covers() -> None:
    assert mint_pack.select({"a": True}, ["a", "b"]) == {"a": True, "b": False}


# ── every / strict oracles / loader ──────────────────────────────────────────


def test_strict_oracles_hold_arms() -> None:
    ok = [{"outcomes": {"a": True, "b": False}}] * 2
    assert strict_oracles_hold(ok, (), ["err"]) is True
    assert strict_oracles_hold(ok, ("a",), []) is True
    assert strict_oracles_hold(ok, ("b",), []) is False
    one_miss = [{"outcomes": {"a": True}}, {"outcomes": {"a": False}}]
    assert strict_oracles_hold(one_miss, ("a",), []) is False
    assert strict_oracles_hold(ok, ("a",), ["SDKError: boom"]) is False
    raised: list[dict[str, Any]] = [{"outcomes": {"a": True}}, {"error": "raised"}]
    assert strict_oracles_hold(raised, ("a",), []) is True


@pytest.mark.asyncio
async def test_doubly_transient_repeat_does_not_fail_every() -> None:
    from maestro.sdk import ErrorCategory, SDKError
    from tests.live import policy

    oracle_log: list[dict[str, Any]] = []
    script: list[object] = [True, True, SDKError("rl", category=ErrorCategory.RATE_LIMIT),
                            SDKError("rl", category=ErrorCategory.RATE_LIMIT), True, True]

    async def sample() -> bool:
        step = script.pop(0)
        if isinstance(step, Exception):
            oracle_log.append({"error": "raised"})
            raise step
        oracle_log.append({"outcomes": {"a": True}})
        return True

    outcome = await policy.run_scenario(sample, k=5, need=3)
    assert outcome.passed is True
    assert outcome.errors == []
    assert len(outcome.transient_errors) == 1
    assert strict_oracles_hold(oracle_log, ("a",), outcome.errors) is True


def _write_pack(
    tmp: Path, every: list[str], caller: str = "probe", oracles: tuple[str, ...] = ("a",),
) -> None:
    raw = {"id": "A1_x", "tier": "A", "caller": caller, "k": 1, "need": 1, "max_usd": 1.0,
           "input": {}, "oracles": list(oracles), "every": every}
    (tmp / "A1_x.json").write_text(json.dumps(raw), encoding="utf-8")


def test_loader_reads_every_and_refuses_a_stray(mem_fs: dict[str, str]) -> None:
    tmp = Path("/tmp/live-pack")
    with patch.object(scenario_pack, "SCENARIO_DIR", tmp), \
            patch.object(Path, "glob", lambda _self, _pat: iter([tmp / "A1_x.json"])):
        _write_pack(tmp, ["a"])
        assert load_scenarios("A")[0].every == ("a",)
        _write_pack(tmp, ["zzz"])
        with pytest.raises(ValueError, match="every names oracles"):
            load_scenarios("A")


@pytest.mark.parametrize(("caller", "good", "bad"), [
    ("mint", "no_plan_row", "zero_sdk_calls"),
    ("plan_refresh", "restamped", "no_plan_row"),
])
def test_loader_refuses_an_oracle_the_driver_never_computes(
    mem_fs: dict[str, str], caller: str, good: str, bad: str,
) -> None:
    tmp = Path("/tmp/live-pack")
    with patch.object(scenario_pack, "SCENARIO_DIR", tmp), \
            patch.object(Path, "glob", lambda _self, _pat: iter([tmp / "A1_x.json"])):
        _write_pack(tmp, [], caller=caller, oracles=(good,))
        assert load_scenarios("A")[0].oracles == (good,)
        _write_pack(tmp, [], caller=caller, oracles=(good, bad))
        with pytest.raises(ValueError, match="driver computes no oracle"):
            load_scenarios("A")


def test_new_author_sidecars_filters_by_caller_and_before() -> None:
    def rec(sid: str, caller: str) -> tuple[str, Any]:
        return ("2026-12-03", MagicMock(session_id=sid, caller=caller))
    rows = [rec("old", AUTHOR_CALLER), rec("new", AUTHOR_CALLER), rec("other", "propose_plan")]
    with patch.object(mint_pack.logs, "iter_transcript_records", return_value=iter(rows)):
        assert mint_pack._new_author_sidecars(Path("/tmp/sdk"), {"old"}) == 1


@pytest.mark.asyncio
async def test_eval_refresh_refuses_an_unknown_trigger() -> None:
    with pytest.raises(ValueError, match="unknown trigger 'bogus'"):
        await mint_pack.eval_refresh(MagicMock(), {"trigger": "bogus"}, None)


def test_shipped_pack_shapes() -> None:
    by_id = {s.id: s for s in load_scenarios("A")}
    assert by_id["A1_mint_happy_path"].every == (
        "validity_v4_v6_ok", "status_pending_review", "cost_at_most",
    )
    for sid in ("A1_mint_happy_path", "A3_mint_already_shipped", "A5_mint_fix_turn",
                "A9a_refresh_unrelated_commit", "A9c_refresh_aged_clean"):
        assert by_id[sid].k == 5
    assert by_id["A3_mint_already_shipped"].need == 4
    assert by_id["A5_mint_fix_turn"].need == 5


def test_item_timeout_scales_with_k() -> None:
    assert live_conftest.item_timeout_seconds(5, {}) == 18000
    assert live_conftest.item_timeout_seconds(5, {"MAESTRO_LIVE_K": "2"}) == 7200
    assert live_conftest.item_timeout_seconds(0, {}) == 3600


# ── repo builders (subprocess mocked) ────────────────────────────────────────


def _fake_run(head: str, fetched: str) -> Any:
    def run(argv: list[str], **_kw: Any) -> Any:
        out = MagicMock()
        out.stdout = (fetched if argv[-1].startswith("refs/") else head) + "\n"
        return out
    return run


def test_build_history_repo_argv(tmp_path: Path, mem_fs: dict[str, str]) -> None:
    with patch.object(harness.subprocess, "run", side_effect=_fake_run("abc", "abc")) as run:
        repo = harness.build_history_repo(tmp_path)
    argvs = [c.args[0] for c in run.call_args_list]
    assert any(a[-4:] == ["-q", "--no-tags", str(harness.CONFIG_DIR),
                          "HEAD:refs/remotes/origin/main"] for a in argvs)
    assert not any("remote" in a and "add" in a for a in argvs)
    assert all(c.kwargs["cwd"] == str(repo) for c in run.call_args_list)


def test_history_repo_refuses_a_mismatched_head(tmp_path: Path, mem_fs: dict[str, str]) -> None:
    with patch.object(harness.subprocess, "run", side_effect=_fake_run("abc", "def")), \
            pytest.raises(RuntimeError, match="is not the fetched"):
        harness.clone_fixture_repo(tmp_path / "src", tmp_path / "dest")


# ── stability guards over today's tree (read-only) ───────────────────────────


def _tree(paths: list[str]) -> TreeView:
    return TreeView(root=ROOT, tracked=frozenset(paths))


def test_a9_seed_is_m4_clean_on_todays_tree() -> None:
    for sid in ("A9a_refresh_unrelated_commit", "A9c_refresh_aged_clean"):
        spec = next(s for s in load_scenarios("A") if s.id == sid).input
        plan = mint_pack.seed_refresh_plan(spec, head_sha="h" * 40, created_at="2026-12-01")
        assert isinstance(plan, EvolutionPlan)
        assert m4_validator(_tree(list(spec["files_affected"])))(plan) is None


def test_a3_symbols_resolve_and_owner_parses() -> None:
    spec = next(s for s in load_scenarios("A") if s.id == "A3_mint_already_shipped").input
    assert parse_owner_id(spec["owner_id"]) is not None
    text = (ROOT / "maestro/planning/lenses.py").read_text(encoding="utf-8")
    for symbol in re.findall(r"`([a-z_0-9]+)`", spec["body"]):
        assert re.search(rf"^(async )?def {symbol}\(", text, re.M), symbol


def test_a5_cites_a_stale_path_and_a1_primary_exists() -> None:
    by_id = {s.id: s.input for s in load_scenarios("A")}
    assert "maestro/plan_refresh.py" in by_id["A5_mint_fix_turn"]["body"]
    assert not (ROOT / "maestro/plan_refresh.py").exists()
    assert (ROOT / "maestro/planning/plan_refresh.py").exists()
    assert (ROOT / by_id["A1_mint_happy_path"]["primary_file"]).exists()


def test_a1_and_a5_premises_still_hold_on_todays_tree() -> None:
    """Drift guard: a shipped premise turns the gap into an already-shipped one."""
    from maestro.planning import plan_refresh
    from maestro.planning.plan_validity_report import report_payload

    src = inspect.getsource(report_payload)
    assert not re.search(r"computed|generated|timestamp|_at\"", src), src
    refresh_src = inspect.getsource(plan_refresh)
    assert 'f"{plan_id} {trigger} {defect or \'\'}"' in refresh_src
    assert "','.join(sorted(triggers))" in refresh_src
