# Adversarial critique of the "Maestro evolution-plan validity overhaul" plan

I checked every reference against `/home/maestro/maestro.dev` (HEAD `cfeffe3de`) and the production checkout `/home/maestro/maestro` (`d731ea2f0`). Nothing was modified. Both TOML files in the production checkout are byte-identical to the dev copies.

The four biggest problems:
1. **Phase 4 can deadlock implementation.** The pre-mint verdict it replaces also decides whether approved plans get implemented, and a cap of 2 counts approved plans against themselves.
2. **Phase 5 breaks Phase 2.** Deleting `plan_grounding.py` removes the helper that `find_definition` imports, and V4 depends on `find_definition`.
3. **Phase 2 fails its own success target.** The V5 shape rules would refuse about 5–6 of the 35 merged plans, so "at least 34 of 35 pass" is unreachable.
4. **The Phase 0 replay cannot be faithful.** The plan ledger keeps one row per plan, overwritten in place, so there is no draft or status history to replay against.

## Verified references

**`maestro/evolution_fuel.py`**
- `fuel_class_of` ranks a red gate as 1, `gap:capability` or a toolchain gap as 2, and anything else (including an operator `gap:maestro`) as 3.
- `GAP_CONTEXT_CAPS["recent_rejections"] = GapCap(5, 300)`. `citing_reasons` is also `GapCap(5, 300)`.
- `GapOpener = Literal["detector", "refusal_caller"]`.
- These exist as described: `render_gap_block`, `GapContextInputs`, `select_evolution_fuel`, `open_gap_issue`, `apply_gap_decision`, `format_gap_decision_ask`, `operator_login_refusal`, `effective_operator_logins`, `EvolutionFuel.bypasses_gates`, `GATE_OWNER_ID = "maestro:gate"`.

**`maestro/loop/self_health.py`**
- `admitted_evolution_fuel` checks in this order: fuel, then `bypasses_gates`, then `_wip_owns_slot`, then `_pre_mint_generation_verdict`, then `_live_backlog_saturated`.
- `evolve_with_fuel`, `select_fuel` and `run_evolve_prestep` exist.

**`maestro/evolution.py`**
- These exist: `propose_plan(gap=…)`, `_plan_from_spec`, `pin_gap_plan`, `UNPARSEABLE_PLAN_PLACEHOLDER`, `unread_affected_paths`, `curate_pending_plans`, `propose_plan_chain`, `learn_from_rejection`, `_build_tree_read_options`, `tree_reads_for`, `_gap_context_inputs`, `validate_success_criteria`.

**`maestro/evolution_submission.py`**
- `submit_for_review(engine, plan, *, self_initiated, exempt_saturation)` exists with that signature.
- `_REJECTION_COOLDOWN_DAYS = 7`.
- These exist: `_cli_grounding_verdict`, `_evidence_cli_grounding_verdict`, `_cited_cli_tokens`, `_extract_added_cli_surface`, `_record_obsolete_duplicate`.
- `_shipped_cli_surface` is an import alias of `read_shipped_cli_surface`, not a local definition.

**`maestro/generation_gate.py`**
- `may_mint_plan` and `GENERATION_STANDDOWN_DIRECTIVE` exist.
- `agent._pre_mint_generation_verdict` hard-codes `candidate_is_self_measurement=False`, so the theme arm is indeed dead.

**`maestro/tree_retrieval.py`**
- `TreeView(root: Path, tracked: frozenset[str])` is as described.
- Constants: `MAX_TREE_TOOL_CALLS = 8`, `TREE_TOOL_RESULT_CHAR_CAP = 6000`, `REJECTION_MAX_MATCHES = 20`.
- `find_definition`, `resolve_tool_path` and `TOOL_READ_ALLOWED_DIRS` exist.
- `search_rejections` only admits entries with `status == "rejected"`.

**`maestro/memory.py`**
- These exist: `refine_plan`, `mark_plan_obsolete`, `find_duplicate_pending_plan`, `find_theme_cluster_pending_plans`, `find_pending_plan_cluster`, the three `sweep_*` methods, `is_source_task_recited`, `is_plan_restatement`, `get_live_plan_records`, `update_plan_status`.

