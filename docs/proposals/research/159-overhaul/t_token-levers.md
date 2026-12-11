## Runtime token-reduction levers for the Maestro overhaul

**Data used.** I read the production ledgers in `/home/maestro/maestro/data` (`cost_samples.jsonl`, `usage.jsonl` and the SDK transcript sidecars in `logs/sdk/`) together with `maestro.toml` and `maestro.production.toml`. I made no LLM calls and changed nothing.

**Pricing.** The model is `claude-opus-4-8`: $5 per million input tokens, $25 per million output, $0.5 per million cache reads. Cache writes cost $10 per million: on 574 rows with full token counts the implied write rate is a median $10.1 per million, the one-hour cache rate.

The loop authenticates with OAuth and runs under `five_hour` rate limits. The dollar figures below are therefore the CLI's metered estimate, not an invoice. They still track how fast the rate-limit windows are used up.

### Baseline (what the levers act on)

| Window | $ per day | Notes |
|---|---|---|
| 09-15 → 10-10 | $73.1 all callers / **$58.5 live callers**, 302 calls per day | Live means callers that were not retired by 10-15 (`reflect`, `evolution_introspect`, `dream` and `scout_opportunities` are already gone) |
| 10-01 → 10-10, live callers | about $38 | Main costs: `propose_plan` $11.1 (19.3 calls/d at $0.57), `curate_pending_plans` $8.1 (63 calls/d), `introspect`+`update_self_model` $6.4, `implement_plan` $4.8, `execute_step` $3.2, `rejection_classifier` $1.24, `self_review` $1.19, `respond_to_messages` $0.80 |
| 10-11 → 10-15 | $0.3–1.6 | The loop is nearly idle: evolve has no fuel (`operator_github_logins = []`), `contemplate_every = 0`, and curate skips unchanged plans |

The overhaul's refuel step will turn spending back on. The levers below matter mainly for keeping the new workflow cheap.

**Projected after the overhaul.** I assumed about 2 mint runs per day of about 4 priced sessions each, plus 0.5 implementations per day. That comes to roughly $9 per day:

| Item | $ per day |
|---|---|
| Mints | 4.4 |
| Implementation lineage | 2.6 |
| `respond_to_messages` | 0.8 |
| Rejection calls | 0.9 |
| Probes and feedback revisions | 0.6 |

### The main finding: every fresh session pays a fixed context of about 21.7k tokens

- **Measured floor.** `"Reply with OK."` with an empty system prompt and no tools costs:
  - `warning_hold_probe`: 20,688 tokens of context;
  - `startup_probe`: 21,661–22,535 tokens of context (median 28.6k in September).
  
  The system prompt and tool schemas are not what makes this up. The identity prompt is capped at 3,000 characters (`Consciousness.MAX_IDENTITY_PROMPT_CHARS`), `OBJECTIVE_PROMPT` is 1,055 characters, and schemas are not involved because `tools=[]`.
- **Why it loads.** `sdk._build_sdk_options` never sets `setting_sources`. In SDK 0.2.162, `None` means "all sources load" (`claude_agent_sdk/types.py`, `setting_sources` docstring). So every call loads CLAUDE.md: 53,413 bytes, about 12.5k lexical tokens, roughly 13–14k BPE tokens, which is about 62% of the floor.
  - The CLI also loads 23 project commands, 39 bundled skills, the `cc-plugin-agents-md` plugin and the 47 operator allow-rules in `settings.local.json`.
- **A fresh session writes the whole floor.** In a single-use or one-shot session, only about the first 1.4k tokens come from cache. Everything after that is written to cache at $10 per million:

  | Caller | Median cache read | Median cache write |
  |---|---|---|
  | `curate_pending_plans` | 1,328 | 22,627 |
  | `rejection_classifier` | 1,391 | 20,686 |
  | `respond_to_messages` | 0 | 21,983 |
  | `planner`, first turn | 0 | 28,246 |

  Persistent sessions are different: `introspect` reads 29k from cache and writes 2k, and `update_self_model` reads 43k and writes 0.4k.
- **Cost of those writes.** Calls that wrote at least 15k tokens of cache: **76 per day, costing $20.7 per day (35% of live spend), from 09-15 to 10-10**. From 10-01 to 10-10 it was 100 per day and $27.4 per day.
- **Multi-turn sessions re-read the floor every turn.** In `propose_plan`, about 8 turns per call, the floor is about 78% of each turn's context. Prompts are about 10.5k characters and tree tool results about 12.9k characters (`read_source` median 4.4k, capped by `TREE_TOOL_RESULT_CHAR_CAP = 6000`).

