# Reflection and consciousness subsystem: replace or retire

## Bottom line

The reflection lineage is the largest priced cost in the hot ledger. `introspect`, `update_self_model`, `reflect`, `dream` and `evolution_introspect` together cost **$1,856.60 of $4,656.49 lifetime metered spend (39.9%)**, according to `cost_samples.jsonl` (the leaked test rows in `cost_samples.cold.leak.jsonl` are excluded).

- **What it bought.** Mostly reflection about itself:
  - **8 of the 35 merged plans** were tuning reflection machinery, such as "Gate comfort_completion falsification…" and "Remove the self_referential prediction audit arm".
  - The `predictions.jsonl` ledger scores **176 correct against 1,382 wrong (11.3%)** of 1,558 resolved self-predictions, and leaves 2,039 unscored.
  - `conscious_episodes.jsonl` holds 3,321 episodes (37 MB). **Every one has 0 receipts, 0 cited task ids and 0 cited plan ids.**
- **Current state in production.** `contemplate_every = 0` has been set since 10-10, so the priced core no longer runs. The zero-SDK detection layer still runs: audit rules fired as late as 10-15, and they push findings into `open_questions` that nothing consumes any more.
- **Recommendation:**
  - **Retire** the contemplation, self-model-prose and global-workspace stacks outright.
  - **Replace** the remaining real need ("is Maestro spending well, did merged changes help, what is stuck") with one on-demand **operational-review workflow** built on the planned engine (`maestro/planning/workflow.py`).
  - **Keep** the deterministic readers as that workflow's evidence tools.

## Measured facts (read-only, `/home/maestro/maestro/data`)

**Spend per caller** (lifetime / since 09-15 / last row):

| Caller | Lifetime | Since 09-15 | Calls | Status |
|---|---|---|---|---|
| `introspect` | $942.62 | $196.35 | 6,742 | callable; last call 10-10 |
| `update_self_model` | $363.05 | $84.66 | 2,253 | callable; last call 10-10 |
| `reflect` | $285.73 | — | 2,056 | already retired by proposal 155 step 4 |
| `dream` | $150.94 | — | 1,059 | already retired by proposal 149 step 5 |
| `evolution_introspect` | $114.26 | — | 662 | already retired by proposal 149 step 1 |
| `distill_findings` | $14.38 | — | — | task-execution caller, out of scope |

- **Monthly cost of `introspect` + `update_self_model`:** Aug $611, Sep $631, Oct $64. Introspect alone ran about $15/day at its peak.
- **Still live outside production.** The base `maestro.toml` sets `contemplate_every = 1`, so every non-production environment pays for it on every iteration. Production pauses it only through an overlay comment that says "revert: 5".

**Evidence that outputs changed behaviour:**

- **Self-model churn.** `self_model_archive.jsonl` has **657 item replacements in 6 days** (10-04 to 10-10): identity 222, values 216, capabilities 140, limitations 79. That is about 110 rewrites a day of text that goes into the stable identity slab of *every* call. The current `identity_statements` are all inward-looking. The plan's root-cause #1 already notes they "argue against minting".
- **Directive slot.** `next_task_directive` currently reads "Do NOT mint any plan… Author zero new plans this cycle".
  - Its reader, `generate_task`, has made no priced call since 08-18, because production sets `self_directed_tasks_enabled = false`.
  - The `gate_activations.jsonl` rows tagged `directive_set` total **10 for the whole lifetime**.
- **Audit history.** `audit_history.jsonl` has 1,381 runs. Rules fired:

  | Rule | Fires | Last fired |
  |---|---|---|
  | `prediction_falsified` | 919 | — |
  | `repeated_target_attempt` | 615 | — |
  | `success_claim_vs_rate` | 335 | 10-15, into an unread `open_questions` |
  | `orphaned_cure` | 172 | 09-25 |
  | `unbound_capability_claim` | 156 | — |
  | `reconcile_near_miss` | 25 | — |
  | `evolution_impact_review` | 20 | — |
  | `kept_task_not_promoted` | 5 | — |
  | `owned_act_drought` | 4 | — |

  `open_questions` now holds three stale `[audit] unreviewed_evolution` entries. The INTEGRATE/REFUTE "self-extinguishing" contract is dead while contemplation is paused.