**Other modules**
- `maestro/planner.py`: `check_plan_scope` and `check_plan_scope_detailed`.
- `maestro/loop/implementation.py`: `implement_plan`, `_replan_for_scope`, `_slice_scope_rejected_plan`.
- `maestro/flag_lifecycle.py`: `flag_graduation_grounding_verdict`, `_FLAG_FLIP_INTENT_RE`, `EXPERIMENTAL_FLAGS`, `CUTOVER_FLAGS`, `PROD_ONLY_CANARIES`, `_FLAG_CUTOVER_PATHS`.
- `maestro/audit_checks.py`: `is_tree_checkable_rejection`, and `_DOOR_REFUSAL_REASON_TABLE` including its `value` row.
- `maestro/call_policy.py`: `single_use_call`, `CALL_POLICIES`, `evolution_slot_system(system: str)`.
- `maestro/pr_facts.py`: `select_live_plans`, and `LIVE_STATUSES = (pending_review, approved, implemented)`.
- `maestro/types.py`: `validate_acceptance_criteria_count`, `ACCEPTANCE_CRITERIA_MAX_ITEMS = 10`.
- `maestro/plan_grounding.py`: `confirm`, `GroundingProbe`, `plan_introduces_witness`, `planner_read_tag`.
- `maestro/prompts/plan_fields.py`: `_PLAN_GROUNDING_PROMPT`, `_REALITY_NAMES_FIELDS_PROMPT`.
- `maestro/reality_inventory.py`: `clear_mint`, `build_reality_inventory`.
- Also present: `taint.mark_untrusted`, `cost_tracking.cost_per_task`, `agent.is_pr_settled`, `agent._wip_owns_slot`, `consciousness.detect_restatement`, `RETIRED_CONCEPTS` (in `tests/structural_guards.py`), `tests/test_identity_prompt_slabs.py`.

**CLI subcommands:** `measure-dead-on-arrival-mints`, `measure-rejection-classes`, `measure-planning-grounding` and `measure-plan-mill` exist. `plan-eval` and `plan-validity` do not exist yet, so neither name collides.

**Production flags** (from `maestro.production.toml` overlaid on `maestro.toml`):

| Flag | Value |
|---|---|
| `pre_mint_generation_gate_enabled` | true |
| `plan_grounding_enabled` | true |
| `generator_reality_grounding_enabled` | true |
| `grounded_planning_enabled` | true |
| `grounded_planning_rejection_tool_enabled` | true |
| `single_use_evolution_calls_enabled` | true |
| `plan_feedback_enabled` | true |
| `curate_enabled` / `curate_every` | true / 5 |
| `contemplate_every` | 0 |
| `evolve_every` | 5 (base value, not overridden) |
| `grounded_planning_callers` | `["propose_plan"]` |
| `pending_plan_submit_block_threshold` | 5 |
| `generation_admission_enabled` | true |
| `max_plans_per_gap` | 2 |
| `operator_github_logins` | `[]` (not overridden in production) |
| `curate_skip_serviced_enabled` | false |

**Ledger figures:** 895 rows, of which 655 obsolete, 190 rejected and 35 merged. Plans that received `reviewer_feedback` went 5 merged, 1 rejected. The two pending plans are `9346a4c1fcbc` and `02595f9c588b`, both with `issue_number = None`.

**Operator login:** the production loop's PRs are authored by `maestro-ai-agent`. `thomas-sodon` is a different login, so `operator_github_logins = ["thomas-sodon"]` will not trip the D8 own-login refusal in `cli._refuse_own_operator_login`. Phase 1's operator step is feasible.

## Wrong or invented references

