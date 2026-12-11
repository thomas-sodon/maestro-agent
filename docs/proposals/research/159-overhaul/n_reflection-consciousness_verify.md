# Reflection and consciousness subsystem: verification of the finder's report

**Bottom line:** the overall direction holds. Retire contemplation, the self-model prose, calibration and the global workspace, and replace what is still needed with an on-demand `operational_review` workflow. None of the confirmed retirements put an LLM in place of a git, host or safety truth owner.

The verification found three substantive errors:
- **`open_questions` is still read.** The finder says nothing consumes it. In fact it is injected into live priced calls on every invocation.
- **`narration_cues` is not a reflection bridge.** It belongs to the remediation subsystem, so it is rejected here.
- **The `directive_ledger` / directive-slot retirement crosses into remediation invariants.** It is downgraded to conditional.

Several figures are also corrected below. Everything here comes from read-only checks: `wc -l`, grep, and Python reads of `/home/maestro/maestro/data`.

## Confirmed candidates (with corrected numbers)

### 1. Contemplation core → RETIRE (confirmed)

**Code (LOC confirmed):**
- `maestro/loop/contemplation.py` 911
- `maestro/prompts/reflection.py` 363
- `Consciousness.introspect` at line 1753 and `Consciousness.update_self_model` at line 1911 in `maestro/consciousness.py` (2,710)

**Spend (confirmed):**
- `introspect`: $942.62 over 6,742 calls; $196.35 since 09-15
- `update_self_model`: $363.05 over 2,253 calls; $84.66 since 09-15
- Together: $1,305.67 lifetime and $281.01 since 09-15. Both last ran on 10-10.
- Total metered spend is $4,656.49, as the finder said.

**Correction: the retired callers spent recently.** The finder lists "—" for recent spend on the three already-retired callers. They actually spent since 09-15:

| Caller | Since 09-15 | Last row |
|---|---|---|
| `reflect` | $147.78 | 10-10 |
| `dream` | $86.35 | 10-11 |
| `evolution_introspect` | $114.26 | 10-07 |

That is sunk cost. Only the $1,305.67 is avoidable going forward.

**Correction: one `update_self_model` caller is already being deleted.** `update_self_model` is also called from `learn_from_rejection`, through `call_policy.py`'s `rejection_self_model_session`. The overhaul plan's Phase 1.6 already deletes that call. Do not count those savings twice.

**Value evidence (confirmed):**
- Predictions: 176 correct and 1,382 wrong (11.3%), with 2,039 unscored.
- Self-model churn: 657 `replaced` rows between 10-04 and 10-10 (identity 222, values 216, capabilities 140, limitations 79).
- Production sets `contemplate_every = 0`; the overlay comment says "revert: 5". The base `maestro.toml:89` sets `contemplate_every = 1`.
- 8 of 35 merged plans tuned reflection, as the finder said. A broader lexical match gives 310 of 895 plans, not 264.

**Mechanical fields must be split out first (confirmed and critical).** These `SelfModel` fields are not prose:
- `pending_user_requests` and `pending_pr_requests` are the priority queues; 15 modules reference them.
- `evolution_count` is incremented mechanically by `Consciousness.increment_evolution`.
- `enqueued_instruction_ids` and `awakened_at` are also mechanical.

### 2. Identity slab → REPLACE with static framing (confirmed; risk raised)

**Correction: `open_questions` is read on live paths.** `_volatile_identity_block` (around `consciousness.py:2592`) injects `open_questions` and `limitations_known` into every `get_identity_prompt()` caller:
- `evolution.py`: `propose_plan`, `propose_plan_chain`, `curate_pending_plans`, `implement`
- `evolution_quality.py`: 2 sites
- `agent._build_identity_context`: 9 call sites (task execution, remediation, implementation, messages)

So today's three stale `[audit] unreviewed_evolution` items, the `[limitation]` items, and the inward `identity_statements` ride live priced calls.

What this changes:
- It strengthens the retirement case.
- Changing the audit writers changes the prompts of live callers. So item 2 and item 4(a) must be sequenced together under the plan's A4 slab-presence and parity checks.
- `test_identity_prompt_slabs.py` (97 LOC) needs the broader exception, not only the planner one.

