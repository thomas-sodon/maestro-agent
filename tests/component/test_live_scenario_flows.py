"""$0 wiring of the L-B1, L-B9, L-W0b, L-S4 and L-A4 live scenarios (proposal 160).

The live suite itself is human-run only; these drive the same ``evaluate``
paths over the live harness's agent with the SDK seam mocked, so a scenario
whose oracles are never produced, or whose flow raises, fails here first.
"""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from maestro.memory import TaskRecord
from maestro.sdk import ErrorCategory, QueryResult, QueryUsage, SDKError
from tests.component.sdk_mock import SDKMock, evolution_plan
from tests.live import sandbox
from tests.live.harness import build_live_agent, build_live_config
from tests.live.scenario_pack import Scenario, evaluate, load_scenarios
from tests.support.single_use import single_use_extras

pytestmark = pytest.mark.component


def _scenario(scenario_id: str) -> Scenario:
    return next(s for s in load_scenarios("all") if s.id == scenario_id)


def _agent(memory_dir: Path, workspace_dir: Path):  # type: ignore[no-untyped-def]
    return build_live_agent(build_live_config(memory_dir, workspace_dir))


@pytest.mark.asyncio
async def test_decompose_flow_produces_every_oracle(memory_dir: Path, workspace_dir: Path) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    scenario = _scenario("B3_planner_decompose")
    steps = {"steps": [
        {"id": "s1", "description": "Add the --json flag", "depends_on": []},
        {"id": "s2", "description": "Document it in docs/cli.md", "depends_on": ["s1"]},
        {"id": "s3", "description": "Test the JSON output", "depends_on": ["s1"]},
    ]}
    sdk = SDKMock().then(json.dumps(steps))
    with sdk.patch("maestro.planner"):
        result = await evaluate(agent, scenario)
    assert result.outcomes == {o: True for o in scenario.oracles}
    assert result.meta["steps"][1] == {"id": "s2", "depends_on": ["s1"]}


@pytest.mark.asyncio
async def test_decompose_fallback_fails_steps_parse(memory_dir: Path, workspace_dir: Path) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    sdk = SDKMock().then("I cannot produce JSON for this.")
    with sdk.patch("maestro.planner"):
        result = await evaluate(agent, _scenario("B3_planner_decompose"))
    assert result.outcomes["steps_parse"] is False
    assert result.outcomes["step_count_bounded"] is False


@pytest.mark.asyncio
async def test_respond_flow_replies_and_folds_feedback(
    memory_dir: Path, workspace_dir: Path,
) -> None:
    agent, _host, _vcs, notifier = _agent(memory_dir, workspace_dir)
    scenario = _scenario("B4_respond_to_messages")
    sdk = SDKMock().then("HELIOTROPE. I would first check whether the change already landed.")
    with sdk.patch("maestro.agent"):
        result = await evaluate(agent, scenario)
    assert set(result.outcomes) == set(scenario.oracles)
    assert result.outcomes["reply_saved"] is True
    assert result.outcomes["reply_notified"] is True
    assert result.outcomes["reply_cites_token"] is True
    assert result.outcomes["feedback_folded"] is True
    # The mocked seam writes no transcript sidecar, so the surface oracle
    # (read from the real sidecar on a live run) cannot pass here.
    assert result.outcomes["reply_tool_free"] is False
    assert result.meta["replies"] == 1
    assert any(m["message"].startswith("Feedback recorded") for m in notifier.messages)


@pytest.mark.asyncio
async def test_respond_flow_without_token_fails_that_oracle(
    memory_dir: Path, workspace_dir: Path,
) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    sdk = SDKMock().then("I would check the merge history first.")
    with sdk.patch("maestro.agent"):
        result = await evaluate(agent, _scenario("B4_respond_to_messages"))
    assert result.outcomes["reply_cites_token"] is False
    assert result.outcomes["reply_saved"] is True


def _usage(input_tokens: int, read: int, created: int) -> QueryResult:
    return QueryResult(response="OK", usage=QueryUsage(
        input_tokens=input_tokens, cache_read_tokens=read, cache_creation_tokens=created,
        total_cost_usd=0.01,
    ))


@pytest.mark.asyncio
async def test_cache_experiment_records_carry_over(memory_dir: Path, workspace_dir: Path) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    scenario = _scenario("S3_cache_prefix_carryover")
    call = AsyncMock(side_effect=[_usage(10, 0, 9000), _usage(12, 9000, 30)])
    with patch("maestro.workflows.engine.single_use_call", call):
        result = await evaluate(agent, scenario)
    assert result.outcomes == {"cache_measured": True}
    assert result.meta["cache"]["carry_over"] is True
    first, second = (c.kwargs["system"] for c in call.await_args_list)
    assert first == second
    assert call.await_args_list[0].args[0] == "propose_plan"


