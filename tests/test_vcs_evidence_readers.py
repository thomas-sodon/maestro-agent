"""Unit tests for ``VCSClient.git_log_search`` (proposal 163, step 5)."""

from __future__ import annotations

import ast
import dataclasses
import inspect
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from maestro import vcs
from maestro.vcs import (
    GIT_LOG_SEARCH_MAX_COUNT,
    GIT_LOG_SEARCH_MAX_NOUNS,
    GIT_LOG_SEARCH_MAX_PATHS,
    GIT_LOG_SEARCH_TIME_CAP_SECONDS,
    GitLogSearch,
    LogSearchHit,
    NounSearch,
    SubprocessVCS,
    VCSClient,
    VCSError,
)

SHA = "a" * 40
VCS_PATH = Path(vcs.__file__)


def _ok(stdout: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout, stderr="")


def _client(timeout: int = 30) -> SubprocessVCS:
    return SubprocessVCS(Path("/repo"), timeout=timeout)


@pytest.fixture
def run() -> MagicMock:
    with patch("maestro.vcs.subprocess.run") as mock:
        mock.return_value = _ok()
        yield mock


def _argv(call: object) -> list[str]:
    return list(call.args[0])  # type: ignore[attr-defined]


# -- AC2: types, constants, signature ---------------------------------------


def test_constants() -> None:
    assert GIT_LOG_SEARCH_MAX_COUNT == 20
    assert GIT_LOG_SEARCH_MAX_NOUNS == 8
    assert GIT_LOG_SEARCH_MAX_PATHS == 16
    assert GIT_LOG_SEARCH_TIME_CAP_SECONDS == 30.0


def test_dataclasses_frozen() -> None:
    hit = LogSearchHit(SHA, "2026-01-01T00:00:00Z", "s")
    with pytest.raises(dataclasses.FrozenInstanceError):
        hit.sha = "b"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        NounSearch("abc", "searched", ()).noun = "x"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        GitLogSearch(()).searches = ()  # type: ignore[misc]


def test_complete_all_searched() -> None:
    result = GitLogSearch((NounSearch("abc", "searched", ()),))
    assert result.complete is True


def test_complete_empty_is_vacuously_true() -> None:
    assert GitLogSearch(()).complete is True


@pytest.mark.parametrize("outcome", ["refused", "time_capped", "skipped"])
def test_complete_false_on_any_other_outcome(outcome: str) -> None:
    result = GitLogSearch((
        NounSearch("abc", "searched", ()),
        NounSearch("def", outcome, ()),  # type: ignore[arg-type]
    ))
    assert result.complete is False


def test_protocol_signature_defaults() -> None:
    assert hasattr(VCSClient, "git_log_search")
    params = inspect.signature(VCSClient.git_log_search).parameters
    assert params["since"].default is None
    assert params["paths"].default == ()
    assert params["rev"].default == "HEAD"
    assert params["max_count"].default == GIT_LOG_SEARCH_MAX_COUNT
    assert params["time_cap_seconds"].default == GIT_LOG_SEARCH_TIME_CAP_SECONDS


# -- AC3/AC4: argv ------------------------------------------------------------


def test_exact_argv(run: MagicMock) -> None:
    _client().git_log_search(
        ["token"], since="2026-06-01", paths=["a.py"], rev="main", max_count=5,
    )
    assert run.call_count == 1
    assert _argv(run.call_args) == [
        "git", "--literal-pathspecs", "log", "--no-color", "--no-textconv",
        "--no-ext-diff", "--max-count=5", "--format=%H%x1f%cI%x1f%s",
        "--since=2026-06-01", "-Stoken", "--end-of-options", "main", "--", "a.py",
    ]
    assert run.call_args.kwargs["cwd"] == "/repo"
    assert "shell" not in run.call_args.kwargs


def test_exact_argv_ac3_defaults(run: MagicMock) -> None:
    _client().git_log_search(
        ["GapTrust"], since="2026-10-01T00:00:00Z",
        paths=["maestro/evolution_fuel.py"],
    )
    assert _argv(run.call_args) == [
        "git", "--literal-pathspecs", "log", "--no-color", "--no-textconv",
        "--no-ext-diff", "--max-count=20", "--format=%H%x1f%cI%x1f%s",
        "--since=2026-10-01T00:00:00Z", "-SGapTrust", "--end-of-options",
        "HEAD", "--", "maestro/evolution_fuel.py",
    ]


def test_run_decodes_with_replacement(run: MagicMock) -> None:
    _client().git_log_search(["token"])
    assert run.call_args.kwargs["encoding"] == "utf-8"
    assert run.call_args.kwargs["errors"] == "replace"


def test_argv_without_since_or_paths(run: MagicMock) -> None:
    _client().git_log_search(["token"])
    argv = _argv(run.call_args)
    assert [a for a in argv if a.startswith("--since=")] == []
    assert argv[-1] == "--"
    assert argv[-2] == "HEAD"


