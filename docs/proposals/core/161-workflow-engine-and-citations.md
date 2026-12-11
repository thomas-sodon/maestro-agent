# 161: Workflow Engine and Citations — One Read-Only Fan-Out Engine Every LLM-Judgment Path Composes

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/workflows/engine.py`, new `maestro/workflows/citations.py`, `maestro/sdk.py`, `maestro/taint.py`, `maestro/model_profiles.py`, `maestro/cost_tracking.py`, `maestro/call_policy.py`, `maestro/tool_surface.py`, `maestro.toml`, `maestro/config_settings.py`, `maestro/cli.py`, `maestro/agent.py`, `maestro/evolution.py`, `tests/structural_guards.py`, tests |
| **Depends on** | 159, 160 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Target architecture, Layer 2); research `w_design.md`, `w_sdk-seams.md`, `w_verify.md`, `t_token-levers.md` |

## Description

Every workflow in the family composes one engine: plain Python over
`call_policy.single_use_call`, fanning read-only nodes out under a run-local
semaphore, joining them in two passes, halting with a typed reason, and
verifying every citation a node returns before anything downstream may act on
it. The engine never mutates; a workflow that edits code receives its single
mutating stage as a callback wired in `agent.py`.

This proposal also carries T0 (truthful metering) and T2 (tier hygiene by
collapsing three canaries), because both edit the same SDK and policy seams.

## Relevant Findings

- `maestro/call_policy.py` (`single_use_call`, `CALL_POLICIES`, `EFFORT_TIERS`, `CALLER_GROUPS`) — the session-attached single-use seam the engine composes over.
- `maestro/sdk.py` (`_finalize_usage`, `QueryUsage`) — usage capture that today books no per-TTL cache split and no output on early exit.
- `maestro/taint.py` (`mark_untrusted`, `UNTRUSTED_SOURCES`) — the fence owner the `"workflow_node"` kind joins.
- `maestro/tool_surface.py` (`NAMED_SURFACES`, `action_gated_phases`) — surfaces the engine's read-only rule is checked against.
- `maestro/loop/iteration.py` (`_TRANSIENT_SDK_CATEGORIES`) — the transient classification a node error is joined through.

## Implementation Plan

1. [x] **Engine.** Lane a3. `fan_out(nodes, width)` takes a run-local semaphore before `create_session`; two-pass joins with no `return_exceptions` swallowing; `WorkflowRun(budget_usd, max_calls, throttled)` with typed halts `BUDGET | CALLS | THROTTLE`; `WorkflowSeam` protocol plus a fake; node output re-fenced as `"workflow_node"` taint with no default parent-taint flag.
   - *Files:* `maestro/workflows/engine.py` (new), `maestro/taint.py`, `tests/test_workflow_engine.py` (new).
   - *Depends on:* 160.6 (lane-chain predecessor, a4 → a3), 160.1.
   - *Acceptance:* (unit) fan-out never exceeds width; a non-transient node error crashes; each halt kind is reported; (live) L-W0 fan-out bound and typed halt.
   - *Deletes:* none.
   - *LOC:* ~300.
2. [x] **Citations verifier.** Lane a3. `verify_citations` checks each kind — `find_definition`, plan-id lookup, `VCSClient.commit_exists` / `show_path` plus quote-substring, an allowlisted reader re-run — and returns `VERIFIED`, `UNVERIFIED` (counts as KEEP) or `VERIFIER_ERROR` (fail loud). AST guard: nothing under `maestro/workflows/` or `maestro/planning/` imports `sdk.query`, `executor` or `tool_gating`, even transitively.
   - *Files:* `maestro/workflows/citations.py` (new), `tests/test_workflow_citations.py` (new), `tests/test_workflow_import_purity.py` (new).
   - *Depends on:* 161.1.
   - *Acceptance:* (unit) each citation kind yields each of the three outcomes on a seeded fixture; the transitive import guard fires on a seeded import.
   - *Deletes:* none.
   - *LOC:* ~250.
3. [x] **`run_label` and T0 truthful metering.** Lane a3. New `QueryUsage.run_label`; capture the per-TTL cache-creation split and price each part; book real output on early exit; a floor canary and a cold-write counter; `cost-report` groups by `run_label`. The throttle budget after T0 is decision D13.
   - *Files:* `maestro/sdk.py`, `maestro/model_profiles.py`, `maestro/cost_tracking.py`, `maestro/cli.py` (`cost-report` wiring), `tests/test_t0_metering.py` (new).
   - *Depends on:* 161.1.
   - *Acceptance:* (unit) a fixture usage block with both TTL buckets is priced per bucket; an early-exit call books its output; (live) L-S4 floor canary recorded.
   - *Deletes:* none.
   - *LOC:* ~250.
   - *Observation:* booked spend expected ≈ +30%; the throttle budget is re-decided (D13).
   - *Status:* steps 1–3 landed together in PR #4715 (2026-11-10). D13: Thomas kept `[loop] max_loop_budget_usd_per_hour` unchanged for now, to be revisited once spend metered under T0 has been observed.
   - *Size exemption (steps 1–3, lane a3):* the lane ships as one PR of about 920 production lines, over the umbrella's ~400-LOC lane rule. Steps 2 and 3 build on step 1's engine and seam, so a split would ship the engine with no verifier or metering; Thomas accepted the size on 2026-11-10.
4. [ ] **Collapse three canaries (T2).** Lane a5. Collapse `single_use_evolution_calls_enabled`, `enforced_tool_surface_enabled` and `call_policy_resolution_enabled` to on, deleting their off-branches and overlay lines; fix stale `"high"` effort literals.
   - *Files:* `maestro/config.py`, `maestro.toml`, `maestro.production.toml`, `maestro/call_policy.py`, `maestro/tool_surface.py`, `maestro/flag_lifecycle.py`, `tests/test_t2_canary_collapse.py` (new), `maestro/config_settings.py`, `maestro/cli.py`, `maestro/agent.py`, `maestro/evolution.py`, `tests/structural_guards.py`.
   - *Depends on:* none (stacks on a1).
   - *Acceptance:* (unit) surface enforcement is unconditional; the three flags are in `RETIRED_CONCEPTS` and absent from `Config`.
   - *Deletes:* the three flags and their off-branches.
   - *LOC:* ~ −300 net.

## Testing Strategy

`WorkflowSeam` fake drives every engine test with no SDK; citation kinds are
tested against `mem_fs` trees and a mocked `VCSClient`; metering against fixture
usage blocks.

## Risk Assessment

Write creep into the engine is the main risk; the transitive import guard, the
empty-builtin surface rule and the injected-callback rule mitigate it. A wrong
pricing split misstates spend; T0 is measurement-only and the throttle budget is
re-decided explicitly.