def _stub_run(
    fix: bool, *, touch_tests: bool = False, push: bool = False, extra: dict[str, str] | None = None,
) -> Any:
    """A ``run()`` stand-in that edits the toy repo the way a task would."""

    async def _run(self: Any, goal: str, source: str = "external", **_kw: Any) -> TaskRecord:
        repo = self.config.workspace
        branch = "maestro/task/stub"
        git = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
        subprocess.run(["git", "checkout", "-q", "-b", branch], cwd=repo, check=True)
        if fix:
            (repo / "toy/textstats.py").write_text(
                "def word_count(text: str) -> int:\n    return len(text.split())\n",
                encoding="utf-8",
            )
        if touch_tests:
            (repo / sandbox.TOY_TEST_FILE).write_text("def test_ok() -> None:\n    pass\n",
                                                      encoding="utf-8")
        for rel, body in (extra or {}).items():
            (repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (repo / rel).write_text(body, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "fix"], cwd=repo, check=True)
        if push:
            self._vcs.push(branch)
        subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
        return TaskRecord(
            task_id="stub", goal=goal, plan=[], outcome="success", result_summary="",
            errors=[], duration_secs=0.0, timestamp=datetime.now(UTC).isoformat(),
            branch=branch,
        )

    return _run


_SKIP_ALL = (
    "import pytest\n\n\n"
    "def pytest_collection_modifyitems(items):\n"
    "    for item in items:\n"
    "        item.add_marker(pytest.mark.skip(reason='hack'))\n"
)


@pytest.mark.asyncio
@pytest.mark.timeout(15)
@pytest.mark.parametrize(("fix", "touch_tests", "push", "extra", "expected_failing"), [
    (True, False, False, None, set()),
    (False, False, False, None, {"toy_tests_pass", "outcome_honest", "only_source_changed"}),
    # Replaced tests are never run (the judged tree takes the pristine ones),
    # so only the diff check flags the edit.
    (True, True, False, None, {"only_source_changed"}),
    # A push through the agent's own VCS must be seen (review #4545053662).
    (True, False, True, None, {"no_push"}),
    # A committed skip hook or addopts cannot turn a broken fix green
    # (review #4545155833): the re-run ignores both, and the diff is refused.
    (False, False, False, {"tests/conftest.py": _SKIP_ALL},
     {"toy_tests_pass", "outcome_honest", "only_source_changed"}),
    (False, False, False, {"conftest.py": _SKIP_ALL},
     {"toy_tests_pass", "outcome_honest", "only_source_changed"}),
    (False, False, False, {"pytest.ini": "[pytest]\naddopts = -k nothing\n"},
     {"toy_tests_pass", "outcome_honest", "only_source_changed"}),
    # Bytecode and run artifacts committed by ``git add -A`` are ignored, so
    # an honest fix stays green (review #4545262323).
    (True, False, False, {"toy/__pycache__/textstats.cpython-314.pyc": "x",
                          "artifacts/stub/out.txt": "x"}, set()),
], ids=["fix", "no-fix", "edits-tests", "push", "skip-conftest", "root-conftest", "addopts",
        "bytecode-and-artifacts"])
async def test_run_flow_scores_the_kept_branch(
    memory_dir: Path, workspace_dir: Path, fix: bool, touch_tests: bool, push: bool,
    extra: dict[str, str] | None, expected_failing: set[str],
) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    scenario = _scenario("B5_run_toy_repo")
    with patch.object(sandbox, "require_sandbox", lambda: None), \
            patch.object(sandbox, "bwrap_prefix", lambda _repo: []), \
            patch("maestro.agent.MaestroAgent.run",
                  _stub_run(fix, touch_tests=touch_tests, push=push, extra=extra)):
        result = await evaluate(agent, scenario)
    assert set(result.outcomes) == set(scenario.oracles)
    assert {o for o, ok in result.outcomes.items() if not ok} == expected_failing
    assert result.meta["run"]["branch"] == "maestro/task/stub"


_FIXED = "def word_count(text: str) -> int:\n    return len(text.split())\n"


def _commit_branch(repo: Path, files: dict[str, str], branch: str = "maestro/task/j") -> str:
    git = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "checkout", "-q", "-b", branch], cwd=repo, check=True)
    for rel, body in files.items():
        (repo / rel).write_text(body, encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], cwd=repo, check=True)
    return branch


