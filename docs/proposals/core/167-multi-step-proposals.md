# 167: Multi-Step Proposals — Slices Minted Through the Mint Workflow, Settled by Merge Truth

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/planning/slice_settlement.py`, new `maestro/planning/proposal_check.py`, new `maestro/planning/proposal_decision.py`, `maestro/agent.py`, `maestro/memory.py`, `maestro/types.py`, `maestro/evolution.py`, `maestro/loop/implementation.py`, `maestro/plan_review_message.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro/evolution_submission.py`, `maestro/loop/contemplation.py`, `maestro/loop/self_health.py`, `tests/structural_guards.py`, tests |
| **Depends on** | 163, 166 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Decisions: Multi-step plans); supersedes the slicing machinery of [118](118-multi-pr-evolution-proposals.md); research `m_multistep.md`, `m_design.md` |

**Production canary (2026-12-09, Thomas's decision):** `multi_pr_proposals_enabled = true` in `maestro.production.toml` (a `PROD_ONLY_CANARIES` entry), riding on `plan_workflow_enabled`, so the mint author may answer a slice chain in production.

## Description

Multi-PR proposals (118) are off, have never run, and a closed-but-unmerged slice
PR advances the chain. This proposal reuses and fixes that machinery: slices are
minted only through the mint workflow, each slice settles through
`is_pr_settled`, and a closed-unlanded slice pauses the proposal instead of
advancing it. `multi_pr_proposals_enabled` folds into `plan_workflow_enabled`.

Slice kinds are `change | rollout | observe | decide`. A `decide` slice is
minted up front; its `verb ∈ {promote, retire, collapse, rollback}` is set when
the verdict arrives. `depends_on` is strictly serial in v1;
`_MAX_PROPOSAL_SLICES` goes to 6.

## Relevant Findings

- `maestro/evolution.py` (`propose_plan_chain`, `submit_proposal_chain`, `promote_slice`) — the forked chain prompt and schema.
- `maestro/agent.py` (`_slice_pr_settled` wrapper) — the settlement read that ignores a closed-unlanded PR.
- `maestro/memory.py` (`EvolutionProposal`) — the proposal record gaining `paused`.
- `maestro/plan_review_message.py` (`compose_review_message`) — gains the proposal block.

## Implementation Plan

1. [ ] **`slice_settlement` and the `paused` / `observing` literals.** Lane a8, flag off. `slice_settlement() -> LANDED | CLOSED_UNLANDED | OPEN | NO_PR` over `is_pr_settled(n).branch_landed`; replaces `_slice_pr_settled` and its `agent.py` wrapper; CLOSED_UNLANDED pauses; adds plan status `observing` and proposal status `paused`.
   - *Files:* `maestro/planning/slice_settlement.py` (new), `maestro/agent.py` (wiring), `maestro/types.py`, `maestro/memory.py`, `tests/test_slice_settlement.py` (new), `maestro/loop/implementation.py`.
   - *Depends on:* none (stacks on a1).
   - *Acceptance:* (unit) a closed-unlanded slice PR yields CLOSED_UNLANDED and never promotes the next slice.
   - *Deletes:* `_slice_pr_settled`.
   - *LOC:* ~200.
2. [ ] **Proposal author contract and `check_proposal`.** Lane e1. M3 gains `decision: "proposal"` with `proposal_title`, `proposal_goal`, `slices[≤6]{kind, verb?, title, edits, acceptance_criteria, ships_alone, observation}`; `check_proposal` refuses an unneeded split, a slice without `ships_alone`, overlapping symbols without a dependency, a flag landed without an observe slice and contract, a rollout without a contract or canary justification.
   - *Files:* `maestro/planning/proposal_check.py` (new), `maestro/planning/plan_workflow.py`, `tests/test_proposal_check.py` (new).
   - *Depends on:* 167.1, 166.3.
   - *Acceptance:* (unit) each refusal fires on a seeded proposal; (live) L-A10.
   - *Deletes:* none.
   - *LOC:* ~300.
3. [ ] **Review block, PROMOTION and pause replies.** Lane e1. `compose_review_message` proposal block; head slice binds `decomposition_hash`; later slices approved separately with a `DRIFT` banner; promotion runs zero-SDK M4 then `plan_refresh` PROMOTION; pause uses the `ask_thomas` flow with a `ProposalDecision` parser (`replan | abandon | hold YYYY-MM-DD`); 21 days without reply → `abandoned`.
   - *Files:* `maestro/plan_review_message.py`, `maestro/loop/implementation.py` (wiring), `maestro/planning/proposal_decision.py` (new), `tests/test_proposal_promotion.py` (new).
   - *Depends on:* 167.2.
   - *Acceptance:* (unit) a slice departing from its approved tuple carries `DRIFT`; a `hold` reply parses to a date.
   - *Deletes:* none.
   - *LOC:* ~300.
4. [ ] **Delete the forked chain path.** Lane e1. Delete `propose_plan_chain`'s prompt and schema and fold `multi_pr_proposals_enabled` into `plan_workflow_enabled`; remove `slicing` after the default changes; fix three stale docstrings.
   - *Files:* `maestro/evolution.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `tests/test_chain_fork_retired.py` (new), `maestro/evolution_submission.py`, `maestro/loop/contemplation.py` (if still present), `maestro/loop/self_health.py`, `maestro/loop/implementation.py`, `tests/structural_guards.py`, and the tests and `docs/self-evolution.md` subsections that pin the retired flag.
   - *Depends on:* 167.3.
   - *Acceptance:* (unit) the deleted names are `RETIRED_CONCEPTS` rows.
   - *Deletes:* `propose_plan_chain` prompt and schema, `multi_pr_proposals_enabled`.
   - *LOC:* ~ −400 net.

## Testing Strategy

Mocked `is_pr_settled` for every settlement state; seeded proposals for every
`check_proposal` refusal; reply-parser table tests.

## Risk Assessment

A wrong settlement read could advance a chain past an unmerged slice; settlement
reads only the merge-truth chokepoint and CLOSED_UNLANDED pauses rather than
completes.
