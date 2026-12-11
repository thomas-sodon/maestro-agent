"""Decisions tab: answer a ``[gap-decision #N]`` ask from the dashboard."""

from __future__ import annotations

from typing import Any

from maestro.evolution_fuel import (
    format_gap_decision_ask,
    gap_decision_note,
    parse_gap_decision_reply,
)


def _decision(number: int, question_id: str, *, pending: bool = False) -> dict[str, Any]:
    url = f"https://github.com/o/r/issues/{number}"
    return {
        "issue_number": number,
        "question_id": question_id,
        "asked_at": "2025-06-01T11:00:00+00:00",
        "question": format_gap_decision_ask(number, url),
        "issue_url": url,
        "pending": pending,
    }


def _open(page: Any, url: str) -> None:
    page.goto(f"{url}/account#decisions")
    page.wait_for_load_state("networkidle")


def _sends(post_log: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [e for e in post_log if e["action"] == "send_message"]


def test_renders_with_issue_link_and_badge(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, _ = dashboard_server
    data["gap_decisions"] = [_decision(7, "q7"), _decision(9, "q9", pending=True)]
    _open(page, url)
    page.wait_for_selector("#gap-decisions .gap-decision")
    assert page.locator("#gap-decisions .gap-decision").count() == 2
    link = page.locator('#gap-decisions a[href="https://github.com/o/r/issues/7"]').first
    assert link.get_attribute("rel") == "noopener noreferrer"
    badge = page.locator("#nav-badge-decisions")
    assert badge.is_visible()
    assert badge.text_content() == "1"
    assert "Decide gap issue 7" in page.locator("#gap-decisions").inner_text()


def test_build_with_note_posts_a_threaded_answer(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, post_log = dashboard_server
    data["gap_decisions"] = [_decision(7, "q7")]
    _open(page, url)
    page.fill('textarea[data-gap-note="q7"]', "split it by subcommand")
    page.click('[data-gap-action="build"][data-question-id="q7"]')
    page.wait_for_selector("#gap-decisions .gap-decision-queued")

    (send,) = _sends(post_log)
    assert send["reply_to"] == "q7"
    assert send["message_type"] == "answer"
    assert parse_gap_decision_reply(send["content"]) == "build"
    assert gap_decision_note(send["content"]) == "split it by subcommand"


def test_park_posts_the_bare_word_and_shows_queued(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, post_log = dashboard_server
    data["gap_decisions"] = [_decision(7, "q7")]
    _open(page, url)
    assert page.locator('[data-gap-action="buy"]').count() == 0
    page.click('[data-gap-action="park"][data-question-id="q7"]')
    page.wait_for_selector("#gap-decisions .gap-decision-queued")

    (send,) = _sends(post_log)
    assert send["content"] == "park"
    assert send["reply_to"] == "q7"
    assert page.locator("[data-gap-action]").count() == 0
    assert "Queued" in page.locator(".gap-decision-queued").inner_text()


def test_failed_send_re_enables_the_buttons(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, post_log = dashboard_server
    data["gap_decisions"] = [_decision(7, "q7")]
    page.route(
        "**/api/messages",
        lambda route: route.fulfill(
            status=500, content_type="application/json", body='{"error": "boom"}',
        ) if route.request.method == "POST" else route.continue_(),
    )
    _open(page, url)
    page.click('[data-gap-action="build"][data-question-id="q7"]')
    page.wait_for_selector(".toast-error")
    assert "boom" in page.locator(".toast-error").first.inner_text()
    assert page.locator('[data-gap-action="build"]').is_enabled()
    assert page.locator(".gap-decision-queued").count() == 0
    assert _sends(post_log) == []


def test_pending_row_shows_queued_without_buttons(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, _ = dashboard_server
    data["gap_decisions"] = [_decision(7, "q7", pending=True)]
    _open(page, url)
    page.wait_for_selector("#gap-decisions .gap-decision-queued")
    assert page.locator("[data-gap-action]").count() == 0
    assert page.locator("textarea[data-gap-note]").count() == 0
    assert page.locator("#nav-badge-decisions").is_hidden()


def test_empty_state(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, _, _ = dashboard_server
    _open(page, url)
    page.wait_for_selector("#gap-decisions .empty")
    assert page.locator("#gap-decisions .empty").inner_text() == "No open gap decisions."


def test_question_text_is_escaped(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, _ = dashboard_server
    row = _decision(7, '"><img src=x onerror="window.__gapXss=1">')
    row["question"] = '[gap-decision #7] <img src=x onerror="window.__gapXss=1">'
    data["gap_decisions"] = [row]
    _open(page, url)
    page.wait_for_selector("#gap-decisions .gap-decision")
    assert page.locator("#gap-decisions img").count() == 0
    assert page.evaluate("() => window.__gapXss") is None
    # A quote in question_id must not break out of its attributes.
    card = page.locator("#gap-decisions [data-gap-question]").first
    assert card.get_attribute("data-gap-question") == row["question_id"]
    note = page.locator("#gap-decisions textarea").first
    assert note.get_attribute("data-gap-note") == row["question_id"]
    assert note.get_attribute("onerror") is None
    build = page.locator('#gap-decisions [data-gap-action="build"]').first
    assert build.get_attribute("data-question-id") == row["question_id"]
    assert build.get_attribute("onerror") is None
    assert "<img" in page.locator(".gap-decision-question").inner_text()


def test_typed_note_survives_a_poll_rerender(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, _ = dashboard_server
    data["gap_decisions"] = [_decision(7, "q7")]
    _open(page, url)
    page.fill('textarea[data-gap-note="q7"]', "half-written note")
    data["gap_decisions"] = [_decision(9, "q9"), _decision(7, "q7")]
    page.evaluate("refresh()")
    page.wait_for_function(
        "() => document.querySelectorAll('#gap-decisions .gap-decision').length === 2"
    )
    assert page.locator('textarea[data-gap-note="q7"]').input_value() == "half-written note"
    assert page.locator('textarea[data-gap-note="q9"]').input_value() == ""


def test_failed_apply_after_queue_shows_buttons_again(
    page: Any,
    dashboard_server: tuple[str, dict[str, Any], list[dict[str, Any]]],
) -> None:
    url, data, _ = dashboard_server
    data["gap_decisions"] = [_decision(7, "q7")]
    _open(page, url)
    page.click('[data-gap-action="build"][data-question-id="q7"]')
    page.wait_for_selector("#gap-decisions .gap-decision-queued")
    # The server sees the unread reply, then the loop reads it but the build fails.
    data["gap_decisions"] = [_decision(7, "q7", pending=True)]
    page.evaluate("refreshGapDecisions()")
    data["gap_decisions"] = [_decision(7, "q7")]
    page.evaluate("refreshGapDecisions()")
    page.wait_for_selector('[data-gap-action="build"][data-question-id="q7"]')
    assert page.locator(".gap-decision-queued").count() == 0
