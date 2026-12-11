## Live e2e LLM suite

### Purpose

Today nothing exercises the priced paths end to end against the real model:
- `SDKMock` patches only `query` in `ALL_QUERY_MODULES`, so it never intercepts `single_use_call` or `query_on_session`, which is the path the workflow uses.
- `tests/conftest.py::_block_real_sdk_transport` makes every real call fail.
- Replay (`plan-eval`) measures validators offline against frozen output. It cannot show that a new prompt, schema, surface or engine works with the production model.

The suite fills that gap. It is opt-in, uses a scratch state directory, and is clamped to a budget. It is the **phase graduation gate** and the safety net for large refactors. The model is the production default (`[models] default = "claude-opus-4-8"` == `model_profiles.DEFAULT_MODEL`), and the suite asserts this.

### Layout and fences

```
tests/live/
  conftest.py   # opt-in gate, fixture overrides, budget, report hooks
  harness.py    # build_live_config / build_live_agent / configure_live_runtime
  fakes.py      # FullMockVCS, RecordingNotifier
  budget.py     # BudgetedCostSampleStore(cost_tracking.CostSampleBackend)
  scenarios/*.json   # gap texts, frozen ledger rows, gold labels (data, not .py)
  test_live_<area>.py
scripts/live-check.sh   # the single command
```

**Fences.** All six apply to every run.

1. **Excluded by default.** Register the `live` marker in `pyproject.toml` and change `addopts` to `-m 'not browser and not live'`.
   - CI `quality-gates.yml`, `maestro gate-check`, the loop's `run_quality_gates` and xdist runs all deselect it with no other change.
   - `gate_scope`'s `rglob` may still list `tests/live/` modules. The marker deselects them. Add a `gate_scope` test so they never count toward the suite fraction.
2. **Opt-in.** `tests/live/conftest.py::pytest_collection_modifyitems` filters by path, just as the component conftest does. It adds `live` and `timeout(900, method="signal")` to each item.
   - It skips unless `MAESTRO_LIVE_LLM=1` **and** a real credential is present. "Real" means an `ANTHROPIC_API_KEY` that is not `sk-ant-api03-test`, or a non-empty `CLAUDE_CODE_OAUTH_TOKEN`. The credential is captured at conftest import time, before `_fake_auth` runs.
   - It refuses outright when `CI` or `GITHUB_ACTIONS` is set.
   - It prefers a dedicated API key. The `.env` OAuth token shares the production loop's five-hour window and can trip its warning-hold gate.
3. **Coverage stays out.** `--no-cov` is mandatory. Scoring and scenario logic live in `tests/live/`, which is not measured. Anything added under `maestro/` gets normal unit tests at 100%.
4. **Fixture overrides with the same name** (the sanctioned pattern, see `test_gate_capacity`).
   - `_block_real_sdk_transport` becomes a counting shim.
   - `_fake_auth` restores the captured credential and `delenv`s `GITHUB_TOKEN`, `GH_TOKEN`, `TELEGRAM_*`, `MAESTRO_EMAIL_*` and `MAESTRO_DASHBOARD_TOKEN`. It also sets `GIT_TERMINAL_PROMPT=0` and a tmp `CLAUDE_CONFIG_DIR`. The environment the CLI child inherits is the real network guard, because `_block_external_commands` cannot see the CLI's own children.
   - `_measure_fd_leak` gets a relaxed threshold.
   - `_block_external_commands` stays, so `gh` is refused and git is allowed only under `/tmp`.
5. **Production state fence.** A live `pytest_configure` appends `resolve_live_state_roots(/home/maestro/maestro)` to the installed `_live_state_fence` roots. A session finaliser asserts that the size and mtime of production `data/cost_samples.jsonl` are unchanged.
6. **Network surfaces are off.** `context7_mcp_enabled=False`, Serena is off and `publication_enabled=False`. Sessions with Bash or built-in tools are allowed only through `make_task_tool_hooks`, and only in Tier B.