def test_one_call_per_noun(run: MagicMock) -> None:
    nouns = ["alpha", "plan grounding", "--exec=rm -rf x"]
    _client().git_log_search(nouns)
    assert run.call_count == 3
    rests = []
    for call, noun in zip(run.call_args_list, nouns, strict=True):
        argv = _argv(call)
        pickaxe = [a for a in argv if a.startswith("-S")]
        assert pickaxe == ["-S" + noun]
        assert "--pickaxe-regex" not in argv
        assert "-G" not in argv
        rests.append([a for a in argv if a != "-S" + noun])
    assert rests[0] == rests[1]
    assert rests[1] == rests[2]


# -- AC5: noun refusal ---------------------------------------------------------


# A bare "-S" would consume "--end-of-options" as its pickaxe string, so an
# empty or malformed noun must never reach git.
@pytest.mark.parametrize(
    "bad", ["", "   ", "ab", "x" * 121, "a\x00b", "a\nb", "a\tb", "ab\x7fc"],
)
def test_bad_noun_refused_without_git(run: MagicMock, bad: str) -> None:
    result = _client().git_log_search([bad, "valid_noun"])
    assert result.searches[0] == NounSearch(bad, "refused", ())
    assert result.searches[1].outcome == "searched"
    assert run.call_count == 1
    assert "-Svalid_noun" in _argv(run.call_args)


@pytest.mark.parametrize("edge", ["abc", "x" * 120])
def test_noun_length_bounds_inclusive(run: MagicMock, edge: str) -> None:
    result = _client().git_log_search([edge])
    assert result.searches[0].outcome == "searched"
    assert run.call_count == 1


def test_noun_past_max_refused(run: MagicMock) -> None:
    nouns = [f"noun{i}" for i in range(9)]
    result = _client().git_log_search(nouns)
    assert run.call_count == 8
    assert result.searches[8] == NounSearch("noun8", "refused", ())
    assert result.complete is False


# -- AC6: whole-call refusal -------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"since": "yesterday"},
        {"since": "2026-10-01; rm"},
        {"rev": ""},
        {"rev": "-n1"},
        {"rev": "a b"},
        {"rev": "a\x00"},
        {"paths": [""]},
        {"paths": ["/etc/passwd"]},
        {"paths": ["maestro/../.."]},
        {"paths": [f"p{i}" for i in range(17)]},
        {"paths": ["a\x00b"]},
        {"since": "\u0662\u0660\u0662\u0666-10-01"},
        {"max_count": 0},
        {"max_count": GIT_LOG_SEARCH_MAX_COUNT + 1},
        {"paths": "a.py"},
        {"time_cap_seconds": float("nan")},
        {"time_cap_seconds": float("inf")},
        {"time_cap_seconds": 0.0},
        {"time_cap_seconds": -1.0},
    ],
)
def test_whole_call_refused(run: MagicMock, kwargs: dict[str, object]) -> None:
    result = _client().git_log_search(["alpha", "beta"], **kwargs)  # type: ignore[arg-type]
    assert run.call_count == 0
    assert result.searches == (
        NounSearch("alpha", "refused", ()), NounSearch("beta", "refused", ()),
    )


@pytest.mark.parametrize(
    "since",
    [
        "2026-06-01", "2026-10-01T00:00:00Z", "2026-10-01T00:00",
        "2026-10-01T00:00:00+02:00", "2026-10-01T00:00:00.123Z",
    ],
)
def test_since_accepted(run: MagicMock, since: str) -> None:
    result = _client().git_log_search(["alpha"], since=since)
    assert result.searches[0].outcome == "searched"
    assert f"--since={since}" in _argv(run.call_args)


# -- AC7: parsing --------------------------------------------------------------


def test_parse_single_hit(run: MagicMock) -> None:
    run.return_value = _ok(f"{SHA}\x1f2026-11-01T00:00:00Z\x1fadd token\n")
    result = _client().git_log_search(["token"])
    assert result.searches[0] == NounSearch(
        "token", "searched",
        (LogSearchHit(SHA, "2026-11-01T00:00:00Z", "add token"),),
    )


def test_parse_drops_bad_lines(run: MagicMock) -> None:
    lines = [
        f"{'A' * 40}\x1fd\x1fupper",
        f"{'a' * 39}\x1fd\x1fshort",
        f"{'g' * 40}\x1fd\x1fnonhex",
        f"{SHA}\x1fonly-two",
        "",
        f"{'b' * 64}\x1fd\x1fsha256",
    ]
    run.return_value = _ok("\n".join(lines))
    hits = _client().git_log_search(["token"]).searches[0].hits
    assert hits == (LogSearchHit("b" * 64, "d", "sha256"),)


def test_subject_capped(run: MagicMock) -> None:
    run.return_value = _ok(f"{SHA}\x1fd\x1f{'s' * 500}\x1fextra\n")
    hit = _client().git_log_search(["token"]).searches[0].hits[0]
    assert hit.subject == "s" * 200


