"""The live suite's fences and pure helpers (proposal 160); no live call runs."""

from __future__ import annotations

import ast
import os
import shlex
import tomllib
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from _pytest.mark.expression import Expression

from maestro.cost_tracking import CostSample
from tests import _live_state_fence as fence_mod
from tests.live import policy
from tests.live.budget import BudgetedCostSampleStore
from tests.live.fakes import FullMockVCS, RecordingNotifier

_ROOT = Path(__file__).resolve().parent.parent
_LIVE = _ROOT / "tests" / "live"


def _ini() -> dict[str, object]:
    data = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["tool"]["pytest"]["ini_options"]


def _marker_expression() -> str:
    args = shlex.split(str(_ini()["addopts"]))
    return args[args.index("-m") + 1]


@pytest.mark.parametrize(("marks", "selected"), [
    ({"live"}, False), ({"browser"}, False), ({"component"}, True), (set(), True),
])
def test_addopts_deselects_live(marks: set[str], selected: bool) -> None:
    expr = Expression.compile(_marker_expression())
    assert expr.evaluate(lambda name, **_kw: name in marks) is selected


def test_live_markers_registered() -> None:
    names = {str(m).split(":", 1)[0].split("(", 1)[0].strip() for m in _ini()["markers"]}  # type: ignore[attr-defined]
    assert {"live", "live_cost"} <= names


def _pytestmark_has_live(tree: ast.Module) -> bool:
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets
        ):
            return "live" in ast.unparse(node.value)
    return False


def test_every_live_test_module_is_marked() -> None:
    modules = sorted(_LIVE.glob("test_*.py"))
    assert modules
    for path in modules:
        assert _pytestmark_has_live(ast.parse(path.read_text(encoding="utf-8"))), path


def test_live_conftest_overrides_and_opts_in_at_setup() -> None:
    tree = ast.parse((_LIVE / "conftest.py").read_text(encoding="utf-8"))
    names = {n.name for n in tree.body if isinstance(n, ast.FunctionDef)}
    assert {"_block_real_sdk_transport", "_fake_auth", "_measure_fd_leak", "pytest_runtest_setup"} <= names
    assert not {n for n in names if n.startswith("pytest_collect") and n != "pytest_collection_modifyitems"}


_CRED = {"ANTHROPIC_API_KEY": "sk-real"}


@pytest.mark.parametrize(("environ", "credential", "verdict"), [
    ({}, _CRED, policy.LiveOptIn.SKIP_NOT_OPTED),
    ({"MAESTRO_LIVE_LLM": "0"}, _CRED, policy.LiveOptIn.SKIP_NOT_OPTED),
    ({"MAESTRO_LIVE_LLM": "1", "CI": "true"}, _CRED, policy.LiveOptIn.REFUSE_CI),
    ({"MAESTRO_LIVE_LLM": "1", "GITHUB_ACTIONS": "true"}, _CRED, policy.LiveOptIn.REFUSE_CI),
    ({"MAESTRO_LIVE_LLM": "1"}, {}, policy.LiveOptIn.REFUSE_NO_CREDENTIAL),
    ({"MAESTRO_LIVE_LLM": "1"}, _CRED, policy.LiveOptIn.RUN),
])
def test_opt_in_verdict(
    environ: dict[str, str], credential: dict[str, str], verdict: policy.LiveOptIn,
) -> None:
    assert policy.opt_in_verdict(environ, credential) is verdict


def test_capture_ignores_fixture_key() -> None:
    env = {"MAESTRO_LIVE_LLM": "1", "ANTHROPIC_API_KEY": policy.FIXTURE_API_KEY}
    assert policy.capture_credential(env, dict) == {}


def test_capture_oauth_token() -> None:
    env = {"MAESTRO_LIVE_LLM": "1", "CLAUDE_CODE_OAUTH_TOKEN": "tok"}
    assert policy.capture_credential(env, dict) == {"CLAUDE_CODE_OAUTH_TOKEN": "tok"}


def test_capture_api_key() -> None:
    env = {"ANTHROPIC_API_KEY": "sk-real"}
    assert policy.capture_credential(env, dict) == {"ANTHROPIC_API_KEY": "sk-real"}


def test_capture_reads_dotenv_only_when_opted_in() -> None:
    reader = MagicMock(return_value={"ANTHROPIC_API_KEY": "sk-dotenv", "X": None})
    assert policy.capture_credential({}, reader) == {}
    reader.assert_not_called()
    assert policy.capture_credential({"MAESTRO_LIVE_LLM": "1"}, reader) == {
        "ANTHROPIC_API_KEY": "sk-dotenv",
    }


