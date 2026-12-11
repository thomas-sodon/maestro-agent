# Economics and inputs of evolution-plan minting

All sources were read-only: `/home/maestro/maestro/data/{cost_samples,usage,evolution_plans,messages,journal,events,sensor_readings,opportunity_briefs}.jsonl`, `self_model.json`, `gaps.db`, `maestro.production.toml`, plus code in `/home/maestro/maestro.dev`. The analysis scripts are in `/tmp/claude-1002/-home-maestro-maestro-dev/5129edbd-40a6-45b1-8c8c-2fbb83eac527/scratchpad/` (`themes.py`, `kinds.py`, `clus.py`, `econ.py`).

## TL;DR

- **$4,656 metered over 2026-08-16 to 2026-10-15 bought 35 merged plans. That is about $133 per merged plan all-in.** The plan pipeline alone costs about $65 per merged plan: $29.5 to mint and curate plus $35.6 to implement.
- **70% of all plans (629 of 895) were dead on arrival.** They were refused or obsoleted within 60 seconds of creation, after the priced `propose_plan` / `reflect` / `evolution_introspect` calls had already run. About $398 of the $714 spent on propose+reflect+evolution_introspect (56%) went to these plans.
- **About 99% of plans are about Maestro itself**: its own plan-minting, PR-remediation, sensor, reflection and build machinery. **No plan proposes a user-facing or external deliverable.** All 35 merged plans are inward.
- **Human-raised gaps fuelled almost nothing.** 3 of 895 plans (0.3%) carry an `issue_number`. `gaps.db.gap_opens` has 0 rows. Only 35 of Thomas's 681 "messages" were written by a human. The other 646 are automated pre-deploy notices.
- **The planner's inputs are a closed loop.** Every item in `self_model.json` (35 of 35), 95% of the journal tail, every sensor tag, and every `problem_ref` value (`rejection:*`, `sensor:*`, `audit:*`) describes Maestro's own machinery. Its own rejections then become fuel for new plans about rejection.
- **Quality is falling while spend rises.** The approval rate among plans Thomas saw dropped from 26% (Aug) to 22% (Sep) to 13% (Oct). Grounded planning did not raise it: 17% approved with `grounded_reads` vs 21% without.

---

## 1. Economics

### 1.1 Spend by phase group (`cost_samples.jsonl`, 23,994 rows)

`cost_usd` is an API-equivalent figure. 46% of rows (and $2,251 of the dollars) are `estimated: true`. The last 31 rows are stamped `billing: subscription`, so treat these as relative costs, not cash. `usage.jsonl` totals $4,050 over 19,838 iterations, so the two ledgers agree within about 13%.

| Group | Callers | $ | Share |
|---|---|---|---|
| Reflection / self-model (prompt inputs) | introspect 942.6, update_self_model 363.1, dream 150.9, contemplate 0.1 | **1,456.7** | 31% |
| Implementation | self_review 554.3, implement_plan 459.6, auto_fix 231.5 | **1,245.4** | 27% |
| Plan minting + curation | propose_plan 314.0, reflect 285.7, curate_pending_plans 277.5, evolution_introspect 114.3, rejection_classifier 35.4, scout_opportunities 4.5, replan_for_scope 2.0 | **1,033.3** | 22% |
| Task phase | execute_step 703.0, planner 22.0, distill_findings 14.4, generate_task 6.5, assess_criteria_outcome 0.5 | **746.4** | 16% |
| Messaging | respond_to_messages | 132.2 | 3% |
| Probes / other | startup_probe, warning_hold_probe, … | ~42 | 1% |

By month:

| Month | Total | Mint | Implement | Reflection | Approved plans | Mint $ per approved |
|---|---|---|---|---|---|---|
| Aug | 1,775 | 368 | 205 | 652 | 19 | 19 |
| Sep | 2,244 | 261 | 974 | 685 | 19 | 14 |
| Oct | 638 | 404 | 67 | 120 | 10 | **40** |

The October minting burst ran from Oct 7 to 10: `reflect` cost $26–37 a day and `propose_plan` $11–30 a day, while only 10 plans were approved. Spend drops to about $1 a day from Oct 11, after the pause and the deploys for proposal 155 steps 1–6.

