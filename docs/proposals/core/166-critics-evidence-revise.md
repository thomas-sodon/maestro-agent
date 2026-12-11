# 166: Critics, Evidence Readers and `revise` — Fresh-Context Refutation With Verified Citations

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/prompts/plan_critic.py`, `.claude/commands/review-plan.md`, new `maestro/planning/observation_readers.py`, new `maestro/planning/plan_critics.py`, new `maestro/planning/plan_revise.py`, `maestro/tool_surface.py`, `maestro/call_policy.py`, `maestro/evolution.py`, `maestro/plan_grounding.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `maestro/memory.py`, `maestro/evolution_submission.py`, `maestro/reality_inventory.py`, `maestro/self_calibration.py`, `maestro/audit_checks.py`, `maestro/conscious_workspace.py`, `maestro/gate_capacity.py`, `maestro/gate_observation.py`, `maestro/prompts/plan_fields.py`, `maestro/dashboard/`, `maestro/agent.py`, `maestro/cli.py`, `maestro/loop/iteration.py`, `maestro/loop/lifecycle.py`, `maestro/loop/phases.py`, `maestro/loop/assembly.py`, `maestro/plan_feedback_fold.py`, `maestro/plan_feedback_curation.py`, `maestro/prompts/curate_plan.py`, `maestro/prompts/grounded_planning.py`, `maestro/cost_tracking.py`, `maestro/types.py`, `maestro/dashboard/routes.py`, `maestro/dashboard/static/public.js`, `tests/structural_guards.py`, tests |
| **Depends on** | 161, 163, 164, 165 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (V8); research `r_human-criteria.md`, `critique.md`, `s_review-skills.md` |

## Description

V8 — true premise, not already shipped, sound mechanism, consistent with
settled direction — is judged by a critic panel in fresh contexts whose input is
the draft plus the M2 citations, never the author transcript. A refutation only
counts when its citation verifies; an unverified refutation is KEEP; a verifier
error crashes. The same rubric serves Thomas's `/review-plan`, so human and
Maestro plans meet one bar. `revise` replaces the curator cadence and is reached
only through `plan_refresh` triggers.

| Stage | Cost | What it does |
|---|---|---|
| M5 Critics | 1–3 calls | K1 `plan_critic_needed` (PLANNING tier) always; K2 `plan_critic_premise` (REVIEW, never `low`) when a metric or config value is cited; K3 `plan_critic_mechanism` (REVIEW) for guarded owners, flags, invariants and every proposal |
| B2 Decide | $0 + ≤1 revision | one verified blocking refutation within its lens → `obsolete [invalid:V8:<K>]`; a verified fixable finding → one revision → M4 → re-run objecting critics; KEEP → notify with the evidence digest |
| M6 Human | — | `update_plan_status(expect_content_hash)` plus a `critic_vs_human` row |

Run clamp $4, 10 calls, width 2; a halted draft goes to `drafted`, resumes once,
then notifies with a "critic incomplete" banner. Every REJECT of operator fuel
reaches Thomas; detector and observer REJECTs reach him in a digest (D11).

## Relevant Findings

- `.claude/commands/review-plan.md` — the human rubric, drifted from the tree; it becomes a projection of `plan_critic.render_markdown()`.
- `maestro/evolution.py` (`curate_pending_plans`, `select_curation_target`, `touch_plan_curated`) — the curator ran 2,049 times and kept 72%.
- `maestro/plan_grounding.py` (`confirm`, `_has_definition`) — the door-time grounding oracle deleted after its helpers move.
- `maestro/tool_surface.py` (`NAMED_SURFACES`, `RUNTIME_GROUNDED_SURFACES`) — where `PLANNING_READ_ONLY` registers.

## Implementation Plan

1. [ ] **Critic rubric owner and `review-plan` parity.** Lane a6. `prompts/plan_critic.py` owns the K1–K3 rubric; `review-plan.md` repaired and byte-parity-tested against `render_markdown()`; `review-plans` merged into `review-plan --all`; `/plan` cites the V1–V9 anchor.
   - *Files:* `maestro/prompts/plan_critic.py` (new), `.claude/commands/review-plan.md`, `tests/test_plan_critic_rubric_parity.py` (new).
   - *Depends on:* none (stacks on a1).
   - *Acceptance:* (unit) the parity block in `review-plan.md` equals `render_markdown()`.
   - *Deletes:* the separate `review-plans` command doc.
   - *LOC:* ~200.
2. [ ] **`READER_REGISTRY`, `read_ledger_metric` and `PLANNING_READ_ONLY`.** Lane d1. Pure readers with an `as_of` cutoff and `reader_version`; the read-only tree + evidence surface registered in `NAMED_SURFACES` and `RUNTIME_GROUNDED_SURFACES`.
   - *Files:* `maestro/planning/observation_readers.py` (new), `maestro/tool_surface.py`, `tests/test_observation_readers.py` (new).
   - *Depends on:* 163.4.
   - *Acceptance:* (unit) a reader change without a `reader_version` bump fails the pin; the surface has empty builtins.
   - *Deletes:* none.
   - *LOC:* ~250.
