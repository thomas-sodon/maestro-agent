## Non-planning machinery replaced by dynamic workflows

**Scope.** This section covers only candidates that a finder proposed and an adversarial verifier confirmed. Where the verifier corrected a number, the corrected figure is used. LOC figures come from `wc -l` or from symbol-boundary counts, and approximate figures are marked "~". Spend comes from `cost_samples.jsonl`, counting only rows with cost above $0. The cross-subsystem totals in section 6 are de-duplicated and accurate to about ±15%.

### 1. The principle

- **Replace with a workflow** when the code is LLM-judgment scaffolding with a live need behind it. That means accreted sensors, bridges, prose loops, regex classifiers over LLM text, retry or ladder logic that compensates for one unreliable call, or several overlapping guards on one LLM verdict.
  - The workflow inverts the shape. The deterministic owners compute the facts first. Read-only lenses diagnose. At most one action-gated stage acts. Mechanical code verifies the result and stamps the outcome.
  - The model never emits a status word, so nothing has to police one.
- **Retire without a workflow** when the scaffolding has no live consumer. Examples: the producer is off in production, the guard is unreachable by construction, or a sensor crossed its threshold on 100% of readings. A workflow that rebuilds a dead loop is still a dead loop.
- **Never replace a truth or safety owner.** These stay mechanical: `is_pr_settled`, `ci_diagnosis`, `red_root`, `pr_facts.verify_push_advanced_remote_head`, `assess_pr_salvage`, `classify_pr_owed_act`, `outcome_authority.decide_outcome`, `coerce_verdict_to_settled_on_merge`, `tool_gating` / `make_task_tool_hooks`, the plan content-hash approval, `taint`, `file_lock` / `atomic_write`, the gate lease, `gate_observation` / `gate_environment`, `_convergence_terminal` / `classify_attempt` / `_attribute_review`, and cost metering.
  - An LLM node may only **add findings** carrying mechanically verified citations.
  - It never stamps a git, host, CI or landing fact. It never resolves a review thread. It never decides to give up on a PR. It never opens a `gap:*` issue.
- **Mutation rule.** The engine stays read-only by construction. The `gated_write` node kind is rejected.
  - A workflow that must edit code runs its single mutating stage in an **existing** gated session: `run()` / `execute_step` for remediation, and Session C or the `auto_fix` caller for implementation. Both are installed with `make_task_tool_hooks`, scoped to the branch.
  - The workflow driver calls that session between engine runs. So "Human-in-the-loop evolution" keeps its meaning, and no new mutating caller is created.
- **Engine location (recommended plan edit, made in lane W-A a3 so nothing moves later).**
  - Build the engine at **`maestro/workflows/engine.py`**, with the shared citation verifier in `maestro/workflows/citations.py`.
  - Keep the planning workflows in `maestro/planning/`, and put the non-planning workflows in `maestro/workflows/<name>.py`.
  - This also fixes the existing inconsistency between plan line 76 (`maestro/workflow.py`) and line 49 (`maestro/planning/workflow.py`).
  - Plan line 127 becomes: *"Engine nodes are read-only. Implementation and remediation workflows run their one mutating stage in the existing session installed with `make_task_tool_hooks`."*

### 2. Disposition tables

#### 2a. PR remediation

Disposition codes in all tables: **R** = replace by workflow, **X** = retire with no workflow.

