# Measurement surface: what the overhaul can replace with workflows

## Bottom line

This surface has three layers, and they behave very differently.

1. **Bespoke read-only CLIs.** About 1.6k LOC of handlers in `maestro/cli.py` plus about 450 LOC of argparse registration, backed by measure/format functions in `audit_checks*.py`, `remediation_tracker.py`, `stats.py`, `fork_authorship.py` and `consciousness_eval.py`. Almost nobody uses them:
   - Across 170 dev-session transcripts, 14 Bash invocations hit these CLIs: `measure-plan-mill` 6, `measure-gate-contention` 6, `audit-flags` 2.
   - Only `audit-flags` (`/graduate-proposal`, `/rollout`), `list-versions` (`/review-plans`), `gate-classify`/`gate-lease` (`/impl`, `/polish`, `quality-gates.sh`) and `runtime-contract` (deploy) are referenced by skills, scripts or CI.
   - The human's own forensic tool, `/wtf`, ignores every `measure-*` CLI. It runs `scripts/wtf.py` (418 LOC), which reads raw JSONL directly.
2. **Sensors feeding prompts.** The `## Measured Behavioral Data` block in `maestro/loop/contemplation.py` (911 LOC) is built from 27 imported measure/format/build functions, about 1,450 LOC at top level before helpers. It feeds the priced `introspect` + `update_self_model` pair on every iteration (`contemplate_every = 1`):
   - Lifetime spend is **$1,306** ($942.62 + $363.05), $63.84 in October.
   - The retired siblings `reflect` and `evolution_introspect` add another $400 ($285.73 + $114.26).
   - Together that is **37% of all metered spend ($1,706 of $4,656)**.
   - What it produced: directives like "Do NOT mint any plan… Author zero new plans this cycle" (the live `next_task_directive`), and predictions that score **176 correct vs 1,382 wrong** (11.3% of scored; 2,039 never scored).
3. **Ledgers.** There are about 40 files in `/home/maestro/maestro/data`. Most are mechanical state that truth owners need. A few are orphaned or write-mostly, and one is a 6.4k-LOC SQLite twin of 27 of them that has never been switched on in production.

**Principle applied.** Deterministic numbers stay mechanical. The model may *compose, correlate and narrate* over numbers that a query computed. It never *produces* a number, and never decides a git, host or safety fact. So "replace by workflow" here means two things:
- one **generic metric/ledger query layer** (mechanical, small);
- one **`investigate` workflow** that runs on demand over it.

It does not mean "ask Claude what the merge rate is."

## Evidence by component

### A. Contemplation sensor layer → RETIRE (prompt formatters); keep the few measure functions that gate mechanically
- **Code.** `loop/contemplation.py` 911 LOC. Formatters: `format_known_state_summary` (421 LOC, in `audit_checks.py`), `format_pr_churn_summary`, `format_pr_readmission_combined`, `format_base_advance_races`, `format_forced_vs_chosen_quiet`, `format_standdown_production`, `format_lap_delivery_split` (`remediation_tracker.py`), `format_owned_net_delta_summary` and `format_multi_pr_rollout_summary` (`stats.py`), `format_flag_horizon_summary` (`flag_lifecycle.py`), `format_measurement_costume_summary` (`frame_discharge.py`), `format_undefined_coinage_summary` (lexicon coinage policing), and others.
- **Tests.** `test_contemplation_measured_data.py` 683, `test_audit_checks_sensors.py` 2,234, `test_sensor_readings_evidence.py` 614, `test_known_state_context.py` 310: **3,841 test LOC**.
- **`sensor_readings.jsonl`.** 2,260 rows, but only **3 tags** were ever recorded. `FORCED-QUIET-RATIO` was "crossed" **592/592** times, so it carries zero information. `OWNED-NET-DELTA` (147 crossings) is fed by `owned_backlog_ledger.jsonl` (2,075 rows), which has no other consumer.
- **Why retire.** This is LLM-judgment scaffolding in its purest form: prose meant to persuade a model to behave. The overhaul plan already pauses contemplation, and its mint workflow plus a mechanical WIP cap of 2 replace the directive bridge that these sensors were steering.
- **What stays.** Some measure functions are dual-use and gate mechanically. These remain, minus their prompt formatters:
  - `measure_unlanded_remediations` (read by `escalation_bridge`, `pr_remediation`, `task_generation`);
  - `measure_no_progress_laps`;
  - `deed_ledger` reads in `task_gates`.
