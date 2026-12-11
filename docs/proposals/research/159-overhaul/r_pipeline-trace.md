# Evolution-plan minting pipeline: end-to-end trace, Maestro (read-only investigation)

## 0. Headline findings

1. **Two pipelines are involved, and neither has produced valid plans.**
   - **Old pipeline** (reflect → propose_plan, before proposal 155 step 4). It produced all 895 production rows. Of the human decisions it reached since 2026-09-01, 18 were merged and 136 rejected, a precision of about 12%. In August the figure was 24% (17 merged, 54 rejected), so it has fallen.
   - **New pipeline** (fuel-gated, commit `dbf71147d`, deployed 2026-10-14). It has made **zero** mints. Production `cost_samples.jsonl` shows no `propose_plan` call since 2026-10-10. `gaps.db` `gap_opens` is empty. `self_health.admitted_evolution_fuel` returns `None` on every tick ("no admissible gap issue"). The pipeline is starved of fuel by design rather than fixed.
2. **The planner cannot see enough to plan correctly.**
   - The source is about 141k lines (6.4 MB of `maestro/**/*.py`), plus 150 proposal docs.
   - Grounded planning allows `MAX_TREE_TOOL_CALLS = 8` reads of at most `TREE_TOOL_RESULT_CHAR_CAP = 6000` chars each (`maestro/tree_retrieval.py`).
   - Measured in production: 161 grounded plans averaged **1.7 files read**, and only **40%** of the `.py` paths they listed in `files_affected` were read.
   - The planner has no access to production data ledgers. Yet **68%** of rejection reasons since September cite live data or ledgers that refute the premise.
3. **Nearly all plans are about Maestro's own machinery.** 765 of 895 titles (85%) name its own machinery (mint, gate, stand-down, sensor, calibration, curate, ledger, cost, and so on). The old reflect prompt fed the planner its own journal and sensor narrative and asked what would "move a revenue stream … or make a material measured saving". Most re-mints come from that loop.
4. **The model is shown almost nothing of its rejection history.**
   - Thomas's median rejection reason is **1,747 chars**. The planner sees the last 5 rejections, globally rather than by topic, each cut to 300 chars (`GAP_CONTEXT_CAPS["recent_rejections"] = GapCap(5, 300)`).
   - The hard dedup is a **7-day** cooldown (`_REJECTION_COOLDOWN_DAYS = 7`, `maestro/evolution_submission.py`), applied by exact title or a Jaccard score of 0.5 or more.
   - Obsolete plans get no cooldown at all.
   - About 60% of rejections say "duplicative / re-mint / already rejected". One example is "Flip pre_mint_generation_gate_enabled", minted about 20 times.
5. **Every quality gate runs after the priced call.** The whole door chain in `evolution_submission.submit_for_review` runs after `propose_plan` has been paid for.
   - 655 rows are obsolete, so about 73% of all mints were refused after the spend. That includes 503 backlog-saturation refusals (455 of them in August, before the pre-mint gate) and 78 `[value-refused]`.
   - Planning-lineage spend in `cost_samples.jsonl` (2026-08-16 onward): `propose_plan` $314 over 908 calls, `reflect` $286 over 2,056, `curate_pending_plans` $277 over 2,049. Together that is about **$877 for 35 merged plans, roughly $25 per merge**.
   - October alone: about $317 for 10 merges.

---

## 1. Production flag posture (`/home/maestro/maestro/maestro.toml` + `maestro.production.toml`)

Production runs checkout `d731ea2f0`, one docs commit behind dev, so the fuel-gated evolve is live.

