# 163: Mint Workflow v1 — Validator, Honest Abstention, Trigger-Only Refresh and Evidence Lenses

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/planning/plan_validity.py`, new `maestro/planning/plan_refresh.py`, new `maestro/planning/plan_workflow.py`, new `maestro/planning/evidence_tools.py`, new `maestro/planning/lenses.py`, `maestro/vcs.py`, `maestro/memory.py`, `maestro/evolution.py`, `maestro/call_policy.py`, tests |
| **Depends on** | 159, 160, 161, 162 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (V1–V9); research `synth.md`, `critique.md`, `d_ground-first.md`, `r_rejection-taxonomy.md` |

## Description

The mint workflow replaces single-call `propose_plan` and about 12 post-hoc door
arms with stages that refuse an invalid plan *before* a human sees it, and
before money is spent where possible. v1 (this proposal) builds the
deterministic validator (V4–V6), the flat author schema with honest abstention
(V7), the $0 refresh detector that replaces the curator cadence, and the
evidence lenses L1–L6 that kill already-shipped, false-premise and wrong-owner
plans before authoring. Lineage (164), admission (165) and critics (166) follow.

Rejection classes: A already shipped, B false premise, C re-mint, D wrong file,
E live duplicate, F front-runs a cutover, G unsafe mechanism, N not needed or
inward.

| Stage | Cost | What it does | Kills |
|---|---|---|---|
| M0 Admit | $0 | `admit_mint` (proposal 165) | E, saturation, C |
| M1 Frame | $0 | parse the gap (still `mark_untrusted`) into a `ConcernFrame`; too vague → `no_plan:needs_human` | vague gaps |
| M2 Lenses | mostly $0 | L1 shipped (`git_log_search`, `version_archive`, shipped CLI surface); L2 premise (priced, only when a number or config value is cited); L3 lineage; L4 owner; L5 direction; L6 live plans and PRs → `EvidenceBrief` | A–F |
| B1 Route | $0 | `verify_citations`; detector fuel with a verified `already_shipped` / `closed_lineage` abstains with a gap comment; red-gate and operator fuel never abstain at B1 | same, at $0 |
| M3 Author | 1 call | flat schema `decision`, `title`, `edits[{path, symbol, mode}]`, `existing_owner`, `answers_prior[]`, `acceptance_criteria[{text, verify_ref}]`, `out_of_scope[]`, `no_plan_reason`, `evidence[]`; surface `PLANNING_READ_ONLY` | N, placeholders |
| M4 Validate | $0 + ≤1 fix turn | V3–V6; a second failure → obsolete | D, F, over-scope, C |

## Relevant Findings

- `maestro/evolution.py` (`propose_plan`, `_plan_from_spec`, `pin_gap_plan`) — the single-call mint and the gap pin V1 keeps.
- `maestro/evolution_submission.py` (`submit_for_review`, `check_plan_scope`) — door arms measured to catch none of the human-labelled duplicates.
- `maestro/memory.py` (`compute_plan_content_hash`, `refine_plan`) — hash and refine paths the new non-null fields append to.
- `maestro/vcs.py` (`changed_paths`) — the overlap read the refresh detector reuses.
- `maestro/tree_retrieval.py` — the bounded read-only tree server the author surface reuses.

## Implementation Plan

1. [ ] **`plan_validity`.** Lane c1. `check_targets` (V4, virtual tree), `check_shape` (V5 incl. flag clause), `check_criteria` (V6); each refusal routes to `mark_plan_obsolete` with `[invalid:V<n>:<detail>]` and one `gate_activations.jsonl` row.
   - *Files:* `maestro/planning/plan_validity.py` (new), `tests/test_plan_validity.py` (new).
   - *Depends on:* 160.4, 161.2.
   - *Acceptance:* (unit) each V4–V6 clause refuses a seeded fixture; (replay) held-out D ≥70%, F ≥80%, placeholder 100%, ≤3/35 merged refused.
   - *Deletes:* none.
   - *LOC:* ~350.
2. [ ] **$0 refresh detector `plan_refresh`.** Lane c1. Triggers OVERLAP, AGE (`refresh_max_age_days` = 7), PROMOTION, FEEDBACK, CRITIC; ladder: zero-SDK M4 plus L1/L3/L6 over the overlap → restamp `base_sha` / `last_refreshed_at` if clean → `obsolete [stale:shipped:<sha>]` only when one commit touches every edit → priced `revise` (proposal 166) → `obsolete [stale:age]` after 21 days. Only `plan_refresh` may call `Memory.refine_plan` (AST-pinned).
   - *Files:* `maestro/planning/plan_refresh.py` (new), `maestro/memory.py` (normalised fields `base_sha`, `last_refreshed_at`, `refresh_trigger`), `tests/test_plan_refresh.py` (new).
   - *Depends on:* 163.1.
   - *Acceptance:* (unit) an unrelated commit costs 0 calls; an aged clean plan is restamped at $0; (live) L-A9(a)(c).
   - *Deletes:* none (the curator goes in 166.4).
   - *LOC:* ~300.
3. [ ] **Mint M1/M3/M4 and abstention wiring.** Lane c1. `plan_workflow` composes M1, M3 (flat schema, `decision ∈ {plan, no_plan}`) and M4 with ≤1 fix turn behind default-off `plan_workflow_enabled` (in `OVERHAUL_FLAGS`); hash binding appends non-null fields; new caller registered in `CALL_POLICIES` / `EFFORT_TIERS` / `CALLER_GROUPS`.
   - *Files:* `maestro/planning/plan_workflow.py` (new), `maestro/evolution.py` (wiring), `maestro/call_policy.py`, `maestro/memory.py`, `tests/test_plan_workflow.py` (new).
   - *Depends on:* 163.1.
   - *Acceptance:* (unit) `no_plan` writes no plan row; historical content hashes are unchanged; (live) L-A1 (V4–V6), L-A5.
   - *Deletes:* the zero-hit door arms measured at 0 activations.
   - *LOC:* ~350.
4. [ ] **M2 lenses, B1 route and `evidence_tools`.** Lane c4. L1–L6 readers as bounded, capped, read-only evidence tools; B1 routing over `verify_citations`; brief capped by `GAP_CONTEXT_CAPS["evidence_brief"]`.
   - *Files:* `maestro/planning/lenses.py` (new), `maestro/planning/evidence_tools.py` (new), `tests/test_mint_lenses.py` (new).
   - *Depends on:* 163.3, 163.5.
   - *Acceptance:* (unit) a seeded already-shipped detector gap abstains at $0 with a gap comment; operator fuel never abstains at B1; (live) L-A3 (L1 abstain), L-A7.
   - *Deletes:* none.
   - *LOC:* ~400.
5. [ ] **VCS readers.** Lane c4. `VCSClient.git_log_search` (one `-S<noun>` argv each, `--since`, `--`, time cap), `commit_exists`, `show_path`.
   - *Files:* `maestro/vcs.py`, `tests/test_vcs_evidence_readers.py` (new).
   - *Depends on:* 163.3 (lane-chain predecessor, c1 → c4), 161.2.
   - *Acceptance:* (unit) argv shapes pinned; the time cap bounds a slow search.
   - *Deletes:* none.
   - *LOC:* ~120.

## Testing Strategy

`mem_fs` trees and mocked VCS for every validator clause and lens; the SDK mock
for M3; replay thresholds pre-registered for G-C.

## Risk Assessment

A validator false positive refuses a good plan; every refusal is the reversible
`obsolete` with a typed reason, replay bounds merged-plan refusals, and the flag
stays off until G-C.