1. **The planner prompt does not carry `next_task_directive`.** The plan says the planner system prompt "drops `open_questions`, `limitations_known` and `next_task_directive` … currently 'Do NOT mint any plan…'".
   - `Consciousness._volatile_identity_block` holds only `evolution_count`, `limitations_known` and `open_questions`. The directive is never in `get_identity_prompt()`.
   - The inward-facing bulk is in the stable slab (`_stable_identity_block`: `identity_statements`, `capabilities_known`, `values`, which is 25 of the 35 inward items). D2 as written would remove the smallest part of the inward prior.
2. **The tree reader can already read the production overlay.** The plan treats production config as invisible to the planner. `_is_allowlisted` admits root-level `maestro*.toml`, and `maestro.production.toml` is tracked. What is missing is only the composition of the overlay onto `maestro.toml` (the `data` path part is denied).
3. **`learn_from_rejection` does not write journal inner thought.** It writes a `realization` event through `Journal.record_event`, which goes to `events.jsonl` and is not read by any prompt (the "journal over logs" invariant). The only write that reaches a prompt is the priced `Consciousness.update_self_model` call. Phase 3's "stop journal inner-thought" therefore changes nothing; the real lever is deleting that `update_self_model` call.
4. **`problem_ref` and `issue_number` are already handled.** `pin_gap_plan` already sets `issue_number = gap.issue.number` and `problem_ref = None` on every gap plan. Phase 1's "`problem_ref` stops being fuel" and its metrics ("100% of new plans carry `issue_number`", "0 self-generated `problem_ref`") are guaranteed by the shipped proposal 155 code.
5. **`check_plan_scope` lives in `maestro/planner.py`.** The plan says it moves "from `loop/implementation.py`"; that file only calls it.
6. **`MAX_TREE_TOOL_CALLS` is one module constant.** Raising it "per caller" to 16 needs a new per-caller budget. Raising the constant changes every grounded caller.
7. **`_plan_from_spec` returns `EvolutionPlan`.** `PlanDraft` and `Abstention` do not exist, so the union needs new types plus a migration of every caller (`propose_plan`, `propose_plan_chain`, `loop/task_generation.py`).
8. **`_pre_mint_generation_verdict` has three callers, not one.** Besides `self_health.admitted_evolution_fuel`, it gates `_implement_approved_plans` (`loop/implementation.py`, around line 1162) and `_slice_scope_rejected_plan` (around line 1329). Phase 4 deletes it as if evolve were the only caller.
9. **`Memory.refine_plan` has one call site,** inside `EvolutionEngine.curate_pending_plans` (`maestro/evolution.py`). `plan_feedback_curation.py` only references it. The rewrite paths to re-validate are curate, `_replan_for_scope` and chain slices, which the plan does list.
10. **The settlement ledger is too narrow for the critic's `pr_settled` tool.** `settled_verdicts.jsonl` has 37 rows and only records remediation verdicts. It is not a general merge oracle, so `pr_settled(n)` would fall through to `is_pr_settled` almost every time. `is_pr_settled` is a fetch-first `MaestroAgent` method with a per-iteration memo, which `EvolutionEngine` cannot reach today.
11. **Retired-concept names don't follow the convention.** `cli_grounding_door` and `flag_flip_intent_regex` should be `RetiredConcept` constants named like `_UPPER` (`_EVOLUTIONARY_STAGE`, `_REFLECT_CALL`, …).
12. **The "curator cadence" premise is stale.** Production comments say "proposal 155 step 6 skips unchanged plans" through `curated_hash` in `audit_checks.select_curation_target`. The $277 curator spend is from before step 6, so retiring the cadence is attacking a cost that is already reduced.
13. **The curator already supports tree reads.** `curate_pending_plans` accepts `tree_reads` and calls `_tree_read_if("curate_pending_plans", …)`. Grounding it only needs `grounded_planning_callers` widened.
14. **Proposal numbering.** The README rule is "`max(existing) + 1` … never reuse a shipped or removed number". 150, 152–154 and 156–158 were all removed, so 159 is correct. The plan's statement that only 156–158 were deleted is incomplete.
15. **Baselines are mislabelled.**
    - "Re-mint rate 46%" is 87/190, the share of rejections tagged as re-mints. It is not a re-mint rate over mints or decisions.
    - "Rejection essays per merge 5.4" is the all-time figure (190/35). Since September it is 136/18 ≈ 7.6.
    - "Post-spend door refusals 70%" is the August figure. The pre-mint gate has been on since September (saturation obsoletes went 455 → 51 → 1), so the current baseline is far lower.
