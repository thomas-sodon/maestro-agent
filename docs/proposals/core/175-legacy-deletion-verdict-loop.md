# 175: Legacy Deletion (W-J), the Verdict Loop, and the Last Token Levers (T5/T7)

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/planning/disagreement_corpus.py`, `maestro/prompts/remediation.py`, `maestro/outcome_grounding.py`, `maestro/escalation_bridge.py`, `maestro/standdown_validity.py`, `maestro/loop/pr_remediation.py`, `maestro/evolution_quality.py`, `maestro_review/`, `maestro/evolution_submission.py`, `maestro/sdk.py`, `maestro/model_profiles.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `tests/structural_guards.py`, `maestro/evolution.py`, `maestro/loop/implementation.py`, tests |
| **Depends on** | 166, 171, 172, 173 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Risks 1–2); supersedes the door pieces of [114](114-plan-premise-grounding.md), [120](120-govern-plan-generator.md), [136](136-ground-generator-in-tree.md), [143](143-grounded-planning.md); research `n_synth.md`, `t_token-levers.md` |

## Description

After each replacement workflow's G-I observation closes (159, Gate observations), W-J deletes the legacy
it replaced, one lane per component, disjoint by module. Each deletion lane adds
its `RETIRED_CONCEPTS` and `RETIRED_GUARDS` rows, so every incident fix the
legacy encoded maps to a covering test or live row. W-G then closes the verdict
loop and lands the last token levers. Expected net across the overhaul: about
−33k production LOC (±15%).

## Relevant Findings

- `maestro/prompts/remediation.py`, `maestro/outcome_grounding.py`, `maestro/escalation_bridge.py`, `maestro/standdown_validity.py` — the narration-policing layers `remediate_pr` replaces.
- `maestro/evolution_submission.py` (`submit_for_review`, `_DOOR_REFUSAL_REASON_TABLE`) — the plan thicket.
- `tests/structural_guards.py` (`RETIRED_GUARDS`) — the registry each lane extends.

## Implementation Plan

