"""Browser tests pinning ``renderSubtitle`` against the frozen static framing.

The static ``#hero-subtitle`` text already equals ``PUBLIC_FRAMING``, so these
tests intercept ``/api/public/identity`` to tell the JS render apart from the
static HTML: a distinct served framing must replace it, and a payload without
``framing`` or a failed fetch must leave the static framing in place.
"""

from __future__ import annotations

import json
from typing import Any

from maestro.prompts.defaults import PUBLIC_FRAMING

_DISTINCT = "A distinct served framing for the subtitle test."


def _fulfil(page: Any, status: int, body: dict[str, Any]) -> None:
    page.route(
        "**/api/public/identity",
        lambda route: route.fulfill(
            status=status,
            content_type="application/json",
            body=json.dumps(body),
        ),
    )


def _wait_status(page: Any, text: str) -> None:
    page.wait_for_function(
        f"() => document.getElementById('status-text').textContent === {text!r}",
        timeout=5000,
    )


def _subtitle(page: Any) -> str:
    return page.locator("#hero-subtitle").text_content() or ""


def test_served_framing_replaces_static_subtitle(
    page: Any,
    public_page_server: tuple[str, dict[str, Any]],
) -> None:
    url, data = public_page_server
    body = dict(data["public_identity"])
    body["framing"] = _DISTINCT
    _fulfil(page, 200, body)
    page.goto(url)
    _wait_status(page, "Awake")
    assert _subtitle(page) == _DISTINCT


def test_missing_framing_keeps_static_subtitle(
    page: Any,
    public_page_server: tuple[str, dict[str, Any]],
) -> None:
    url, data = public_page_server
    body = {k: v for k, v in data["public_identity"].items() if k != "framing"}
    _fulfil(page, 200, body)
    page.goto(url)
    _wait_status(page, "Awake")
    assert _subtitle(page) == PUBLIC_FRAMING


def test_failed_fetch_keeps_static_subtitle(
    page: Any,
    public_page_server: tuple[str, dict[str, Any]],
) -> None:
    url, _data = public_page_server
    _fulfil(page, 500, {"detail": "boom"})
    page.goto(url)
    _wait_status(page, "Offline")
    assert _subtitle(page) == PUBLIC_FRAMING
