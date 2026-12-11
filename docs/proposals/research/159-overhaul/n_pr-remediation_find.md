# PR-remediation subsystem: what stays mechanical and what a workflow can replace

## Evidence baseline (read-only, prod data frozen 2026-10-15)

**Scope size**
- About **25.5k production LOC** across 20 modules. The largest are:
  - `remediation_tracker.py` 6,094
  - `loop/pr_remediation.py` 5,608
  - `evolution_tend.py` 3,387
  - `escalation_bridge.py` 2,120
  - `audit_checks_phantom.py` 1,641
  - `pr_facts.py` 1,218
  - `settlement_record_reconciler.py` 717
  - `outcome_grounding.py` 606
  - `loop/remediation_stamps.py` 512
  - `loop/record_binds.py` 511
  - `loop/task_delivery.py` 427
  - `prompts/remediation.py` 393
  - `pr_owed_act.py` 370
  - `session_landing.py` 317
  - `outcome_authority.py` 289
  - `red_root.py` 280
  - `pr_remediation_state.py` 264
  - `loop/owed_act_binding.py` 259
  - `ci_diagnosis.py` 255
  - `standdown_validity.py` 243
- About **60k test LOC**. Matching test files total 63.6k; minus the unrelated `test_sdk_orphan_tasks`, `test_attend_phase` and `test_cutover_flag_collapse`, that leaves about 60.6k. The largest are `test_agent_remediation` 3,418, `test_escalation_bridge` 3,166, `test_loop_pr_remediation` 2,933, `test_audit_checks_phantom` 2,805, `test_pr_remediation_lap` 2,780 and `test_memory_orphaned_cures` 2,466.

**Spend**
- `task_history.jsonl` holds 34 `Remediate PR #N` laps over 21 PRs (08-25 → 10-10). The hot window has only 61 tasks and there is no cold sibling in the data dir, so lap counts may be undercounted.
- `usage.jsonl` iterations carrying those task_ids total **$371.91 over 30 laps**: median **$9.79 per lap**, max $38.47. That is about 8% of the $4,656 lifetime metered spend.
- `cost_samples.jsonl` has no `remediation` caller. Laps bill as `planner` + `execute_step` ($703 lifetime).
- The prompt is the main cost driver. The median remediation **goal is 21.6k chars**, mostly the `merge_truth_first_preamble` and problem formatters.

**Outcomes: the core works**
- Of the 21 remediated PRs, **20 merged and 1 closed** (`settled_verdicts.jsonl`).
- **Push delivered on 33 of 34 laps.**
- 33 laps recorded `partial` and 2 `success`. That is by design: `decide_outcome` returns success only when the PR has landed, and merge is Thomas's act.
- That is 1.6 laps per PR.