**Public exposure is a priority.** `PublicIdentityResponse` (`maestro/dashboard/public_schemas.py`) currently serves these LLM-written statements to anonymous visitors. One example: "i-bet-on-someone-elses-production: I staked my restraint on whether Thomas approves 02595f9c…". Freeze these fields to `PUBLIC_FRAMING`-owned static text first.

### 3. Sensors and the Measured Behavioral Data block → RETIRE the block, fold the factual measures into evidence tools (confirmed)

- `sensor_readings.jsonl` has 2,260 rows. Threshold crossings: `FORCED-QUIET-RATIO` 592 of 592, `UNLANDED-REMEDIATION` 174 of 834, `OWNED-NET-DELTA` 147 of 834.
- Test LOC confirmed: `test_audit_checks_sensors.py` 2,234, `test_sensor_readings_evidence.py` 614, `test_contemplation_measured_data.py` 683.

### 4(a). Audit rules that police self-claims → RETIRE (confirmed; LOC corrected)

**Fire counts.** "Runs" is the number of audit runs whose `rules_fired` lists the rule; "findings" counts individual findings.

| Rule | Runs | Findings | Last fired |
|---|---|---|---|
| `repeated_target_attempt` | 615 | 1,045 | 10-05 |
| `prediction_falsified:comfort_completion` | 898 | — | — |
| `prediction_falsified:self_referential` | 21 | — | — |
| `success_claim_vs_rate` | 335 | — | 10-15 |
| `unbound_capability_claim` | 156 | 194 | 10-10 |
| `kept_task_not_promoted` | 5 | — | — |

- The finder's 919 for `prediction_falsified` is the sum of the two variants.
- The last audit run was 10-15, at iteration 13460.

**LOC correction.**
- The self-claim rule block in `audit_checks.py` runs from about line 1326 (module-family / `lineage_keys`) to about line 2910, roughly 1.6k LOC.
- Reality-refutation (lines 2910–3250) adds about 340.
- That makes **about 2k LOC, not 3–4k**.

**Keep the planning measures that also live in `audit_checks.py`.** These belong to the planning overhaul and are not part of this retirement:
- `measure_dead_on_arrival_mints`, `measure_rejection_classes`, `measure_planning_grounding`
- `classify_task_shape`, which is consumed by `task_gates`, `cost_tracking` and `frame_discharge`
- `check_task_concreteness` and `check_task_goal_overlap`

### 4(c). Directive-producing rules → RETIRE (confirmed)

`directive_set` gate rows total 10 over the lifetime:

| Gate | Rows |
|---|---|
| `audit_directive_bridge` | 3 |
| `integration_cadence` | 2 |
| `investigation_observable` | 2 |
| `partial_construction` | 1 |
| `instrument_consumption` | 1 |
| `investigation_streak` | 1 |

The slot's only reader is `{next_task_directive}` in `TASK_GENERATION_PROMPT` and `TASK_GENERATION_PROMPT_EXTERNAL`. `generate_task` last made a priced call on 08-18 ($6.45 lifetime), and production sets `self_directed_tasks_enabled = false`.

### 4(d). Rule 9 → REPLACE with the impact lens (confirmed)

`evolution_impact_review` has 20 runs and 26 findings, last on 10-15.

### 5. Reality-refutation and `refutation_accountability` → RETIRE (confirmed)

The production overlay currently sets `reality_refutation_enabled`, `reality_refutation_display_enabled` and `refutation_accountability_enabled` to `true`. An operator overlay PR is needed.

### 6. `self_calibration` (1,087) and most of `audit_checks_calibration` (1,835) → RETIRE (confirmed)

- Keep the premise ledger behind `measure-premise-accuracy`, served through the `state_store` premise backend.
- `CONSCIOUSNESS_CRITERIA` is imported by `cli.py:82`; the `consciousness-report` CLI goes with it.

### 7. Global workspace (4,027 LOC confirmed) → RETIRE (confirmed; the evidence needs reframing)

**The zero receipts are structural, not a measured null.**
- `_phase_attend` writes `receipts=()`, `cited_task_ids=()` and `cited_plan_ids=()` by design.
- Receipts only arrive under `conscious_workspace_broadcast_enabled`, which was never turned on.
- Observe was switched on at `7a34e8b05` (09-30) and off at `e654b30bb` (10-10). The ledger accordingly spans 10-01 to 10-11.

