# 171: `remediate_pr` Workflow and the `pr_ownership` Re-Home — Facts First, No Outcome Word

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/pr_ownership.py`, `maestro/remediation_tracker.py`, `tests/structural_guards.py`, new `maestro/workflows/remediate_pr.py`, `maestro/pr_facts.py`, `maestro/agent.py`, `maestro/call_policy.py`, `maestro/config.py`, tests |
| **Depends on** | 159, 161, 166 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Target architecture, Layer 1); research `n_pr-remediation_find.md`, `n_pr-remediation_verify.md` |

## Description

Remediation lineage is about 25.5k production LOC; nine layers police one call's
narrated status word while the mechanical outcome authority agreed 33 of 33
times. `remediate_pr` replaces the prompt-and-police design with facts first, a
fix stage that returns no outcome word, and mechanical landing. Before any
deletion, lane i0 re-homes the Layer-1 owners out of `remediation_tracker`.

| Stage | What it does |
|---|---|
| R0 Admit ($0) | `is_pr_settled`, then `classify_pr_owed_act`: `wait-ci` hold; `external-blocked` no-op; `code-owed` → R1; `handoff-ready`, the lap budget, or >2 runs per `(pr, head_sha)` → `assess_pr_salvage` first, H unreachable under `SALVAGE_AND_LAND` |
| R1 Facts ($0) | capped `RemediationFacts`: staleness, merge-tree conflicts, the fork read (moved to `pr_facts`), `ci_diagnosis`, `red_root`, fenced threads |
| R2 Diagnose | engine nodes, width 2: conflict, CI-root and thread lenses |
| R3 Fix | the injected `run()` callback; schema `{edits_made, thread_replies[], no_change_reason}` |
| R4 Verify ($0) | `red_root` ruff and mypy, non-empty diff, clean merge-tree; optional `remediate_verify` may only drop or rewrite replies |
| R5 Land ($0) | push actuators, `verify_push_advanced_remote_head`, reply delivery, mechanical thread resolution, `decide_outcome` |
| H | one handoff per head |

## Relevant Findings

- `maestro/remediation_tracker.py` (`classify_blocker_ownership`, `classify_owned_blocker`, `resolve_push_delivery_marker`, `coerce_verdict_to_settled_on_merge`) — Layer-1 owners living beside code slated for deletion.
- `maestro/prompts/remediation.py` (`merge_truth_first_preamble`) — the 21k-character prompt this replaces.
- `maestro/pr_facts.py` (`assess_pr_salvage`) — the sole give-up veto R0 consults.
- `tests/structural_guards.py` (`_BLOCKER_OWNERSHIP_GUARD`, `_SALVAGE_ORACLE_GUARD`) — guards re-pointed by i0.

## Implementation Plan

1. [ ] **Re-home the Layer-1 owners (i0).** Move `classify_blocker_ownership`, `classify_owned_blocker`, `resolve_push_delivery_marker` and `coerce_verdict_to_settled_on_merge` to `maestro/pr_ownership.py`; re-point the AST guards in the same lane.
   - *Files:* `maestro/pr_ownership.py` (new), `maestro/remediation_tracker.py`, `tests/structural_guards.py`, `tests/test_pr_ownership.py` (new).
   - *Depends on:* none beyond W-D.
   - *Acceptance:* (unit) every guard names `pr_ownership` as the owner and passes; behaviour is unchanged.
   - *Deletes:* none (pure move).
   - *LOC:* ~ 0 net.
2. [ ] **`remediate_pr` R0–R5 behind a default-off flag (i2).** Shadow first, for at least 15 laps beside legacy, with every verdict divergence adjudicated (159, G-I); callers `remediate_diagnose` and `remediate_verify` registered; the salvage guard pins H behind `assess_pr_salvage`.
   - *Files:* `maestro/workflows/remediate_pr.py` (new), `maestro/pr_facts.py` (fork read), `maestro/agent.py` (wiring), `maestro/call_policy.py`, `maestro/config.py`, `tests/test_remediate_pr.py` (new).
   - *Depends on:* 172.1 (lane-chain predecessor, i1 → i2), 171.1, 161.2.
   - *Acceptance:* (unit) R3's schema has no outcome word; an own-red head is never pushed; (live) L-B3w (a)–(g).
   - *Deletes:* none (legacy goes in 175.1 once G-I's `remediate_pr` observation closes).
   - *LOC:* ~400.
   - *Observation:* minimum sample 15 shadow laps, then 10 merged own PRs through the workflow; kill criteria — more than 1.6 laps per merged PR; any single push of an own-red head; a "delivered" claim without the remote head advancing; more than 1 H per `(pr, head)`.

## Testing Strategy

R0 per-head, code-owed and salvage-veto unit tests that become the
`RETIRED_GUARDS` covering tests in 175.1; mocked VCS and host for R5.

## Risk Assessment

Remediation lands real PRs; the workflow ships off, runs in shadow, and the
legacy path is deleted only after its G-I observation closes: 15 shadow laps, then
10 merged own PRs, with no tripwire hit.