- **Invariants touched.** "Behavioral sensors", "`contemplate()` appends a self-suppressing Measured Behavioral Data block", "Priced reflection", and the lexicon tag map in docs. Add `RETIRED_CONCEPTS` entries for the tags.

### B. Self-calibration and prediction loop → RETIRE
- **Code.** `self_calibration.py` 1,087, `audit_checks_calibration.py` 1,835, plus the prediction prompt plumbing in `prompts/reflection.py` (`format_prior_prediction_block`).
- **Tests.** `test_reflection_prediction.py` 2,924, `test_audit_checks_calibration.py` 1,642, `test_self_calibration.py` 1,053: **5,619 test LOC**.
- **`predictions.jsonl`.** 4,518 rows.
- **Gate activity.** `calibration_verdict_authority` is the single largest entry in `gate_activations.jsonl`, at 533 of 1,134 rows. All of that activity grades the model's own predictions about the model's own sensors.
- **Audit rules.** Of the 21 audit rules, only 9 ever fired. The top two, `prediction_falsified` (919) and `unbound_capability_claim` (156), police this same self-narration loop.
- **Why retire.** The only consumer of its output is the next `introspect` prompt. It is a self-consistency loop with an 11% hit rate and no act downstream of it. Retire it with contemplation rather than rebuilding it as a workflow.
- **Risk.** Four prod-only canary flags in `maestro.production.toml` (proposal 129) and the `PROD_ONLY_CANARIES` entries must be deleted together.

### C. Conscious workspace cluster → RETIRE
- **Code.** `conscious_workspace.py` 1,769, `consciousness_eval.py` 570, `counterfactual_probe.py` 999, `workspace_candidates.py` 689: **4,027 prod LOC**.
- **Tests.** `test_conscious_workspace` 1,776, `test_consciousness_eval` 680, `test_counterfactual*` 863, `test_workspace_candidates` 986, `test_cli_consciousness` 598: **4,903 test LOC**.
- **Ledger.** `conscious_episodes.jsonl` is **36.6 MB, 3,321 episodes, all written 2026-10-01 to 10-11**. `conscious_workspace_observe_enabled` and `broadcast_enabled` are now `false` in every config.
- **Consumers.** `consciousness-report`, `workspace-counterfactual`, and the `read_conscious_moment` / `read_conscious_access_profile` tools in `tools.py`.
- **Spend and value.** About $0 metered. No outcome or deed traces back to it.
- **Invariants touched.** The CLAUDE.md CLI bullet's long `consciousness-report` and `workspace-counterfactual` text; `self_calibration.CONSCIOUSNESS_CRITERIA`.

### D. Bespoke measure CLIs → REPLACE-BY-WORKFLOW (`investigate` over a metric registry)
- **Commands.**
  - Plan health: `measure-noops`, `measure-gate-triggers`, `measure-premise-accuracy`, `measure-false-success`, `measure-outcome-trends`, `burn-baseline`.
  - Remediation and landing: `measure-handoff-relapse`, `measure-relap`, `measure-confirmed-landings`, `measure-phantom-landings`, `measure-plan-mill`.
  - PR laps and acts: `pr-laps`, `pr-lap-ledger`, `deed-ledger`, `owned-acts`, `measure-fork-authorship`.
  - Infra: `tool-surface-audit` (the drift half of `tool_surface.py`, about 235 LOC; the enforcement half stays) and `measure-gate-contention`.
  - The plan already folds `measure-dead-on-arrival-mints`, `-planning-grounding` and `-rejection-classes` into `plan-validity`.
- **LOC.** About 1,100 handler LOC plus about 350 argparse LOC in `cli.py`. CLI-only backing functions add about 600 LOC (`audit_checks` 221, `_calibration` 154, `stats` 50, `remediation_tracker` 76, `fork_authorship` 60, `caller_spend` 39). Most of the remaining `measure_*` functions are dual-use and shrink only once A, B and C are gone.
- **Tests.** `test_cli_measures.py` 2,019 and `test_cli_read_surfaces.py` 2,041 (part of it covers `pr-owed-act` and `list-proposals`, which stay), `test_fork_authorship` 238, `test_remediation_tracker_owned_acts` 1,584, `test_audit_checks_owned_acts` 1,809: roughly **6–7k test LOC**.
- **`fork_authorship.classify_fork_authorship` and the 46 `re.compile`s in `audit_checks.py`.** These are regex classifiers of LLM text. A lens that reads the text with citations replaces them. Do not reproduce them.
- **Risk.**
  - `docs/self-evolution.md` cites `maestro measure-*` **36 times** as canary falsifiers or graduation criteria. Each one must move to a named registry metric before its CLI is deleted, so that graduation stays deterministic.
  - `tests/test_cost_surface_golden.py` pins the CLI surface.
  - `audit_checks.py` sits at 317 KB against a 320 KB split-due line, so these deletions also clear `SPLIT_DUE` pressure.