- **Sensors.** `sensor_readings.jsonl` has 2,260 rows (09-26 to 10-10). `FORCED-QUIET-RATIO` **crossed its threshold in 592 of 592 readings**, so it carries no information. `UNLANDED-REMEDIATION` crossed 174/834 and `OWNED-NET-DELTA` 147/834. Their only consumer is the paused Measured Behavioral Data block.
- **Calibration verdict authority:** 414 agree and 119 diverged. In practice it grades a reflection whose predictions are wrong 89% of the time.
- **Forced arms.** `deed_ledger.jsonl` has 7 rows, all `handoff_delivered` from `green_ready_handoff`, which is Tend, not reflection.
  - Of the 476 outbound messages, about 21 mention phantoms, 9 refutation and 13 limitations.
  - `refutation_accountability` has fired 3 times in total.
- **Counterfactual probe.** There are **0** `workspace_counterfactual` cost rows, so it has never run in production. `conscious_workspace_observe_enabled` and `conscious_workspace_broadcast_enabled` are both `false` in the base config.
- **Plan targeting.** By a lexical match on title and files, 264 of 895 plans (29.5%) targeted reflection-family code: 199 obsolete, 54 rejected, 8 merged.

## Component classification

### 1. Contemplation core: `contemplate` / `introspect` / `update_self_model` → RETIRE (its function moves to the operational-review workflow)

- **Code:**
  - `maestro/loop/contemplation.py` (911 LOC)
  - `Consciousness.update_self_model` (632 LOC) and `Consciousness.introspect` (158) in `maestro/consciousness.py` (2,710 LOC)
  - `maestro/prompts/reflection.py` (363)
  - `_phase_contemplate` wiring
- **Tests:** `test_agent_contemplate.py` 2,544, `test_contemplation*.py` 1,287, and much of `test_consciousness.py` (6,139).
- **Spend:** $1,305.67 lifetime, $281 since 09-15.
- **Value:** negative or self-referential (churn, the 11% predictions, 8 self-tuning merges).
- **Invariants touched:** "Priced reflection", "Grounded reflection", "Directive slot", "Identity context in every call", "contemplate() appends…Measured Behavioral Data", and "Self-model archive".
- **Conflicts with the overhaul plan:**
  - Plan row **B5** keeps `introspect` + `update_self_model` in the live e2e suite. Drop it.
  - The note at plan line 694 ("contemplation is paused") becomes "contemplation deleted".
- **Risk: `SelfModel` mixes prose with mechanical state.** It holds `pending_user_requests`, `pending_pr_requests`, `evolution_count`, `enqueued_instruction_ids` and `awakened_at`.
  - Split those out first, into a mechanical `loop_state` record under the `mutate_self_model` lock discipline. Only then delete the prose fields.
  - `PublicIdentityResponse` exposes `identity_statements`, `values`, `capabilities_known` and `limitations_known`. Freeze them as curated static text owned by `PUBLIC_FRAMING`, and update `tests/test_public_surface_fidelity.py`.

### 2. Identity slab in every call → REPLACE with static framing (KEEP the mechanism, shrink the content)

`get_identity_prompt` stays as the seam. The stable slab becomes `OBJECTIVE_PROMPT` plus fixed, operator-authored identity text, with no LLM-written items. This generalises the plan's planner-only exception to all callers and removes the inward framing at its source. It also cuts tokens on every call; the slab is part of the cache-write floor.

### 3. Behavioral sensors and the Measured Behavioral Data block → RETIRE the prompt block; FOLD the measures into evidence tools

