"""Regression: the plan-family commands refresh local `main` when already on it.

`/plan`, `/plan-proposal`, `/bug-fix`, and `/graduate-proposal` all open their
`## Switch to main if on a merged branch` section with "land on a current tree
first", and the *merged-branch* path fetches `origin/main` and fast-forwards
local `main` before grounding. But the on-`main` sub-bullet used to
short-circuit the common case with "already current; skip the switch and
proceed", bypassing the fetch and the fast-forward — so a local `main` trailing
`origin/main` (routine after an upstream merge the clone has not pulled) grounds
the plan or triage against stale code, the exact failure the section exists to
prevent. This mirrors `test_bug_fix_command_doc.py`'s merged-branch guard for
the already-on-`main` path across all these docs.

Static-text only: reads the command docs, no `mem_fs`/subprocess/network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_COMMANDS_DIR = Path(__file__).resolve().parent.parent / ".claude" / "commands"

_PLAN_FAMILY_DOCS = (
    "plan.md",
    "graduate-proposal.md",
)

#: Docs whose switch section delegates to ``scripts/sync-main.sh`` instead of
#: restating the switch rules in prose.
_DELEGATING_DOCS = (
    "plan-proposal.md",
    "bug-fix.md",
    "update-proposals.md",
)

_SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "scripts"


def _switch_section(doc: str) -> str:
    """Slice `## Switch to main …` up to the next top-level `## ` heading.

    The three docs end the section with different headings (`## Read the
    concern`, `## Resolve the proposal`, `## Progress tracking`), so the slice
    stops at the next top-level heading rather than a fixed end header.
    """
    start_header = "## Switch to main if on a merged branch"
    start = doc.index(start_header)
    end = doc.index("\n## ", start + len(start_header))
    return doc[start:end]


def _on_main_bullet(section: str) -> str:
    """Slice the on-`main` sub-bullet, from the `main` arrow up to `HEAD`."""
    start = section.index("- `main`")
    end = section.index("- `HEAD`", start)
    return section[start:end]


@pytest.mark.parametrize("doc_name", _PLAN_FAMILY_DOCS)
def test_on_main_refreshes_local_main(doc_name: str) -> None:
    doc = (_COMMANDS_DIR / doc_name).read_text(encoding="utf-8")
    on_main = _on_main_bullet(_switch_section(doc))

    assert "already current; skip the switch and proceed" not in on_main, (
        f"{doc_name}: the on-`main` bullet must no longer short-circuit with "
        "'already current; skip the switch and proceed' — that bypass grounds "
        f"against a stale local `main`. Bullet:\n{on_main}"
    )
    assert "git fetch origin main" in on_main, (
        f"{doc_name}: the on-`main` bullet must run the best-effort "
        "`git fetch origin main` so grounding reads the latest `main`. "
        f"Bullet:\n{on_main}"
    )
    assert "git merge --ff-only origin/main" in on_main, (
        f"{doc_name}: the on-`main` bullet must fast-forward local `main` to "
        "`origin/main` with `git merge --ff-only origin/main`, not skip the "
        f"refresh. Bullet:\n{on_main}"
    )
    assert "dirty" in on_main.lower(), (
        f"{doc_name}: the on-`main` bullet must skip the refresh on a dirty "
        f"tree, leaving uncommitted changes untouched. Bullet:\n{on_main}"
    )
    assert "warn" in on_main.lower() and "proceed on the current" in on_main.lower(), (
        f"{doc_name}: the on-`main` bullet must warn and proceed on the current "
        "`main` when the fetch is unavailable or the fast-forward fails, like "
        f"every other fallback in the section. Bullet:\n{on_main}"
    )


@pytest.mark.parametrize("doc_name", _DELEGATING_DOCS)
def test_delegating_docs_call_sync_main(doc_name: str) -> None:
    doc = (_COMMANDS_DIR / doc_name).read_text(encoding="utf-8")
    section = _switch_section(doc)
    assert "scripts/sync-main.sh" in section
    assert "git merge --ff-only origin/main" in section
    assert "[--no-switch]" not in section


@pytest.mark.parametrize("doc_name", _DELEGATING_DOCS)
def test_dry_run_passed_only_by_commands_that_define_it(doc_name: str) -> None:
    doc = (_COMMANDS_DIR / doc_name).read_text(encoding="utf-8")
    section = _switch_section(doc)
    if "- `--dry-run`" in doc:
        assert "changes no git state" in section
        assert "on-main refresh are both skipped" in section
    else:
        assert "--dry-run" not in section


def _sync_main() -> str:
    return (_SCRIPTS_DIR / "sync-main.sh").read_text(encoding="utf-8")


def _code_lines(script: str) -> list[str]:
    return [
        line for line in script.splitlines() if line.strip() and not line.lstrip().startswith("#")
    ]


@pytest.mark.parametrize(
    "needle",
    [
        "git merge-base --is-ancestor HEAD",
        "git merge --ff-only origin/main",
        "git switch main",
        "git status --porcelain",
        "--optional-token git fetch origin main",
        "set -uo pipefail",
    ],
)
def test_sync_main_script_carries_the_switch_rules(needle: str) -> None:
    assert needle in _sync_main()


def test_sync_main_dry_run_exits_before_any_fetch() -> None:
    script = _sync_main()
    dry_run_guard = script.index('if [[ "$dry_run" -eq 1 ]]')
    fetch = script.index("git fetch origin main")
    assert dry_run_guard < fetch


def test_sync_main_dry_run_tests_ancestry_against_origin_main() -> None:
    """A dry run must predict a real run, which tests ancestry against origin/main."""
    script = _sync_main()
    dry = script[script.index('if [[ "$dry_run" -eq 1 ]]') : script.index("git fetch origin main")]
    assert 'dry_base="origin/main"' in dry
    assert 'git merge-base --is-ancestor HEAD "$dry_base"' in dry
    assert "--is-ancestor HEAD main " not in dry


def test_sync_main_never_resets_deletes_or_forces() -> None:
    offenders = [
        line
        for line in _code_lines(_sync_main())
        if "reset" in line or "branch -D" in line or "--force" in line
    ]
    assert offenders == []


@pytest.mark.parametrize(
    "needle",
    ["flock", ".tmp.", "os.replace", "%Y-%m-%dT%H:%M:%SZ", ".corrupt.", "python3.14 -I -"],
)
def test_record_plan_pointer_script_pins(needle: str) -> None:
    script = (_SCRIPTS_DIR / "record-plan-pointer.sh").read_text(encoding="utf-8")
    assert needle in script


@pytest.mark.parametrize("doc_name", ["plan-proposal.md", "bug-fix.md", "backlog.md"])
def test_plan_writers_record_pointer_through_script(doc_name: str) -> None:
    doc = (_COMMANDS_DIR / doc_name).read_text(encoding="utf-8")
    assert 'scripts/record-plan-pointer.sh "<absolute plan path>"' in doc
    assert "Use atomic read-modify-write" not in doc


def test_bug_fix_dry_run_excludes_on_main_refresh() -> None:
    """`bug-fix.md`'s `--dry-run` carve-out must cover the on-`main` refresh.

    The on-`main` refresh (`git fetch origin main` + `git merge --ff-only
    origin/main`) is a git-state mutation. If the section intro's `--dry-run`
    guard excludes only the branch *switch*, a dry-run while already on `main`
    (no switch to skip) still fast-forwards local `main`, breaking the "dry-run
    changes no git state" contract. The guard must declare the whole section —
    switch and refresh — a no-op under `--dry-run`, mirroring `plan.md`.
    """
    doc = (_COMMANDS_DIR / "bug-fix.md").read_text(encoding="utf-8")
    intro = _switch_section(doc)

    assert "--dry-run" in intro, (
        "bug-fix.md: the switch-section intro must carry a `--dry-run` "
        f"carve-out. Intro:\n{intro}"
    )
    assert "changes no git state" in intro, (
        "bug-fix.md: the `--dry-run` carve-out must declare the section changes "
        "no git state, so the on-`main` refresh is not reachable under "
        f"`--dry-run`. Intro:\n{intro}"
    )
    assert "refresh" in intro, (
        "bug-fix.md: the `--dry-run` carve-out must name the on-`main` refresh "
        "(not only the switch) as a skipped git-state mutation, else a dry-run "
        f"on `main` fast-forwards local `main`. Intro:\n{intro}"
    )
