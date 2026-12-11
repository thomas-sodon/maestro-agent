# 170: `SelfModel` Split and `operational_review` — Mechanical Loop State Out, On-Demand Review In

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | shipped |
| **Affects** | `maestro/consciousness.py`, new `maestro/loop_state.py`, `maestro/migration.py`, new `maestro/workflows/operational_review.py`, `maestro/cli.py`, `maestro/loop/operational_review_trigger.py`, `maestro/call_policy.py`, tests |
| **Depends on** | 159, 161, 169 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Decisions: Retirements); research `n_reflection-consciousness_verify.md`, `n_measurement-surface_find.md` |

## Description

> Status updated to shipped on 2026-11-20 by /update-proposals — see [README.md](../README.md#shipped) for the landing record.

`SelfModel` mixes mechanical loop state (request queues, counters) with prose the
retirements delete. r1 moves the mechanical fields to `loop_state.json` through
a fifth unconditional `ensure_schema` step; the prose becomes a static
operator-text slab plus `OBJECTIVE_PROMPT`. r6 adds `operational_review`, a
read-only, on-demand workflow that replaces reflection's useful half.

## Relevant Findings

- `maestro/consciousness.py` (`Consciousness.mutate_self_model`, `get_identity_prompt`) — the self-model RMW and identity slabs.
- `maestro/migration.py` (`ensure_schema`) — four unconditional data-moving steps today.
- `maestro/health_check.py` (`summarize_health`), `maestro/reality_inventory.py`, `maestro/deed_ledger.py` — inputs the evidence pack reuses.

## Implementation Plan

1. [x] **`SelfModel` split (r1).** New `loop_state.json` written with `atomic_write` under `file_lock` through its own `mutate`; a fifth unconditional `ensure_schema` step moves the data; prose becomes a static slab.
   - *Files:* `maestro/loop_state.py` (new), `maestro/consciousness.py`, `maestro/migration.py`, `tests/test_loop_state.py` (new).
   - *Depends on:* 169.1.
   - *Acceptance:* (unit) a legacy self-model fixture migrates its queues and counters once and idempotently.
   - *Deletes:* the mechanical fields from `SelfModel`.
   - *LOC:* ~300.
2. [x] **`operational_review` (r6).** Triggered by `maestro operational-review` or Telegram `/review` (chat-id authorised, refused while `budget_throttle_active`, one run per 24 hours). Stage 0 ($0) builds a capped evidence pack from `caller_spend`, `reality_inventory`, gate triggers, `deed_ledger`, `pr_owed_act`, `version_archive` and `summarize_health`; Stage 1 four lenses (spend vs outcome, impact, stuck work, inward drift); Stage 2 a critic recomputing every figure; Stage 3 writes to `messages.jsonl`. Framing `OBJECTIVE_PROMPT` only; never writes the self-model; never opens a gap; clamp $3.
   - *Files:* `maestro/workflows/operational_review.py` (new), `maestro/cli.py` (wiring), `maestro/loop/operational_review_trigger.py` (`handle_review_command`, dispatched from `maestro/loop/iteration.py`), `maestro/call_policy.py`, `tests/test_operational_review.py` (new).
   - *Depends on:* 169.2 (lane-chain predecessor), 161.2, 170.1.
   - *Acceptance:* (unit) a figure the critic cannot recompute is dropped; the throttle refuses the Telegram trigger; (live) L-B5w — every figure in the posted review recomputes when the harness re-judges it (critic drops are recorded, not failed; clarified 2026-11-25), 0 self-model writes, 0 gap opens.
   - *Deletes:* none (reflection goes in 169.2).
   - *LOC:* ~350.

## Testing Strategy

Migration fixtures under `mem_fs`; the `WorkflowSeam` fake for the review lenses
and critic; Telegram authorisation and throttle refusals.

## Risk Assessment

A failed migration could drop queued requests; the step is idempotent, runs
under `file_lock`, and is tested on legacy fixtures.
