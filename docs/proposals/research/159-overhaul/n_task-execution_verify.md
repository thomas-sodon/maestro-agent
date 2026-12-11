# Task-execution subsystem: adversarial verification of the finder report

I made no edits, ran no tests, made no LLM calls and did not run maestro. Spend comes from `cost_samples.jsonl` (rows with cost above $0); everything else comes from `task_history.jsonl`, `gate_activations.jsonl`, `evolution_plans.jsonl`, `version_archive.jsonl`, `messages.jsonl`, `usage.jsonl` and the four `logs/maestro.log*` files (09-18 to 10-15).

**Overall:** the two workflow candidates (C and D) hold up, but with smaller payoffs than the report claims. The retirement of the self-directed generation cluster (A) holds up. Several supporting claims are wrong:
- The directive does not reach the identity prompt.
- `wip_primacy` has live callers outside the generation chain.
- `_attribute_review` and `prompts/acceptance.py` are not scaffolding.
- `_assess_criteria_outcome` belongs to `run()` tasks, not to evolution implementation.

## 1. Corrected facts

| Finder claim | Verified | Correction |
|---|---|---|
| `self_directed_tasks_enabled = false` in prod; `generate_task` $6.45 / 19 calls, last 08-18 | Yes | `maestro.production.toml:48`; gate at `loop/lifecycle.py:671`. |
| `cost_risk` blocked 306 times, last 08-21; other gates last fired 08-16/18 | Yes | — |
| Task mix "30 remediation / 15 questions / 12 self-directed" | **Partly wrong** | It is **34** remediation laps across 21 PRs, 15 non-remediation external tasks, and 12 self-directed tasks. Of the 15 external tasks, **12 are questions and 3 are actions** ("Post a PR for a fix", "Retry the implementation that failed today", "Timeout is just a temporary issue…"). |
| A question costs about $5–10 | **Too high** | Measured `usage.jsonl` `task_cost_usd` for the 4 attributed questions (10-05/06): $3.42, $4.76, $2.83, $2.90, a mean of about **$3.5**. Lifetime question spend is about $40. |
| `self_review` green in 48 of 52 runs, 47 in round 1 | Yes | But logs from 09-18 to 10-15 show **2 of 19 rounds committed fixes**, so roughly 11% of rounds found something. |
| Laps per merged PR 0.86 (30/35) | **Wrong** | 34/35 = **0.97**. Only **17 of the 34** lap goals carry AI-review finding markers; the rest are conflict or CI laps that no review lens can prevent. |
| ≈$35.6 per merge "since 09-15" | **Mixed windows** | Lifetime: $1,245 / 35 = **$35.6**. Since 09-15: $497 / **18** merges = **$27.6**. |
| 11 failed plans: 7 environment + 1 frame + 2 self-review | 10 of 11 | The 11th (08-16) was a real test red. **All 11 failures are dated 09-11 or earlier**; none since the `gate_observation` / `gate_environment` canaries went live. Environment reds are already routed away from the LLM deterministically, so the workflow's I2 gets **no new** credit for "7 of 11". |
| `planner.replan`: 0 calls ever | Yes | `max_replans = 1` is **enabled**. It never fired because **0 of 318 steps failed**. It is a dormant recovery path, not a dead one. |
| `auto_fix` inherits the implementer context | Yes | `converge_to_green(plan, session=impl_session)` at `loop/implementation.py:581`. The largest row was 8.07M tokens (09-02). |
| `next_task_directive` reaches every identity-carrying call | **False** | `get_identity_prompt` (stable and volatile slabs) does not read it. `_PROMPT_FIELDS` / `_model_dict_for_prompt` feed only the `update_self_model` prompt (`consciousness.py:2138`). Besides the generator templates (`prompts/defaults.py:73,141`), the only other reader is `workspace_candidates.py:368` (a workspace candidate in contemplation). **It does not reach the planned mint author.** |
| The directive slot is cleared only by `generate_task` | **False** | `consciousness.py:555` clears it when its sole cited PR settles (settlement reconciler). `loop/obsolete_directive.py:74` clears it too, and runs live from `loop/self_audit.py:103`. The live value cites plan `02595f9c588b`, created 10-10, so the slot has been stuck about 5 days, not since August. |
| `wip_primacy`'s only caller is the dormant chain | **False** | Live callers include:<ul><li>`loop/implementation.py:1139`: it defers evolution-PR implementation;</li><li>`agent.py:4958`: it exempts the remediation cap;</li><li>`loop/self_health.py:344`;</li><li>`loop/self_audit.py:829,877,1157`;</li><li>`loop/owed_act_binding.py`;</li><li>`workspace_candidates.py`.</li></ul>`wip_primacy_enabled = true`. |
| `_attribute_review` is LLM scaffolding | **False** | It is the deterministic base-versus-own red attribution, used by `_converge_rounds` (line 1622) and the AST-guarded `_convergence_terminal` (line 1901). |
| Retire `prompts/acceptance.py` (99 LOC) | **False** | It is the shared criteria renderer for implement, the PR body and remediation (`evolution.py:94`, `pr_remediation.py:51`). `CRITERIA_ASSESSMENT_PROMPT` lives in `prompts/defaults.py:255`. |
| The test-churn figure includes `lever_capture` (778 test LOC) | **Wrong** | `lever_capture.py` (446) is live: `memory.py`, `self_audit.fire_and_capture` and `state_store` all use it, and there is a prod `lever_attempts.jsonl`. Only `fire_directive_named_obsolete` and `select_distinct_obsolete_target` retire. |