### 1.2 Cost per outcome

To estimate this, I placed each cost row in its `usage.jsonl` iteration window and split each window's propose_plan+reflect+evolution_introspect spend evenly across the plans created in that window. This covers $617 of the $714 for those three callers.

| Outcome | n | Mint $ attributed | $/plan |
|---|---|---|---|
| obsolete: backlog-saturation refusal (<60s) | 507 | 247.8 | 0.49 |
| obsolete: other door refusal (`refused_at_submission`) | 115 | 150.4 | 1.31 |
| obsolete: later sweep | 33 | 21.3 | 0.64 |
| rejected by Thomas | 190 | 161.2 | 0.85 |
| merged | 35 | 27.4 | 0.78 |
| failed / blocked / pending | 15 | 9.3 | — |

- **Dead-on-arrival spend is about $398, the largest single outcome bucket.** Refusals that ran after the priced spend: 338 "Admission gate refused net-new mint: backlog saturated", 165 "Live-work backlog saturated", 44 `[value-refused:kind-none]`, plus `[ungrounded:*]`, placeholder and `[flag-graduation-premature:*]` refusals. 629 of the 655 obsolete plans were obsoleted less than 60 seconds after creation.
- **Rejected plans cost about $1.9 each before human time**: $0.85 to mint, about $1.03 of curation, and $0.19 for the rejection classifier. 147 of 190 rejected plans were curated and 151 were refined, so roughly 70% of the $277 curation spend (about $195) went to plans that were later rejected.
- **Human cost is the real cost.** The 190 rejection reasons total 317,786 characters, median 1,758 characters each. Thomas, or reviewers working for him, wrote the equivalent of a short paper per rejection. 240 plans reached human review and 48 were approved (20%).
- **Implementation overhead**: 116 `implement_plan` calls for 48 approved plans, about 2.4 attempts each. 11 approved plans failed. 6 of those 11 are restatements of the same two problems: "Flip `pre_mint_generation_gate_enabled`" and "put `maestro_sdk/src` on pytest's import path".
- **Cost per merged plan:**

  | Basis | $ per merged plan |
  |---|---|
  | Mint only | 29.5 |
  | Mint + implementation | 65 |
  | Including the reflection apparatus that feeds the planner | 107 |
  | All metered spend | 133 |

## 2. What the plans are about

### 2.1 Theme clustering (all 895 titles; keyword classifier in `themes.py`, first match wins, title then rationale)

| Theme | Plans | Merged | Rejected | Obsolete |
|---|---|---|---|---|
| A. Plan-minting / generation machinery (saturation, admission door, restatement, curate, task-gates, directives, grounding, flag graduation) | 356 (40%) | 11 | 63 | 277 |
| B. Own-PR remediation / stand-down / dequeue / CI-pending / handoff / push / settlement | 346 (39%) | 15 | 85 | 243 |
| E. Own build / test health (maestro_sdk re-exports, mypy/pytest path, gate-check) | 107 (12%) | 4 | 18 | 80 |
| D. Reflection / self-model / introspect cost / audit rules / calibration | 60 (7%) | 5 | 21 | 32 |
| C. Read-only sensors / CLI `--json` / ledgers (when not already caught by A/B) | 10 | 0 | 2 | 8 |
| "External" keyword hits | 8 | 0 | 1 | 7 |
| Literal `placeholder` | 8 | 0 | 0 | 8 |

I checked the 8 "external" hits by hand. All are net-burn accounting ("Fold realized income claims into the net-burn headline figure", "Teach net-burn to read the existing income ledger") or false positives. A broader search of titles and rationales for revenue, customer, publication or upstream wording found 36 hits, again all operator-CLI or own-PR wording. **The self-referential share is about 99% (887 of 895, excluding placeholders). The external-value share is 0.**

The closest thing to a general agent capability is 5 restatements of "middle-elide bash output so error tails reach the model", all obsolete, and one merged plan, "Trim redundant tool-capability boilerplate".

### 2.2 By kind of change (`kinds.py`)