- **Code:**
  - The `format_*`/`measure_*`/`classify_*` triples: 46 in `audit_checks.py`, 7 in `audit_checks_calibration.py`, 1 in `audit_checks_phantom.py`.
  - `sensor_readings.jsonl` and the uppercase tags.
  - Tests: `test_audit_checks_sensors.py` 2,234, `test_sensor_readings_evidence.py` 614, `test_contemplation_measured_data.py` 683.
- **Why.** The only consumer is the paused introspect, and one of the three persisted sensors is constant. Several triples (`measure_noop_rate`, the outcome trend, `compute_investigation_rate`, the task-shape regex classifier) are regex classifiers of LLM text, which is exactly the scaffolding the principle targets.
- **Keep as read-only evidence-tool readers:** the measures that read facts (cost, landed counts, `measure_dead_on_arrival_mints`).
- **Invariant touched:** "Behavioral sensors".

### 4. `audit_checks.py` (7,366 LOC) and its siblings: split by kind

**(a) Rules that police LLM self-claims → RETIRE with item 1.**

- **Rules:** 1 `success_claim_vs_rate`, 2 `stability_claim_vs_failure_streak`, 3 `repeated_error_without_limitation`, 4 `repeated_target_attempt`, 5 `stalled_question`, 6 `stale_entry`, 7 `kept_task_not_promoted`, plus `unbound_capability_claim`, 16 `ungrounded_question_closure`, 23 `closed_reference`, `prediction_falsified`, the audit-stall gate (`stall_block_enabled`, already off) and the INTEGRATE/REFUTE feed.
- **Scale.** Roughly 3–4k LOC of `audit_checks.py` (an estimate from section boundaries) plus `test_audit_checks.py` (4,115).
- **Value.** 2,000+ fires, and the only output is `open_questions` text.

**(b) Git-fact comparators over remediation outcomes → KEEP-MECHANICAL for now, and refer them to the PR-remediation review.**

- **Rules:** 11 `orphaned_cure`, 12 `phantom_escalation`, 14 `unconfirmed_own_landing`, 19 `phantom_partial_prune`, 20 `undercredited_landing`, 21 `reconcile_near_miss`.
- **Code:** `audit_checks_phantom.py` (1,641), `audit_checks_settlement.py` (503) and `settlement_record_reconciler.py` (717). These read merge truth through `is_pr_settled` and `origin/main` ancestry.
- **Why keep.** An LLM must not decide these facts.
- **Possible retirement.** They overlap with the record-time binds in `outcome_authority.py`. Retire them only after showing that `outcome_authority` is the sole author. That is a remediation-subsystem decision, not a workflow replacement.

**(c) Directive-producing rules → RETIRE.**

- **Rules:** 17 `construction_dominance`, 18 `owned_act_drought` (4 fires), `banked_owned_act_reperformance`, the investigation-streak, integration-cadence and self-directed-success-rate directives, and the task-mode-balance hint.
- **Why.** Their consumer, the directive slot read by `generate_task`, is dead in production.

**(d) Rule 9 `evolution_impact_review` → REPLACE-BY-WORKFLOW.** It becomes the impact lens below. Its 20 fires all ended as unread `open_questions`.

**(e) The gate-activation trace section** (`record_gate_activation`, `measure_gate_triggers`) → **KEEP-MECHANICAL**. It is telemetry the overhaul plan depends on. Move it out of `audit_checks.py`, which sits at the split-due line according to the plan.

### 5. Forced arms → mostly KEEP-MECHANICAL

The delivery arms of rules 12 and 14 (message plus keyed stand-down, released by `prune_resolved_standdowns`) act on git facts, so keep them with group 4(b). The `reality_refutation_*` escalation and `refutation_accountability` (3 fires; they need contemplation to "refute") → **RETIRE**. Invariant touched: "Reality-refutation escalation".

