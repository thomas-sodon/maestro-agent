"""``SubprocessVCS.commit_exists`` / ``show_path`` (proposal 161 step 2)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from maestro.vcs import SubprocessVCS, VCSError

_SHA = "abc1234"


def _proc(rc: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], rc, stdout=stdout, stderr=stderr)


def _vcs() -> SubprocessVCS:
    return SubprocessVCS(Path("/repo"))


@pytest.mark.parametrize(("rc", "expected"), [(0, True), (1, False)])
def test_commit_exists_exit_codes(rc: int, expected: bool) -> None:
    with patch("maestro.vcs.subprocess.run", return_value=_proc(rc)) as run:
        assert _vcs().commit_exists(_SHA) is expected
    assert run.call_args.args[0] == [
        "git", "rev-parse", "--verify", "--quiet", "--end-of-options",
        f"{_SHA}^{{commit}}",
    ]


def test_commit_exists_unexpected_exit_raises() -> None:
    with (
        patch("maestro.vcs.subprocess.run", return_value=_proc(128, stderr="fatal")),
        pytest.raises(VCSError, match="exited 128"),
    ):
        _vcs().commit_exists(_SHA)


@pytest.mark.parametrize("sha", ["", "abc", "--all", "g" * 7, "a" * 41, "HEAD"])
def test_commit_exists_refuses_non_hex_without_git(sha: str) -> None:
    run = MagicMock()
    with patch("maestro.vcs.subprocess.run", run):
        assert _vcs().commit_exists(sha) is False
    run.assert_not_called()


def test_commit_exists_timeout_raises() -> None:
    with (
        patch(
            "maestro.vcs.subprocess.run",
            side_effect=subprocess.TimeoutExpired(["git"], 10),
        ),
        pytest.raises(VCSError),
    ):
        _vcs().commit_exists(_SHA)


def test_show_path_returns_content() -> None:
    with patch(
        "maestro.vcs.subprocess.run",
        side_effect=[_proc(0), _proc(0, stdout="body\n")],
    ) as run:
        assert _vcs().show_path(_SHA, "maestro/x.py") == "body\n"
    assert run.call_args.args[0] == ["git", "cat-file", "blob", f"{_SHA}:maestro/x.py"]


def test_show_path_missing_commit() -> None:
    with patch("maestro.vcs.subprocess.run", side_effect=[_proc(1)]) as run:
        assert _vcs().show_path(_SHA, "maestro/x.py") is None
    assert run.call_count == 1


def test_show_path_missing_path() -> None:
    with patch("maestro.vcs.subprocess.run", side_effect=[_proc(0), _proc(128)]):
        assert _vcs().show_path(_SHA, "maestro/nope.py") is None


@pytest.mark.parametrize("path", ["", "/etc/passwd", "../x.py", "a/../../b"])
def test_show_path_refuses_unconfined(path: str) -> None:
    run = MagicMock()
    with patch("maestro.vcs.subprocess.run", run):
        assert _vcs().show_path(_SHA, path) is None
    run.assert_not_called()


def test_show_path_decodes_binary_blob_with_replacement() -> None:
    # A model-cited binary blob must not escape as an unclassified
    # UnicodeDecodeError; the read decodes UTF-8 with replacement.
    with patch(
        "maestro.vcs.subprocess.run",
        side_effect=[_proc(0), _proc(0, stdout="�PNG")],
    ) as run:
        assert _vcs().show_path(_SHA, "assets/logo.png") == "�PNG"
    assert run.call_args.kwargs["encoding"] == "utf-8"
    assert run.call_args.kwargs["errors"] == "replace"


def test_other_git_reads_keep_default_decoding() -> None:
    with patch("maestro.vcs.subprocess.run", return_value=_proc(0)) as run:
        _vcs().commit_exists(_SHA)
    assert "encoding" not in run.call_args.kwargs