| Kind | Plans | Merged | Merge rate |
|---|---|---|---|
| New gate / guard / refusal / evict / skip | 374 (42%) | 12 | 3% |
| Read-only sensor / CLI / ledger / measure | 232 (26%) | 9 | — |
| Flag flip / promote / graduate | 88 (10%) | 3 | — |
| Fix / restore / correct | 45 | 3 | — |
| Explicit "no-mint" plans (narrated abstention turned into a plan) | 8 | — | — |
| Placeholder | 8 | — | — |

The dominant output is new refusal machinery aimed at Maestro's own output: gates to stop it minting, delivering or re-servicing things it should not.

### 2.3 Restatement density (`clus.py`, title Jaccard ≥ 0.45)

895 rows collapse into 516 clusters. 388 rows (43%) sit in clusters of size 3 or more. The largest:

| Cluster | Size | Outcome |
|---|---|---|
| `branch_promotion_redirect` / task-branch-delivery directive guard | 76 | 75 obsolete |
| Restore `maestro_sdk` top-level re-exports for `cli_paced` | 48 | 46 obsolete |
| `--json` for cost-per-task and similar CLIs | 38 | — |
| `false_premise_wire_guard` task gate | 29 | — |
| Flip `pre_mint_generation_gate_enabled` | 21 + 9 + 7 more variants | 3 approved-then-failed |
| `maestro_sdk/src` on pytest path | 15 | 4 failed |
| Flip `observed_ready_standdown_enabled` | 11 | — |
| Flip `owned_committed_push_actuator_enabled` | 10 | — |

Note the recursion: the saturation gate that refused 503 mints was itself the subject of about 37 mints.

## 3. What fuels the mints

### 3.1 Provenance fields on plans