Retirement is still justified: there is no consumer, the counterfactual probe never ran (0 `workspace_counterfactual` cost rows), and the feature is off in both base and production. Present it as "never wired", not "zero uptake".

**Missed couplings that must be cut first:**
- `maestro/loop/self_health.py` (455, the proposal 155 fuel lane): `evolve_with_fuel` calls `_deliver_moment_to_consumer("evolution")` and `conscious_workspace.validate_citation`, and passes `workspace_moment`, `workspace_moment_id` and `admitted_item_ids` into `propose_plan`.
- `loop/task_generation.py` around lines 955–1282.
- The `tools.py` `read_conscious_moment` tool.

The `propose_plan` signature is a hot file for the planning overhaul, so this must sequence after W-B / W-C.

### 8. Limitation bridge (`surface_limitations_as_questions`, `lineage_keys`, `question_eviction.py` 47) and `loop/obsolete_directive.py` (77) → RETIRE (confirmed)

`select_distinct_obsolete_target` has a single caller, `task_gates.py:1862`, which is the stale-obsolete directive gate.

### 9. Restatement gate and self-model archive → RETIRE after item 1 (confirmed)

`detect_restatement` is at `consciousness.py:301`, `_is_compound_item` at 896 and `preview_cap_changes` at 1416. Plan line 268 should become conditional.

### 12. `reflection_retrieval.py` (196) → fold into `evidence_tools` (confirmed)

Its tests are **383 LOC, not 475**. Production has `grounded_reflection_enabled = true`, so it needs an overlay PR.

### Keep rows (confirmed)

- **4(b) git-fact rules and settlement:** `audit_checks_phantom` 1,641, `audit_checks_settlement` 503, `settlement_record_reconciler` 717.
- **Gate-activation trace:** `measure_gate_triggers` at line 6023.
- **Dream phase:** it is now only `refresh_phase_cost_report` plus `Memory.archive`.
- **`health_check.summarize_health` (321) and `DiagnosticSnapshot` (471).** Note that `blind_spots()` is also consumed by `providers/cli_paced.py` and `sdk.py`, not only by the prompt, so only the contemplation injection goes.
- **Deterministic readers:** `self_health`, `reality_inventory` (481), `deed_ledger` (7 rows, all `handoff_delivered` from Tend), `caller_spend`, `phase_cost_report`.

### Corrected totals

| | Finder | Corrected |
|---|---|---|
| Prod LOC retired | 14–16k | about 11–13k |
| Test LOC retired | 25–30k | about 22–27k |

- **Prod LOC breakdown:** contemplation 911, reflection prompts 363, `Consciousness` reflection paths about 1.2k, `self_calibration` and calibration about 2.6k, workspace 4,027, audit 4(a)/(c)/refutation about 2.5k, bridges about 0.5k, `reflection_retrieval` 196. This excludes `narration_cues` and `directive_ledger`.
- **Test LOC breakdown:** about 18.3k in wholly retirable files, plus parts of `test_consciousness.py` (6,139) and `test_audit_checks.py` (4,115).

## Rejected or downgraded candidates

- **`narration_cues.py` (216; tests 300): REJECT here.** It is not a reflection bridge. It is the single owner of the prose-cue vocabulary (`RESOLUTION_RE`, the `COMMITTED_SHA_RE` pair, `ESCALATION_PROSE_MARKER`) used by `outcome_grounding.py` (record-time binds), `remediation_tracker.py` and `audit_checks_phantom.py`. It is regex over LLM text, so it is a fair target for the remediation-subsystem review, but its downgrade binds are paired with git facts. Retiring it here would break "Record-time outcome binds".
- **`directive_ledger.py` (387; tests 603) and the `next_task_directive` slot: DOWNGRADE to RETIRE-CONDITIONAL, joint with the remediation review.**
  - The ledger replays git-grounded fire-or-close directives written by remediation code: `pr_remediation.py` around lines 4485 and 4729, `task_delivery.py:287`, `record_binds`, `outcome_grounding` and `evolution_tend`.
  - It is imported by `state_store`, `transcript`, `evolution_quality` and `remediation_tracker`.
  - The slot is written from about 28 modules, and the "§5-push delivery-truth", "WIP-primacy" and "Owned prune" invariant lines all name it.
  - Its only reader (`generate_task`) is dead in production, so it is retirable. But it is a remediation-surface change, not a reflection deletion, and the base config still runs `generate_task` with `self_directed_tasks_enabled = true`.
