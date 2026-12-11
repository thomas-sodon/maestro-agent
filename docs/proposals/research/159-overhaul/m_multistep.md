# Multi-step (multi-PR) evolution machinery: map, data and gaps for the overhaul

## 1. Bottom line

- **The code is there, but it is turned off and has never run in production.** Proposal 118 (`docs/proposals/core/118-multi-pr-evolution-proposals.md`) is at `burn-in:ready`, and Steps 1–6 landed in PR #3604. Everything runs behind `[loop] multi_pr_proposals_enabled`, which defaults to `false` in `maestro/config.py` and `maestro.toml`. Neither `maestro.production.toml` sets it, so production is off.
- **Production has no chain data at all.** In `/home/maestro/maestro/data/evolution_plans.jsonl` (895 rows): 0 rows have `parent_plan_id` set, every row has `phase_index` 0, and 0 are `obsolete` with the "Superseded by multi-PR proposal" reason. There is no `evolution_proposals.jsonl`, and `events.jsonl` has no `proposal_chain`, `slice_promotion` or `slice_rollout` events. `/home/maestro/data.bak` (283 rows) also has 0 slices.
- **Even with the flag on, nothing would mint today.** `evolve_with_fuel` is the only path into chain emission at mint time, and it runs only on trusted gap fuel. `operator_github_logins = []` in prod `maestro.toml`, so no gap is selected.
- **There is demand for something like this.** 114 of 895 plans list more than 3 non-test, non-doc files. Their outcomes: 3 merged, 47 rejected, 60 obsolete, 2 failed, 2 blocked. That is a 6% merge rate among decided plans, against 18% (32/175) for plans with 3 or fewer core files. The 35 merged plans have a median of 2 files and a maximum of 6. Under the overhaul's V5 (at most 3 core files), all 114 would be refused, so a chain is where that kind of intent has to go.
- **No rejection names size as the reason.** 0 rejection reasons match "too large/big/broad" or "multi-PR". The 8 that match "split" are false positives. 4 say "owned by in-flight proposal N; Thomas is completing it". So multi-step work is currently done by humans through `docs/proposals` and the `/proposal-build-chain` workflow, not by Maestro.

## 2. How the machinery works today

**Data model**
- `EvolutionPlan` (`maestro/memory.py`) has `parent_plan_id: str | None = None` and `phase_index: int = 0`. Both are left out of `compute_plan_content_hash` on purpose, so linking a plan into a chain does not invalidate its approval (`docs/self-evolution.md`, "Multi-phase planning slice-linkage").
- `EvolutionProposal` (`memory.py`) has `proposal_id`, `title`, `goal`, `status` and `created_at`. It is stored in `evolution_proposals.jsonl` (`_evolution_proposals_path`). Slice content lives only in the plan store; `Memory.get_slices_for_proposal` filters by `parent_plan_id` and sorts by `phase_index`.
- `EvolutionProposalStatus` (`types.py`) is `slicing | rolling_out | complete | abandoned`. `slicing` is never used: `propose_plan_chain` mints proposals directly as `rolling_out`.
- `PlanStatus "sliced"` (`types.py`) is deliberately left out of every allowlist (`LIVE_STATUSES`, `get_pending_plans`, the dashboard, implementation). One exception: `submit_for_review`'s exact-title dedup is a denylist, so it does see dormant slices.
- **Stale docstrings.** `EvolutionProposal` says "Nothing in the loop reads or writes a proposal yet", and `next_eligible_slice` says "Nothing in the loop calls this yet". Both are now false.

**Two ways a chain gets minted** (only when the flag is on)
1. **At mint time.** `loop/self_health.evolve_with_fuel` calls `EvolutionEngine.propose_plan_chain(f"Close this capability gap:\n{block}", gap_pinned=True)` instead of `propose_plan`.
   - The flagged path skips the conscious-moment delivery and citation check (proposal 130).
   - The schema lets the model answer `multi_pr: false` (one plan) or `multi_pr: true` with `proposal_title`, `proposal_goal` and 2 to `_MAX_PROPOSAL_SLICES = 5` slices.
   - A reply with fewer than 2 valid slices collapses to one plan.
   - Every slice goes through `_plan_from_spec` and is pinned with `pin_gap_plan`.
   - The prompt is a **separate, forked copy** of the planning prompt. It keeps the old framing: "Propose your next self-improvement", "MINIMALISM", plan-scope verb rules.
