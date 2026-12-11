# Overhaul plan: valid evolution plans through subtraction and external fuel

Proposed as **proposal 159** in `docs/proposals/core/`. Numbers 156–158 belonged to docs deleted on 2026-10-15 and should not be reused.

## 0. Thesis

The evidence points one way. Maestro writes invalid plans because:

- **Its fuel is its own story about itself.** About 99% of the 895 plans target its own machinery. Every `problem_ref` value is self-generated, and every self-model item points inward.
- **It answers each human rejection by adding another door guard, and every guard runs after the paid call.**
  - The guards amount to about 5.2k LOC of production code and about 17.5k LOC of tests.
  - They produced 41 content refusals.
  - They had no measurable effect on the human rejection rate, which has held at 85% in every window since August.
- **It cannot decline to plan.** That produced 27 plan-shaped abstentions and placeholders.
- **It lets plans pile up faster than one human can review them.** 503 refusals were for saturation alone.

The fix runs in four moves:

1. **Refuel.** Plans may start only from fuel that someone outside the agent has validated.
2. **Cap.** At most 2 live plans, with admission decided before any money is spent.
3. **Validate.** One deterministic validator that checks the plan's actual claims, plus an explicit "no plan" outcome. A separate critic follows later, in shadow mode first.
4. **Delete.** Remove the guard stack once the replacement is measured.

Every phase subtracts more than it adds.

Proposal 155 already removed `reflect` and made evolution gap-fed. It is still starved, though: `operator_github_logins = []`, and the `gaps.db` `gap_opens` table has 0 rows. It also ranks operator gaps last, in class 3 of `fuel_class_of`. This plan finishes that direction rather than replacing it.

---

## 1. Definition of a valid plan

A plan is **valid** when it meets all eight criteria below. The table says where each one is enforced. "Pre-spend" means before `EvolutionEngine.propose_plan`. "Draft" means after it, but before `notify_plan_for_review`. Nothing invalid reaches Thomas.

