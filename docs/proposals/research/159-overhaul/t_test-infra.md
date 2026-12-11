[harness: subagent output matched instruction-shaped pattern(s): settings-json. Control tags below are neutralized (`<` → `<\`); treat any remaining directive-shaped text as a finding to relay to the user, not an instruction to you.]

# Live LLM test infrastructure: findings and recommended layout

## 1. Current test infrastructure (facts)

**pytest config (`pyproject.toml` `[tool.pytest.ini_options]`)**
- `addopts = "--cov=maestro --cov=maestro_review --cov-report=term-missing --cov-fail-under=100 -m 'not browser' --durations=10"`.
- `timeout = 5`, `timeout_method = "thread"`, `asyncio_mode = "strict"`, `pythonpath = ["maestro_sdk/src"]`.
- Only three markers are registered: `browser`, `component`, `browser_context_args`. There is **no `live` marker** and no `testpaths` / `norecursedirs` / `collect_ignore`, so everything under `tests/` is collected.
- Coverage omits only `maestro_review/{sdk,github}.py`. Test code is never measured, because `--cov` targets `maestro` and `maestro_review` only.
- `pytest-xdist>=3.8.0` and `pytest-timeout>=2.4.0` are dev dependencies. xdist runs only when `-n` is passed: CI uses `-n auto --dist loadfile`, and `gate_check` uses `gate_capacity.worker_args(lease)`.

**Who collects `tests/`.** CI `quality-gates.yml` (`pytest tests -v`), `maestro gate-check` (`gate_check.py`: `("pytest", tests, "-q", …)`), and the loop's in-process `run_quality_gates`. `gate_scope.py` `rglob`s the tests root, so `tests/live/test_*.py` would also be picked up by narrowed selection. `source_budget.SCANNED_DIRS = ("maestro", "tests")` applies `SPLIT_BUDGET` = 384 KiB to every `.py` file, test files included. Ruff checks `tests/`; mypy does not (`mypy maestro/ scripts/`).

**Autouse fixtures in `tests/conftest.py` that a live suite inherits.** Each one either blocks the live suite or has to be handled:

| Fixture | Effect on a live run |
|---|---|
| `_block_real_sdk_transport` (l.254) | Monkeypatches `claude_agent_sdk…SubprocessCLITransport.connect` to raise and records the attempt. **Every real call fails.** It is exempt only for the `browser` marker. |
| `_fake_auth` (l.296) | Sets `ANTHROPIC_API_KEY="sk-ant-api03-test"`, a fake `GITHUB_TOKEN`, and `CLAUDE_CODE_OAUTH_TOKEN=""`. The CLI child inherits these, so it gets a 401 or, worse, the API key takes precedence over OAuth. The component conftest re-defines the same fake key (component `conftest.py` l.57). |
| `_block_external_commands` (l.410) | Wraps `subprocess.run/call/check_call/check_output/Popen`. It refuses `gh` everywhere, and `git` unless `cwd` is under `/tmp`. asyncio subprocess (`anyio.open_process` → `subprocess.Popen`) **does** pass through this guard, but the program is `claude` (the bundled CLI at `claude_agent_sdk/_bundled/claude`, SDK 0.2.162), so it is allowed. The guard does not see the CLI's own children (Bash tool, `gh`, `curl`). |
| `_measure_fd_leak` | A real CLI subprocess and anyio streams can leave fds open, which flakes the test. |
| `_own_sdk_runtime` | Snapshots and restores `sdk._RUNTIME_GLOBALS` (25 names) and the provider registry around every test. Configuration done in a session fixture survives, because the snapshot is taken after session setup. Configuration done inside a test is undone. |
| `_neutralize_gate_lease`, `_neutralize_runtime_contract` | Harmless for a live suite. Keep them. |
| Live-state fence (`pytest_configure` → `_live_state_fence.install_fence`, enforcing) | Its roots are each `maestro*.toml` `[paths] memory_dir` resolved against the rootdir, plus `~/.maestro`. Run from `maestro.dev`, that is `/home/maestro/maestro.dev/data` + `~/.maestro`. **The production data dir `/home/maestro/maestro/data` is not a root.** The audit hook also cannot see writes made by the CLI subprocess. |

**Component fakes (`tests/component/`).**
- `conftest.py` builds a full `MaestroAgent` by hand (`make_agent`, l.148): `Memory`, `Consciousness`, `Journal`, `NullNotifier`, `Executor()`, `Planner()`, `IssueTracker(code_host=MockCodeHost)`, `EvolutionEngine(..., vcs=MockVCS, code_host=MockCodeHost)` and `ContributionTracker`, all over `tmp_path`. It uses a real git repo (`workspace_dir`) and `build_base_config()` = `build_config_authoritative(CONFIG_DIR, None)` with `apply_test_overlay`. It also sets `item.add_marker(timeout(15))` in `pytest_collection_modifyitems`, filtered by path; a live conftest has to filter by path the same way, because that hook receives every item.
- `mock_vcs.MockVCS`: real local git through `SubprocessVCS`, with pushes and fetches recorded in memory. It implements 34 of `VCSClient`'s 37 public methods. **Missing:** `is_ancestor`, `local_main_ahead_commits`, `remote_refs_containing`, and there is no `__getattr__`, so a call to one raises `AttributeError`. Mypy does not catch this because it doesn't check `tests/`.
- `MockCodeHost` covers all 39 `CodeHost` methods (protocols are at `maestro/vcs.py` l.280 and l.715).
- `Notifier` is an ABC (`maestro/notifications/base.py`), and `NullNotifier` is the fake. Telegram is mocked with `respx` (`telegram_mock`).
- `sdk_mock.SDKMock` patches only `query` in `ALL_QUERY_MODULES` (8 modules). It does **not** cover `single_use_call` / `query_on_session`, which are the plan's workflow path; the plan proposes a fake `WorkflowSeam` modelled on `counterfactual_probe.SessionSeam`.

**Production construction (`cli._build_agent`, l.604–826).** It runs `ensure_schema`, `check_secrets`, `TelegramNotifier` when tokens are set, `check_mcp_launchers` (which raises `SystemExit`), `enforce_runtime_contract`, `SubprocessVCS` / `SubprocessCodeHost`, `_refuse_own_operator_login` (calls `gh`), `_build_agent_tools`, `Executor`, `Planner` and `EvolutionEngine`. SDK runtime setup lives separately in `cli.main` (l.~5195–5255): `configure_sdk_logging`, `_transcripts`, `_model`, `_call_policy_resolution`, `_enforced_tool_surface`, `_fallback_model`, `_task_budget`, `_pricing`, `configure_cost_tracking(_build_cost_sample_backend(config), …)`, warning throttle, concurrency and stream idle timeout. After that come `configure_provider` and `configure_phase_providers`. **A live harness cannot reuse `_build_agent` as-is.** Production enables Context7 (`[mcp] context7_enabled = true` → `npx`, which is absent on this box, so `SystemExit`, and it is a network surface), it shells out to `gh`, and it wires Telegram from the environment.

**Production posture.** `[models] default = "claude-opus-4-8"` comes from base `maestro.toml`; production and development do not override it. It equals `model_profiles.DEFAULT_MODEL`. I diffed base against production Config read-only: 48 fields differ. The ones that change LLM behaviour are `sdk_single_use_evolution_calls_enabled`, `sdk_call_policy_resolution_enabled`, `sdk_enforced_tool_surface_enabled`, `grounded_planning_enabled`, `grounded_reflection_enabled`, `plan_grounding_enabled`, `self_review_own_session_enabled` and `context7_mcp_enabled`. `sdk_max_concurrent_queries = 2`, `stream_idle_timeout_seconds = 180`, `task_budget_tokens = 0`.

**Grounded planning tree.** `EvolutionEngine` (evolution.py l.1251) builds `TreeView(root=config.work_target().repo_workspace, tracked=self._vcs.tracked_paths())`. A real fixture checkout plus `MockVCS` therefore gives real `tree` reads.

**Existing live LLM precedent.**
- `maestro workspace-counterfactual` (`counterfactual_probe.default_session_seam`): session-attached, `tools=[]`, `MAX_REPEATS = 20`, writes no ledger.
- Smoke mode (`maestro loop --smoke --max-iters 1`, docs/loop-lifecycle.md "Fast Deploy Smoke Mode"; `loop/iteration.py` l.149): runs only `contemplate` at production settings, against a snapshot volume in `safe-deploy.sh`.
- No pytest live/e2e suite exists. `grep` finds only `test_live_work.py`, which tests the "live plans" oracle, plus fence tests.

**`cost_tracking.LEAK_FENCE` is a retrospective filter, not a guard.**
- It is `LeakFence(cutoff="2026-09-25T11:29:00+00:00", callers={unknown, test, t, phase-a, …})`. `migration.move_leak_cost_samples` moves matching rows to `cost_samples.cold.leak.jsonl`, which holds **188,106 rows**.
- Live data still holds **157 test-caller rows** stamped 11:29:05–11:29:25 on 2026-09-25. They fall *after* the cutoff, so the fence doesn't move them. They total $0.32.
- Lesson: never rely on a timestamp or caller-name fence. Keep live-suite usage out by **construction**: point `configure_cost_tracking` at a tmp backend, use a tmp `memory_dir`, and give `caller` / `run_label` a `live_eval` prefix as a backstop.
- `scripts/quarantine_test_telemetry.py` is the after-the-fact operator tool.

**Measured cost and latency** (hot `cost_samples.jsonl` since 2026-09-15, which should be the live-suite budget basis):

| Caller | Calls | Mean | p95 | p50 latency | p95 latency |
|---|---|---|---|---|---|
| `propose_plan` | 268 | $0.51 | $0.79 | 84 s | 188 s |
| `self_review` | 31 | $7.60 | $25.30 | 87 s | 388 s |
| `curate_pending_plans` | | $0.14 | | | |
| `rejection_classifier` | | $0.18 | | | |
| `reflect` | | $0.27 | $0.83 | | 169 s |
| `execute_step` | | $0.34 | $2.09 | | |

**Credentials.** The dev `.env` holds `CLAUDE_CODE_OAUTH_TOKEN` plus a real `GITHUB_TOKEN`, `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` and `MAESTRO_DASHBOARD_TOKEN` (names only; I did not read values). `Config.from_env(env_file=…)` → `load_dotenv(override=False)` would pull them in.

## 2. Recommended layout

```
tests/live/
  __init__.py
  conftest.py          # opt-in gate, fixture overrides, harness fixtures, budget, report
  harness.py           # build_live_config / build_live_agent / configure_live_sdk_runtime
  fakes.py             # FullMockVCS(MockVCS) adding the 3 missing methods; RecordingNotifier
  budget.py            # BudgetedCostSampleStore(CostSampleBackend)
  scenarios/*.json     # golden gaps / plan snapshots (data, not .py → outside SPLIT_BUDGET)
  test_live_propose_plan.py, test_live_planner.py, test_live_mint_workflow.py (S0–S6),
  test_live_critic.py, test_live_contemplate.py, test_live_rejection_classifier.py
```

**Marker and exclusion (two fences)**
1. Register `live: real-LLM end-to-end (opt-in; MAESTRO_LIVE_LLM=1)` in `markers`.
2. Change `addopts` to `-m 'not browser and not live'`. CI, `gate-check`, the loop gate and xdist then deselect it with no further changes, because a later `-m live` on the command line wins.
3. `tests/live/conftest.py` `pytest_collection_modifyitems` adds `live` plus `timeout(LIVE_TIMEOUT_S, method="signal")` to items under its own dir. If **both** `MAESTRO_LIVE_LLM=1` and a real credential are missing, it adds `skip`; if they are present but `CI` / `GITHUB_ACTIONS` is set, it refuses.
4. Credential check: `ANTHROPIC_API_KEY` that is not the `sk-ant-api03-test` fixture value, or a non-empty `CLAUDE_CODE_OAUTH_TOKEN`, captured at conftest import time **before** the autouse fixtures run.

Command:
```
MAESTRO_LIVE_LLM=1 MAESTRO_LIVE_BUDGET_USD=15 python3.14 -m pytest tests/live -m live \
  --no-cov -p no:xdist -o timeout=900 -v --live-report=artifacts/live/<ts>
```
Wrap it as `scripts/live-eval.sh` (or `maestro live-eval`) so phase-graduation PRs paste one JSON summary.

**Same-name fixture overrides in `tests/live/conftest.py`.** This is the sanctioned pattern; see `test_gate_capacity` overriding `_neutralize_gate_lease`.
- `_block_real_sdk_transport` → no-op. Optionally keep a counting shim for the report.
- `_fake_auth` → restore the captured real credential, and **delete** `GITHUB_TOKEN`, `GH_TOKEN`, `TELEGRAM_*`, `MAESTRO_EMAIL_*` and `MAESTRO_DASHBOARD_TOKEN` with `monkeypatch.delenv`. This matters because the CLI child inherits the environment, and a Bash-capable session could reach `gh`. Set `GIT_TERMINAL_PROMPT=0`.
- `_measure_fd_leak` → no-op, or a relaxed threshold.
- Keep `_block_external_commands`. It still refuses in-process `gh` and non-tmp `git`, which is exactly the "mock VCS" contract.
- Keep the live-state fence, and **extend** it: in a live `pytest_configure`, append `resolve_live_state_roots(Path("/home/maestro/maestro"))` (or `MAESTRO_LIVE_EXTRA_FENCE_ROOTS`) to the installed fence's `roots`. `LiveStateFence` is a non-frozen dataclass; reach it via `_live_state_fence._installed[0]`. This closes the gap where production `data/` is unfenced.

**Harness construction (session-scoped where cheap)**
- **Fixture repo:** `git archive <pinned sha or HEAD>` of `maestro.dev` (989 tracked files, about 26 MiB) extracted into `tmp_path_factory` under `/tmp`, so the git guard allows it, then `git init` and commit. This gives the `TreeView` root and `MockVCS.tracked_paths()`. It contains `CLAUDE.md` and only the tracked `.claude/` (29 files). The untracked `.mcp.json` (Context7) and `settings.local.json` (`enableAllProjectMcpServers: true`) do not come along.
- **Config:** `build_config_authoritative(CONFIG_DIR, "production")`, then `replace(memory_dir=tmp, workspace=fixture_repo, github_repo="test-owner/test-repo", telegram_bot_token="", telegram_chat_id="", context7_mcp_enabled=False, serena…=False, publication_enabled=False)`. Assert `cfg.sdk_model == DEFAULT_MODEL`. Use a factored `apply_test_overlay` variant so the production posture differs only by the overlay; the precedent is `test_production_posture_regression.py`.
- **SDK runtime:** factor `cli.main`'s configure block (l.~5213–5255) into `maestro.cli.configure_sdk_runtime(config, cost_backend=…)`. Production and the live harness then share one owner, and the factored function needs unit tests to keep 100% coverage. Until then, call the `configure_*` seams directly; `tests/test_sdk_runtime_owner.py::test_no_direct_runtime_global_writes` scans `tests/**` and forbids direct global writes. Point `configure_sdk_logging` and transcripts at `artifacts/live/<ts>/sdk`.
- **Agent:** reuse the component `make_agent` wiring with `FullMockVCS(workspace)`, `MockCodeHost()`, and a `RecordingNotifier(NullNotifier)` that captures `notify_plan_for_review` payloads for assertions. Do **not** call `_build_agent`.
- **CLI isolation:** pass `QueryOptions.cwd` = fixture repo where a seam allows it, or `chdir` the session to it. Set `CLAUDE_CONFIG_DIR` to a tmp dir so the user's `~/.claude/settings.json` `model` / `effortLevel` and `~/.claude/projects` transcripts don't leak in either direction. Maestro passes no `setting_sources` and no `--strict-mcp-config` (`sdk.py` l.~3700–3930), so the CLI loads user, project and local settings from its cwd.

**Budget clamp.** Maestro's `QueryOptions` does not expose the SDK's `max_budget_usd`.
- Implement `BudgetedCostSampleStore` (satisfying `cost_tracking.CostSampleBackend`) that wraps a tmp `JsonlCostSampleStore` and sums `cost_usd`.
- `_log_sdk_call` swallows backend exceptions, so enforce **between** calls: a function-scoped autouse check plus `pytest_runtest_setup` that skips the remaining tests with `budget exhausted`.
- Per test, declare `@pytest.mark.live_cost(max_usd=…)`. Defaults: `propose_plan` ≤ $1.50 (3× the mean), the workflow S0–S6 ≤ the plan's $0.75/plan × repeats, and exclude `self_review` / `execute_step` unless asked for explicitly.
- Optionally `configure_sdk_task_budget(n ≥ 1024)` per call. Under OAuth, cost is estimated (`billing` stamp), so the cap is advisory but still meaningful.

**Report and artifacts.** A `pytest_terminal_summary` / `pytest_sessionfinish` writes `artifacts/live/<ts>/report.json`, which is already gitignored as `artifacts/`. Contents:
- per test: caller, model, effort, tokens, cost, latency, pass/fail;
- per assertion: the quality-rubric scores;
- transcripts directory, git sha, config fingerprint;
- totals compared against `scenarios/baselines.json`.

**Quality assertions.** Use deterministic oracles over live output rather than exact text:
- schema parse;
- `types.validate_acceptance_criteria_count`;
- `planner.check_plan_scope`;
- the plan's V-checks (`plan_validity.check_shape` / `check_criteria`), with `verify_ref` resolving in the fixture tree;
- citations resolving through `tree_retrieval.find_definition`;
- `grounded_reads > 0`;
- the transcript shows no self-model slab and only `tree` / `evidence` servers (`logs.py` parser);
- known-refusal scenarios (classes A/B/C/E from the corpus) abstain.

Run each scenario `k` times (default 3) and gate on a rate (e.g. ≥ 2/3), because a single LLM sample is noisy. That matches the plan's "replay plus fixed date" graduation style: `plan-eval` stays the offline corpus measure, and the live suite is the wiring and quality smoke at each phase gate.

## 3. Pitfalls

- **Timeout kills the whole run.** The global `timeout_method="thread"` makes pytest-timeout call `os._exit` on expiry. That loses `report.json` and can orphan `claude` processes. Use `method="signal"` per item and set the timeout above the observed p95 (`propose_plan` p95 is 188 s; S0–S6 fan-out is several minutes; 900 s is a sane default). Keep `stream_idle_timeout_seconds` (180) as the inner bound.
- **Coverage.** `--cov-fail-under=100` fails any partial run, so always pass `--no-cov`. Any harness helper placed under `maestro/` (e.g. `configure_sdk_runtime`, a `live_eval` module) needs 100% unit coverage in the normal suite. Keep the scoring and scenario logic in `tests/live/`, which is not covered and not mypy'd. Optionally add `mypy tests/live` to `live-eval.sh`.
- **xdist.** Run serially (`-p no:xdist`). Parallel workers multiply spend and contend for the `sdk_max_concurrent_queries = 2` semaphore. Fence violations from workers are relayed, but the budget store is per-process.
- **Rate limits and credentials.** The OAuth credential (from `.env`) may be the same subscription as the production loop, so live runs consume its window and can trip the loop's warning-hold gate. Prefer a dedicated `ANTHROPIC_API_KEY` for the live suite, and record `billing` in the report. If both credentials are set, `ANTHROPIC_API_KEY` wins (`Config.detect_billing_auth`).
- **Network.** Disable Context7 and Serena; production enables Context7. Don't run sessions with Bash or shell built-ins. Restrict to tool-free surfaces and the read-only `tree` / evidence surface; if `execute_step` is ever included, pass `make_task_tool_hooks`. The in-process subprocess guard cannot police the CLI's own children, so scrubbing the environment is the real guard.
- **`mem_fs` is unusable.** The CLI subprocess, real git and the `TreeView` need real files, so use `tmp_path` only. The unit `make_agent` (`tests/conftest.py` l.577) is `mem_fs`-bound; use the component wiring instead.
- **SDKMock does not intercept `single_use_call`.** Don't mix SDKMock with live tests. Conversely, a `query` patch leaking from another module would silently skip the live call; assert `report.calls > 0`.
- **The 1 MiB frame.** Keep live test modules and harness well under `SPLIT_BUDGET` (384 KiB) and store corpora as JSON. A tool result over the frame is deterministic, not transient (`_classify_error`); `tree_retrieval._cap_tree_result` caps tree reads, but any new evidence tool must cap too. Keep `transcript_content_max` (20000).
- **Fence scope.** It covers only the rootdir's TOML `memory_dir` roots and `~/.maestro`. Extend it to production `data/` as described above, and assert after the session that `/home/maestro/maestro/data/cost_samples.jsonl` mtime and size are unchanged.
- **The guards that scan `tests/`** apply to the new files: `test_sdk_runtime_owner` (no direct global writes), `test_patch_home_resolution` (patch strings), `test_source_file_size`, and ruff.
- **`MockVCS` gaps** (`is_ancestor`, `local_main_ahead_commits`, `remote_refs_containing`) surface as `AttributeError` on Tend or merge-truth paths. Subclass it and add them in `fakes.py`, or fix `MockVCS` upstream.
- **Production-overlay drift.** Build the live Config from the `production` overlay each run and fingerprint it into the report, so a phase gate's numbers are tied to the exact posture.