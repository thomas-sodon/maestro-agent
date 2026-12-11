# PR-remediation: verification of the finder's replace and retire candidates

Everything below came from reading code, data and config only. Data is in `/home/maestro/maestro/data`, code in `/home/maestro/maestro.dev`, and the plan is `/home/maestro/.claude/plans/create-a-plan-to-gentle-willow.md`. Every LOC figure is from `wc -l` or from symbol-boundary counts.

**Overall verdict:** the finder's direction is right, but the evidence is weaker than it reads and three parts of the design must change:
1. Do not add a write node to the workflow engine.
2. The push-actuator and Tend-cooldown cuts are mechanical clean-ups, not workflow replacements.
3. The salvage veto and thread-resolution rules must stay mechanical.

## Corrections to the finder's baseline

| Claim | Finding | Evidence |
|---|---|---|
| 20 modules, about 25.5k LOC | **Confirmed**: exactly 25,511 | `wc -l` |
| 34 laps over 21 PRs; 33 partial, 2 success… | **Wrong count**: `task_history` shows **32 partial / 2 success**; the rest confirmed (08-22 → 10-10, push 33/34, median goal 21.6k chars) | `task_history.jsonl` |
| **$9.79 median per lap, $371.91 over 30 laps** | **Overstated.** That figure sums `usage.jsonl` iteration totals, which include other callers in the same iteration (`respond_to_messages`, `update_self_model`, `introspect`, `propose_plan`). Counting only cost samples inside each lap's time window gives **$388.33 over 33 laps, median $8.69, max $39.08**. | `cost_samples.jsonl` |
| "The prompt is the main cost driver" | **Not supported.** `execute_step` is **$362 (93%)**, `planner` $13.3, `distill_findings` $13.0. Cost comes from tool-using execution turns, not prompt length. Of the median 21.6k-char goal: the preamble is about 4.7k, the problem section about 8.3k, and the plan and PR description the rest. The $6 clamp target is therefore speculative. | same |
| Push delivered on 33/34 laps | **True but weak.** `push_delivered=True` means the backstop `agent._vcs.push(pr_branch)` in `loop/task_delivery.py::apply_push_delivery_reconciliation` did not raise. A no-op push also counts as delivered. Do not use it as a graduation metric; use a remote-head advance via `verify_push_advanced_remote_head`. | code read |
| `[fetch-missing]` / `[fork-missing]` never fired | **Confirmed, and it is structural, not just empirical.** See the gate section below. | code read, config |
| 14 "Handoff — PR #N" messages | **Confirmed.** Thomas's actual words (09-16 22:02): *"Why are you giving me the status for my MRs? I want to know what you are trying to accomplish."* "Unsolicited" is Maestro's own label (09-17), not Thomas's. | `messages.jsonl` |
| 9 refutation messages | **Wrong: 0.** No "Withdrawing my stand-down" message, `refuted_release` row or `standdown-refuted` audit row exists. `prune_refuted_standdowns` has never released a latch in production. | `messages.jsonl`, `audit_history.jsonl` |
| 7 stand-down latches, all released | **Confirmed.** The file has 16 rows: 7 latches plus 9 releases, including one #3971 release with no matching latch row. | `stand_down_verdicts.jsonl` |
| `tend_cooldown_skip`: 1 row, diverged | **Misread.** This is a divergence trace, not the cooldown's fire count. How often the cooldown actually held is not recorded in any ledger. | `gate_activations.jsonl` |
| `escalation_handoffs.json`, `pr_ledger.json`, `remediation_tracker.json` are empty | **A snapshot artifact, not evidence of disuse.** The settlement reconciler clears them on settlement, and no PR has been open since 10-10. | data dir |
| Sensors: 834 / 834 / 592 readings; FORCED-QUIET-RATIO crossed 592/592 | **Confirmed.** | `sensor_readings.jsonl` |
| 43.6% of journal entries and 263 of 895 plans are self-referential | **Direction confirmed, figures depend on keywords.** A narrower regex gives 36.5% of 13,634 journal entries; a broader one gives 419 of 895 plans. Remediation-related merges come to about 14–15 of 35. | `journal.jsonl`, `evolution_plans.jsonl` |
| `mechanical_outcome_authority` 33/33 agree | **Confirmed.** | `gate_activations.jsonl` |

