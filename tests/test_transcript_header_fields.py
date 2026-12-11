"""Call-provenance sidecar header fields (proposal 160 step 6)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from claude_agent_sdk import ResultMessage

from maestro import logs, transcript
from maestro import sdk as sdk_mod
from maestro.consciousness import Consciousness
from maestro.sdk import QueryOptions, query
from maestro.taint import mark_untrusted
from maestro.transcript import TranscriptRecord
from tests.support.seam_tags import SEAM_CALLER

_SDK_DIR = Path("/fake/sdk_provenance")


def _result_msg(result: str) -> ResultMessage:
    return ResultMessage(
        subtype="result", duration_ms=100, duration_api_ms=80, is_error=False,
        num_turns=1, session_id="s1", result=result,
    )


def _line(**fields: Any) -> str:
    base: dict[str, Any] = {"caller": "c", "session_id": "s", "started_at": "t", "turns": []}
    base.update(fields)
    return json.dumps(base)


def test_round_trip_with_all_fields() -> None:
    record = TranscriptRecord(
        caller="c", session_id="s", started_at="t", system_sha256="ab",
        identity_slab_present=True, untrusted_fence=False, setting_sources=["project"],
    )
    parsed = transcript.parse(transcript.to_jsonl_line(record))
    assert parsed == record


def test_pre_field_line_parses_to_none() -> None:
    parsed = transcript.parse(_line())
    assert parsed is not None
    assert parsed.system_sha256 is None
    assert parsed.identity_slab_present is None
    assert parsed.untrusted_fence is None
    assert parsed.setting_sources is None


@pytest.mark.parametrize("fields", [
    {"identity_slab_present": "yes"},
    {"identity_slab_present": 1},
    {"untrusted_input": "no"},
    {"untrusted_input": 0},
    {"setting_sources": ["user", 3]},
    {"setting_sources": "user"},
    {"system_sha256": 12},
])
def test_mistyped_field_drops_line(fields: dict[str, Any]) -> None:
    assert transcript.parse(_line(**fields)) is None


def test_call_provenance_hashes_and_detects_slab() -> None:
    system = f"x\n{sdk_mod._IDENTITY_SLAB_MARKER}2026"
    sources = ["project"]
    sha, slab, copied = sdk_mod._call_provenance(system, sources)
    assert sha == hashlib.sha256(system.encode("utf-8")).hexdigest()
    assert slab is True
    assert copied == ["project"]
    assert copied is not sources


def test_call_provenance_without_system() -> None:
    assert sdk_mod._call_provenance(None, None) == (None, False, None)


def test_call_provenance_plain_system_has_no_slab() -> None:
    _sha, slab, _sources = sdk_mod._call_provenance("plain", None)
    assert slab is False


def test_identity_slab_marker_pins_identity_prompt(mem_fs: dict[str, str]) -> None:
    prompt = Consciousness(Path("/fake/memory_provenance")).get_identity_prompt()
    assert sdk_mod._IDENTITY_SLAB_MARKER in prompt


def _sidecars(mem_fs: dict[str, str]) -> list[TranscriptRecord]:
    found = []
    for key, text in mem_fs.items():
        if key.startswith(str(_SDK_DIR)) and key.endswith(".jsonl"):
            record = transcript.parse(text)
            assert record is not None
            found.append(record)
    return found


def test_set_call_provenance_stamps_sidecar(mem_fs: dict[str, str]) -> None:
    sdk_mod.configure_sdk_logging(_SDK_DIR)
    sdk_mod.configure_sdk_transcripts(True)
    session_log = sdk_mod.open_session_logger("c")
    assert session_log is not None
    session_log.set_call_provenance(
        system_sha256="ab", identity_slab_present=True,
        untrusted_input=True, setting_sources=["user"],
    )
    session_log.close()
    [record] = _sidecars(mem_fs)
    assert record.system_sha256 == "ab"
    assert record.identity_slab_present is True
    assert record.untrusted_fence is True
    assert record.setting_sources == ["user"]


def test_set_call_provenance_log_only_when_transcripts_off(mem_fs: dict[str, str]) -> None:
    sdk_mod.configure_sdk_logging(_SDK_DIR)
    sdk_mod.configure_sdk_transcripts(False)
    session_log = sdk_mod.open_session_logger("c")
    assert session_log is not None
    session_log.set_call_provenance(
        system_sha256=None, identity_slab_present=False,
        untrusted_input=False, setting_sources=None,
    )
    session_log.close()
    assert _sidecars(mem_fs) == []
    logs_text = "".join(v for k, v in mem_fs.items() if k.endswith(".log"))
    assert "setting_sources=default" in logs_text


@pytest.mark.asyncio
@pytest.mark.parametrize("fenced", [True, False])
async def test_query_stamps_sidecar(mem_fs: dict[str, str], fenced: bool) -> None:
    sdk_mod.configure_sdk_logging(_SDK_DIR)
    sdk_mod.configure_sdk_transcripts(True)
    prompt = str(mark_untrusted("gap_issue", "1", "body")) if fenced else "clean"

    async def gen(**kwargs: Any) -> Any:
        yield _result_msg("ok")

    with patch("maestro.sdk._query", side_effect=gen):
        await query(prompt=prompt, system="sys", options=QueryOptions(caller=SEAM_CALLER))
    [record] = _sidecars(mem_fs)
    assert record.system_sha256 == hashlib.sha256(b"sys").hexdigest()
    assert record.identity_slab_present is False
    assert record.untrusted_fence is fenced
    assert record.setting_sources == ["project"]


@pytest.mark.asyncio
async def test_create_session_tags_provenance() -> None:
    mock_client = MagicMock()
    mock_client.connect = AsyncMock()
    with patch("maestro.sdk.ClaudeSDKClient", side_effect=lambda **_: mock_client):
        await sdk_mod._create_session_impl("hello", system="sys", options=QueryOptions(caller=SEAM_CALLER))
    tag = mock_client.__dict__[sdk_mod._SESSION_PROVENANCE_ATTR]
    assert tag == (hashlib.sha256(b"sys").hexdigest(), False, None)


@pytest.mark.asyncio
async def test_resume_fallback_carries_provenance_tag() -> None:
    resumed = MagicMock()
    resumed.connect = AsyncMock(side_effect=RuntimeError("stale resume"))
    resumed.disconnect = AsyncMock()
    fresh = MagicMock()
    fresh.connect = AsyncMock()
    with patch("maestro.sdk.ClaudeSDKClient", side_effect=[resumed, fresh]):
        session = await sdk_mod._create_session_impl(
            "hello", system="sys", resume_session_id="old",
            options=QueryOptions(caller=SEAM_CALLER),
        )
    assert session is fresh
    tag = fresh.__dict__[sdk_mod._SESSION_PROVENANCE_ATTR]
    assert tag == (hashlib.sha256(b"sys").hexdigest(), False, None)


def test_set_call_provenance_log_renders_empty_sources_as_none(mem_fs: dict[str, str]) -> None:
    sdk_mod.configure_sdk_logging(_SDK_DIR)
    session_log = sdk_mod.open_session_logger("t")
    assert session_log is not None
    session_log.set_call_provenance(
        system_sha256=None, identity_slab_present=False,
        untrusted_input=False, setting_sources=[],
    )
    session_log.close()
    logs_text = "".join(v for k, v in mem_fs.items() if k.endswith(".log"))
    assert "setting_sources=none" in logs_text


def _session_client() -> MagicMock:
    client = MagicMock()
    client.query = AsyncMock()

    async def receive() -> Any:
        yield _result_msg("ok")

    client.receive_messages = receive
    return client


@pytest.mark.asyncio
async def test_query_on_session_stamps_from_tag(mem_fs: dict[str, str]) -> None:
    sdk_mod.configure_sdk_logging(_SDK_DIR)
    sdk_mod.configure_sdk_transcripts(True)
    client = _session_client()
    client.__dict__[sdk_mod._SESSION_PROVENANCE_ATTR] = ("ab", True, ["local"])
    client.__dict__[sdk_mod._SESSION_TAINT_ATTR] = True
    await sdk_mod._query_on_session_impl(client, "p", caller="t")
    [record] = _sidecars(mem_fs)
    assert record.system_sha256 == "ab"
    assert record.identity_slab_present is True
    assert record.untrusted_fence is True
    assert record.setting_sources == ["local"]


@pytest.mark.asyncio
async def test_untagged_session_leaves_fields_none(mem_fs: dict[str, str]) -> None:
    sdk_mod.configure_sdk_logging(_SDK_DIR)
    sdk_mod.configure_sdk_transcripts(True)
    await sdk_mod._query_on_session_impl(_session_client(), "p", caller="t")
    [record] = _sidecars(mem_fs)
    assert record.system_sha256 is None
    assert record.untrusted_fence is None


def test_stamp_skips_dictless_client() -> None:
    session_log = MagicMock()
    sdk_mod._stamp_session_provenance(session_log, object())
    session_log.set_call_provenance.assert_not_called()


def test_read_transcript_detail_surfaces_fields(mem_fs: dict[str, str]) -> None:
    record = TranscriptRecord(
        caller="c", session_id="s", started_at="t", system_sha256="ab",
        identity_slab_present=False, untrusted_fence=True, setting_sources=[],
    )
    with patch("maestro.logs.read_sdk_session_file", return_value=transcript.to_jsonl_line(record)):
        detail = logs.read_transcript_detail(_SDK_DIR, "2026-10-28", "x.jsonl")
    assert detail is not None
    assert detail["system_sha256"] == "ab"
    assert detail["untrusted_input"] is True


def test_legacy_detail_carries_none_fields() -> None:
    with patch("maestro.logs.read_sdk_session_file", return_value="raw"):
        detail = logs.read_transcript_detail(_SDK_DIR, "2026-10-28", "x.log")
    assert detail is not None
    for key in ("system_sha256", "identity_slab_present", "untrusted_input", "setting_sources"):
        assert detail[key] is None


def test_format_renders_measured_tokens() -> None:
    text = logs._format_transcript_turns({
        "caller": "c", "system_sha256": "0123456789abcdef",
        "identity_slab_present": True, "untrusted_input": False,
        "setting_sources": ["user", "project"], "turns": [],
    })
    assert text.splitlines()[0] == (
        "phase=c system_sha=0123456789ab identity_slab=yes untrusted=no "
        "setting_sources=user,project"
    )


def test_format_renders_negative_and_empty_tokens() -> None:
    text = logs._format_transcript_turns({
        "identity_slab_present": False, "untrusted_input": True, "setting_sources": [],
    })
    assert text.splitlines()[0] == "identity_slab=no untrusted=yes setting_sources=none"


def test_format_omits_unmeasured_tokens() -> None:
    assert logs._format_transcript_turns({"caller": "c", "turns": []}).splitlines()[0] == "phase=c"


def test_untrusted_flag_serialises_under_json_key() -> None:
    record = TranscriptRecord(caller="c", session_id="s", started_at="t", untrusted_fence=True)
    obj = json.loads(transcript.to_jsonl_line(record))
    assert obj["untrusted_input"] is True
    assert "untrusted_fence" not in obj