### 6. `self_calibration.py` and `audit_checks_calibration.py` (predictions and narration conversion) → RETIRE

- **Code:** 1,087 + about 1,500 of 1,835 LOC. Keep the premise-ledger portion behind `measure-premise-accuracy`, which is mechanical.
- **Tests:** `test_self_calibration.py` 1,053, `test_reflection_prediction.py` 2,924, `test_audit_checks_calibration.py` 1,642.
- **Ledger:** `predictions.jsonl` (1.6 MB) becomes operator-managed cold storage.
- **Why.** It is a calibration oracle for an 11%-accurate narrator, and multiple overlapping guards on an LLM verdict (PRIOR VERDICT self-grade, ledger verdict, divergence gate).
- **Also delete:** the `CONSCIOUSNESS_CRITERIA` registry and the `consciousness-report` CLI.

### 7. Global workspace: `conscious_workspace`, `workspace_candidates`, `consciousness_eval`, `counterfactual_probe` → RETIRE

- **Code:** 1,769 + 689 + 570 + 999 = **4,027 prod LOC**, plus about 4.9k test LOC (`test_conscious_workspace` 1,776, `test_workspace_candidates` 986, `test_counterfactual_probe` 863, `test_consciousness_eval` 680, `test_cli_consciousness` 598, `test_workspace_observer_off`).
- **Agent state:** the `_active_conscious_moment` / broadcast-receipt state in `agent.py` (around lines 5412–5520).
- **Value:** 3,321 episodes with zero uptake, and the probe has never run in production.
- **Invariants touched:** the `consciousness-report` and `workspace-counterfactual` CLI descriptions in CLAUDE.md. Add a `RETIRED_CONCEPTS` entry for each.

### 8. Limitation-surfacing bridge and directive bridges → RETIRE

- **Code:** `surface_limitations_as_questions`, `audit_checks.lineage_keys`, `question_eviction.py` (47), `directive_ledger.py` (387, tests 603), `narration_cues.py` (216, tests 300), `loop/obsolete_directive.py` (77), dropped-directive replay, and the `next_task_directive` slot.
- **Why.** These are bridges that move prose between LLM calls, and both ends are dead in production.
- **Invariants touched:** "Directive slot", "Directive bridges", "Limitation surfacing".
- **Keep:** `lever_capture.fire_and_capture` / `verify_obsolete_persisted`, which back the "Owned prune" invariant and are mechanical. Only `select_distinct_obsolete_target` (used by the stale-obsolete directive gate) goes.

### 9. Self-model archive and restatement gate → RETIRE once item 1 is done

With no LLM writer, `detect_restatement`, `_is_compound_item`, the `cap_overflow`/`replaced` archive and `preview_cap_changes` (205 LOC) have nothing to guard. The overhaul plan keeps `detect_restatement` "for self-model items only" (plan line 268). Make that conditional on item 1 not landing. Freeze `self_model_archive.jsonl` as cold storage.

### 10. `health_check.summarize_health` (321) and `diagnostics.DiagnosticSnapshot` (471) → KEEP-MECHANICAL / KEEP-AS-IS

The snapshot is read by the dashboard, `crash.py`, `stats.py`, `gate_check` and the providers. Remove only the `## Health Summary` injection into contemplation and `blind_spots()`'s prompt consumer. The summary becomes a stage-0 evidence input.

### 11. Dream phase → KEEP-AS-IS

It now runs two zero-SDK passes: `refresh_phase_cost_report` and `Memory.archive` (the tiered-memory invariant). It is cheap, deterministic and touches file-persistence invariants. Optionally rename it "housekeeping" and delete the dead `dream_digest` gate rows (34 `skipped`).

### 12. `reflection_retrieval.py` (196; tests 475) → REPLACE (fold into `maestro/planning/evidence_tools.py`)

Its read-only, call-budgeted tools are exactly the lens tools the review workflow needs. Delete `grounded_reflection_enabled` along with its only caller.