## 2. Confirmed candidates

### A. Self-directed generation cluster: RETIRE (no workflow). Confirmed, with corrections.

**Safety:** it holds no git, host or safety truth. Retiring it removes an ungated LLM goal channel and adds nothing to any oracle.

**Value:** $0 spend since 08-18, the queue has been `[]` since 08-25, and `premise_observations.jsonl` and `dropped_directives.jsonl` are absent.

**Production LOC (wc -l):**

| Module | LOC |
|---|---|
| `loop/task_generation.py` | 1,403 |
| `task_gates.py` | 2,270 |
| `directive_ledger.py` | 387 |
| `loop/obsolete_directive.py` | 77 |
| Premise half of `audit_checks_calibration.py` (`PremiseObservation` at line 67 through `measure_premise_accuracy` at 236, plus the CLI) | about 200 |
| **Total** | **about 4.3k**, plus writers spread across about 15 modules |

**Live symbols to re-home first:**
- `task_generation._extract_file_paths`, used by `agent._check_issue_preconditions` and `_missing_file_references`.
- `task_gates.gate_order`, used by `reality_inventory.py:283`.
- `task_gates.drop_failed_branch_head`, imported at `agent.py:310`. Its path is dead (the queue is empty), so it retires with the queue head.
- `agent._build_premise_report` runs only for `source == "self_directed"` (`agent.py:5143`), so it is dead and retires.

**Test LOC verified:**
- `test_task_gates.py`: 4,713
- `test_directive_ledger.py`: 603
- directive doc and bridge tests (`test_directive_slot_doc`, `test_apply_merge_clean_promotion_directive`, `test_audit_checks_directive_history`, `test_self_audit_split_due_directive`): 398

The claimed "6,161 generate_task/vet" lines are spread across shared files (`test_agent.py`, `test_consciousness.py` and others) and I could not isolate them. Treat about 6k as the verified floor and about 10k as an estimate.

**The directive slot specifically: CONFIRMED retire, on different grounds.** In production, every "fill an empty slot" writer is a silent no-op while the slot is occupied, so these bridges are already inert:
- `remediation_tracker.py:1966`
- `pr_remediation.py:4485,4729`
- `plan_holds.py:137,379`
- `implementation.py:693,1170`
- `task_delivery.py:287`
- `task_record.py:216` (merge-clean promotion)
- `self_audit.py:828,876,1165`
- `self_health.py:372`
- `evolution_submission.py:1355`