| Component | Disp. | Replaced by | LOC prod / tests | Spend effect | Invariant notes |
|---|---|---|---|---|---|
| `prompts/remediation.py` preamble, problem formatters, `_compose_pr_remediation_prompt` | R | `remediate_pr` R1 fact block + R2 lenses | ~1.1k / ~1.5k | none claimed: `execute_step` is 93% of the $388 spent over 33 laps (median $8.69) | rewrite "Remediation prompt prepends…"; move `size_pin_cure_hint` into the CI lens |
| `gate_remediation_verdict`, fork and fetch-truth ledgers, their `state_store` tables | X | — | ~800 / ~2.5k | $0 | unreachable: the fetch runs before the gate, and the fork flag is off everywhere. Keep `_record_remediation_fetch_truth` as an R1 fact, moved into `pr_facts`. Delete "Fetch-before-word gate" |
| Narrative binds: `outcome_grounding` regex binds, `record_binds` claim/framing/mergeable, `bind_delivery_claim_to_push_truth`, `_record_remediation_outcome` narration, stamps fetch floor, `classify_directive_response` chain | R | R3 schema has no outcome field; R4 verifies | ~1.2k / ~4k | — | "Record-time outcome binds" keeps `decide_outcome` and `coerce_verdict_to_settled_on_merge`. `apply_frame_discharge_cap` stays because it serves every task |
| Stood-down, costume-signature/branch-resolved and repetition dequeue gates; `RemediationTracker` no-op ladder; `_same_base_partial_streak`; `_is_stalled_remediation_lineage` | R | R0 run budget per `(pr, head_sha)` | ~1.0k / ~3.5k | — | rewrite the dequeue chain line. Merge-block and observed-ready gates are **modified** into R0 routes, not deleted |
| `_escalate_stuck_pr`, mechanical stand-down, drought, `_preempt_yielded_slot_with_owned_prune` | R | R0 lap budget → H | ~560 / ~3k | — | H and every close offer call `assess_pr_salvage` (the AST-pinned sole veto) |
| `escalation_bridge` message zoo | R | H: one `deliver_handoff` per `(pr, head)` | ~1.0k / ~2.5k | — | 14 handoffs. Thomas, 09-16: "Why are you giving me the status for my MRs?" |
| `standdown_validity.py` + `prune_refuted_standdowns` | X | — | ~413 / ~0.9k | $0 | never released a latch in production; delete its structural guard |
| `orphaned_cure` rule, `sweep_orphaned_cures`, `deliver_retirement_disposition` | X | covered by the R0 budget + salvage veto | ~600 / ~2.6k | $0 | its one sweep (#3528) was wrong; edit the "Salvage oracle" line |
| Phantom rules (`check_phantom_escalation`, `unconfirmed_own_landing`, `undercredited_landing`, `phantom_partial_prune`, `measure_phantom_landing_rate`) + `check_reconcile_near_miss` | X | — | ~970 / ~2.8k | $0 | 0 findings in 1,381 audit rows; the near-miss check's 25 findings were all PR #3971. Keep `green_ready_handoff_prs` and `_persist_handoff_stand_down_row`; confirm `_git_pr_merged_default` is not a second merge door |
| `remediation_tracker` sensor families | X | — | ~2.2k / ~9k (finder's test figure) | $0 | FORCED-QUIET crossed 592/592. Retire `measure_unlanded_remediations` / `measure_no_progress_laps` only together with H. Keep the `pr-lap-ledger` / `owned-acts` / confirmed-landing formatters unless Thomas drops them |
| `read_thread_reply_manifest` + manifest prose | R | R3 `thread_replies[]` | ~160 / — | — | delivery stays mechanical, and the loop stays the sole thread resolver |
| `settlement_record_reconciler` (only the reconcilers for retired stores) | shrink | — | ~300 / — | — | keep `SettledVerdictReconciler` |

**Kept and not touched here:**
- Tend core.
- The push actuators: they are mechanical, so they are consolidated only after `session_landing` burns in.
- Tend cooldowns: deterministic anti-thrash.
- The `pr_remediation_state.Marker` vocabulary, pending.

#### 2b. Task execution

| Component | Disp. | Replaced by | LOC prod / tests | Spend effect | Invariant notes |
|---|---|---|---|---|---|
| Self-directed generation: `loop/task_generation.py`, `task_gates.py`, `sort_queue_oldest_bugs_first`, premise half of `audit_checks_calibration`, `list-gates` | X | the mint workflow over gap fuel (successor already planned) | ~4.3k / ≥6k (~10k est.) | $0 since 08-18 (flag off since proposal 116) | delete Task-gate registry, Oldest-bug-first, Optional generation context. Re-home `_extract_file_paths` and `gate_order` first. `measure-premise-accuracy` moves into `plan-validity` |
| `next_task_directive` slot, `directive_ledger.py`, `obsolete_directive.py`, bridges, ~13 writers (inert while the slot is occupied) | X | — | ~0.6k / ~1.0k | $0 | delete the Directive slot and Directive bridges lines. §5-push keeps the `OWNED_PUSH_AVAILABLE` marker and drops its directive half. Task branch isolation drops "auto-directs promotion". Rewrite the WIP-primacy and Owned prune lines |
| `_assess_criteria_outcome`, `CRITERIA_ASSESSMENT_PROMPT`, `acceptance_criteria` in the generation schema | X (same lane as row 1) | — | ~150 / ~1.1k | $0.47 lifetime | rewrite "Criteria-anchored outcome"; `prompts/acceptance.py` stays |
| `self_review`, `_review_terminal`, `auto_fix` / `_run_auto_fix_query` / `_auto_fix_diagnosis`, `self_review_own_session_enabled`, `self_review_max_rounds` | R | `implement_review` | ~0.85k / ~2.2k | lineage spent $497 since 09-15 ($27.6 per merge); tripwire $30 | rewrite "Quality-gate + self-review". Keep `_attribute_review`, `_converge_rounds`, `_convergence_terminal` and `classify_attempt` |
| Thomas's questions running through full `run()` with Bash | R | `answer` (owned by messaging) | +~200 new | ~$3.5 per question; 12 lifetime | fixes the double handling (`respond_to_messages` replies **and** `run()` runs); Bidirectional messaging line |

**Kept:**
- `wip_primacy` (live callers). Only its `task_gates` arm goes.
- `planner.replan`: a dormant recovery path. It never fired because 0 of 318 steps failed.
- `lever_capture`, the executor, checkpointing, `check_merge_clean`, and `decompose`.

#### 2c. Reflection and consciousness (including the measurement-surface overlap)

| Component | Disp. | Replaced by | LOC prod / tests | Spend effect | Invariant notes |
|---|---|---|---|---|---|
| `loop/contemplation.py`, `Consciousness.introspect` / `update_self_model`, `prompts/reflection.py` | X | `operational_review`, on demand | ~2.5k / ~7k | $1,305.67 lifetime. **$0 going forward in production** (paused 10-10); avoids ~$630/month at peak if unpaused; base config still runs it every iteration | delete "Priced reflection", "Grounded reflection" and the measured-data bullet. **Needs Thomas's decision D-W1**, because the plan keeps B5 |
| `SelfModel` prose + identity-slab content | R | static operator text + `OBJECTIVE_PROMPT` | small / ~0.3k | per-call tokens | "Identity context in every call": `open_questions` and `limitations_known` currently ride every live call. Split the mechanical fields into `loop_state` first. Freeze the public page to `PUBLIC_FRAMING` |
| Measured Behavioral Data block, sensor formatters, `sensor_readings`, `owned_backlog_ledger` | X (fact measures become evidence-tool readers) | — | ~1.8k unique / ~3.8k | inside row 1 | delete "Behavioral sensors" |
| Self-claim audit rules (`success_claim_vs_rate`, stability, `unbound_capability_claim`, `stale_entry`, `stalled_question`, ungrounded closure, `repeated_target_attempt`, `prediction_falsified`), directive rules, reality-refutation + `refutation_accountability` | X | — | ~2.5k / ~4k | $0 | `success_claim_vs_rate` fired on 315 of 315 cycles since the pause. Update the "Audit rules" count; delete "Reality-refutation escalation". Keep the planning measures |
| Rule 9 `evolution_impact_review` | R | `operational_review` impact lens | ~220 / — | $0 | 26 findings, none acted on |
| `self_calibration`, the rest of `audit_checks_calibration`, `fork_authorship` | X | — | ~2.9k / ~5.9k | inside row 1 | 11.3% correct; remove 4 production canary flags |
| Global workspace (`conscious_workspace`, `workspace_candidates`, `consciousness_eval`, `counterfactual_probe`), `read_conscious_moment`, coinage sensor | X | — | ~4.3k / ~5.5k | $0 (never wired) | CLI bullet; in-process MCP server count; `docs/conscious-access.md`. Cut the `self_health` → `propose_plan` coupling first |
| Limitation bridge, `question_eviction`, restatement gate (self-model half), self-model archive | X (after row 1) | — | ~0.6k / ~1k | $0 | delete "Limitation surfacing", "Self-model archive" and the self-model half of "Restatement gate"; plan line 268 becomes conditional |
| `reflection_retrieval.py` | merged into `evidence_tools` | — | 196 / 383 | — | production overlay PR (`grounded_reflection_enabled=true`) |

**Kept:**
- `health_check` and `DiagnosticSnapshot`: only the prompt arm goes.
- Dream housekeeping.
- The gate-activation trace, moved out of `audit_checks.py`.
- `self_health`, `reality_inventory`, `deed_ledger`, `caller_spend` and the `lexicon` parser.
- `narration_cues`: it is owned by remediation and goes only with the 2a narrative binds.

#### 2d. Review, publication and comms

| Component | Disp. | Replaced by | LOC prod / tests | Spend effect | Invariant notes |
|---|---|---|---|---|---|
| `maestro_review` single-call `review()` + fuzzy/keyword dedupe | R | `review_pr` (CI) | −383 / +~400; tests −~1.0k | unmetered (subscription OAuth) | packaging boundary; CI pins (`TestCIWorkflowPermissions` and the reply-coverage tests) kept; slim `_handle_disagreements` kept |
| `artifact_review`, `publication.py`, `Publisher`, approval surfaces, `create_public_repo` | X | — | ~2.5k / ~5.3k | −~$8/month | 54 skip, 0 publish, 0 proposals ever. Delete the Feature-surfaces lines; shrink `_LOOP_PHASES` / `PHASE_META`; add to `RETIRED_CONCEPTS`; strike B7 |
| `distill_findings` | mechanical digest, not a workflow | — | ~40 / 107 | −~$6/month | ~10 `key_findings` readers. The `record_binds` markers must still land in `key_findings` |

**Kept:** `respond_to_messages` (its waste was already fixed on 10-03), Telegram, `plan_decision`, `messaging`, `issues.py`, `secret_scan` and `_is_abandonment_reply`.

`rejection_classifier` is not counted here: it is already planned in lane c2.

#### 2e. Measurement surface (only items not already covered above)

| Component | Disposition | Note |
|---|---|---|
| ~15 bespoke `measure-*` CLIs | **Not a workflow.** An optional, later mechanical lane folds them into a metric registry seeded from `scripts/wtf.py` | $0, deterministic. `measure-plan-mill` moves into `plan-validity`. Migrate its 27 citations in `self-evolution.md` first |
| `investigate` as a loop feature with event triggers | rejected | `operational_review` covers on-demand review |
| `tool-surface-audit`, `measure-gate-contention`, `move_leak_cost_samples` | keep | lease falsifier, plan verification, metering fence |
| `state_store` | out of scope | delete only the SQLite twins of ledgers retired here |

### 3. New in-loop workflows

All of these run on `maestro/workflows/engine.py` through `single_use_call`. **Guards added:**
- an AST guard that nothing under `maestro/workflows/` or `maestro/planning/` imports `sdk.query`, `executor` or `tool_gating`;
- a test that every engine-node caller resolves a read-only `ToolSurface`;
- `validate_action_gate_coverage` and `tests/test_capability_gating.py` extended to cover the new callers.

**W1 `remediate_pr`** (`maestro/workflows/remediate_pr.py`). The driver is mechanical.

| Stage | What it does |
|---|---|
| **R0 Admit** ($0) | `is_pr_settled`, then `classify_pr_owed_act`. `wait-ci` → existing hold; `handoff-ready` → H; `external-blocked` → no-op; `code-owed` → R1. At most 2 runs per `(pr, head_sha)`; `pr_remediation_lap_budget` → H, where the close offer goes through `assess_pr_salvage`. |
| **R1 Facts** ($0) | Builds `RemediationFacts` from: preflight sync, `observe_pr_staleness`, merge-tree conflicts, the fork read, `ci_diagnosis`, `red_root` (OWN or INHERITED), and AI threads through `mark_untrusted`. |
| **R2 Diagnose** (engine, width 2, ≤2 calls) | Conditional conflict, CI-root and thread lenses. Caller `remediate_diagnose`, `READ_ONLY` tree+evidence surface. |
| **R3 Fix** (gated) | The **existing** `run()` / `planner` + `execute_step` session, already `REPO_MUTATING` and hooked by `make_task_tool_hooks` to the PR branch. Schema `{edits_made, thread_replies[], no_change_reason}`, with no outcome word. |
| **R4 Verify** ($0 + ≤1 call) | ruff and mypy via `red_root`, a non-empty diff, a clean merge-tree. The optional verifier (caller `remediate_verify`, `READ_ONLY`) may only drop or rewrite a reply. |
| **R5 Land** ($0) | The existing push actuators, `verify_push_advanced_remote_head`, reply delivery, mechanical thread resolution, and `decide_outcome`. |
| **H Handoff** ($0) | One latch per head, auto-released on a new head. |

Halts are recorded as `partial [halt:<kind>]`. The budget clamp is set from the B3w baseline, not from the $6 estimate.

**W2 `implement_review`** (`maestro/workflows/implement_review.py`).

| Stage | What it does |
|---|---|
| **I0** | Scope re-check. |
| **I1** | The existing Session C `implement_plan`. |
| **I2** ($0) | `run_quality_gates`, the uncalled-symbol gate and the frame-cap check, **before** review. Environment reds go to INHERITED/blocked and never reach an LLM. |
| **I3** (engine, width 3) | Lenses L-criteria, L-wiring, L-invariant and L-ci-review. One caller, `impl_review_lens`, `READ_ONLY`, with lens identity carried in `run_label`. Inputs are the plan, the diff and the I2 output, never the author transcript. Citations are verified mechanically. L-ci-review uses a copied rubric with a parity test against `maestro_review/prompt.py`. |
| **I4** | Only verified blocking findings go to the **existing `auto_fix` caller id**, in a fresh session (this absorbs T6). It is `REPO_MUTATING` with `make_task_tool_hooks(plan)`. Loop back to I2 until no blocking findings remain; termination stays with `_convergence_terminal` / `classify_attempt`. |
| **I5** | Green gate, then `create_pr`. |

Clamp: $15, 10 calls, width 3.

**W3 `operational_review`** (`maestro/workflows/operational_review.py`). Triggered only on demand, by `maestro operational-review` or by Telegram `/review` (under the existing `chat_id` authorisation). There is no loop trigger.

| Stage | What it does |
|---|---|
| **Stage 0** ($0) | Builds an evidence pack from `caller_spend`, `reality_inventory`, `measure_gate_triggers`, `deed_ledger`, `pr_owed_act` verdicts (taken verbatim), `version_archive` and `summarize_health`. |
| **Stage 1** (4 lenses) | spend vs outcome, post-merge impact, stuck work, inward drift. |
| **Stage 2** | Critic: every cited figure must recompute from Stage 0, or the finding is dropped. |
| **Stage 3** | Synthesis into `messages.jsonl`, plus one `record_event`. |

Callers are `ops_review_lens` and `ops_review_synth`, `READ_ONLY`, with an `OBJECTIVE_PROMPT` system prompt and **no self-model slab**. That exception is pinned in `test_identity_prompt_slabs.py`. The workflow never writes the self-model or calls `open_gap_issue`; any gap drafts are message text only. Clamp: $3, 8 calls, with a `THROTTLE` halt.

**W4 `answer`** (`maestro/workflows/answer.py`, wired at `_drain_messages`).
- Routing is deterministic. A doubtful route goes to `run()`, which keeps today's behaviour.
- Callers are `answer_lens` and `answer_compose`, both `READ_ONLY`.
- Tool output is re-fenced with the `"workflow_node"` taint source.
- The node may enqueue an act item.
- Clamp: $1.5, 4 calls.

**W5 `review_pr`** (CI; `maestro_review/workflow.py`, a vendored engine of about 120 LOC with a cross-package parity test).

| Stage | What it does |
|---|---|
| **S0** | Shards the diff instead of truncating it. Today `_truncate_diff` drops the largest files, and ~18% of PRs exceed the 80k-character cut. |
| **S1** | 4 lenses. |
| **S2** | Mechanical citation verification. |
| **S3** | A refuter per finding. Each refuted finding is listed as "dropped: <title> — refuted by <quote>". |
| **S4** | Dedupe via `duplicate_of`. |

A typed halt posts the verified findings so far and goes red; it never goes silently green. The job gets an explicit `timeout-minutes`.

### 4. Sequencing

**New proposals** (numbered after 168; 159–168 unchanged):

| # | Proposal | Covers |
|---|---|---|
| 169 | Non-planning workflows (umbrella, docs only) | §1–§3, the retired-guard coverage registry, edits to the plan (engine path, line 127, strike B5/B7/B8 and the line-185 callers, line 268 conditional, line 694) |
| 170 | Dead-path retirements | 2b rows 1–3; 2d `artifact_review`/publication; 2c global workspace + coinage; the 2a unreachable or zero-fire guards (fork/fetch gate, `standdown_validity`, `orphaned_cure`, phantom rules) |
| 171 | `operational_review` + reflection retirement | `SelfModel` split, public freeze, static slab, W3, the 2c deletions |
| 172 | `remediate_pr` | W1 and the 2a replacements |
| 173 | `implement_review` | W2, plus T6 |
| 174 | `review_pr` (CI) | W5 |
| 175 | `answer` | W4 |
| 176 | `distill_findings` mechanical digest | 2d |

**Waves.** All of them start after G5 (W-D), once the engine has been proven on planning.

| Wave | Lanes (parallel chains; stacked where files overlap) | Owned files (abridged) | Gate and kill criteria |
|---|---|---|---|
| **W-H** (retirements, runs alongside plan W-F on disjoint files) | **h0** public-page freeze (`public_schemas.py`, `PUBLIC_FRAMING`) — lands first<br>**h1** generation cluster → **h1b** directive slot + writers (stacked: shares `pr_remediation.py`, `remediation_tracker.py`)<br>**h2** `artifact_review`/publication<br>**h3** global workspace + coinage (after h1, which owns the `task_generation` coupling)<br>**h4** the 2a zero-fire guards (stacked after h1b) | h1: `task_generation.py`, `task_gates.py`, `task_queue.py`. h2: `publication.py`, `artifact_review.py`, dashboard/Telegram routes, `public.js`. h3: `conscious_workspace.py` and siblings, `tools.py`, `self_health.py`. h4: `remediation_tracker.py`, `escalation_bridge.py`, `audit_checks_phantom.py`, `state_store.py` | **G-H:** full gates and 100% coverage; live suite no worse; every retired guard has a registry row (§6). Operator overlay PR removes the dead production flags. Kill: any truth-owner test edited other than by deletion of a caller → stop |
| **W-I** (canaries, flag off then shadow) | **i0** register `remediate_diagnose`, `remediate_verify`, `impl_review_lens`, `ops_review_*`, `answer_*` in `call_policy.py` (one lane, stacked first)<br>**i1** W2 `implement_review` (`evolution_quality.py`, `loop/implementation.py`)<br>**i2** W1 `remediate_pr` (`loop/pr_remediation.py`, `pr_facts.py`, new module)<br>**i3** `SelfModel` split → static slab → W3 (`consciousness.py`, `contemplation.py`)<br>**i4** W5 (`maestro_review/`, `code-review.yml`)<br>**i5** W4 (`messaging.py`, `_drain_messages`) | as listed | **G-I:** offline replay (i1 over the 35 merged + 11 failed plans: would the lenses have flagged what CI review later threaded?) and the new live rows below at k=5. Operator: Thomas decides D-W1 (retire contemplation; the default is retire) |
| **W-J** (graduate, then delete legacy) | One deletion lane per 2a/2b/2c/2d replaced row, disjoint by module | the modules being deleted | **G-J:** a 14-day burn-in with no kill criterion tripped; each deletion lane carries its CLAUDE.md edit and its `RETIRED_CONCEPTS` rows |

**Live e2e rows.** These are added to the plan's suite. B2 and B9 stay; B7 and B8 are struck; B6 follows c2.

- **B3w `remediate_pr`:**
  - (a) head already landed: R0 settles with 0 priced calls;
  - (b) HEAD ahead of origin: R5 push confirmed by a remote-head advance;
  - (c) OWN-red fixture: lens → fix → green, or a rewind;
  - (d) INHERITED red: hold, with no push;
  - (e) a foreign-remote push is refused;
  - (f) over the lap budget: exactly one H per head, with salvage consulted;
  - (g) an AI thread gets a reply, and no LLM node resolves it.
- **B4w `implement_review`:**
  - fixture with an unwired symbol, a ruff error and a seeded unmet criterion;
  - I2 catches ruff, L-wiring cites the symbol, I4 fixes it, L-criteria reports MET with a citation;
  - no push;
  - `tool-surface-audit` shows the lens sessions used read-only tools only.
- **B5w `operational_review`:** seeded ledgers; every figure recomputes; 0 self-model writes; 0 `open_gap_issue` calls.
- **B2q `answer`:** a question gets no branch and no Bash, and the reply is threaded. An act request still reaches `run()`.
- **C1 `review_pr`:** a bug seeded in the largest file is found, and a seeded false positive is listed as dropped.

**Kill criteria** (14-day windows; reverting the flag is the rollback until the W-J deletion merges):

| Workflow | Kill if |
|---|---|
| `remediate_pr` | laps per merged PR above 1.6; any OWN-red push; a "delivered" push without a remote-head advance; more than 1 handoff per `(pr, head)`; $/lap above $8.69 median over 10 laps |
| `implement_review` | $/merge above $30; AI-finding laps per merge not below baseline (17/35) after 15 merges |
| `review_pr` | more than 5% of runs halted by timeout or subscription limits; any posted finding without a verified citation |
| `answer` | any act request answered without being enqueued |
| `operational_review` | Thomas finds it not useful after 4 runs → delete it (cost is bounded) |

### 5. CLAUDE.md invariants that change

| Change | Lines |
|---|---|
| **Delete** | Fetch-before-word gate; Directive slot; Directive bridges; Task-gate registry; Oldest-bug-first sort; Optional generation context; Behavioral sensors; Priced reflection; Grounded reflection; Limitation surfacing; Reality-refutation escalation; Self-model archive; `contemplate()` measured-data bullet; Artifact review; Publication approval |
| **Rewrite** | Remediation prompt prepends… (fact block); Dequeue gate chain (R0 routes); Stand-down writers (one latch per head; drop `standdown_validity`); Salvage oracle (drop the orphaned-cure sweep); §5-push (marker kept, directive half dropped); Escalation bridge (H); Record-time outcome binds (only `decide_outcome` + coerce); Quality-gate + self-review; Criteria-anchored outcome; Identity context in every call (static slab, smaller volatile set); Restatement gate (self-model half gone); Task queue; Task branch isolation; WIP-primacy; Audit rules (count); Health and blind spots (prompt half gone); MCP servers (in-process count); CLI bullet (drop `consciousness-report`, `workspace-counterfactual`, `list-gates`; add `operational-review`); Public surface (`_LOOP_PHASES`, static identity) |
| **Extend** | Human-in-the-loop evolution: engine nodes are read-only, and the mutating stage runs only in a session installed with `make_task_tool_hooks`; Main-phase SDK session-attached (AST guard covers `maestro/workflows/`); Packaging boundary (vendored engine parity); Bidirectional messaging (answer route); Retired concepts (new entries); Fail loud (baselines shrink) |

### 6. Risks and expected net

**Risks**

1. **Big-bang change.**
   - Every replacement ships flag-off, then in shadow, then enforced, then deleted, each as a separate PR of under ~400 LOC.
   - Retirements (W-H) are pure deletions of paths that measure as dead in production.
   - No subsystem's legacy path is deleted before its own G-J burn-in.
   - Remediation has a thin replay corpus (34 laps, 21 PRs), so calendar burn-in is mandatory. The 20/21 merge rate must not regress.
2. **Losing incident fixes encoded in guards.**
   - Proposal 169 adds `RETIRED_GUARDS` to `tests/structural_guards.py`. Each entry records the guard, its originating incident (proposal number or PR), and the node id of the **covering** test or live row.
   - A new `tests/test_retired_guard_coverage.py` fails if a retired guard's symbol is gone while its covering test is missing. A deletion lane cannot merge without its rows.
   - Example mappings:

     | Retired guard | Covered by |
     |---|---|
     | costume-signature gate | R0 per-head budget unit test |
     | #3971 near-miss | R0 code-owed fixture |
     | #3528 wrong sweep | salvage-veto test |
     | fetch-missing | R3 schema-has-no-outcome test + B3w(a) |
     | unsolicited handoffs | H once-per-head test |
     | LGTM self-review | B4w |
3. **Write-surface creep into the engine.** Pinned by the AST guard and the read-only-surface test in §3.
4. **The `SelfModel` split touches the priority queues.** `pending_user_requests` and `pending_pr_requests` move under `mutate_self_model` lock discipline, with read-side normalisation, before any prose field is deleted.
5. **Cost risks.**
   - Lens false positives could churn I4 rounds. Mitigations: verified citations, a blocking-severity floor, and the $30 tripwire.
   - `review_pr` adds unmetered subscription load: 8–12 calls per PR.
6. **Contention with the hot files in plan W-F.** W-H owns files disjoint from W-F, and stacks wherever both touch `pr_remediation.py` or `remediation_tracker.py`.

**Expected net** (de-duplicated, about ±15%)

| | Production LOC | Test LOC |
|---|---|---|
| Retired: 2a remediation | ~9k | |
| Retired: 2b task execution | ~5.9k | |
| Retired: 2c reflection | ~14k | |
| Retired: 2d comms | ~2.5k | |
| **Retired, total** | **~29–33k** (about 20% of production) | **~60–70k** |
| Added: W1–W5 drivers, prompts, vendored engine | ~2.1k | ~6k |

**Spend**

- **Direct monthly saving in production is small, about $15–30.** It comes from `artifact_review`, `distill_findings` and question tasks. Contemplation is already paused, so its retirement saves $0 going forward. It avoids about $630/month if anyone unpauses it, and it stops non-production environments paying every iteration.
- **Implementation lineage.** The target holds at or below $27.6 per merge while cutting the 17 of 35 CI-review laps. Remediation spend targets are set from the B3w baseline: 93% of that spend is execution turns, so no saving is claimed up front.
- **New spend:** about $3 per `operational_review` run, on demand only.
- **The main value is not dollars:**
  - ~30 CLAUDE.md invariant lines deleted or simplified;
  - the end of self-referential mint fuel (by lexical counts, remediation and reflection machinery were the target of 29–47% of minted plans and 36–44% of journal entries);
  - no deterministic truth owner is weakened.