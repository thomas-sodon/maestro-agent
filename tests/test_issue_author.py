"""``Issue.author``: parsed defensively from the host's issue list (proposal 162)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from maestro.issues import Issue, IssueTracker


def test_author_defaults_empty() -> None:
    assert Issue(1, "t", [], "b", "c").author == ""


@pytest.mark.parametrize(
    ("author", "expected"),
    [
        ({"login": "x"}, "x"),
        ("missing", ""),
        (None, ""),
        ("x", ""),
        ({"login": 5}, ""),
        ({}, ""),
    ],
)
def test_list_parses_author_and_keeps_issue(author: Any, expected: str) -> None:
    item: dict[str, Any] = {"number": 3, "title": "t", "labels": [], "body": "", "createdAt": ""}
    if author != "missing":
        item["author"] = author
    host = MagicMock()
    host.list_issues.return_value = [item]
    issues = IssueTracker("o/r", code_host=host).list_open()
    assert len(issues) == 1
    assert issues[0].author == expected