1. [ ] **Remediation legacy.** The prompt preamble and formatters; narrative binds; the costume, stood-down and repetition dequeue gates (merge-block and ready become R0 routes); the `RemediationTracker` no-op ladder; the escalation message zoo; remediation sensor families; the fetch-before-word gate and fork/fetch-truth ledgers; `standdown_validity` and `prune_refuted_standdowns`; the `orphaned_cure` sweep and rule.
   - *Files:* the modules above, `tests/structural_guards.py`, `tests/test_remediation_legacy_retired.py` (new).
   - *Depends on:* 171.2 (once G-I's `remediate_pr` observation closes: 15 shadow laps, then 10 merged own PRs, no tripwire; and zero legacy-caller calls over its last 10 laps).
   - *Acceptance:* (unit) `RETIRED_GUARDS` rows for the costume gate, #3971, #3528, fetch-missing and unsolicited handoffs each name a passing covering test; (live) L-B3w full.
   - *Deletes:* the listed legacy.
   - *LOC:* ~ −4k net.
2. [ ] **`implement_review` legacy.** `self_review`, the `auto_fix` orchestration and the `self_review_*` flags.
   - *Files:* `maestro/evolution_quality.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `tests/test_self_review_retired.py` (new), `maestro/evolution.py`, `maestro/loop/implementation.py`.
   - *Depends on:* 172.1 (once G-I's `implement_review` observation closes at 15 merges; and zero `self_review` / `auto_fix` calls over its last 10 merges).
   - *Acceptance:* (unit) retired names banned; L-B4w passes.
   - *Deletes:* the listed legacy.
   - *LOC:* ~ −1k net.
3. [ ] **`review_pr` legacy.** The old single-call `review()`.
   - *Files:* `maestro_review/`, `tests/test_maestro_review/test_single_call_retired.py` (new).
   - *Depends on:* 173.1 (once G-I's `review_pr` observation closes at 40 shadowed PRs, 8 of them over 80k; the single-call `review()` has no maestro cost caller, so legacy-dead is read from the code-review workflow runs).
   - *Acceptance:* (unit) `code-review.yml` calls only the workflow.
   - *Deletes:* `review()`.
   - *LOC:* ~ −300 net.
4. [ ] **Plan thicket.** Cut `submit_for_review` under 300 lines; delete the `sweep_*` passes, the `_DOOR_REFUSAL_REASON_TABLE` live path, and the door pieces of 114, 120, 136 and 143, retiring the still-live production canaries `generator_reality_grounding_enabled` (136) and `grounded_planning_enabled` (143).
   - *Files:* `maestro/evolution_submission.py`, `maestro/evolution.py`, `maestro/reality_inventory.py`, `maestro/tree_retrieval.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `maestro/prompts/grounded_planning.py`, `maestro/prompts/plan_fields.py`, `maestro/providers/capability_gate.py`, `tests/test_config_flag_lifecycle.py`, `tests/test_flag_lifecycle.py`, `tests/test_grounded_planning.py`, `tests/test_generator_reality_grounding.py`, `tests/test_config.py`, `tests/component/test_config_integration.py`, `tests/test_capability_gating.py`, `tests/test_curate_phase.py`, `tests/test_evolution.py`, `tests/test_gap_attempts.py`, `docs/self-evolution.md` (the two canary subsections), `CLAUDE.md` (the Grounded planning invariant line), `docs/modules.md` (the `tree_retrieval` row), `tests/test_plan_thicket_retired.py` (new).
   - *Depends on:* 166.5, 165.2.
   - *Acceptance:* (replay) the 40-row fixture is no worse.
   - *Deletes:* the listed legacy, plus the `generator_reality_grounding_enabled`, `grounded_planning_enabled` and dependent `grounded_planning_rejection_tool_enabled` flags and the `grounded_planning_callers` key (config fields, `PROD_ONLY_CANARIES` entries, TOML lines).
   - *LOC:* ~ −5k net.
5. [ ] **Disagreement corpus (g1).** `critic_vs_human` and `observer_vs_human` rows feed a disagreement corpus; optional V-criterion / close-lineage reject checkboxes via `update_plan_status` (D7).
   - *Files:* `maestro/planning/disagreement_corpus.py` (new), `tests/test_disagreement_corpus.py` (new).
   - *Depends on:* 166.3, 168.2.
   - *Acceptance:* (unit) each human decision yields one corpus row.
   - *Deletes:* none.
   - *LOC:* ~200.
6. [ ] **Critic prompt versioning (g2).** Version the K1–K3 rubric so replay attributes a decision to the rubric that made it.
   - *Files:* `maestro/prompts/plan_critic.py`, `tests/test_plan_critic_versioning.py` (new).
   - *Depends on:* 175.5.
   - *Acceptance:* (unit) a rubric edit without a version bump fails the pin.
   - *Deletes:* none.
   - *LOC:* ~100.
7. [ ] **T5 five-minute cache TTL (g3).** New `QueryOptions.env` with `CLAUDE_CODE_PROMPT_CACHE_TTL=5m` for tight-turn sessions.
   - *Files:* `maestro/sdk.py`, `maestro/call_policy.py`, `tests/test_cache_ttl_env.py` (new).
   - *Depends on:* 161.3.
   - *Acceptance:* (unit) only declared tight-turn callers carry the env.
   - *Deletes:* none.
   - *LOC:* ~100.
   - *Observation:* −37.5% cache writes on those sessions, over at least 30 sessions per declared caller against the immediately preceding 30 of the same caller in the same freeze state (G-G).
8. [ ] **T7 `claude-opus-5-5` (g4).** Admitted at $4 / $20 / $0.2, gated on `plan-eval` plus the full live suite at k=5 (D14).
   - *Files:* `maestro/model_profiles.py`, `maestro.toml`, `tests/test_model_admission.py` (new).
   - *Depends on:* 175.7.
   - *Acceptance:* (replay) `plan-eval` no worse; (live) full suite at k=5.
   - *Deletes:* none.
   - *LOC:* ~50.

## Testing Strategy

Every deletion lane extends `RETIRED_GUARDS` and passes
`tests/test_retired_guard_coverage.py`; G-J requires the 40-row fixture no
worse and the full live suite.

## Risk Assessment

Losing an incident fix is the main risk; a deletion lane cannot merge without
its `RETIRED_GUARDS` rows naming a covering test, and no live remediation guard
is deleted before its replacement's G-I observation closes.