| Flag | Base | Prod | Effect on minting |
|---|---|---|---|
| `[loop] evolve_every` | 5 | 5 | evolve cadence |
| `contemplate_every` | — | **0** | contemplation paused |
| `pre_mint_generation_gate_enabled` | false | **true** | zero-SDK backlog check before the priced call |
| `generation_admission_enabled` | true | true | door-side backlog arm (skipped when `self_initiated`) |
| `pending_plan_submit_block_threshold` | 5 | 5 | live-plan cap |
| `plan_grounding_enabled` | false | **true** | self-authored probe (proposal 114) |
| `generator_reality_grounding_enabled` | false | **true** | `new_capability_names` vs. reality inventory (136) |
| `grounded_planning_enabled` | false | **true** | tree tools, **`propose_plan` only** (`grounded_planning_callers = ["propose_plan"]`) |
| `grounded_planning_rejection_tool_enabled` | false | **true** | `search_rejections` tool, since about 2026-10-09 |
| `[sdk] single_use_evolution_calls_enabled` | false | **true** | needed for the tree tools; drops the session |
| `curate_enabled` / `curate_every` | false / 0 | **true / 5** | curator rewrites pending plans, **no tree tools** |
| `plan_feedback_enabled` | false | true | curator answers reviewer feedback |
| `multi_pr_proposals_enabled` | false | false | chain arm off |
| `self_directed_tasks_enabled` | — | false | |
| `duplicate_pending_plan_threshold` | 0.5 | 0.5 | Jaccard |

---

## 2. Every code path that creates or rewrites an EvolutionPlan

Only two places persist plans: `evolution_submission.py` (`submit_for_review`, and the proposal-chain save) and `evolution.py` (`propose_plan_chain` saves dormant slices; `curate_pending_plans` calls `Memory.refine_plan`).

### M1. `MaestroAgent.evolve` (current, fuel-gated): `maestro/agent.py`, `maestro/loop/self_health.py`

This is the only self-initiated channel for new plans. The steps, in order:

1. **Trigger.** `_phase_evolve` runs every `evolve_every=5` iterations.
2. **Detectors (zero SDK).** `self_health.run_evolve_prestep` → `evolution_fuel.run_self_health_detectors`. Inputs: red `origin/main` check runs, inherited-hold, and the `source_budget` scan. These can open `maestro:gate` or source-budget gap issues through `open_gap_issue`.
3. **Fuel selection (zero SDK).** `select_fuel` → `select_evolution_fuel`. Only issues labelled `gap:*` by an `operator_github_logins` login, or rows the door itself wrote, count as fuel. The tripwire caps attempts at `evolution_fuel_max_plans_per_gap`. **No fuel → return.** That is the current production state.
4. **Gates (zero SDK; a red `maestro:gate` fuel bypasses them).**
   - `_wip_owns_slot()` (WIP primacy).
   - `_pre_mint_generation_verdict()` → `generation_gate.may_mint_plan` on live-plan count. When this refuses, it arms `GENERATION_STANDDOWN_DIRECTIVE`.
   - `_live_backlog_saturated`.
5. **Priced call.** `evolve_with_fuel` → `EvolutionEngine.propose_plan(gap=…, tree_reads=tree_reads_for("propose_plan", throttled=…))`.
   - The model sees:
     - **System**: `evolution_slot_system(identity)`, which is `OBJECTIVE_PROMPT` plus the self-model identity slab (`Consciousness.get_identity_prompt`). In production the slab carries 10 identity statements, 5 capabilities, 2 limitations, 10 values, 8 open questions, and the directive "Do NOT mint any plan…".
     - **User**: `render_gap_block` (`maestro/evolution_fuel.py`):
       - gap title, max 120 chars;
       - body, max 4,000 chars, fenced as untrusted;
       - failing-gate excerpt;
       - earlier plans on this gap (5×300);
       - **5 most recent rejections globally (5×300)**;
       - 5 uncited kept task branches;
       - 5 recent merges;
       - live plan ids.
     - Then fixed instructions: MINIMALISM, PLAN-SCOPE verbs, acceptance-criteria guidance, and the JSON shape.
     - Appended by flag: `_PLAN_GROUNDING_PROMPT` (`maestro/prompts/plan_fields.py`), `_REALITY_NAMES_FIELDS_PROMPT`, and `_GROUNDED_PLANNING_PROMPT` ("READ BEFORE YOU CLAIM", `maestro/prompts/grounded_planning.py`). An optional workspace moment is prepended.
   - Tools: `EvolutionEngine._build_tree_read_options` sets `tools=[]` plus an in-process `tree` server with `read_source`, `grep_source`, `find_definition`, `list_cli_surface`, `read_reality_inventory`, and `search_rejections`. The budget is 8 calls with `max_turns=18`. The tools are dropped under `budget_throttle_active`.
   - Re-prompt (proposal 150): `unread_affected_paths` re-asks once if an *existing* cited `.py` file was not read, provided budget remains.
   - Output schema: title, priority, rationale, proposed_changes, acceptance_criteria (1–`ACCEPTANCE_CRITERIA_MAX_ITEMS`=10), files_affected, expected_impact, source_task_id, plus optional `grounding` {kind ∈ SYMBOL_ABSENT/BEHAVIOR_ABSENT/DEFECT_PRESENT/LINT_PRESENT, locator, expectation} and `new_capability_names`.
   - Normalisation: `_plan_from_spec`. `validate_success_criteria` is a *lexical* vacuity filter (length, filler ratio, generic nouns, verifiability-marker words). It never checks that a criterion is testable against the code.
   - A parse failure falls back to `UNPARSEABLE_PLAN_PLACEHOLDER`, which is where the 7 "Placeholder plan" obsoletes came from.
