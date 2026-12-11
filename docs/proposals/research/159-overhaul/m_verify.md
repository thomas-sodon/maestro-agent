**Verdict: the design mostly holds against the code. It gets about 8 facts wrong or overstated, leaves about 12 holes in its state machines, and 4 of its choices bring back failure patterns the human has already rejected.** I made no edits, ran no tests and made no LLM calls. Code is at HEAD `cfeffe3de`; data is `/home/maestro/maestro/data`.

## Verified (confirmed against code and data)

**Multi-step (proposal 118)**
- **Flag is off everywhere.** `multi_pr_proposals_enabled` is false in `maestro.toml:552`. Neither production overlay sets it. Its `EXPERIMENTAL_FLAGS` entry has `review_by='2027-08-31'` and `gate=None`.
- **No chain has ever been minted.** `evolution_plans.jsonl` has 895 rows: 0 with `parent_plan_id`, every `phase_index` is 0. Statuses: obsolete 655, rejected 190, merged 35, failed 11, blocked 2, pending_review 2. There is no `evolution_proposals.jsonl`. The 3 `events.jsonl` matches for "proposal_chain" are commit-message false positives from `contribution_tracking`.
- **The closed-PR defect is real.**
  - `_slice_pr_settled` (`maestro/loop/implementation.py:1933`) returns `is_pr_settled(n).settled`.
  - `MergeTruth.settled` is "merged *or* closed" (`pr_facts.py:168-174`). A closed-unmerged PR is settled but not `branch_landed`.
  - `slice_ended_without_pr` (`memory.py:736`) returns False whenever `pr_url` is set.
  - So: a human-closed slice PR promotes the next slice, and a chain whose PRs were all closed is marked `complete`.
- **The rest of the chain machinery behaves as described:**
  - `next_eligible_slice` is pure and returns lowest-unsettled.
  - `_advance_slice_rollouts` runs before the WIP, pre-mint and PR-cap returns in `_implement_approved_plans`.
  - `promote_slice` (`evolution.py:1768`) is a bare `update_plan_status(... expect_status="sliced")` plus a journal event plus notify, with no guards.
  - `submit_proposal_chain` (`evolution.py:2093`) submits the head first, re-reads `get_pending_plans`, and persists nothing on refusal.
  - `_MAX_PROPOSAL_SLICES=5`.
  - The forked prompt still contains "Propose your next self-improvement" and "MINIMALISM".
  - `_issue_link_verb` (`evolution.py:3108`) chooses `Refs` or `Closes`.
  - `_GAP_LIVE_STATUSES = LIVE_STATUSES ∪ {sliced, blocked}`.
  - `count_gap_attempts` counts one attempt per chain.
  - `SUPERSEDED_BY_PROPOSAL_PREFIX` is classed as deferred.
  - Production: `task_branch_reuse_enabled=false`, `self_directed_tasks_enabled=false`, `max_plans_per_gap=2`, `operator_github_logins=[]`.
- **Expiry uses `created_at`.** `sweep_expired_pending_plans` reads `created_at`, its only caller is `loop/task_generation.py:589`, and that path is off in production.
- **The reviewer sees no chain context.** `compose_review_message` (`plan_review_message.py`) renders only the plan's own fields.
- **Stale docstrings.** The two named are stale: `EvolutionProposal`'s "Nothing in the loop reads or writes a proposal yet" and `next_eligible_slice`'s "Nothing in the loop calls this yet". There is also a third: `types.py:242`, "No consumer branches on them yet".
- **Size stats reproduce.** 114 plans have more than 3 core files: obsolete 60, rejected 47, merged 3, failed 2, blocked 2.

**Lifecycle**
- **Registry counts reproduce** (parsed with AST):
  - `EXPERIMENTAL_FLAGS`: 47, of which 15 name a gate.
  - `CUTOVER_FLAGS`: 10, all `gate=None`; 7 at `cutover`, 3 at `retain`.
  - `PROD_ONLY_CANARIES` 32, `PROD_ONLY_DISABLED` 4, `PROD_ONLY_OPERATIONAL` 2.
  - `FREEZE_DATE=date(2026,10,15)`; `_MAX_BURN_IN_DIVERGENCES=0`.
  - `_UNMANIFESTED_DEFAULT_OFF` has 22 entries.