16. **The status counts are incomplete.** There are also 2 `blocked` rows, which the corpus labelling never handles.

## Gaps

**Sequencing and correctness errors**
- **Phase 4 cap of 2 deadlocks implementation.** `LIVE_STATUSES` includes `approved` and `implemented`, and `_pre_mint_generation_verdict` also decides whether approved plans get implemented. With a cap of 2, two approved plans make the verdict refuse, `_implement_approved_plans` returns early, and they are never implemented. The plan also calls Phase 4 "identical semantics" while it changes the cap and deletes two flags.
- **Phase 5 deleting `plan_grounding.py` breaks earlier phases.**
  - `tree_retrieval.py` does `from maestro.plan_grounding import _has_definition`, and `find_definition` is the backbone of V4, lineage keys and `verify_citations`.
  - `audit_checks.py` imports `PLANNER_READ_TAG` and `PLANNER_UNREAD_TAG`.
  - `prompts/plan_fields.py` imports `plan_grounding` for its `GroundingKind` enum.
  - `EvolutionPlan.grounding` references `GroundingProbe`.
- **CLAUDE.md edits land three phases too late.** The "Restatement gate" and "Pending-plan saturation guards" invariant lines describe arms that Phases 3–4 delete. They must change in those PRs, not in Phase 6.
- **The Phase 0 replay is infeasible as specified.**
  - `evolution_plans.jsonl` has one row per `plan_id`, rewritten in place (895 rows for 895 ids). There is no status history, so "ledger cut off at `created_at`" cannot reconstruct which plans were live or rejected at mint time. Only `created_at` and `reviewed_at` can approximate it.
  - The 202 curator-refined plans store the rewritten body, not the minted draft, so validators would be judged on text the planner never produced.
  - "Replay today's `submit_for_review` arms and reproduce ≥95% of recorded outcomes" contradicts itself. Arms and flags changed over time: plan grounding started 09-14, flag graduation in October, the value door was retired. Today's door will refuse some of the 190 rejected plans by design.
  - `mint_sha = git rev-list --before … origin/main` is not the code that was actually deployed. The pre-deploy notices in `messages.jsonl` carry `ref=<sha>` for each deploy and should be used instead.

**Internal contradictions**
- **V5 against Phase 2's own target.** Of the 35 merged plans:
  - 3 touch more than 3 non-test, non-doc files (386b64, a0232c, 853c30);
  - at least 3 add a default-off `_enabled` flag (introspect-bet guard, curate re-curation cap, rejection-ledger search tool);
  - 7 touch TOML or `config.py`.

  V5 would refuse about 5–6 of the 35, so "pass at least 34 of 35" is unreachable by construction.
- **V5 bans the repo's own rollout protocol.** "No new `*_enabled` flag" contradicts TEMPLATE.md and the flag lifecycle, which require dark-launching new behaviour behind a flag. The overhaul plan itself adds four such flags.
- **V1 is narrower than the trust check it claims to keep "unchanged".** V1 admits only operator gaps plus red-main. `select_evolution_fuel` also trusts door-written rows from the source-budget detector and from `refusal_caller` (`maestro/tools.py`). Phase 1 still ranks those as class 3.
- **The cost argument is inconsistent.** Ground-first's two-call mint is rejected on cost, but Phases 2 and 5 allow up to five priced calls per plan: propose, validator fix turn, critic, revision, second critique.
- **Lineage `CLOSED` asks the operator to re-confirm their own request.** An operator-filed gap that matches a closed lineage triggers a `[gap-decision]` ask. An operator label should count as an explicit invitation.