**Value of the guard layers: close to zero measured**
- `gate_activations` `mechanical_outcome_authority`: **33 of 33 `agree`**. The narrated verdict never diverged from the mechanical one.
- `[fetch-missing]` / `[fork-missing]`: **0 occurrences** in `task_history`, `events` or `messages`. They appear only in the journal (9 and 8 times, as the model's own inner thought).
- `tend_cooldown_skip`: 1 row, and it was `diverged` (cooldown blocked a PR that `pr_owed_act` read as `code-owed`).

**Latches, handoffs and messages**
- `green_ready_handoff`: 7 rows, last 09-18.
- `stand_down_verdicts.jsonl`: 7 latches, all released, last 09-23.
- `deed_ledger.jsonl`: 7 handoff deeds.
- `escalation_handoffs.json`, `pr_ledger.json` and `remediation_tracker.json` are all empty.
- `messages.jsonl` has 14 "Handoff — PR #N…" messages. On 09-17 Maestro had to explain them to Thomas as **"the unsolicited MR/PR status messages"**.

**Sensors and audit findings**
- `sensor_readings.jsonl` holds 2,260 rows: UNLANDED-REMEDIATION 834 (174 crossed), OWNED-NET-DELTA 834 (147 crossed), FORCED-QUIET-RATIO 592 (all 592 crossed). They feed contemplate prompts only.
- `audit_history` has 254 `orphaned_cure` findings and 25 `reconcile_near_miss` findings.

**Self-reference cost (the strongest signal)**
- **43.6% of all journal entries** (5,939 of 13,634) discuss this machinery: costume, stand-down, handoff, merge-truth, fork, salvage, owed-act, PR #N. The journal tail feeds planning prompts.
- **263 of 895 minted plans (29%)** targeted remediation machinery: 164 obsolete, 82 rejected, **15 merged** (43% of all 35 merges).
- So the remediation scaffolding is mainly its own evolution fuel. Its efficacy is not the problem.

**Production flag state**
- On: `prestamp_merge_truth_gate_enabled`, `refutable_standdown_enabled`, `cooldown_signature_keying_enabled`, `owed_act_binding_enabled`.
- Off: `tend_main_merge_enabled` (so the Tend catch-up merge arm is dead in prod), `session_landing_enabled`, `ci_pending_green_handoff_enabled`, `mergeable_merge_request_enabled`, `frame_discharge_bind_enabled`.

## The principle applied here

A remediation lap today is one `run()` (planner + 5–7 `execute_step`s) driven by a 21k-char prompt. That prompt tells the LLM to run `git fetch`, `--is-ancestor` and `rev-parse` itself and then narrate a status word. Nine layers of code then check whether that narration was honest:
- the fetch-truth and obligation-fork markers;
- `gate_remediation_verdict`;
- the push-truth claim scrub;
- the CI-failing red-read bind;
- the costume cap;
- the costume-signature dequeue gate;
- `classify_directive_response`;
- the handoff-relapse sensor;
- the forced-quiet sensor.

All of this compensates for one unreliable call being asked to be its own git oracle.

A workflow inverts this:
1. The deterministic owners compute the facts first.
2. The LLM gets them as a fenced fact block.
3. Read-only lenses diagnose.
4. One action-gated node edits.
5. An independent node verifies.
6. Mechanical code lands the result and stamps the outcome.

The LLM never emits a status word, so nothing has to police one.

**Required engine extension, which conflicts with the plan's line "Not used for implementation or remediation".** The new requirement overrides that line. `workflow.py` needs a `gated_write` node kind, with these limits:
- at most one per run, and sequential after the fan-out join;
- built through the existing `run()`/executor session with `make_task_tool_hooks` scoped to the PR branch;
- registered as a new `CALL_POLICIES` caller (e.g. `remediate_fix`) with a `REPO_MUTATING` surface, so `validate_action_gate_coverage` and `tool_surface.resolve_call_options` cover it.

Every other node stays read-only.

## Proposed workflow: `remediate_pr` (in `maestro/planning/` or a sibling `maestro/workflows/`)

| Stage | Cost | Mechanism | Retires |
|---|---|---|---|
| **R0 Admit** | zero | `is_pr_settled` → `classify_pr_owed_act`.<br>`wait-ci` → hold (existing `gate_ci_pending_hold`, mechanical).<br>`handoff-ready` → **H**.<br>`external-blocked` → no-op.<br>`code-owed` → R1.<br>Run budget keyed `(pr, head_sha)`: ≤2 runs per head, `pr_remediation_lap_budget` 6 cumulative → H with close offer. | Dequeue gates stood-down, merge-block, ready, branch-resolved/costume-signature and repetition; `RemediationTracker` no-op ladder; `max_attempts_per_head`; Tend conflict/quality-fix cooldown and backoff signatures; `max_consecutive_remediation` |
| **R1 Facts** | zero | Gathers:<br>• preflight sync to origin head<br>• `observe_pr_staleness` and merge-tree conflicts<br>• HEAD vs `origin/<branch>` fork<br>• `ci_diagnosis` failing checks and log extract<br>• `red_root.diagnose_red_root` (OWN vs INHERITED)<br>• unaddressed AI threads and overflow, through `mark_untrusted`<br>Emits a `RemediationFacts` dataclass. | `merge_truth_first_preamble` prose; fetch-truth and obligation-fork ledgers |
| **R2 Diagnose** (`fan_out`, width 2) | 0–2 calls, review tier | Conditional lenses, each with read-only `tree` + evidence tools:<br>**Lc** conflict, only if merge-tree conflicts.<br>**Lr** CI root cause, only if OWN red.<br>**Lt** thread findings: valid / invalid / already-fixed, per thread.<br>Output: `Diagnosis{blocker, findings[{claim, citation, fix}], thread_dispositions[]}`; `verify_citations` drops unresolvable claims. | Problem formatters and `_compose_pr_remediation_prompt` |
| **R3 Fix** | 1 gated call, implementation tier | One executor session on the PR branch. Input: facts + verified diagnoses. Schema: `{edits_made, thread_replies[{id, text}], no_change_reason}`, with **no outcome word**. | Narrated verdict and `result_summary` parsing |
| **R4 Verify** | zero, plus ≤1 call | Mechanical: ruff→mypy via `red_root`, non-empty diff, merge-tree clean.<br>Priced fresh-context verifier only when replies claim "addressed": does the diff fix finding X, with a cited hunk. | Push-truth scrub, CI-failing bind, `classify_directive_response` |
| **R5 Land** | zero | `session_landing` (graduated): commit and push gate-clean edits, rewind on OWN red, hold on INHERITED. Then `verify_push_advanced_remote_head`, thread-reply delivery, `resolve_review_thread` (loop stays the sole resolver), and `outcome_authority.decide_outcome`. | `_push_owned_branch` / `_land_uncommitted_owned_edit` / `_push_committed_unpushed_owned_head` duplicates; `resolve_push_delivery_marker` costume arm |
| **H Handoff** | zero | One `deliver_handoff` per `(pr, head_sha)`, latched in the stand-down ledger and auto-released on a new head. | Reality-refutation, claimed-escalation, unwinnable-race, retirement and refutation-withdrawal/capped messages; `standdown_validity` + `prune_refuted_standdowns` |

**Clamp:** `budget_usd = 6.0`, `max_calls = 5`, `width = 2`. Typed `BUDGET`/`CALLS`/`THROTTLE` halts record `partial [halt:<kind>]`.

**Target:** at most $6 per lap (median today $9.79), laps per merged PR ≤1.6, push-delivered ≥33/34, and ≤1 handoff message per head.

## Component verdicts

**KEEP-MECHANICAL: truth and safety owners (about 4.3k LOC)**
- **`pr_facts.py`**: `observe_pr_merge_truth`, `observe_pr_staleness`, `verify_push_advanced_remote_head`, `observe_pr_readiness`, `select_live_plans`. These own merge truth, push truth and staleness, and become R0/R1's fact source.
- **`ci_diagnosis.py`**: CI-truth chokepoint.
- **`red_root.py`**: a deterministic gate run on the PR head. Its OWN/INHERITED split is a fact, not a judgment.
- **`outcome_authority.decide_outcome`**: success only when landed. Its `bind_delivery_claim_to_push_truth` regex arm is replaced, because the R3 schema carries no claim to scrub.
- **`pr_owed_act.py`** plus `classify_blocker_ownership` / `classify_owned_blocker` / `classify_merge_block` / `classify_host_pr_terminal` (about 450 LOC inside `remediation_tracker`): the R0 router. The owed-act chokepoint AST guard is kept.
- **`pr_facts.assess_pr_salvage`**: pure over facts, and the sole AST-pinned give-up veto. Keep it. Its callers shrink to H and the lap-budget terminal.
- **`coerce_verdict_to_settled_on_merge`** (about 140 LOC): the merge-truth verdict-binding invariant.
- **`session_landing.py`**: promote from flag-off to the R5 land door, and delete the about 720 LOC of parallel push actuators in `loop/pr_remediation.py` (lines 4440–5166).
- **Stand-down ledger storage** (`StandDownVerdict` / `JsonlStandDownVerdictLedger`, about 510 LOC): keep as the single `(pr, head)` latch.

**KEEP-AS-IS: mechanical Tend core**
- `tend_evolution_prs` / `_tend_single_pr` routing, `_reconcile_orphan_branches`, reminders, the CI-gated ready-for-review ping, and preflight sync (`PrRemediationController.preflight`).
- Merged, landed and host-closed dequeue gates (about 300 LOC). These are zero-cost evictions over facts.
- `settlement_record_reconciler` and `settled_verdicts`: a merge-oracle cache with 1,174 reconciliation rows. Shrink it as PR-keyed stores retire.
- Overflow-finding parsing in `evolution_tend.py` (about 330 LOC): it parses the review bot's structured block deterministically.

**REPLACE-BY-WORKFLOW (`remediate_pr`)**
- `prompts/remediation.py` (393) and `loop/pr_remediation.py` problem formatters and prompt composer (about 800).
- `gate_remediation_verdict` plus the fetch-truth and obligation-fork ledgers and recorders (about 870). Evidence: 0 fires, and the facts move into R1.
- `_record_remediation_outcome` (about 350).
- `loop/record_binds.py` narrative binds (about 400 of 511: claim scrub, honest framing, mergeable flip, costume cap).
- `outcome_grounding.py` `_scrub_resolution_keywords`, `bind_ci_failing_verdict_to_red_read` and `bind_costume_discharge_to_partial` (about 300).
- `remediation_stamps` verdict-fetch floor (about 150).
- Dequeue ladders: stood-down, merge-block, ready, branch-resolved and costume-signature gates, plus the green-handoff arm (about 1.3k).
- `RemediationTracker` no-op ladder (about 380).
- Tend cooldown signature and backoff (about 350; evidence: 1 activation, `diverged`).
- `_escalate_stuck_pr`, the streak cap, `_mechanical_standdown_verdict` / `_dispose_mechanical_standdown`, owned-act drought and `_preempt_yielded_slot_with_owned_prune` (about 600).
- The `escalation_bridge` message zoo (about 1.0k of 2,120). Evidence: 14 handoff messages, which Thomas called unsolicited.
- `standdown_validity.py` and `prune_refuted_standdowns` (about 420; 9 refutation messages).

**RETIRE: accreted sensors, no workflow needed (about 3.5k LOC)**
- `remediation_tracker` measure/format families: unlanded remediations, no-progress laps, greenness stall, churn, readmission rate, handoff relapse, forced-vs-chosen quiet, lap delivery, standdown production, base-advance and unwinnable races, confirmed landing rate, refusal profile, live-plan collisions, owed-act divergence. About 2.9k LOC.
- The UNLANDED-REMEDIATION, OWNED-NET-DELTA and FORCED-QUIET-RATIO sensors: they fire into contemplate only, and FORCED-QUIET-RATIO crossed on 100% of 592 readings, so it carries no information.
- The `check_forced_read_directive` and `check_readmission_construction_directive` bridges.
- The `orphaned_cure` audit rule and `Memory.sweep_orphaned_cures` (254 findings). The R0 lap budget makes these redundant.
- `owned-acts`: keep it as a CLI read only if Thomas uses it.

These retirements also starve the self-referential mint fuel: 29% of plans and 43.6% of journal entries.

## Invariants touched and risks

**CLAUDE.md lines that must change in the same PRs**
- "Human-in-the-loop evolution": a new gated caller and the engine's write node.
- "Main-phase SDK calls must be session-attached": the engine goes through `single_use_call`, and the write node through `run()`'s session.
- The "Salvage oracle", "Owed-act chokepoint" and "Stand-down writers" lines, and their AST guards in `tests/test_structural_guards.py`.
- "Fetch-before-word gate", "Record-time outcome binds", "Remediation prompt prepends…", "Post-session landing actuator", "§5-push delivery-truth", and the Dequeue gate chain line.

**Risks**
1. **Engine write node (high).** It must be impossible for a read-only lens to receive the write surface. Pin this with a test that every non-`gated_write` node resolves `tools ⊆ read-only`, and that `validate_action_gate_coverage` covers `remediate_fix`.
2. **Freeze ordering.** The plan keeps Tend and remediation live through W-A..W-C. Ship `remediate_pr` behind a flag after W-C, with the current lap as rollback. Do not collapse the old path until burn-in.
3. **Thin replay corpus.** There are only 34 laps over 21 PRs. Graduate on live-suite row B3 plus calendar burn-in. Metrics:
   - $/lap
   - laps per merged PR
   - push-delivered rate
   - handoff messages per head
   - zero OWN-red pushes
4. **The core works today.** The 20/21 merge rate must not regress. The win is about 15k prod LOC and about 35k test LOC retired, roughly 40% less spend per lap, and the removal of a self-feeding mint topic. Remediation efficacy is not the problem being fixed.

## Candidate table

| Component | Verdict | Prod LOC | Test LOC (approx) | Spend / value evidence | Risk |
|---|---|---|---|---|---|
| `pr_facts` (merge truth, staleness, push-advance, readiness, `assess_pr_salvage`) | KEEP-MECHANICAL | 1,218 | 860 | sole truth door; salvage is the AST-pinned veto | — |
| `ci_diagnosis` | KEEP-MECHANICAL | 255 | 268 | CI-truth chokepoint | — |
| `red_root` | KEEP-MECHANICAL (R1 input) | 280 | 1,566 | OWN/INHERITED fact | low |
| `outcome_authority.decide_outcome` | KEEP-MECHANICAL | ~200 | 768 | 33/33 agree, authority stays | low |
| `pr_owed_act` + ownership classifiers | KEEP-MECHANICAL (R0 router) | ~820 | ~1,700 | single owed-act owner | low |
| `session_landing` | KEEP-MECHANICAL, graduate as R5 | 317 | 775 | flag off today | med |
| Stand-down ledger store, `coerce_verdict_to_settled_on_merge` | KEEP-MECHANICAL | ~650 | ~1,500 | 7 latches, all released | low |
| Tend core, preflight, merged/landed/host-closed gates, settlement reconciler | KEEP-AS-IS | ~4,500 | ~12,000 | 20/21 merged | — |
| Remediation preamble + prompt composer + formatters | REPLACE (R1 facts + R2 lenses) | ~1,190 | ~1,500 | 21.6k-char goals; $9.79/lap median | med |
| `gate_remediation_verdict` + fetch-truth / fork ledgers | REPLACE (R1) | ~870 | ~2,500 | 0 fires in ledgers | low |
| `_record_remediation_outcome`, `record_binds` narrative binds, `outcome_grounding` regex binds, stamps floor | REPLACE (R3 schema + R4 verify) | ~1,200 | ~4,000 | no divergence ever measured | med |
| Dequeue ladders (stood-down, merge-block, ready, branch-resolved, costume, green handoff), no-op tracker, Tend cooldown signatures | REPLACE (R0 budget per `(pr, head)`) | ~2,030 | ~7,000 | `tend_cooldown_skip` 1 row, diverged | med |
| Escalate-stuck, mechanical stand-down, drought, preempt | REPLACE (R0 lap budget → H) | ~600 | ~3,000 | 7 stand-downs lifetime | med |
| `escalation_bridge` message zoo + `standdown_validity` + refutation release | REPLACE (H: one handoff per head) | ~1,420 | ~3,400 | 14 handoffs called "unsolicited"; 9 refutation messages | low |
| `remediation_tracker` sensors + directive bridges + 3 sensors | RETIRE | ~2,900 | ~9,000 | 2,260 readings, contemplate-only; FORCED-QUIET crossed 100% | low |
| `orphaned_cure` rule + sweep | RETIRE (covered by lap budget) | ~600 | ~2,600 | 254 findings, 1 sidecar entry | low |
| **Total replaced or retired** | | **~10.8k** (plus about 4k of delegators, rule wiring and state) | **~33k** | ~29% of mints and 43.6% of journal entries are about this machinery | |