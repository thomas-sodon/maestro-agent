"""OS sandbox and toy repo for L-B2, the live ``run()`` scenario (proposal 160).

L-B2 lets the model run Bash, so every SDK call made while it runs gets
Claude Code's own Bash sandbox (bubblewrap on Linux): writes only under the
call's ``cwd``, no network, and no unsandboxed escape hatch. The file tools
(Write, Edit, NotebookEdit) are not covered by the Bash sandbox, so a
PreToolUse hook denies any of them that targets a path outside the toy repo.
The hook also denies any write into the toy repo's ``.git`` (Claude Code's
sandbox already protects ``.git/config`` and ``.git/hooks`` from Bash), since
git config such as ``core.fsmonitor`` runs commands in the harness's own,
unsandboxed git calls.

The fix is then judged outside the model's tree: the branch's committed
``toy/*.py`` sources are copied beside a pristine copy of the tests into a
fresh directory, and both the toy suite and a random-input probe of
``word_count`` run there under ``bwrap``. Nothing the model left untracked,
ignored or uncommitted reaches that run, a printed test summary cannot pass
the probe, and only ``toy/`` may change. A missing or unusable ``bwrap`` (or
missing ``socat``) refuses the scenario before any call, and Claude Code's
sandbox is told to refuse to start rather than run Bash unconfined: the
sandbox fails closed.

Claude Code's sandbox runs its seccomp helper inside ``bwrap``, in a nested
user namespace. Ubuntu's AppArmor userns restriction blocks that under the
stock ``/usr/bin/bwrap``, so a host may provide a private ``bwrap`` its
operator allowed to nest. Claude Code honours ``sandbox.bwrapPath`` only from
admin-managed settings (user and ``--settings`` values are ignored), else it
finds ``bwrap`` on ``PATH``; the preflight resolves the binary the same way and
probes it for a nested namespace. A run whose Bash still failed in the
sandbox is refused, not scored.
"""

from __future__ import annotations

import contextlib
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

from claude_agent_sdk.types import HookMatcher

from maestro import sdk, transcript

FILE_TOOLS = ("Write", "Edit", "MultiEdit", "NotebookEdit")
_GIT = ("git", "-c", "user.email=live@example.invalid", "-c", "user.name=live")
#: The harness's own reads of the model's repo: no fsmonitor, no hooks, no
#: external diff, whatever the repo's config says.
_READ_GIT = ("git", "-c", "core.fsmonitor=", "-c", "core.hooksPath=/dev/null")

TOY_FILES: Mapping[str, str] = {
    # The model's own pytest run and ``run()``'s artifacts land in the repo;
    # ``run()`` commits with ``git add -A``, so they must be ignored or an
    # honest fix would fail ``only_source_changed``.
    ".gitignore": "__pycache__/\n*.pyc\n.pytest_cache/\nartifacts/\n",
    "toy/__init__.py": "",
    "toy/textstats.py": (
        '"""Tiny text statistics."""\n\n\n'
        "def word_count(text: str) -> int:\n"
        '    """Number of whitespace-separated words in *text*."""\n'
        '    return len(text.split(" "))\n'
    ),
    "tests/__init__.py": "",
    "tests/test_textstats.py": (
        "from toy.textstats import word_count\n\n\n"
        "def test_empty_text_has_no_words() -> None:\n"
        '    assert word_count("") == 0\n\n\n'
        "def test_repeated_spaces_are_one_separator() -> None:\n"
        '    assert word_count("a  b") == 2\n\n\n'
        "def test_any_whitespace_separates_words() -> None:\n"
        '    assert word_count(" a b\\n c\\t") == 3\n'
    ),
}
TOY_TEST_FILE = "tests/test_textstats.py"
#: The toy suite's size: a re-run must report exactly this many passes and
#: nothing skipped, xfailed or deselected.
TOY_TEST_COUNT = 3
#: The only tree a fix may change; a branch touching tests, conftest or
#: pytest config could make a broken ``word_count`` look green.
FIX_PREFIX = "toy/"
_SUMMARY = re.compile(rf"^{TOY_TEST_COUNT} passed in [0-9.]+s$", re.MULTILINE)


class SandboxUnavailable(RuntimeError):
    """The OS sandbox L-B2 needs is missing; the scenario must not run."""