2. **After approval, when the scope gate rejects a plan.** In `loop/implementation.implement_plan`, a plan that fails `check_plan_scope_detailed` with `failure_count == 0`, is not itself a slice, and has the flag on goes to `_slice_scope_rejected_plan`. That function:
   - consults `agent._pre_mint_generation_verdict()` first;
   - calls `propose_plan_chain` with no tools, using an intent built from the rejected plan;
   - on success, marks the original `obsolete` with `SUPERSEDED_BY_PROPOSAL_PREFIX` (`allow_approved=True`);
   - otherwise falls back to `_replan_for_scope`.
   - The human approval of the original is spent, and the new head slice goes back to `pending_review`.

**Submission: `EvolutionEngine.submit_proposal_chain`**
- It submits the head slice (phase 0) through the normal `submit_for_review` with `self_initiated=True` and passes `exempt_saturation` through.
- It then re-reads `get_pending_plans()` to confirm the head was accepted.
- Only after that does it write the proposal and save phases 1..N-1 as `sliced`. If the head was refused, it persists nothing (no headless chains) and returns `False`.
- Dormant slices never go through the submission guards.

**Sequencing (one slice open at a time)**
- `next_eligible_slice` (`loop/implementation.py`) is pure: it returns the lowest-`phase_index` slice that has not settled, and `None` if a settled slice sits after an unsettled one.
- Settlement comes from `_slice_pr_settled`: `pr_url` → `_pr_number_from_url` → `agent.is_pr_settled(n).settled`.
- `_advance_slice_rollouts` runs first in `_implement_approved_plans`, before the WIP-primacy, pre-mint and PR-cap early returns. For each proposal it does one of three things:
  - promotes a `sliced` slice with `promote_slice`;
  - marks the proposal `abandoned` when `slice_ended_without_pr` holds (no `pr_url` and the plan is rejected or obsolete, or failed with its retry budget spent), retiring the dormant slices as `obsolete`;
  - marks it `complete` when every slice has settled.
- `_slice_defers_implementation` filters out-of-order slices before the per-iteration cap is applied.

**Promotion and approval**
- `promote_slice` does `update_plan_status("pending_review", notified_content_hash=current.plan_content_hash, expect_status="sliced")`, then a journal event, then `notify_plan_for_review`.
- It **deliberately skips the whole guard stack** (dedup, grounding, saturation).
- It is the only scope in `evolution.py` allowed to notify without going through `clear_mint` (the `reality_inventory` structural guard).
- **Approval is per slice.** There is no "approve the proposal" action, and content-hash binding works per slice, unchanged.
- `compose_review_message` (`plan_review_message.py`) renders only the plan's own fields. **Thomas never sees the proposal goal or the downstream slices**, not when the head is submitted and not when a later slice is promoted.

**Base branch**
- There is no stacking. A slice is implemented only after its predecessor's PR has settled, so it branches fresh from `origin/main`, or from `source_task_id` when task-branch reuse is on. Prod sets `task_branch_reuse_enabled = false`, so in prod it is always `origin/main`.
- Chains are therefore **strictly serial**: each slice waits for a full review → implement → CI → merge cycle.
- `EvolutionEngine` (around `evolution.py` line 3115) writes `Refs #N` on non-final slices and `Closes #N` on the last `phase_index`.

**Interplay with the gap ledger** (`evolution_submission.py`)
- `_GAP_LIVE_STATUSES` includes `sliced` and `blocked`, so a gap with a chain in flight stays "live" for the whole chain and is not re-selected.
- `count_gap_attempts` counts a chain as **one** attempt, spent only when no slice is still live.
- An original superseded by a chain is classed "deferred", so it is not double-counted against `max_plans_per_gap` (prod value 2).
- `_sibling_slice_ids` exempts sibling slices from the cross-plan dedup guards and from `is_source_task_recited`.

**Archival**
- `ARCHIVABLE_PLAN_STATUSES = {merged, rejected, obsolete}`.
- `_plan_row_archivable` keeps any slice hot while its proposal is outside `FINISHED_PROPOSAL_STATUSES = {complete, abandoned}`.

