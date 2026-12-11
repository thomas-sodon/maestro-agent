"""Real-git component test of ``git_log_search`` and the evidence readers."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from maestro.vcs import NounSearch
from tests.component.mock_vcs import MockVCS

pytestmark = pytest.mark.component


def _commit(repo: Path, name: str, content: str, date: str) -> None:
    (repo / name).write_text(content, encoding="utf-8")
    env = {**os.environ, "GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
    for args in (["add", name], ["commit", "-m", f"add {name}"]):
        subprocess.run(
            ["git", *args], cwd=str(repo), env=env, check=True,
            capture_output=True, text=True,
        )


@pytest.fixture
def repo(workspace_dir: Path) -> tuple[MockVCS, str]:
    _commit(workspace_dir, "a.py", "token_old_xyz = 1\n", "2026-01-01T00:00:00Z")
    _commit(workspace_dir, "b.py", "token_new_xyz = 2\n", "2026-11-01T00:00:00Z")
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=str(workspace_dir), check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    return MockVCS(workspace=workspace_dir), head


def test_search_since(repo: tuple[MockVCS, str]) -> None:
    vcs, head = repo
    result = vcs.git_log_search(
        ["token_old_xyz", "token_new_xyz"], since="2026-06-01",
    )
    assert result.complete is True
    assert result.searches[0].hits == ()
    hits = result.searches[1].hits
    assert len(hits) == 1
    assert hits[0].sha == head
    assert hits[0].subject == "add b.py"


def test_search_paths(repo: tuple[MockVCS, str]) -> None:
    vcs, _ = repo
    result = vcs.git_log_search(
        ["token_old_xyz", "token_new_xyz"], since="2026-06-01", paths=["a.py"],
    )
    assert result.complete is True
    assert result.searches[1] == NounSearch("token_new_xyz", "searched", ())


def test_commit_reads(repo: tuple[MockVCS, str]) -> None:
    vcs, head = repo
    assert vcs.commit_exists(head) is True
    assert vcs.show_path(head, "b.py") == "token_new_xyz = 2\n"