- **Graduation door works as described.** `flag_graduation_grounding_verdict` (`flag_lifecycle.py:1815`) passes a plan once the flag's `review_by` is past. Its only caller is `evolution_submission.py:986`. It has fired 9 times.
- **`gate_activations.jsonl`:** 1,134 rows from 2026-08-16 to 2026-10-11.
  - `calibration_verdict_authority`: 533 rows (agree 414, diverged 119, i.e. 22%).
  - The last 100 rows start on 2026-10-09.
  - The 4 zero-fire canaries' gates are emitted in code (`self_audit.py:385/493`, `pr_remediation.py:1539`, `plan_holds.py:233`). So zero means the triggering condition never happened, not that the gate isn't wired.
- **`audit-flags` CLI:** `cmd_audit_flags` uses `n = args.last or 100`, so 100 is a default the operator can widen with `--last`.
- **Commits exist:** `9101d9bdf`, `91762aa8b`, `a0b989bf2`, `34f2263ee`, `02a3de7ae`.
- **Existing symbols the design reuses:** `GapOpener`, `GAP_PREFIXES`, `open_gap_issue`, `MAX_EVIDENCE_CHARS=8000`, `fuel_class_of`, `apply_gap_decision`, `Memory.refine_plan`, `compute_plan_content_hash`, `vcs.changed_paths`, `inproc_mcp.create_inproc_mcp_server`, `_phase_dream`, `RETIRED_CONCEPTS` (`tests/structural_guards.py:4424`), and `blocked`/`blocked_question_id` with `ask_thomas` (`implementation.py:814`, `agent.py:2976`).
- **Plan-introduced symbols are referenced consistently:** `git_log_search`, `plan-validity`, `plan-eval`, `scripts/live-check.sh`, `drafted`, `admit_mint`.

## Wrong, invented or overstated

1. **Defect #8 and the A.5 "memoize per iteration" fix are wrong.** `agent.is_pr_settled` (`agent.py:4226`) is already memoized per iteration in `self._merge_truth_memo`, cleared each iteration with a TTL of `merge_truth_ttl_seconds`. There are no repeated fetches to save. The planned test "one `is_pr_settled` call per PR" asserts something that is already true; the test should count `observe_pr_merge_truth` calls instead. The fail-loud fetch aborting `_implement_approved_plans` is plausible but still unverified.
2. **`[gap-decision #N]` cannot carry `replan|abandon|hold <date>`.** Its vocabulary is `GapDecision = Literal["build","buy","drop"]`, keyed to a gap issue that has tripped `needs-decision`, and only `("build","buy")` are accepted as replies. The real precedent for "pause and ask a human" is proposal 131: `ask_thomas` → status `blocked` + `blocked_question_id` → reply threading via `reply_to` → `_is_abandonment_reply`.
3. **The "promotion re-validation → `refine_plan`, then notify" step cannot run as written.**
   - `Memory.refine_plan` refuses anything not in `pending_review`; a slice is `sliced` at that point.
   - It can only rewrite rationale, `proposed_changes`, `acceptance_criteria` and `files_affected`. Title, priority and expected impact are hashed but cannot be changed through it.
4. **"`observation_ref` included in the content hash" and "head approval records `approved_decomposition_hash`" break existing behaviour.**
   - Adding fields to `compute_plan_content_hash` unconditionally changes the hash of every existing plan. Pending plans' `notified_content_hash` and the Telegram button hash prefixes would then mismatch.
   - The approve button binds only the head's `plan_content_hash`. The review-message contract (#4146) is that "every hashed field must be visible", and the reverse also applies: an unhashed decomposition is not approved, it is only displayed.
5. **"Proposal takes one admission slot" ignores an existing gate.** `select_evolution_fuel` already skips every non-class-1 fuel while *any* `pending_review` plan cites an open gap (the `pending_gap_plan` check, `evolution_fuel.py:1347/1405`). The effective mint WIP today is 1, not 2. A promoted slice would also block operator fuel. Neither the overhaul plan nor this design touches that check.
6. **Fuel classes do not match the code.** Today: `FuelClass = Literal[1,2,3]`, where 2 = capability or toolchain, not operator. The "operator 2, detector 3" order is a Phase 1 (b1) change still to come. D16's "observation 3, detector 4" therefore needs `FuelClass` widened and b1 reworked.
7. **The "first legacy customers" list includes flags the overhaul itself deletes by hand:**
   - `pre_mint_generation_gate_enabled` (canary, horizon 2026-11-30; collapsed in Phase 4);
   - `plan_grounding_enabled` (deleted in Phase 5);
   - `sdk_single_use_evolution_calls_enabled` (collapsed in lane a5);
   - the `curate_*` keys.
   
   The observer would open fuel against work another lane already owns.
