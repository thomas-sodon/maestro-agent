"""Inert ``drafted`` plans never render on the dashboard (proposal 166)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.browser.conftest import make_pending_plan

pytestmark = pytest.mark.browser


def test_drafted_plan_hidden_obsolete_rendered(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, _ = dashboard_server
    data["plans"].append(make_pending_plan(
        plan_id="d1", title="Drafted Inert Plan", status="drafted",
    ))
    data["plans"].append(make_pending_plan(
        plan_id="o1", title="Obsolete Shown Plan", status="obsolete",
        obsolete_reason="superseded",
    ))
    page.goto(url)
    page.wait_for_load_state("networkidle")

    assert "Drafted Inert Plan" not in (page.locator("#pending-plans").text_content() or "")
    assert "Drafted Inert Plan" not in (page.locator("#all-plans").text_content() or "")
    card = page.locator("#all-plans .plan-card.obsolete")
    assert card.count() == 1
    assert "Obsolete Shown Plan" in (card.text_content() or "")
