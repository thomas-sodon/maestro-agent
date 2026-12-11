# 159: Holistic Overhaul — Valid Evolution Plans on a Dynamic-Workflow Core

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | in-progress |
| **Affects** | umbrella only — the code lives in the family docs 160–175; this doc owns the definition of a valid plan, the gate table, the lane rules, the wave/lane map and the invariant checklist |
| **Depends on** | none |
| **Derived from** | the research archive under `docs/proposals/research/159-overhaul/` (rejection evidence `r_*`, planning synthesis `synth.md` / `critique.md`, engine `w_*`, live suite and tokens `t_*`, multi-step and lifecycle `m_*`, dev tooling `s_*`, non-planning sweep `n_*`, final critique `fc_*`) |

This is the umbrella of the proposal family **159–175**. It is docs-only: it
carries the measured context, the decisions, the target architecture, the
definition of a valid plan (V1–V9), the gate table, the lane rules, the
wave/lane map and the invariant checklist that every lane review cites. Each
family doc owns its own steps; this doc owns none beyond its own reconciliation.

It supersedes the plan-door pieces of proposals
[114](114-plan-premise-grounding.md), [118](118-multi-pr-evolution-proposals.md),
[120](120-govern-plan-generator.md), [136](136-ground-generator-in-tree.md) and
[143](143-grounded-planning.md); their remaining burn-in and decommission work is
absorbed by 163–167 and 175.

## Description

Maestro mints plans a human mostly rejects, and the scaffolding built around
single LLM calls has outgrown the work it polices. The overhaul replaces every
LLM-judgment path with one workflow engine — facts first, read-only lenses,
mechanically verified citations, at most one action-gated stage — while the
deterministic truth and safety owners stay mechanical.

The end state is a smaller Maestro: plans Thomas would approve and *no plan*
when none is valid; multi-PR proposals as a first-class kind of plan; a feature
lifecycle in which Maestro proposes promoting or retiring a flag after a typed
observation; a replay harness and a live e2e suite that prove the behaviour;
runtime tokens cut and roughly 30k production LOC removed.

### Measured context (frozen 2026-10-15, read-only production ledgers)

**Plans are invalid.**

- 895 plans minted 08-16 → 10-10: 35 merged, 190 rejected, 655 obsolete, 11 failed, 2 blocked, 2 pending.
- Accept rate among human-decided plans fell from 24% (August) to **11.7% from September on** — 7.6 rejection essays per merge.
- **90% of rejections (171/190) cite a fact checkable at mint time.**

  | Ground | Rejections |
  |---|---|
  | False or stale premise | 94 |
  | Already shipped | 90 |
  | Re-mint of a rejected lineage | 87 |
  | Wrong module or symbol | 42 |
  | Front-runs a human cutover | 15 |

- One flag flip, `pre_mint_generation_gate_enabled`, was minted about 72 times.

**The guards don't measure validity.** 0 of 59 human-labelled duplicates reached
the Jaccard threshold; all 107 rejected plans carrying a grounding probe had
passed it; 503 saturation refusals came after the priced call. Plan gating is
about 5.2k LOC plus about 17.5k LOC of tests.

**The loop feeds on itself.** About 99% of plans target Maestro's own machinery;
all 10 `identity_statements` point inward; 29% of plans target PR-remediation
machinery; 36–44% of journal entries discuss remediation or reflection.

**Scaffolding around single LLM calls.** Remediation lineage is about 25.5k
production LOC; nine layers police one call's narrated status word, yet the
mechanical outcome authority agreed 33 of 33 times and `[fetch-missing]` fired 0
times. Reflection and consciousness machinery is about 14k LOC, cost $1,306
lifetime, has been paused since 10-10, and calibration was 11% accurate.
Publication has made 0 publishes. Self-directed task generation has been off
since 08-18.

**Cost.** Fresh-session floor 21.7k tokens, about 13–14k of it CLAUDE.md
(`setting_sources` unset); cold cache writes about $19–27 a day; $29.5 of mint
spend per accepted plan; the curator ran 2,049 times and returned "keep" 72% of
the time.

**Wired but unused.** Multi-PR proposals (118) are off and have never run, and a
closed-but-unmerged slice PR advances the chain. The flag lifecycle (47
experimental, 10 cutover, 32 canaries) has prose criteria and no evaluator;
about 30 horizons fall due by 12-31. Proposal 155's fuel-gated `evolve` mints
nothing because `operator_github_logins = []`.

**What works.** Plans with reviewer feedback merged 5 of 6 times; corrective
plans touching 1–3 files merge; remediation's mechanical core landed 20 of 21
PRs; the truth and safety owners are sound.

### Decisions locked with Thomas

| Topic | Decision |
|---|---|
| Scope | Holistic overhaul and refactor of this repo, in place: planning plus every non-planning subsystem a dynamic workflow can replace. |
| Layout | Engine in `maestro/workflows/engine.py` and `maestro/workflows/citations.py`; planning workflows and their modules in `maestro/planning/`; other workflows in `maestro/workflows/<name>.py`; hot top-level files get thin wiring only. |
| Freeze | From W-A the production overlay sets `evolve_every = 0`, `curate_enabled = false` and `implementation_enabled = false` (lane a0) until the G-C gate. Tend and remediation of open PRs keep running. Lifted by the G-C flip on 2026-12-02. |
| Fuel | `operator_github_logins = ["thomas-sodon"]`; b1 verifies the configured repo owner is `thomas-sodon`. Classes: 1 red `maestro:gate`; 2 operator-labelled or operator-opened gap; 3 observation-due; 4 detector unless operator-labelled. Observation fuel is capped at 1 live lifecycle mint. |
| Operator trust | "Holder of Thomas's GitHub token". Dev workflow agents hold that token too, so they are mechanically denied adding `gap:*` labels and posting live-check marker comments (JS LANE pre-flight plus a PreToolUse hook in the untracked `.claude/settings.local.json`). |
| Planner and critic framing | `OBJECTIVE_PROMPT` only, no self-model — a scoped exception to "Identity context", pinned in a test. CLAUDE.md still arrives through `setting_sources=["project"]`. |
| WIP | At most 2 live mints; a proposal takes 1 slot while any slice is live; red-gate fuel takes a slot but may exceed the cap by 1. Implementation keeps `max_open_evolution_prs`. |
| Multi-step plans | On and integrated, minted only through the mint workflow. |
| Feature lifecycle | Maestro may propose promote / retire / collapse / rollback for any flag with a typed observation contract, except `OVERHAUL_FLAGS` and `SAFETY_FLAGS` (verdict rows only). Thomas approves every change. |
| Curation | Trigger-only: overlap with recent changes, age, slice promotion, or Thomas's feedback. Never on a cadence. |
| Retirements | Reflection, self-model prose and consciousness (replaced by on-demand `operational_review`); artifact review and publication; self-directed task generation. |
| Live e2e suite | Production default model; VCS, host, notifier and network faked. Runs only during large refactors and at wave gates — never in CI or the default pytest run. |
| Tokens | Maestro runtime spend only. |
| Dev execution | Through the `.claude/workflows` engines, upgraded first in W-0, in waves of parallel lane chains. |

### Target architecture