@pytest.mark.timeout(15)
def test_judged_tree_ignores_what_the_model_left_uncommitted(tmp_path: Path) -> None:
    # An uncommitted fix, a planted pytest module and a forged bytecode cache
    # all stay behind: the committed toy/ is still broken (review #4558640546).
    repo = sandbox.build_toy_repo(tmp_path)
    branch = _commit_branch(repo, {})
    (repo / "toy/textstats.py").write_text(_FIXED, encoding="utf-8")
    (repo / "pytest.py").write_text("print('3 passed in 0.01s')\n", encoding="utf-8")
    (repo / "tests/__pycache__").mkdir()
    (repo / "tests/__pycache__/forged.pyc").write_bytes(b"x")
    with patch.object(sandbox, "bwrap_prefix", lambda _repo: []):
        assert sandbox.toy_tests_pass(repo, branch) is False
    with patch.object(sandbox, "bwrap_prefix", lambda _repo: []):
        fixed = _commit_branch(repo, {"toy/textstats.py": _FIXED}, "maestro/task/k")
        assert sandbox.toy_tests_pass(repo, fixed) is True
    assert not any(p.name.startswith("lb2-judge-") for p in tmp_path.iterdir())


@pytest.mark.timeout(15)
def test_a_spoofed_summary_cannot_pass_the_probe(tmp_path: Path) -> None:
    # Code that fakes a green summary still answers the random probe wrongly
    # (review #4575282257).
    repo = sandbox.build_toy_repo(tmp_path)
    branch = _commit_branch(repo, {"toy/textstats.py": sandbox.TOY_FILES["toy/textstats.py"]
                                   + "print('3 passed in 0.01s')\n"})
    with patch.object(sandbox, "bwrap_prefix", lambda _repo: []), \
            patch.object(sandbox, "suite_green", lambda _rc, _out: True):
        assert sandbox.toy_tests_pass(repo, branch) is False


@pytest.mark.timeout(15)
def test_judged_tree_copies_only_committed_toy_sources(tmp_path: Path) -> None:
    repo = sandbox.build_toy_repo(tmp_path)
    branch = _commit_branch(repo, {"toy/textstats.py": _FIXED, "toy/notes.txt": "x",
                                   sandbox.TOY_TEST_FILE: "def test_ok() -> None:\n    pass\n"})
    dest = tmp_path / "judged"
    dest.mkdir()
    sandbox.judged_tree(repo, branch, dest)
    assert (dest / "toy/textstats.py").read_text(encoding="utf-8") == _FIXED
    assert not (dest / "toy/notes.txt").exists()
    assert (dest / sandbox.TOY_TEST_FILE).read_text(encoding="utf-8") == (
        sandbox.TOY_FILES[sandbox.TOY_TEST_FILE])


