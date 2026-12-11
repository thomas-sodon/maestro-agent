"""Pin that /review-plan never pairs REQUEST_CHANGES with a rejection class."""

from __future__ import annotations

import re
from pathlib import Path

from maestro.prompts.plan_critic import REJECTION_CLASSES

_DOC = Path(__file__).resolve().parent.parent / ".claude" / "commands" / "review-plan.md"


def test_request_changes_carries_no_rejection_class() -> None:
    text = _DOC.read_text(encoding="utf-8")
    assert "routes to REQUEST_CHANGES with class" not in text


def test_overengineering_routes_to_request_changes() -> None:
    text = _DOC.read_text(encoding="utf-8")
    assert "body-fixable defect that routes to REQUEST_CHANGES, never REJECT" in text


def test_rejection_classes_nonempty() -> None:
    assert len(REJECTION_CLASSES) > 0
    assert re.search(r"REQUEST_CHANGES", _DOC.read_text(encoding="utf-8")) is not None