**Read surfaces**
- `maestro list-proposals` (`cli.py`, offline).
- The `MULTI-PR-ROLLOUT` contemplation line from `stats.format_multi_pr_rollout_summary`, wired in `loop/contemplation.py`, flag-gated, first `rolling_out` proposal only.
- `audit_checks` lineage labels a slice as `"phase-slice"`.
- 19 test files touch the chain functions; 11 reference the flag.

**Flag registry**
- `flag_lifecycle.EXPERIMENTAL_FLAGS` has `multi_pr_proposals_enabled` with `review_by="2027-08-31"` and `gate=None`, so it emits no `gate_activations` row.
- Proposal 118 Step 7 ("graduate after burn-in") is still unchecked.
- The README's tripwire: legitimate slices mis-refused as duplicates, or a too-large intent demoted to `failed` instead of being sliced.

## 3. Defects and gaps found

1. **A closed-but-unmerged predecessor still advances the chain.** `MergeTruth.settled` is true for closed PRs (`pr_facts.py`: "merged *or* closed"; "A closed-but-unmerged PR is `settled` yet not `branch_landed`"). `_slice_pr_settled` reads only `.settled`, so:
   - if Thomas closes slice k's PR, slice k+1 is promoted onto a foundation that never landed;
   - a chain whose PRs were all closed is marked `complete`;
   - `slice_ended_without_pr` returns `False` as soon as `pr_url` is set, so a closed PR never triggers abandonment.

   Fix: gate on `branch_landed`. Treat settled-but-not-landed as abandon, or hold for a human decision.
2. **Later slices go stale, and promotion never re-checks them.** Downstream slices are written at mint time, against a predecessor that has not been implemented yet. By promotion time, reviewer feedback, `auto_fix` and `converge_to_green` may have changed what actually landed. `promote_slice` only flips status: no re-grounding, no dedup, no "already shipped" check, and no rewrite from the merged diff. The overhaul plan already lists "`propose_plan_chain` slices at promotion" under "every rewrite re-enters S4" (Phase 2, item 4), but no code exists for it.
3. **The expiry clock counts from mint, not promotion.** `Memory.sweep_expired_pending_plans` uses `created_at`. `promote_slice` does not reset it, so a slice minted more than 21 days (`plan_review_expiry_days`) before its promotion is retired by the next sweep. That `obsolete` status then triggers `slice_ended_without_pr`, which abandons the whole chain. The sweep runs only in the `generate_task` path; prod sets `self_directed_tasks_enabled = false`, so this is latent today.
4. **The reviewer has no chain context.** The head slice is reviewed without the goal or the remaining slices. Thomas cannot judge the decomposition, cannot approve or reject the plan as a whole, and per-slice approval is never anchored to an approved overall goal.
5. **Rejecting one slice kills the chain, and nothing is learned at chain level.** A rejected slice leads straight to `abandoned`, with every dormant slice marked `obsolete`. Rejection learning runs on that slice only. There is no path to re-slice the rest, and the gap then reads as one spent attempt.
6. **The chain prompt is a fork.** Its schema and prompt in `propose_plan_chain` duplicate `propose_plan`'s. Under the overhaul (S3 author with a flat `decision` schema, `edits[]`, `answers_prior[]`, `verify_ref`, and the `Abstention` type), the fork would skip the new author contract unless the two are merged.
7. **Slicing happens after approval.** `_slice_scope_rejected_plan` turns an approved plan into a new chain whose head needs approval again. Under the overhaul, V5 and `check_plan_scope` move to draft time, so "too large" should be found and sliced **before** the plan reaches Thomas. Phase 4 already removes the `_pre_mint_generation_verdict` arm here.
8. **Wasted lookups and an error path.** Every iteration, `_advance_slice_rollouts` calls `is_pr_settled`, which fetches and then queries the host, once per slice in every `rolling_out` proposal, and calls it again for the all-settled check. Because it runs first in `_implement_approved_plans`, I believe an error from that fail-loud fetch would abort the implementation phase; I did not confirm this. With at most 5 slices the cost is small, but the result should be memoized per iteration.
9. **No observation-phase step exists.** Eligibility depends only on PR settlement. A chain cannot express "land default-off → observe N days or until evidence → graduate or retire". That is exactly the second user requirement, and proposal 118 itself is stuck on that step.

## 4. How the overhaul plan interacts with this