---

### Levers (ranked by expected effect)

**L1. Drop CLAUDE.md, or run in bare mode, for nodes that don't edit the repo.**
- **Mechanism:**
  - In `sdk._build_sdk_options`, derive `setting_sources` from the caller's `ToolSurface`. Use `[]` for `TOOL_FREE`, `REFLECTION_READ_ONLY` and the planned `PLAN_EVIDENCE_READ_ONLY`; use `["project"]` for `REPO_MUTATING`.
  - Alternatively, set `CLAUDE_CODE_DISABLE_CLAUDE_MDS=1`, or `CLAUDE_CODE_SIMPLE` / `--bare`, through `ClaudeAgentOptions.env`. Both knobs are present in the bundled CLI.
  - For critics and lenses, the plan's `evidence_tools.claude_md_invariant(noun)` already gives targeted invariant lines.
- **Conflict with the plan.** Phase 1.4 pins `["project"]` for every call, and the locked decision says "CLAUDE.md still reaches them". Make the change per surface, and gate it for the S3 author on a `plan-eval` A/B run.
- **Savings:**
  - About 13.5k tokens per fresh session: $0.135 when the session writes it, $0.007 per later turn when it reads it.
  - Per `propose_plan`-shaped node: about $0.19 (one write plus about 7 turns of reads).
  - Per mint (4–5 nodes): **about $0.6–0.9**, which is 30–40% of the plan's "typical KEEP $1.8–2.6".
  - At the 09-15 → 10-10 mix: about $10–13 per day. Post-overhaul: about $1.5–2.5 per day.
- **Risk:**
  - The planner loses invariant context, so validity could drop. Measure on held-out replay.
  - Bare mode also turns off settings and plugin hooks. Maestro's `PreToolUse` gate goes through SDK session hooks, so keep bare mode off for action-gated phases (`tool_surface.action_gated_phases`).
- **Measure:** the `startup_probe` row's `cache_read + cache_creation` is the canary. It is about 21.7k today and should be about 8k afterwards. Also compare `cost-report` per caller before and after.

**L2. Fork workflow nodes from a shared base session instead of opening fresh ones.**
- **Mechanism:**
  - `workflow.py` opens one base session per mint run holding a byte-identical prefix: the same tools, `evolution_slot_system("")`, the gap block, the `EvidenceBrief`, and later the draft.
  - The author, the S4 fix turn, the critics R1–R3 and the B2 revision each `resume=<base>, fork_session=True`. That option is supported in `ClaudeAgentOptions`, and Maestro already uses `resume`.
  - Node-specific rubric text goes last. Critics still never see the author's transcript, only the draft.
- **What the data suggests.** Because only about 1.4k tokens are ever read on a fresh session, the CLI apparently has no cache breakpoint after the injected context. A floor that is identical across calls is therefore not reused once the prompts differ; only a forked or continued conversation reads it from cache. This is my inference, not something I traced.
- **Requirements:**
  - Every node of a mint must advertise the **same tool list**, because tools sit first in the cache prefix. Give the author and the critics one `tree+evidence` server set and enforce each node's read budget in the handler, not by toggling tools. Today `TREE_READ_ONLY` and the planned `PLAN_EVIDENCE_READ_ONLY` differ.
  - Run the S4 fix turn and the B2 revision as continuations of the author session, not as new sessions.
  - With `fan_out` width 2, start the second fork only after the first has received its first token. Simultaneous starts both write.
- **Savings:**
  - About (21.7k floor + about 4k brief) × $9.5 per million ≈ **$0.24 per extra node**.
  - With 3–5 nodes after the base: $0.7–1.2 per mint, less if L1 has already removed CLAUDE.md.
- **Risk:** low. Independence is preserved as long as the base holds no author reasoning.
- **Measure:** per-node `cache_read / (cache_read + cache_creation)` grouped by `QueryUsage.run_label`. Fork nodes should read at least 90% from cache.

**L3. Use the five-minute cache TTL for sessions whose turns are seconds apart.**
- **Mechanism:** set `FORCE_PROMPT_CACHING_5M=1` or `CLAUDE_CODE_PROMPT_CACHE_TTL=5m` through a new `QueryOptions.env` passthrough in `_build_sdk_options`. The target callers are `implement_plan`, `self_review`, `auto_fix`, `execute_step` and mint-run forks.
- **Savings:**
  - Cache writes drop from $10 to $6.25 per million (−37.5%).
  - Implementation lineage: about 7.7M write tokens over 29 days, about $1 per day.
  - Mint nodes: about $0.05–0.1 per run.
  - Across all live writes at the historical mix: up to $8.6 per day.