**Layer 1 — deterministic truth and safety owners (kept; never an LLM's job).**
Git and host facts (`is_pr_settled`, `ci_diagnosis`, `red_root`,
`pr_facts.verify_push_advanced_remote_head`, `observe_pr_staleness`); PR
disposition (`assess_pr_salvage`, `classify_pr_owed_act`,
`classify_blocker_ownership` / `classify_owned_blocker`,
`resolve_push_delivery_marker`, `outcome_authority.decide_outcome`,
`coerce_verdict_to_settled_on_merge`); gating and approval (`tool_gating` /
`make_task_tool_hooks`, `update_plan_status(expect_content_hash)`); taint and
persistence (`taint`, `file_lock` / `atomic_write`); gate machinery (the gate
lease, `gate_observation`, `gate_environment`, `_convergence_terminal`,
`classify_attempt`, `_attribute_review`); cost metering. Lane i0 re-homes the
Layer-1 owners living in `remediation_tracker` to a new `maestro/pr_ownership.py`
before any remediation deletion (proposal 171).

**Layer 2 — the workflow engine (`maestro/workflows/`, proposal 161).** Plain
Python over `call_policy.single_use_call` (SDK `agents=` and CLI-driven
workflows were rejected: the shell gate denies the former and both bypass
metering). `fan_out(nodes, width)`, two-pass joins with `_TRANSIENT_SDK_CATEGORIES`
classification, `WorkflowRun` typed halts `BUDGET | CALLS | THROTTLE`,
`WorkflowSeam` protocol plus fake, `QueryUsage.run_label`, the `"workflow_node"`
taint kind, and `citations.verify_citations` returning `VERIFIED`, `UNVERIFIED`
(counts as KEEP) or `VERIFIER_ERROR` (fail loud). Engine nodes are read-only;
the single mutating stage is an injected callback wired in `agent.py`; LLM nodes
only add findings with verified citations; every new caller registers in
`CALL_POLICIES`, `EFFORT_TIERS` and `CALLER_GROUPS` in its own lane; every new
prompt input carries a load-bearing cap.

**Layer 3 — the workflows.**

| Workflow | Where | Replaces | Proposal |
|---|---|---|---|
| `mint` | `maestro/planning/plan_workflow.py` | single-call `propose_plan` plus about 12 post-hoc door arms | 163 |
| `revise` | `maestro/planning/` | the curator cadence and ungrounded rewrites | 166 |
| refresh detector ($0) | `maestro/planning/plan_refresh.py` | round-robin `select_curation_target` | 163 |
| proposal chains | `maestro/planning/` plus `loop/implementation.py` wiring | forked `propose_plan_chain`, `_slice_scope_rejected_plan` | 167 |
| lifecycle observer ($0) | `maestro/planning/observation.py` | prose canary criteria, the inert `audit-flags` | 168 |
| `implement_review` | `maestro/workflows/implement_review.py` | the `self_review` / `auto_fix` loop | 172 |
| `remediate_pr` | `maestro/workflows/remediate_pr.py` | the remediation prompt plus nine narration-policing layers | 171 |
| `answer` | `maestro/workflows/answer.py` | questions going through full `run()` with Bash | 174 |
| `operational_review` | `maestro/workflows/operational_review.py` | contemplation, sensors, self-claim audit rules | 170 |
| `review_pr` (CI) | `maestro_review/workflow.py` (vendored engine + verifier) | single-call `maestro_review.review()` | 173 |

Naming: mint stages `M0`–`M6`; critics `K1`–`K3`; remediation `R0`–`R5`;
`review_pr` `P0`–`P4`; live scenarios carry an `L-` prefix.

## V1–V9

The definition of a valid plan. **Pre-spend** means before any priced node;
**draft** means before `notify_plan_for_review`. A refusal calls the reversible
`mark_plan_obsolete` with `[invalid:V<n>:<detail>]` and writes exactly one
`gate_activations.jsonl` row.

| # | Criterion | Owner | Stage |
|---|---|---|---|
| V1 | Closes exactly one trusted `gap:*` issue | `evolution_fuel.select_evolution_fuel` and its trust check; `pin_gap_plan` | pre-spend |
| V2 | Reviewable WIP: at most 2 live mints (1 slot per proposal; red gate may exceed by 1), 1 per gap, within `max_plans_per_gap` | `planning/plan_admission.admit_mint`, replacing the `pending_gap_plan` fuel skip | pre-spend |
| V3 | Not a re-mint of a closed lineage; an open lineage needs an `answers_prior[]` entry per prior id; an operator label counts as an invitation | `planning/plan_lineage` | pre-spend + draft |
| V4 | Every `edits[]` path exists (or is a `create` colliding with nothing in a virtual tree including predecessor slices' creates); every symbol resolves to its file; `existing_owner` resolves or is `none`; a deleted symbol still referenced by an unlisted code or test file is `[invalid:V4:unlisted-reference:…]`, and one still named at an undeclared site (a test function or method) of a listed `tests/` file is `[invalid:V4:unlisted-site:<word>@<n> unlisted:<path::enclosing>,…]` | `planning/plan_validity.check_targets` / `check_references` (sites from `planning/reference_sweep.enclosing_sites` / `site_covered`) | draft |
| V5 | At most 3 non-test, non-doc files per slice. Flag clause: an edit to a manifested flag's default, registry entry or effective TOML key is admissible only via (i)–(iv) below, else `[invalid:V5:flag]`; no edit to a `Config` default the overlay already sets unless the same diff removes the overlay line; new default-off flags are allowed; `required_edits` paths don't count | `plan_validity.check_shape` | draft |
| V6 | 1–10 criteria, at least one `verify_ref`, and every `verify_ref` resolves (an existing test, a draft edit naming it, a whole-file or owning-class create, or a predecessor slice); each unresolved ref is its own `[invalid:V6:verify-ref:<ref>]`; a ref shared by two or more criteria is one `[invalid:V6:verify-ref-duplicate:<ref>]` (refused, never de-duplicated, since `verify_refs` stays parallel to the criteria); no placeholder; `check_plan_scope` passes; a proposal adding a `Config` bool carries an observation contract | `plan_validity.check_criteria` / `check_proposal` | draft |
| V7 | Honest abstention: `decision: "no_plan"`, never a plan-shaped decline | flat author schema | draft |
| V8 | True premise, not already shipped, sound mechanism, consistent with settled direction | critic panel | draft |
| V9 | The human decides | `update_plan_status(expect_content_hash)` | human |

**V5 flag-clause admissions.** (i) observation-due fuel with a matching
`observation_ref` and verb; (ii) the decide slice of an approved proposal,
re-checked at promotion; (iii) operator fuel naming the flag; (iv) a `rollout`
slice of the same approved proposal whose earlier slice introduced the flag.

**Hash binding.** Canonical `edits[]`, `verify_ref`s, `decomposition_hash` (head
slice only) and `observation_ref` are appended to `compute_plan_content_hash`
only when non-null, so historical hashes stay stable; all are rendered in
`compose_review_message`, so an approval binds what V4–V6 checked.

## Relevant Findings

- `maestro/evolution.py` (`propose_plan`, `propose_plan_chain`, `curate_pending_plans`) — single priced calls whose output is refused post-hoc by the submission door; the door is the measured failure.
- `maestro/evolution_submission.py` (`submit_for_review`) — the Jaccard restatement, saturation and grounding arms that measured 0 of 59 duplicates and passed all 107 probed rejections.
- `maestro/evolution_fuel.py` (`select_evolution_fuel`, `classify_gap_trust`) — the fuel owner whose trust list is empty in production, so V1 never admits.
- `maestro/flag_lifecycle.py` (`EXPERIMENTAL_FLAGS`, `CUTOVER_FLAGS`) — registries with prose criteria and no evaluator; proposal 168 attaches typed contracts.
- `maestro/call_policy.py` (`single_use_call`, `CALL_POLICIES`) — the seam the engine composes over.
- `tests/structural_guards.py` (`RETIRED_CONCEPTS`, `RETIRED_GUARDS`) — the registries every deletion lane extends.

## Implementation Plan

This umbrella carries no code steps; each family doc owns its steps. The family:

| # | Proposal | Lanes |
|---|---|---|
| [160](160-measurement-replay-live-harness.md) | Measurement, replay and the live harness (incl. T0) | a0, a2, a4 |
| [161](161-workflow-engine-and-citations.md) | Workflow engine and citations | a3, a5 |
| [162](162-refuel-and-reframe.md) | Refuel and reframe (incl. T1) | b1–b3 |
| [163](163-mint-workflow-v1.md) | Mint workflow v1: validator, abstention, refresh, lenses | c1, c4 |
| [164](164-plan-lineage.md) | Lineage | c2 |
| [165](165-mint-admission.md) | Admission | c3 |
| [166](166-critics-evidence-revise.md) | Critics, evidence tools, `revise` (T4) | a6, d1–d4 |
| [167](167-multi-step-proposals.md) | Multi-step proposals | a8, e1 |
| [168](168-feature-lifecycle-observation.md) | Feature lifecycle | e2, e3 |
| [169](169-retirements-w-r.md) | Retirements (W-R) | r0, r2a, r2–r5 |
| [170](170-selfmodel-split-operational-review.md) | `SelfModel` split and `operational_review` | r1, r6 |
| [171](171-remediate-pr-workflow.md) | `remediate_pr` and the `pr_ownership` re-home | i0, i2 |
| [172](172-implement-review-workflow.md) | `implement_review` (T6) | i1 |
| [173](173-review-pr-workflow.md) | `review_pr` | i4 |
| [174](174-answer-workflow.md) | `answer` | i5 |
| [175](175-legacy-deletion-verdict-loop.md) | Legacy deletion (W-J), verdict loop, T5/T7 | W-J, g1–g4 |

1. [ ] **Record each gate's opening and its counts.** `docs/proposals/core/159-overhaul-valid-plans-on-workflow-core.md` — when a gate's opening event happens, the main session records it in the gate table: the merge commit, and the first production loop iteration on a tree that contains it, with its UTC time. It then keeps the gate's tallies in the gate evidence as they accrue: each count against its minimum, each tripwire, and the iterations spent against the deadline. Finally it records the closing (the iteration and time at which the last minimum was met with every tripwire at zero), or the INCONCLUSIVE or RETIRE verdict ([Gate observations](#gate-observations)). At G-R's opening it also freezes the ERROR/WARNING class baseline and the legacy-carry log count into the evidence. After G-C it re-measures the iterations-per-day rate the deadlines assume.
   - *Files:* this doc.
   - *Depends on:* none.
   - *Acceptance:* (unit) every gate row whose wave has started carries, in the row or its Gate observations entry, its opening (merge, first iteration, UTC time) and either its closing or its current met and unmet counts; the observation-less gates (G-0, G-A) carry the merges and dates on which their replay and live rows passed instead; no row makes a calendar date a pass condition; docs tests pass.
   - *Deletes:* none.
   - *LOC:* 0 production.

### Gate table

No gate passes because time has elapsed. A gate **opens** when its wave's last lane is running in production, unless its row names another opening event (G-B: the first W-B lane's deploy; G-C: the flip; G-D and G-I: the shadow flip; G-J: its component's G-I close). Its row records that merge and the first production loop iteration on a tree that contains it (`lifecycle.json` `iteration`, with its UTC time). It **closes** when every minimum in its Observation cell has been reached since that iteration, with its health conditions held and no tripwire hit across those samples. The row, or its [Gate observations](#gate-observations) entry, then records the closing iteration and time. Gates with no observation (G-0, G-A) record instead the merges and dates on which their replay and live rows passed. Days count for nothing. Under the W-A freeze (`evolve_every=0`, `curate_enabled=false`, `implementation_enabled=false` until G-C), 573 of the first 579 G-R iterations (to 2026-11-22T22:56Z) made no SDK call, so a calendar window mostly measures an idle loop.

| Gate | Opened → closed | Replay thresholds | Live rows (`--repeats 5` unless noted) | Observation (minimums since opened; deadline) | Operator acts |
|---|---|---|---|---|---|
| **G-0** | no observation; the t0 smoke passed before W-A opened (merge and date recorded by 159.1) | — | t0 smoke: `dry_run` on the W-A table; a real a1 lane; a seeded out-of-lane edit → `blocked_at_ownership` | — | dev `.claude/settings.local.json` deny hook |
| **G-A** | no observation; replay passed 2026-11-10 (#4711); live baselines recorded 2026-11-10 (#4714), 2026-11-12 (#4721) and 2026-11-18 (#4730) | `plan-eval` reproduces 11.7% ±2; leakage test passes | baseline run of tiers S and B (L-B1, L-B2, L-B9, L-B6) at k=3 → `baselines.json`; L-W0b recorded | — | before a2: a production overlay PR sets `evolve_every=0`, `curate_enabled=false`, `implementation_enabled=false`; live-suite credential (D15: Thomas's OAuth token); T0 throttle decision (D13, decided 2026-11-10) |
| **G-R** | opened at iteration 13470, 2026-11-22T02:08Z: the first production iteration on a tree through W-R's last merge, 2afeb570c (#4746, 2026-11-20T23:45Z); closed at iteration 15974, 2026-11-25T20:54Z, when the last live row passed ([G-R evidence](#gate-observations)) | — | tiers S + B (L-B1, L-B2, L-B9) vs baselines; L-B5w | ≥3 clean restart cycles, each followed by ≥10 audit fires; ≥10 `respond_to_messages` batches, ≥5 of them act requests; ≥5 operator tasks, ≥2 of them writes; ≥3 `operational_review` runs; zero tripwires; deadline 28,000 iterations | — |
| **G-B** | opened at iteration 16005, 2026-11-25T22:09:40Z: the first production iteration on a tree containing b1, `7fd5459b5` (#4768's merge, 21:51Z, which carried b1 #4767 `a0ba3b955`; the deploy agent skipped `a0ba3b955` because main had moved past it); b3 `848f34a13` (#4769) deployed 2026-11-25T22:19:40Z; operator overlay #4770 (`3ad9ea341`) merged 2026-11-25T22:29Z, deployed 2026-11-25T22:37:41Z (startup 22:38:27Z); closed at iteration 19182, 2026-11-30T12:43:24Z, when the fourth `operational_review` run posted ([G-B evidence](#gate-observations)) | — | L-S4; L-A4 on the author; no regression on callers moved to `setting_sources=[]` | b2: one `system_sha256` change per caller carrying `OBJECTIVE_PROMPT`; b3: per moved caller, `setting_sources=[]` and ≥10 cold-write samples at median ≤8k tokens (`ops_review_lens` and `ops_review_synth` pooled); ≥10 threaded batches; ≥4 `operational_review` runs; ≥3 operator tasks; b1 counted at G-C; deadline 28,000 iterations | production overlay: `operator_github_logins = ["thomas-sodon"]` |
| **G-C** | opens at the flip, once the replay thresholds and live rows pass | held-out: D ≥70%, F ≥80%, placeholder 100%, ≤3/35 merged refused; C ≥70%, E ≥60%, ≤2/35 merged flagged | L-A1 (V4–V6 only), L-A3 (L1 abstain), L-A5, L-A9(a)(c) | after the flip: ≥20 human-decided mints, ≥5 of them accepted; ≥3 class-2 operator-fuel admissions; the b2 author and deferred b3 checks; zero tripwires; deadline 60 decided mints or 14,000 iterations | at the opening: cap = 2; flip `plan_workflow`, `plan_lineage`; lift the freeze |
| **G-D** | opens when the d-lanes run with `plan_critic` in shadow | held-out A+B+D ≥70% caught, ≥90% merged passed, ≤$0.75 per plan | L-A1 KEEP, L-A2, L-A3 (K1), L-A6, L-A7, L-A8, L-A9(b), L-A4 full | shadow: ≥20 human-rejected and ≥10 human-accepted mints carrying a critic verdict; ≥10 merges for `revise`; forced end: RETIRE at $75 of critic spend, or once both minimums are met, unless `promote_if` holds; deadline 28,000 iterations | at the closing: flip `plan_critic` |
| **G-E** | opens when W-E's last lane runs in production | — | L-A10, L-A11 | mechanism graduation: ≥15 resolved verdicts, ≥10 of them PROMOTE or RETIRE, at ≥80% agreement; ≥3 proposals, ≥1 of them completed; deadline 30 resolved verdicts or 50,000 iterations | horizon-wave dossier triage |
| **G-I** | per workflow, at its own shadow flip | i1 lens replay | L-B3w(a–g), L-B4w, L-B2q, L-C1 | per workflow: `remediate_pr` ≥15 shadow laps, then ≥10 merged own PRs; `implement_review` 15 merges; `review_pr` ≥40 shadowed PRs (≥8 over 80k); `answer` ≥15 routed messages (≥5 act requests); each with its own `promote_if` and deadline | per-workflow flag flips |
| **G-J** | per deletion lane, when its component's G-I observation closes | 40-row fixture no worse | full suite | zero legacy-caller calls over the replacement's last 10 laps or merges | — |
| **G-G** | opens when W-G's last lane runs in production | targets met | full suite (for T7) | T5: ≥30 sessions per declared caller against the preceding 30; g1: ≥20 human decisions, one corpus row each; deadline 11,000 iterations | D14 |

A missed gate applies its kill criterion as a deletion lane; thresholds are never loosened.

### Gate observations

The vocabulary is proposal 168's `ObservationContract`: `min_samples`, window, `promote_if`, `retire_if`, tripwires, INCONCLUSIVE (HOLD) and RETIRE. It is written out here because the overhaul flags are exempt from contracts (`OVERHAUL_FLAGS`), and these gates do not wait for 168 to ship. The gates differ from 168 in one deliberate way: no *iteration* deadline auto-RETIREs a gate; only a sample maximum does (G-C's 60 decided mints, G-E's 30 resolved verdicts, and G-D's spend cap at its forced end).

- **Units.** Each minimum counts samples in a named unit since the opening iteration: restart cycles, operator message batches, `operational_review` runs, operator tasks, cold-write cost samples, decided mints, accepts, fuel admissions, merges, laps, reviewed PRs, routed messages.
  - A **batch** is one `respond_to_messages` call answering at least one Thomas `message_type=instruction` row. Rows whose content starts `Pre-deploy notice` are never samples.
  - Questions and act requests are counted separately, and so are read tasks and write tasks.
  - Bare loop iterations are never evidence. An idle iteration under the freeze carries no sample, so iterations serve only as the deadline clock.
- **Health, at every gate.** Health is never a sample. It is a condition held across the samples:
  - zero `events.jsonl` rows with `entry_type=milestone` and `triggered_by=crash` at or after the opening (by hand; `maestro journal` prints neither the time nor `triggered_by`);
  - zero `cost_samples.jsonl` rows from a retired caller;
  - zero new ERROR or WARNING classes across `data/logs/maestro.log*`. A class is the level field (`[ERROR]` or `[WARNING]`) plus the logger name plus the message text before its first `:` or `=`, with digit runs and hex ids replaced by `#`; a level-INFO line that quotes `[ERROR]` (the Context7 stderr banner) is not a class. Classes are compared against the baseline that 159.1 freezes into the gate evidence at G-R's opening. That baseline is the 2026-10-08..10-15 class list plus the classes introduced by code merged before the opening, reviewed by hand (among them `Early-exit output floor applied`, from 161's T0 metering). Freezing it keeps the baseline safe from log rotation.
- **Tripwires.** One hit is a missed gate (TRIPPED): the gate stays shut and its kill criterion runs as a deletion or revert lane.
- **Cadence floors.** Where a sample arrives only on a cadence, the floor is a count of that event, never a number of days: one `operational_review` per 24 hours, one restart per deploy.
- **Readers.** Each count names its reader. "By hand" means no CLI or ledger aggregates it today: the main session counts it from the named file and attaches the tally to the gate evidence. Known reader limits:
  - CLI readers run against production through `scripts/ledger_read.py <subcommand>`, and `plan-eval --record` writes only from the production checkout.
  - `maestro cost-report` reads back a number of days, so it is called with `--days` covering the opening and `--json`, then trimmed by timestamp.
  - Threading is read from `messages.jsonl` `reply_to` joined to `message_id`, because `maestro messages` prints neither.
  - SDK sidecar `.jsonl` headers carry `system_sha256`, `identity_slab_present` and `setting_sources` but no deployed sha. Per-sha reads join `started_at` to the `pre_deploy` milestones' ref timestamps.
- **Deadline.** Each gate has a maximum in loop iterations since its opening, about twice the slow end of its expected close. The clock is about 670 iterations per day of uptime under the freeze (G-R, G-B) and about 400 per day once phases run again (G-C on; 159.1 re-measures it). Throttled and maintenance ticks freeze the iteration counter, so they do not spend a deadline. Some gates also have a sample maximum. The rules:
  - At the deadline with a minimum unmet, the gate reads INCONCLUSIVE (HOLD) and stays shut. The main session reports the short count and the activity that would fill it (tasks, messages, `/review`, plan decisions, PRs, labels).
  - The operator may drive that activity for one extension of the same length. At the second deadline the gate stays shut and the wave behind it does not start.
  - Only a recorded operator decision restarts a gate after its second deadline. That decision may add samples, but it never lowers a minimum or loosens a threshold.
  - A gate never passes at a deadline.
  - A sample maximum reached with `promote_if` failing, or, for a gate without `promote_if` (G-C), reached without closing, is RETIRE: a missed gate, whose kill criterion runs.

**G-R.** Opened at iteration 13470, 2026-11-22T02:08Z. It closes when, since then:
- ≥3 clean restart cycles (`pre_deploy` → `shutdown` → `startup` milestones), each followed by ≥10 `audit_self_model` fires (`audit_history.jsonl` rows), so that a hidden consumer of a W-R deletion on the shutdown, `ensure_schema` and state-reload path surfaces on real ledgers. The cycle is the sample, not the sha: a docs-only or dependency merge exercises that path as fully as a code merge, and a deploy of new code is G-B's sample, not G-R's. The `Carried legacy loop state into loop_state.json` line appears exactly once in total, counted across `data/logs/maestro.log*` (by hand; 159.1 freezes the count).
- ≥10 batches are answered with `reply_to` set: ≥5 questions, and ≥5 act requests that each enqueued a task.
- ≥5 operator tasks complete (`task_history.jsonl` via `maestro history --json`, goals without the `Remediate PR` prefix). At least 2 are writes that changed files on the task branch (by hand). None crashes, and each non-success is traced before close.
- ≥3 `operational_review` runs (`events.jsonl` milestone `operational_review`; `maestro cost-report --by-run-label`). For each run:
  - it stays under the $3 clamp;
  - its `messages.jsonl` row records the critic's kept and dropped figures;
  - it adds zero `gap_opens` rows to `gaps.db`;
  - it makes no self-model write. No file-level witness exists for this, because `audit_self_model` also rewrites `self_model.json`, so it is checked by code inspection at each deployed sha.
- Across all of them:
  - one `system_sha256` per caller per deployed sha, with `identity_slab_present` unchanged;
  - `tests/test_retired_concepts.py` green on each deployed sha;
  - the `output_floor_applied` share over the window's `cost_samples.jsonl` rows recorded, as G-B's reference;
  - the health conditions.

Dream passes are not counted, because no ledger row or log line witnesses them since the priced digest was deleted. Under the freeze, Tend and remediation have no own PR to serve. L-B5w covers them here, and G-I's `remediate_pr` counts cover them after G-C. The deadline is 28,000 iterations.

The batches and tasks move only with operator traffic. With deliberate daily messages and a `/review` on each of three days it closes in days, at about $3 per task, $0.22 per batch and $1.36 per review. At the organic rate of about 3.5 instructions a week it needs about 3 weeks.

**G-R evidence** (159.1; tallied 2026-11-24 at iteration 15332, 1,862 of the 28,000-iteration deadline). Every minimum is met. **G-R closed** at iteration 15974, 2026-11-25T20:54Z (2,504 iterations), when the operator's tier B run passed; the live rows and the deploys after the tally are recorded at the end of this block.
- **Frozen ERROR/WARNING baseline.**
  - *The 2026-10-08..10-15 window* (`maestro.log.1`, `maestro.log`), 11 classes. Each is the level and logger `maestro`, then the text normalised as above:
    - `[ERROR]` Telegram notification transport error
    - `[ERROR]` Telegram polling error, retrying in #s
    - `[WARNING]` Chosen stand-down on PR ## voided by the PR is salvageable (SALVAGE_AND_LAND) — not persisting the stand-down verdict; the PR stays eligible for the next tend lap.
    - `[WARNING]` Evolution proposal parse failure — skipping submission
    - `[WARNING]` Failed to read check runs for #
    - `[WARNING]` Gate convergence round # (ceiling #) — failing set
    - `[WARNING]` SDK rate limit
    - `[WARNING]` SDK returned empty completion (terminal error result is_error status
    - `[WARNING]` Unexpected error during session claim (attempt #), proceeding
    - `[WARNING]` curate_pending_plans
    - `[WARNING]` validate_success_criteria filtered out all # acceptance criteria as vacuous; none survived
  - *Added by hand review*, all `[WARNING]`, from code merged before the opening:
    - Early-exit output floor applied (161 T0);
    - Telegram polling rate-limited, retrying in #s (429 transient, 2026-09-27);
    - Failed to read PR mergedAt, and Failed to check PR closed status (`vcs.py`, which the task preflight reaches when a goal cites an issue number, #4761);
    - tool_gating denied Bash command (branches (the action gate refusing a task's evolve-branch push, #4759);
    - Failed to send response to Thomas via Telegram (`MaestroAgent._respond_to_messages`'s `_notify_best_effort` failure line, from #391; it first logged on 2026-11-26 during G-B, on the same `httpx.ConnectError` as the baseline `[ERROR]` Telegram notification transport error; Thomas added it on 2026-11-30).
  - Every class logged since the opening is in this baseline.
  - The `Carried legacy loop state into loop_state.json` line appears once across `maestro.log*`.
- **Restart cycles: 3.** Each counts the audit fires before the next startup.
  - 2026-11-22T05:38Z, 23 fires (`999df0e71`);
  - 2026-11-22T18:07Z, 65 fires (`b6c2e7ef7`);
  - 2026-11-23T22:14Z, 42 fires (`cafb468cb`).
  - Four further cycles ran clean but were followed by fewer than 10 fires.
- **Batches: 15.** All are threaded with `reply_to`. 8 are questions and 6 are act requests that enqueued a task.
- **Operator tasks: 19.** All succeeded and none crashed. Two are writes:
  - `974eb0af1110` (#4756) changed 4 files on its task branch;
  - `ce30a9c77405` (#4754) changed 5.
- **`operational_review` runs: 3.**

  | Run | Cost | Critic figures |
  |---|---|---|
  | 2026-11-22T16:10Z | $1.36 | kept 4, dropped 4 |
  | 2026-11-23T16:42Z | $1.37 | kept 5, dropped 4 |
  | 2026-11-24T17:31Z | $1.37 | kept 5, dropped 0 |

  - Each run is under the $3 clamp.
  - `gaps.db` has 0 `gap_opens` rows.
  - Self-model writes, by code inspection: `maestro/loop/operational_review_trigger.py` writes only its `operational_review.json` slot, and `maestro/workflows/operational_review.py` writes nothing. Neither file changed across the deployed shas.
- **Across the window.**
  - *Deployed shas:* `fb890b68f` at the opening, then `999df0e71`, `521762679`, `f2996f8b5`, `b6c2e7ef7`, `b43021002`, `5a781a57b` and `cafb468cb`.
  - *Prompt hashes:* each caller has one `system_sha256` per deployed sha, and `identity_slab_present` is unchanged:
    - `execute_step`, `planner`: `4f8d2303bd…`, slab present;
    - `respond_to_messages`: `f155332cc6…`, slab present;
    - `ops_review_lens`, `ops_review_synth`: `a4d280ab9b…`, no slab;
    - `startup_probe`: no system prompt.
  - `tests/test_retired_concepts.py` passes (46) on every deployed sha.
  - *`output_floor_applied` share, recorded as G-B's reference:* 39 of 148 rows (0.264) overall, and 18 of 18 on `respond_to_messages`.
  - *Health:* 0 crash milestones, and 0 cost rows from a retired caller (every caller is in `CALL_POLICIES`).
- **After the tally** (iteration 15332 to 15980, 2026-11-24T22:42Z to 2026-11-25T21:06Z).
  - *Deployed shas:* `6fe4937e9` (#4763, 2026-11-24T23:34Z), `e3562ebaf` (#4764, 2026-11-25T16:25Z) and `7924aed60` (#4765, 2026-11-25T18:16Z), each with one clean restart, followed by 49, 5 and 9 audit fires.
  - `tests/test_retired_concepts.py` passes (46) on each.
  - *Prompt hashes:* only `startup_probe` called the SDK in these windows (one call each, no system prompt), so no caller's hash had a sample. `maestro/prompts/defaults.py` and `maestro/sdk.py` are unchanged from `cafb468cb` to `7924aed60`, and `ops_review_*` still take `select_objective_prompt()` as their system prompt; #4764 changed only the lens user template.
  - *Health:* 0 crash milestones, 0 cost rows from a retired caller (3 rows, all `startup_probe`), 0 `gap_opens` rows, and one ERROR/WARNING class (4 lines), which is in the frozen baseline.
- **Live rows.** Both on a clean tree, `claude-opus-4-8`, production `cost_samples.jsonl` unchanged; `scripts/live_compare.py` reads MATCH for each.
  - *Tier S*, `artifacts/live/20261125T171627Z` at `e3562ebaf` ($1.21): S1, S2 and S3 pass 1/1 each.
  - *Tier B*, `artifacts/live/20261125T204631Z` at `7924aed60` ($4.94): B1 3/3, B2 3/3, B3 (L-B1) 1/1, B4 (L-B9) 1/1, B5 (L-B2) 5/5, and B5w (L-B5w) 1/1 with 5 findings kept and 0 dropped. B5w is new and is recorded in `baselines.json` from this run.
  - The first tier B run (`20261125T171742Z`, at `e3562ebaf`) failed only B5w's `figures_recompute`: the oracle failed any critic drop, though dropping a figure that does not recompute is the critic's designed act. #4765 redefined it to judge the posted review: every kept finding recomputes independently in the harness, and every drop carries a known reason.
  - *Context drift against the 2026-11-10 baselines:* `config_fingerprint` `54dd9e66…` → `2ff63f9a…`; k is 1 for S1–S3, B3 and B4 (baseline 3) and 5 for B5 (baseline 3), per the scenario files. S3 measured no cache carry-over this run (both sessions wrote the 20,660-token prefix cold), which is the cold-prefix case the L-W0b finding describes.

**G-B.** Opened at iteration 16005, 2026-11-25T22:09:40Z. It closes when, since then:
- **b1.** No production sample can occur before G-C: fuel selection, the detectors and gap-decision asks run only inside `_phase_evolve`, which `evolve_every=0` never fires. Its G-B check is a static read that `maestro.production.toml` carries `operator_github_logins`, since no runtime witness exists. Its production counts are G-C minimums.
- **b2.** Exactly one `system_sha256` transition at the b2 deploy for each caller carrying `OBJECTIVE_PROMPT` (`planner`, `execute_step`, `ops_review_lens`, `ops_review_synth`; `respond_to_messages` was listed until 2026-11-27, but its system is the static identity slab (`MaestroAgent._respond_to_messages` passes `get_identity_prompt()`), which b2 did not touch, so it has no transition to count), with `identity_slab_present` unchanged for non-author callers. The author's side is a G-C minimum.
- **b3.** Each caller moved to `setting_sources=[]` is counted from its own move deploy, since 162.3 moves callers one at a time:
  - Every one of its sidecar headers reads `setting_sources: []`.
  - ≥10 cold-write samples (`cost_samples.jsonl` rows that `cost_tracking.is_cold_write` admits) have a median `input_tokens + cache_creation_tokens` of ≤8k (162.3). This is counted by hand, since `cost-report --by-caller` has no token columns.
  - `ops_review_lens` and `ops_review_synth` share one pooled 10-sample minimum.
  - A caller whose rows are warm reads only (`startup_probe`) is judged on its sidecar alone.
  - A moved caller that first fires after the flip is a G-C minimum.
- **No regression.**
  - ≥10 batches threaded with `reply_to`;
  - ≥4 `operational_review` runs with kept and dropped figures recorded (about 3 cold samples each fill the pooled minimum);
  - ≥3 operator tasks with no crash;
  - an `output_floor_applied` share on `respond_to_messages` rows no higher than G-R's recorded share;
  - the health conditions.

The deadline is 28,000 iterations. It closes at the pace of operator traffic: at least four `/review` days, and the batches in days if driven or about 3 weeks if organic.

**G-B evidence** (159.1; tallied 2026-11-30 at iteration 19309, 3,304 of the 28,000-iteration deadline). Every minimum is met. **G-B closed** at iteration 19182, 2026-11-30T12:43:24Z, when the fourth `operational_review` run posted; the tallies are in the *Close tally* entry at the end of this block.
- **Opening.** Iteration 16005 resumed at evolve at 22:09:40Z (the log line `Loop iteration 16005 (resuming at evolve)`), after the 22:09:38Z startup on `7fd5459b5` (it had started at 22:01:22Z on the old tree), which followed the 22:04:36Z `pre_deploy` notice for `7fd5459b5` (sent by the running `4248bda17`; reset 22:08:55Z). As at G-R, where the fresh iteration 13470 followed the 02:07:49Z startup, the first iteration line after the startup is the opening.
- **b3 move deploy.** `848f34a13`, reset 22:19:40Z, startup 22:20:22Z. This starts the clock for the per-caller counts of the four probes moved to `setting_sources=[]` (`smoke_probe`, `startup_probe`, `rate_limit_idle_probe`, `warning_hold_probe`).
- **b1 static check.** The `operator_github_logins` overlay line merged in #4770 (`3ad9ea341`, 2026-11-25T22:29Z), deployed 2026-11-25T22:37:41Z (startup 22:38:27Z).
- **Live rows.** All three passed in Thomas's run `20261126T120109Z` at `c9c75ac9a` (#4772, which added S4, A4 and `live-check.sh --only`), k=1, $0.59, production `cost_samples.jsonl` unchanged; both scenarios are baselined from that report.
  - *L-S4 and no regression on callers moved to `[]`* (`S4_isolated_probe_floor`): all four moved probes, driven through their production methods, succeeded, with `setting_sources: []` and no tools advertised. Floors: 224 tokens each for `startup_probe`, `rate_limit_idle_probe` and `warning_hold_probe`, 286 for `smoke_probe` (the canary was 21.7k before b3), with zero cache writes and zero cache reads.
  - *L-A4 on the author* (`A4_author_framing_surface`): one `propose_plan` call had no identity slab, carried the objective framing's `system_sha256`, had `setting_sources` as `CALLER_SETTING_SOURCES` declares and advertised only `StructuredOutput` and `mcp__tree__*`. The inverse control, a `smoke_probe` call, still carried the slab.
  - *Measurement note.* Below the prompt-cache minimum a probe writes no cache, so `cost_tracking.is_cold_write` admits none of its rows. Production agrees: the three `startup_probe` rows since the b3 deploy are 386 input tokens with no cache write or read. The b3 cold-write minimum cannot be met by the four probes as written.
- **b2 tally (2026-11-27, from the sidecar provenance lines).** One `system_sha256` transition each: `planner` and `execute_step` at 2026-11-25T22:49Z (`4f8d2303bd` → `f880831558`), and `ops_review_lens` and `ops_review_synth` on their first post-b2 run, 2026-11-27T01:11Z (`a4d280ab9b` → `9112045e54`). `identity_slab_present` is unchanged for each. `respond_to_messages` stayed at `f155332cc6` throughout, as its identity-slab system predicts; Thomas removed it from the b2 list (2026-11-27).
- **Close tally** (2026-11-30, from the opening to iteration 19309; each figure re-derived by a second, independent read).
  - *b1:* the static check above.
  - *b3:* 11 `startup_probe` sidecars since the move deploy, every header `setting_sources: []`, no tools and no slab; their 11 cost rows are 386 input tokens each with no cache write or read, so the caller is judged on its sidecars, as the measurement note above predicts. `smoke_probe`, `rate_limit_idle_probe` and `warning_hold_probe` did not fire, so their counts are G-C minimums. `ops_review_lens` and `ops_review_synth` stay on `["project"]` (20 sidecars, all `["project"]`), so the pooled minimum has no moved caller to count.
  - *Batches: 15,* every reply threaded with `reply_to` to its one instruction (15 `respond_to_messages` rows and sidecars). Four task posts on 2026-11-26 between 13:29Z and 13:57Z carry no `reply_to`; all predate #4774's deploy (14:29Z), which threads task replies.
  - *Operator tasks: 15,* all `source=external`, all `success`, no crash.
  - *`operational_review` runs: 4.*

    | Run | Cost | Critic figures |
    |---|---|---|
    | 2026-11-27T01:12Z | $1.37 | kept 4, dropped 3 |
    | 2026-11-28T12:04Z | $1.42 | kept 5, dropped 3 |
    | 2026-11-29T12:28Z | $1.42 | kept 5, dropped 5 |
    | 2026-11-30T12:43Z | $1.49 | kept 5, dropped 3 |

    - Each run is 4 lens calls and 1 synth call, under the $3 / 8-call clamp.
    - `gaps.db` has 0 `gap_opens` rows.
    - Self-model writes, by code inspection: none. `maestro/workflows/operational_review.py` is unchanged since the opening; `maestro/loop/operational_review_trigger.py` changed only in #4775 (a read-only `latest_context_window()` argument), and still writes only its `operational_review.json` slot and its one `messages.jsonl` row.
  - *`output_floor_applied` share:* 15 of 15 on `respond_to_messages`, against G-R's 18 of 18, so no higher; 30 of 117 (0.256) overall, against G-R's 0.264.
  - *Deployed shas:* 11 clean restart cycles after the opening: `848f34a13` (#4769), `3ad9ea341` (#4770), `1e29aa1cd` (#4771), `c9c75ac9a` (#4772), `e084e47de` (#4773), `d14a7834c` (#4774), `8826728f7` (#4775), `3452552e4` (#4776), `860907d90` (#4777), `c76f157f9` (#4778) and `51d1c8ee7` (#4780).
  - *Health:* 0 crash milestones; 0 cost rows from a retired caller (117 rows: `execute_step` 55, `ops_review_lens` 16, `respond_to_messages` 15, `planner` 15, `startup_probe` 12, `ops_review_synth` 4); 0 `gap_opens` rows; five ERROR/WARNING classes (26 lines), four in the frozen baseline (Telegram polling error ×12, Early-exit output floor applied ×8, Telegram notification transport error ×4, Telegram polling rate-limited ×1). The fifth, Failed to send response to Thomas via Telegram ×1 (2026-11-26T22:06:44Z), comes from pre-opening code that had not logged before; Thomas added it to the baseline's hand-reviewed list on 2026-11-30.
  - *Tripwires:* none hit.

**G-C flip applied (2026-12-02, Thomas's decision).** Three acts: `[evolution_fuel] max_live_mints` raised to 2 in base `maestro.toml`; `plan_workflow_enabled` and `plan_lineage_enabled` turned on in `maestro.production.toml` (`PROD_ONLY_CANARIES`); and the G-A freeze lifted (the overlay no longer sets `evolve_every` or `implementation_enabled`, and sets `curate_enabled = true`). The opening (merge, first production iteration, UTC) is recorded by 159.1 after deploy.

**G-C.** The replay thresholds and live rows decide the flip, and the observation opens at the flip, since no mint can exist before it. It closes when, since the flip:
- ≥20 human-decided mints, ≥5 of them accepted. The reader is `maestro plan-validity --since <flip date>`, which has day granularity, so plans created before the flip are excluded by hand by `created_at`. The status rows are in `plan_status_history.jsonl`, which appears on the first post-flip status write.
- ≥3 operator-labelled gaps admitted as class-2 fuel (`fuel_selections.jsonl`, appended by 165.1). Thomas must label at least three `gap:maestro` issues. The refusal direction stays with 162.1's unit fixtures, since no lane or agent applies a gap label.
- Every author sidecar reads `identity_slab_present` false (b2).
- Each moved caller that first fires after the flip meets b3's sample minimum.
- At close, `plan-eval --record` at the deployed sha still shows ≤3/35 merged refused. Merged-quality refusal is judged by replay only, because a refused draft never reaches Thomas.

`retire_if` (C): V3 catch below 50% at ≥10 re-mint attempts. With fewer attempts, it carries into G-D's window.

Tripwires:
- the first placeholder or class-D plan reaching Thomas (`plan-validity` rejection classes);
- a V4–V6 refusal of a plan Thomas later approves, or of operator fuel naming its target;
- more than 2 live mints (3 with red-gate fuel) at any iteration: a zero-cost count of `LIVE_STATUSES` over `evolution_plans.jsonl`, by hand;
- operator fuel abstained at B1;
- a class-2 admission whose latest `gap:*` label actor is the loop's own login;
- $ per accepted plan above the $29.5 baseline once ≥5 accepts exist.

**G-C tripwire hit and restart (2026-12-06, Thomas's decision).** Two mints of operator fuel #4811 were refused `[invalid:V6:scope:maestro/memory.py]`: 9de43285cda4 (16:13Z) and 7a45e996db65 (16:36Z). Both named their target (`Memory._save_all_plans`) and tested it in `tests/test_memory_plans.py`. The refusal was a validator defect: the plan-scope gate paired a code file only with the exact `tests/test_<stem>.py`, not the repo's split `tests/test_<stem>_<topic>.py` modules. This hit the tripwire "a V4–V6 refusal … of operator fuel naming its target". Thomas chose to fix the validator and restart the observation rather than run the kill criterion. #4837 (`541265da5`) fixed the gate. The observation restarts at iteration 23369, 2026-12-06T19:40:46Z: the first production iteration on `20846a8a5`, which contains #4837. Every minimum, the deadline (60 decided mints or 14,000 iterations) and every tripwire count from zero again from that iteration; mints decided before it do not count. #4811 spent both its `max_plans_per_gap` attempts on the false refusal; Thomas removing its `needs-decision` label resets them.

**G-C tripwire hit and second restart (2026-12-07, Thomas's decision).** Three more mints of operator fuel were refused by validator defects. For #4815: d1a9e95b0546 `[invalid:V4:symbol:plan_feedback@maestro/dashboard/routes.py]`, because V4 indexed no definitions nested inside a function, and 21d8262993f6 `[invalid:V6:scope:maestro/dashboard/routes.py]`, because the plan-scope gate counted test files toward its multi-code-file rule. For #4816: c9cc4f75557e `[invalid:V6:scope:maestro/loop/self_health.py]`, because the gate did not pair a subpackage file with its `tests/test_<package>_<stem>.py` module. Each named its target, so this hit the same tripwire. Thomas chose to fix the validator, sweep for further false-positive classes, and restart. #4844 (`ebeb2c92f`) fixed all three classes and credits a non-`.py` path named only by a bare edit line when the plan edits a test. A replay of V4–V6 over the 13 production mints with edits and the 30 latest merged legacy plans cleared the three refusals and newly refused none. The observation restarts at iteration 23556, 2026-12-07T04:20:32Z: the first production iteration on `ebeb2c92f`. Every minimum, the deadline and every tripwire count from zero again from that iteration; the 3 decided (3 accepted) mints since iteration 23369 do not count. #4815 and #4816 spent their `max_plans_per_gap` attempts on these refusals; removing their `needs-decision` label, once the label exists, resets them.

Drafts and refusals per V-tag (`gate_activations.jsonl` `[invalid:V<n>:...]`, by hand until a `READER_REGISTRY` reader from 166.2 counts them) are recorded as diagnostics, not minimums.

The deadline is 60 decided mints or 14,000 iterations. At 60 without closing, the gate is RETIRE: the flags go off and the freeze is restored. At 12–38 decisions and 2.9–5.8 accepts a week under cap = 2, it closes in about 1–2 weeks of active review.

**G-D.** Opens when the d-lanes run with `plan_critic` in shadow beside Thomas's decisions. It closes, and `plan_critic` is flipped to enforce, when:
- ≥20 human-rejected mints carry a shadow K1–K3 verdict. `promote_if`: the catch rate's Wilson-80 lower bound is ≥0.50 (14/20 gives 0.56). `retire_if`: its upper bound is below 0.50.
- ≥10 human-accepted mints carry one. `promote_if`: the false-refusal Wilson-80 upper bound is below 0.20 (0/10 or 1/20 clears; 1/10 does not). `retire_if`: its lower bound is above 0.20.
- ≥10 merges for `revise` (166.4), with priced refreshes no more than the merges that overlapped a live plan's edits (`maestro plan-validity` refresh calls, refine rows in `plan_status_history.jsonl`, `maestro list-versions`).
- Tripwires: any `VERIFIER_ERROR` crash; a mean above $0.75 per plan over any 10 consecutive critic-checked plans (`cost_samples.jsonl` by critic caller and run label).

Until a `critic_vs_human` reader exists (175.5), verdicts are joined by hand from the shadow verdict rows to `evolution_plans.jsonl` and `plan_status_history.jsonl`.

The forced end replaces the hard deletion date:
- Once both minimums are met, a critic whose `promote_if` does not hold is RETIREd by a deletion lane and never enforced.
- At $75 of critic spend (about 100 checks at $0.75), it is RETIREd the same way unless `promote_if` holds, even when a minimum is still unmet.

The deadline is 28,000 iterations, about twice the 5-week slow end at 400 a day. At 6–16 rejections and 2.9–5.8 accepts a week, it closes in about 2–5 weeks.

**G-E.** It closes when:
- ≥15 verdicts are resolved, ≥10 of them PROMOTE or RETIRE (dossier HOLD and UNMEASURABLE answers count toward the rest).
- `observer_vs_human` agreement is ≥80% with a Wilson-80 lower bound of ≥0.60 (12/15 gives 0.64), read from `observations.jsonl` decided rows (168.2) and `maestro audit-flags` as 168.4 rewrites it. `retire_if`: the upper bound is below 0.60.
- ≥3 proposals are minted through mint, ≥1 of them completed (`maestro list-proposals`). Proposals abandoned by the no-reply timeout are not counted.

Tripwires:
- a self-minted flip plan reaches Thomas;
- a TRIPPED verdict lands without its rollback;
- a slice is promoted past a `CLOSED_UNLANDED` predecessor;
- a flag passes its contract maximum with no verdict.

The deadline is 30 resolved verdicts or 50,000 iterations. At 30 resolved with `promote_if` failing, the gate is RETIRE. Expected close is about 3–9 weeks.

**G-I.** Each workflow opens at its own shadow flip and closes on its own counts. INCONCLUSIVE keeps that workflow off and its legacy in place.
- **`remediate_pr`.**
  - Shadow: ≥15 laps beside legacy (by hand from `task_history.jsonl` `Remediate PR #<n>` rows; no divergence reader exists). `promote_if`: ≥12 of 15 agree with the legacy verdict, and every divergence is adjudicated in the evidence against git and host facts.
  - Enforce: ≥10 merged own PRs. `retire_if`: more than 1.6 laps per merged PR (`maestro pr-lap-ledger`, `maestro list-versions`).
  - Tripwires: an own-red head pushed; a "delivered" claim without the remote head advancing (`maestro measure-false-success`, `maestro measure-confirmed-landings`, `deed_ledger.jsonl`); more than one H per `(pr, head)` (`stand_down_verdicts.jsonl`, `maestro owned-acts`).
  - Deadlines: 42,000 iterations for shadow, 28,000 for enforce. It needs own PRs, so it fills only after G-C.
- **`implement_review`.**
  - Counts: 15 merges (172.1).
  - `retire_if`: more than $30 per merge, or AI-finding laps per merge not below 17/35. $ per merge is a by-hand sum of `cost_samples.jsonl` rows for the implementation callers (or the workflow's run label) between each plan's approval and merge, because `cost-per-task` covers only `run_task` spend. AI-finding laps are counted by hand from `maestro pr-lap-ledger` blocker labels and the PR threads.
  - Tripwire: a lens running before the I2 gates.
  - Deadline: 42,000 iterations.
- **`review_pr`.**
  - Counts: ≥40 PRs reviewed in shadow beside the single-call `review()`, ≥8 of them over 80k of diff, by hand from the code-review workflow runs and their PR comments.
  - `promote_if`: on the same PRs, its verified findings that led to a fix are no fewer than the single-call reviewer's. `retire_if`: fewer than half of them.
  - Tripwire: a typed halt that does not fail red.
  - Deadline: 17,000 iterations. It accrues under the freeze, about 2 weeks at 18–24 PRs a week.
- **`answer`.**
  - Counts: ≥15 routed Thomas messages across ≥5 batches, ≥5 of them act requests (`messages.jsonl` joined by hand to `task_history.jsonl` `source=external`).
  - `promote_if`: ≥14 of 15 are routed correctly, and every act request reaches `task_history.jsonl`.
  - Tripwires: an act request answered but not enqueued; a question given Bash.
  - Deadline: 56,000 iterations.

**G-J.** Each deletion lane unlocks when its component's G-I observation has closed and the legacy caller has made zero calls over the replacement's last 10 laps or merges. That is counted by hand from `cost_samples.jsonl` rows with the legacy caller between the first and last of those 10 timestamps, because `cost_samples.jsonl` has no lap key. `review_pr`'s legacy `review()` has no maestro cost caller, so its check is read from the code-review workflow runs. The 40-row fixture (`maestro plan-eval --record`) and the full suite also apply.

**G-G.**
- T5: ≥30 sessions per declared tight-turn caller after 175.7, against the immediately preceding 30 sessions of the same caller in the same freeze state (cache-creation tokens in `cost_samples.jsonl` by caller, by hand). `promote_if`: cache writes per session at most 62.5% of before.
- g1: ≥20 human decisions, each yielding exactly one corpus row (its reader lands with 175.5).
- The Testing Strategy targets, over the same 20 decisions.
- The deadline is 11,000 iterations.

## Lane rules

- **One lane = one PR**, under about 400 changed production LOC, or a pure deletion.
- **New logic goes in new modules.** Hot files get wiring only. Nothing new goes into `maestro/audit_checks.py` (it sits just under its split-due line).
- **New tests go in new modules.**
- **Ownership is exclusive within a wave.** A shared hot file means the lanes stack (`bases`). `docs/modules.md` and `docs/proposals/README.md` are append-only and shared; on conflict keep the union of both sides.
- **A step's *Depends on* names its lane-chain predecessor first**, then its semantic dependencies, so a step whose stacked base has not landed is never read as ready; a step's *Files* lists every file its *Deletes* touch, including each deleted flag's `config.py`, `config_settings.py`, `flag_lifecycle.py` and overlay rows.
- **CLAUDE.md is edited only in an invariant lane.** Other lanes report `doc_debt`.
- **Paired changes stay together.** Each added mechanism names the arm it deletes; each deleted `Config` field has its overlay line removed in the same PR (`config_settings` uses `extra="forbid"`); each deletion lane adds its `RETIRED_CONCEPTS` and `RETIRED_GUARDS` rows.
- **Graduation needs all three:** the replay thresholds, the gate's live rows, and its observation closed (every minimum met, health held, no tripwire hit; [Gate observations](#gate-observations)). Elapsed time never graduates anything. A priced check carries a forced end in spend or samples (G-D: RETIRE at $75 of critic spend, or once both its shadow minimums are met, unless its `promote_if` holds).
- **Worktrees.** No `git stash`. Each lane works in its own worktree outside the repo: `dir=<root>/ovh-<key>`, `branch=feat/<n>-<key>-<date>`.
- **Labels and identity.** No lane adds, removes or changes a `gap:*` label, posts a live-check marker comment, sets `MAESTRO_LIVE_LLM`, or runs `tests/live`.
- **Gates** run through `scripts/gate-slot.sh`.

### Waves, lanes and DAG

Wave order: W-0 → W-A → W-R → W-B → W-C → W-D; after W-D, W-E and W-I run in
parallel (W-I depends on W-D, not on W-E); then W-J, then W-G. Between waves the
main session ships chains in merge order, runs the gate, attaches evidence,
ticks the doc steps and does the operator acts. Agents never wait and never run
the live suite.

`→` means stacked; `∥` means a parallel chain.

| Wave | Lane | Proposal.steps | Owned (abridged) | Bases |
|---|---|---|---|---|
| W-0 | pre | — | copy the research archive (main session) | — |
| W-0 | t0 | (plan text) | `.claude/workflows/*.js`, `README.md` | — |
| W-0 | t1 ∥ | (plan text) | `.claude/commands/*.md` + their pin tests | — |
| W-A | a0 | 160.1 | `implementation_enabled` flag (`config.py`, `maestro.toml`, `loop/lifecycle.py` gate) | — |
| W-A | a1 | 159 + 160–175 docs | `docs/proposals/**`, research archive, `maestro/{planning,workflows}/__init__.py`, `RETIRED_GUARDS` + coverage test | a0 |
| W-A | a2 → a4 → a3 | 160.2–160.6, 161.1–161.3 | a2: `plan_status_history`, `plan-validity`, corpus / replay / `plan-eval`; a4: `tests/live/`, `pyproject.toml`, conftest overrides, `configure_sdk_runtime`, `live-check.sh`, H2 header; a3: engine, citations, `run_label`, T0 metering | a1 |
| W-A | a5 ∥ | 161.4 | collapse the `single_use_evolution_calls`, `enforced_tool_surface` and `call_policy_resolution` canaries (T2) | a1 |
| W-A | a6 ∥ | 166.1 | `prompts/plan_critic.py`, `review-plan.md` repair and parity | a1 |
| W-A | a8 ∥ | 167.1 | `slice_settlement`, the `agent.py` wrapper, `paused` and `observing` literals (flag off) | a1 |
| W-A | a7 | — | skill gate tokens (`quality-gates`, `create-pr`, `wtf`) | after a2–a4 merge |
| W-R | r0 → r1 → r2b → r2a → r2 → r6 → r3 → r3b → r4 → r5 (reordered 2026-11-19, see 169) | 169, 170 | the modules listed in 169/170; shared hot files stacked across lanes | W-A |
| W-B | b1 → b2 → b3 | 162 | b1 fuel classes and trust; b2 planner framing; b3 T1 | W-R |
| W-C | c1 → c4 → c2 → c3 | 163, 164, 165 | c1 validator, `$0` refresh, mint M1/M3/M4; c4 lenses + evidence tools; c2 lineage; c3 admission | W-B |
| W-D | d1 → d2 → d3 → d4 | 166 | d1 readers + surface; d2 critics; d3 `revise` + curator deletion; d4 `plan_grounding` deletion | W-C |
| W-E | e1 → e2 → e3 | 167, 168 | e1 proposal contract; e2 observation lifecycle; e3 skill ports | W-D |
| W-I | i0 → i1 → i2 → i5; ∥ i4 | 171–174 | i0 `pr_ownership` re-home; i1 `implement_review`; i2 `remediate_pr`; i5 `answer`; i4 `maestro_review/` | W-D |
| W-J | one deletion lane per replaced component | 175 | the W-J list plus the plan thicket | after its component's G-I observation closes ([Gate observations](#gate-observations)) |
| W-G | g1–g4 | 175 | disagreement corpus, critic prompt versioning, T5, T7 | W-J |

Efforts: plan medium, impl low, review high, fix and polish low; review runs at
`xhigh` for b1, b2, b3, c3, d2, e2, i0, i1, i2 and every W-R and W-J lane. At
most about 4 parallel chains, sized to the measured gate slots.

## Invariant checklist

Every lane review checks its diff against this list. Each change lands in its
owning lane; a non-invariant lane reports the line as `doc_debt`.

- **Delete:** Fetch-before-word gate (W-J); Directive slot / bridges (r3b); Task-gate registry, Oldest-bug-first, Optional generation context (r3); Behavioral sensors, Priced reflection, Grounded reflection, Limitation surfacing, Reality-refutation escalation, Self-model archive, measured-data bullet (r2); Artifact review, Publication (r4); Plan grounding (d4); Pending-plan saturation guards (c3).
- **Rewrite:** Restatement gate → lineage + validator (c2, r2); Remediation prompt, Dequeue gate chain, Stand-down writers, Escalation bridge, Record-time outcome binds (W-J); Salvage oracle, adding the R0 route (i2); §5-push (r3b); Quality-gate + self-review (W-J); Criteria-anchored outcome (r3); Identity context — static slab plus planner/critic exception (r1, b2); Task queue, Task branch isolation, WIP-primacy (r3); Audit rules count (r2, r5); Health (r2); MCP servers, +`evidence` (c4); CLI bullet (each lane); Public surface (r0, r4); Task-anchored evolution — detector and observer fuel, trust classes (b1); Gap issues — observer opener (e2); Tiered-memory archive — publication statuses gone, `plan_status_history` (a2, r4); Dashboard thin layer — no publication; D7 checkboxes via `update_plan_status` (r4, g1); Settlement ledger — phantom rules gone (r5); Grounded planning — no `single_use` dependency (a5); Acceptance criteria — M3 `verify_ref` (c1); Plan terminal states — `drafted`, `observing`, `paused` (a8, c3); Plan content-hash binding — non-null field appends (c1, e1, e2); Schema normalisation — fifth step (r1).
- **Extend:** Human-in-the-loop — engine read-only, mutating stage injected, observer and marker author checks (a3, e2); Session-attached — transitive AST guard over `maestro/workflows/` and `maestro/planning/` (a3); Packaging boundary — vendored engine and verifier (i4); Bidirectional messaging — `answer`, re-homed `respond_to_messages` (r2, i5); Retired concepts and guards (a1); Fail loud — baselines shrink (each lane).
- **Add (one line each):** workflow engine (a3), mint workflow (c1), trigger-only refresh (c1), proposals (e1), observation lifecycle (e2), operator-trust = token-holder note (b1).
- **Always kept:** every Layer-1 owner above; human approval of every plan and every self-modification; `atomic_write` / `file_lock` persistence; journal over logs; context bloat caps.

## Testing Strategy

The umbrella is verified by the docs tests (`tests/test_proposal_status_vocabulary.py`,
`tests/test_no_line_citations_in_docs.py`, `tests/test_docs_links_resolve.py`) and
by each family doc's own tests. The end-to-end proof is the replay harness
(`maestro plan-eval`, proposal 160) and the live suite
(`scripts/live-check.sh`, proposal 160) run at each gate, with every summary
attached to the graduation PR. Final targets over the next 20 human decisions:

| Measure | Target | Baseline |
|---|---|---|
| Accept rate | ≥ 50% | 11.7% |
| Premise accuracy | ≥ 80% | — |
| Re-mint rate | ≤ 10% | — |
| $ per accepted plan | ≤ $10 (stretch $5) | $29.5 |
| Production LOC | ≈ 33k fewer | — |

## Risk Assessment

1. **Big-bang change.** Every lane is under 400 LOC; changes go flag off → shadow → enforce → delete; W-R deletes only code measured dead; a live remediation guard is deleted only in W-J after its replacement's G-I observation closes (counted in laps and merged PRs, not days).
2. **Losing incident fixes.** `RETIRED_GUARDS` and its coverage test, from a1.
3. **Starvation.** Replay carries the deterministic gates; contracts HOLD when samples run short; decision counts are visible in `plan-validity`.
4. **Replay leakage and small n.** Pinned trees, ledger cut-offs, a leakage test, a held-out month, Wilson intervals; class B is judged live.
5. **Critic error.** Fresh contexts, three-outcome verification, reversible `obsolete`, every operator-fuel REJECT surfaced, a forced retirement of the priced critic (at $75 of critic spend, or once its shadow minimums are met, unless `promote_if` holds).
6. **Write creep into the engine.** Transitive import guards, empty-builtin surfaces, the collapsed surface canary, the injected mutating stage.
7. **Self-referential lifecycle.** `OVERHAUL_FLAGS` and `SAFETY_FLAGS` excluded; observation fuel capped and ranked below operator fuel; UNMEASURABLE never becomes a plan.
8. **Trust identity shared with dev agents.** The pre-flight deny and the local hook block it; the marker sha256 is verified against the report.
9. **Cost.** Per-run clamps, typed halts, per-tier live budgets; T0 runs first.
10. **Hot-file contention.** Serial W-R chain, W-B stacked after W-R, the ownership pre-flight, the new-module rule.
11. **Freeze.** `implementation_enabled` is an explicit kill switch; Tend keeps landing existing PRs; curate is off from G-A.

## Open decisions

Non-blocking; defaults shown. D1–D3, D5, D6, D8, D9, D16 and D-W1 were resolved during planning. D13 was resolved on 2026-11-10: Thomas kept `[loop] max_loop_budget_usd_per_hour` unchanged, to be revisited once spend metered under T0 is observed (161, step 3). D15 was resolved before the G-A baseline: the live suite bills Thomas's OAuth token, not a dedicated API key (`billing: oauth` in `tests/live/scenarios/baselines.json`).

| ID | Decision | Default |
|---|---|---|
| D4 | Closed-lineage threshold | 2 rejections, or 1 rejection + 2 lineage obsoletes |
| D7 | V-criterion / close-lineage reject checkboxes | W-G (g1), optional |
| D10 | Pending plans | reject 9346a4c1fcbc (fixture); hand-triage 02595f9c588b |
| D11 | Detector/observer REJECT digest cadence | all of the first 20, then 1 in 5 |
| D12 | Drop CLAUDE.md for author/critics | off; revisit on A/B parity |
| D14 | Default model `claude-opus-5-5` | only on full parity (G-G) |
| D17 | Cutover flag INCONCLUSIVE with zero divergences | `collapse_eligible` |
| D18 | `max_observing_features` | ≥ legacy count, counting contract-bearing observations only |