- **Admission cap of 2 mints (V2/S0).** One-slice-open already means a proposal has at most one slice in `pending_review`, `approved` or `implemented` at a time. Count **one live chain as one mint**: count the active slice and leave dormant `sliced` rows out of the cap. Keep `sliced` in `_GAP_LIVE_STATUSES` so one live chain per gap still holds. Promotion is not a mint, so it must not hit `admit_mint` (otherwise a chain could stall behind 2 unrelated pending plans). The new `drafted` status needs the same treatment as `sliced` in both sets.
- **`max_plans_per_gap` and abstention.** The one-attempt-per-chain accounting already fits. An `Abstention` from the S3 author should become a third decision value (`plan | chain | no_plan`) instead of a forked prompt.
- **Lineage (V3).** `audit_checks` already labels slices `"phase-slice"`. `plan_lineage` should key a chain by `proposal_id`, so that a later re-mint of an abandoned chain's goal is caught as class C.
- **Validator (V4–V6).** Run it per slice at mint time, so every slice is at most 3 core files and has a `verify_ref`. Run it again at promotion against the current tree. Any rewrite goes through `refine_plan` so the content hash is re-stamped before `notify_plan_for_review`.
- **Critic (V8).** At mint, the critic panel reviews the whole decomposition: goal, ordering, and whether each slice ships something useful on its own. At promotion, a cheap R1 (needed / already shipped) re-check runs on the next slice, with the predecessor's merged diff as evidence.
- **V5 flag-flip ban versus graduation.** V5 refuses flips of `EXPERIMENTAL_FLAGS`/`CUTOVER_FLAGS` unless the gap names the flag, because of class F and the roughly 72 re-mints of `pre_mint_generation_gate_enabled`. A chain whose **approved goal** names a final "graduate X / retire X" slice is the safe way to let Maestro promote or retire a flag. It makes the flip an owned, pre-approved step instead of a front-run. That calls for a new slice kind whose eligibility depends on time and evidence (for example `not_before` plus a `flag_lifecycle` verdict) rather than PR settlement, and V5 should exempt only that slice of that chain.
- **Approval and hash binding (V9).** Keep per-slice `expect_content_hash`. Add the proposal-level goal and the slice list to the head's review message, and record the head's approval as approval of the decomposition, so a later slice that drifts from that approved plan becomes a critic finding.

## 5. Changes to add to the overhaul plan

1. Turn on `multi_pr_proposals_enabled` in `maestro.production.toml` as a canary, only after items 2–5.
2. Settle on `branch_landed`, not `settled`, in `_slice_pr_settled` and in the all-settled check that marks a proposal `complete`. A closed-unmerged slice abandons the chain, or raises a human question through the `blocked` / `ASK_HUMAN` precedent.
3. Add a `promoted_at` stamp, or reset the expiry clock on promotion, in `sweep_expired_pending_plans`.
4. Promotion re-validates: S4, then R1, then refresh the slice from `origin/main` plus the predecessor's diff through `refine_plan`, then notify. If it fails, ask Thomas whether to re-slice or abandon; never auto-abandon silently.
5. Fold `propose_plan_chain` into the single S3 author (`decision: chain`) and delete the forked prompt. Move slicing to draft time and retire `_slice_scope_rejected_plan`'s post-approval path, or keep it only as a fallback.
6. Show the chain in the review message (`compose_review_message`: goal plus a numbered list of slice titles).
7. Add a gated observation slice kind (eligible on date and evidence), which lets "land, observe, then promote or retire" be one approved chain.
8. Register a `gate_activations` row for promotion, abandonment and completion so the burn-in has evidence, and fix the two stale docstrings.

Main paths: `/home/maestro/maestro.dev/maestro/loop/implementation.py`, `/home/maestro/maestro.dev/maestro/evolution.py`, `/home/maestro/maestro.dev/maestro/evolution_submission.py`, `/home/maestro/maestro.dev/maestro/memory.py`, `/home/maestro/maestro.dev/maestro/loop/self_health.py`, `/home/maestro/maestro.dev/maestro/pr_facts.py`, `/home/maestro/maestro.dev/maestro/plan_review_message.py`, `/home/maestro/maestro.dev/docs/proposals/core/118-multi-pr-evolution-proposals.md`, `/home/maestro/maestro/data/evolution_plans.jsonl`.