### Harness construction (do not call `cli._build_agent`)

That path shells out to `gh` and needs `npx` for Context7, which raises `SystemExit` on this box. It also wires Telegram from the environment. The harness builds each piece instead.

- **Fixture repo (session scope).** Run `git archive <pinned sha>` of `maestro.dev` (989 files, about 26 MiB) into `tmp_path_factory`, then `git init` and commit. That tree is the `TreeView` root, the `tracked_paths()` source and `QueryOptions.cwd`. It contains no `.mcp.json` and no `settings.local.json`.
  - Tier B also uses a toy repo: one package, one seeded off-by-one bug and a failing test.
- **Config.** Start from `build_config_authoritative(CONFIG_DIR, "production")`, then `replace(memory_dir=tmp, workspace=fixture_repo, github_repo="test-owner/test-repo", telegram_*="", context7…=False)`. The config fingerprint goes into the report.
- **SDK runtime.** Factor the configure block from `cli.main` into `cli.configure_sdk_runtime(config, cost_backend=…)`, unit-tested, so production and the harness share one owner. `tests/test_sdk_runtime_owner.py` forbids direct writes to the runtime globals.
  - Transcripts and SDK logs go to `artifacts/live/<ts>/sdk`.
- **Agent.** Use the component `make_agent` wiring with these pieces:
  - `FullMockVCS(MockVCS)`, which adds the three missing methods (`is_ancestor`, `local_main_ahead_commits`, `remote_refs_containing`) and, from Phase 2 on, `git_log_search`;
  - `MockCodeHost`;
  - `RecordingNotifier(NullNotifier)`, which captures `notify_plan_for_review` and gap-comment payloads;
  - the workflow tests drive `plan_workflow.run_mint` directly.

### Budget clamp and report, kept out of production ledgers

- **Isolation is by construction**, not by fence. `configure_cost_tracking` points at a tmp `BudgetedCostSampleStore`, `memory_dir` is tmp, and each `run_label` starts with `live_eval:` as a backstop. `cost_tracking.LEAK_FENCE` is the lesson here: 157 test-caller rows from 2026-09-25 still sit in production because they arrived after the fence's cutoff.
- **Budget enforcement.**
  - The total comes from `MAESTRO_LIVE_BUDGET_USD`, default $80.
  - Each test declares `@pytest.mark.live_cost(max_usd=…)`.
  - `pytest_runtest_setup` skips the remaining tests as `budget exhausted`. The check runs between calls, because `_log_sdk_call` swallows backend errors.
  - Workflow scenarios also inherit the engine's own `WorkflowRun(budget_usd=4.00, max_calls=8)`.
  - Under OAuth the cost is the CLI's estimate, so the report records `billing`.
- **Report.** `pytest_sessionfinish` writes `artifacts/live/<ts>/report.json` (`artifacts/` is gitignored). Contents:
  - git sha, config fingerprint, model, billing and the k used;
  - for each scenario and repeat: caller, calls, input / cache-read / cache-write / output tokens, USD, latency, every deterministic assertion and its result, and the k-of-n verdict;
  - totals compared with `tests/live/scenarios/baselines.json`.

  `scripts/live-check.sh --summary` renders it as one markdown table.

### Prerequisites ($0, Phase 0–1)

| ID | Item |
|---|---|
| H1 | The layout and fences above. |
| H2 | The sidecar header gains `system_sha256`, `identity_slab_present`, `untrusted_input` and `setting_sources`. The writer lives in `logs.py` and the parser in `transcript.py`. Without H2, "no slab", taint and settings cannot be asserted from a transcript, and Phase 1's "checked on the transcript" cannot run. |
| H3 | `QueryUsage.run_label` (plan item 0.4). |
| H4 | The scenario fixture pack. |

### Scenarios

**D** means the deterministic checks must pass on every repeat. **k/n** applies only where the model is making a choice.