- **Risk:** a run that stalls for more than 5 minutes between turns (CI waits) will miss the cache. Keep the one-hour TTL for anything that spans iterations.
- **Measure:** the implied write rate per caller should move from about 10.1 to about 6.25.

**L4. Make effort follow the declared tiers.**
- **Mechanism:**
  - `CALL_POLICIES` sets `propose_plan` and `propose_plan_chain` to `"high"` and `curate_pending_plans` to `"high"`, while `EFFORT_TIERS` / `TIER_EFFORT` say PLANNING and REFINEMENT are `medium`.
  - The `call_policy` docstring says "no seam reads yet". Make `single_use_call` resolve `tier_effort(caller)`; the plan's Phase 2 item 5 already intends this.
  - `_build_sdk_options` turns on adaptive thinking whenever `effort` is set, so the effort level directly governs thinking tokens.
- **Critic tiers:**
  - R1 needed/shipped verifies citations mechanically, so use `medium`.
  - R2 premise and the L2 lens: `low`.
  - Keep `high` (REVIEW) only for R3 mechanism.
- **Savings:**
  - `propose_plan` median output is 6.7k tokens ($0.17 per call). Expect −30–50%, so $0.05–0.08 per call and about $0.15–0.3 per mint.
  - At the old volume of 19.3 calls per day: about $1–1.5 per day.
- **Risk:** shallower plans. Gate it on `plan-eval`.
- **Measure:** output tokens per call by caller, using **non-estimated rows only** (see the metering caveat at the end).

**L5. Delete callers the overhaul makes redundant.**

| Caller | Today | After | Saving |
|---|---|---|---|
| `curate_pending_plans` cadence → `feedback_revision` only | $4.9/d (09-15 → 10-15); $8.1/d on 10-01 → 10-10; already about $0.3/d since the 10-14 unchanged-skip | under 1 event/d × about $0.6 | $0.3/d now, $4–8/d versus the historical cadence |
| `learn_from_rejection` → `Consciousness.update_self_model` | $0.69 per call (reported rows: 43.9k write, 8.2k output, high effort); time-matched upper bound $29.8 over 26 days | 0 | up to $1.1/d |
| `rejection_classifier` (`EvolutionEngine.learn_from_rejection`, `evolution.py`) | $1.24/d on 10-01 → 10-10, $0.18 per call, about 95% of it the floor write | zero-SDK lexical classifier (the `measure-rejection-classes` proxy) or D7 checkboxes | $0.7–1.2/d |
| Dead-on-arrival author calls (plan S0/B1 pre-spend) | 19.3 `propose_plan` calls/d; about 4.0 author calls per human-decided plan | at most 1.5 | $6–9/d versus the historical rate |
| `plan_grounding` probe, `_PLAN_GROUNDING_PROMPT` (2,131 chars), `_REALITY_NAMES_FIELDS_PROMPT` (498 chars) | zero SDK; prompt and output tokens only | — | under $0.02 per `propose_plan`. Delete these for correctness, not tokens |

**L6. Trim context in the implementation lineage, which is not a workflow user.**
- **`auto_fix` inherits `implement_plan`'s context.** It runs on `implementation_session` (`SESSION_LINEAGES`), which is why it reads about 120k tokens per turn:
  - auto_fix row from 10-07 20:34: 6.36M tokens read, $4.36;
  - `implement_plan` 10-07 rows: 72+ turns, 8.3–9.75M reads, $6.5–7.2 each.
  
  Give `auto_fix` a fresh session, or a fork taken before the edit loop, seeded with the gate output and the diff only (`_AUTO_FIX_GATE_OUTPUT_MAX_CHARS`, `_AUTO_FIX_DIFF_MAX_CHARS = 3000`). That cuts per-turn context by about 60–70%, saving about $0.5–0.7 per `auto_fix` call.