### 13. `self_health.py` (455), `reality_inventory.py` (481), `deed_ledger.py`, `caller_spend.py`, `phase_cost_report.py` → KEEP-AS-IS

They are deterministic. `self_health` is proposal 155 fuel detection, and the others are offline read surfaces. They become stage-0 inputs.

## The replacement: `operational_review` workflow (in `maestro/planning/`, built on `workflow.fan_out`)

- **Trigger.**
  - On demand through the CLI `maestro operational-review` or Telegram `/review`.
  - Optionally weekly, with a zero-SDK precheck: run only if the ledger deltas since the last review pass a floor (new merges, more than $X spend, or new open-PR owed acts).
  - It never runs per iteration.
- **Stage 0 (mechanical, $0).** Build one evidence pack from existing owners:
  - `caller_spend` / `phase_cost_report`
  - `reality_inventory`
  - `measure_gate_triggers`
  - `deed_ledger`
  - `pr_owed_act` (via `is_pr_settled` and `ci_diagnosis`, never via the LLM)
  - `version_archive.jsonl` metrics snapshots
  - `summarize_health`
  - `source_budget`
  - the git-fact audit rules in group 4(b), as *facts*

  Each row carries a stable id for citation.
- **Stage 1 (`fan_out`, width 4, one `single_use_call` per lens, flat JSON schema).** Every lens gets the read-only `mcp__evidence__*` + `mcp__tree__*` tools and the `OBJECTIVE_PROMPT` system prompt with no self-model slab. The lenses:
  1. **Spend vs outcome:** which callers burn without deeds or landings.
  2. **Post-merge impact.** This replaces rule 9: for each due `VersionRecord`, did its target metric move?
  3. **Stuck work:** open PRs, owed acts and stale approvals. It narrates `pr_owed_act`'s verdicts and never re-derives them.
  4. **External value / inward drift:** the inward/outward ratio of recent merges and fuel.
- **Lens output schema:** `findings[] {claim, citations[{source, row_id|path:symbol}], recomputable_figure?, proposed: enum{gap_issue_draft, flag_retire_note, none}}`.
- **Stage 2 (adversarial critic plus mechanical verification).** Reuse the `plan_critic` citation verifier. Every citation must resolve to a ledger row or a tree symbol, and every figure must recompute from stage 0. Findings that fail are dropped, not argued over.
- **Stage 3 (synthesis, one call).** It produces a single Telegram/dashboard digest, plus *draft* `gap:*` issue bodies that become fuel only if Thomas applies the label (the `operator_github_logins` trust check is unchanged).
  - It never writes the self-model.
  - It never mints plans or touches any merge, push or close seam.
  - Its only outputs are `messages.jsonl` and a `record_event` row.
- **Budget.** `WorkflowRun(budget_usd=3.0, max_calls=8)`, halting with `THROTTLE` under `budget_throttle_active`. At weekly cadence that is about $12/month, against about $630/month for contemplation at its peak.
- **What it retires:** items 1, 3, 4(a), 4(c), 4(d), 5 (partially), 6, 7, 8, 9 and 12. That is roughly **14–16k prod LOC and 25–30k test LOC**; the 4(a) share is an estimate from section boundaries.

**Sequencing and risk.**

1. Split the mechanical `SelfModel` fields first, then remove the identity slab content, then delete. Each step adds `RETIRED_CONCEPTS` entries and rewrites the CLAUDE.md lines in the same PR.
2. Run the deletions after the plan's W-C gate, since they touch `agent.py`, `consciousness.py` and `audit_checks.py`, which are also hot files for the mint lanes.
3. Fail-loud allowlist baselines in `test_no_silenced_exceptions.py` (`_ENTRY_HANDLER_BASELINE`, `_DEBUG_SWALLOW_BASELINE`) will shrink. This is expected.
4. No truth or safety owner is altered:
   - `is_pr_settled`, `ci_diagnosis`, `tool_gating`, the content-hash approval, `taint`, `file_lock` / `atomic_write`, the gate lease and cost metering are untouched.
   - The workflow only *reads* through them.