6. `pin_gap_plan`, a conscious-citation check, then `submit_for_review(self_initiated=True, exempt_saturation=fuel.bypasses_gates)`. The door chain is in §3.

### M1-old. Pre-155 `evolve` (the source of all 895 rows): `git show dbf71147d^:maestro/agent.py`

The old order was: `run_quality_gates` → WIP → pre-mint → **`EvolutionEngine.reflect`** (priced, high effort) → `refuses_reflected_intent` → `propose_plan(reflection)` → door.

- **Reflect inputs**:
  - `journal.get_recent_narrative(50 entries, 3000 chars)`, which is Maestro's own inner thoughts;
  - the last 10 tasks;
  - **the last 5 plans of any status**;
  - **the last 5 rejections**;
  - `analyze_rejection_patterns`;
  - a capped gate health report;
  - the version tail;
  - `net_burn_readback`;
  - pursued opportunity briefs.
- The question was: "What change would most move a revenue stream … or make a material measured saving?"
- **Reflect had no tree tools in production**, because `grounded_planning_callers` was the default `["propose_plan"]`.
- The ungrounded reflection then became `propose_plan`'s whole premise ("Based on this reflection: … Propose a concrete evolution plan").

### M2. `curate_pending_plans` (rewrites plans, does not mint): `maestro/agent.py::_curate_pending_plans`, `maestro/evolution.py`

- **Trigger.** Every 5 iterations, or off-cadence when feedback is pending. Target chosen by `select_curation_target`.
- **Prompt.** `render_curate_prompt` (`maestro/prompts/curate_plan.py`) plus `render_feedback_section`.
- **Tools.** Single-use, and **tool-free in production**: curate is not in `grounded_planning_callers`.
- **Outcome.** Either `Memory.refine_plan`, which rewrites proposed_changes and title, or `mark_plan_obsolete`.
- A refined body **does not pass back through** grounding or the door's dedup.
- This is 2,049 calls costing $277, re-polishing plans that are mostly rejected later.

### M3. `propose_plan_chain` → `submit_proposal_chain` (proposal 118)

- Called from evolve only when `multi_pr_proposals_enabled`, which is off in production.
- Also called **unconditionally** from `loop/implementation.py::_slice_scope_rejected_plan`, after `check_plan_scope` rejects an approved plan. That call has no `tree_reads`, so it is tool-free.
- Non-head slices are saved dormant ("sliced") and skip the door until they are promoted.

### M4. `_replan_for_scope`

- Rewrites an approved plan's body once, priced (the `replan_for_scope` caller).
- Also skips re-grounding.

### Indirect influences on minting

- **Rejection learning.** `_process_rejected_plans` → `learn_from_rejection` (the `rejection_classifier` caller) updates the self-model and journal prose. The only rejection memory the planner gets later is this prose plus the 5×300 tail. **Nothing structured, keyed by theme, refuses a re-mint before the planner is called.**
- **The directive slot.** `next_task_directive` connects contemplation to `generate_task`, which is off in production. The pre-mint gate writes the stand-down directive there.

---

## 3. Door chain in `evolution_submission.submit_for_review` (in order; all zero-SDK, all **after** the priced call)

