"""Tests for the stand-down preflight (``_preflight_merge_truth_standdown``).

The preflight is ``run()``'s literal first action on the user-request / queue
channel. It reads merge-truth through the shared ``is_pr_settled`` chokepoint
(proposal 087) — whose own fail-loud ``git fetch origin`` is the fetch-first
guarantee — and, on the *unsettled* fall-through only, calls
``_fetch_origin_and_fast_forward`` so a stale local tree can neither *miss* an
already-landed PR nor hand the SDK a *phantom conflict* to re-resolve against an
outdated base. These tests pin that contract with mocked merge-truth / git
subprocess — no real processes, per Testing Principles.
"""

from __future__ import annotations

import logging
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from maestro.pr_facts import MergeTruth


def _settled_truth(state: str, *, settled: bool) -> MergeTruth:
    """A :class:`MergeTruth` for the proposal-087 chokepoint preflight tests."""
    return MergeTruth(
        pr_number=2696,
        settled=settled,
        state=state,  # type: ignore[arg-type]
        branch_landed=state == "MERGED",
        source="host_api",
        observed_at=1.0,
    )


def _completed(cmd: list[str], returncode: int = 0) -> subprocess.CompletedProcess[str]:
    """Build a benign ``CompletedProcess`` for a mocked ``git`` invocation."""
    return subprocess.CompletedProcess(
        args=cmd, returncode=returncode, stdout="", stderr="",
    )


# ──────────────────────────────────────────────────────────────────────
# No PR reference → no fetch cost
# ──────────────────────────────────────────────────────────────────────


def test_no_fetch_without_pr_reference(make_agent):  # type: ignore[no-untyped-def]
    """A goal naming no PR short-circuits before the fetch — a PR-less goal
    pays no git cost (the fetch is scoped to goals that name a PR)."""
    agent = make_agent()
    agent._fetch_origin_and_fast_forward = MagicMock()  # type: ignore[method-assign]

    result = agent._preflight_merge_truth_standdown("Improve the dashboard layout")

    assert result is None
    agent._fetch_origin_and_fast_forward.assert_not_called()


# ──────────────────────────────────────────────────────────────────────
# Direct unit coverage of the fetch+fast-forward helper
# ──────────────────────────────────────────────────────────────────────