## Candidate table

| Component | Classification | Prod LOC | Test LOC | Lifetime spend | Value evidence | Invariants touched | Risk |
|---|---|---|---|---|---|---|---|
| contemplate / introspect / `update_self_model` + prompts | RETIRE (→ review workflow) | ~2,060 | ~6–8k | $1,305.67 | 657 rewrites in 6 days; 8/35 merges self-tuning | Priced reflection, Grounded reflection, Identity, Self-model archive | Med (SelfModel mechanical-field split, public page) |
| Identity slab content | REPLACE (static framing) | small | 97+ | per-call tokens | all 10 statements inward | Identity context in every call | Low–Med |
| Sensors + Measured Behavioral Data | RETIRE block; fold fact measures | ~2k (est.) | ~3.5k | in introspect | FORCED-QUIET 592/592 crossed; sole consumer paused | Behavioral sensors | Low |
| Audit rules policing self-claims (1–7, 16, 23, unbound, prediction_falsified, stall) | RETIRE | ~3–4k (est.) | ~4k | $0 | 2k+ fires into unread `open_questions` | Audit rules (21) | Low |
| Git-fact audit rules 11/12/14/19/20/21 + settlement | KEEP-MECHANICAL (refer to remediation review) | ~2,860 | ~5k | $0 | 21 phantom messages; merge-truth reads | Merge-truth, Forced arms, Settlement ledger | Retiring = High |
| Directive-producing rules 17/18/banked + directive/limitation bridges | RETIRE | ~1.5k | ~1.5k | $0 | 10 `directive_set` lifetime; consumer dead since 08-18 | Directive slot/bridges, Limitation surfacing | Low |
| Rule 9 impact review | REPLACE-BY-WORKFLOW (impact lens) | ~220 | — | $0 | 20 fires, none acted on | Audit rules | Low |
| Reality-refutation / refutation accountability | RETIRE | small | — | $0 | 3 fires lifetime | Reality-refutation escalation | Low |
| `self_calibration` + predictions ledger | RETIRE (keep premise ledger) | ~2,600 | ~5.6k | in introspect | 11.3% correct; 2,039 unscored | Priced reflection | Low |
| Global workspace + eval + counterfactual | RETIRE | 4,027 | ~4.9k | $0 (never run) | 3,321 episodes, 0 receipts or citations | consciousness-report / workspace-counterfactual CLI | Low |
| Restatement gate + self-model archive | RETIRE after item 1 | ~350 | ~0.5k | $0 | guards a deleted writer | Restatement gate (self-model half), Self-model archive | Low |
| `reflection_retrieval` | REPLACE (fold into evidence_tools) | 196 | 475 | — | read-only bounded tools | Grounded reflection | Low |
| `DiagnosticSnapshot`, `summarize_health` | KEEP-MECHANICAL / AS-IS | 792 | ~2k | $0 | dashboard, crash, stats | Health and blind spots (prompt half removed) | Low |
| Dream phase (cost report + archive) | KEEP-AS-IS | ~30 | 226 | $0 now ($150.94 retired) | archive invariant | Tiered-memory archive, Dream phase | None |
| Gate-activation trace | KEEP-MECHANICAL (move out of `audit_checks.py`) | ~320 | — | $0 | plan's activation evidence | — | Low |
| `self_health`, `reality_inventory`, `deed_ledger`, `caller_spend`, `phase_cost_report` | KEEP-AS-IS (stage-0 inputs) | ~1,600 | ~1.5k | $0 | fuel detectors; offline CLIs | Gap issues | None |
| **New `operational_review` workflow** | ADD | ~300 + reuse | new | ~$3 per run | replaces all of the RETIRE rows above | adds a scoped Identity exception | Med (citation verifier quality) |