These CLAUDE.md invariants must be rewritten, not just deleted:
- **§5-push delivery-truth:** "OWNED_PUSH_AVAILABLE + fire-or-close into an empty slot". Keep the marker; drop the directive half.
- **Task branch isolation:** "check_merge_clean … auto-directs clean-branch promotion".
- **Directive slot**, **Directive bridges** and **Task-gate registry**.

**Plan conflict:** the overhaul plan still lists `generate_task` as live baseline row B8 (plan line 560) and as a caller to migrate (line 185, together with `assess_criteria_outcome`). Both must be struck.

### C. Implementation verify loop: REPLACE-BY-WORKFLOW. Confirmed as a canary only, with a narrower scope.

**Safety:** it is acceptable provided all of the following hold:
1. Lens nodes get new `CALL_POLICIES` entries with a read-only `ToolSurface`, so `validate_action_gate_coverage` and `tests/test_capability_gating.py` cover them.
2. The I4 fix session is installed with `make_task_tool_hooks(plan)`.
3. **`_attribute_review`, `_convergence_terminal`, `classify_attempt` and `_converge_rounds` stay.**
4. Removing `_review_terminal` shrinks the gate-acceptance allowlist (`tests/structural_guards.py:1743`), which is the safe direction.

L-ci-review cannot import `maestro_review` because of the packaging boundary (`tests/test_packaging_boundary.py`); it needs a copied rubric (`maestro_review/prompt.py`, 62 LOC) plus a parity test.

**Retires:**

| Item | Location | LOC |
|---|---|---|
| `self_review` | `evolution_quality.py:2008–2433` | 426 |
| `_is_lgtm` / `_LGTM_PATTERN` | | |
| `_VERIFY_ONLY_REVIEW_ROUND_BUDGET` | | |
| `_review_terminal` | 1915–2007 | 93 |
| `auto_fix` / `_run_auto_fix_query` / `_auto_fix_diagnosis` | 1064–1381 | 318 |
| `self_review_own_session_enabled` and `self_review_max_rounds` | | |
| **Total** | | **about 0.85k production LOC** (the finder said 1.1k) |

Test LOC: `test_evolution_quality_review.py` (1,597) and `test_agent_self_review.py` (597), with parts of `test_evolution_quality_observation.py` (1,814) reused.

**Not retired by C:** `_attribute_review`, `prompts/acceptance.py`, and `_assess_criteria_outcome`, which retires with A. It is called only from `loop/task_outcome.py:161` for `run()` tasks that carry criteria.

**Value:** the evidence is real but modest. The lineage spent $497 since 09-15 ($27.6 per merge), and 17 of 34 laps carried AI findings, which is the ceiling on what L-ci-review can prevent.

**Corrected tripwire:** a 14-day $/merge above **$30** (not $40, since the current figure is $27.6).

**Gating:** a replay over the 35 merged and 11 failed plans must come before the flag flips.

**Plan amendment:** line 127, "Not used for implementation or remediation", becomes "read-only nodes only; mutation stays in the single gated session."

### D. Thomas question tasks: REPLACE-BY-WORKFLOW (`answer`). Confirmed with low value; best owned by messaging.

**What I missed at first:** `agent.py:3016–3040` enqueues **every** Thomas `instruction` message into `pending_user_requests` **and** `respond_to_messages` also replies to it. So each question is handled twice today: once by the reply ($132 lifetime, 421 calls) and once by a full `run()` pipeline costing about $3.5 with Bash access.

**Proposed design:**
- Route deterministically at the enqueue point in `_drain_messages`. On a doubtful route, send the item to `run()`, which keeps today's behaviour.
- The read-only answer node may enqueue an act item.
- Re-fence tool output with the plan's `"workflow_node"` taint source.