8. **Smaller inaccuracies:**
   - The overhaul plan's Phase 4 says "Proposal 120 moves to `retired`", but `retired` is not in `_CLOSED_STATUS_VOCABULARY` (`tests/test_proposal_status_vocabulary.py:48`). The design correctly uses `superseded` for 118.
   - The canary horizons are not 9 entries near term. 26 of 32 `PROD_ONLY_CANARIES` plus all 4 `PROD_ONLY_DISABLED` fall due by 2026-12-31: 5 on 10-31, 9 on 11-30, the rest on 12-31.
   - `_UNMANIFESTED_DEFAULT_OFF` is commented "Non-experimental toggles (never need a review horizon)", so putting it in a shrink-only contract baseline is a category error.
   - Merged-plan median core files is 1 by a plain tests/docs/.md filter, not 2. Immaterial.

## Risks and state-machine holes

**Multi-step**
- **Holes in the slice state machine:**
  - **Observe slices never settle.** They have no `pr_url`, so `_slice_pr_settled` never returns true. The proposal can never be `complete` and the gap issue never closes, because `_issue_link_verb` gives the last PR-bearing slice `Refs` when an observe slice comes after it. An UNMEASURABLE verdict (dossier only, no plan) leaves the chain `rolling_out` forever.
  - **The slice cap is too small.** B.6's promote slice appends an observe slice plus a collapse slice. Change + rollout + observe + promote + observe + collapse is 6 slices, over `_MAX_PROPOSAL_SLICES=5`.
  - **The 3-file union rule refuses the design's own chain.** "Union of core files ≤3 → `unneeded_split`" rejects the canonical land-default-off → rollout → observe chain, whose rollout and observe slices touch few or no core files.
  - **V5 refuses the design's own rollout slice.** The new flag is manifested in slice 1 (the lane rule requires an `EXPERIMENTAL_FLAGS` entry). A rollout slice then edits a manifested flag's effective TOML key, which matches none of admissions (a), (b) or (c). The plan's V5 sub-clause "no edit to a Config default the effective overlay already sets" also refuses every promote slice: the base flip on a live canary is exactly that, unless the overlay line is removed in the same diff.
- **Gaps in the design's own rules:**
  - **No deadline for undeployed flags.** A.7 says an abandoned chain's landed default-off flag gets a deadline that runs from landing. B.4 says windows start at the first `started` row, which requires the effective config to show the flag active. A never-deployed flag therefore never starts and never expires: dead code accumulates.
  - **Appending a decide slice through S3 after approval is drift by construction.** The new slice is not in the approved decomposition hash, and an LLM authors it after the human decision.
  - **The A.3 "union ≤15" check is redundant** with 5 slices × 3 files.
- **Lane conflicts with the overhaul plan:**
  - Phase 4 (lane c3) edits `_slice_scope_rejected_plan`, which this design deletes in Phase 2.
  - The design spreads chain work over Phases 0/2/3/4/5, but the plan puts it in wave W-E, proposal 167, after W-D. Phase 2 work would land inside c1's `evolution.py`/`self_health.py` lanes, past their roughly 400-LOC limit.
  - Phase 1L touches `cli.py`, `flag_lifecycle.py` and `agent._phase_dream` while c1 owns deletions in `flag_lifecycle.py` in W-C.
- **Folding `multi_pr_proposals_enabled` into `plan_workflow_enabled` leaves chains with no burn-in of their own.** The workflow contract's metrics do not measure chain tripwires such as a slice promoted after an unlanded predecessor, or legitimate slices mis-refused.

