# 165: Mint Admission — Reviewable WIP Decided Before the Priced Call

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/planning/plan_admission.py`, `maestro/evolution_fuel.py`, `maestro/evolution.py`, `maestro/generation_gate.py`, `maestro/memory.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `maestro/agent.py`, `maestro/loop/implementation.py`, `maestro/loop/self_health.py`, `maestro/evolution_submission.py`, `tests/structural_guards.py`, tests |
| **Depends on** | 163, 164 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (V2); research `r_gate-inventory.md`, `r_economics-and-inputs.md` |

## Description

503 saturation refusals came after the priced call. Admission (M0) decides
reviewable WIP before any spend: at most 2 live mints, 1 slot per
gap-pinned proposal (a pre-mint plan with no gap issue holds none), red
gate may exceed by 1, 1 per gap, within `max_plans_per_gap`, refusing
while throttled. It counts the new inert `drafted` status and replaces the
`pending_gap_plan` fuel skip that pins effective WIP at 1 today.

## Relevant Findings

- `maestro/evolution_fuel.py` (`select_evolution_fuel`, the `pending_gap_plan` skip) — the skip this replaces.
- `maestro/evolution.py` (`_pre_mint_generation_verdict`) — the pre-mint arms this collapses.
- `maestro/generation_gate.py` — the generation gate collapsed with its overlay lines.
- `maestro/evolution.py` (`_slice_scope_rejected_plan`) — the scope-slicing fallback deleted here.

## Implementation Plan

1. [ ] **`admit_mint` and the `drafted` status.** Lane c3. WIP primacy, live slots counting `drafted`, per-gap, budget and pre-spend lineage; `drafted` excluded from pending and approve surfaces.
   - *Files:* `maestro/planning/plan_admission.py` (new; also appends `fuel_selections.jsonl`), `maestro/memory.py` (status literal), `maestro/evolution_fuel.py` (wiring), `tests/test_plan_admission.py` (new).
   - *Depends on:* 164.2 (lane-chain predecessor, c2 → c3), 164.1.
   - *Acceptance:* (unit) a third live mint is refused pre-spend; red-gate fuel is admitted at cap+1; (unit) each fuel selection appends one `fuel_selections.jsonl` row (gap, `FuelClass`, latest gap-label actor, admitted or refused), the reader for 159's G-C fuel count; (replay) held-out E ≥60%.
   - *Deletes:* the `pending_gap_plan` fuel skip.
   - *LOC:* ~250.
2. [ ] **Delete the superseded pre-mint arms.** Lane c3. Remove the `_pre_mint_generation_verdict` arms, `_slice_scope_rejected_plan`, and collapse `generation_gate` with its overlay lines in the same PR.
   - *Files:* `maestro/evolution.py`, `maestro/generation_gate.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `tests/test_pre_mint_arms_retired.py` (new), `maestro/agent.py`, `maestro/loop/implementation.py`, `maestro/loop/self_health.py`, `maestro/evolution_submission.py`, `maestro/memory.py`, `tests/structural_guards.py`, and the tests and `docs/self-evolution.md` subsections that pin the retired flag.
   - *Depends on:* 165.1.
   - *Acceptance:* (unit) the deleted names are in `RETIRED_CONCEPTS` and absent under `maestro/`.
   - *Deletes:* `_pre_mint_generation_verdict` arms, `_slice_scope_rejected_plan`, `pre_mint_generation_gate_enabled`, the saturation guards' live path.
   - *LOC:* ~ −600 net.

## Testing Strategy

Fixture plan ledgers at each slot count; overlay parity test proves no orphaned
overlay key survives (`config_settings` is `extra="forbid"`).

## Risk Assessment

A wrongly counted slot starves minting; decision counts in `plan-validity` make
starvation visible, and the cap is an operator act at G-C.