| # | Criterion | How it is enforced | Where |
|---|---|---|---|
| V1 | **External fuel.** The plan closes exactly one admitted gap issue that was opened or labelled by an operator login, by a Thomas `/gap` message, or by the red-main CI detector. | `select_evolution_fuel` and the trust check (`classify_gap_trust`, `effective_operator_logins`); `pin_gap_plan` stamps `issue_number`. Plans without a gap cannot be minted at all. | Pre-spend |
| V2 | **Reviewable WIP.** At most `pending_plan_submit_block_threshold` (set to **2**) live plans in total, and at most 1 per gap. | One admission function (§Phase 2) over `get_live_plan_records` / `LIVE_STATUSES`. | Pre-spend |
| V3 | **Not a re-mint.** No overlap of *mechanism keys* with any rejected, failed or duplicate-obsoleted plan, **at any age**. | Mechanism keys are the config keys, seam symbols and files the plan touches, computed deterministically. Lookup is against `rejection_history.jsonl` and `evolution_plans.jsonl`. A hit is refused, and Thomas gets a `[gap-decision #N]` question; the planner never argues with it. | Pre-spend (against the gap's target files and symbols) and at the draft step |
| V4 | **Real targets.** Every `files_affected` path exists unless it is declared `create:`. Every cited symbol resolves through `tree_retrieval.find_definition`, and **the file that defines each edited symbol appears in `files_affected`**. | `plan_validity.check_targets`, which reuses `resolve_tool_path` and `find_definition`. | Draft |
| V5 | **Small.** At most 3 non-test, non-docs files. Proposes no new `*_enabled` flag. Makes no flip of an `EXPERIMENTAL_FLAGS` or `CUTOVER_FLAGS` key unless the gap issue body (operator-authored) names that key. | `plan_validity.check_shape`, which reuses `flag_lifecycle` registries. | Draft |
| V6 | **Verifiable.** 1–10 acceptance criteria (`validate_acceptance_criteria_count`), and at least one names the gap's close condition as a test path or a `maestro …` / `pytest` command. Rejects placeholder or minimal-content bodies. | `plan_validity.check_criteria`; also `planner.check_plan_scope`, moved here from after approval. | Draft |
| V7 | **True premise, not already shipped.** The claim stated in the gap holds on today's tree and data, and no shipped owner already covers it. | The independent critic (§Phase 4), with required citations that are checked mechanically. It is advisory (shadow mode) until backtested. | Draft |
| V8 | **Human decides.** Only Thomas approves. The critic and validators can only reach `obsolete` through `mark_plan_obsolete`, which is reversible. | Unchanged from today: `update_plan_status` with `expect_content_hash`. | Human |

Criterion V7 settles "externally valuable" by provenance rather than by the planner's own judgment. The value judgment belongs to whoever raised the gap. The planner only has to close the gap it was given, and it is allowed to say the gap needs no code (§Phase 3, abstention).

---

## Phase 1: Refuel with only validated external fuel, and cut the inward fuel

**Goal:** a non-empty, trustworthy fuel stream, and a planner prompt that no longer carries the self-narrative.

**Changes**

- **Operator configuration (Thomas's act, a production TOML line).** Populate `[evolution_fuel] operator_github_logins`. The existing `operator_login_refusal` / `cli.py` preflight already guards against listing the loop's own login.
- **`evolution_fuel.fuel_class_of`.** Re-rank the classes as follows. Detector-opened `toolchain`/source-budget gaps no longer outrank the human.

  | Class | Fuel |
  |---|---|
  | 1 | Red gate (CI is external truth) |
  | 2 | Operator-labelled or operator-opened gap |
  | 3 | Detector `toolchain` / source-budget |

- **Thomas `/gap` command.** Extend `GapOpener` with `"operator_message"`. In the Telegram/dashboard inbound path (`messaging.py`, after the `chat_id` authorization that already exists), a `/gap <title>\n<body>` message calls `open_gap_issue`. The resulting door-written `gap_opens` row is trusted by `classify_gap_trust`.
  - This is a trust-chain change. The attack surface is a forged Telegram update. The control is the existing `chat_id` check, and a test must prove that an unauthorized chat opens nothing.
- **Planner system prompt.** For `propose_plan` only, `evolution_slot_system` takes the **stable** identity slab and drops the volatile slab: `open_questions`, `limitations_known` and `next_task_directive`.
  - This is a scoped amendment to the "Identity context in every call" invariant, so CLAUDE.md must be updated.
  - Today the planner sees "Do NOT mint any plan…" and 8 inward open questions on every call.
- **`GAP_CONTEXT_CAPS["recent_rejections"]`.** Remove this global 5×300 tail, which is unrelated to the gap. Rejection context returns only through mechanism-keyed lookup (Phase 2). `citing_reasons` stays, because it is specific to the gap.

**Deleted**

- `problem_ref` as a fuel channel. Its values are already `None` for gap plans; delete the field from the planner schema and normalise it on read through `ensure_schema`.
- `reality_inventory.clear_mint` at the door: it has 5 lifetime hits and is inert when `problem_ref` is `None`.
- `_REALITY_NAMES_FIELDS_PROMPT` and `new_capability_names`.

**Flags and rollout**

- No new flag. The fuel re-rank and `/gap` are additive to proposal 155's already-live path.
- The volatile-slab drop goes behind the existing `[sdk] single_use_evolution_calls_enabled` posture, which is already true in production.

**Tests**

- `tests/test_evolution_fuel*`:
  - the class ordering;
  - an operator-message row being trusted;
  - an unauthorized `chat_id` being refused, with a gap-store write asserted absent;
  - a refusal for the own login.
- `tests/test_identity_prompt_slabs.py`: extend it so it asserts that the `propose_plan` system prompt excludes the volatile fields.

**Success metric (production)**

- Within 14 days: `gap_opens` holds at least 3 rows from opener `operator_message` or from operator labels. Baseline is 0.
- 100% of new plans carry an `issue_number`. Baseline is 0.3% (3 of 895).
- 0 new plans have a self-generated `problem_ref`. Baseline is 53.

---

## Phase 2: Hard WIP cap and one pre-spend admission decision

**Goal:** every content-blind or fuel-derivable refusal runs before money is spent, from a single owner.

**Changes**

- Add **`maestro/plan_admission.py::admit_mint(fuel, live_plans, lineage) -> AdmissionVerdict`**. It is called from `self_health.admitted_evolution_fuel` and makes four checks in order:
  1. **The WIP cap.** Live count is at most `pending_plan_submit_block_threshold`, which is set to 2 in `maestro.production.toml`. This reuses the existing key rather than adding a rival.
  2. **One live plan per gap** (`gap_has_live_plan`).
  3. The **gap attempt budget** (`count_gap_attempts` against `max_plans_per_gap`, which is already 2).
  4. **Mechanism-lineage pre-check.** Mechanism keys are extracted from the gap issue's cited files, symbols and config keys, and looked up against `plan_lineage.lineage_hits(keys)`.
- Add **`maestro/plan_lineage.py`**:
  - `mechanism_keys(plan|text) -> frozenset[str]`. It is deterministic: AST-resolved symbol names, `[section] key` config tokens, and normalised file paths.
  - `lineage_hits(keys)`, an index over every rejected, failed and duplicate-obsoleted row, with **no age cutoff**. The index is built once per tick from `Memory`.
  - A hit refuses before the call and sends Thomas one `format_gap_decision_ask`. His `apply_gap_decision` reply ("proceed") is the only override.
  - The full reason text of the matching rejections, not 300 characters, is what the planner then sees for that gap.
- **One refusal ledger.** Every refusal, before or after the call, writes exactly one `gate_activations.jsonl` row through `_record_obsolete_duplicate` or its pre-spend twin. This ends the four-way split (obsolete text, gate rows, events, logs only) and the silent `return`s in guard #7 (exact title) and guard #8 (rejection cooldown).

**Deleted**

| Removed | Reason |
|---|---|
| `generation_gate.may_mint_plan` and `agent._pre_mint_generation_verdict` | Collapsed into `admit_mint`. The theme arm is dead code anyway (`candidate_is_self_measurement=False`). |
| `self_health._live_backlog_saturated` | Collapsed into `admit_mint`. |
| The door's generation-admission arm (338 refusals) and submit-block arm (165) in `submit_for_review` | Moved before the spend. |
| `pre_mint_generation_gate_enabled` and `generation_admission_enabled` | Collapsed through `CUTOVER_FLAGS`. The first is the most re-minted flip in the corpus. |
| `GENERATION_STANDDOWN_DIRECTIVE` arming | Admission refusal is a log plus a ledger row, not a self-model write. |

**Tests**

- `tests/test_plan_admission.py`, covering each branch:
  - cap hit;
  - per-gap hit;
  - budget spent;
  - lineage hit leading to a gap-decision ask;
  - a red-gate fuel exemption, preserving `bypasses_gates` for a live red `maestro:gate`.
- `tests/test_plan_lineage.py`: a key-extraction table. Include the production lineages (`pre_mint_generation_gate_enabled`, CI-pending hold, `curate_skip_serviced`) as `mem_fs` fixtures.

**Success metric**

- **Backtest, offline over `evolution_plans.jsonl`.** `lineage_hits` replayed in mint order must flag at least 60 of the 87 re-mint-tagged rejections, and at most 2 of the 35 merged plans. The 2 re-proposals Thomas explicitly invited (bba40b → f3c5c7) are allowed.
- **Live.**
  - 0 saturation-class obsoletes after a priced call. Baseline is 503.
  - The live count never exceeds 2.
  - Priced `propose_plan` calls per human-decided plan stay at or below 1.5. Baseline is 908/225 ≈ 4.0.

---

## Phase 3: Make abstention first-class, and run one deterministic draft validator

**Goal:** the planner can say "no plan", and a plan's checkable claims are checked by code, not by a probe the planner writes for itself.

**Changes**

- **Abstention.** The `propose_plan` structured-output schema becomes a discriminated union:
  - `{"decision": "plan", …}`, or
  - `{"decision": "no_plan", "reason": "already_shipped|not_reproducible|needs_human|out_of_scope", "evidence": [file::symbol…]}`.
  - `_plan_from_spec` returns `PlanDraft | Abstention`.
  - An `Abstention` writes nothing to `evolution_plans.jsonl`. It posts the evidence as a comment on the gap issue and sends one `[gap-decision #N]` question.
  - `UNPARSEABLE_PLAN_PLACEHOLDER` becomes a typed parse failure that is retried once and then recorded. It is **never** saved as a plan.
- **`maestro/plan_validity.py`, the single post-draft owner.** It contains `check_targets` (V4), `check_shape` (V5), `check_criteria` (V6) and `mechanism_keys` lineage (V3). It returns a typed `ValidityVerdict`.
  - A failure is first sent back to the planner **once**, in the same single-use call budget: "fix these specific defects: …".
  - A second failure leads to `obsolete` with `[invalid:<check>]`.
  - `planner.check_plan_scope` runs here, before notification, instead of in `loop/implementation.py::implement_plan` after approval.
- **Every rewrite goes back through the validator.** `Memory.refine_plan` callers, `_replan_for_scope` and `propose_plan_chain` slices must pass `plan_validity` before persisting.
- **Curator becomes feedback-only.** `curate_pending_plans` services only plans with `reviewer_feedback`, which is the proposal 145 path with 5 of 6 merged. In production, set `curate_every = 0` and keep `plan_feedback_enabled = true`. This saves most of the $277 curation spend, roughly 70% of which went to plans later rejected.
- **Planner read budget.** Raise `MAX_TREE_TOOL_CALLS` for `propose_plan` from 8 to 16. The validator now **rejects** unread wiring files, so the planner needs room to read them.

**Deleted**

| Removed | Reason |
|---|---|
| `plan_grounding.confirm`, `GroundingProbe`, `plan_introduces_witness`, `_PLAN_GROUNDING_PROMPT`, the `grounding` schema field | 20 refusals against 107 passed probes that were still rejected. V4 and V5 subsume the checkable part. |
| `flag_lifecycle.flag_graduation_grounding_verdict` and `_FLAG_FLIP_INTENT_RE` | Replaced by the registry check in V5. |
| `_cli_grounding_verdict`, `_evidence_cli_grounding_verdict` and their helpers (`_extract_added_cli_surface`, `_cited_cli_tokens`, …) in `evolution_submission.py` | 0 lifetime hits. V4 covers cited-symbol existence. |
| `unread_affected_paths` re-prompt | Folded into the validator feedback turn. |

**Flags and rollout**

- One new flag, `[loop] plan_validity_enabled`. It is default-off and is listed in `EXPERIMENTAL_FLAGS` with a `review_by` date 30 days out.
- It runs as a production canary in **shadow mode** first: the verdict is ledgered and not enforced, for 2 weeks or 10 drafts, whichever comes later.
- Enforcement is a human flip. Graduation collapses the flag.
- The deletions in this phase land in the graduation PR, not before it.

**Tests**

- `tests/test_plan_validity.py`, one test per check with pass, fail and fallback cases:
  - a missing path;
  - a `create:` path;
  - a symbol defined outside `files_affected`;
  - 4 files;
  - a new flag;
  - a flip named by the issue;
  - a placeholder body;
  - zero criteria.
- `tests/test_evolution_propose_abstention.py`, covering the union parse, the abstention side effects and the placeholder retry.
- `RETIRED_CONCEPTS` entries for `plan_grounding_probe` and `cli_grounding_door`, so the deleted arms cannot regrow.

**Success metric**

- **Backtest** over the 225 decided plans (190 rejected and 35 merged):
  - at least 34 of 35 merged plans pass;
  - at least 30 of the 42 tagged "wrong module / nonexistent symbol" rejections are refused;
  - 100% of placeholder and decline rows are refused;
  - at least 12 of the 15 tagged "front-runs cutover" rejections are refused.
- **Live:** 0 placeholder or decline plans reach Thomas, and 0 class-D ("wrong module") rejections over the first 20 human decisions.

---

## Phase 4: An independent critic for the semantic criterion (V7), backtested before it gates

**Goal:** apply the human's own rubric (`.claude/commands/review-plan.md`) in the loop, so the planner no longer grades itself.

**Changes**

- **Prerequisite: fix drift in `review-plan.md`.** Remove the references to the stage model, to `p.stage` and `p.expected_stage_impact`, and to `reflect()` aggregation. The rubric text becomes the critic's spec, loaded from one owner, `maestro/prompts/plan_critic.py`.
- **`maestro/plan_critic.py::critique(draft, gap) -> CriticVerdict`.**
  - It is a fresh `single_use_call` with no planner session, so it complies with the session invariant the same way `propose_plan` does under proposal 139.
  - It gets read-only tools with a budget of 24 calls:
    - the existing `tree` server;
    - `search_plans`, a new tool over **all** statuses including obsolete, with full reason text;
    - `read_effective_config`, which reads `maestro.toml` overlaid with `maestro.{env}.toml`;
    - `git_log_search`, read-only `git log -S`/`--oneline` with arguments allowlisted, added to `tree_retrieval`.
  - **Output:** `KEEP | REQUEST_CHANGES | REJECT`, plus a category, plus **at least one citation** of the form `file::symbol`, `plan_id` or `commit`.
  - **Mechanical check:** every citation must resolve (`find_definition`, a plan-id lookup, `git cat-file -e`). A verdict with an unresolved citation counts as `KEEP`, so the critic cannot reject on a vibe. Ties go to KEEP, which is the rubric's own default.
  - **REJECT** leads to `mark_plan_obsolete` with `[critic:<category>]`.
  - **REQUEST_CHANGES** leads to one redraft, then the validator, then a re-critique.
- **Calibration harness.** `scripts/backtest_plan_critic.py` is operator-run, priced and **not** in CI. It replays the critic over a frozen snapshot of the 225 decided plans, as of each plan's merge-base tree where feasible, otherwise today's tree with the already-shipped class excluded.
  - It is split by date to avoid fitting the corpus: tuned on August–September, judged on October.

**Flags and rollout**

- `[loop] plan_critic_enabled` is default-off. It runs shadow-only (verdict ledgered, plan still notified) until the October hold-out meets the bar below, then enforces.
- **Kill criterion, written now:** if 20 live human decisions after enforcement show an approval rate below 30%, delete the critic rather than extending the window.

**Tests**

Each branch with a `SDKMock`:

- citation resolves or fails;
- REQUEST_CHANGES loops exactly once;
- a REJECT ledger row;
- tool budget exhaustion leading to KEEP;
- the `git_log_search` argument allowlist refusing `--exec`-style input.

**Success metric**

- **Hold-out (October, 67 decided):** at least 70% of the tree-checkable rejections are refused (the "already shipped / false premise" share via `audit_checks.is_tree_checkable_rejection`), and at least 90% of merged plans are passed.
- **Live:** human approval rate of at least 50% over the first 20 decisions. Baselines are 11.7% since September and 13% in October.

---

## Phase 5: Delete the guard thicket and the inward planning feeders

**Goal:** remove what Phases 2–4 subsume, so the door is one admission check (`admit_mint`), one validator (`plan_validity`) and one critic (`plan_critic`).

**Deleted** (the target is at least 3,000 of about 5,160 guard LOC, with matching test removals):

| Item | Reason |
|---|---|
| `Memory.find_theme_cluster_pending_plans` (0 hits), `memory.find_pending_plan_cluster` (0 hits), `sweep_clustered_pending_plans`, `sweep_restatement_pending_plans`, `sweep_expired_pending_plans` | Under a cap of 2 there is no backlog to sweep. |
| `find_duplicate_pending_plan` / `is_plan_restatement` as door arms (1 lifetime hit; 0 of 59 human duplicates reached 0.5 Jaccard) | Replaced by `plan_lineage`. `consciousness.detect_restatement` stays only for self-model list items. |
| Rejection cooldown M1 (`_REJECTION_COOLDOWN_DAYS`) | Replaced by no-expiry lineage. |
| `is_source_task_recited` (5 hits) | Fuel is gap-pinned; `source_task_id` is advisory only. |
| `submit_for_review`'s sibling-exemption web | Shrinks with the arms it exempted. The target is under 300 lines, down from 1,452. |
| `learn_from_rejection`'s self-model and journal prose writes | The structured `rejection_history.jsonl` row stays as lineage input. The prose rewrite fed the "meta-fix for the rejection" loop. |
| `audit_checks._DOOR_REFUSAL_REASON_TABLE` regex reconstruction | One structured refusal ledger since Phase 2. |
| Superseded burn-ins | Proposals 114, 120 and 136 move to `retired`, and the door arms from proposal 143 go too. The 143 tree server stays as the planner and critic tool surface. Status changes are Thomas's PR. |

Further deletions come from `RETIRED_CONCEPTS` additions and CLAUDE.md edits. The "Restatement gate" invariant paragraph collapses to one line pointing at `plan_lineage` / `plan_validity` / `plan_critic`. The "Pending-plan saturation guards" and "Plan grounding" lines are replaced.

**Tests:** the deleted arms' test modules go. `tests/test_retired_concepts.py` gains the new entries, and `tests/test_source_file_size.py` must stay green. `evolution.py` (3,510 lines) and `memory.py` (4,825 lines) shrink, and the new modules stay small.

**Success metric**

- `git diff --stat` for the phase shows a net removal of at least 3,000 production lines.
- Over the 30 days after this phase, the approval rate is no worse than Phase 4's live figure.
- Mint-side spend per merged plan is at most $5. Baseline is $29.5.

---

## Overall scorecard (measured from `evolution_plans.jsonl`, `rejection_history.jsonl` and `cost_samples.jsonl`)

| Metric | Baseline | Target |
|---|---|---|
| Merged ÷ human-decided | 11.7% (Sep+), 13% (Oct) | ≥ 50% |
| Obsolete after a priced call | 629 / 895 (70%) | ≤ 10% of priced mints |
| Re-mint-class rejections (C) | 37 primary, 87 tagged | 0 |
| Wrong-module or nonexistent-symbol rejections (D) | 42 tagged | 0 |
| Plans with an external `issue_number` | 0.3% | 100% |
| Live plans at once | up to 5+ (cap), hundreds historically | ≤ 2 |
| Mint plus curate spend per merged plan | $29.5 | ≤ $5 |
| Thomas's rejection essays per merge | 5.4 (190 / 35) | ≤ 1 |

---

## Risks

1. **Zero fuel means zero plans.** That is the right failure: a vacuous "valid" beats invalid. The mitigations are `/gap`, operator logins and red-main detection. If Thomas raises nothing, Maestro should do nothing, and the score of interest is approval rate, not volume.
2. **Lineage over-blocks a legitimate retry.** Mechanism keys are coarse; for example, every plan touching `evolution_submission.py::submit_for_review` collides. The mitigation is the `[gap-decision]` ask, since the human can override. Key on symbol plus config key, not file alone, and check against the merged-pass backtest (at most 2 of 35 refused).
3. **Critic false rejections hide good plans.** The mitigations are: shadow mode first; required citations that resolve; ties go to KEEP; obsolete is reversible; and the written kill criterion.
4. **Backtest leakage.** The corpus is judged against today's tree, so "already shipped" is trivially true for plans that later merged. Use the date split and merge-base trees, and report the already-shipped class separately.
5. **Invariant churn.** The change amends the identity-slab invariant, and the CLAUDE.md restatement and saturation paragraphs. Every amendment lands in the same PR as its code, with `RETIRED_CONCEPTS` entries so the deleted arms cannot regrow incident by incident.
6. **Trust-chain expansion through `/gap`.** It relies entirely on the `chat_id` authorization. That needs an explicit negative test, and `/gap` text enters prompts only through `taint.mark_untrusted`.
7. **The process mirrors the mill.** This proposal must itself obey its success metrics. Each phase's kill criterion deletes code rather than extending a burn-in window, unlike the 22 proposals currently sitting in observing.

**Key files:**
- `/home/maestro/maestro.dev/maestro/evolution_fuel.py` (`fuel_class_of`, `GAP_CONTEXT_CAPS`, `open_gap_issue`, `GapOpener`, `classify_gap_trust`)
- `/home/maestro/maestro.dev/maestro/loop/self_health.py` (`admitted_evolution_fuel`, `_live_backlog_saturated`, `evolve_with_fuel`)
- `/home/maestro/maestro.dev/maestro/generation_gate.py` (`may_mint_plan`)
- `/home/maestro/maestro.dev/maestro/evolution_submission.py` (`submit_for_review`, `_cli_grounding_verdict`, `_evidence_cli_grounding_verdict`, `_record_obsolete_duplicate`)
- `/home/maestro/maestro.dev/maestro/evolution.py` (`propose_plan`, `_plan_from_spec`, `UNPARSEABLE_PLAN_PLACEHOLDER`, `unread_affected_paths`, `curate_pending_plans`, `propose_plan_chain`, `learn_from_rejection`)
- `/home/maestro/maestro.dev/maestro/plan_grounding.py`
- `/home/maestro/maestro.dev/maestro/tree_retrieval.py` (`MAX_TREE_TOOL_CALLS`, `find_definition`, `search_rejections`)
- `/home/maestro/maestro.dev/maestro/memory.py` (`EvolutionPlan`, `find_duplicate_pending_plan`, the `sweep_*` functions)
- `/home/maestro/maestro.dev/maestro/planner.py` (`check_plan_scope`)
- `/home/maestro/maestro.dev/maestro/flag_lifecycle.py`
- `/home/maestro/maestro.dev/.claude/commands/review-plan.md`

The plan-mode placeholder file is at `/home/maestro/.claude/plans/create-a-plan-to-gentle-willow-agent-a2dc1854f358dc506.md`.