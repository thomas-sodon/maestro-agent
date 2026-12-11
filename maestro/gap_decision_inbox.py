"""The open gap-decision asks the dashboard's Decisions tab lists. Pure.

A stuck gap is asked about through one ``[gap-decision #N]`` question
(``self_health.deliver_gap_decision_asks``), and a follow-up carries the same
marker, so one gap can hold several questions. :func:`open_gap_decisions`
folds the message store and the ``audit_observation`` journal rows into one
row per gap whose current ask has no applied answer yet and whose issue the
loop has not seen leave the open gaps. It reuses the
evolution-fuel parsers and reads back the row :func:`apply_gap_decision`
writes, so the panel and the applier never disagree on what a reply means.

Order is the message store's file order: no timestamp is parsed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass

from maestro.evolution_fuel import (
    REPLY_DECISIONS,
    applied_decision_reply_id,
    closed_decision_question_id,
    gap_issue_url,
    is_gap_decision_ask,
    parse_gap_decision_question,
    parse_gap_decision_reply,
)
from maestro.messaging import Message


@dataclass(frozen=True)
class OpenGapDecision:
    """One gap whose latest decision question awaits an applied answer.

    ``question_id`` is the latest question's ``message_id`` (the panel
    threads its reply there); ``pending`` marks an unread build/park reply the
    loop has not ingested yet; ``issue_url`` is ``None`` without a repo.
    """

    issue_number: int
    question_id: str
    asked_at: str
    question: str
    issue_url: str | None
    pending: bool


def open_gap_decisions(
    messages: Sequence[Message],
    audit_rows: Callable[[], Iterable[str]],
    *,
    repo: str | None,
) -> list[OpenGapDecision]:
    """Every gap with an open decision ask, newest-asked first.

    A gap's current episode starts at its latest original ask
    (:func:`is_gap_decision_ask`; the first question when none is one), so a
    follow-up the loop posts after a reply never hides that reply. The gap is
    answered when a Thomas message stored after that ask is the reply an
    applied build or park row stamps (:func:`applied_decision_reply_id`); it is
    withdrawn when a ``gap-decision-closed`` row stamps one of the episode's
    questions (the loop saw the issue leave the open gaps: dropped or
    resolved). A failed build and an unapplied reply leave it open.
    ``pending`` is an unread Thomas message after the latest question,
    threaded to any of the gap's questions, whose first word is build or park.

    ``audit_rows`` is called only once some question exists.
    """
    questions: dict[int, list[tuple[int, Message]]] = {}
    for index, msg in enumerate(messages):
        if msg.sender != "maestro":
            continue
        number = parse_gap_decision_question(msg.content)
        if number is not None:
            questions.setdefault(number, []).append((index, msg))
    if not questions:
        return []
    rows = list(audit_rows())
    found: list[tuple[int, OpenGapDecision]] = []
    for number, asked in questions.items():
        start = max(
            (pos for pos, (_, m) in enumerate(asked) if is_gap_decision_ask(m.content)),
            default=0,
        )
        episode = asked[start:]
        latest_index, latest = episode[-1]
        episode_ids = {m.message_id for _, m in episode}
        applied: set[str] = set()
        closed = False
        for row in rows:
            if (rid := applied_decision_reply_id(row, number)) is not None:
                applied.add(rid)
            elif closed_decision_question_id(row, number) in episode_ids:
                closed = True
        if closed or any(
            m.sender == "thomas" and m.message_id in applied
            for m in messages[episode[0][0] + 1:]
        ):
            continue
        question_ids = {m.message_id for _, m in asked}
        pending = any(
            m.sender == "thomas"
            and not m.read
            and m.reply_to in question_ids
            and parse_gap_decision_reply(m.content) in REPLY_DECISIONS
            for m in messages[latest_index + 1:]
        )
        found.append((latest_index, OpenGapDecision(
            issue_number=number,
            question_id=latest.message_id,
            asked_at=latest.timestamp,
            question=latest.content,
            issue_url=gap_issue_url(repo, number) if repo else None,
            pending=pending,
        )))
    found.sort(key=lambda item: item[0], reverse=True)
    return [decision for _, decision in found]