3. [ ] **K1–K3 callers, M5 / B2 and `drafted` surfaces (T4).** Lane d2. Critic callers registered per tier; B2 decision; dashboard filters exclude `drafted`; browser tests; byte-stable shared prefix if L-W0b favours it; behind default-off `plan_critic_enabled`.
   - *Files:* `maestro/planning/plan_critics.py` (new), `maestro/planning/plan_workflow.py`, `maestro/call_policy.py`, `maestro/dashboard/` (filters), `tests/test_plan_critics.py` (new), new browser test module (new).
   - *Depends on:* 166.2 (lane-chain predecessor, d1 → d2), 166.1.
   - *Acceptance:* (unit) an unverified refutation keeps the plan; a verifier error crashes; (replay) held-out A+B+D ≥70% caught, ≥90% merged passed, ≤$0.75 per plan; (live) L-A1 KEEP, L-A2, L-A3 (K1), L-A8.
   - *Deletes:* none.
   - *LOC:* ~400.
4. [ ] **`revise` and curator deletion.** Lane d3. One priced `revise` reachable only from `plan_refresh` (FEEDBACK, CRITIC, M4 defect, PROMOTION); `refine_plan` accepts `drafted`, title and `edits` and restamps `notified_content_hash`.
   - *Files:* `maestro/planning/plan_revise.py` (new), `maestro/evolution.py`, `maestro/memory.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro/audit_checks.py` (the `curate_skip_serviced_enabled` reader), `maestro.toml`, `maestro.production.toml`, `tests/test_plan_revise.py` (new), `maestro/agent.py`, `maestro/cli.py`, `maestro/loop/iteration.py`, `maestro/loop/lifecycle.py`, `maestro/loop/phases.py`, `maestro/loop/assembly.py`, `maestro/plan_feedback_fold.py`, `maestro/plan_feedback_curation.py`, `maestro/prompts/curate_plan.py`, `maestro/prompts/grounded_planning.py`, `maestro/call_policy.py`, `maestro/cost_tracking.py`, `maestro/types.py`, `maestro/evolution_submission.py`, `maestro/dashboard/routes.py`, `maestro/dashboard/static/public.js`, `tests/structural_guards.py`.
   - *Depends on:* 166.3, 163.2.
   - *Acceptance:* (unit) only `plan_refresh` calls `refine_plan` (AST pin); (live) L-A6, L-A9(b).
   - *Deletes:* `curate_every`, `curate_enabled`, `curate_skip_serviced_enabled`, `select_curation_target`, the `curated_hash` skip and stamp, `touch_plan_curated`, the `curate_pending_plans` caller; adds `_CURATE_CADENCE` to `RETIRED_CONCEPTS`.
   - *LOC:* ~ −500 net.
   - *Observation:* over at least 10 merges, priced refreshes ≤ the merges that overlapped a live plan's edits (counted per merge, not per day).
5. [ ] **Delete `plan_grounding`.** Lane d4. Move `_has_definition` and the `PLANNER_*_TAG` constants to their consumers, then delete the module and its guard.
   - *Files:* `maestro/plan_grounding.py`, `maestro/tree_retrieval.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, and the consumers that receive `_has_definition` and the `PLANNER_*_TAG` constants: `maestro/evolution.py`, `maestro/evolution_submission.py`, `maestro/memory.py`, `maestro/reality_inventory.py`, `maestro/self_calibration.py` (if still present), `maestro/audit_checks.py`, `maestro/conscious_workspace.py` (if still present), `maestro/gate_capacity.py`, `maestro/gate_observation.py`, `maestro/prompts/plan_fields.py`; `tests/structural_guards.py`, `tests/test_plan_grounding_retired.py` (new), `CLAUDE.md` (the Plan grounding line), and the tests and `docs/self-evolution.md` subsections that pin the retired flag.
   - *Depends on:* 166.4 (lane-chain predecessor, d3 → d4), 166.3.
   - *Acceptance:* (unit) `plan_grounding` is a `RETIRED_CONCEPTS` row and its guard a `RETIRED_GUARDS` row.
   - *Deletes:* `maestro/plan_grounding.py`, `plan_grounding_enabled`.
   - *LOC:* ~ −700 net.

## Testing Strategy

SDK mock critics returning verified, unverified and erroring refutations; replay
over held-out decisions; browser tests for `drafted` filtering.

## Risk Assessment

Critic error is the main risk: fresh contexts, three-outcome verification, the
reversible `obsolete`, operator-fuel REJECT visibility and a forced end on the
priced check (RETIRE at $75 of critic spend, or once its shadow minimums are
met, unless `promote_if` holds; 159 G-D) mitigate it.

## Decisions

### 2026-12-06: build d1 and d2 before G-C closes (operator waiver)

G-C had 6 of its 20 human-decided mints when Thomas waived the wave order for
d1 (166.2) and d2 (166.3). Both lanes are additive and default-off: d1 adds
registry entries with no caller, and d2's critics stay dark until a production
overlay sets `plan_critic_enabled`. Neither changes the mint path G-C measures.
Two limits keep the waiver narrow:

- d3 (166.4) and d4 (166.5) wait for G-C to close. They delete the curator and
  `plan_grounding` from that mint path.
- The shadow flip that opens G-D also waits for G-C to close. Critic spend is
  grouped as Evolution, so an earlier flip would inflate G-C's $ per accepted
  plan tripwire.