- **Tool output reaches the model uncapped.** `_BASH_HARD_CAP = 2000` applies after the query, for logs only. The model sees the CLI's defaults, 30k characters per Bash call and up to 2,000 lines per Read. Set `BASH_MAX_OUTPUT_LENGTH` (about 8k), `CLAUDE_CODE_FILE_READ_MAX_OUTPUT_TOKENS` (about 8k) and `MAX_MCP_OUTPUT_TOKENS` for `REPO_MUTATING` sessions. Expect −15–25% of cache reads on `implement_plan` and `self_review`, about $0.5–0.9 per implementation. The risk is extra Read turns.
- **No auto-compaction.** The debug log shows `autocompact effectiveWindow=980000`. Consider `CLAUDE_CODE_AUTO_COMPACT_WINDOW` or `CLAUDE_AUTOCOMPACT_PCT_OVERRIDE` so implementation sessions compact at about 200k.
- **Set a task budget.** `[sdk] task_budget_tokens = 0`. Set `QueryOptions.task_budget_tokens` per workflow node, for example about 40k for the author and 25k per critic, to clip the p90 tail ($0.77 versus $0.57 p50).

**L7. Use a cheaper model or no model for zero-judgment nodes.**
- Keep S0, S1, L1, L3–L6, B1 and S4 as code, as the plan already does.
- For residual priced low-judgment nodes (L2 premise lens, `respond_to_messages`, `distill_findings`), `claude-sonnet-4-6` is the only cheaper admitted profile (`model_profiles.MODEL_PROFILES`; Haiku is not admitted). It is −40% per token.
- The cache is per model, so a Sonnet node cannot share an Opus fork base. Only switch nodes that run alone.
- Savings: about $0.3–0.5 per day.

**L8. Tool schemas, MCP and the persistent sessions A–D: small or already handled.**
- **Tool schemas.** `tools=[]` versus the default tools changes the floor by under 1k tokens: the CLI runs `ToolSearch` mode `tst`, so built-in schemas are deferred. The `tree` MCP tools are loaded directly, with no ToolSearch hops in 257 transcripts.
- **Read budget.** Raising `MAX_TREE_TOOL_CALLS = 8` to 12–16 for the author (plan Phase 2.3) costs about $0.014 per extra read with CLAUDE.md, about $0.005 without, so +$0.05–0.15 per mint. That is acceptable.
- **Sessions A–D.** Contemplation (`introspect` at about 21.6k context p50, `update_self_model` at 42.6k) is paused in production. The planner and critic carrying no self-model slab removes the volatile `_volatile_identity_block` from those prefixes.
- **Session title calls.** Each CLI session also fires a Haiku `generate_session_title` request (seen in the debug logs). It is minor; check whether `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` removes it.

### Combined estimate per mint run (on top of the plan's own costs)

| Configuration | Typical KEEP | Abstain |
|---|---|---|
| Plan as written | $1.8–2.6 | about $0.6 |
| With L1 + L2 + L4 (+ L3) | **about $0.8–1.2** | about $0.3 |

The improvement is mostly fewer tokens written to cache. For a 5-node run, cache writes fall from about 110k tokens to about 15–40k.

**Per day after the overhaul:** about $9 → about $5, plus about $1.5–2.5 more from L6 on each implementation. Against the historical mix the same levers are worth about $25–35 per day; most of the remainder is the deleted callers already counted in L5.

### How to measure

1. **`maestro cost-report --json`** grouped by caller, and by the new `run_label` (plan Phase 0.4), reporting per run: total tokens, cache-write share, cache-read share, and output.
2. **Cold-floor counter.** Count rows in `cost_samples.jsonl` with `cache_creation_tokens ≥ 15000`, per caller per day. Baseline: 76 per day (09-15 → 10-10). Target: fewer than 1 per mint run.
3. **Floor canary.** The `startup_probe` context per startup: about 21.7k now, about 8k after L1.
4. **Prefix identity.** Transcript sidecars (`tools_advertised`, `mcp_servers_advertised`) and `maestro tool-surface-audit` should show every node of a run with identical lists.
5. **Quality gates.** Run `plan-eval --split test` A/B on held-out replay for L1 (author), L4 (effort) and L6 (auto_fix fresh session). Flip a lever only if validity stays within the plan's pre-registered thresholds.
6. **Metering caveat.** Early-exit rows (`estimated=True`, from `_finalize_usage` when `complete_on` fires) undercount output. `curate_pending_plans` estimated rows show 5 output tokens; reported rows show 768. Before/after comparisons must use non-estimated rows, or workflow nodes should drop `complete_on` (the `StructuredOutput` tool ends the call anyway).

The analysis scripts are in `/tmp/claude-1002/-home-maestro-maestro-dev/5129edbd-40a6-45b1-8c8c-2fbb83eac527/scratchpad/tok/` (`tl_consts.py` measures prompt constant sizes). The cost aggregator I wrote there as `agg.py` was overwritten by another agent writing to the same shared scratchpad, so the per-caller tables above came from inline one-off scripts and are not saved.