# 162: Refuel and Reframe — Trusted Fuel Classes, Objective-Only Planner Framing, and Per-Caller `setting_sources`

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | shipped |
| **Affects** | `maestro/evolution_fuel.py`, `maestro/fuel_class.py`, `maestro/issues.py`, `maestro/vcs.py`, `maestro/planning/framing.py`, `maestro/setting_sources.py`, `maestro/prompts/defaults.py`, `maestro/evolution.py`, `maestro/sdk.py`, `maestro/providers/`, `maestro/call_policy.py`, `maestro.production.toml`, `maestro/reality_inventory.py`, `maestro/evolution_submission.py`, `maestro/memory.py`, `maestro/prompts/plan_fields.py`, tests |
| **Depends on** | 159, 161, 169, 170 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Decisions: Fuel, Planner and critic framing); research `d_subtract-and-refuel.md`, `r_economics-and-inputs.md`, `t_token-levers.md` |

## Description

Proposal 155's fuel-gated `evolve` mints nothing because no operator login is
trusted, and the planner is framed by an inward self-model and a prompt asking
for "the smallest change to your own code". This proposal turns the fuel on with
typed trust classes, frames the planner and critics with `OBJECTIVE_PROMPT`
only, and lets each caller declare whether it needs CLAUDE.md (T1).

## Relevant Findings

- `maestro/evolution_fuel.py` (`select_evolution_fuel`, `classify_gap_trust`, `FuelClass`, `fuel_class_of`) — the trust check admits only `operator_github_logins`, empty in production.
- `maestro/prompts/defaults.py` (`OBJECTIVE_PROMPT`, `evolution_slot_system`) — the one framing the planner keeps.
- `maestro/sdk.py` (`_build_sdk_options`) — `setting_sources` is unset, so every fresh session pays about 13.5k tokens of CLAUDE.md.

## Implementation Plan