- **Claim that "`open_questions` is unread": REJECTED** (see item 2). The retirement still stands, for a different reason.

## Missed candidates

1. **The `self_awareness` in-process MCP server** (`maestro/tools.py` `self_awareness_tools`: `read_self_model`, `read_conscious_moment`). It is one of the "5 in-process introspection servers" in CLAUDE.md. Retire or shrink it with items 1 and 7, and update the count.
2. **The undefined-coinage sensor and directive** (`measure_undefined_coinages`, `check_undefined_coinage_directive`, and the `lexicon` uses in `consciousness.py` and `contemplation.py`). Both flags are off in base and production, with 0 gate activations and 0 audit fires. Retire them. Keep the `lexicon.py` parser (742), because `reality_inventory` consumes it.
3. **The journal inner-thought seam** (`Journal.write_thought` / `INNER_THOUGHT_SOURCES`). Its writers are almost entirely retired or retiring:

   | Writer | Entries |
   |---|---|
   | `audit_observation` | 2,383 |
   | `contemplation` | 2,067 |
   | `evolution` reflection | 2,011 |
   | `novelty_detection` (`consciousness.py:2538`) | 1,631 |
   | `dreaming` | 1,059 |

   Its tail feeds the planning prompts, so after retirement it is vestigial ("Journal over logs" invariant). Refer it to the planning overhaul.
4. **Dead state and config left behind:**
   - `question_resolutions.jsonl` (12 rows), `impact_review_surfaced.json` and the `SelfModel.claim_evidence` field go cold with 4(a) and 4(d).
   - `call_policy.py` `contemplation_session` / `REFLECTION_READ_ONLY` and the `flag_lifecycle.py` manifest entries need removing.
   - The production overlay flags `grounded_reflection_enabled`, `calibration_verdict_authority_enabled`, `refutation_accountability_enabled` and `reality_refutation_*` (all `true`) need an operator overlay PR in the same wave.

## Safety and invariant verdict on the replacement workflow

The `operational_review` design passes, provided these hold:
- **Owed-act and merge truth come only from the owners.** The stuck-work lens must consume `pr_owed_act` and `is_pr_settled` verdicts verbatim, never re-derive them.
- **Gap issues stay drafts.** Draft `gap:*` bodies must be message text only and must never call `evolution_fuel.open_gap_issue`, which the `[gap_issue_owner]` structural guard protects. Fuel stays operator-label-gated.
- **No new writes into the self-model.** It must write neither `open_questions` nor the directive slot.
- **Telegram trigger is authorised.** `/review` rides the existing `chat_id` authorisation.
- **The identity exception is pinned in a test.** The workflow needs an explicit exception in `test_identity_prompt_slabs.py`.
- **Retirement order:**
  1. Split the mechanical fields out of `SelfModel`.
  2. Freeze the public page.
  3. Swap the slab content, together with the 4(a) writers.
  4. Remove the workspace / `propose_plan` coupling after W-B / W-C.
  5. Delete the modules, adding `RETIRED_CONCEPTS` entries and shrinking the `_ENTRY_HANDLER_BASELINE` / `_DEBUG_SWALLOW_BASELINE` allowlists in the same PRs.

Files referenced:
- /home/maestro/maestro.dev/maestro/consciousness.py
- /home/maestro/maestro.dev/maestro/audit_checks.py
- /home/maestro/maestro.dev/maestro/loop/self_health.py
- /home/maestro/maestro.dev/maestro/directive_ledger.py
- /home/maestro/maestro.dev/maestro/narration_cues.py
- /home/maestro/maestro.dev/maestro/tools.py
- /home/maestro/maestro.dev/maestro/agent.py
- /home/maestro/maestro.dev/maestro/dashboard/public_schemas.py
- /home/maestro/maestro.dev/maestro.production.toml
- /home/maestro/maestro/data/cost_samples.jsonl