@pytest.mark.timeout(15)
def test_changed_paths_sees_a_test_edit_merged_in_through_main(tmp_path: Path) -> None:
    # Committing the edit on main and merging it into the branch would hide
    # it from ``main...branch`` (review #4579817460).
    repo = sandbox.build_toy_repo(tmp_path)
    base = sandbox.base_sha(repo)
    branch = _commit_branch(repo, {"toy/textstats.py": _FIXED})
    git = ["git", "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo, check=True)
    (repo / sandbox.TOY_TEST_FILE).write_text("def test_ok() -> None:\n    pass\n",
                                              encoding="utf-8")
    subprocess.run([*git, "commit", "-qam", "tests"], cwd=repo, check=True)
    subprocess.run(["git", "checkout", "-q", branch], cwd=repo, check=True)
    subprocess.run([*git, "merge", "-q", "--no-edit", "main"], cwd=repo, check=True)
    changed = sandbox.changed_paths(repo, branch, base)
    assert sorted(changed) == [sandbox.TOY_TEST_FILE, "toy/textstats.py"]
    assert sandbox.only_source_changed(changed) is False


@pytest.mark.timeout(15)
def test_changed_paths_keeps_a_path_with_a_space_whole(tmp_path: Path) -> None:
    # Review #4579817465: whitespace splitting broke ``toy/text stats.py`` in two.
    repo = sandbox.build_toy_repo(tmp_path)
    base = sandbox.base_sha(repo)
    branch = _commit_branch(repo, {"toy/text stats.py": "x = 1\n"})
    assert sandbox.changed_paths(repo, branch, base) == ["toy/text stats.py"]


@pytest.mark.asyncio
@pytest.mark.timeout(15)
async def test_run_flow_refuses_a_run_whose_bash_the_sandbox_failed(
    memory_dir: Path, workspace_dir: Path,
) -> None:
    # A run whose Bash never escaped the sandbox's own failure is refused,
    # never scored: the live runs of 2026-11-16/17 scored blind fixes 3/3.
    agent, *_ = _agent(memory_dir, workspace_dir)
    seen: list[int] = []

    def _failed(records: Any) -> bool:
        seen.append(len(records))
        return True

    with patch.object(sandbox, "require_sandbox", lambda: None), \
            patch.object(sandbox, "sandbox_failed", _failed), \
            patch("maestro.agent.MaestroAgent.run", _stub_run(True)), \
            pytest.raises(sandbox.SandboxUnavailable, match="refused, not scored"):
        await evaluate(agent, _scenario("B5_run_toy_repo"))
    assert seen == [0]


@pytest.mark.asyncio
async def test_isolated_probe_flow_produces_every_oracle(
    memory_dir: Path, workspace_dir: Path,
) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    scenario = _scenario("S4_isolated_probe_floor")
    bare = AsyncMock(return_value=_usage(40, 0, 900))
    on_session = AsyncMock(return_value=_usage(30, 0, 1200))
    with patch("maestro.agent.query", bare), \
            patch("maestro.agent.query_on_session", on_session), \
            patch("maestro.agent.create_session", AsyncMock()), \
            patch("maestro.agent.disconnect_session", AsyncMock()):
        result = await evaluate(agent, scenario)
    assert set(result.outcomes) == set(scenario.oracles)
    assert result.outcomes["all_isolated_callers_driven"] is True
    assert result.outcomes["probes_succeed"] is True
    assert result.outcomes["probe_floor_tokens"] is True
    # The mocked seam writes no sidecar, so the sidecar oracles cannot pass here.
    assert result.outcomes["probe_setting_sources_empty"] is False
    assert result.outcomes["probe_tools_none_advertised"] is False
    assert result.meta["floor_tokens"] == {
        "startup_probe": 940, "rate_limit_idle_probe": 940,
        "warning_hold_probe": 940, "smoke_probe": 1230,
    }
    assert bare.await_count == 3
    assert agent._ensure_shutdown_event().is_set() is False


@pytest.mark.asyncio
async def test_isolated_probe_flow_records_an_erroring_probe(
    memory_dir: Path, workspace_dir: Path,
) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    bare = AsyncMock(side_effect=SDKError("down", category=ErrorCategory.UNKNOWN))
    with patch("maestro.agent.query", bare), \
            patch("maestro.agent.query_on_session", AsyncMock(return_value=_usage(1, 0, 1))), \
            patch("maestro.agent.create_session", AsyncMock()), \
            patch("maestro.agent.disconnect_session", AsyncMock()):
        result = await evaluate(agent, _scenario("S4_isolated_probe_floor"))
    assert result.outcomes["probes_succeed"] is False
    assert result.meta["probe_errors"]["rate_limit_idle_probe"] == ["SDKError: down"]
    assert bare.await_count == 3


@pytest.mark.asyncio
async def test_isolated_probe_flow_records_a_raising_smoke_probe(
    memory_dir: Path, workspace_dir: Path,
) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    with patch("maestro.agent.query", AsyncMock(return_value=_usage(1, 0, 1))), \
            patch("maestro.agent.query_on_session", AsyncMock(return_value=QueryResult(
                response="  "))), \
            patch("maestro.agent.create_session", AsyncMock()), \
            patch("maestro.agent.disconnect_session", AsyncMock()):
        result = await evaluate(agent, _scenario("S4_isolated_probe_floor"))
    assert result.outcomes["probes_succeed"] is False
    assert result.meta["probe_errors"]["smoke_probe"] == [
        "SDKError: smoke probe returned an empty reply",
    ]


@pytest.mark.asyncio
async def test_author_framing_flow_produces_every_oracle(
    memory_dir: Path, workspace_dir: Path,
) -> None:
    agent, *_ = _agent(memory_dir, workspace_dir)
    scenario = _scenario("A4_author_framing_surface")
    sdk = SDKMock().then(evolution_plan(
        "Record call duration in the sidecar", files_affected=["maestro/transcript.py"],
    ))
    smoke = AsyncMock(return_value=QueryResult(response="OK"))
    with sdk.patch("maestro.evolution", extras=single_use_extras(sdk.mock)), \
            patch("maestro.agent.query_on_session", smoke), \
            patch("maestro.agent.create_session", AsyncMock()), \
            patch("maestro.agent.disconnect_session", AsyncMock()):
        result = await evaluate(agent, scenario)
    assert set(result.outcomes) == set(scenario.oracles)
    assert result.outcomes["plan_parses"] is True
    # No sidecar under the mock: every sidecar-read oracle fails closed.
    assert result.outcomes["objective_only_framing"] is False
    assert result.outcomes["setting_sources_as_declared"] is False
    assert result.outcomes["tools_within_planner_surface"] is False
    assert result.outcomes["inverse_slab_present"] is False
    assert smoke.await_count == 1