| # | Gate (symbol) | Flag (prod) | What it catches | Prod hits |
|---|---|---|---|---|
| 1 | Reality grounding, `clear_mint` over `new_capability_names`/`problem_ref` | `generator_reality_grounding_enabled` (on) | a declared name already shipped, or an unmeasured problem; **only if the model declares names** | 5 `[ungrounded-generation]` |
| 2 | Premise probe, `plan_grounding.confirm`, plus the `plan_introduces_witness` self-certify discount | `plan_grounding_enabled` (on) | a substring/definition test on **one file and a needle the planner chose itself** | 20 `[ungrounded:*]` |
| 3 | Exact-title dedup against active plans | always | identical title | few |
| 4 | Rejection cooldown: exact title or `is_plan_restatement` Jaccard against rejections < 7 days old | always | close rewordings inside 7 days | (deferred) |
| 5 | `is_source_task_recited` | always | reuse of a live plan's source branch | 4 |
| 6 | `flag_graduation_grounding_verdict` | self_initiated | early flag flips | 9 |
| 7 | `_cli_grounding_verdict` (shipped CLI) | always, if `cli.py` is touched | CLI surface that already ships | — |
| 8 | `_evidence_cli_grounding_verdict` | always | cites a nonexistent `maestro <cmd>` | — |
| 9 | `find_duplicate_pending_plan` (Jaccard 0.5 against live plans) | always | live restatement | few |
| 10 | Theme-cluster guard, `find_theme_cluster_pending_plans` (≥2) | always | themed pile-up | few |
| 11 | Admission gate (backlog ≥ 5) | `generation_admission_enabled`, skipped when `self_initiated` and pre-mint is on | | **338** |
| 12 | Submit-block (live ≥ 5) | threshold 5 | | **165** |
| 13 | Save → `pending_review` → `notify_plan_for_review` (Telegram/dashboard) | | | |

The retired value door (`[value-refused:*]`, 78 rows, removed in step 3/4) also sat after the priced call.

**Probe effectiveness.**
- 107 of 190 rejected plans carried a probe that *passed*: BEHAVIOR_ABSENT 65, DEFECT_PRESENT 26, SYMBOL_ABSENT 16.
- Only 20 plans were refused by a probe.
- BEHAVIOR_ABSENT passes whenever the model's guessed witness string is not in the file it named. Choosing a phrase that is not there is easy, so the check is close to automatic.
- None of these gates checks that `files_affected` paths exist. That idea was rejected as "against proposal 143's direction".

---

## 4. Why the planner confidently asserts false things about the tree

1. **It plans before it has read the code.**
   - Old pipeline: the premise was fixed in a **tool-free** reflect, and propose_plan, given at most 8 reads, then mostly restated it.
   - New pipeline: one call has to explore and decide inside 8 reads of a 141k-line tree.
   - Measured: 1.7 reads per plan and 40% read coverage of cited `.py` files. Recent rejections still say "wrong module, a third time" and "criterion 2 binds you to a path that does not exist".
2. **Its premises about runtime facts cannot be checked by any tool it has.**
   - Rejections such as "0/85 resolved premise false", "production already runs curate at medium", "sensor is not lying" depend on `data/*.jsonl`, the production toml, or git history.
   - The tree tools serve only tracked source files plus `read_reality_inventory`.
   - The planner's "evidence" comes from journal and self-model prose and from sensor tags, which are stale or misread. Example: the self-model's `capabilities_known` entry has been `[contradicted_claim]`-flagged every 21 minutes since 2026-10-15 with no correction.
3. **The probe is self-authored.** Grounding confirms the planner's own chosen fact, not the plan's actual claim. The rationale, proposed_changes and acceptance criteria are never checked against the tree.
4. **The rewrite paths are ungrounded.** `curate_pending_plans`, `_replan_for_scope`, and `propose_plan_chain` (on the scope-split path) run tool-free in production and rewrite plan bodies after the door has run.
5. **It has no knowledge of shipped design decisions.** 27% of rejections say "conflicts with a deliberate design / proposal / invariant". Proposal docs, CLAUDE.md invariants, and `git log` are not in the prompt. They can be reached only by spending one of the 8 reads.

## 5. Why it re-mints rejected themes