**Repeats past failure patterns**
- **Four new flags with shadow windows that depend on live decisions** (`plan_validity_enabled`, `plan_lineage_enabled`, `plan_critic_enabled`, `accept_rate_floor_enabled`). Fuel is zero, and Phase 2's shadow is "10 drafts or 2 weeks, whichever comes later", so these windows may never close. That is the same burn-in debt that left 22 proposals `observing`.
- **Phase 5's critic is another post-spend gate.** It is justified only if it replaces arms with a measured catch rate. The plan pairs it with deletions, but deletion is conditional on enforcement, and enforcement is conditional on 15 live decisions that may never accrue.
- **The accept-rate floor (Phase 7) is another mechanical stand-down** on top of fuel starvation and the cap of 2.

**Invariant violations**
- **Dashboard `/gap` (D1) breaks the thin-status-layer invariant.** The dashboard may only write plan status, publication decisions and messages. A `/gap` there that calls `open_gap_issue` is a GitHub write. Route it as a `messages.jsonl` message that the loop converts.
- **Trust-chain widening.** `GapOpener` value `"operator_message"` inherits full door-written trust, gated only by the Telegram `chat_id` check.
- **`git_log_search` creates a new subprocess seam.** It should go through `VCSClient` in `maestro/vcs.py`, which already runs `git log` (`get_file_log_p`). The `tree_retrieval` module is documented as a no-I/O leaf over caller-supplied state.
- **D7 "close lineage" checkboxes write lineage state from the dashboard.** That is acceptable only if stored as a field of the plan-status write.

**Unaddressed rejection classes and missing levers**
- **"Not needed" / inward churn** (40 human-labelled, 33 tagged). V1 helps only if detector fuel is excluded. Separately, the `propose_plan` prompt hard-codes "the smallest change to your own code", which is inward framing even for an external gap. The shipped external-delivery mechanism (proposal 107: `Config.work_target()`, `focus_profile = "external_delivery"`, `EVOLUTION_PROMPT_EXTERNAL`) is never mentioned.
- **"Against a settled design or proposal direction"** (37 tagged). The critic has no tool that lists proposal statuses or CLAUDE.md invariant lines; it would have to spend tree reads hoping to find them.
- **Over-complex** (9). Only covered by the file-count cap in V5.
- **V4 relies on prose parsing and will misfire.**
  - "Every backticked symbol resolves" will fail on config keys, CLI tokens, sensor tags such as `[standdown-refuted]`, and symbols the plan intends to create.
  - "The file that defines every edited symbol" cannot be derived reliably from prose.
  - The schema needs a structured `edits: [{path, symbol, mode: edit|create}]` field.
- **`_DOOR_REFUSAL_REASON_TABLE`'s `value` row classifies the 78 historical value-door rows.** Phase 0 removes it, yet its own corpus needs that classification to mark them EXCLUDED.

**Over-scope.** About eight new modules, an eval harness with materialised historical trees, 7 phases and roughly 20 or more PRs, all for a pipeline producing 0 plans per week. Meanwhile Thomas's `.claude/workflows` (`bug-fix-backlog`, `plan-to-merged-pr`) already turn issues into plans and PRs with skeptic verification. The plan never weighs the cheaper option of routing gaps through that existing procedure instead of rebuilding it in-loop.

## Corrections

1. **Phase 1**
   - Rewrite D2 to target the stable slab. For `propose_plan` and the critic, pass `OBJECTIVE_PROMPT` with no self-model, or only `identity_statements`, and amend the invariant for those callers.
   - Drop the `next_task_directive` claim.
   - Replace the vacuous metrics (`issue_number`, `problem_ref`) with "count of operator-sourced gaps" and "share of mints from operator fuel versus detector fuel".
   - Replace "the smallest change to your own code" in the `propose_plan` prompt with gap-neutral wording. Evaluate the proposal 107 `work_target` framing for external gaps.
