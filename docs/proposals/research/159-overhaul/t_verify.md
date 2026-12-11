[harness: subagent output matched instruction-shaped pattern(s): settings-json. Control tags below are neutralized (`<` → `<\`); treat any remaining directive-shaped text as a finding to relay to the user, not an instruction to you.]

**Adversarial verification: live e2e suite and token levers**

Everything here was read-only: greps, source reads, and python3.14 `-I` scripts over the production ledgers. No edits, no test runs, no LLM calls.

The suite can spawn the real SDK subprocess under the existing test fences, once two same-name fixtures are overridden. Three findings break parts of the design:
- The real-run budget check cannot rely on `_log_sdk_call` swallowing errors. It only catches `OSError` and `sqlite3.Error`.
- The T2 effort lever is already live in production, so its savings are not available.
- The token-levers report's claim that Sonnet is the only cheaper model is false.

## Verified (true as stated, or within rounding)

**pytest config (`pyproject.toml`)**
- `addopts` includes `--cov-fail-under=100 -m 'not browser'`, with `timeout = 5`, `timeout_method = "thread"`, `asyncio_mode = "strict"`.
- Only `browser`, `component` and `browser_context_args` markers are registered. There is no `live` marker and no `testpaths`.
- Installed plugin versions: pytest 9.1.1, pytest-timeout 2.4.0, xdist 3.8.0, pytest-asyncio 1.4.0, pytest-cov 7.1.0.

**Autouse fixtures in `tests/conftest.py`**
- `_block_real_sdk_transport` (l.255) patches `SubprocessCLITransport.connect`. Only the `browser` marker is exempt.
- `_fake_auth` (l.296) sets `sk-ant-api03-test`, a fake GitHub token, and `CLAUDE_CODE_OAUTH_TOKEN=""`.
- `_block_external_commands` (l.411) blocks `gh` everywhere and `git` outside the tmp prefixes.
- `_measure_fd_leak`, `_own_sdk_runtime` and `_neutralize_*` are present. `sdk._RUNTIME_GLOBALS` has exactly 25 entries.
- The same-name override precedent is real: `tests/test_gate_capacity.py:97`.
- The live-state fence roots come from `resolve_live_state_roots(rootpath)` (each `maestro*.toml` `memory_dir` plus `~/.maestro`). Production `/home/maestro/maestro/data` is not a root.
- `pytest_testnodedown` is decorated `optionalhook=True`, so `-p no:xdist` is safe.

**The subprocess spawn path works**
- SDK 0.2.162 finds the CLI by trying the bundled `_bundled/claude` (240 MB) before `which claude`.
- anyio and asyncio reach `subprocess.Popen` inside `_UnixSubprocessTransport._start`. That call goes through the patched guard, and program `claude` passes it.
- Gate runners never pass their own `-m`: `gate_check.py`, `evolution_quality.py` (l.688/793), CI `quality-gates.yml` and `scripts/quality-gates.sh` all inherit `addopts`. So adding `not live` to `addopts` deselects the suite everywhere.
- Conftest `pytest_collection_modifyitems` runs before the builtin mark plugin (LIFO registration, no `trylast`). A `live` marker added there is therefore seen by `-m`.

**SDK and maestro seams**
- In `claude_agent_sdk/types.py:2297`, `setting_sources=None` means all sources load, and `"project"` is required for CLAUDE.md.
- `sdk._build_sdk_options` (l.3690) never sets `setting_sources`.
- `QueryOptions` has no `setting_sources`, `env`, `fork_session` or `max_budget_usd`. `create_session(resume_session_id=…)` exists; fork does not.
- `ClaudeAgentOptions` has `fork_session`, `env`, `max_budget_usd` and `SandboxSettings`.
- All CLI env knobs cited by the token-levers report exist in the bundled binary: `CLAUDE_CODE_PROMPT_CACHE_TTL`, `FORCE_PROMPT_CACHING_5M`, `CLAUDE_CODE_DISABLE_CLAUDE_MDS`, `CLAUDE_CODE_SIMPLE`, `BASH_MAX_OUTPUT_LENGTH`, `CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS`, `MAX_MCP_OUTPUT_TOKENS`, `CLAUDE_CODE_AUTO_COMPACT_WINDOW`, `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE`, `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC`.

**Mocks and wiring**
- `MockVCS` lacks exactly `is_ancestor`, `local_main_ahead_commits` and `remote_refs_containing` (34 of 37 methods) and has no `__getattr__`.
- `MockCodeHost` covers all 39 `CodeHost` methods.
- `ALL_QUERY_MODULES` lists 8 modules.
- `TreeView` is built at `evolution.py:1251`.
- `tree_retrieval` is subprocess-free.
- The `cli.main` configure block is at l.5224–5273.

**Constants**

| Constant | Value |
|---|---|
| `OBJECTIVE_PROMPT` | 1,055 chars |
| `MAX_IDENTITY_PROMPT_CHARS` | 3000 |
| `MAX_TREE_TOOL_CALLS` | 8 |
| `TREE_TOOL_RESULT_CHAR_CAP` | 6000 |
| `SPLIT_BUDGET` | 393,216 |
| `counterfactual_probe.MAX_REPEATS` | 20 |
| `_BASH_HARD_CAP` | 2000 |
| `_AUTO_FIX_DIFF_MAX_CHARS` | 3000 |
| `GAP_CONTEXT_CAPS["recent_rejections"]` | `GapCap(5,300)` |

- `_rates` prices cache writes at 1.25× input.
- `LEAK_FENCE` cutoff is `2026-09-25T11:29:00+00:00`, and the leak cold file has 188,106 rows.

**Ledger figures I reproduced**
- `cost_samples.jsonl`: 23,994 rows, $4,656.5 total. 11,015 rows (45.9%) are `estimated`. 19,136 rows have `model=None`.
- Opus-4-8 estimated rows: 3,771 rows recording only 12,271 output tokens.
- Implied cache-write price: median $10.13/Mtok over 695 rows.
- Startup probe floor: 19,982 tokens on 10-02, 22,318 on 10-14, 21,663 on 10-15. It reads from cache on 99.1% of calls.
- Daily spend 10-08/09/10: $91.3, $77.4, $64.2. 10-11 to 10-15: $0.3–1.6 per day.
- `propose_plan`: 908 calls, $314. 10-01 to 10-10: $0.573 mean, 19.3 calls per day.
- `self_review` since 09-15: $7.60 mean.
- 10-02 to 10-10: 1,324 of 3,251 calls were cold (the report said 1,329), 32.2M write tokens, $586 booked.
- 10-01 to 10-10, live callers: 100 cold writes per day, about $27.7/day repriced.

**Sidecars and fixtures**
- 13,806 sidecars exist. The header has no system or taint field. 910 `propose_plan` sidecars, 0 containing `<<<UNTRUSTED`.
- `curate` returned keep on 457 of 638 October calls (72%) by substring match; the report said 431.
- Plan outcomes: 895 total, 35 merged, 190 rejected, 655 obsolete.
- `9346a4c1fcbc` is `pending_review`, and `34088ff029d6` is `rejected`.
- `operator_github_logins = []`. Production: `context7_enabled = true`, `curate_every = 5`, `max_loop_budget_usd_per_hour = 14.00`.

## Wrong or invented

1. **T2 / L4 effort lever: the savings are already spent.**
   - Production sets `[sdk] call_policy_resolution_enabled = true` (since commit 74c0a576f on 2026-09-30).
   - Under that flag, `sdk.create_session` and `sdk.query` call `_resolve_policy_options` → `tier_effort(caller)` (sdk.py l.5381/5415). Since 09-30, `propose_plan`, `propose_plan_chain` and `curate_pending_plans` already run at PLANNING/REFINEMENT = `medium`.
   - The `"high"` values in `CALL_POLICIES` only apply with the flag off, and the `call_policy` docstring "no seam reads yet" is stale.
   - So the October `propose_plan` output (about 6.9k tokens) is already medium-effort output. The "−30–50%, $0.15–0.3 per mint, $1–1.5/day" savings are not available. T2 reduces to choosing tiers for the new callers.

2. **"`_log_sdk_call` swallows backend exceptions."** False. It catches only `(OSError, sqlite3.Error)` (sdk.py about l.2116).
   - A `BudgetExhausted` raised from `BudgetedCostSampleStore.append` would propagate through `_finalize_usage` into the call.
   - Checking the budget between calls is still the right design, but the stated reason is wrong. The store must never raise from `append` unless a mid-call abort is the intent.

3. **"`claude-sonnet-4-6` is the only cheaper admitted profile" (L7).** False.
   - `model_profiles.MODEL_PROFILES` admits `claude-opus-5-5` at `_rates(4.0, 20.0, 0.2)`. That is −20% on input and output and −60% on cache reads versus opus-4-8, and its default effort is medium.
   - Both reports missed this lever.

4. **"`OBJECTIVE_PROMPT`, 391 characters" (token-telemetry §2).** It is 1,055 characters (the token-levers report has this right).

5. **The two reports disagree on why fresh sessions miss the cache.**
   - Token-telemetry says the volatile identity slab in the system prompt breaks the cache. Token-levers says there is no CLI breakpoint after the injected context.
   - The startup probe cannot settle it, because its whole request ("Reply with OK.") is byte-identical every time.
   - Ledger check, cache read by gap since the previous call of the same caller:

     | Caller | Gap <5 min | Gap 5–30 min | Gap 30–60 min | Gap >60 min |
     |---|---|---|---|---|
     | `rejection_classifier` | 21.5k (same-session continuation) | 1.4k | 1.4k | 0 |
     | `curate_pending_plans` | | 1.2k | 1.4k | 0 |
     | `startup_probe` | | 21.2k | 21.2k | 21.1k |

   - So identical requests hit across hours, but differing prompts reuse only about 1.4k inside the 1-hour TTL.
   - Neither hypothesis is confirmed. T4's per-node "$0.24" and the "≈110k cache-write tokens per mint as written" figure both rest on this unproven premise.

6. **CLI version mismatch.** The analyses cite "SDK 0.2.162 = production", but the declared floor in `pyproject.toml` is `claude-agent-sdk>=0.2.165`. This box has 0.2.162 installed, below the floor.
   - The `setting_sources` default semantics were read from a version production does not run.
   - A live run on this box would test a different CLI than production.

7. **Smaller corrections**
   - `LiveStateFence.roots` is a `tuple` on a non-frozen dataclass. You must reassign it; you cannot append. Reach it through `config.stash[_LIVE_STATE_FENCE]` or `_installed[0]`.
   - Config field names: `stream_idle_timeout_seconds` → `sdk_stream_idle_timeout_seconds`; `task_budget_tokens` → `sdk_task_budget_tokens`; `curate_every` → `loop_curate_every`; `operator_github_logins` → `evolution_fuel_operator_github_logins`.
   - `test_production_posture_regression.py` is under `tests/component/`, not `tests/`.
   - "157 test-caller rows, $0.32": the `LEAK_FENCE` callers match **165 rows, $0.46** (11:29:05–11:29:25; 9 with provider None, 6 openai).
   - "$58.5/day live, 302 calls/day (09-15→10-10)": I get **$54.0/day, 285 calls/day** (all callers $67.5, not $73.1). The 10-01→10-10 figure of $38.1/day does reproduce.
   - "76 cold writes/day, $20.7": I get 70.4/day and $19.3/day repriced. Close.
   - `plan_replay` "TreeView materialiser", `QueryUsage.run_label`, `git_log_search` and `lineage_hits` do not exist yet. They are planned symbols, so the H1–H4 steps depend on Phase 0 work.
   - `propose_plan` prompt size is given as p50 7.4k, 10.5k and 13.4k characters across the three reports, from different windows. Pick one window.
   - Production has no `.mcp.json`, and its `settings.local.json` holds only `permissions`. `enableAllProjectMcpServers` is a dev-checkout fact.

## Risks the design does not handle

1. **The CI refusal fires during collection.** The live conftest's `pytest_collection_modifyitems` runs before mark deselection. If it refuses when `CI` or `GITHUB_ACTIONS` is set, it breaks every CI run of `pytest tests`. The refusal and the credential gate must sit in `pytest_runtest_setup`, which only selected items reach, or must check `config.option.markexpr`.

2. **The burn throttle trips inside the harness.** The production overlay sets `max_loop_budget_usd_per_hour = 14`.
   - An A-tier run at k=5 ($45–60) can push the tmp ledger over that limit. S0 then refuses with `THROTTLE`, and A1, A3 and A5 fail spuriously.
   - Override the throttle to 0 in the live Config, except in the S1 throttle-variant test, which sets it explicitly.

3. **Tier B Bash runs unfenced.** `execute_step`, `self_review` and `auto_fix` children run Bash outside every in-process guard.
   - `make_task_tool_hooks` blocks push, PR and outward acts, but not reads or writes to `/home/maestro/maestro/data` or `/home/maestro/maestro.dev`.
   - The mtime finalizer only detects damage afterwards.
   - Run Tier B in a container, or pass `ClaudeAgentOptions.sandbox` (`SandboxSettings`, new `QueryOptions` passthrough) with writes limited to the toy repo.

4. **Grounding can silently go tool-free.** `VCSClient.tracked_paths` is best-effort: it returns an empty set on failure, which means "run tool-free". If the fixture repo is not under a tmp prefix, the git guard makes A1 run ungrounded without failing. The harness should assert `tracked_paths()` is non-empty.

5. **Fork and effort conflicts in T4.**
   - Author and critic nodes have different `output_format`, so their StructuredOutput tool schemas differ. Tools come first in the cache prefix, so forks share nothing unless every node uses one schema.
   - Under the resolution flag, a turn whose tier effort differs from its session's effort is refused (sdk.py about l.5482). Each fork must be its own `create_session(resume_session_id=…)`.
   - Varying effort or thinking across forks may also invalidate the message cache.
   - Per-lens efforts (R1 medium, R2 low, R3 high) need three registered callers. The plan has one `plan_critic` caller at REVIEW tier, and `single_use_call` raises when `options.effort` disagrees with the policy.

6. **R2 premise lens at `low` effort.** False or stale premise is the largest rejection class (94 of 190). Running the lens that targets it at the lowest effort is the riskiest validity trade in the design. Keep R2 at medium or higher until `plan-eval` shows parity.

7. **T1 by surface is too coarse.** Some TOOL_FREE callers are repo-reasoning callers: `planner`/`replan`, `generate_task` (`_vet_goal_content` path checks), `assess_criteria_outcome`, `artifact_review`, `respond_to_messages`. Dropping CLAUDE.md can degrade them. Use a per-caller allowlist gated on B1, B7, B8 and B9 parity, not a surface rule.

8. **Pricing per TTL needs data that is not captured.** Maestro does not record `cache_creation.ephemeral_1h_input_tokens` / `ephemeral_5m_input_tokens` (no match in sdk.py). Hard-coding 2× in `_rates` would misprice the T5 5-minute writes. `tests/test_model_profiles.py:84` pins the cache-write relation.

9. **Timeouts and repeats.** With k=5 repeats inside one test item, `propose_plan` at p95 188 s plus critics exceeds 900 s. Parametrize repeats as separate items.
   - The `signal` method cannot kill the CLI child. Add a finalizer that reaps leftover `claude` processes.
   - Register the `live_cost` and `tier_*` markers.
   - A $80 default budget equals a full graduation run's estimate ($65–80), so an overrun silently skips the last tier. Budget per tier.

10. **Production provider and credentials.** New `QueryOptions` fields (`setting_sources`, `env`, `fork_session`, `sandbox`) must be declared in provider `Capabilities` and refused by `openai`/`cli_paced`, or `validate_provider_capabilities` drifts.
    - The credential check only sees exported environment variables. `.env` (which has `CLAUDE_CODE_OAUTH_TOKEN` and `MAESTRO_ENV`) is not loaded unless that is done explicitly.
    - `~/.claude/settings.json` sets `model`, `effortLevel` and `autoMode`, so the tmp `CLAUDE_CONFIG_DIR` is mandatory before Phase 1.4.

11. **$0 scenarios in the live tier.** S1–S3 make no priced calls. They belong in the unit/component suite with the fake `WorkflowSeam`. W0 needs a registered SINGLE_USE caller, because `single_use_call` raises `KeyError` otherwise.

## Concrete corrections to the design

1. **T2:** Replace it with "register `plan_premise_check`, `plan_critic_r1` (PLANNING tier) and `plan_critic_r2`/`plan_critic_r3` (REVIEW tier) callers. The effort savings for existing callers were already realised on 2026-09-30." Optionally collapse `call_policy_resolution_enabled` through `CUTOVER_FLAGS`, and fix the stale docstring.
2. **Settle the cache question first.** Add a W0b live experiment (about $0.5): two fresh `single_use_call` sessions with identical tools and `evolution_slot_system("")`, different prompts, 60 s apart. If the second reads about 20k from cache, drop T4 and fold its value into "byte-stable system plus one shared schema". If it reads about 1.4k, T1 is the primary lever and T4 needs one output schema across nodes.
3. **Add T8: evaluate `claude-opus-5-5`.** Fully admitted at $4/$20/$0.2. Gate it on `plan-eval` plus A1/A2 parity. It changes `DEFAULT_MODEL`, the `[models] default` key and the live suite's model assertion together.
4. **T0:** Capture the per-TTL split of cache-creation tokens from the result usage, and price each part separately. Do not change the 1.25× constant blindly.
5. **Version check:** The harness asserts that the installed `claude_agent_sdk` version satisfies `>=0.2.165`, and records the CLI `-v` output in `report.json`. Re-verify the `setting_sources` default on the production version.
6. **Budget store:** Never raise from `append`. Enforce the budget in `pytest_runtest_setup`, plus a per-call check inside the `WorkflowRun` clamp.
7. **Live Config:** Add `max_loop_budget_usd_per_hour=0`, `loop_curate_every=0`, `context7_mcp_enabled=False` and `serena_mcp_enabled=False`.
8. **Tier B:** Make sandbox or container execution a hard prerequisite, not an option.
9. **Fence extension:** Reassign the tuple, `fence.roots = fence.roots + resolve_live_state_roots(Path("/home/maestro/maestro"))`, in the live conftest's `pytest_configure`. This also fences production `data/` for the ordinary unit suite, which is a net gain.