| Field | Count | Share | Notes |
|---|---|---|---|
| `issue_number` (human-raised gap) | 3 | 0.3% | 1 merged (#4166, a CLAUDE.md wording fix), 2 rejected |
| `source_task_id` | 32 | 3.6% | 2 merged |
| `problem_ref` | 53 | 6% | **every value self-generated**; most common `rejection:duplicate` (31), then `rejection:wrong_approach` (6), `sensor:UNLANDED-REMEDIATION` (4), `sensor:SELF-CALIBRATION` (3), `audit:unbound_capability_claim` (4), `audit:success_claim_vs_rate` (3), `sensor:DEAD-ON-ARRIVAL-MINTS` (1) |
| None of the above | ~810 | ~90% | generated from reflection plus the self-model prompt alone |

`self_model.json` itself records the `problem_ref` bypass as an identity statement: *"requiring problem_ref catches nothing when the minter just writes problem_ref='rejection:duplicate'"*. Approval rate with `problem_ref` is 12.5% (2 of 16) vs 21% without.

### 3.2 Planner inputs (system prompt plus contemplation context)

- **`self_model.json`** (injected as the system prompt via `Consciousness.get_identity_prompt()`): 10 identity statements, 5 capabilities, 2 limitations, 10 values and 8 open questions. **All 35 items are about its own plans, PRs, sensors, gates, cost or calibration.** The one item that points outward is a limitation: *"no-shipped-capability-earns … I have only ever cut cost, never added external earned value"*. It is mirrored as an open question and never acted on. `next_task_directive` currently reads *"Do NOT mint any plan, including a restraint/meta plan…"*. `surprise_count` is 2078.
- **`journal.jsonl`** (13,634 rows to Oct 11; the tail feeds planning): 4,929 reflections, 2,383 audit observations, 1,971 milestones, 1,820 realizations, 1,059 dreams. 77% of all rows and 95% of the last 500 (473) match inward-machinery terms. The last 6 rows are `dream` digests repeating one theme: *"the orbiting-mint trap … converting 'every net-burn lever is accounted for' into a produced restraint plan"*. That is the model reflecting on minting, which fuels plans about minting.
- **`sensor_readings.jsonl`** (2,260 readings, Sep 26 to Oct 10): only 3 tags, all inward.

  | Tag | Crossed |
  |---|---|
  | UNLANDED-REMEDIATION | 174 / 834 |
  | OWNED-NET-DELTA | 147 / 834 |
  | FORCED-QUIET-RATIO | 592 / 592 (pinned at 1.0, so constant pressure) |

- **`opportunity_briefs.jsonl`**: 3 briefs (Algora bounties, VPAT/ACR Apify actor, repo-to-LLM digest actor), all `pending_triage`. None was ever converted into a plan. Total `scout_opportunities` spend was $4.49. The lineage was retired on 2026-10-15 (commit a0b989bf2).
- **`messages.jsonl`**: 681 rows from `thomas`, of which 646 (95%) are automated "Pre-deploy notice" info messages. **35 are human**: 22 instructions and 13 `plan_feedback`. The instructions are mostly operational ("Fix PR 3528", "remediate pr 3911", "Retry the implementation that failed today") or diagnostic. The diagnostic ones point straight at the problem: "No, what is your primary goal when you write an evolution plan?" (Aug 16), "I want to know what you are trying to accomplish" (Sep 16), "Dig into why all your evolution plans have no value, are duplicates or are not necessary" (Oct 5). None asks for a feature, and none became an `issue_number` plan.
- **`gaps.db`**: `gap_opens` 0 rows and `red_main_watch` 0 rows.

### 3.3 Rejection reasons (136 since Sep; keyword counts over the first 600 characters, overlapping)

| Reason class | Count |
|---|---|
| duplicate / re-mint | 50 |
| already done / shipped | 46 |
| false premise / phantom | 32 |
| no value / not needed / marginal | 26 |
| front-ran a human-owned cutover / graduation | 6 |

Approval by period, among decided plans: 28% before 2026-09-25 vs 11% after, despite `grounded_planning_enabled`, `plan_grounding_enabled` and `generator_reality_grounding_enabled` all being `true` in `maestro.production.toml`.

## 4. Current state (post proposal 155)

Production now gates evolve on gap-issue fuel: `self_health.evolve_with_fuel` and `evolution_fuel.select_evolution_fuel`, deployed in #4693 on 2026-10-14, with `reflect` deleted. Because `gap_opens` is empty, no mint has run since Oct 10, and Oct 11–15 spend was $0.3–1.6 a day. This stops the dead-on-arrival burn but does not create valid plans. Three problems remain:

1. `fuel_class_of` ranks an operator-labelled `gap:maestro` issue as **class 3**, the lowest. The higher classes are detector-opened red gates (class 1, the `detect_red_main` gate owner) and `gap:capability` / `toolchain` refusal callers (class 2). The automatic fuel sources (`detect_red_main`, `detect_source_budget`) are still inward: CI health and file size.
2. The planner's context is unchanged: the self-model system prompt, the journal tail and the inward sensors. Once any gap admits a mint, the same priors shape the plan.
3. With the revenue lineage retired, nothing in the input pipeline carries external or user value.

## 5. Implications for an overhaul (evidence-backed)

1. **Make human-raised gaps the primary fuel and rank them first.** Today they are 0.3% of fuel and class 3. A gap issue Thomas has labelled should outrank detector fuel, and Thomas's diagnostic or instruction messages should be convertible into gaps.
2. **Run the refusal decision before any priced call.** About $398 (56% of propose, reflect and evolution_introspect spend) went to plans refused within 60 seconds. The proposal 155 fuel gate does this only by accident, because no fuel exists; saturation and duplicate checks should be pre-spend gates in their own right.
3. **Reset the planner's prior.** The self-model is 100% inward, and the self-generated `problem_ref` values feed rejections back in as fuel. Stop treating `rejection:*`, `sensor:*` and `audit:*` as plan fuel, and stop letting `dream` and reflection digests about minting reach the plan prompt.
4. **Cap restatements per cluster.** 43% of rows sit in clusters of size 3 or more. A content-identity key (target symbols plus files plus kind) checked against all history, not only live or recent plans, would have refused about 380 plans.
5. **Ban plan kinds with near-zero yield unless a human asked for them.** New self-refusal gates merged 12 of 374 (3%); flag flips merged 3 of 88, and flag flips front-run human-owned cutovers.
6. **Spend implementation money only on plans with a human-sourced premise.** Implementation is $35.6 per merged plan, and 11 failures came from repeatedly re-minted build-health plans.