**Lifecycle**
- **Window starts erase existing evidence.** A `started` row written when the observer is first deployed resets windows on canaries that have been live 33–118 days. B.3 meanwhile says readers count "from the canary's deploy date". The two anchors contradict each other.
- **Default-RETIRE when samples run short.** INCONCLUSIVE at `max_days` with n below `min_samples` extends once and then retires by default. The overhaul throttles mints (cap 2, abstention), so decision-count contracts (`plan_workflow_enabled`: 20 decisions) can be starved by the overhaul itself. Historically there were about 75 human decisions a month, at 160–540 mints a month.
- **Zero fires is treated as a retire signal.** Treating zero fires on a live canary as "RETIRE or HOLD" repeats what rejection `d0ebb4b7` refuted ("Zero activations means delete" is wrong). The 4 zero-fire canaries are safety arms whose trigger never occurred; that is no exposure (UNMEASURABLE), not uselessness.
- **UNMEASURABLE has no deadline.** It covers 32 of 47 experimental flags with `gate=None` and all 10 cutover flags. It means indefinite burn-in, or a flood of dossiers.
- **Readers can drift without restarting the window.** `contract_hash` covers the contract, not the reader's code or the ledger schema. Precedents: `value_claim` was retired on 10-15, and `gate_activations` has no rows after 10-11 even though the loop ran until 10-15.
- **Flags collapsed while slices are pending.** Thomas did every historical collapse by hand. An observing or decide slice whose flag disappears has no transition.
- **The observation cap is already exceeded.** `max_observing_features=4` is checked at mint, but 22 proposals are already `burn-in:observing` and 32 canaries are live, so every new rollout slice would be blocked.
- **Wrong place for an issue write.** The observer runs in `_phase_dream`, which is zero-SDK and must not make host writes. `open_gap_issue` creates a GitHub issue, so it belongs in the self_health detector pre-step. Also, the `_phase_dream` early return on `archive_threshold_days<=0` would skip anything placed after it.
- **The live-check gate trusts untrusted text.** It reads a `[live-check sha=]` PR comment that anyone can post, and it changes the CLAUDE.md invariant "the ready-for-review ping is CI-gated". The comment's author must be checked against `operator_github_logins`.
- **"Rollback is immediate" overstates it.** A TRIPPED verdict still goes through a full mint → review → CI → merge → deploy cycle. The fast path is an operator alert.
- **Five samples cannot show 80% agreement.** The 5L graduation test "≥80% `observer_vs_human` over 5" is 4 of 5, which is statistically meaningless.

**Recurring failure patterns**
- **Burn-in debt.** The design adds 3 dogfood flags plus 2 statuses plus a cap. With about 30 legacy horizons falling due by 12-31, observation-due fuel at class 3 would take the 2 mint slots for months.
- **Self-referential minting.** Observation-due fuel is "trusted by construction", meaning Maestro opens its own trusted fuel and ranks it above detectors. Dogfooding has Maestro author the PRs that promote or collapse its own gatekeepers (`plan_workflow`, `plan_lineage`, `plan_critic`). Rejection `d8c5ea8b` said "graduation is not a self-authored flag flip". The user has now asked for promote/retire capability, but Maestro deciding its own gatekeepers is the riskiest version of that.
- **Guard mill.** The design adds about 4 modules, 2 statuses, 5 fields, a ledger, a fuel class, a CLI and 3 structural guards, against roughly 4 small deletions. That works against Phase 6's target of removing at least 3,000 LOC.
- **The S3 author writes the thresholds it will later be judged against.** That conflicts with /rollout's rule "Never invent a threshold", unless the contract is hashed and rendered to Thomas at approval.

## Concrete corrections

1. **Settle on landing, and handle closed PRs.** Replace `_slice_pr_settled` with a `slice_settlement(slice) -> LANDED|CLOSED_UNLANDED|OPEN|NO_PR`, with kind-aware rules for observe slices (settled iff a decide-verdict row exists). A CLOSED_UNLANDED predecessor pauses the proposal; it never promotes the next slice and never completes the chain. Drop the memo item: `_merge_truth_memo` already does that job.
2. **Use the proposal-131 ask, not `[gap-decision #N]`.** Pause by having `ask_thomas` move the proposal to `paused` with a `paused_question_id`, reusing the `blocked_question_id` reply threading and `_is_abandonment_reply`. Add a small `ProposalDecision` parser for `replan|abandon|hold YYYY-MM-DD`.
3. **Promotion order:** run zero-SDK S4 while the slice is still `sliced`. If it is clean, flip to `pending_review` and set `last_refreshed_at`/`base_sha`, which also covers the AGE clock (`sweep_expired_pending_plans` is deleted in Phase 6 anyway, so `promoted_at` is optional). If there is a defect, flip first and then run the `revise` workflow through an extended `refine_plan` that accepts title and edits. Alternatively, extend `refine_plan` to accept `sliced`.
4. **Hash discipline:** append `observation_ref` and (on the head only) `decomposition_hash` to `compute_plan_content_hash` **only when non-null**, so historical hashes stay stable. Render both in `compose_review_message`, so the head approval actually binds the decomposition and its contracts.
5. **Mint the decide slice up front.** Include it at mint time as a placeholder of `kind=decide`, so it is part of the approved decomposition. At verdict time, have `lifecycle_edits` generate its body mechanically for promote, rollback and collapse; only `retire` needs S3. Raise `_MAX_PROPOSAL_SLICES` to 6, or split a cutover's observe+collapse into a follow-on proposal that the decide slice opens.
6. **Fix the V5 lifecycle clause:**
   - Add admission (d): a `rollout` slice of the same approved proposal whose earlier slice introduced the flag.
   - Exempt `required_edits` paths, and the overlay-already-sets sub-clause, for promote slices that remove the overlay line in the same diff.
   - Count only `change` and `retire` slices toward the 3-file `unneeded_split` union.
