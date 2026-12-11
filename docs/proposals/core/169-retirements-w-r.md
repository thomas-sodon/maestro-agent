# 169: Retirements (W-R) — Delete Reflection, Consciousness, Self-Directed Generation, Publication and the Phantom Rules

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | shipped |
| **Affects** | `maestro/loop/contemplation.py`, `maestro/prompts/reflection.py`, `maestro/self_calibration.py`, `maestro/reflection_retrieval.py`, `maestro/conscious_workspace.py`, `maestro/counterfactual_probe.py`, `maestro/loop/task_generation.py`, `maestro/task_gates.py`, `maestro/publication.py`, `maestro/artifact_review.py`, `maestro/audit_checks.py`, `maestro/loop/iteration.py`, `maestro/dashboard/static/public.js`, `tests/structural_guards.py`, tests |
| **Depends on** | 159, 160, 170 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Decisions: Retirements); research `n_reflection-consciousness_find.md`, `n_task-execution_find.md`, `n_review-publication-comms_find.md`, `d_subtract-and-refuel.md` |

## Description

> Status updated to shipped on 2026-11-20 by /update-proposals — see [README.md](../README.md#shipped) for the landing record.

W-R deletes paths measured dead or with no live consumer: reflection and
consciousness (about 14k LOC, $1,306 lifetime, paused since 10-10, 11%
calibration accuracy), self-directed generation (off since 08-18), publication
(0 publishes) and the phantom audit rules (0 findings in 1,381 audit rows). The
lanes run as one serial chain because they share hot files. Reflection is never
left without a replacement: `operational_review` (proposal 170) lands in the
same chain. Each lane adds its `RETIRED_CONCEPTS` and `RETIRED_GUARDS` rows.

*Decisions 2026-11-19 (Thomas, after a per-lane scope of today's tree):* the
chain is r0 → r1 → r2b → r2a → r2 → r6 → r3 → r3b → r4 → r5.
- **Consciousness before reflection.** `consciousness-report` imports
  `self_calibration`'s registry at module scope, and the workspace candidates
  read the reflection bets r2 deletes, so the consumers go first (r2b). The one
  edge running the other way is small: `contemplate` passes a broadcast
  `workspace_moment` into `introspect`, so r2b strips that parameter from both
  before deleting the workspace, and r2 later deletes both files whole.
- **r2 splits.** A small r2a (step 8) moves reflection's live consumers off it
  with no deletion; r2 is then a near-pure deletion.
- **`check_reconcile_near_miss` stays.** `audit_history.jsonl` holds 25
  near-miss findings (last 2026-09-23), so it is not measured dead; r5 retires
  only the five rules with 0 findings.
- **Deploy smoke keeps a real model call.** `contemplate` is today the only SDK
  round trip `maestro loop --smoke` makes, so r2a adds a tool-free probe call
  that only smoke mode makes.

## Relevant Findings

- `maestro/loop/contemplation.py` (`contemplate`) and `maestro/consciousness.py` (`update_self_model`) — priced reflection with no measured consumer.
- `maestro/loop/task_generation.py` (`generate_task`) and `maestro/task_gates.py` (`GATE_CHAIN`) — dormant since 08-18.
- `maestro/publication.py` (`Publisher.tick`) — 0 publishes.
- `maestro/audit_checks_phantom.py` (`check_phantom_escalation`) — 0 findings.
- `maestro/loop/iteration.py` (`_LOOP_PHASES`) and `maestro/dashboard/static/public.js` (`PHASE_META`) — phase vocabularies that shrink.

## Implementation Plan

1. [x] **Freeze the public page (r0).** Public framing frozen to `PUBLIC_FRAMING`, decoupling the page from self-model prose before r1/r2 delete it.
   - *Files:* `maestro/dashboard/public_schemas.py`, `maestro/dashboard/static/public.js`, `tests/test_public_framing_frozen.py` (new).
   - *Depends on:* none.
   - *Acceptance:* (unit) the public payload reads no `SelfModel` prose field.
   - *Deletes:* the self-model fields on the public payload.
   - *LOC:* ~100.
2. [x] **Reflection (r2).** Delete `loop/contemplation.py`, `introspect`, `update_self_model` (including `learn_from_rejection`'s call), `prompts/reflection.py`, the measured-data block, sensors, self-claim audit rules, reality-refutation, `self_calibration`, `fork_authorship`, the limitation bridge, `question_eviction`, the self-model archive and restatement half, and `reflection_retrieval`. Reflection's live consumers have already moved off it in r2a (step 8).
   - *Files:* the modules above, `maestro/call_policy.py`, `maestro/reality_inventory.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `maestro/providers/capability_gate.py`, `tests/test_reflection_retired.py` (new), `tests/structural_guards.py`, and the tests and `docs/self-evolution.md` subsections that pin the retired flags.
   - *Depends on:* 169.3, 169.8.
   - *Acceptance:* (unit) the retired names are `RETIRED_CONCEPTS` rows; (live) L-B9 still passes after the deletion (r2a gates the behaviour itself).
   - *Note (2026-11-19):* the `respond_to_messages`, `distill_findings`, rejection-learning and deploy-smoke re-homes move to r2a (step 8), so this lane only deletes.
   - *Deletes:* the `[loop] grounded_reflection_enabled`, `[audit] calibration_verdict_authority_enabled` and `[loop] self_model_external_anchor_enabled` flags, plus the `[audit]` `self_calibration_enabled`, `evidence_bound_claims_enabled`, `refutation_accountability_enabled`, `reality_refutation_enabled` and `reality_refutation_display_enabled` canaries (config fields, `PROD_ONLY_CANARIES` entries, TOML lines); ~12k production / ~22k test LOC.
   - *LOC:* ~ −12k net.
3. [x] **Consciousness (r2b).** Cut the `self_health` → `propose_plan` coupling first, then delete `conscious_workspace`, `workspace_candidates`, `consciousness_eval`, `counterfactual_probe`, `read_conscious_moment`, the coinage sensor, the `consciousness-report` and `workspace-counterfactual` CLIs and `docs/conscious-access.md`.
   - *Files:* the modules above, `maestro/cli.py`, `maestro/loop/self_health.py`, `maestro/self_calibration.py` (its `CONSCIOUSNESS_CRITERIA` registry only), `maestro/loop/contemplation.py` and `maestro/consciousness.py` (the `workspace_moment` broadcast into `introspect` only), live importers of the workspace (`maestro/agent.py`, `maestro/tools.py`, `maestro/state_store.py`, `maestro/loop/assembly.py`, `maestro/loop/task_setup.py`, `maestro/evolution.py`, `maestro/planner.py`, and `maestro/loop/task_generation.py`'s import and broadcast/citation seam, since r3 deletes that module later), the `attend` phase (`maestro/loop/iteration.py`, `maestro/loop/phases.py`, `maestro/loop/lifecycle.py`, `maestro/dashboard/static/public.js`), the flags (`maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`), `maestro/audit_checks.py` (removal only), `tests/test_consciousness_retired.py` (new), `tests/structural_guards.py`. The lane's exhaustive owned list comes from its pre-build scope.
   - *Depends on:* 170.1 (runs before reflection, 2026-11-19).
   - *Acceptance:* (unit) the CLIs are gone and listed in `RETIRED_CONCEPTS`.
   - *Deletes:* the `[loop] conscious_workspace_observe_enabled` and `conscious_workspace_broadcast_enabled` flags and the `attend` phase; ~4.3k production / ~5.5k test LOC.
   - *LOC:* ~ −4.3k net.
4. [x] **Self-directed generation (r3).** Re-home `_extract_file_paths` and `gate_order`, then delete `loop/task_generation.py`, `task_gates.py`, `sort_queue_oldest_bugs_first`, the premise half of `audit_checks_calibration`, `list-gates`, `_assess_criteria_outcome` and `CRITERIA_ASSESSMENT_PROMPT`.
   - *Files:* the modules above, `maestro/cli.py`, `tests/test_task_generation_retired.py` (new).
   - *Depends on:* 170.2 (lane-chain predecessor), 169.2.
   - *Acceptance:* (unit) the re-homed helpers keep their callers; the retired names are banned.
   - *Deletes:* ~4.5k production / ~11k test LOC.
   - *LOC:* ~ −4.5k net.
5. [x] **Directive slot (r3b).** Delete `next_task_directive`, `directive_ledger.py`, `loop/obsolete_directive.py`, the bridges and about 13 writers; §5-push keeps its marker.
   - *Files:* the modules above, `maestro/consciousness.py`, `tests/test_directive_slot_retired.py` (new).
   - *Depends on:* 169.4.
   - *Acceptance:* (unit) §5-push still stamps `Marker.OWNED_PUSH_AVAILABLE`.
   - *Deletes:* ~0.6k production / ~1k test LOC.
   - *LOC:* ~ −0.6k net.
6. [x] **Publication (r4).** Delete `artifact_review`, `publication.py`, `Publisher`, the approval surfaces and `create_public_repo`; shrink `_LOOP_PHASES` and `PHASE_META`.
   - *Files:* the modules above, `maestro/dashboard/`, `maestro/loop/iteration.py`, `tests/test_publication_retired.py` (new).
   - *Depends on:* 169.5.
   - *Acceptance:* (unit) the public-surface fidelity test passes on the shrunk phase set.
   - *Deletes:* ~2.5k production / ~5.3k test LOC.
   - *LOC:* ~ −2.5k net.
7. [x] **Phantom audit rules (r5).** Delete `check_phantom_escalation`, `unconfirmed_own_landing`, `undercredited_landing`, `phantom_partial_prune` and `measure_phantom_landing_rate`. `check_reconcile_near_miss` stays: it logged 25 findings (last 2026-09-23), so it is not measured dead.
   - *Files:* `maestro/audit_checks_phantom.py`, `maestro/audit_checks.py` (removal only), `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `tests/test_flag_lifecycle.py`, `tests/test_phantom_rules_retired.py` (new), `tests/structural_guards.py`.
   - *Depends on:* 169.6.
   - *Acceptance:* (unit) the covering tests named in the `RETIRED_GUARDS` rows still pass.
   - *Deletes:* the `[audit]` `phantom_escalation_delivery_enabled`, `unconfirmed_landing_forced_enabled` and `undercredited_landing_enabled` canaries (config fields, `PROD_ONLY_CANARIES` entries, TOML lines), plus the settings only the deleted rules read; ~1k production / ~2.8k test LOC.
   - *LOC:* ~ −1k net.
8. [x] **Reflection re-home (r2a).** Move reflection's live consumers off it before r2 deletes it, deleting nothing: `respond_to_messages` gets its own `TOOL_FREE` session, caller group and SDK phase with no reflection input, and its saved reply sets `reply_to`; `distill_findings` becomes a mechanical digest whose `record_binds` markers still land in `key_findings`; `learn_from_rejection` runs on one session without `update_self_model`; `maestro loop --smoke` makes one tool-free, session-attached probe call in place of `contemplate`.
   - *Files:* `maestro/agent.py`, `maestro/evolution.py`, `maestro/loop/rejection_sessions.py`, `maestro/loop/iteration.py`, `maestro/call_policy.py`, `maestro/cost_tracking.py`, `maestro/sdk.py`, `maestro/prompts/defaults.py` (the `{reflection}` slot of `MESSAGE_RESPONSE_PROMPT`, and `FINDINGS_DISTILLATION_PROMPT` once the digest is mechanical), `maestro/config.py` (`SDK_PHASE_NAMES` gains the reply phase), new tests. The lane's exhaustive owned list comes from its pre-build scope.
   - *Depends on:* 169.3.
   - *Acceptance:* (unit) none of the four paths reads or calls reflection; the smoke iteration makes exactly one probe call; (live) L-B9 `reply_to` set and feedback folded.
   - *Deletes:* none.
   - *LOC:* ~400.

## Testing Strategy

Each lane adds a retired-names test and its `RETIRED_GUARDS` rows; G-R runs tiers
S and B plus L-B5w against the G-A baselines.

## Risk Assessment

Deleting a path with a hidden consumer is the main risk; W-R deletes only code
measured dead, `operational_review` lands before reflection is gone, and every
retired guard maps to a covering test.