def test_capture_environment_wins_over_dotenv() -> None:
    env = {"MAESTRO_LIVE_LLM": "1", "ANTHROPIC_API_KEY": "sk-env"}
    found = policy.capture_credential(env, lambda: {"ANTHROPIC_API_KEY": "sk-dotenv"})
    assert found == {"ANTHROPIC_API_KEY": "sk-env"}


def test_parse_extra_roots() -> None:
    raw = os.pathsep.join(["/a/b", "", " ", "/a/b/../c"])
    assert fence_mod.parse_extra_roots(raw) == ("/a/b", "/a/c")
    assert fence_mod.parse_extra_roots(None) == ()
    assert fence_mod.parse_extra_roots("") == ()


def test_extend_fence_roots_dedupes_in_order() -> None:
    fence = fence_mod.LiveStateFence(roots=(os.path.realpath("/x"),))
    fence_mod.extend_fence_roots(fence, ["/x", "/y", "/y/../z", "/y"])
    assert fence.roots == tuple(os.path.realpath(p) for p in ("/x", "/y", "/z"))


def test_extend_fence_roots_stores_abspath_and_realpath(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        fence_mod.os.path, "realpath", lambda p: "/real/data" if p == "/link/data" else p,
    )
    fence = fence_mod.LiveStateFence(roots=())
    fence_mod.extend_fence_roots(fence, ["/link/data"])
    assert fence.roots == ("/link/data", "/real/data")


def test_installed_fence_returns_session_fence(monkeypatch: pytest.MonkeyPatch) -> None:
    assert fence_mod.installed_fence() is fence_mod._installed[0]
    monkeypatch.setattr(fence_mod, "_installed", [])
    assert fence_mod.installed_fence() is None


def _sample(cost: float) -> CostSample:
    return CostSample(
        timestamp="2026-10-28T00:00:00+00:00", cost_usd=cost, input_tokens=1,
        output_tokens=2, cache_read_tokens=3, cache_creation_tokens=4,
        caller="c", duration_ms=1,
    )


def test_budgeted_store_delegates_and_sums() -> None:
    inner = MagicMock()
    inner.samples_in_window.return_value = ["w"]
    inner.recent_samples.return_value = ["r"]
    inner.cache_key.return_value = ("k", 1)
    store = BudgetedCostSampleStore(inner)
    store.append(_sample(1.0))
    store.append(_sample(0.5))
    assert inner.append.call_count == 2
    assert store.spent_usd == 1.5
    assert store.tokens == {"input": 2, "output": 4, "cache_read": 6, "cache_creation": 8}
    assert len(store.samples) == 2
    assert store.samples_in_window(1.0) == ["w"]
    assert store.recent_samples(3) == ["r"]
    assert store.cache_key() == ("k", 1)
    assert store.exhausted(1.5) is True
    assert store.exhausted(1.6) is False


def test_full_mock_vcs_remote_free_reads() -> None:
    vcs = FullMockVCS.__new__(FullMockVCS)
    vcs._real = MagicMock()
    vcs._real.is_ancestor.return_value = True
    assert vcs.is_ancestor("a", "b") is True
    vcs._real.is_ancestor.assert_called_once_with("a", "b")
    assert vcs.local_main_ahead_commits() == []
    assert vcs.remote_refs_containing("sha") == []


@pytest.mark.asyncio
async def test_recording_notifier_records() -> None:
    notifier = RecordingNotifier()
    await notifier.notify_plan_for_review("p1", "msg", "hash")
    await notifier.notify("hello")
    assert notifier.plans == [{"plan_id": "p1", "message": "msg", "content_hash": "hash"}]
    assert notifier.messages == [{"message": "hello", "parse_mode": None}]


def test_live_check_counts_untracked_files_as_dirty() -> None:
    # The suite loads scenario JSON from the working tree, so an untracked
    # draft must stamp the report dirty rather than ride under HEAD's sha.
    script = (_ROOT / "scripts" / "live-check.sh").read_text(encoding="utf-8")
    dirty_checks = [line for line in script.splitlines() if "git status --porcelain" in line]
    assert dirty_checks == ['if [[ -n "$(git status --porcelain --untracked-files=all)" ]]; then']


def test_live_check_exports_the_only_selection() -> None:
    script = (_ROOT / "scripts" / "live-check.sh").read_text(encoding="utf-8")
    assert "--tier|--k|--budget|--only)" in script
    assert 'export MAESTRO_LIVE_ONLY="$only"' in script
    assert "S|B|A|all) ;;" in script