**Workflow shape for `investigate`** (it runs on the plan's `maestro/planning/workflow.py` engine but is not a planning module; suggested home `maestro/investigate.py`):
- **Stage S0, zero-SDK, `ledger_digest`.** Promote `scripts/wtf.py` into `maestro/ledger_digest.py` and give it a declarative **metric registry**: `Metric(name, ledger, filter, group_by, agg, window)`, each with a golden test. It reads hot + cold siblings through the existing typed loaders. Truth facts come only from their owners:
  - `is_pr_settled`, `classify_pr_owed_act`, `ci_diagnosis`;
  - `caller_spend` / `cost_tracking` for money.
- **Stage S1, `fan_out` width 3, read-only evidence tools** (`ledger_query(file, where, fields, limit)` with bounded rows, `metric(name, since)`, `tree`, `git_log_search`). It runs these lenses:
  - **Spend vs output:** dollars per caller against merged plans and landed PRs.
  - **Churn and loops:** repeated audit findings, gate refires, lap re-admissions.
  - **Claim vs truth:** narrated success against owner verdicts.
  - **Drift since last report.**
- **Stage S2, critic.** It mechanically re-executes every cited `metric` or `ledger_query` and drops any finding whose number does not recompute exactly. This reuses the plan's verified-citation pattern.
- **Schema.** `InvestigationReport{question, window, findings[{claim, metric_ref|query_ref, value, row_ids}], actions[≤3 → /plan | gap issue | none]}`.
- **Budget.** ≤$1.50 and ≤8 calls. A `THROTTLE` halt applies under the burn-rate throttle.
- **Persistence.** One `record_event` row only. It never feeds a prompt or journal automatically, which preserves "journal over logs".
- **Triggers.** It does not run on a cadence. It runs on human demand (`maestro investigate "<q>"`, and `/wtf` calls the S0 digest), or on typed mechanical events: lap budget exceeded, a red `maestro:gate` streak, burn-rate throttle entry.

### E. Truth, safety and metering owners → KEEP-MECHANICAL
- **Cost and gates.** `cost_tracking.py` 1,884 + `caller_spend.py` + `cost-report` / `cost-per-task` (metering owner); `gate_capacity.py` 2,102 + `gate_runs.jsonl` (lease budget fitting reads it); `gate_scope`, `gate-check`, `gate-classify`, `gate-lease`.
- **Environment and source size.** `source_budget.py` (the `SPLIT_BUDGET` invariant and the evolution-fuel detector); `runtime_contract.py`.
- **PR verdicts.** `pr-owed-act` (143 LOC, a thin read over owner verdicts; keep it as an S0 evidence tool too).
- **Ledgers.** `settled_verdicts.jsonl`, `settlement_reconciliations.jsonl`, `pr_ledger.json`, `remediation_tracker.json`, `stand_down_verdicts.jsonl`, `fetch_truth_markers.jsonl`, `pending_pr_provenance.jsonl`, `version_archive.jsonl`, `evolution_plans.jsonl`, `events.jsonl`, `usage.jsonl`, `cost_samples.jsonl`, `gaps.db`.
- **Note.** `usage.jsonl` (per iteration) and `cost_samples.jsonl` (per call) overlap. Both are metering, so they are kept, but a dedup is a future cleanup.

### F. Cheap and human-used → KEEP-AS-IS
- **CLIs.** `audit-flags` plus the `flag_lifecycle` manifest (used by two skills). Drop its `format_flag_horizon_summary` prompt arm, and the plan already deletes `flag_graduation_grounding_verdict`.
- **Others.** `list-versions`, `list-proposals`, `list-limitations`.
- **Ledgers.** `gate_activations.jsonl` (1,134 rows, 22 gates; the evidence base `/wtf` and the plan's kill criteria use), `deed_ledger.jsonl` (7 rows lifetime, all backfilled `handoff_delivered`, but the forced-arm re-read binds to it).
- **`reality_inventory`.** The plan keeps it as a read source.

### G. Dormant storage and orphans → RETIRE (mechanical deletion, no workflow)
- **`state_store.py`.** 6,443 LOC plus `test_state_store` 8,141. It is the SQLite twin of 27 ledgers, but `sqlite_state_enabled = false` in every environment and there is no `state.db` in prod. Delete the twins of every ledger retired above at minimum. Since proposal 106 never shipped, deleting the whole flag is worth a decision.
- **Orphan files.** `dream_history.jsonl` (1,059 rows, 2.4 MB) and `opportunity_briefs.jsonl` have **zero code references**. `cost_samples.cold.leak.jsonl` is 48 MB and 188k rows. These are operator deletions.
- **Startup step.** `move_leak_cost_samples` runs unconditionally at startup. It can be retired once `LEAK_FENCE` has held.
- **Charter databases.** `charter.carried.db` and `charter.cold.db` can be deleted once `carry_legacy_gap_rows` has run.
- **Lexicon coinage sensor.** `measure_undefined_coinages` and the `lexicon` CLI: `lexicon.py` 742 + tests 1,382. Keep the parser only if docs lint needs it.

## Candidate table

| Component | Class | Prod LOC | Test LOC | Spend (lifetime / Oct) | Value evidence | Invariants touched | Risk |
|---|---|---|---|---|---|---|---|
| Contemplation measured-data block (27 sensors, `contemplation.py`, `known_state`) | RETIRE (formatters); keep gating `measure_*` | ~2.4k | ~3.8k | feeds introspect + usm: $1,306 / $64 | 3 tags ever recorded; FORCED-QUIET 592/592 crossed; output = "mint nothing" directives | Behavioral sensors, Priced/Grounded reflection, measured-data bullet | Low; contemplation already paused |
| Self-calibration + predictions | RETIRE | ~2.9k | ~5.6k | inside the above | 176/1,558 scored correct; 533 self-grading gate fires; no downstream act | Priced reflection; 4 prod canary flags | Low |
| Conscious workspace cluster + `conscious_episodes.jsonl` | RETIRE | ~4.0k | ~4.9k | ≈$0 | 36.6 MB written over 11 days, flag now off, no consumer act | CLI bullet, `CONSCIOUSNESS_CRITERIA` | Low |
| ~18 bespoke measure/read CLIs + CLI-only backers | REPLACE-BY-WORKFLOW: metric registry + `investigate` (S0 digest → 4 lenses → citation-recompute critic, ≤$1.5) | ~2.1k (+ dual-use shrink) | ~6–7k | $0 | 14 invocations in 170 sessions; `/wtf` bypasses them | CLI bullet; 36 canary citations in `self-evolution.md`; cost golden test | Medium: migrate graduation metrics to the registry first |
| `fork_authorship`, `audit_checks` text regexes (46) | REPLACE-BY-WORKFLOW (lens reads text with citations) | ~0.3k+ | ~0.5k | $0 | CLI-only consumer | none | Low |
| `owned_backlog_ledger` + OWNED-NET-DELTA | RETIRE (plan's WIP cap replaces it) | ~0.3k | ~0.4k | $0 | sole consumer is the sensor | Behavioral sensors | Low |
| `state_store.py` SQLite twins | RETIRE (whole flag, or per retired ledger) | 6.4k | 8.1k | $0 | never enabled; no `state.db` in prod | File persistence (text only) | Low–Med: proposal 106 decision |
| `dream_history`, `opportunity_briefs`, leak file, charter DBs | RETIRE (operator) | 0 | 0 | $0 | zero code refs | Schema-normalisation step list | Low |
| Lexicon coinage sensor + CLI | RETIRE | ~0.4k | ~1.4k | $0 | feeds the prompt only | Lexicon docs | Low |
| `audit-flags`, `list-versions`, `list-proposals`, `list-limitations`, `gate_activations`, `deed_ledger` | KEEP-AS-IS (drop prompt formatters) | ~2.5k | ~3k | $0 | used by skills and `/wtf` | none | — |
| `cost_tracking`/`cost-report`, `gate_capacity`/`gate_runs`, `gate_scope`/`gate-*`, `source_budget`, `runtime_contract`, `pr-owed-act`, truth ledgers | KEEP-MECHANICAL | ~8k | ~10k | metering | truth, safety and metering owners | Merge, CI and owed-act chokepoints, gate facts | Do not touch |

**Net if A–D and G land:** about 18–20k production LOC and 30k+ test LOC removed. The surface left is one `ledger_digest` + metric registry (about 600 LOC) plus the `investigate` workflow (about 300 LOC on the engine). Contemplation spend, $1,306 lifetime, drops to roughly $0 for `investigate` in steady state; the existing `/wtf` script costs nothing.