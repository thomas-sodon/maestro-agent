"""The public page is frozen to ``PUBLIC_FRAMING`` plus mechanical counters.

Pins the freeze structurally: the response schema keys, the route body, the
JS reads in ``loadIdentity``, the static subtitle and the absence of the
retired prose sections — each scan paired with a seeded negative control.
"""

from __future__ import annotations

import ast
import html
import json
import re
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.dashboard.public_schemas import (
    _RETIRED_SELF_MODEL_FIELDS,
    PublicIdentityResponse,
)
from maestro.evolution import EvolutionEngine
from maestro.executor import Executor
from maestro.journal import Journal
from maestro.memory import Memory
from maestro.notifications.base import NullNotifier
from maestro.planner import Planner
from maestro.prompts.defaults import PUBLIC_FRAMING

_REPO = Path(__file__).resolve().parents[1]
_DASH = _REPO / "maestro" / "dashboard"
FAKE_DIR = Path("/fake/pubframe")

_FROZEN_KEYS = frozenset(
    {"framing", "awakened_at", "evolution_count", "current_phase"}
)
_PUBLIC_PROSE = frozenset(
    {"identity_statements", "values", "capabilities_known", "limitations_known"}
)
_PROSE_FIELDS = frozenset(
    {
        "identity_statements",
        "values",
        "capabilities_known",
        "limitations_known",
        "open_questions",
        "next_task_directive",
        "seeded_limitations",
        "claim_evidence",
    }
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _make_app():  # type: ignore[no-untyped-def]
    from maestro.agent import MaestroAgent
    from maestro.dashboard.app import create_app

    config = Config(memory_dir=FAKE_DIR, workspace=FAKE_DIR)
    memory = Memory(FAKE_DIR)
    consciousness = Consciousness(FAKE_DIR)
    journal = Journal(FAKE_DIR)
    notifier = NullNotifier()
    evolution = EvolutionEngine(
        memory, consciousness, journal, notifier, config=config,
    )
    agent = MaestroAgent(
        config=config, consciousness=consciousness, journal=journal,
        memory=memory, executor=Executor(), planner=Planner(),
        evolution=evolution, notifier=notifier,
    )
    return create_app(agent)


def _prose_attrs_in_function(source: str, name: str) -> set[str]:
    tree = ast.parse(source)
    found = [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == name
    ]
    assert found, f"function {name!r} not found"
    attrs: set[str] = set()
    for fn in found:
        for node in ast.walk(fn):
            if isinstance(node, ast.Attribute) and node.attr in _PROSE_FIELDS:
                attrs.add(node.attr)
    return attrs


def _load_identity_reads(js: str) -> set[str]:
    header = "async function loadIdentity()"
    start = js.find(header)
    assert start != -1, "loadIdentity not found"
    end = js.find("\n}\n", start)
    body = js[start:end]
    return set(re.findall(r"data\.(\w+)", body))


def test_public_identity_schema_is_frozen_to_four_keys() -> None:
    assert set(PublicIdentityResponse.__annotations__) == _FROZEN_KEYS


def test_prose_fields_are_retired_from_public_surface() -> None:
    assert _PUBLIC_PROSE <= _RETIRED_SELF_MODEL_FIELDS
    assert _PUBLIC_PROSE.isdisjoint(PublicIdentityResponse.__annotations__)


def test_retired_set_guard_fires_on_seeded_values_key() -> None:
    seeded = set(PublicIdentityResponse.__annotations__) | {"values"}
    resurrected = seeded & _RETIRED_SELF_MODEL_FIELDS
    assert resurrected == {"values"}


@pytest.mark.asyncio
async def test_public_identity_serves_no_self_model_prose(
    mem_fs: dict[str, str],
) -> None:
    sentinels = {
        "identity_statements": ["sentinel-identity"],
        "values": ["sentinel-value"],
        "capabilities_known": ["sentinel-capability"],
        "limitations_known": ["sentinel-limitation"],
        "open_questions": ["sentinel-question"],
        "seeded_limitations": ["sentinel-seeded"],
        "next_task_directive": "sentinel-directive",
        "claim_evidence": {
            "sentinel-capability": {"source": "sentinel-evidence"},
        },
    }
    mem_fs[str(FAKE_DIR / "self_model.json")] = json.dumps(sentinels)
    # The mechanical counters live in loop_state.json since the SelfModel
    # split (proposal 170 step 1); the route reads them from there.
    mem_fs[str(FAKE_DIR / "loop_state.json")] = json.dumps({
        "awakened_at": "2025-01-02T03:04:05+00:00",
        "evolution_count": 7,
    })
    app = _make_app()
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test",
    ) as client:
        r = await client.get("/api/public/identity")
    assert r.status_code == 200
    for token in (
        "sentinel-identity", "sentinel-value", "sentinel-capability",
        "sentinel-limitation", "sentinel-question", "sentinel-seeded",
        "sentinel-directive", "sentinel-evidence",
    ):
        assert token not in r.text
    data = r.json()
    assert data["framing"] == PUBLIC_FRAMING
    assert set(data) == _FROZEN_KEYS
    assert data["evolution_count"] == 7


def test_public_identity_route_reads_no_prose() -> None:
    source = _read(_DASH / "routes.py")
    assert _prose_attrs_in_function(source, "public_identity") == set()


def test_route_walker_fires_on_seeded_prose_read() -> None:
    source = "async def public_identity():\n    return model.values\n"
    assert _prose_attrs_in_function(source, "public_identity") == {"values"}


def test_route_walker_fails_when_function_missing() -> None:
    with pytest.raises(AssertionError, match="not found"):
        _prose_attrs_in_function("x = 1\n", "public_identity")


def test_load_identity_reads_only_frozen_keys() -> None:
    reads = _load_identity_reads(_read(_DASH / "static" / "public.js"))
    assert reads
    assert reads <= set(PublicIdentityResponse.__annotations__)


def test_js_scan_fires_on_seeded_prose_read() -> None:
    js = "async function loadIdentity() {\n  f(data.identity_statements);\n}\n"
    assert _load_identity_reads(js) == {"identity_statements"}


def test_js_scan_fails_when_load_identity_missing() -> None:
    with pytest.raises(AssertionError, match="loadIdentity not found"):
        _load_identity_reads("function other() {}\n")


def test_static_subtitle_is_public_framing() -> None:
    page = _read(_DASH / "templates" / "public.html")
    match = re.search(r'<p[^>]*id="hero-subtitle"[^>]*>(.*?)</p>', page, re.S)
    assert match is not None
    assert html.unescape(match.group(1)).strip() == PUBLIC_FRAMING


def test_legacy_subtitle_fallback_absent() -> None:
    legacy = "A self-improving engineering agent."
    assert legacy not in _read(_DASH / "static" / "public.js")
    assert legacy not in _read(_DASH / "templates" / "public.html")


def test_retired_render_functions_absent() -> None:
    js = _read(_DASH / "static" / "public.js")
    for name in ("renderIdentity", "renderValues", "renderCardList"):
        assert name not in js


def test_retired_sections_absent_from_template() -> None:
    page = _read(_DASH / "templates" / "public.html")
    for element_id in (
        "identity-section", "identity-list", "capabilities-list",
        "limitations-list", "values-section", "values-list",
    ):
        assert f'id="{element_id}"' not in page
    assert "self-portrait" not in page


def test_retired_selectors_absent_from_css() -> None:
    css = _read(_DASH / "static" / "public.css")
    for selector in (".quote", ".values-list", ".self-portrait", ".portrait-group"):
        assert selector not in css
    assert ".section-title" in css
