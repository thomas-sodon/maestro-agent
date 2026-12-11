# 172: `implement_review` Workflow — Gates Before Review, Read-Only Lenses, Fresh Fix Sessions (T6)

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/workflows/implement_review.py`, `maestro/evolution_quality.py`, `maestro/agent.py`, `maestro/call_policy.py`, `maestro/config.py`, tests |
| **Depends on** | 159, 161, 171 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Layer 3); research `n_task-execution_find.md`, `t_token-levers.md` |

## Description

The `self_review` / `auto_fix` loop reviews before gates run and fixes in the
same bloated session. `implement_review` runs the $0 gates first, reviews with
read-only lenses, and fixes in a fresh session.

- **I1** Session C. **I2 ($0)** `run_quality_gates`, the uncalled-symbol gate and the frame cap; INHERITED reds route to blocked.
- **I3** engine nodes, width 3 (`impl_review_lens`): criteria, wiring, invariant, CI-review (rubric parity with `maestro_review/prompt.py`); the diff input is capped.
- **I4** verified blocking findings go to the injected `auto_fix` callback in a fresh session (T6), looping back to I2. **I5** green → `create_pr`. Clamp $15, 10 calls.

## Relevant Findings

- `maestro/evolution_quality.py` (`self_review`, `converge_to_green`, `_convergence_terminal`, `_check_uncalled_symbol_gate`) — the loop replaced and the terminals kept.

## Implementation Plan

1. [ ] **`implement_review` behind a default-off flag, with T6 (i1).** Register `impl_review_lens`; fresh `auto_fix` session; CLI env output caps for `REPO_MUTATING`; per-node `task_budget_tokens`.
   - *Files:* `maestro/workflows/implement_review.py` (new), `maestro/agent.py` (wiring), `maestro/call_policy.py`, `maestro/config.py`, `tests/test_implement_review.py` (new).
   - *Depends on:* 171.1, 161.2.
   - *Acceptance:* (unit) gates run before any lens; lenses are read-only; (replay) lens replay over 35 merged plus 11 failed plans; (live) L-B4w.
   - *Deletes:* none (legacy goes in 175.2).
   - *LOC:* ~400.
   - *Observation:* kill criteria — more than $30 per merge, or AI-finding laps per merge not below 17 of 35 after 15 merges.

## Testing Strategy

`WorkflowSeam` fake for lenses; mocked gate runner returning own and inherited
reds; the lens replay harness from proposal 160.

## Risk Assessment

A lens miss lets a defect reach a PR; CI review still runs and the legacy loop
stays until G-I's 15-merge observation proves parity.
