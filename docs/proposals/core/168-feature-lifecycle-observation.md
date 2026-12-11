# 168: Feature Lifecycle — Typed Observation Contracts, a Zero-SDK Observer, and Promote-or-Retire Fuel

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/planning/observation_contracts.py`, new `maestro/planning/observation.py`, new `maestro/planning/lifecycle_edits.py`, new `maestro/planning/observation_status.py`, `maestro/planning/observation_readers.py`, `maestro/flag_lifecycle.py`, `maestro/evolution_fuel.py`, `maestro/loop/self_health.py`, `maestro/cli.py`, `maestro/evolution_submission.py`, `maestro/reality_inventory.py`, `maestro/loop/contemplation.py`, `maestro/audit_checks.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro.toml`, `.claude/commands/rollout.md`, `.claude/commands/graduate-proposal.md`, tests |
| **Depends on** | 163, 166, 167 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Decisions: Feature lifecycle); research `m_lifecycle.md`, `m_design.md` |

## Description

The flag lifecycle (47 experimental, 10 cutover, 32 canaries) has prose criteria
and no evaluator; about 30 horizons fall due by 12-31. This proposal gives each
flag a frozen, content-hashed `ObservationContract`, a pure zero-SDK observer
that is the sole producer of `ObservationVerdict`, an append-only
`data/observations.jsonl` ledger, and a gap door through which a PROMOTE or
RETIRE verdict becomes class-3 fuel. Thomas approves every change.
`OVERHAUL_FLAGS` and `SAFETY_FLAGS` get verdict rows only.

| Verdict | Action |
|---|---|
| PROMOTE / RETIRE (minimum window met, rule holds) | fuel |
| TRIPPED | immediate operator alert plus a `rollback` decide slice |
| INCONCLUSIVE, n ≥ `min_samples` | extend once, then RETIRE by default (never for `SAFETY_FLAGS`) |
| INCONCLUSIVE, n < `min_samples` | HOLD plus dossier |
| UNMEASURABLE | a batched weekly dossier, never a plan |

## Relevant Findings

- `maestro/flag_lifecycle.py` (`ExperimentalFlag`, `CutoverFlag`, `EnvOverlayCanary`) — registries the contract attaches to.
- `maestro/cli.py` (`audit-flags`) — the inert horizon surface rewritten over the ledger.
- `maestro/evolution_fuel.py` (`GapOpener`, `GAP_PREFIXES`, `_OWNER_ID_FORMS`) — the gap door gaining the `observer` opener.
- `maestro/loop/self_health.py` — the detector pre-step where full evaluation runs with host writes allowed.

## Implementation Plan

1. [ ] **Contracts and legacy transcription.** Lane e2. `ObservationContract` (flag, treatment, `ReaderRef`, comparison, `min_samples`, window, `promote_if`, `retire_if`, tripwires, falsifier, paired flags, decommission, `llm_affecting`, `live_scenarios`); legacy entries transcribed in one PR quoting their source; a structural pin requires a contract on every new flag except `OVERHAUL_FLAGS`, with a shrink-only contract-less baseline.
   - *Files:* `maestro/planning/observation_contracts.py` (new), `maestro/flag_lifecycle.py`, `tests/test_observation_contracts.py` (new).
   - *Depends on:* 167.4 (lane-chain predecessor, e1 → e2), 166.2.
   - *Acceptance:* (unit) a new flag without a contract fails the pin; editing a contract changes its hash.
   - *Deletes:* none.
   - *LOC:* ~400.
2. [ ] **Ledger and observer.** Lane e2. `data/observations.jsonl` append-only under `file_lock`, never archived, rows carry `contract_hash`; `started` rows written when the effective `Config` shows the treatment; tripwires in a per-iteration zero-SDK hook; full evaluation in the `self_health` pre-step; `evaluate_contracts` AST-pinned sole verdict producer.
   - *Files:* `maestro/planning/observation.py` (new), `maestro/planning/observation_readers.py` (extend), `maestro/loop/self_health.py` (wiring), `tests/test_observation_observer.py` (new).
   - *Depends on:* 168.1.
   - *Acceptance:* (unit) each verdict row on a fixture ledger; a `SAFETY_FLAGS` member is never default-retired.
   - *Deletes:* none.
   - *LOC:* ~400.
3. [ ] **Gap door, fuel and `required_edits`.** Lane e2. `GapOpener "observer"` with its `GAP_PREFIXES`, `_OWNER_ID_FORMS` and `_TITLE_SUMMARY` rows and the `gap_issue_owner` pin extended; class-3 fuel capped at 1 live lifecycle mint; `lifecycle_edits.required_edits(flag, verb)` sole owner of the nine graduation edits; V5 flag-clause admissions (i)–(iv).
   - *Files:* `maestro/planning/lifecycle_edits.py` (new), `maestro/evolution_fuel.py`, `maestro/planning/plan_validity.py`, `tests/test_lifecycle_edits.py` (new).
   - *Depends on:* 168.2, 167.2.
   - *Acceptance:* (unit) `required_edits` returns all nine edits for collapse; (live) L-A11.
   - *Deletes:* none.
   - *LOC:* ~350.
4. [ ] **Read surfaces and the live-check marker.** Lane e2. `audit-flags` rewritten over the ledger; new `observation-status <flag>`; the ready ping for an `llm_affecting` promote waits for CI and an operator-authored live-check marker whose sha256 Tend verifies against the report.
   - *Files:* `maestro/cli.py` (wiring), `maestro/planning/observation_status.py` (new), `maestro/flag_lifecycle.py`, `maestro/evolution_submission.py`, `maestro/reality_inventory.py`, `maestro/loop/contemplation.py`, `maestro/audit_checks.py` (rule 9), `maestro/config.py`, `maestro/config_settings.py`, `maestro.toml`, `tests/test_observation_status.py` (new).
   - *Depends on:* 168.2.
   - *Acceptance:* (unit) a marker from a non-operator author is ignored; a sha mismatch is refused.
   - *Deletes:* `measure_gate_triggers(n=100)` source, burn-in report helpers, `format_flag_horizon_summary` and its flag, audit rule 9, `flag_graduation_grounding_verdict`, `_FLAG_FLIP_INTENT_RE`, `_FLAG_OFF_INTENT_RE`.
   - *LOC:* ~300.
   - *Observation:* mechanism graduation — at least 15 resolved verdicts with at least 80% `observer_vs_human` agreement.
5. [ ] **Skill ports.** Lane e3. `rollout --flag` emits a typed contract with `live_gate_missing`; `graduate-proposal` uses `observation-status` and `required_edits`, with `--retire` / `--collapse` and a `maestro_owns_graduation` precheck.
   - *Files:* `.claude/commands/rollout.md`, `.claude/commands/graduate-proposal.md`, their pin tests.
   - *Depends on:* 168.4.
   - *Acceptance:* (unit) the command-doc pins reference `required_edits`.
   - *Deletes:* the prose graduation checklist.
   - *LOC:* 0 production.

## Testing Strategy

Fixture ledgers per verdict; readers with an `as_of` cutoff; gap-door pins;
marker author and hash checks with a mocked host.

## Risk Assessment

A self-referential lifecycle could retire its own guards; `OVERHAUL_FLAGS` and
`SAFETY_FLAGS` are excluded, observation fuel ranks below operator fuel, and
UNMEASURABLE never becomes a plan.
