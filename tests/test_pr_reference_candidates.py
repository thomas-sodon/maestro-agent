"""Unit tests for ``pr_reference_candidates`` (#4761)."""

from __future__ import annotations

import pytest

from maestro.loop.pr_remediation import pr_reference_candidates


@pytest.mark.parametrize(
    ("text", "repo", "expected"),
    [
        ("Remediate PR #2696", None, [(2696, True)]),
        ("Remediate PR 2696", None, [(2696, True)]),
        ("Remediate PR2696", None, [(2696, True)]),
        ("Fix #4756", None, [(4756, False)]),
        ("Fix #4756, see PR #2696", None, [(4756, False), (2696, True)]),
        ("See #7 then PR #7", None, [(7, True)]),
        ("#9 first, #3 second, #9 again", None, [(9, False), (3, False)]),
        ("x/y/pull/5", "x/y", [(5, True)]),
        ("X/Y/pull/5", "x/y", [(5, True)]),
        ("x/y/pull/5", None, [(5, False)]),
        ("x/y/pull/5", "", [(5, False)]),
        ("other/repo/pull/12", "x/y", []),
        ("no references here", None, []),
    ],
)
def test_pr_reference_candidates(
    text: str, repo: str | None, expected: list[tuple[int, bool]],
) -> None:
    assert pr_reference_candidates(text, repo) == expected