7. **Replace the `pending_gap_plan` fuel skip** (`evolution_fuel.py:1347`) in Phase 4 with `admit_mint`, which counts one slot per proposal with a live slice. Without this, cap 2 is fiction and promoted slices starve operator fuel.
8. **Observer windows and deadlines:**
   - Anchor `started` for legacy canaries to the overlay line's first production deploy (git first-add of the overlay line; the design already measured these). Write it once with `source=backfill`.
   - Add a `landed_unstarted_max_days` deadline anchored on merge, which opens a retire dossier.
   - INCONCLUSIVE with n below `min_samples` → HOLD plus dossier, never default-RETIRE. Default-RETIRE only when n ≥ `min_samples` and neither rule holds.
   - Split exposure (upstream trigger count) from action: zero exposure → UNMEASURABLE; zero action with exposure → evidence.
   - Give UNMEASURABLE a deadline that delivers one batched weekly dossier, never a plan.
9. **Readers:** add `reader_version` to `ReaderRef`, so a bumped version restarts the window. Add a structural pin that a reader's source change requires a version bump.
10. **Ownership exclusions:**
    - Exclude flags owned by overhaul lanes (`pre_mint_generation_gate_enabled`, `generation_admission_enabled`, `plan_grounding_enabled`, `sdk_single_use_evolution_calls_enabled`, the curate keys, `plan_workflow`, `plan_lineage`, `plan_critic`) from observation fuel. The overhaul's own flags stay human-graduated: the observer writes verdict rows for agreement measurement only.
    - Handle a flag that disappears from `Config`: the proposal becomes `complete` with `decided_externally`.
11. **Fuel volume:** cap observation fuel at 1 live lifecycle mint. Keep it **below** operator fuel and decide D16 with Thomas only after the 10-31, 11-30 and 12-31 horizon wave (about 30 entries) is triaged. That triage is itself a human dossier batch, not mints.
12. **Placement:**
    - Keep everything in wave W-E. Split 167 into 167 (chains) and 169 (lifecycle), skipping the reserved 150/152–154/156–158.
    - Delete `_slice_scope_rejected_plan` in Phase 4's c3 lane, not Phase 2.
    - Run the shadow observer as a new module called from self_health, before the issue-write step, not from `_phase_dream`.
    - Put contracts in a new `observation_contracts.py`, not `flag_lifecycle.py` (122 KB). `audit_checks.py` is at 317 KB of its 320 KB split-due line, so the rule-9 deletion is fine, but nothing new goes there.
13. **Live-check marker:** accept it only from an `operator_github_logins` author, and keep the CI gate as well; do not replace it. Record it as a CLAUDE.md invariant change in that lane.
14. **Small fixes:**
    - Fix the three stale docstrings.
    - Change `EvolutionProposal.status`'s default away from `"slicing"` before removing that literal.
    - Use `superseded` (not `retired`) for 120 in the overhaul plan's Phase 4.
    - Count `max_observing_features` over contract-bearing observations only, or set it at or above the legacy count until that count drains.
    - Change the 5L graduation gate to at least 15 resolved verdicts.

Key paths:
- `/home/maestro/maestro.dev/maestro/loop/implementation.py`
- `/home/maestro/maestro.dev/maestro/evolution.py`
- `/home/maestro/maestro.dev/maestro/memory.py`
- `/home/maestro/maestro.dev/maestro/evolution_fuel.py`
- `/home/maestro/maestro.dev/maestro/evolution_submission.py`
- `/home/maestro/maestro.dev/maestro/agent.py`
- `/home/maestro/maestro.dev/maestro/pr_facts.py`
- `/home/maestro/maestro.dev/maestro/plan_review_message.py`
- `/home/maestro/maestro.dev/maestro/flag_lifecycle.py`
- `/home/maestro/maestro.dev/maestro/cli.py`
- `/home/maestro/maestro.dev/maestro/types.py`
- `/home/maestro/maestro.dev/tests/test_proposal_status_vocabulary.py`
- `/home/maestro/.claude/plans/create-a-plan-to-gentle-willow.md`
- `/home/maestro/maestro/data/evolution_plans.jsonl`
- `/home/maestro/maestro/data/gate_activations.jsonl`