2. **Settle D1 before V1.** State explicitly whether source-budget and `refusal_caller` fuel stay admissible, and make V1 and `fuel_class_of` agree.
3. **Make `/gap` a message, not a dashboard write.** Telegram or dashboard writes a `messages.jsonl` row, and the loop calls `open_gap_issue`. That keeps the dashboard thin and keeps the GitHub write in the loop container.
4. **Phase 4**
   - Remove the "identical semantics" claim.
   - Scope `admit_mint` to the mint channel only. `_implement_approved_plans` and `_slice_scope_rejected_plan` keep a separate PR-count gate (`max_open_evolution_prs`) that never counts approved plans against themselves.
   - Add a test that 2 approved plans plus a cap of 2 still implements.
5. **Before any `plan_grounding.py` deletion**, move `_has_definition`, `PLANNER_READ_TAG` and `PLANNER_UNREAD_TAG` into `tree_retrieval.py` (or a tiny owner module), and keep `GroundingProbe` normalised on read.
6. **Reconcile V5 with the evidence.** Either drop "no new `_enabled` flag" (keep only "no flip of a flag the gap didn't name" and "no edit to a `Config` default the effective overlay already sets"), or lower the Phase 2 target to "at most 3 of 35 merged plans refused". Publish the exact merged-plan refusals the replay produces.
7. **Add a structured `edits[]` field** (`path`, `symbol`, `edit`/`create`) to the `propose_plan` schema. V4 validates that field mechanically; backticked prose stays advisory.
8. **Phase 0 harness**
   - Use the deployed `ref=` values from the pre-deploy notices in `messages.jsonl` as `mint_sha`.
   - Admit that statuses and draft bodies cannot be reconstructed from one rewritten row per plan.
   - Exclude refined plans (`refined_at` set) from draft-level validators, or label them "curated text".
   - Replace "reproduce ≥95% with today's door" with "replay the door at `mint_sha` with that sha's effective flags", or drop the reproduction gate.
   - Keep the `value` row in `_DOOR_REFUSAL_REASON_TABLE` for historical classification.
   - Start writing an append-only `plan_status_events` history (via `record_event`) now, so future replays have one.
9. **No live-decision-dependent shadow windows for deterministic checks.**
   - V4–V6 and lineage graduate on replay alone, with a fixed calendar deadline.
   - The critic gets a hard date: if it is not enforced by that date, its code is deleted.
   - Do not add `accept_rate_floor_enabled` (fuel scarcity already limits volume).
10. **Fix the rejection-learning lever.** In Phase 3, delete the priced `update_self_model` call in `learn_from_rejection` and keep `record_rejection` plus the `record_event` row.
11. **Treat an operator-labelled gap as `invited`** for lineage. Apply the `CLOSED` pre-spend refusal only to detector fuel.
12. **Give the critic a `list_proposal_statuses` read** (over `docs/proposals/README.md`) plus targeted CLAUDE.md invariant lookup, to cover the "against a settled direction" class. Route `git_log_search` through `VCSClient`. Make `pr_settled` read `version_archive.jsonl` plus `is_pr_settled` through a callable the agent passes in, not `settled_verdicts.jsonl`.
13. **Move CLAUDE.md invariant edits into the same PR as each deletion** (Phases 3–5), and fix the `RetiredConcept` naming.
14. **Fix the baselines.**
    - Re-mint rate becomes "decisions whose plan hits an existing lineage key ÷ decisions".
    - Essays per merge uses the September-onward 7.6.
    - Post-spend refusal uses the October figure.
    - Count `blocked` in the corpus.
15. **Cut scope to a minimal valid core first:**
    - Phase 1 (fuel and prompt);
    - the abstention union;
    - V4 and V6 over structured `edits`;
    - deletion of the zero-hit arms (`_cli_grounding_verdict`, `_evidence_cli_grounding_verdict`, theme and pending cluster, the dead theme arm).

    Then add an explicit decision point (D13): build the in-loop critic, or route operator gaps through the existing `/plan` and `review-plan` workflow procedure. Phases 3, 5 and 7 should start only after a set number (for example 10) of fuel-sourced drafts exist.
16. **Keep the curator's role open** (D5). Reassess it against the post-step-6 `curated_hash` skip before retiring its cadence. If it is kept, ground it by adding `curate_pending_plans` to `grounded_planning_callers` rather than building anything new.