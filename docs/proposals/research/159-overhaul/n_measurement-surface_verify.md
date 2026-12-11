# Measurement surface: adversarial verification of the finder report

Everything here came from reading code and the production ledgers in `/home/maestro/maestro/data`. Nothing was edited, no tests or maestro commands were run, and no model calls were made. The line counts match `wc -l` exactly: contemplation 911, `self_calibration` 1,087, `audit_checks_calibration` 1,835, conscious cluster 4,027, `state_store` 6,443, `lexicon` 742, `scripts/wtf.py` 418. The test file counts also match.

## Corrections to the finder's headline numbers

**Spend.** `introspect` ($942.62) plus `update_self_model` ($363.05) comes to **$1,305.67** lifetime and $63.84 in October. Most of the rest of the finder's spend framing is wrong:
- **Contemplation is already paused in production.** `maestro.production.toml` sets `contemplate_every = 0` (commit `5196df124`, 2026-10-10). The last `introspect` row is dated 2026-10-10. Measured against production, retiring it saves **$0** from here on. The saving only exists against the base `contemplate_every = 1`, or if someone reverts the pause.
- **The extra $400 is already gone.** `reflect` ($285.73) and `evolution_introspect` ($114.26) are in `cost_tracking.RETIRED_CALLERS` (proposals 155 and 149). That is past spend, not something the overhaul can save, and `reflect` was planning reflection, not contemplation. "37% of spend" is history, not a target.
- **`update_self_model` has a second caller.** It is also called from `EvolutionEngine.learn_from_rejection` (`evolution.py:3330`), which the overhaul plan already deletes (Phase 1 item 6).

**Predictions** (`predictions.jsonl`, 4,518 rows):
- 2,039 predictions were minted and **2,031 got a verdict**. The finder's "2,039 never scored" is wrong: those are the mint rows themselves.
- Final verdicts: 176 correct, 1,382 wrong, 473 unresolved. That is 11.3% correct among decided predictions, and it stays low every month: August 12.2%, September 12.5%, October 7.9%.

**Audit rules** (`audit_history.jsonl`, counted by `rules_fired`):

| Rule | Fires |
|---|---|
| `prediction_falsified` | 919 |
| `repeated_target_attempt` | 615 (the finder left this one out) |
| `success_claim_vs_rate` | 335 |
| `orphaned_cure` | 172 |
| `unbound_capability_claim` | 156 (fifth, not "top two") |

`RULE_AUTHORITY` has 22 entries; 8 of them have ever fired, plus the calibration rule `prediction_falsified`.

**`calibration_verdict_authority`** fired 533 of 1,134 `gate_activations` rows: 414 agree, 119 diverged. Confirmed.

**`sensor_readings.jsonl`** has 2,260 rows and only 3 tags. `FORCED-QUIET-RATIO` was crossed on 592 of 592 readings. Confirmed.

**CLI handler size.** The finder estimated about 1,100 LOC for the ~18 measure/read CLIs. Measured with the AST, those handlers total **674 LOC**. All 21 handlers measured, including `consciousness-report`, `workspace-counterfactual` and `lexicon`, total 930.

**CLI usage.** I grepped Bash commands across 1,581 transcript files, subagent transcripts included:

| Command | Calls |
|---|---|
| `measure-plan-mill` | 12 |
| `measure-planning-grounding` | 12 |
| `measure-dead-on-arrival-mints` | 10 |
| `cost-report` | 8 |
| `reality-inventory` | 4 |
| `measure-premise-accuracy` | 4 |
| `measure-gate-contention` | 4 |
| `list-versions` | 4 |
| `pr-lap-ledger` | 2 |
| `pr-owed-act` | 2 |
| `audit-flags` | 2 |

Every other candidate CLI has **0**. Skill, script and CI references match the finder: only `audit-flags`, `list-versions`, `gate-classify`, `gate-lease` and `runtime-contract` are referenced.

**Doc citations.** `docs/self-evolution.md` has 27 `maestro measure-*` citations. 18 of them are the three CLIs the plan already folds into `plan-validity`. The remaining ones are `measure-plan-mill` (5), `measure-gate-triggers` (4), `measure-gate-contention` (2 prefixed, 4 counting bare mentions), `measure-premise-accuracy` (2) and `measure-noops` (1).

## Confirmed candidates (with corrected scope)

**1. Contemplation sensor formatters (A) — retire, but only if contemplation itself is retired.**

The overhaul plan keeps `introspect` and `update_self_model` as a replay baseline (B5) and only pauses them. So this needs an explicit user decision to retire contemplation; otherwise it is a no-op.

The formatters are not contemplation-only:
- `format_known_state_summary`, `format_pr_churn_summary`, `format_pr_readmission_combined`, `format_forced_vs_chosen_quiet`, `format_standdown_production`, `format_task_shape_summary` and `format_investigation_rate_context` also feed the **`generate_task` prompt** (`loop/task_generation.py`, around lines 653–909). The plan keeps `generate_task` (B8). It has only 19 metered calls ever, the last on 2026-08-18, so the value is near nil, but the prompt still has to be edited and B8 re-baselined.
- `reality_inventory` (which the plan keeps) reads `memory.get_recent_sensor_readings` and the lexicon's sensor tags. Those fields would need trimming.