**Value:** about $3.5 per question, 12 lifetime questions, 9 since 09-14. That saves about $40 lifetime; the real gain is grounded answers and no question running with Bash.

**Ownership:** fold this into the messaging subsystem's workflow, not task-execution.

### Smaller confirmed retirements

These are not workflow replacements, so they sit outside the strict scope of the request.
- **`sort_queue_oldest_bugs_first`** (`task_queue.py:316`): its only caller is `task_generation.py:503`. Retire with A.
- **`_replan_for_scope`** (`loop/implementation.py:1443–1560`, about 118 LOC; 5 calls, $1.99): already folded into S4 in the overhaul plan (plan lines 215 and 433), so this is a duplicate of the plan, not a new finding.
- **`check_plan_scope*` to `plan_validity` V6:** already in the plan (line 211); a duplicate.

## 3. Rejected or downgraded candidates

- **B. `wip_primacy` "re-home and delete the GATE_CHAIN arm":** rejected as stated. It is a live deterministic gate on implementation and on the remediation cap. Keep the module; delete only the `task_gates` arm with A. The plan's S0 already consumes `_wip_owns_slot` (plan line 104).
- **`planner.replan` / `_splice_replan`: downgraded to KEEP / out of scope.** The path is enabled; its trigger (a failed step) never occurred in 318 steps, so there is no evidence it is useless. It is failure-recovery code, not judgment scaffolding, and no workflow replaces it. Re-measure it later.
- **Retiring `prompts/acceptance.py`:** rejected, because it is a live shared renderer.
- **Retiring `_attribute_review` inside C:** rejected, because it is a deterministic gate-truth input to the AST-guarded terminal.
- **Deleting `lever_capture` tests:** rejected, because the module is live.
- **"The stale directive reaches the mint author":** rejected (see the table in section 1). The slot fix is still worth doing, but not for that reason.

## 4. Missed candidates and notes

1. **Duplicate handling of Thomas instructions** (reply plus `run()`): see D. This is the real defect behind D.
2. **Silent no-op bridges:** at least 13 directive writers are inert in production whenever the slot is occupied, and at least two of them back CLAUDE.md invariants (§5-push fire-or-close, merge-clean promotion). This is fail-quiet behaviour, which strengthens retiring the slot.
3. **`execute_step` spend ($703 lifetime, $241 since 09-15) is mostly remediation laps** (34 of 61 tasks). That belongs to the PR-servicing subsystem; its delivery and merge truth must stay deterministic.
4. **Keep-as-is items confirmed:**
   - `_detect_tool_loop`: 0 log hits in the window.
   - Checkpointing: 656 test LOC (540 + 116).
   - Bash compression.
   - STREAM_STALL layering.
   - `check_merge_clean`.
   - `decompose`: $22.01, 62 calls.

## Guardrails confirmed unaffected

None of the confirmed candidates replaces or weakens these:
- `is_pr_settled`, `ci_diagnosis`, `tool_gating` / `make_task_tool_hooks`;
- `gate_observation` / `gate_environment` / the gate lease;
- `outcome_authority`, `classify_attempt` / `_convergence_terminal` / `_attribute_review`;
- taint fences and file locks.

Two conditions apply: C's lens callers must be registered with read-only surfaces, and its fix session must be action-gated.

Paths cited: `/home/maestro/maestro.dev/maestro/consciousness.py`, `/home/maestro/maestro.dev/maestro/loop/implementation.py`, `/home/maestro/maestro.dev/maestro/evolution_quality.py`, `/home/maestro/maestro.dev/maestro/agent.py`, `/home/maestro/maestro.dev/maestro/task_gates.py`, `/home/maestro/maestro.dev/maestro/loop/task_generation.py`, `/home/maestro/maestro.dev/tests/structural_guards.py`, `/home/maestro/.claude/plans/create-a-plan-to-gentle-willow.md`.