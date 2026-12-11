"""Tests for ``scripts/live_compare.py``, the offline live-report comparator.

It backs ``/quality-gates live:<tier>``: an agent may read a finished live
report but never run the suite, so every verdict here must come from files a
human's ``scripts/live-check.sh`` run already wrote.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "live_compare.py"
_REPORT = "/fake/live/20261110T000000Z/report.json"
_BASELINES = "/fake/baselines.json"
_RUN = {"model": "m", "cli_version": "1", "billing": "oauth", "config_fingerprint": "f"}


def _load() -> Any:
    spec = importlib.util.spec_from_file_location("live_compare_script", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def lc() -> Any:
    return _load()


def _scenario(tier: str, passes: int, passed: bool = True, k: int = 3) -> dict[str, Any]:
    return {"tier": tier, "k": k, "passes": passes, "passed": passed,
            "retries": 0, "rerun": False, "usd": 1.0}


def _seed(mem_fs: dict[str, str], scenarios: dict[str, Any], *, sidecar: str | None = None,
          report_extra: dict[str, Any] | None = None) -> None:
    report = {**_RUN, "git_dirty": "0", "scenarios": scenarios,
              "production_cost": {"production_cost_unchanged": True}, **(report_extra or {})}
    text = json.dumps(report)
    mem_fs[_REPORT] = text
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    mem_fs[_REPORT + ".sha256"] = f"{digest}  report.json\n" if sidecar is None else sidecar
    mem_fs[_BASELINES] = json.dumps({"version": 1, "run": _RUN, "baselines": {
        "S1": _scenario("S", 3), "B1": _scenario("B", 3)}})


def test_compare_scenario_statuses(lc: Any) -> None:
    base = _scenario("S", 3)
    assert lc.compare_scenario(None, base) == "NEW"
    assert lc.compare_scenario(None, _scenario("S", 0, passed=False)) == "NEW-FAILED"
    assert lc.compare_scenario(base, None) == "MISSING"
    assert lc.compare_scenario(base, _scenario("S", 1, passed=False)) == "REGRESSED"
    assert lc.compare_scenario(base, _scenario("S", 2)) == "DEGRADED"
    assert lc.compare_scenario(base, _scenario("S", 3)) == "MATCH"


def test_a_full_pass_at_a_smaller_k_still_matches(lc: Any) -> None:
    assert lc.compare_scenario(_scenario("S", 3), _scenario("S", 1, k=1)) == "MATCH"


def test_a_lower_pass_rate_at_a_larger_k_is_degraded(lc: Any) -> None:
    assert lc.compare_scenario(_scenario("S", 3), _scenario("S", 3, k=5)) == "DEGRADED"


def test_a_missing_k_falls_back_to_raw_counts(lc: Any) -> None:
    got = {"tier": "S", "passes": 2, "passed": True}
    assert lc.compare_scenario(_scenario("S", 3), got) == "DEGRADED"


def test_main_flags_a_k_mismatch_as_drift(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {"S1": _scenario("S", 1, k=1)})
    assert lc.main([_REPORT, "--tier", "S", "--baselines", _BASELINES]) == 0
    out = capsys.readouterr().out
    assert "drift: S1: k baseline 3 -> report 1" in out
    assert out.splitlines()[-1] == "LIVE S: MATCH"


def test_a_baseline_that_failed_is_not_regressed_by_another_failure(lc: Any) -> None:
    base = _scenario("S", 0, passed=False)
    assert lc.compare_scenario(base, _scenario("S", 0, passed=False)) == "MATCH"


def test_verdict_takes_the_worst_status(lc: Any) -> None:
    assert lc.verdict({"a": "MATCH", "b": "NEW"}, True) == "MATCH"
    assert lc.verdict({"a": "MATCH", "b": "DEGRADED"}, True) == "DEGRADED"
    assert lc.verdict({"a": "MISSING", "b": "DEGRADED"}, True) == "INCOMPLETE"
    assert lc.verdict({"a": "MISSING", "b": "REGRESSED"}, True) == "REGRESSED"
    assert lc.verdict({}, True) == "INCOMPLETE"


def test_a_failing_new_scenario_is_not_a_match(lc: Any) -> None:
    assert lc.verdict({"a": "MATCH", "b": "NEW-FAILED"}, True) == "REGRESSED"


def test_main_fails_a_run_whose_only_miss_is_a_new_scenario(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    """A scenario not yet in baselines.json (e.g. budget-exhausted) still counts."""
    _seed(mem_fs, {"S1": _scenario("S", 3), "S9": _scenario("S", 0, passed=False)})
    assert lc.main([_REPORT, "--tier", "S", "--baselines", _BASELINES]) == 1
    out = capsys.readouterr().out
    assert "NEW-FAILED S9" in out
    assert out.splitlines()[-1] == "LIVE S: REGRESSED"


def test_a_bad_hash_regresses_even_a_matching_report(lc: Any) -> None:
    assert lc.verdict({"a": "MATCH"}, False) == "REGRESSED"


def test_context_drift_names_each_difference(lc: Any) -> None:
    report = {**_RUN, "model": "other", "git_dirty": "1",
              "production_cost": {"production_cost_unchanged": False}}
    drift = lc.context_drift(_RUN, report)
    assert drift[0] == "model: baseline 'm' -> report 'other'"
    assert drift[1] == "git_dirty: the report ran on a dirty tree"
    assert drift[2].startswith("production_cost:")
    assert len(drift) == 3


def test_context_drift_is_empty_for_a_like_for_like_run(lc: Any) -> None:
    report = {**_RUN, "git_dirty": "0", "production_cost": {"production_cost_unchanged": True}}
    assert lc.context_drift(_RUN, report) == []


def test_missing_production_cost_verdict_counts_as_drift(lc: Any) -> None:
    drift = lc.context_drift(_RUN, {**_RUN, "git_dirty": "0"})
    assert len(drift) == 1
    assert drift[0].startswith("production_cost:")


def test_hash_ok_accepts_a_matching_sidecar(lc: Any, mem_fs: dict[str, str]) -> None:
    _seed(mem_fs, {})
    assert lc.hash_ok(Path(_REPORT)) is True


def test_hash_ok_rejects_a_mismatch(lc: Any, mem_fs: dict[str, str]) -> None:
    _seed(mem_fs, {}, sidecar="0" * 64 + "  report.json\n")
    assert lc.hash_ok(Path(_REPORT)) is False


def test_hash_ok_rejects_an_empty_sidecar(lc: Any, mem_fs: dict[str, str]) -> None:
    _seed(mem_fs, {}, sidecar="")
    assert lc.hash_ok(Path(_REPORT)) is False


def test_hash_ok_rejects_a_missing_sidecar(lc: Any, mem_fs: dict[str, str]) -> None:
    _seed(mem_fs, {})
    del mem_fs[_REPORT + ".sha256"]
    assert lc.hash_ok(Path(_REPORT)) is False


def test_main_matches_and_filters_by_tier(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {"S1": _scenario("S", 3), "B1": _scenario("B", 3)})
    assert lc.main([_REPORT, "--tier", "S", "--baselines", _BASELINES]) == 0
    out = capsys.readouterr().out
    assert "MATCH     S1" in out
    assert "B1" not in out
    assert out.splitlines()[-1] == "LIVE S: MATCH"


def test_main_reports_a_regression_and_a_new_scenario(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {"S1": _scenario("S", 1, passed=False), "B1": _scenario("B", 3),
                   "B9": _scenario("B", 3)})
    assert lc.main([_REPORT, "--baselines", _BASELINES]) == 1
    out = capsys.readouterr().out
    assert "REGRESSED S1" in out
    assert "NEW       B9" in out
    assert out.splitlines()[-1] == "LIVE all: REGRESSED"


def test_main_reports_a_missing_scenario_as_incomplete(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {"S1": _scenario("S", 3)}, report_extra={"model": "other"})
    assert lc.main([_REPORT, "--baselines", _BASELINES]) == 1
    out = capsys.readouterr().out
    assert "MISSING   B1: passes -/- (baseline 3/3)" in out
    assert "drift: model: baseline 'm' -> report 'other'" in out
    assert out.splitlines()[-1] == "LIVE all: INCOMPLETE"


def test_main_exits_2_on_an_unreadable_report(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    """A read error is not a verdict: exit 2, never the 1 a negative verdict uses."""
    mem_fs[_REPORT] = "{not json"
    with pytest.raises(SystemExit) as raised:
        lc.main([_REPORT, "--baselines", _BASELINES])
    assert raised.value.code == 2
    assert capsys.readouterr().err.startswith(f"live_compare: cannot read {_REPORT}")


def test_main_exits_2_when_the_report_is_not_an_object(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {})
    mem_fs[_REPORT] = "[]"
    with pytest.raises(SystemExit) as raised:
        lc.main([_REPORT, "--baselines", _BASELINES])
    assert raised.value.code == 2
    assert "expected a JSON object, got list" in capsys.readouterr().err


def test_a_tierless_budget_stop_is_kept_under_a_tier_filter(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    """A setup-time budget stop once had no tier; filtering must not hide it."""
    _seed(mem_fs, {"S1": _scenario("S", 3), "S9": {"budget_exhausted": True, "passed": False}})
    assert lc.main([_REPORT, "--tier", "S", "--baselines", _BASELINES]) == 1
    out = capsys.readouterr().out
    assert "NEW-FAILED S9" in out
    assert out.splitlines()[-1] == "LIVE S: REGRESSED"


@pytest.mark.parametrize(("scenarios", "problem"), [
    ([], "'scenarios' is a list, not an object"),
    ({"S1": "x"}, "scenarios['S1'] is a str, not an object"),
    ({"S1": {"tier": "S", "passes": "x", "k": 3}}, "scenarios['S1'].passes is not an integer"),
    ({"S1": {"tier": "S", "passes": 3, "k": True}}, "scenarios['S1'].k is not an integer"),
])
def test_main_exits_2_on_a_malformed_scenario_table(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
    scenarios: Any, problem: str,
) -> None:
    """A wrong-shape report is a read error (SKIP), never a verdict."""
    _seed(mem_fs, scenarios)
    with pytest.raises(SystemExit) as raised:
        lc.main([_REPORT, "--baselines", _BASELINES])
    assert raised.value.code == 2
    assert problem in capsys.readouterr().err


def test_main_exits_2_on_a_malformed_baselines_table(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {})
    mem_fs[_BASELINES] = json.dumps({"baselines": ["S1"]})
    with pytest.raises(SystemExit) as raised:
        lc.main([_REPORT, "--baselines", _BASELINES])
    assert raised.value.code == 2
    assert "'baselines' is a list, not an object" in capsys.readouterr().err


@pytest.mark.parametrize("value", [["x"], "x", 3])
def test_main_exits_2_on_a_malformed_production_cost(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str], value: Any,
) -> None:
    _seed(mem_fs, {}, report_extra={"production_cost": value})
    with pytest.raises(SystemExit) as raised:
        lc.main([_REPORT, "--baselines", _BASELINES])
    assert raised.value.code == 2
    assert "'production_cost' is a" in capsys.readouterr().err


@pytest.mark.parametrize("value", [["x"], "x", 3])
def test_main_exits_2_on_a_malformed_baseline_run(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str], value: Any,
) -> None:
    _seed(mem_fs, {})
    mem_fs[_BASELINES] = json.dumps({"run": value, "baselines": {}})
    with pytest.raises(SystemExit) as raised:
        lc.main([_REPORT, "--baselines", _BASELINES])
    assert raised.value.code == 2
    assert "'run' is a" in capsys.readouterr().err


def test_a_missing_run_reads_as_empty_context(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {"S1": _scenario("S", 3)})
    mem_fs[_BASELINES] = json.dumps({"baselines": {"S1": _scenario("S", 3)}})
    assert lc.main([_REPORT, "--tier", "S", "--baselines", _BASELINES]) == 0
    assert "drift: model: baseline None -> report 'm'" in capsys.readouterr().out


def test_main_restricts_baselines_to_the_selection(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {"S1": _scenario("S", 3)}, report_extra={"selected": ["S1"]})
    assert lc.main([_REPORT, "--baselines", _BASELINES]) == 0
    out = capsys.readouterr().out
    assert "selection: S1" in out
    assert "B1" not in out
    assert out.splitlines()[-1] == "LIVE all: MATCH"


def test_an_unbaselined_passing_scenario_matches(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {"S4": _scenario("S", 1, k=1), "A4": _scenario("A", 1, k=1)},
          report_extra={"selected": ["A4", "S4"]})
    assert lc.main([_REPORT, "--baselines", _BASELINES]) == 0
    out = capsys.readouterr().out
    assert "NEW       A4" in out
    assert "NEW       S4" in out
    assert "MISSING" not in out


@pytest.mark.parametrize("selected", ["S4", [1], {"S4": 1}])
def test_main_exits_2_on_a_malformed_selection(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str], selected: Any,
) -> None:
    _seed(mem_fs, {"S1": _scenario("S", 3)}, report_extra={"selected": selected})
    with pytest.raises(SystemExit) as exc:
        lc.main([_REPORT, "--baselines", _BASELINES])
    assert exc.value.code == 2
    assert "'selected' is not a list of strings" in capsys.readouterr().err


def test_a_selected_scenario_that_never_ran_is_missing(
    lc: Any, mem_fs: dict[str, str], capsys: pytest.CaptureFixture[str],
) -> None:
    _seed(mem_fs, {}, report_extra={"selected": ["S1"]})
    assert lc.main([_REPORT, "--baselines", _BASELINES]) == 1
    out = capsys.readouterr().out
    assert "MISSING" in out
    assert "B1" not in out
    assert out.splitlines()[-1] == "LIVE all: INCOMPLETE"
