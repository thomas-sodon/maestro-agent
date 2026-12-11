# Evolution-plan validity and admission guards: inventory and gap analysis

## TL;DR

- **The guards measure how full the backlog is, not whether a plan is valid.** Of 655 obsolete plans, 503 (77%) were refused only because the backlog was full. Another 78 (12%) hit a value gate that has since been retired. Only 41 (6%) were stopped by a guard that judges content: grounding, restatement or flag graduation.
- **No content guard has ever stopped a plan that a human later rejected for its content.** Since September, 136 plans reached Thomas and were rejected; 18 merged, an 11.7% merge rate. Of those 136 rejections, 61 are "duplicate", 45 "wrong_approach" and 30 "not_needed". I re-ran the production Jaccard tokenizer (`maestro.consciousness._content_tokens`) over every rejected plan against **every** earlier plan, whatever its status. **0 of 59 duplicate rejections reached the 0.5 threshold; the highest was 0.35 and the median 0.21.** So the lexical duplicate guards cannot catch the duplicates humans actually reject.
- **The tree-grounding probe is written by the same model that writes the claim.** 107 of the 136 rejected plans carried a `plan_grounding` probe, and **every one passed it**. The probe stopped only 20 plans in total, against those 107 that passed and were still rejected.
- **Plans whose planner read the tree are still rejected at about the same rate.** 45 of them were rejected (18 as duplicates) against 9 merged. The median plan read only **2** files, out of a budget of 8 (`MAX_TREE_TOOL_CALLS = 8`).
- **Every content guard runs after the priced `propose_plan` call.** Only the two backlog-saturation gates run before it.
- **The guard code has grown large.** About 5,200 LOC of production code and about 17,500 LOC across about 29 test files are devoted to plan gating. Since September the mint chain cost about $660: `propose_plan` $160, `curate_pending_plans` $190, `reflect` $170, `evolution_introspect` $114, `rejection_classifier` $26.

## 1. Pipeline position

Since `dbf71147d` (2026-10-14, proposal 155 step 4), the order is:

1. `MaestroAgent.evolve` → `self_health.admitted_evolution_fuel` runs first, at zero SDK cost. It selects fuel, then checks WIP primacy, then `_pre_mint_generation_verdict` → `generation_gate.may_mint_plan`, then `_live_backlog_saturated`.
2. Then come the priced calls: `EvolutionEngine.propose_plan` and, when the grounded flag is on, the `unread_affected_paths` re-prompt.
3. Then `evolution_submission.submit_for_review`, a chain of about 12 guards. All are zero-SDK and all run after the spend.
4. After that, the plan reaches Thomas.
5. Two more checks run later. `curate_pending_plans` (priced) runs on plans already pending. `check_plan_scope` / `_replan_for_scope` run at **implementation time, after human approval** (`loop/implementation.py::implement_plan`).

**Generation is currently stopped in production:**
- `gaps.db` has 0 `gap_opens` rows.
- `[evolution_fuel] operator_github_logins = []`.
- The last plan was minted on 2026-10-10.
- All the hit counts below therefore come from the free-minting regime that existed before proposal 155.

## 2. Guard inventory

"Pre" and "post" mean before or after the priced `propose_plan` call. Hit counts come from the 655 obsolete rows in `/home/maestro/maestro/data/evolution_plans.jsonl`, unless the row says otherwise.