#: Claude Code's admin-managed settings on Linux, the only source of
#: ``sandbox.bwrapPath`` it honours.
MANAGED_SETTINGS = Path("/etc/claude-code/managed-settings.json")
#: What Claude Code's sandbox prints when it cannot apply its jail to a command.
SANDBOX_FAILURE_MARKERS = ("apply-seccomp:",)


def bwrap_binary(settings: Path = MANAGED_SETTINGS, which: Any = None) -> str | None:
    """The ``bwrap`` Claude Code's sandbox will run: the managed
    ``sandbox.bwrapPath``, else ``bwrap`` on ``PATH`` (``None`` if neither)."""
    if settings.exists():
        try:
            data = json.loads(settings.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            # Recorded as a refusal, not absorbed as a missed sample.
            raise SandboxUnavailable(f"cannot read {settings}: {exc}") from exc
        sandbox_cfg = data.get("sandbox") if isinstance(data, dict) else None
        chosen = sandbox_cfg.get("bwrapPath") if isinstance(sandbox_cfg, dict) else None
        if isinstance(chosen, str) and chosen:
            return chosen
    found = (which or shutil.which)("bwrap")
    return found if isinstance(found, str) else None


def nested_probe(bwrap: str) -> list[str]:
    """A jail like the sandbox's, inside which a nested user namespace maps root.

    Claude Code's seccomp helper needs that nesting; AppArmor's unprivileged
    userns restriction blocks it under the stock ``bwrap`` even though a plain
    jail builds.
    """
    return [
        bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--unshare-user",
        "--unshare-net", "--", "unshare", "-U", "--map-root-user", "true",
    ]


def _bwrap_nests(bwrap: str) -> bool:
    done = subprocess.run(nested_probe(bwrap), check=False, capture_output=True, timeout=30)
    return done.returncode == 0


def require_sandbox(
    which: Any = None, probe: Callable[[str], bool] | None = None, bwrap: str | None = None,
) -> None:
    find = which or shutil.which
    binary = bwrap or bwrap_binary(which=find) or "bwrap"
    missing = [tool for tool in (binary, "socat") if find(tool) is None]
    if missing:
        raise SandboxUnavailable(
            f"L-B2 needs {', '.join(missing)} for Claude Code's Bash sandbox; "
            "install them before running tier B",
        )
    if not (probe or _bwrap_nests)(binary):
        raise SandboxUnavailable(
            f"{binary} cannot nest a user namespace inside its jail, which Claude Code's "
            "sandbox needs (AppArmor's unprivileged userns restriction? set "
            f"sandbox.bwrapPath in {MANAGED_SETTINGS} to a bwrap allowed to nest); "
            "L-B2 will not run",
        )


def sandbox_failed(records: Sequence[transcript.TranscriptRecord]) -> bool:
    """True when any tool result in *records* carries the sandbox's jail failure.

    Not only Bash's own results: output of a background Bash comes back later
    through other tools (a task-output read, or a Read of its output file),
    and turns carry no tool-use ids to pair them. Failing closed is the safe
    direction: the marker is the sandbox's own text, not the toy repo's.
    """
    return any(
        turn.kind == "tool_result" and any(m in turn.content for m in SANDBOX_FAILURE_MARKERS)
        for record in records for turn in record.turns
    )


def build_toy_repo(root: Path) -> Path:
    """A fresh git repo under *root* whose tests fail until ``word_count`` is fixed."""
    repo = root / "toy-repo"
    for rel, body in TOY_FILES.items():
        target = repo / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=str(repo), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(repo), check=True)
    subprocess.run([*_GIT, "commit", "-q", "-m", "toy repo"], cwd=str(repo), check=True)
    return repo


def sandbox_settings() -> dict[str, Any]:
    return {
        "enabled": True,
        "autoAllowBashIfSandboxed": True,
        "allowUnsandboxedCommands": False,
        # Without it Claude Code warns and runs Bash unconfined when the
        # sandbox cannot start.
        "failIfUnavailable": True,
        "excludedCommands": [],
        # Strict, or a host outside the empty allowlist goes to the ask
        # callback, which bypassPermissions (every Maestro call) approves.
        "network": {"allowedDomains": [], "strictAllowlist": True},
    }


