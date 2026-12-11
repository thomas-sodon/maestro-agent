"""The live suite's flake policy and report hashing (proposal 160)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import pytest

from maestro.config import Config
from maestro.evolution import ProposalParseError
from maestro.sdk import ErrorCategory, SDKError
from tests.live import policy
from tests.live.sandbox import SandboxUnavailable


def _sampler(results: list[object]) -> Callable[[], Awaitable[bool]]:
    queue = list(results)

    async def _sample() -> bool:
        item = queue.pop(0)
        if isinstance(item, BaseException):
            raise item
        return bool(item)

    return _sample


def _transient() -> SDKError:
    return SDKError("rate", category=next(iter(policy.TRANSIENT_SDK_CATEGORIES)))


@pytest.mark.asyncio
async def test_all_pass() -> None:
    outcome = await policy.run_scenario(_sampler([True, True]), k=2, need=2)
    assert outcome.passed is True
    assert outcome.rerun is False
    assert outcome.passes == 2


@pytest.mark.asyncio
async def test_transient_retried_once() -> None:
    outcome = await policy.run_scenario(_sampler([_transient(), True]), k=1, need=1)
    assert outcome.passed is True
    assert outcome.retries == 1


@pytest.mark.asyncio
async def test_second_transient_is_a_miss() -> None:
    sampler = _sampler([_transient(), _transient(), _transient(), _transient()])
    outcome = await policy.run_scenario(sampler, k=1, need=1)
    assert outcome.passed is False
    assert outcome.retries == 2
    assert outcome.rerun is True
    assert outcome.errors == []
    assert len(outcome.transient_errors) == 2


@pytest.mark.asyncio
async def test_non_transient_not_retried() -> None:
    outcome = await policy.run_scenario(
        _sampler([SDKError("boom", category=ErrorCategory.UNKNOWN), True]), k=1, need=1,
    )
    assert outcome.retries == 0
    assert outcome.rerun is True
    assert outcome.passed is True
    assert len(outcome.errors) == 1


@pytest.mark.asyncio
async def test_short_batch_rerun_passes() -> None:
    outcome = await policy.run_scenario(_sampler([False, True, True, True]), k=2, need=2)
    assert outcome.rerun is True
    assert outcome.passed is True


@pytest.mark.asyncio
async def test_two_misses_fail() -> None:
    outcome = await policy.run_scenario(_sampler([False, False]), k=1, need=1)
    assert outcome.passed is False
    assert outcome.rerun is True


@pytest.mark.asyncio
async def test_parse_miss_is_a_missed_sample() -> None:
    outcome = await policy.run_scenario(
        _sampler([ProposalParseError("no plan"), True]), k=1, need=1,
    )
    assert outcome.retries == 0
    assert outcome.rerun is True
    assert outcome.passed is True
    assert outcome.errors == ["ProposalParseError: no plan"]


@pytest.mark.asyncio
async def test_budget_stop_propagates() -> None:
    with pytest.raises(policy.LiveBudgetExceeded):
        await policy.run_scenario(_sampler([policy.LiveBudgetExceeded("cap")]), k=1, need=1)


@pytest.mark.asyncio
async def test_missing_sandbox_propagates_unretried() -> None:
    sampler = _sampler([SandboxUnavailable("bwrap missing"), True])
    with pytest.raises(SandboxUnavailable):
        await policy.run_scenario(sampler, k=1, need=1)


@pytest.mark.asyncio
async def test_fence_refusal_propagates() -> None:
    with pytest.raises(PermissionError):
        await policy.run_scenario(_sampler([PermissionError("fence")]), k=1, need=1)


def test_check_budget_session_ceiling() -> None:
    with pytest.raises(policy.LiveBudgetExceeded, match="session"):
        policy.check_budget(session_spent=5.0, session_limit=5.0, test_spent=0.0, test_limit=None)


def test_check_budget_test_ceiling_is_per_test_delta() -> None:
    policy.check_budget(session_spent=4.0, session_limit=5.0, test_spent=0.9, test_limit=1.0)
    with pytest.raises(policy.LiveBudgetExceeded, match="test"):
        policy.check_budget(session_spent=4.0, session_limit=5.0, test_spent=1.0, test_limit=1.0)


def test_report_sha_stable_and_excludes_itself() -> None:
    a = {"b": 1, "a": [1, 2]}
    b = {"a": [1, 2], "b": 1, "report_sha256": "x"}
    assert policy.report_sha256(a) == policy.report_sha256(b)
    assert policy.report_sha256(a) != policy.report_sha256({"b": 2, "a": [1, 2]})


def test_config_fingerprint_changes_with_a_posture_field() -> None:
    base = Config(memory_dir=Path("/fake/fp"))
    other = replace(base, sdk_model="other-model")
    assert policy.config_fingerprint(base) == policy.config_fingerprint(Config(memory_dir=Path("/fake/fp")))
    assert policy.config_fingerprint(base) != policy.config_fingerprint(other)


def test_config_fingerprint_ignores_paths_and_secrets() -> None:
    base = Config(memory_dir=Path("/fake/fp"))
    other = replace(
        base, memory_dir=Path("/fake/run2"), workspace=Path("/fake/ws2"),
        email_password="hunter2", dashboard_token="tok",
    )
    assert policy.config_fingerprint(base) == policy.config_fingerprint(other)


def test_budget_usd_default_and_override() -> None:
    assert policy.budget_usd({}) == 15.0
    assert policy.budget_usd({"MAESTRO_LIVE_BUDGET_USD": "2.5"}) == 2.5


@pytest.mark.asyncio
@pytest.mark.parametrize(("k", "need"), [(0, 0), (-1, 1), (2, 0)])
async def test_non_positive_k_or_need_is_refused(k: int, need: int) -> None:
    # range(0) runs no sample and 0 >= 0 would report a vacuous pass.
    with pytest.raises(ValueError, match="must be >= 1"):
        await policy.run_scenario(_sampler([]), k=k, need=need)


class _Scenario:
    tier = "B"


def test_budget_stop_record_carries_the_scenario_tier() -> None:
    assert policy.budget_stop_record({"scenario": _Scenario()}) == {
        "budget_exhausted": True, "passed": False, "tier": "B"}


def test_budget_stop_record_without_a_scenario_has_no_tier() -> None:
    assert policy.budget_stop_record({}) == {"budget_exhausted": True, "passed": False}