Must stay because something gates on them mechanically:
- `measure_unlanded_remediations` and `measure_no_progress_laps` (used by `escalation_bridge`, `pr_remediation`, `task_gates` and `memory`);
- `measure_frame_discharge_costumes` (used by `task_gates`, around line 2250);
- `measure_reality_refutation` (used by `self_audit`).

**2. Self-calibration and prediction loop (B) — retire.** The data supports it. The seams the finder missed are:
- `consciousness.py` imports `resolve_citation_status` and `ClaimEvidenceSources` inside `update_self_model` (the evidence-bound claims path);
- `agent.py` calls `predict_task_outcome` and `loop/lifecycle.py` calls `record_prediction` on the task path (60 task-scoped rows);
- `JsonlPremiseLedger` (`premise_observations.jsonl`) lives in `audit_checks_calibration.py`. That file does **not exist in production**, so `measure-premise-accuracy` reads nothing there. Retire it too, or move it before deleting the module.

The four flags at `maestro.production.toml` lines 326–329 are confirmed. `refutation_accountability` (3 fires, all rejecting the model's attempt to refute `orphaned_cure`, a git/plan-store fact) protects a truth owner from narration. Retire it **only together with** contemplation, and update the CLAUDE.md "Reality-refutation escalation" invariant.

**3. Conscious workspace cluster (C) — retire.**
- `conscious_episodes.jsonl` is 37.5 MB and was last written 2026-10-11. Both flags are false in every environment.
- The wiring reaches further than the finder listed: `agent.py` (the `_active_conscious_moment` and `conscious_episodes` attributes, around lines 5358–5470), `loop/task_generation.py` (`validate_citation`, around 955–1282), `loop/self_health.py` (around 394–438), `loop/assembly.py` (around 402), `tools.py`, and `docs/conscious-access.md`.
- `workspace_candidates` is imported only by `agent.py`.

**4. CLI consolidation (D) — confirmed as a mechanical refactor, not a workflow.**
- These CLIs cost $0 and are deterministic counters. By the stated principle they are not LLM-judgment scaffolding, so nothing about them is "replaceable by a dynamic workflow".
- What is justified is narrower: fold about 15 CLIs (674 handler LOC minus the kept ones) into a declarative metric registry, starting from `scripts/wtf.py`.
- First move each remaining `self-evolution.md` citation (`plan-mill`, `gate-triggers`, `premise-accuracy`, `noops`) to a named registry metric, and update `tests/test_cost_surface_golden.py`.
- `measure-plan-mill` is planning-domain and was used 12 times. It belongs in the plan's `plan-validity`; the plan missed it.

**5. `owned_backlog_ledger` and OWNED-NET-DELTA — retire.** The only writer and reader are contemplation (`record_owned_backlog_once`) plus the `agent.owned_backlog` assembly wiring.

**6. `fork_authorship.py` (173 LOC) — retire together with B, not as a "lens".** It classifies the model's own loss-condition prose, its only consumer is a CLI, and it has 0 invocations. Rebuilding it as a workflow lens would recreate the same dead self-grading loop.

## Rejected candidates

**1. The `investigate` workflow as a loop feature, with event triggers (lap budget exceeded, red gate streak, throttle entry).** Rejected.
- It would add new priced calls (up to $1.50 each) to the loop. Its output goes to one `record_event` row that, by design, no prompt and no actor reads. That is the same write-only sensor pattern being retired in A, B and C.
- On-demand investigation already exists at $0 Maestro spend: the `/wtf` skill plus `scripts/wtf.py`.
- At most, keep `maestro investigate` as an optional, human-invoked CLI on the engine, with no loop trigger. Default: do not build it.

**2. Replacing "the 46 `re.compile`s in `audit_checks.py`" with a lens.** Rejected.
- Most of them parse identifiers (`#NNN`, plan ids, module and test paths) or reason prefixes that code itself writes (`^\[ungrounded:`, `^Near-duplicate of`, `^\[value-refused:`); those are deterministic by construction.
- The goal-text regexes (`_CONCRETE_FILE_TARGET_RE`, `_IMPLEMENTATION_VERB_RE`, `_ANALYSIS_ONLY_VERB_RE`, `_DEFECT_CLAIM_RE`, `_PREMISE_CREATION_RE`) back zero-cost pre-call gates (`_vet_goal_content` in the task-gate chain). Putting an LLM in that place adds cost and nondeterminism to a gate.
- Only the regexes whose sole consumer is a retired sensor go, and they go with that sensor.

**3. Removing `tool-surface-audit`.** Rejected. The overhaul plan's own Verification §3 uses `maestro tool-surface-audit` to check the new callers. KEEP.

**4. Removing `measure-gate-contention`.** Rejected. It is the falsifiability figure for the gate execution lease (CLAUDE.md), it is backed by `gate_capacity`, a deterministic owner, and it is used (4 calls). KEEP.

**5. Deleting `state_store.py` / `sqlite_state_enabled` (G).** Rejected for this overhaul.
- It is mechanical persistence, not LLM scaffolding, so it falls outside "replaceable by workflows". It also sits next to the file-persistence and lock owners.
- `gap_store.py` imports `_BUSY_TIMEOUT_MS` from it (and `gaps.db` is a live truth store), and `migration.py` imports `StateStore`.
- The evidence that it is dormant is real (no `state.db` in production). Handle it as a separate proposal-106 decision. Removing the twins of ledgers retired here is fine.

**6. Treating the orphan files and the leak migration step as overhaul items.**
- `dream_history.jsonl` and `opportunity_briefs.jsonl` have no code references, only documentation mentions. Deleting them, the leak file and the charter DBs is operator housekeeping; no workflow is involved.
- Deleting `charter.carried.db` is safe because `carry_legacy_gap_rows` keys on `charter.db`.
- KEEP the `move_leak_cost_samples` startup step. It is a cost-metering fence, and removing it trades a guard for nothing.

**7. Retiring all of `lexicon.py`.** Rejected.
- `concept_key` is used by `consciousness.py` (the restatement gate, which the plan keeps).
- `extract_sensor_tags`, `load_lexicon` and `render_sensor_tag_map` are used by `reality_inventory` (kept).
- Only the coinage sensor goes: `extract_coinages`, `extract_prose_coinages`, `measure_undefined_coinages`, the `audit_undefined_coinage_directive` path in `self_audit.py` (around lines 856–880), and the `lexicon` CLI (0 uses).

## Missed candidates

**1. Audit rules that police self-model claims — retire together with contemplation.**
- `success_claim_vs_rate` fired on **315 of 315 audit cycles since the 2026-10-10 pause**, against a frozen self-model. That is zero information, the same as `FORCED-QUIET-RATIO`.
- The same reasoning covers `stability_claim_vs_failure_streak`, `unbound_capability_claim`, `stale_entry`, `stalled_question` and `ungrounded_question_closure`, together with their directive bridges into `next_task_directive`.
- Keep the `mechanical_fact` rules (`orphaned_cure`, `reconcile_near_miss`, `unconfirmed_own_landing` and others): they read git or plan-store truth.

**2. Sensor context in the `generate_task` prompt.** See confirmed item 1: removing the formatters needs a deliberate edit to this kept prompt.

**3. `health_check.summarize_health` and `DiagnosticSnapshot.blind_spots()` injected into contemplation.** They retire as prompt arms together with contemplation (CLAUDE.md "Health and blind spots" invariant). The modules themselves stay, because `stats`, `cost_tracking`, `gate_check`, `tools` and others use them.

**4. The live `next_task_directive`** reads "Do NOT mint any plan… Author zero new plans this cycle". This confirms the bridge's output is a restraint narrative. The plan's mechanical WIP cap of 2 replaces it, and `next_task_directive` and its bridges should be scheduled for retirement in the same lane.

**5. `docs/conscious-access.md` (136 lines) and lexicon rows** that cite `consciousness_eval` and others have to go with C, or the doc-link and lexicon tests will fail.

## Net, corrected

**Retiring A (conditional), B, C, 5, 6, the coinage half of the lexicon and the claim-audit rules** removes roughly 10–11k production LOC and about 16k test LOC:
- production: about 2.4k sensor formatters, 2.9k calibration, 4.0k conscious cluster, 0.3k fork authorship and owned backlog, 0.3k coinage, 0.5k claim rules;
- tests: 3.8k + 5.6k + 4.9k + 0.6k + about 1k.

**CLI consolidation is a separate mechanical refactor** worth about 0.5k handler LOC plus argparse and about 4k tests, and it is medium risk until the graduation metrics are migrated.

The finder's "18–20k production LOC" depended on deleting `state_store` (6.4k), which is rejected here as out of scope. There is **no new forward spend saving** against production, because contemplation is already paused. The value is deleted code and invariants, a ~$64/month cost avoided if anyone unpauses, and less pressure on `audit_checks.py` (317,033 bytes, near the split-due line).

**Truth and safety owners stay untouched**: `is_pr_settled`, `ci_diagnosis`, `classify_pr_owed_act`, `tool_gating`, content-hash approval, taint, `cost_tracking` and `caller_spend`, `gate_capacity`, `gate_scope`, `source_budget`, `runtime_contract`, `pr-owed-act`, `audit-flags`, `list-versions`, `list-proposals`, `deed_ledger` and `gate_activations`.

Key paths: `/home/maestro/maestro.dev/maestro/loop/contemplation.py`, `/home/maestro/maestro.dev/maestro/loop/task_generation.py`, `/home/maestro/maestro.dev/maestro/audit_checks_calibration.py`, `/home/maestro/maestro.dev/maestro/reality_inventory.py`, `/home/maestro/maestro.dev/maestro/gap_store.py`, `/home/maestro/maestro.dev/maestro.production.toml`, `/home/maestro/.claude/plans/create-a-plan-to-gentle-willow.md`.