def test_fetch_origin_and_fast_forward_runs_both_git_commands(  # type: ignore[no-untyped-def]
    make_agent,
):
    """The helper issues ``git fetch origin`` then the ``--ff-only`` upstream
    merge, both bound to the agent's workspace."""
    agent = make_agent()
    seen: list[tuple[list[str], object]] = []

    def _run(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        seen.append((cmd, kwargs.get("cwd")))
        return _completed(cmd)

    with patch("maestro.agent.subprocess.run", side_effect=_run):
        agent._fetch_origin_and_fast_forward()

    assert [c for c, _ in seen] == [
        ["git", "fetch", "origin"],
        ["git", "merge", "--ff-only", "@{u}"],
    ]
    assert all(cwd == agent.config.workspace for _, cwd in seen)


@pytest.mark.parametrize(
    "exc",
    [subprocess.TimeoutExpired(["git", "fetch"], 1), OSError("boom")],
)
def test_fetch_origin_fetch_failure_skips_fast_forward(  # type: ignore[no-untyped-def]
    make_agent, exc,
):
    """When the fetch itself fails, the helper returns before attempting the
    fast-forward (only one subprocess call)."""
    agent = make_agent()
    calls: list[list[str]] = []

    def _run(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(cmd)
        raise exc

    with patch("maestro.agent.subprocess.run", side_effect=_run):
        agent._fetch_origin_and_fast_forward()

    assert calls == [["git", "fetch", "origin"]]


@pytest.mark.parametrize(
    "exc",
    [subprocess.TimeoutExpired(["git", "merge"], 1), OSError("boom")],
)
def test_fetch_origin_fast_forward_failure_swallowed(  # type: ignore[no-untyped-def]
    make_agent, exc,
):
    """An error raised by the ``--ff-only`` merge is swallowed (best-effort): the
    fetch succeeded, the fast-forward failed, and the helper returns without
    raising so the downstream assessment proceeds on the un-fast-forwarded tree."""
    agent = make_agent()
    calls: list[list[str]] = []

    def _run(cmd, *args, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(cmd)
        if cmd[:3] == ["git", "merge", "--ff-only"]:
            raise exc
        return _completed(cmd)

    with patch("maestro.agent.subprocess.run", side_effect=_run):
        agent._fetch_origin_and_fast_forward()

    assert calls == [
        ["git", "fetch", "origin"],
        ["git", "merge", "--ff-only", "@{u}"],
    ]


# ──────────────────────────────────────────────────────────────────────
# Proposal 087: stand-down decision through the ``is_pr_settled`` chokepoint
# ──────────────────────────────────────────────────────────────────────


def test_preflight_merged_stands_down(make_agent):  # type: ignore[no-untyped-def]
    """A MERGED ``MergeTruth`` stands the preflight down — no fall-through
    freshening, the chokepoint settles it."""
    agent = make_agent()
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_settled_truth("MERGED", settled=True),
    )
    agent._fetch_origin_and_fast_forward = MagicMock()  # type: ignore[method-assign]

    result = agent._preflight_merge_truth_standdown("Remediate PR #2696: fix")

    assert result == 2696
    agent.is_pr_settled.assert_called_once_with(2696)
    agent._fetch_origin_and_fast_forward.assert_not_called()


def test_preflight_closed_unmerged_stands_down(make_agent):  # type: ignore[no-untyped-def]
    """A CLOSED-unmerged PR is settled, so the preflight stands down."""
    agent = make_agent()
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_settled_truth("CLOSED", settled=True),
    )

    result = agent._preflight_merge_truth_standdown("Remediate PR #2696: fix")

    assert result == 2696


def test_preflight_open_falls_through_and_freshens(make_agent):  # type: ignore[no-untyped-def]
    """An OPEN PR is unsettled → returns None and still freshens the local tree
    for the downstream servicing fall-through."""
    agent = make_agent()
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_settled_truth("OPEN", settled=False),
    )
    agent._fetch_origin_and_fast_forward = MagicMock()  # type: ignore[method-assign]

    result = agent._preflight_merge_truth_standdown("Remediate PR #2696: fix")

    assert result is None
    agent._fetch_origin_and_fast_forward.assert_called_once_with()


def test_preflight_no_pr_reference_skips_chokepoint(make_agent):  # type: ignore[no-untyped-def]
    """A goal naming no PR returns None without consulting the chokepoint."""
    agent = make_agent()
    agent.is_pr_settled = MagicMock()  # type: ignore[method-assign]

    result = agent._preflight_merge_truth_standdown("no pr here")

    assert result is None
    agent.is_pr_settled.assert_not_called()


# ──────────────────────────────────────────────────────────────────────
# #4761: only real PR references reach the merge-truth chokepoint
# ──────────────────────────────────────────────────────────────────────


def _truth_for(pr_number: int, *, settled: bool) -> MergeTruth:
    """A settled/unsettled :class:`MergeTruth` for an arbitrary PR number."""
    return MergeTruth(
        pr_number=pr_number,
        settled=settled,
        state="MERGED" if settled else "OPEN",
        branch_landed=settled,
        source="host_api",
        observed_at=1.0,
    )


def test_preflight_issue_reference_makes_no_pr_read(  # type: ignore[no-untyped-def]
    make_agent, caplog,
):
    """A bare ``#N`` the host classifies as an issue is not a PR: no merge-truth
    read, no freshening, no WARNING (#4761)."""
    agent = make_agent()
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=False)
    agent.is_pr_settled = MagicMock()  # type: ignore[method-assign]
    agent._fetch_origin_and_fast_forward = MagicMock()  # type: ignore[method-assign]

    with caplog.at_level(logging.WARNING):
        result = agent._preflight_merge_truth_standdown("Fix #4756 on your task branch")

    agent.is_pr_settled.assert_not_called()
    assert result is None
    host.is_pull_request.assert_called_once_with(4756)
    agent._fetch_origin_and_fast_forward.assert_not_called()
    warnings = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == []


def test_preflight_explicit_pr_form_skips_classification(  # type: ignore[no-untyped-def]
    make_agent,
):
    """An explicit ``PR #N`` is a PR without a host classification call."""
    agent = make_agent()
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=False)
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_truth_for(2696, settled=True),
    )

    result = agent._preflight_merge_truth_standdown("Remediate PR #2696: fix")

    assert result == 2696
    agent.is_pr_settled.assert_called_once_with(2696)
    host.is_pull_request.assert_not_called()