def test_empty_stdout_is_searched(run: MagicMock) -> None:
    result = _client().git_log_search(["token"])
    assert result.searches[0] == NounSearch("token", "searched", ())


# -- AC8: time cap ----------------------------------------------------------


def test_timeout_marks_time_capped(run: MagicMock) -> None:
    run.side_effect = [subprocess.TimeoutExpired(["git"], 1), _ok()]
    result = _client().git_log_search(["alpha", "beta"])
    assert result.searches[0] == NounSearch("alpha", "time_capped", ())
    assert result.searches[1].outcome == "searched"


def test_timeout_kwarg_is_min_of_remaining() -> None:
    with (
        patch("maestro.vcs.subprocess.run", return_value=_ok()) as run,
        patch("maestro.vcs._monotonic", side_effect=[0.0, 0.0]),
    ):
        _client(timeout=30).git_log_search(["alpha"], time_cap_seconds=5.5)
    assert run.call_args.kwargs["timeout"] == 5.5


def test_timeout_kwarg_is_client_timeout_when_smaller() -> None:
    with (
        patch("maestro.vcs.subprocess.run", return_value=_ok()) as run,
        patch("maestro.vcs._monotonic", side_effect=[0.0, 0.0]),
    ):
        _client(timeout=3).git_log_search(["alpha"], time_cap_seconds=5.5)
    assert run.call_args.kwargs["timeout"] == 3


def test_budget_exhausted_skips_rest() -> None:
    with (
        patch("maestro.vcs.subprocess.run", return_value=_ok()) as run,
        patch("maestro.vcs._monotonic", side_effect=[0.0, 0.0, 31.0]) as clock,
    ):
        result = _client().git_log_search(
            ["alpha", "beta", "gamma"], time_cap_seconds=30.0,
        )
    assert [s.outcome for s in result.searches] == ["searched", "skipped", "skipped"]
    assert run.call_count == 1
    assert clock.call_count == 3


# -- AC9: loud failure ---------------------------------------------------------


def test_called_process_error_raises(run: MagicMock) -> None:
    run.side_effect = subprocess.CalledProcessError(
        128, ["git"], stderr="fatal: bad revision",
    )
    with pytest.raises(VCSError, match="fatal: bad revision"):
        _client().git_log_search(["alpha"])


def test_os_error_raises(run: MagicMock) -> None:
    run.side_effect = OSError("no git")
    with pytest.raises(VCSError):
        _client().git_log_search(["alpha"])


def test_non_timeout_vcs_error_reraised() -> None:
    client = _client()
    error = VCSError("boom")
    with (
        patch.object(client, "_run", side_effect=error),
        pytest.raises(VCSError) as info,
    ):
        client.git_log_search(["alpha"])
    assert info.value is error


# -- AC10: ast pin over the argv builder -------------------------------------

_ALLOWED = frozenset({
    "git", "--literal-pathspecs", "log", "--no-color", "--no-textconv",
    "--no-ext-diff", "--max-count=", "--format=%H%x1f%cI%x1f%s", "--since=",
    "-S", "--end-of-options", "--",
})
_DENIED = frozenset({
    "push", "commit", "reset", "checkout", "merge", "--exec", "--output",
    "-c", "--ext-diff", "--textconv", "--pickaxe-regex",
})


def _strip_docstring(func: ast.FunctionDef) -> None:
    first = func.body[0]
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
        func.body = func.body[1:]


def _load_vcs_tree() -> ast.Module:
    tree = ast.parse(VCS_PATH.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_git_log_search_argv":
            _strip_docstring(node)
    return tree


def _checked(tree: ast.AST) -> list[str]:
    builders = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "_git_log_search_argv"
    ]
    assert len(builders) == 1
    out = []
    for node in ast.walk(builders[0]):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if value not in _ALLOWED:
                out.append(f"unlisted: {value!r}")
            if value in _DENIED or value.startswith("--output"):
                out.append(f"denied: {value!r}")
    return out


def test_argv_builder_constants_pinned() -> None:
    assert _checked(_load_vcs_tree()) == []


def test_argv_builder_check_catches_seeded_fault() -> None:
    seeded = ast.parse(
        "def _git_log_search_argv(n):\n    return ['git', 'log', '--output=x']",
    )
    assert _checked(seeded) == ["unlisted: '--output=x'", "denied: '--output=x'"]


def test_git_log_search_never_passes_shell() -> None:
    tree = _load_vcs_tree()
    methods = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "SubprocessVCS"
        for node in node.body
        if isinstance(node, ast.FunctionDef) and node.name == "git_log_search"
    ]
    assert len(methods) == 1
    calls = [n for n in ast.walk(methods[0]) if isinstance(n, ast.Call)]
    assert calls
    assert [kw for c in calls for kw in c.keywords if kw.arg == "shell"] == []


def test_bare_str_nouns_refused_whole(run: MagicMock) -> None:
    result = _client().git_log_search("GapTrust")
    assert run.call_count == 0
    assert result.searches == (NounSearch("GapTrust", "refused", ()),)