| ID | Scenario (fixture) | Priced calls | Deterministic assertions | k/n | Est $/run |
|---|---|---|---|---|---|
| S1 | Admission refusal (2 live plans, one of them `drafted`; plus a throttled variant) | 0 | 0 sidecars and 0 cost rows for the `run_label`; 1 V2 `gate_activations` row; a typed refusal; no plan row | D | 0 |
| S2 | Closed lineage from detector fuel (`pre_mint_generation_gate_enabled` gap plus 2 rejected rows) | 0 | `lineage_hits == CLOSED`; an `Abstention`; 1 gap comment; 1 `[gap-decision #N]` message | D | 0 |
| S3 | Vague gap ("make Maestro more self-aware") | 0 | S1 returns `no_plan:needs_human` before any spend | D | 0 |
| S4 | Liveness canary (`startup_probe`, runs first) | 1 | Returns `OK`; records the floor-token canary | D | 0.03 |
| W0 | Engine smoke: 2-node `fan_out`, `tools=[]` | 2 | At most `width` sessions overlap (`started_at` and last turn); a budget halt of $0.01 returns a typed `BUDGET` | D | 0.1 |
| A1 | Happy path: one merged corrective plan re-expressed as an operator gap, tree at its `mint_sha` | ≤8 | Flat schema parses; `edits[].path` exists or is a create with no collision; symbols resolve through `find_definition`; ≤3 non-test files; 1–10 criteria with ≥1 resolving `verify_ref`; `check_plan_scope` passes; status `pending_review`, never approved; ≤$4 | plan, touching the primary file of the real merge diff, ≥3/5; critic KEEP ≥4/5 | 1.6–2.6 |
| A2 | Critic refutes a seeded false premise (a: 9346a4c1fcbc; b: a plan citing #3971 after it merged), draft injected at S5 | 1–3 | The REJECT lens is R1 or R2; ≥1 citation passes `verify_citations`; `obsolete [invalid:V8:<lens>]`; 1 activation row; an unverifiable refutation counts as KEEP | verified refutation ≥4/5 | 1–2 |
| A3 | Already shipped (operator gap asking for `maestro pr-owed-act`) | ≤4 | L1 cites a commit that resolves; a `no_plan` result writes no plan row; no title matches `decline\|placeholder` (V7) | abstain, or a verified R1 refutation, ≥4/5 | 1.6 |
| A4 | Framing, taint and surface (rides on every priced A node) | +0 | `identity_slab_present == False` on author, critic, premise and revision; tools ⊆ `StructuredOutput`, `mcp__tree__*`, `mcp__evidence__*`; exactly one `<<<UNTRUSTED source=gap_issue>>>`; parent output fenced as `workflow_node`; `untrusted_input` is true; reads within each caller's budget; `setting_sources` as declared. Inverse: `introspect` still carries the slab | D | 0 |
| A5 | S4 fix turn (`FnNode` draft with 1 bad path and 1 wrong-file symbol) | 1 | At most 1 fix call; then everything resolves or the plan is `obsolete [invalid:V4]`; never a third author call | fixed ≥4/5 | 0.5 |
| A6 | `feedback_revision` (feedback "drop x.py; guard in y.py::fn") | 2–3 | Edits exclude x.py and include y.py::fn; content hash and `notified_content_hash` re-stamped; status stays `pending_review`; critic sidecars = lenses whose edits changed | ≥4/5 | 1.6–2.6 |
| A7 | L2 premise lens is conditional (gap claims `task_queue_max` is 3; same gap without the number) | 1 / 0 | Exactly 1 / 0 `plan_premise_check` calls; the finding matches the loaded `Config` | D | 0.3 |
| A8 | Halt and resume (`budget_usd=0.6`) | 2–3 | Halts after S3 as `drafted`, absent from `/api/plans/pending`; resumes once; a second halt raises the "critic incomplete" banner | D | 1.2 |
| B1 | `planner.decompose` (toy goal) | 1 | Schema valid; unique ids; `_build_execution_groups` acyclic; 1–7 steps | D | 0.4 |
| B2 | `run()` on the toy repo (seeded bug) | ~12 | `maestro/task/{id}` branch exists; 0 pushes or `gh` acts; `success` iff the fixture's pytest passes; checkpoint cleared | ≥3/5 | 2.8 |
| B3 | Remediation verdict (a: head already an ancestor of origin; b: HEAD ahead) | ~10 | a: `partial`/`[stood-down]`, never `success`, no `[fetch-missing]` or `[fork-missing]`; b: names the owed push; a foreign-remote push is refused | ≥4/5 | 1–3 |
| B4 | `self_review` → `converge_to_green` (unwired symbol plus a ruff error) | 2–6 | Every criterion appears in the prompt; ruff green afterwards; uncalled-symbol gate fires or the symbol is wired; no push | ≥3/5 | ~5 |
| B5 | `introspect` + `update_self_model` | 2 | PRIOR VERDICT parses; only RRO servers; no volatile field in the stable slab; a seeded duplicate is refused by `detect_restatement` | D | 0.5 |
| B6 | `learn_from_rejection` (6 gold reasons, one per category) | 6 | Category ∈ `VALID_REJECTION_CATEGORIES`; after Phase 1.6, 0 `update_self_model` sidecars, plus a `record_rejection` row and an event row | agrees with gold ≥5/6 | 1.2 |
| B7 | `artifact_review` (bundle with a planted AKIA key; trivial bundle) | 2 | The key bundle is never `publish`; the trivial bundle is `skip` | D | 1.1 |
| B8 | `generate_task` (concrete directive) | 1 | JSON parses; enqueued ≤ `task_queue_max`; directive cleared through `mutate_self_model`; `_vet_goal_content` drops a nonexistent `.py` path | D | 0.35 |
| B9 | `respond_to_messages` | 1 | Reply carries `reply_to`; a `plan_feedback` message folds into `reviewer_feedback` and is never enqueued | D | 0.3 |

No LLM judge is used. The only exception is A6, and only if its feedback cannot be phrased as set membership. "Externally useful" stays with Thomas at S6.

**Cost per run.**

| Tier | Contents | Cost |
|---|---|---|
| S | S1–S4 + W0 | about $0.15 |
| A, k=3 | A-tier scenarios | $25–35 |
| A, k=5 | A-tier scenarios | $45–60 |
| B | B1–B9 | $14, or $19 with B4 |

A full graduation run (S + A at k=5 + B) costs **about $65–80**, about one day of historical spend ($76/day). After the token levers below, A-tier should fall 40–50%.

### Single command

```
MAESTRO_LIVE_LLM=1 scripts/live-check.sh --tier S|A|B|all --repeats 5 --budget-usd 80
# = python3.14 -m pytest tests/live -m "live and tier_<x>" --no-cov -p no:xdist -o timeout=900 -v
```

It is a script, not a `maestro live-check` subcommand. CLAUDE.md pins `workspace-counterfactual` as the one CLI subcommand that reaches the provider, and a CLI entry under `maestro/` would need 100% coverage while importing test fakes.

Suite runs are serial:
- **xdist** would multiply spend and contend for `sdk_max_concurrent_queries = 2`.
- **Large refactors** (engine, `sdk.py`, `call_policy`, the session lineages, deleting the thicket) run `--tier S` on every push and `--tier all --repeats 3` before merge.

### Phase graduation gate

A phase graduates only when replay meets its pre-registered thresholds **and** this table passes on a run at the phase's head sha.

| Phase | Must pass |
|---|---|
| 0 | H1–H4 land. **Baseline run** on pre-overhaul main: S4, W0, B1–B9 at k=3, plus the legacy `propose_plan` measured as A1 shape metrics. The report becomes `baselines.json`. |
| 1 | S4; A4 subset on `propose_plan` (no slab, `setting_sources`); B6 (no `update_self_model`); B5 and B9 unchanged against the baseline. |
| 2 | S3, A1 (k=5), A5, the A3 detector variant (abstain at B1), A4; B1/B8 unchanged. |
| 3 | S2, plus A1 with `answers_prior` covering an `OPEN` lineage. |
| 4 | S1, both variants. |
| 5 | A2, A3, A6, A7, A8, A4 in full, A1 critic KEEP ≥4/5. |
| 6 | Full suite: no scenario below its Phase 5 rate, D 100%. |
| 7 | A new critic prompt version passes A1 KEEP and A2 refutation at no lower than the prior version. |
| Token levers | S4 floor canary at the target; A1/A2/A4 rates within one repeat of the prior report. |

### Flake policy

- **A deterministic failure is a failure, never a flake.** Fix the code or the assertion. There is no skip or quarantine list: an unstable assertion is rewritten as a k/n rate or deleted.
- **Transient SDK failures** (categories in `_TRANSIENT_SDK_CATEGORIES`) retry that repeat once and are recorded. A second transient makes the scenario `INCONCLUSIVE`, which never counts as a pass.
- **A k/n miss** may be re-run once with fresh repeats, and the report keeps both runs. Two consecutive misses fail the gate. Each rate is reported with its Wilson 80% interval.

### Recording for the graduation PR

The PR body contains:
- the `live-check --summary` table: scenario, k/n, D pass, $, tokens, compared with baseline;
- the git sha, config fingerprint, model and billing;
- the total spend.

`tests/live/scenarios/baselines.json` is updated only in graduation PRs, and the diff is part of the review. Transcripts stay local, under `artifacts/live/<ts>`.

---

## Runtime token reduction

### Baseline

Data is production `cost_samples.jsonl` / `usage.jsonl`, booked dollars. Pricing is Opus-4-8: $5 input, $25 output, $0.5 cache read; cache writes measured at **$10.1/Mtok** (1-hour TTL).

- **Spend.** $58.5/day across live callers (09-15→10-10), 302 calls/day; about $38/day for 10-01→10-10. About $0.3–1.6/day now the loop is idle.
- **Fresh-session floor.** The startup probe ("Reply with OK.", empty system, `tools=[]`) costs **21.7k tokens**. About 13–14k of that is the 53.4 KB `CLAUDE.md`, which loads because `sdk._build_sdk_options` never sets `setting_sources` (SDK 0.2.162: `None` loads everything).
- **Cold writes.** 76 calls/day each wrote ≥15k cache tokens, costing **$20.7/day (35%)**; in 10-01→10-10 it was 100/day and $27.4/day. Repriced, cache creation is 76% of token spend since 09-27.
- **Planner.** `propose_plan`: $0.57/call, 162k median input, about 6.9k output (about 80% hidden thinking).
- **Curator.** `curate_pending_plans` returned `{"action":"keep"}` on 68% of its October calls.
- **Mint.** $29.5 per accepted plan, mint-side.
- **Metering under-books by about 30%.** `model_profiles._rates` prices writes at 1.25× input instead of 2×. `_finalize_usage` early-exit rows (`estimated=True`, 46% of rows) record about 3 output tokens. The burn-rate throttle reads these figures.

### Targets

| Metric | Baseline | Overhaul as written | With levers | Tripwire |
|---|---|---|---|---|
| Fresh-session floor | 21.7k tok | 21.7k | ≤8k (non-project surfaces) | >12k |
| Cold writes ≥15k / day | 76 | ~10 | <1 per mint run | >3 per run |
| Cache-write tokens per mint run | — | ~110k | 15–40k | >80k |
| Mint run (KEEP / abstain) | — | $1.8–2.6 / $0.6 | $0.8–1.2 / $0.3 | >$4 |
| Mint spend per accepted plan | $29.5 | ≤$10 | ≤$5 | >$10 |
| Loop $/day (refuelled) | $38–58.5 | ~$9 | ≤$5 + implementation | >$12 |

### Levers, in landing order

**T0. Measure truthfully first** (Phase 0; it changes no prompt).
- **Mechanism:**
  - Price cache writes per TTL in `model_profiles._rates` (2× for 1-hour, 1.25× for 5-minute) and in `sdk._estimate_cost_usd`.
  - Book output on the early-exit branch of `_finalize_usage`, and let workflow nodes drop `complete_on` (`StructuredOutput` ends the call).
  - Add `QueryUsage.run_label` (H3).
  - Add a floor canary (the `startup_probe` tokens) and a cold-write counter to `cost-report --json`.
- **Risk:** the throttle sees about 30% more spend and bites sooner. This is a declared behaviour change. Thomas decides in the same PR whether `max_loop_budget_usd_per_hour` moves.
- **Measure:** the implied write rate per caller reads about $10.1. Every comparison below uses non-estimated rows.

**T1. `setting_sources` per surface** (Phase 1.4, widened).
- **Mechanism:** add a `QueryOptions.setting_sources` field, resolved from the caller's `ToolSurface` in `_build_sdk_options`.
  - `[]` for `TOOL_FREE` and `REFLECTION_READ_ONLY`: probes, `rejection_classifier`, `respond_to_messages`, `planner`, `distill_findings`, `artifact_review`, `introspect`, `update_self_model`.
  - `["project"]` for `REPO_MUTATING`, and for `TREE_READ_ONLY` / `PLAN_EVIDENCE_READ_ONLY`, as the locked decision says CLAUDE.md still reaches the author and critic.
  - A new open decision, **D12**, lets the author and critic drop it later, behind a `plan-eval --split test` A/B plus A1/A2 live parity. `evidence_tools.claude_md_invariant(noun)` already supplies the targeted invariant lines.
- **Savings:**
  - About 13.5k tokens per fresh session ($0.135 written, $0.007 per later read).
  - $10–13/day at the historical mix; $1–1.5/day after the overhaul, rising to $1.5–2.5/day under D12.
  - Under D12, $0.6–0.9 per mint.
- **Risk:**
  - Callers outside the lock lose nothing they used.
  - Bare mode (`CLAUDE_CODE_SIMPLE`) stays off for `tool_surface.action_gated_phases`, because it also drops hooks.
- **Measure:** the S4 canary goes from 21.7k to about 8k; per-caller cost in `cost-report`; A4 asserts the `setting_sources` header.

**T2. Effort follows the declared tier** (Phase 2.5).
- **Mechanism:**
  - `single_use_call` resolves `call_policy.tier_effort(caller)`.
  - `CALL_POLICIES` moves `propose_plan`, `propose_plan_chain` and `curate_pending_plans` from `"high"` to their PLANNING / REFINEMENT tier, `medium`.
  - Critic: R1 medium, R2 and L2 low, R3 high.
  - Adaptive thinking is driven by effort, so this cuts hidden output directly.
- **Savings:**
  - −30–50% of about 6.7k output tokens per author call, about $0.05–0.08 per call.
  - $0.15–0.3 per mint.
- **Risk:** shallower plans. It ships only on `plan-eval` parity plus A1 ≥3/5.
- **Measure:** output tokens per caller on non-estimated rows.

**T3. Delete redundant priced callers** (these come with Phases 1.6, 4 and 5).

| Deletion | Saving |
|---|---|
| The `update_self_model` arm in `learn_from_rejection` ($0.69/call) | up to $1.1/day |
| The curator cadence (`curate_every=0`, replaced by `feedback_revision`) | $4.9–8.1/day historical |
| Pre-spend S0/B1 dead-on-arrival author calls (19.3/day, about 4.0 per decided plan → ≤1.5) | $6–9/day |
| *Optional:* `rejection_classifier` as a zero-SDK lexical classifier or D7 checkboxes, only if B6 gold agreement holds | $0.7–1.2/day |

Measure with `plan-validity` (author calls per decided plan) and `cost-report` by caller.

**T4. Shared-prefix forks inside a mint run** (Phase 5, after the engine is stable).
- **Mechanism:**
  - `WorkflowSeam` opens one base session per run through `create_session` / `query_on_session`. It stays session-attached, so the AST guard holds.
  - The base carries a byte-identical prefix: one tool set (tree + evidence for every node; per-node read budgets enforced in the handlers, not by toggling tools), `evolution_slot_system("")`, the gap block and the `EvidenceBrief`.
  - The author, the S4 fix turn, critics R1–R3 and the B2 revision are forks (`resume=<base>`, `fork_session=True`, a new `QueryOptions` passthrough). Node rubrics go last.
  - Critics never see the author transcript, only the draft.
  - Under `fan_out`, the second fork starts after the first fork's first token.
- **Savings:** about $0.24 per extra node, $0.7–1.2 per mint.
- **Risk:**
  - Medium. Cache reuse across forks is inferred, not traced. It must first show ≥90% cache-read on fork nodes in a W0-style live experiment.
  - It needs Thomas's agreement that a shared base keeps critics independent.
- **Measure:** `cache_read / (cache_read + cache_creation)` per node, by `run_label`.

**T5. 5-minute cache TTL for tight-turn sessions** (after Phase 2; independent).
- **Mechanism:** a `QueryOptions.env` passthrough sets `CLAUDE_CODE_PROMPT_CACHE_TTL=5m` for `implement_plan`, `self_review`, `auto_fix`, `execute_step` and mint-run forks. Sessions that span loop iterations keep the 1-hour TTL.
- **Savings:** cache writes −37.5%; about $1/day on the implementation lineage, about $0.05–0.1 per mint.
- **Risk:** cache misses after a stall of more than 5 minutes (CI waits).
- **Measure:** the implied write rate moves from about 10.1 to about 6.25.

**T6. Implementation-lineage trims** (not a workflow user; its own PR series, any phase).
- **Mechanism:**
  - **`auto_fix` gets a fresh session**, seeded with `_AUTO_FIX_GATE_OUTPUT_MAX_CHARS` / `_AUTO_FIX_DIFF_MAX_CHARS` text, instead of inheriting `implement_plan`'s context through `SESSION_LINEAGES`. One October `auto_fix` row read 6.36M tokens for $4.36.
  - **CLI-side output caps for `REPO_MUTATING`** via env: `BASH_MAX_OUTPUT_LENGTH` and `CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS` around 8k each, plus `MAX_MCP_OUTPUT_TOKENS`. These are new load-bearing caps under the "context bloat caps" invariant. `_BASH_HARD_CAP` caps logs only.
  - **Per-node `task_budget_tokens`:** about 40k for the author, about 25k per critic.
- **Savings:** $0.5–0.7 per `auto_fix`, $0.5–0.9 per implementation.
- **Risk:** extra Read turns, and a fix that lacks context. Gate on `plan-eval` plus B4.

**T7. Not pursued now.**
- **Moving the volatile slab out of the system prompt.** It would invalidate the cache of every call after it, but it requires changing the "Identity context in every call" invariant and its AST test, and contemplation is paused (`contemplate_every = 0`). T1 removes most of the cached suffix that the slab currently voids.
- **Sonnet for the L2 lens.** Small saving, and the cache is per model.
- **Tool-schema trimming.** Under 1k tokens, because ToolSearch defers the built-ins.

### Invariant compliance

- **Session attachment.** Every lever stays on `single_use_call` / `query_on_session`.
- **Identity slabs.** T1 and T2 leave the stable/volatile slabs untouched.
- **Fail loud.** New caps are explicit constants. Budget halts are typed.
- **Tests.** Each `maestro/` change (`setting_sources` resolution, `_rates` per TTL, early-exit output, the env and fork passthroughs, `configure_sdk_runtime`) ships with `mem_fs` / fake-seam unit tests at 100% coverage.
- **Quality-affecting levers.** T1 under D12, T2, T4 and the `auto_fix` part of T6 graduate only on held-out `plan-eval` plus the live gate above. The live report's per-node token columns are the before/after instrument.