1. [x] **Fuel classes and trust source.** Lane b1 (#4767, `a0ba3b955`). Classes 1 red `maestro:gate`, 2 operator-labelled or operator-opened, 3 observation-due, 4 detector unless operator-labelled; `FuelClass` widened; verify the configured repo owner is `thomas-sodon`. Operator-opened (issue authored by an operator login) counts only when the latest gap-label actor is not the loop's own login: a bot-applied label on an issue Thomas wrote is not class-2 fuel (decided 2026-11-22), because a task session's `gh issue edit --add-label` is not action-gated.
   - *Files:* `CLAUDE.md`, `docs/modules.md`, `docs/self-evolution.md`, `maestro.toml`, `maestro/evolution.py`, `maestro/evolution_fuel.py`, `maestro/fuel_class.py` (new), `maestro/issues.py`, `maestro/vcs.py`, `tests/live/scenario_pack.py`, `tests/test_evolution_fuel_select.py`, `tests/test_fuel_classes.py` (new), `tests/test_fuel_trust_reads.py` (new), `tests/test_fuel_trust_sources.py` (new), `tests/test_fuel_unverified_reason.py` (new), `tests/test_issue_author.py` (new), `tests/test_loop_self_health.py`, `tests/test_vcs_code_host.py`.
   - *Depends on:* 169.1.
   - *Acceptance:* (unit) each class is assigned on a fixture gap; a gap from an untrusted login is never class 2.
   - *Deletes:* none.
   - *LOC:* ~200.
   - *Observation:* operator act — production overlay sets `operator_github_logins = ["thomas-sodon"]` at G-B. Merged as #4770 (`3ad9ea341`, 2026-11-25T22:29Z); deployed 2026-11-25T22:37:41Z (startup 22:38:27Z).
2. [x] **Planner framing.** Lane b2 (#4768, `7fd5459b5`). Planner and critic system prompt is `OBJECTIVE_PROMPT` only with no self-model slab (scoped exception to "Identity context", pinned in a test); inward prompt wording removed. That includes `_OBJECTIVE_DISCIPLINE`'s limitations paragraph ("Only declare limitations your loop can act on…"), which still names a self-directed task (retired in 169.4), declared limitations (whose recording and feedback 169.2 retired) and an identity-prompt budget (the identity prompt is the static `IDENTITY_SLAB` since 170.1). Delete that paragraph and keep the collision-naming paragraph ("Before you mint an evolution proposal, first name the specific shipped symbol…") as the objective's closing rule. Add one diagnosis-first sentence before the safety sentence ("Prefer diagnosis over action: a correctly-filed issue or a disproven assumption is worth more than a speculative fix.", decided 2026-11-23; the loop's own detectors stay class-4 fuel, not the objective).
   - *Files:* `CLAUDE.md`, `docs/modules.md`, `docs/sdk-internals.md`, `docs/self-evolution.md`, `docs/proposals/core/162-refuel-and-reframe.md`, `maestro.toml`, `maestro.production.toml`, `maestro/call_policy.py`, `maestro/config.py`, `maestro/evolution.py` (wiring), `maestro/evolution_submission.py`, `maestro/flag_lifecycle.py`, `maestro/memory.py`, `maestro/planning/framing.py` (new), `maestro/prompts/defaults.py`, `maestro/prompts/plan_fields.py`, `maestro/reality_inventory.py`, `tests/live/scenario_pack.py`, `tests/live/scenarios/S1_propose_plan_shape.json`, `tests/structural_guards.py`, `tests/test_structural_guards.py`, `tests/test_consciousness.py` (`test_objective_prompt_includes_vanity_discipline` asserts the limitations paragraph today; it inverts into the negative pin), `tests/test_memory.py`, `tests/test_generator_reality_grounding.py` (deleted), `tests/test_mint_clearance_retired.py` (new), `tests/test_planner_framing.py` (new), `tests/test_objective_prompt.py`, `tests/test_reality_inventory.py`, `tests/test_single_use_evolution_calls.py`. The comment above `_OBJECTIVE_DISCIPLINE` then describes only the collision-naming rule.
   - *Depends on:* 162.1, 170.1.
   - *Acceptance:* (unit) the planner call's system contains no identity slab; (unit) `OBJECTIVE_PROMPT` no longer contains "Only declare limitations", "self-directed task" or "identity-prompt budget" and still contains the collision-naming rule; (live) L-A4 on the author.
   - *Deletes:* `clear_mint`, `new_capability_names`.
   - *LOC:* ~150.
3. [x] **Per-caller `setting_sources` (T1).** Lane b3 (#4769, `848f34a13`). New `QueryOptions.setting_sources`, declared in provider `Capabilities`; `["project"]` for `REPO_MUTATING`, the author, critics and repo-reasoning callers; `[]` for callers proven not to need it, moved one at a time after parity; a pin keeps tracked `.claude/settings.json` free of hooks and permissions.
   - *Files:* `docs/modules.md`, `docs/sdk-internals.md`, `maestro/call_policy.py`, `maestro/providers/anthropic.py`, `maestro/providers/base.py`, `maestro/providers/capability_gate.py`, `maestro/providers/cli_paced.py`, `maestro/providers/openai.py`, `maestro/sdk.py`, `maestro/setting_sources.py` (new), `tests/test_capability_gating.py`, `tests/test_provider_cli_paced.py`, `tests/test_provider_openai.py`, `tests/test_provider_registry.py`, `tests/test_providers_base.py`, `tests/test_setting_sources.py` (new), `tests/test_transcript_header_fields.py`.
   - *Note:* b3 moved the four probes (`smoke_probe`, `startup_probe`, `rate_limit_idle_probe`, `warning_hold_probe`) to `[]`; every other caller stays `["project"]`. Further moves land one at a time after parity on G-B evidence; `ops_review_lens` and `ops_review_synth` are G-B's pooled candidates.
   - *Depends on:* 162.2.
   - *Acceptance:* (unit) every caller declares its sources; (live) no regression on callers moved to `[]`.
   - *Deletes:* none.
   - *LOC:* ~200.
   - *Observation:* fresh-session floor ≤8k tokens for non-project callers — the median `input_tokens + cache_creation_tokens` over at least 10 cold-write `cost_samples.jsonl` rows (`cost_tracking.is_cold_write`) per moved caller, counted from its move deploy (159, G-B).

## Testing Strategy

Fixture gaps with each label/author combination; prompt assembly asserted with
the SDK mock; per-caller options asserted against the registry.

## Risk Assessment

Turning fuel on can mint plans again; the W-A freeze holds until G-C and V2 caps
live mints at 2. A caller wrongly moved to `[]` loses repo context; moves are one
at a time after a parity check.
