"""Truthful metering: run_label, per-TTL cache-write pricing, output floor (proposal 161 step 3)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from claude_agent_sdk.types import (
    AssistantMessage,
    ResultMessage,
    TaskProgressMessage,
    TextBlock,
)

from maestro import sdk as sdk_module
from maestro.cost_tracking import CostSample
from maestro.model_profiles import CACHE_WRITE_1H_INPUT_MULTIPLIER, CACHE_WRITE_5M_INPUT_MULTIPLIER
from maestro.sdk import (
    QueryUsage,
    _consume_messages,
    _estimate_cost_usd,
    _finalize_usage,
    _log_sdk_call,
    configure_sdk_pricing,
    current_run_label,
    run_label_scope,
)

_MODEL = "claude-opus-4-7"
_SPLIT = {"ephemeral_5m_input_tokens": 600, "ephemeral_1h_input_tokens": 400}


def _usage_block(**extra: Any) -> dict[str, Any]:
    return {
        "input_tokens": 100,
        "output_tokens": 50,
        "cache_creation_input_tokens": 1000,
        "cache_read_input_tokens": 0,
        "cache_creation": _SPLIT,
        **extra,
    }


async def _stream(*messages: Any) -> AsyncIterator[Any]:
    for message in messages:
        yield message


def _result_message(usage: dict[str, Any]) -> ResultMessage:
    return ResultMessage(
        subtype="result", duration_ms=1, duration_api_ms=1, is_error=False,
        num_turns=1, session_id="s1", total_cost_usd=0.01, usage=usage, result="r",
    )


@pytest.mark.asyncio
async def test_assistant_usage_captures_1h_split() -> None:
    cr = await _consume_messages(
        _stream(AssistantMessage(content=[TextBlock(text="x")], model=_MODEL, usage=_usage_block())),
        "c", None, usage=QueryUsage(caller="c"),
    )
    assert cr.usage.cache_creation_tokens == 1000
    assert cr.usage.cache_creation_1h_tokens == 400


@pytest.mark.asyncio
async def test_progress_usage_captures_1h_split() -> None:
    progress = TaskProgressMessage(
        subtype="task_progress", data={}, task_id="t", description="d",
        usage=_usage_block(total_tokens=1, tool_uses=0, duration_ms=1),
        uuid="u", session_id="s1", last_tool_name=None,
    )
    cr = await _consume_messages(_stream(progress), "c", None, usage=QueryUsage(caller="c"))
    assert cr.usage.cache_creation_1h_tokens == 400


@pytest.mark.asyncio
async def test_result_usage_captures_1h_split() -> None:
    cr = await _consume_messages(
        _stream(_result_message(_usage_block())), "c", None, usage=QueryUsage(caller="c"),
    )
    result = _finalize_usage(cr, None)
    assert result.usage.cache_creation_1h_tokens == 400


def test_split_without_1h_key_or_non_dict_left_untouched() -> None:
    usage = QueryUsage(cache_creation_1h_tokens=7)
    sdk_module._capture_cache_ttl_split(usage, {"cache_creation": "junk"})
    sdk_module._capture_cache_ttl_split(usage, {"cache_creation": {"ephemeral_5m_input_tokens": 3}})
    sdk_module._capture_cache_ttl_split(usage, {})
    assert usage.cache_creation_1h_tokens == 7


def test_ttl_buckets_priced_separately() -> None:
    configure_sdk_pricing({_MODEL: {"input": 10.0, "output": 0.0, "cache_creation": 12.5}})
    usage = QueryUsage(model=_MODEL, cache_creation_tokens=1_000_000, cache_creation_1h_tokens=400_000)
    expected = 0.6 * 10.0 * CACHE_WRITE_5M_INPUT_MULTIPLIER + 0.4 * 10.0 * CACHE_WRITE_1H_INPUT_MULTIPLIER
    assert _estimate_cost_usd(usage) == pytest.approx(expected)


def test_no_split_price_unchanged() -> None:
    configure_sdk_pricing({_MODEL: {"input": 10.0, "cache_creation": 12.5, "cache_read": 1.0}})
    usage = QueryUsage(model=_MODEL, cache_creation_tokens=2_000_000, cache_read_tokens=1_000_000)
    assert _estimate_cost_usd(usage) == pytest.approx(26.0)


def test_5m_bucket_floored_at_zero() -> None:
    usage = QueryUsage(cache_creation_tokens=10, cache_creation_1h_tokens=50)
    assert sdk_module._cache_creation_5m_tokens(usage) == 0


@pytest.mark.asyncio
async def test_early_exit_floor_applied_and_warns_once(caplog: pytest.LogCaptureFixture) -> None:
    configure_sdk_pricing({_MODEL: {"input": 0.0, "output": 1_000_000.0}})
    caplog.set_level(logging.WARNING, logger="maestro")

    async def run_once() -> QueryUsage:
        cr = await _consume_messages(
            _stream(AssistantMessage(
                content=[TextBlock(text="y" * 401)], model=_MODEL,
                usage={"input_tokens": 1, "output_tokens": 3},
            )),
            "floor_caller", None, usage=QueryUsage(caller="floor_caller"),
            complete_on=lambda _m, buf: len(buf) > 100,
        )
        return _finalize_usage(cr, None).usage

    first = await run_once()
    second = await run_once()
    assert first.output_tokens == 101
    assert first.output_floor_applied is True
    assert first.total_cost_usd == pytest.approx(101.0)
    assert second.output_floor_applied is True
    assert caplog.text.count("Early-exit output floor applied: caller=floor_caller") == 1


def test_floor_not_above_reported_leaves_usage() -> None:
    usage = QueryUsage(caller="c", output_tokens=500)
    sdk_module._apply_output_floor(usage, "z" * 40)
    assert usage.output_tokens == 500
    assert usage.output_floor_applied is False


def test_floor_unknown_caller_named_unknown(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.WARNING, logger="maestro")
    usage = QueryUsage()
    sdk_module._apply_output_floor(usage, "abcde")
    assert usage.output_tokens == 2
    assert "caller=unknown" in caplog.text


def test_run_label_scope_nests_and_resets() -> None:
    assert current_run_label() is None
    with run_label_scope("outer"):
        assert current_run_label() == "outer"
        with run_label_scope("inner.1:x-y"):
            assert current_run_label() == "inner.1:x-y"
        assert current_run_label() == "outer"
    assert current_run_label() is None


@pytest.mark.parametrize("label", ["", "has space", "x" * 65, "a/b"])
def test_run_label_scope_validates(label: str) -> None:
    with pytest.raises(ValueError, match="run label"), run_label_scope(label):
        pass


def test_log_sdk_call_stamps_label_onto_sample() -> None:
    backend = MagicMock()
    usage = QueryUsage(caller="c", cache_creation_tokens=5, cache_creation_1h_tokens=2, output_floor_applied=True)
    with patch.object(sdk_module, "_cost_sample_backend", backend), run_label_scope("run-7"):
        _log_sdk_call(usage)
    sample: CostSample = backend.append.call_args.args[0]
    assert usage.run_label == "run-7"
    assert sample.run_label == "run-7"
    assert sample.cache_creation_1h_tokens == 2
    assert sample.output_floor_applied is True


def test_log_sdk_call_keeps_preset_label() -> None:
    usage = QueryUsage(caller="c", run_label="preset")
    with run_label_scope("ctx"):
        _log_sdk_call(usage)
    assert usage.run_label == "preset"


def test_runtime_globals_include_floor_warned_set() -> None:
    assert "_output_floor_warned" in sdk_module._RUNTIME_GLOBALS