def test_preflight_issue_then_settled_pr_is_not_stood_down(  # type: ignore[no-untyped-def]
    make_agent,
):
    """A goal whose subject is an issue that merely cites a landed PR is
    serviced: the later PR is context, so no merge-truth read (#4761)."""
    agent = make_agent()
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=False)
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_truth_for(2696, settled=True),
    )

    result = agent._preflight_merge_truth_standdown("Fix #4756, see PR #2696")

    assert result is None
    agent.is_pr_settled.assert_not_called()
    host.is_pull_request.assert_called_once_with(4756)


def test_preflight_earlier_bare_pr_wins_over_later_explicit(  # type: ignore[no-untyped-def]
    make_agent,
):
    """An earlier bare ``#N`` the host confirms is a PR is checked before a
    later explicit ``PR #M`` — first-appearance order holds across forms."""
    agent = make_agent()
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=True)
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_truth_for(2579, settled=False),
    )
    agent._fetch_origin_and_fast_forward = MagicMock()  # type: ignore[method-assign]

    result = agent._preflight_merge_truth_standdown("Fix #2579 from PR #2400")

    agent.is_pr_settled.assert_called_once_with(2579)
    host.is_pull_request.assert_called_once_with(2579)
    assert result is None


def test_preflight_bare_ref_confirmed_pr_stands_down(  # type: ignore[no-untyped-def]
    make_agent,
):
    """A bare ``#N`` the host confirms is a PR still stands down when settled."""
    agent = make_agent()
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=True)
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_truth_for(2579, settled=True),
    )

    result = agent._preflight_merge_truth_standdown("Look at #2579")

    assert result == 2579
    agent.is_pr_settled.assert_called_once_with(2579)


def test_preflight_bare_ref_unknown_kind_still_checked(  # type: ignore[no-untyped-def]
    make_agent,
):
    """When the host cannot classify a bare ``#N`` (``None``), the preflight
    keeps the conservative pre-fix behaviour and still reads merge-truth."""
    agent = make_agent()
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=None)
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_truth_for(2579, settled=True),
    )

    result = agent._preflight_merge_truth_standdown("Look at #2579")

    assert result == 2579
    agent.is_pr_settled.assert_called_once_with(2579)


def test_preflight_pull_url_form(make_agent):  # type: ignore[no-untyped-def]
    """A ``/pull/N`` URL of this repo is explicit: checked with no classification."""
    agent = make_agent()
    agent.config.github_repo = "owner/repo"
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=False)
    agent.is_pr_settled = MagicMock(  # type: ignore[method-assign]
        return_value=_truth_for(2696, settled=True),
    )

    result = agent._preflight_merge_truth_standdown(
        "Look at https://github.com/owner/repo/pull/2696 please",
    )

    assert result == 2696
    agent.is_pr_settled.assert_called_once_with(2696)
    host.is_pull_request.assert_not_called()


def test_preflight_foreign_pull_url_makes_no_pr_read(make_agent):  # type: ignore[no-untyped-def]
    """Another repository's ``/pull/N`` URL is never read as this repo's PR."""
    agent = make_agent()
    agent.config.github_repo = "owner/repo"
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=True)
    agent.is_pr_settled = MagicMock()  # type: ignore[method-assign]
    agent._fetch_origin_and_fast_forward = MagicMock()  # type: ignore[method-assign]

    result = agent._preflight_merge_truth_standdown(
        "Port the fix from https://github.com/other/repo/pull/12",
    )

    assert result is None
    agent.is_pr_settled.assert_not_called()
    host.is_pull_request.assert_not_called()


def test_preflight_classifies_only_the_first_bare_reference(make_agent):  # type: ignore[no-untyped-def]
    """Only the subject (first) bare reference is classified on the host."""
    agent = make_agent()
    host = agent.evolution.code_host
    host.is_pull_request = MagicMock(return_value=False)
    agent.is_pr_settled = MagicMock()  # type: ignore[method-assign]

    result = agent._preflight_merge_truth_standdown("Fix #1, #2, #3, #4 and #5")

    assert result is None
    assert host.is_pull_request.call_count == 1
    agent.is_pr_settled.assert_not_called()