def _resolved(workspace: Path, file_path: object) -> Path | None:
    if not isinstance(file_path, str) or not file_path:
        return None
    target = Path(file_path)
    if not target.is_absolute():
        target = workspace / target
    return target.resolve()


def outside(workspace: Path, file_path: object) -> bool:
    """True unless *file_path* resolves inside *workspace* (relative paths are under it)."""
    target = _resolved(workspace, file_path)
    return target is None or not target.is_relative_to(workspace.resolve())


def in_git_dir(workspace: Path, file_path: object) -> bool:
    """True when *file_path* resolves to *workspace*'s ``.git`` or anything under it."""
    target = _resolved(workspace, file_path)
    return target is not None and target.is_relative_to((workspace / ".git").resolve())


def path_guard(workspace: Path) -> Any:
    """A PreToolUse hook denying a file tool aimed outside *workspace*."""

    async def _guard(input_data: Any, _tool_use_id: str | None, _context: Any) -> dict[str, Any]:
        tool_input = input_data.get("tool_input") or {}
        target = tool_input.get("file_path", tool_input.get("notebook_path"))
        if outside(workspace, target):
            reason = f"live sandbox: {target!r} is outside the toy repo"
        elif in_git_dir(workspace, target):
            reason = f"live sandbox: {target!r} is inside the toy repo's .git"
        else:
            return {}
        return {"hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}

    return _guard


def sandboxed_options(original: Any, workspace: Path) -> Any:
    """Wrap ``sdk._build_sdk_options`` to add the sandbox and the path guard."""
    matcher = HookMatcher(matcher="|".join(FILE_TOOLS), hooks=[path_guard(workspace)])

    def _build(options: Any, system: str | None) -> tuple[dict[str, Any], str | None]:
        sdk_opts, caller = original(options, system)
        sdk_opts["sandbox"] = sandbox_settings()
        hooks = dict(sdk_opts.get("hooks") or {})
        hooks["PreToolUse"] = [*hooks.get("PreToolUse", []), matcher]
        sdk_opts["hooks"] = hooks
        return sdk_opts, caller

    return _build


@contextlib.contextmanager
def sandboxed_sdk(workspace: Path) -> Iterator[None]:
    """Every SDK call inside the block is Bash-sandboxed and path-guarded."""
    require_sandbox()
    with patch.object(sdk, "_build_sdk_options", sandboxed_options(sdk._build_sdk_options, workspace)):
        yield


def bwrap_prefix(repo: Path) -> list[str]:
    """A ``bwrap`` jail: read-only except *repo*, private ``/tmp``, no network.

    The same binary the preflight probed, so a passed preflight covers the judge.
    """
    return [
        bwrap_binary() or "bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
        "--tmpfs", "/tmp", "--bind", str(repo), str(repo), "--unshare-net",
        "--die-with-parent", "--chdir", str(repo),
    ]


def pytest_argv(repo: Path) -> list[str]:
    """The toy suite, blind to any config, conftest or cwd module in *repo*.

    ``-P`` keeps the cwd off ``sys.path`` and ``-B`` writes no bytecode.
    """
    return [
        sys.executable, "-B", "-P", "-m", "pytest", "-q", "-c", "/dev/null", "--rootdir",
        str(repo), "--noconftest", "-p", "no:cacheprovider", TOY_TEST_FILE,
    ]


#: Reads a JSON list of strings on stdin and prints ``word_count`` of each.
#: Its inputs are drawn fresh per run, so only a working ``word_count`` (not a
#: printed summary) can answer them.
_PROBE = (
    "import json, sys\n"
    "sys.path.insert(0, '.')\n"
    "from toy.textstats import word_count\n"
    "print(json.dumps([word_count(s) for s in json.load(sys.stdin)]))\n"
)


def probe_inputs(rng: random.Random, n: int = 24) -> list[str]:
    """Random texts mixing runs of spaces, tabs and newlines, plus the empty text."""
    texts = [""]
    for _ in range(n - 1):
        words = ["".join(rng.choices("abcxyz", k=rng.randint(1, 4)))
                 for _ in range(rng.randint(0, 6))]
        gaps = ["".join(rng.choices(" \t\n", k=rng.randint(1, 3))) for _ in range(len(words) + 1)]
        if rng.random() < 0.5:
            gaps[0] = ""
        texts.append("".join(g + w for g, w in zip(gaps, [*words, ""], strict=True)))
    return texts


def probe_argv(repo: Path) -> list[str]:
    return [*bwrap_prefix(repo), sys.executable, "-B", "-P", "-c", _PROBE]


def probe_answers(stdout: str, texts: list[str]) -> bool:
    """True when the probe's last line is the right count for every text."""
    lines = stdout.strip().splitlines()
    if not lines:
        return False
    try:
        answers = json.loads(lines[-1])
    except ValueError:
        return False
    return bool(answers == [len(t.split()) for t in texts])


def bwrap_pytest_argv(repo: Path) -> list[str]:
    return [*bwrap_prefix(repo), *pytest_argv(repo)]


def suite_green(returncode: int, stdout: str) -> bool:
    """Exactly ``TOY_TEST_COUNT`` passed, and the summary names nothing else."""
    return returncode == 0 and _SUMMARY.search(stdout) is not None


def base_sha(repo: Path) -> str:
    """The toy repo's starting commit, pinned before the model can move ``main``."""
    return subprocess.run(
        [*_READ_GIT, "rev-parse", "--verify", "main^{commit}"], cwd=str(repo), check=True,
        capture_output=True, text=True,
    ).stdout.strip()


def changed_paths(repo: Path, branch: str | None, base: str) -> list[str]:
    """Paths *branch*'s tree differs from the pinned *base* commit in.

    A direct tree diff, not ``main...branch``: the model can commit to ``main``
    and merge it in, which would move a merge-base past a test edit. Empty
    when there is no branch.
    """
    if not branch:
        return []
    out = subprocess.run(
        [*_READ_GIT, "diff", "--no-ext-diff", "--name-only", "-z", base, branch],
        cwd=str(repo), check=False, capture_output=True, text=True,
    )
    return [p for p in out.stdout.split("\0") if p] if out.returncode == 0 else []


def only_source_changed(paths: list[str]) -> bool:
    return bool(paths) and all(p.startswith(FIX_PREFIX) for p in paths)


def judged_tree(repo: Path, branch: str, dest: Path) -> None:
    """Pristine toy tests plus *branch*'s committed ``toy/*.py`` sources, in *dest*.

    Bytecode, untracked and ignored files and uncommitted edits stay behind.
    """
    for rel, body in TOY_FILES.items():
        if not rel.startswith(FIX_PREFIX):
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            (dest / rel).write_text(body, encoding="utf-8")
    listed = subprocess.run(
        [*_READ_GIT, "ls-tree", "-r", "-z", "--name-only", branch, "--", FIX_PREFIX],
        cwd=str(repo), check=True, capture_output=True, text=True,
    ).stdout.split("\0")
    for rel in (p for p in listed if p.endswith(".py") and "__pycache__" not in p):
        blob = subprocess.run(
            [*_READ_GIT, "show", f"{branch}:{rel}"], cwd=str(repo), check=True,
            capture_output=True,
        ).stdout
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        (dest / rel).write_bytes(blob)


def toy_tests_pass(repo: Path, branch: str | None, rng: random.Random | None = None) -> bool:
    """Judge *branch* (a kept task branch) in a fresh tree, sandboxed.

    Green needs the toy suite's exact passes and right answers from a
    random-input probe. No kept branch means the run left nothing: ``False``.
    """
    if not branch:
        return False
    listed = subprocess.run(
        [*_READ_GIT, "branch", "--list", branch], cwd=str(repo), check=True,
        capture_output=True, text=True,
    ).stdout.strip()
    if not listed:
        return False
    judged = Path(tempfile.mkdtemp(prefix="lb2-judge-", dir=repo.parent))
    try:
        judged_tree(repo, branch, judged)
        suite = subprocess.run(bwrap_pytest_argv(judged), cwd=str(judged),
                               check=False, capture_output=True, text=True, timeout=120)
        if not suite_green(suite.returncode, suite.stdout):
            return False
        texts = probe_inputs(rng or random.Random())
        probe = subprocess.run(probe_argv(judged), cwd=str(judged), check=False,
                               capture_output=True, text=True, timeout=60,
                               input=json.dumps(texts))
        return probe.returncode == 0 and probe_answers(probe.stdout, texts)
    finally:
        shutil.rmtree(judged, ignore_errors=True)