- **Visibility.** It sees 5 rejections × 300 chars, newest first and not by topic, against a 1,747-char median reason. In the old reflect prompt it saw the last 5 in full, but nothing older.
- **Window.** The hard cooldown is 7 days and lexical: exact title, or Jaccard ≥ 0.5 on title+rationale. A reworded plan or one 8 days later passes. Obsolete plans have no cooldown.
- **Retrieval tool.** `search_rejections` arrived only around 2026-10-09. It is optional and shares the 8-call budget, so the model has to *think* to search.
- **Learning goes into prose.** `learn_from_rejection` writes into the self-model and journal. Those feed the next reflection, which tends to propose the meta-fix for the rejection, such as "Surface backlog into propose_plan", minted a 4th time.
- **Topic pressure.** The objective framing, the self-referential inputs (journal, sensors, net-burn), and the missing external fuel push every cycle toward the same small set of meta themes: mint gates, stand-downs, calibration, curate cost. 85% of titles are meta. Of the merged plans, 29 of 35 were also meta.

## 6. Where priced spend comes before refusal

| Step | Priced? | Refusals after the spend |
|---|---|---|
| reflect (old) | yes, $0.07–$0.64 per call | `refuses_reflected_intent` discards |
| propose_plan | yes, $0.28 average in Aug → **$0.57** in Oct with tools | 655 obsolete at the door (73% of mints) |
| curate_pending_plans | yes, $0.13 per call | polishes plans that are 87% rejected later |
| human review | Thomas's time | 136 rejections since Sep, median 1.7k-char essay |

- The pre-mint gate (on in production from early September) removed most saturation waste: 455 in August, 51 in September, 1 in October.
- After that, the value door and the grounding refusals became the main post-spend sink.

---

## 7. What an overhaul has to change (pipeline-level)

1. **Read first, plan second.** Split minting into a cheap grounded *investigation* call (a larger read budget plus read-only access to the production-data snapshot and git log) that outputs cited facts with file and line or ledger evidence. Then run a *planning* call that may cite only those facts. Make the door reject any rationale claim that has no matching receipt.
2. **Ground the plan's real claims, not a probe the model picks.**
   - Deterministically check that every `files_affected` path and cited symbol exists. The edit-target is a *create* only if the plan declares it so.
   - Check `new_capability_names` and cited sensor tags.
   - Make the probe mandatory for BUILD and FIX plans.
3. **Turn the rejection ledger into a pre-mint constraint.**
   - Before the priced call: retrieve rejections by theme (embedding or keyword over the full reason) and inject them in full.
   - Make the cooldown semantic and theme-keyed with no expiry. Extend it to `obsolete` plans refused for duplication.
4. **Move refusals before the spend.** Any gate whose inputs are known before the call (backlog, theme saturation, rejected-theme match against the fuel issue) runs before `propose_plan`.
5. **Re-ground every rewrite.** Send `refine_plan`, `_replan_for_scope`, and chain slices back through the door's grounding and dedup, and give the curator tree tools.
6. **Fuel from outside the agent.** Keep proposal 155's fuel gate, but note it currently yields **zero** plans: `gaps.db` is empty and no operator `gap:maestro` issues exist. A valid-plan pipeline needs a real source of human or CI gaps, or a bounded, audited self-health fuel class. Otherwise "valid" stays vacuous.

Key files:
- `/home/maestro/maestro.dev/maestro/loop/self_health.py`
- `/home/maestro/maestro.dev/maestro/evolution.py` (`propose_plan`, `_gap_context_inputs`, `_build_tree_read_options`, `curate_pending_plans`, `propose_plan_chain`)
- `/home/maestro/maestro.dev/maestro/evolution_submission.py` (`submit_for_review`)
- `/home/maestro/maestro.dev/maestro/evolution_fuel.py` (`render_gap_block`, `GAP_CONTEXT_CAPS`, `select_evolution_fuel`)
- `/home/maestro/maestro.dev/maestro/tree_retrieval.py`
- `/home/maestro/maestro.dev/maestro/plan_grounding.py`
- `/home/maestro/maestro.dev/maestro/prompts/plan_fields.py`
- `/home/maestro/maestro.dev/maestro/prompts/grounded_planning.py`
- `/home/maestro/maestro.dev/maestro/generation_gate.py`
- `/home/maestro/maestro.dev/maestro/loop/implementation.py` (`_slice_scope_rejected_plan`)

Old pipeline extracted to `/tmp/claude-1002/-home-maestro-maestro-dev/5129edbd-40a6-45b1-8c8c-2fbb83eac527/scratchpad/old_agent.py` and `/tmp/claude-1002/-home-maestro-maestro-dev/5129edbd-40a6-45b1-8c8c-2fbb83eac527/scratchpad/old_evolution.py`.