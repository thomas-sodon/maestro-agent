"""The Answerable reviewer is pinned to one commit everywhere it is installed.

CI reviews every PR with the external Answerable reviewer
(``.github/workflows/code-review.yml`` and its review-event half
``code-review-replies.yml``, plus the ad-hoc ``reply-coverage.yml`` audit), and ``pyproject.toml``'s dev extra installs the
same package so ``tests/test_tend_bug_comments.py`` can pin the loop's
duplicated wire-contract constants against the real producer.  Those contract
tests only prove anything if they run against the exact reviewer CI posts
with, so every install must name one full commit SHA: a tag or branch could
move under a job that holds ``CLAUDE_CODE_OAUTH_TOKEN``, and two different
SHAs would let the contract tests go green against a reviewer CI no longer
runs.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_WORKFLOWS_DIR = _REPO_ROOT / ".github" / "workflows"

#: Any reference to the reviewer's repository followed by an ``@<ref>``.
_REF_RE = re.compile(r"thomas-sodon/answerable-ai-review@([^\s\"'#]+)")
_FULL_SHA_RE = re.compile(r"[0-9a-f]{40}")

#: Files that must install the reviewer — pins a copy silently dropping out.
_REQUIRED_SOURCES = frozenset(
    {
        "pyproject.toml",
        ".github/workflows/code-review.yml",
        ".github/workflows/code-review-replies.yml",
        ".github/workflows/reply-coverage.yml",
    }
)


def _pin_report(sources: dict[str, str]) -> str:
    """Return a failure message when the reviewer pins disagree, else ``""``.

    Pure over injected ``{repo-relative path: text}``.  Every ref must be a full
    lowercase 40-hex commit SHA, every required source must carry at least one,
    and all refs across all sources must be identical.
    """
    refs: dict[str, list[str]] = {
        name: _REF_RE.findall(text) for name, text in sorted(sources.items())
    }
    problems: list[str] = []
    missing = sorted(name for name in _REQUIRED_SOURCES if not refs.get(name))
    if missing:
        problems.append(f"no answerable-ai-review pin in {missing}")
    for name, found in refs.items():
        for ref in found:
            if not _FULL_SHA_RE.fullmatch(ref):
                problems.append(f"{name} pins {ref!r}, not a full commit SHA")
    distinct = {ref for found in refs.values() for ref in found}
    if len(distinct) > 1:
        problems.append(f"pins disagree: {sorted(distinct)}")
    if not problems:
        return ""
    return "Answerable reviewer pin is not single-valued: " + "; ".join(problems) + "."


def _committed_sources() -> dict[str, str]:
    paths = [_REPO_ROOT / "pyproject.toml", *sorted(_WORKFLOWS_DIR.glob("*.y*ml"))]
    return {str(path.relative_to(_REPO_ROOT)): path.read_text(encoding="utf-8") for path in paths}


_SHA = "a8ddd89a5292db98e1a92f2e02629db00d0d1147"


def _spec(ref: str) -> str:
    return f"answerable @ git+https://github.com/thomas-sodon/answerable-ai-review@{ref}"


def _sources(pyproject_ref: str, review_ref: str, replies_ref: str) -> dict[str, str]:
    return {
        "pyproject.toml": f'dev = ["{_spec(pyproject_ref)}"]',
        ".github/workflows/code-review.yml": f'run: uv pip install "{_spec(review_ref)}"',
        ".github/workflows/code-review-replies.yml": f'run: uv pip install "{_spec(replies_ref)}"',
        ".github/workflows/reply-coverage.yml": f'run: uv pip install "{_spec(replies_ref)}"',
    }


def test_committed_reviewer_pins_agree() -> None:
    """The public snapshot ships no review workflow, so only the dev-extra pin remains."""
    refs = _REF_RE.findall((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert len(refs) == 1
    assert _FULL_SHA_RE.fullmatch(refs[0])


def test_dev_extra_installs_the_reviewer() -> None:
    """The pin lives in the dev extra — the install the contract tests run under."""
    data = tomllib.loads((_REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = data["project"]["optional-dependencies"]["dev"]
    reviewer = [spec for spec in dev if spec.startswith("answerable @ ")]
    assert len(reviewer) == 1


def test_matching_full_sha_pins_pass() -> None:
    assert _pin_report(_sources(_SHA, _SHA, _SHA)) == ""


def test_disagreeing_pins_are_reported() -> None:
    other = "0" * 40
    report = _pin_report(_sources(_SHA, other, _SHA))
    assert "pins disagree" in report


def test_tag_pin_is_reported() -> None:
    report = _pin_report(_sources("v0", "v0", "v0"))
    assert "'v0', not a full commit SHA" in report


def test_missing_required_source_is_reported() -> None:
    sources = _sources(_SHA, _SHA, _SHA)
    sources[".github/workflows/reply-coverage.yml"] = "run: answerable --help"
    report = _pin_report(sources)
    assert ".github/workflows/reply-coverage.yml" in report
