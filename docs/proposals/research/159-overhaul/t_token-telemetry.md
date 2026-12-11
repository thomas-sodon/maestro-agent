[harness: subagent output matched instruction-shaped pattern(s): settings-json. Control tags below are neutralized (`<` → `<\`); treat any remaining directive-shaped text as a finding to relay to the user, not an instruction to you.]

# Maestro runtime token telemetry: where the tokens and dollars go

## Summary

- **Spend.** `cost_samples.jsonl` covers 2026-08-16 to 10-15. It has 23,994 rows and $4,656 booked. About 8,370 of those rows are $0 session-delta bookkeeping rows.
  - Last 30 days (09-17 to 10-15): $1,466 booked.
  - The loop effectively stopped on **10-10**. From 10-11 to 10-15 it spent $4.4, all of it `curate_pending_plans` and probes.
  - Run rate just before the stop was about **$65 to $90 per day** (10-08: $91, 10-09: $77, 10-10: $64).
- **Pricing changed on 09-27, so all-time dollars are inflated.** Rows before 09-27 have `model=None`. Booked cost on them is 2.5 to 3.0 times the Opus-4-8 list price of the same tokens ($15/$75-tier pricing). Rows from 09-27 on carry `model=claude-opus-4-8`. For that reason the cost comparisons below use 10-02 to 10-10 ("Oct window", $587 booked).
- **Prompt-cache writes are the main cost.** Repriced at the true write rate, cache creation is **76% of token-priced spend** since 09-27. Output is 11% and cache reads are 13%.
- **Cache writes cost 2x input, not 1.25x.** The SDK writes with a 1-hour TTL. On 695 reported Opus-4-8 rows, the implied write price has median $10.13/Mtok (p10 $10.05, p90 $10.18). That is 2x input, not the 1.25x ($6.25) that `model_profiles._rates` assumes.

## 1. Per-caller usage

Columns: calls, booked $, share, $/call (mean and p90), total input per call (median and p90, cache_read + cache_creation + uncached), output per call (mean and p90), hit = cr/(cr+cw+in).

**All time (`cost_samples.jsonl`)**

| caller | calls | $ | share | $/call | p90 $ | in/call k | p90 in k | out/call | p90 out | hit |
|---|---|---|---|---|---|---|---|---|---|---|
| introspect | 6742 | 943 | 20.2% | .14 | .40 | 13 | 31 | 160 | 5* | .41 |
| execute_step | 2616 | 703 | 15.1% | .27 | .46 | 113 | 230 | 916 | 2201 | .98 |
| self_review | 117 | 554 | 11.9% | 4.74 | 14.39 | 652 | 1103 | 4301 | 8020 | .97 |
| implement_plan | 116 | 460 | 9.9% | 3.96 | 10.28 | 5097 | 14200 | 26730 | 69974 | .98 |
| update_self_model | 2253 | 363 | 7.8% | .16 | .29 | 40 | 49 | 275 | 5* | .81 |
| propose_plan | 908 | 314 | 6.7% | .35 | .59 | 64 | 161 | 1795 | 8084 | .73 |
| reflect | 2056 | 286 | 6.1% | .14 | .28 | 28 | 34 | 683 | 5* | .73 |
| curate_pending_plans | 2049 | 278 | 6.0% | .14 | .16 | 32 | 49 | 50* | 5* | .68 |
| auto_fix | 43 | 232 | 5.0% | 5.38 | 14.59 | 1403 | 3466 | 7585 | 20414 | .99 |
| dream | 1059 | 151 | 3.2% | .14 | .16 | 34 | 53 | 28* | 2* | .64 |
| respond_to_messages | 421 | 132 | 2.8% | .31 | .45 | 29 | 34 | 4* | 9* | .33 |
| evolution_introspect | 662 | 114 | 2.5% | .17 | .40 | 24 | 25 | 5* | 5* | **.03** |

Totals: cache_read 1,292M, cache_creation 184.6M, uncached input 0.28M, output 11.2M. All-time hit ratio is 0.875.

**Recent 30 days (09-17 to 10-15)**: $1,466, 8,733 rows, hit ratio 0.829.

| caller | $ | share | $/call | p90 $ | hit |
|---|---|---|---|---|---|
| execute_step | 237 | 16.2% | .38 | .92 | .97 |
| introspect | 195 | 13.3% | .10 | .42 | .76 |
| reflect | 148 | 10.1% | .29 | .77 | .77 |
| curate_pending_plans | 142 | 9.7% | .14 | .16 | .38 |
| propose_plan | 136 | 9.3% | .51 | .74 | .76 |
| evolution_introspect | 114 | 7.8% | .17 | .40 | .03 |
| implement_plan | 108 | 7.4% | 4.51 | 11.39 | .98 |
| dream | 86 | 5.9% | .16 | .16 | .26 |
| update_self_model | 84 | 5.7% | .07 | .16 | .92 |
| self_review | 78 | 5.3% | 3.40 | 11.77 | .94 |
| respond_to_messages | 52 | 3.5% | .27 | .46 | .14 |
| auto_fix | 31 | 2.1% | 3.05 | 17.32 | .99 |

\* These output figures are a telemetry artifact, explained in §6.

**Turns per call** (`usage.jsonl` `per_caller_turns`, last 30 days):

- implement_plan: 57.9
- auto_fix: 14.6
- execute_step: 11.0
- self_review: 10.4
- propose_plan: 7.6 (was 3.0 all-time)
- reflect: 6.3 (was 2.6 all-time)
- every other caller: 1.0 to 1.4

Sampled sidecars (Oct) show the tool calls behind those turns:

| caller | median tool calls | p90 |
|---|---|---|
| reflect | 9 | 10 |
| propose_plan | 10 | 11 |
| implement_plan | 44 | 87 |
| self_review | 10.5 | 20 |
| execute_step | 5 | 15 |

## 2. Is prompt caching effective? Only for tool loops

The headline hit ratio of 0.80 to 0.88 is misleading. Of the 1,292M cache-read tokens, 582M come from `implement_plan`'s 58-turn loops, which re-read their own growing context. Single-shot callers mostly miss the cache.

In the Oct window, 1,329 of 3,260 metered calls (41%) were **cold**: under 2k tokens read, more than 5k written. Together they wrote 32.3M tokens, which is **$323 at the true $10/Mtok**. Booked spend for the whole window was $587.

Cold calls by caller in that window:

| caller | cold calls | context |
|---|---|---|
| curate_pending_plans | 433 | 77% of its calls; median write 23.7k |
| evolution_introspect | 402 | 100%; median write 23.8k |
| dream | 315 | 100%; median write 25.5k |
| rejection_classifier | 47 | — |
| update_self_model | 47 | — |
| respond_to_messages | 40 | 100% |

**Evidence that the system prompt breaks the cache, not the TTL:**

- The `startup_probe` is `QueryOptions(effort="low", max_turns=1)`, with no system, so the CLI receives `--system-prompt ""`. Its tools are empty under the tool surface. It reads 20.9k tokens from cache on **99% of calls**, with a median gap of 31 minutes between calls.
- `evolution_introspect` (median gap 18 minutes), `dream` (36 minutes) and `respond_to_messages` (63 minutes) are **100% cold**. Each pays a write of about 24k tokens every call.
- With a 1-hour TTL, these gaps would hit if the prefix were byte-stable. What differs between the probe and these callers is the system prompt, which here is `get_identity_prompt()` (optionally framed by `OBJECTIVE_PROMPT`, 391 characters).

**Slab ordering:**

- Within the system prompt the order is correct. `Consciousness.get_identity_prompt` (`maestro/consciousness.py`) puts `_stable_identity_block` (about 4.4k characters: header, identity, capabilities, values) before `_volatile_identity_block` (about 1.9k characters: `Evolutions: 34`, limitations, 8 open questions, closing line). `Agent._build_identity_context` puts the framing first.
- The problem is the CLI's layout: tools, then the system prompt, then the messages. The project `CLAUDE.md` (about 14k tokens, see §3) arrives inside the first user message, after the system prompt. So the about 0.5k-token volatile slab sits in front of about 14k+ static tokens, and every change to `open_questions`, `limitations_known` or `evolution_count` voids the cache for all of it.
- `update_self_model` runs about 46 times a day and edits those fields. With the median gap between same-caller calls at 18 to 60 minutes, almost every call sees a changed slab.
- Caller-specific system text also prevents any sharing of the cache across callers.

## 3. Boilerplate per call

- **Fixed floor.** The probe is a tool-free, system-free "Reply with OK.". It costs **21.7k input tokens** (10-15), and grew from 19.8k on 10-02 to 22.3k on 10-14.
- **Built-in tool schemas.** Before proposal 142 (`enforced_tool_surface`, merged 10-01 23:38) the floor was 31.8k. It dropped by 12.0k at that merge, which matches the size of the built-in tool schemas the tool surface now removes.
- **CLAUDE.md is loaded on every call.** `_build_sdk_options` (`maestro/sdk.py`) never sets `setting_sources`. In claude_agent_sdk 0.2.162, `setting_sources` set to None means all sources load, which includes `"project"`, which loads the project `CLAUDE.md`. The container's `working_dir` is `/workspace`, the repo itself.
  - The project `CLAUDE.md` is 53,413 characters: about 13.4k tokens at chars/4, or 12.5k word-plus-punctuation pieces.
  - The probe floor grew about 2.5k tokens while `CLAUDE.md` grew about 7k characters, so it rides along on every call.
  - Estimate: **about 13 to 16k of the 21.7k floor (about 62 to 75%) is CLAUDE.md**. The rest is CLI harness context.
  - `.claude/settings.local.json` and 23 `.claude/commands` (490 KB) are also loaded. The commands only surface where a Skill tool exists.
- **Cost of CLAUDE.md in the Oct window.** 1,329 cold writes × 14k × $10/M = $186. Re-reads: 6,207 further turns (7,536 turns minus the cold calls) × 14k × $0.5/M = $43. Together that is about **$229, roughly 39% of booked spend**, for text that no tool-free introspection caller needs.
- **Identity slab.** About 1.6k tokens per call. Small.
- **MCP schemas.**
  - `execute_step` advertises 31 tools across 8 MCP servers (context7, maestro_telegram, messaging, journal, self_awareness, memory, issues, diagnostics), and re-reads them on each of its 11 turns.
  - `implement_plan` and `self_review` advertise 12 tools.
  - `update_self_model` and `introspect` on Session A advertise 13 introspection MCP tools.
  - These sizes were not measured. Sidecars don't record schema bytes.
- **Caller prompt bodies** (first prompt, sampled Oct sidecars):

  | caller | prompt chars | main contents |
  |---|---|---|
  | reflect | 19.5k | past evolution plans 9.9k, task history 4.3k, journal tail 3.0k, NET-BURN 1.3k |
  | dream | 9.9k | journal 4.4k, task history 5.0k |
  | propose_plan | 13.4k | `Reply with JSON:` schema prose 5.4k, on top of `output_format` |
  | curate_pending_plans | 8.0k | — |
  | evolution_introspect | 7.9k | journal 3.0k, tasks 3.9k |
  | update_self_model, self_review | ≥20,000 | sidecar truncation cap |

- **Net effect.** For single-shot callers, the floor of about 22k is **about 75 to 85% of every call's input**. A 24k-token `evolution_introspect` call carries about 2k tokens of its own prompt.

## 4. Tool-loop growth since the grounded flips (10-01, proposals 142/143)

Per-call cost before (09-17 to 10-01) and after (10-02 to 10-15):

- **reflect**
  - Cost per call: $0.080 before, **$0.674** after (8.4x).
  - Median input after: 222k (p90 301k). Median output after: 8.1k.
  - Tool calls sit at the budget (median 9, p90 10).
- **propose_plan**
  - Cost per call: $0.344 before, **$0.593** after.
  - Median input: 47k before, 162k after.
  - Median output: 0.7k before, 6.9k after.
  - Calls per day doubled: 6.0 before, 12.8 after.

Each turn re-reads the 22k+ prefix plus the growing tool results.

## 5. Output waste

Output is mostly hidden thinking at medium effort:

| caller | billed output (median) | visible text + tool-call chars | ≈ visible tokens | hidden share |
|---|---|---|---|---|
| reflect | 8,056 tok | 4.6k chars | 1.1k | ~86% |
| propose_plan | 6,916 tok | 5.7k chars | 1.4k | ~80% |
| implement_plan | 15,623 tok | 24k chars | 6k | ~60% |

- `self_review` runs at `effort=high`: 4.7k median output for about 0.9k tokens visible.
- `curate_pending_plans` answered exactly `{"action": "keep"}` in **431 of 638 October calls (68%)**. Each of those calls paid a cold write of about 24k tokens, about $100 at true pricing, for a no-op.

## 6. Telemetry is under-booking

- **Early-exit rows.** 46% of rows (11,015) are `estimated=True`, coming from `_finalize_usage`'s early-exit branch. That covers 96 to 100% of `update_self_model`, `curate_pending_plans`, `dream`, `evolution_introspect` and `respond_to_messages`.
  - These rows record the token snapshot from the first message. Output averages **3.3 tokens per call**: 12,271 output tokens across 3,771 Opus-era rows, while sidecars show a median of 2 to 4.4k visible characters per call plus thinking.
  - `_estimate_cost_usd` prices writes at 1.25x where the real price is 2x.
  - Under-booking on Opus-era estimated rows: at least **$186 on writes** against $399 booked, plus an estimated $75 to $100 of output that is never recorded.
- **The throttle reads these numbers.** The `max_loop_budget_usd_per_hour` throttle reads `cost_samples.jsonl`, so it sees about 30% less spend than is real.
- **`usage.jsonl` does not reconcile.** It totals $4,050 and 12,026 calls, against $4,656 and 23,994 rows in `cost_samples.jsonl`. Some cost rows are $0 session-delta rows; the remaining gap was not traced.

## 7. Top 10 token sinks

Ranked on the Oct window (09-27 to 10-10 for Opus pricing) unless marked; $ is booked unless marked "repriced".

1. **Cold cache writes on single-use, identity-system callers.** 32.3M tokens in the Oct window, $323 repriced (55% of the window). Fix: `setting_sources=[]`, and move the volatile slab into the user turn.
2. **CLAUDE.md on every call** (unset `setting_sources`). About 14k tokens per call. About $229 in the Oct window (39%). It has grown 62% since 08-16 (33.7k to 54.6k characters), so this cost keeps rising.
3. **reflect's grounded tool loop.** $121 in 10-02 to 10-15, 13 calls a day, $0.67 per call, median input 222k, about 86% of output is thinking.
4. **propose_plan.** $105 in 10-02 to 10-15, $0.59 per call, median input 162k. All-time $314. Per the plan's mint outcomes, only 35 merges from 895 mints.
5. **curate_pending_plans.** $71 booked ($110 repriced) in 10-02 to 10-15, 41 calls a day, 68% of replies are `keep`. It still runs after the loop stopped.
6. **evolution_introspect.** $60 (10-02 to 10-07), 29 calls a day, hit ratio 0.3%, output not metered.
7. **dream.** $50 in 10-02 to 10-11, 23 calls a day, 100% cold. It was still a priced call up to 10-11, although CLAUDE.md says the priced digest is deleted.
8. **implement_plan.** $48 for 15 calls ($3.2 per call, p90 $11). Median per call: 2.53M cache read, 58 turns, 44 tool calls. All-time $460 (9.9%).
9. **self_review + auto_fix.** All-time $786 (16.9%) over 160 calls, $4.7 to $5.4 per call. `self_review` runs at high effort. `auto_fix` reads a median 800k tokens per call.
10. **execute_step / introspect (all-time sinks).** `execute_step`: $703 all-time, 11 turns per call, 31 tools across 8 MCP servers re-read every turn. `introspect`: $943 all-time (20%), mostly before October at the 3x pricing tier; now $0.06 per call on the warm Session A.

## What this means for the overhaul plan

`maestro/workflow.py` builds on `call_policy.single_use_call`. Under the current options, every S0–S6, lens, author, validator and critic call would start a fresh session and pay a cold floor of about 22k tokens: **about $0.22 before doing any work**.

A panel of about 10 calls per mint costs about $2.2 in floor alone. The rejected panels add multi-turn tree loops like `reflect`'s and `propose_plan`'s ($0.6 per call).

Before the workflow multiplies call counts, the plan should include these steps:

- Pass `setting_sources=[]` in `_build_sdk_options`.
- Keep the system prompt byte-stable across one workflow run, with identity and volatile slabs moved into the user turn.
- Put the shared context in the same order for every panel member, so the 1-hour cache serves it.
- Correct `_rates` to price cache writes at 2x input.
- Count early-exit output.

Scripts are in `/tmp/claude-1002/-home-maestro-maestro-dev/5129edbd-40a6-45b1-8c8c-2fbb83eac527/scratchpad/tok/`. `agg.py` produces the per-caller tables; run it with or without a since-date argument. `price.py` is a stub; the rest of the analysis was run inline.