| # | Guard (file :: symbol) | What it checks | Pre/post | Flag (default → prod) | Measured hits |
|---|---|---|---|---|---|
| 1 | `loop/self_health.py::select_fuel` → `evolution_fuel.select_evolution_fuel` | An operator-labelled `gap:maestro` issue exists; at most `max_plans_per_gap=2` plans per gap; retry budget | pre | always on (155) | Not ledgered. It now admits nothing, because the gap store is empty. |
| 2 | `wip_primacy` via `agent._wip_owns_slot` | Holds generation while an own PR has a blocker the loop can clear itself | pre | `wip_primacy_enabled` on → on | Log only |
| 3 | `generation_gate.may_mint_plan` via `agent._pre_mint_generation_verdict` | Live backlog ≥ `pending_plan_submit_block_threshold` (5). The theme arm is dead code here, because `candidate_is_self_measurement=False` is hard-coded. | pre | `pre_mint_generation_gate_enabled` off → **on** | Log only, no gate row. Its effect shows indirectly: admission-saturation obsoletes went 288 (Aug) → 50 (Sep) → 0 (Oct). |
| 4 | `self_health._live_backlog_saturated` | Same cap again; the backstop when #3 is off | pre | none | Log only |
| 5 | `evolution_submission.submit_for_review` → `reality_inventory.clear_mint` | A declared `problem_ref` / `new_capability_names` is already shipped or is an unmeasured problem | post | `generator_reality_grounding_enabled` off → on | **5** (`[ungrounded-generation:unmeasured-problem]`). Gap plans are pinned with `problem_ref=None`, so this guard is now nearly inert. |
| 6 | `plan_grounding.confirm` (proposal 114), plus `plan_introduces_witness` (the #4581 self-certifying check) | One probe the model writes itself: `SYMBOL_ABSENT`, `BEHAVIOR_ABSENT`, `DEFECT_PRESENT` or `LINT_PRESENT`, checked as a substring or definition-regex match against one file or corpus | post | `plan_grounding_enabled` off → on | **20** (16 `duplicate`, 4 `no-such-defect`), plus 2 `unevaluated`. 204 plans carried a probe (BEHAVIOR 124, DEFECT 56, SYMBOL 24); the refusal rate is 9.8%. |
| 7 | Exact-title dedup (inline in `submit_for_review`) | Normalised title equals a live plan's title | post | none | Records a row only for gap plans; otherwise it is a silent `return`, so not measurable. 1 row "Near-duplicate … (exact title)". |
| 8 | Rejection cooldown M1 (inline; `_REJECTION_COOLDOWN_DAYS=7`; `is_plan_restatement` against rejected plans) | Same title, or Jaccard ≥ 0.5, against a plan rejected in the last 7 days | post | none | Silent for non-gap plans (`_defer_gap_for_cooldown` stamps only gap plans). 0 `[deferred:cooldown:` rows. |
| 9 | `memory.is_source_task_recited` | `source_task_id` is already cited by a live plan | post | none | **5** |
| 10 | `flag_lifecycle.flag_graduation_grounding_verdict` | A self-initiated plan flips an `EXPERIMENTAL_FLAGS` flag before its `review_by` date | post | none | **9** (Oct 7–10) |
| 11 | `_cli_grounding_verdict` | Every proposed CLI token is already registered in `cli.py` (an AST walk). Skipped when #5 cleared a `cli:` declaration. | post | none | **0** |
| 12 | `_evidence_cli_grounding_verdict` | The rationale cites a `maestro <token>` command that is not shipped and not added by the plan | post | none | **0** |
| 13 | `Memory.find_duplicate_pending_plan` (`is_plan_restatement` over `LIVE_STATUSES`) | Jaccard ≥ `duplicate_pending_plan_threshold` (0.5) against a live plan | post | 0.5 / no prod override | **1** (Aug) |
| 14 | `Memory.find_theme_cluster_pending_plans` | ≥ `pending_plan_cluster_threshold` (2) live plans share the candidate's dominant token | post | none | **0** |
| 15 | `memory.find_pending_plan_cluster` | ≥ `pending_cluster_max` (2) live plans at Jaccard ≥ 0.35 | post | none | **0** |
| 16 | Generation-admission gate (`generation_admission_enabled`) | Live count ≥ 5. Skipped when the plan was pre-gated by #3. | post | on → on | **338** ("Admission gate refused net-new mint"), 288 of them in August |
| 17 | Submit-block (`loop_pending_plan_submit_block_threshold`) | Same cap; content-blind | post | 5 → 5 | **165**, all in August |
| 18 | Value-claim arm (`[value-refused:*]`) | A net-burn value declaration | post | **retired** in `a0b989bf2` (2026-10-15); classifier still in `audit_checks._DOOR_REFUSAL_REASON_TABLE` | **78** (gate_activations `value_claim/obsolete`=78), Oct 7–10. 44 were `kind-none`. |
| 19 | `propose_plan` parse handling: `ProposalParseError`, `UNPARSEABLE_PLAN_PLACEHOLDER` fallback | Unparseable JSON / schema rejected | post | none | 1 `evolution_skip` event. **No content check on a literal "placeholder" plan.** |
| 20 | Backlog sweeps: `Memory.sweep_clustered_pending_plans`, `sweep_restatement_pending_plans`, `sweep_expired_pending_plans` (called from `loop/task_generation.py`) | Jaccard clustering and expiry on plans already pending | post, after notify | `restatement_sweep_enabled` on | **0** identifiable rows in the hot ledger |
| 21 | `EvolutionEngine.curate_pending_plans` (`_apply_curate_obsolete`) | The LLM re-reads a pending plan and rewrites or obsoletes it | post, after notify | `curate_enabled` off → on, every 5 iterations | About **33** free-text obsoletes. These include all 9 literal-"placeholder" plans and the only working semantic duplicate catches ("Sixth restatement of…", "Subsumed by pending PR #3972…"). |
| 22 | `planner.check_plan_scope(_detailed)` → `loop/implementation._replan_for_scope` / `_slice_scope_rejected_plan` | Each file in a multi-file plan must have a verification verb | **after human approval** | none | `replan_for_scope` was called 3 times since Sep ($0.98) |
| 23 | `EvolutionEngine.learn_from_rejection` (+ `loop/rejection_sessions.py`) | Classifies the rejection and updates the self-model; the category feeds the reality inventory and the `search_rejections` tree tool | after rejection | always | 190 records (duplicate 93, wrong_approach 53, not_needed 40). Advisory only: **no guard consumes the category as a hard refusal.** |
| 24 | Grounded planning (`tree_retrieval`, proposals 143 and 150), plus `grounded_planning_rejection_tool_enabled` | Gives the planner read-only tree tools and re-prompts it when it skipped reading a `files_affected` file | during the priced call | off → on (both) | 161 plans with `grounded_reads`: 45 rejected / 9 merged; median 2 reads |
| — | `task_gates.GATE_CHAIN` (20 `TaskGate`s) | Gates **task** generation, not plans. Plans relate to it only through `source_task_id`. | — | various | cost_risk blocked 306 (Aug). Out of scope for plan validity. |

The pre-proposal-155 production checkout runs the same door code. Prod is at `d731ea2f0`, one merge behind dev; the value arm is gone in both.

## 3. What slips through every guard, and why

These are the 136 rejections since September, classified with `rejection_history.jsonl` and a lexical tag over the reasons. A reason can carry several tags.

**Semantic duplicates (61, the largest class) and "already ships" (46 reasons say so outright)**
- **Why the lexical guards miss them:** guards #8, #13, #14 and #15 measure content-word Jaccard. Plan text averages about 88 content tokens, and the LLM paraphrases freely, so a real duplicate lands at Jaccard 0.15–0.35.
  - The best match any human-rejected duplicate had against *any* earlier plan was 0.35, which sits exactly at the loose cluster cutoff (#15) but needs ≥ 2 live companions to fire.
  - The guard family has 1 lifetime hit.
- **Why the tree guards miss them:** most "already ships" rejections are duplicates of **shipped code**, not of other plans. Example: plan 9226 "…exactly rule-22 green_ready_handoff…".
  - Only #5, #6, #11 and #12 read the tree.
  - #11 and #12 cover CLI tokens only (0 hits).
  - #5 needs a declared capability *name*, and a shipped behaviour under a different name passes.
  - #6 checks a witness string the model chose itself (next point).

**False premise (46) and wrong approach (45)**
- `plan_grounding.confirm` checks **one** probe, and the planner writes both the premise and the probe.
- A `BEHAVIOR_ABSENT` probe passes whenever the model's chosen witness substring is missing from one named file. Because the model picks the string, this is easy to pass by accident or on purpose; #4581's `plan_introduces_witness` closes only the most blatant case.
- Rejections such as 13947637b874 ("already done via a stronger oracle… `measure_unlanded_remediations` ALREADY nets out landed PRs") and d93ef79536c4 ("`cmd_pr_owed_act` unconditionally loads settled…") fail on facts **outside the one probed file**.
- Nothing checks the *rationale's* factual claims, only one asserted absence.

**Not needed / inward-facing (30, plus 34 reasons tagged inward or instrument-only)**
- No guard models value now that the value arm is retired. Even when it ran, it scored "net-burn" declarations, not usefulness.
- The 18 merged plans are themselves almost all self-referential gating or measurement work, for example "Ground the submission door against premature experimental-flag graduation" and "Grounded planner gets a bounded rejection-ledger search tool".

**Human-owned cutovers (5 rejected, plus 9 refused by #10)**
- #10 covers only `EXPERIMENTAL_FLAGS` names together with flip intent.

**Literal "placeholder" plans (9, Sep 27 – Oct 1)**
- Each had title, rationale and changes all equal to `"placeholder"` and empty `acceptance_criteria`.
- They passed every door guard and were obsoleted only by the priced curator.
- No guard checks minimum content, even though the schema says `minItems: 1`. The likely cause is the grounded single-use arm, where `complete_on=None` returns tool-loop output; the code comment around `single_use_call` names this risk.

**Forced "no mint" plans (44 `kind-none`)**
- Titles like "No evolution proposal this cycle — honest decline" and "No non-duplicate net-burn lever available".
- The model *wanted to decline*, but `propose_plan`'s JSON contract has no "no plan" outcome. The model therefore fabricated a plan-shaped decline, which the now-retired value arm happened to catch.
- Under gap fuel this failure mode is still possible, and nothing now catches it.

## 4. Structural diagnosis

1. **Spend first, check later.** Only backlog depth is checked before the priced call; all content checks (#5–#15) run after it. Saturation killed 503 plans after they had been paid for (August), until #3 moved that check upstream.

2. **Guards were added one incident at a time.** The door chain in `submit_for_review` is about 840 lines of mostly comments. Each arm was added after a specific rejection: the CLI arms, flag graduation, source re-citation, sibling exemptions (proposal 118), the self-certification patch, and cluster ×3 (#13/#14/#15 overlap: pairwise 0.5, themed-token, cluster at 0.35).
   - Measured yield of the 12 door content arms: 41 refusals in total.
   - Two arms have 0 lifetime hits (#11, #12), two have 0 cluster hits (#14, #15), and two cannot be measured because they return silently with no ledger row (#7 and #8 for non-gap plans).

3. **Most validity checks are lexical, and none is semantic.** Every duplicate check is a bag-of-words comparison. The only semantic check is the priced curator (#21), which runs *after* the human has been notified. It is still the only arm that demonstrably caught semantic duplicates and placeholders.

4. **Grounding checks a premise the model chose itself.** #6 confirms one absence that the model picked; it cannot confirm that the change is needed or not already present elsewhere. 125 probed plans reached a human and 16 merged (12.8%), barely different from the unprobed baseline.

5. **The planner barely reads the tree.** It averages 2 reads out of a budget of 8, and #24 records reads (`grounded_reads`) without checking them against the plan. The `unread_affected_paths` re-prompt covers only `files_affected`, not the subsystems the rationale makes claims about.

6. **Rejection learning has no consequence.** 190 classified rejections feed only prompts and an optional search tool. No hard guard says "this plan's subject has been rejected ≥ N times".
   - The rejection cooldown lasts 7 days and is lexical.
   - The fixed rejection reasons themselves complain about repeat mints: "minted ~20 times" for the `pre_mint_generation_gate_enabled` flip, and a "Sixth restatement" curator note.

7. **Validity is checked after approval.** `check_plan_scope` runs in `implement_plan`, after Thomas has already spent an approval.

8. **The guards compete with each other.** The gates added to stop mints now also stop all generation (empty fuel, cap of 5). The 78 value refusals and 44 "honest declines" show the model being pushed to produce plans it did not believe in.

## 5. The cost of the guard thicket

| Area | LOC |
|---|---|
| `evolution_submission.py` | 1,452 |
| `plan_grounding.py` | 248 |
| `generation_gate.py` | 115 |
| `reality_inventory.py` | 481 |
| `tree_retrieval.py` | 971 |
| `memory.py` gating and sweep symbols (`is_plan_restatement`, `find_*`, `sweep_*`, `is_source_task_recited`) | 591 |
| `consciousness.detect_restatement` / `_is_compound_item` | 68 |
| `flag_lifecycle.flag_graduation_grounding_verdict` | 44 |
| `planner` scope | 120 |
| `implementation` scope and replan | 280 |
| `evolution.py` grounding, curate and learn helpers | 651 |
| `audit_checks` door-refusal and DOA classifiers | 139 |
| **Production total** | **≈ 5,160** |

- **Tests:** about 17,450 LOC across about 29 test files (`test_evolution_submission*`, `test_plan_grounding`, `test_generation_gate`, `test_generator_reality_grounding`, `test_evolution_fuel*`, `test_curate*`, `test_memory_plan_sweeps`, `test_task_gates`, …).
- **Task gating, not counted above:** `task_gates.py` adds another 2,270 LOC.
- **Interaction rules:** sibling exemptions in 5 places, `self_initiated` / `exempt_saturation` bypasses, and the rule that "#5 demotes #11 when a `cli:` declaration cleared".
- **Ledger fragmentation:** there are 4 refusal ledgers. Refusals go to `obsolete_reason` text, `gate_activations.jsonl` (only #5, #6, #10 and #18 write rows), `events.jsonl`, or logs only (#3, #4, #7, #8). The `audit_checks` regex table reconstructs families from free text.

**Verdict:** the accumulation is itself a problem. About 5k LOC of guards yields about 6% content refusals with zero measurable effect on what actually gets rejected (11.7% merge rate since September). Each guard is narrow and lexical and fires after the spend. The plan-gating code is also the main subject of the plans Maestro produces, so the guards breed more guard plans.

**Levers this inventory points to:**
- Collapse the door into one pre-spend admission check plus one post-draft semantic check, in place of about 12 lexical arms.
- Let `propose_plan` return an explicit "decline" outcome instead of a plan-shaped decline.
- Check the plan's claims against the tree with symbol and call-site search across the rationale's cited subsystems, instead of one probe the model chose.
- Turn repeated-rejection lineage into a hard refusal.
- Move `check_plan_scope` and minimum-content checks before notification.
- Delete the zero-hit arms (#11, #12, #14, #15) and the dead theme arm of `may_mint_plan`.

## Caveats

- No cold archive of `evolution_plans.jsonl` exists in `/home/maestro/maestro/data`, so the counts cover only the hot ledger (Aug 16 – Oct 10).
- `events.jsonl` and `gate_activations.jsonl` are partial and recent.
- Several guards (#3, #4, #7, #8) write no rows, so their hit counts are unknown, not zero.