**Why the fetch and fork gates can never fire:**
- `loop/remediation_stamps.py` calls `agent._record_remediation_fetch_truth()` mechanically before it calls `gate_remediation_verdict`, for every lap with a parsed `Remediate PR #N:` goal.
- That method runs `git fetch origin` with `check=True` and writes the marker; `fetch_truth_markers.jsonl` has 33 rows. So the fetch-missing downgrade cannot be reached.
- `obligation_fork_floor_enabled = false` in both `maestro.toml` and the production overlay, so the fork arm is dead and no `obligation_fork_markers.jsonl` exists.
- The facts the finder wants R1 to gather are **already collected mechanically**. Only the preamble prose that tells the LLM to run git itself, and the gate that polices it, are redundant.

## Confirmed candidates (with corrected numbers)

| Candidate | Verdict | Corrected LOC and evidence | Conditions |
|---|---|---|---|
| `prompts/remediation.py` preamble (393) plus the formatters and `_compose_pr_remediation_prompt` in `loop/pr_remediation.py`: `_format_bug_comments_problem` 237, `_compose_pr_remediation_prompt` 151, `_format_quality_gates_problem` 39, `_format_reply_completion_problem` 56, `_delivery_note` 58, … | REPLACE with the R1 fact block plus R2 lenses | About 1.0–1.2k LOC. The preamble asks the LLM to run git that the loop already ran. | Keep `size_pin_cure_hint`, or move it into the R2 CI lens. |
| `gate_remediation_verdict` + `record_obligation_fork_truth` + fork and fetch-truth backends (`remediation_tracker` 4372–5148 and the `state_store` tables) + `_record_remediation_obligation_fork` | RETIRE outright, no workflow needed | About 800 LOC. The gate is unreachable by construction and the fork arm is off everywhere. | Keep `_record_remediation_fetch_truth` (fetch plus `is_ancestor`) as an R1 fact, or fold it into `pr_facts`. Update the "Fetch-before-word gate" line in CLAUDE.md. |
| `classify_directive_response` → `measure_refusal_by_correctness` → `format_refusal_profile` | **Reclassify to RETIRE.** It is not a verdict guard that R4 replaces; it is a sensor feeding `audit_checks`. | About 150 LOC; no production caller outside that sensor chain. | — |
| `outcome_grounding._scrub_resolution_keywords`, `bind_ci_failing_verdict_to_red_read`, `bind_costume_discharge_to_partial`; `record_binds.apply_ci_red_read_bind`, `apply_remediation_narration_framing`, `apply_mergeable_flip_actuator`; `outcome_authority.bind_delivery_claim_to_push_truth` | REPLACE (no free-text verdict means nothing to scrub) | About 650 LOC. `frame_discharge_bind_enabled` and `mergeable_merge_request_enabled` are off in production, so those arms are already dead. | **Keep** `apply_mechanical_outcome_authority` / `decide_outcome` and `coerce_verdict_to_settled_on_merge`. `apply_frame_discharge_cap` covers every self-directed task, so it belongs to the general task review, not this one. |
| `_record_remediation_outcome` (344, verdict-narration parts) and the `remediation_stamps` fetch floor | REPLACE | About 400 LOC | Its push arms are not part of this; see rejected item B. |
| Stood-down, costume-signature / branch-resolved and repetition dequeue gates; the `RemediationTracker` no-op ladder (class is 382 LOC); `_same_base_partial_streak`; `_is_stalled_remediation_lineage` | REPLACE with an R0 budget per `(pr, head_sha)` | About 1.0k LOC. These compensate for an LLM lap that makes no progress. | R0 must be pure over `classify_pr_owed_act` and `is_pr_settled`. |
| `_escalate_stuck_pr`, `_mechanical_standdown_verdict` / `_dispose_mechanical_standdown`, `_preempt_yielded_slot_with_owned_prune`, owned-act drought | REPLACE with the R0 lap budget routing to H | About 560 LOC (`loop/pr_remediation.py` symbols 120+122+114+60, plus `agent.py` delegators) | **H and R0's close offer must call `assess_pr_salvage`**, which the AST guard in `tests/test_structural_guards.py` pins as the sole veto. With `owed_act_binding_enabled=true` in production, a code-owed PR inside the reconcile budget may **not** be offered for closing. |
| `escalation_bridge` message zoo: reality refutation, claimed escalation, retirement, unwinnable race, refutation withdrawn / capped | REPLACE with H: one `deliver_handoff` per `(pr, head)` | About 1.0k of 2,120 LOC. 14 handoffs; **0** refutation messages ever. | Keep `deliver_handoff`, the stand-down store, `prune_resolved_standdowns` and `prune_expired_standdowns`. |
| `standdown_validity.py` (243) + `prune_refuted_standdowns` (170) | RETIRE | About 413 LOC. The release actuator never fired. | Remove the `standdown_validity` structural guard and its CLAUDE.md line in the same PR. |
| `orphaned_cure` rule (`check_orphaned_cure` 120 plus store) + `Memory.sweep_orphaned_cures` + `deliver_retirement_disposition` (161) | RETIRE | About 600 LOC. 254 findings, the last on 09-25. `refutation_accountability` force-restored the finding after 34–50 refuted cycles. **The sweep fired once (PR #3528, 08-23) and was wrong**: the plan was reinstated on 08-24 and the PR later merged. | Update the "Salvage oracle" line in CLAUDE.md, which names the orphaned-cure sweep. |
| `remediation_tracker` sensor families and the three sensor tags | RETIRE, with exceptions | By symbol count about **1.9k** (finder said 2.9k; the rest is provenance-ledger plumbing, about 300 more). FORCED-QUIET-RATIO crossed 100% of the time. | **Not contemplate-only:** see the exceptions listed below the table. |

**Exceptions to the sensor retirement:**
- **Retire only together with H:** `measure_unlanded_remediations` and `measure_no_progress_laps` feed `escalation_bridge.detect_unlanded_cure_handoff` (the source of the 14 handoffs), the enqueue path at `loop/pr_remediation.py`, `task_gates`, `memory` and `audit_checks_calibration`.
- **Keep unless Thomas confirms he does not use them** (these back CLI read surfaces):
  - `format_pr_lap_summary`: `pr-lap-ledger`
  - `format_owned_acts_report`: `owned-acts`
  - `format_handoff_relapse`: the CLI
  - `measure_confirmed_landing_rate`: the CLI, `stats` and `narration_cues`

## Rejected or modified candidates

**A. A `gated_write` node kind in `workflow.py`: REJECT as an engine change.**
- Plan line 127 makes the engine read-only by construction. A write node turns every engine change into a safety change.
- The safer shape: `remediate_pr` is a plain mechanical driver.
  - R0, R1 and R5 are mechanical code.
  - R2 and R4 call `fan_out`, read-only.
  - **R3 is the existing `run()` / `execute_step` session.** That caller is already `REPO_MUTATING` in `call_policy.py` and already scoped by `tool_gating.make_task_tool_hooks` to the PR branch.
- No new `CALL_POLICIES` caller is needed and the "Human-in-the-loop evolution" invariant is untouched.
- Collapsing planner plus steps into one session is a separate change to `run()`; defer it.

**B. Deleting the push actuators (`loop/pr_remediation.py` 4440–5166) in favour of `session_landing`: KEEP for now.**
- These are mechanical safety actuators (gate-clean, rewind-on-red, oracle-gated), not LLM scaffolding, so a workflow does not replace them.
- `session_landing_enabled` is off in production and has never run there. Their production fire rate is unmeasured.
- The line range also contains `_run_session_landing`, which stays.
- Consolidate only after `session_landing` burns in, and keep `apply_push_delivery_reconciliation`: that backstop is what actually performs the push today.

**C. Tend cooldown signature and backoff (`evolution_tend.py` `_in_conflict_cooldown`, `_in_quality_fix_cooldown`, `_cooldown_window_hours`, …, about 350 LOC): KEEP.**
- It is deterministic anti-thrash over the head, base and CI signature, which is already keyed the way R0 would key it.
- The evidence used to cut it was misread.
- It may fold into the R0 budget later as a mechanical refactor.

**D. Merge-block and observed-ready dequeue gates: MODIFY, do not delete.**
- They evict on host and git facts.
- Re-express them as R0 routes over `classify_pr_owed_act` and `_tend_clearable_blockers`.

**E. R4's priced verifier must not become the basis for resolving threads.**
- `task_delivery.resolve_addressed_review_threads` resolves on mechanical facts: `delivered_ids`, `push_delivered`, and no human reply.
- The verifier may only drop or rewrite a reply before it is delivered. The "loop is the sole resolver" contract stays as it is.

**F. "Stores are empty" and "tend_cooldown_skip diverged" as value evidence: REJECTED** (see the corrections above).

**G. The $6 clamp and "about 40% less spend per lap" target: UNSUPPORTED.**
- 93% of spend is execution turns.
- Set the target after the B3 live baseline instead.

## Missed candidates

1. **`audit_checks_phantom.py` phantom rules: RETIRE.** About 790 LOC:
   - `check_phantom_escalation` 168
   - `check_unconfirmed_own_landing` 228
   - `check_undercredited_landing` 118
   - `check_phantom_partial_prune` 88
   - `measure_phantom_landing_rate` 62
   - two first-seen stores, about 120

   They produced **0 findings in 1,381 audit rows (08-16 → 10-15)**, even with `phantom_escalation_enabled` and the production-on `undercredited_landing_enabled`. `check_reconcile_near_miss` (179 LOC) had 25 findings, all #3971 between 09-19 and 09-23, and R0's code-owed route covers that case. They police narrated landing claims that `decide_outcome` already makes impossible. Test file: `test_audit_checks_phantom.py`, 2,805 LOC. Keep `green_ready_handoff_prs` and `_persist_handoff_stand_down_row` as H inputs, and check that `_git_pr_merged_default` is not a second merge-truth door.
2. **`read_thread_reply_manifest` (104 LOC) and the manifest prose (`_REPLY_DELIVERY_NOTE`, `_delivery_note`): REPLACE** with R3's structured `thread_replies`. Today the LLM writes a JSONL file and the loop parses it tolerantly. Delivery through `CodeHost.reply_to_review_comment` stays mechanical.
3. **`settlement_record_reconciler.py`: SHRINK in the same PRs.** `RemediationTrackerReconciler`, `PRLedgerReconciler`, `EscalationStanddownReconciler` and `SelfModelReconciler` (about 300 of 717 LOC) serve stores this overhaul retires. Keep `SettledVerdictReconciler`, which `pr-owed-act` and the CLI read.
4. **Fork and fetch-truth SQLite tables and backends in `state_store.py`: delete with item 2 of the confirmed list.** They are never written in production (`sqlite_state_enabled=false`, fork flag off).
5. **`pr_remediation_state.Marker` vocabulary (264 LOC): KEEP pending.** The costume markers such as `AWAITING_TEND_PUSH` lose their purpose once there is no narrated verdict, but `classify_pr_remediation_disposition` may serve R0. Too uncertain to cut now.

## Net effect (corrected)

- **Production LOC:** about 8.5–9.5k replaced or retired (finder said about 10.8k plus about 4k). Not counted: the push actuators (B, about 600) and the cooldowns (C, about 350).
- **Tests:** about 25–30k test LOC go with them.

**Invariants that must hold:**
- `is_pr_settled`, `ci_diagnosis`, `red_root`, `pr_facts.verify_push_advanced_remote_head`, `assess_pr_salvage`, the owed-act chokepoint, `decide_outcome`, `coerce_verdict_to_settled_on_merge` and the stand-down ledger all stay mechanical.
- No LLM node becomes the oracle for a git or host fact, for thread resolution, or for a give-up decision.

**CLAUDE.md lines to edit in the same PRs:**
- Fetch-before-word gate
- Record-time outcome binds
- Remediation prompt prepends…
- Stand-down writers (`standdown_validity`)
- Salvage oracle (the orphaned-cure sweep reference)
- Reality-refutation escalation
- Escalation bridge
- Dequeue gate chain

"Human-in-the-loop evolution" stays unchanged under recommendation A.