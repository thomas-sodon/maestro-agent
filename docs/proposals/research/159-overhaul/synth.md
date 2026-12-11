# Maestro evolution-plan validity overhaul: scored designs and a combined plan

## Part 1: Scoring the three candidate designs

A higher score is better on every axis. For "implementation risk", 10 means the lowest risk.

| Axis | Ground-first | Subtract-and-refuel | Feedback-loop |
|---|---|---|---|
| Likely effect on the human accept rate | **7**. Receipts, lineage and a critic go after the A/B/C/D classes. The fuel problem is only an operator footnote. | **7**. It fixes the input (external fuel, inward context removed) and adds the cheap zero-SDK checks first. The semantic critic comes last. | **8**. Lineage is keyed by mechanism and grounded in full reason text, plus a critic and an accept-rate floor. It is the most direct attack on classes C/E (46% of rejections are tagged re-mint). |
| Falsifiability | **8**. Replay harness, shadow modes, a written kill criterion. Pinned-commit replay is named but not leakage-tested. | **7**. Backtests and kill criteria are present, but it mostly replays against today's tree with exclusions, so leakage is handled weakly. | **10**. Replay pinned to the mint commit, ledger cutoff at `created_at`, an explicit leakage test, a held-out October split, pre-registered thresholds, Wilson intervals, and a corpus that grows from every disagreement. |
| Implementation risk | **4**. The mint becomes two priced calls, receipts are re-executed with quote-substring matching, and a prose citation extractor gates every plan. That is brittle and costs $1.50–2 per mint. | **7**. Mostly deletions plus small zero-SDK modules. The only priced addition (the critic) comes last and runs in shadow first. | **5**. It adds five new modules, a new ledger and a priced backfill to extract grounds. `TreeView.at_commit` cannot work as written: `tree_retrieval.TreeView` holds a filesystem `root: Path`, so a historical tree has to be materialised. |
| Respect for invariants | **7**. Session-attached through `single_use_call`, and the critic cannot approve. It adds a new git subprocess seam. | **6**. It amends the "Identity context in every call" invariant (drops the volatile slab for the planner) and widens the trust chain (`/gap` over Telegram). | **8**. No identity amendment, one owner per ledger, AST guards, and the critic is read-only. |
| Simplicity (net code removed) | **4**. Adds about 3 modules and 6 tools, deletes about 1.5k LOC. | **9**. Deletes 3k LOC or more, makes the door three owners, drops curate cadence, sets the WIP cap to 2. | **5**. Deletes about 3k LOC but adds `plan_corpus`, `plan_replay`, `plan_validity`, `verdict_memory`, `plan_claims` and `plan_critic`. |
| **Total** | **30** | **36** | **36** |

### Choice of spine: subtract-and-refuel

The two leaders tie. The tie goes to subtract-and-refuel for three reasons:

1. **It matches the human's current direction.** That direction is proposal 155 "no fuel, no spend", the revenue-lineage retirement on 10-15, and "retire the moles".
2. **It orders phases by impact per cost.** The binding constraint is fuel: `operator_github_logins = []` and `gap_opens` has 0 rows, so nothing can be measured live until fuel exists. Its next steps are zero-SDK checks that kill whole classes (D, F, placeholders) at almost no cost.
3. **It is the only design where every phase removes more code than it adds.** The alternatives would be adding guard number 13.

### What the combined plan takes from the other two designs

**From feedback-loop:**
- the temporal-fidelity replay harness as a gate in front of every phase;
- the held-out October split and Wilson intervals;
- mechanism-keyed lineage with `invited` release;
- the disagreement corpus;
- the accept-rate floor.

**From ground-first:**
- the critic's evidence tools: `read_effective_config`, `git_log_search`, `search_plan_ledger` over all statuses, and `pr_settled`;
- the `existing_owner` schema field;
- one typed refusal ledger;
- "the throttle holds the plan, never notifies it unchecked".

**Rejected from ground-first:** the two-call mint and receipt re-execution. Grounded reads alone did not move outcomes: 45 grounded rejections against 9 merges, and a 53–59% tree-checkable share after proposal 143. The extra priced call is not justified until the replay shows it beats a planner with one call and a larger read budget. It is listed as an open decision (D8).

---

## Part 2: The overhaul plan

### 1. Context: the measured problem

All figures come from the read-only production ledgers in `/home/maestro/maestro/data`.

**Outcomes**
- **895 plans** were minted between 2026-08-16 and 2026-10-10: 35 merged (3.9%), 190 rejected, 655 obsolete, 11 failed.
- **The accept rate is falling.** Merged ÷ human-decided was 24% in August and **11.7% since 09-01** (18/154). It was 13% in October.

**Why the 190 rejections happened** (multi-label; the reviewer usually gives 2–5 grounds each)

| Ground | Rejections | Note |
|---|---|---|
| False or stale premise | 94 | 22 of the 23 plans citing #3971 were minted *after* it merged |
| Already shipped | 90 | |
| Re-mint of a rejected or obsoleted lineage | 87 | `pre_mint_generation_gate_enabled` was minted about 72 times |
| Wrong module or nonexistent symbol | 42 | |
| Front-runs a human cutover | 15 | |
| At least one ground that was checkable at mint time | **171/190 (90%)** | |

The human's own categories were: duplicate 93, wrong_approach 53, not_needed 40.

**The guards do not measure validity**
- 503 of 655 obsoletes were saturation refusals, and 78 were refused by the value door, which is now retired.
- Content arms produced only 41 refusals in total.
- **0 of the 59 human-labelled duplicates** reached the 0.5 Jaccard threshold against any earlier plan. The highest was 0.35.
- **All 107 rejected plans that carried a `plan_grounding` probe had passed it.** That includes 32 of the 65 `BEHAVIOR_ABSENT` plans, which were rejected as already shipped.
- There are about 5.2k LOC of plan-gating code and about 17.5k LOC of tests behind these guards.

**Spend comes before refusal**
- 629 of 895 plans (70%) were obsoleted within 60 seconds of the priced call.
- Mint plus curate spend is **$29.5 per merged plan**, and about $398 of that went to dead-on-arrival plans.
- The curator refined 202 plans, 151 of which were later rejected ($277 total).

**The inputs form a closed loop**
- About 99% of plans target Maestro's own machinery.
- All 35 self-model items point inward, and every `problem_ref` was self-generated.
- Only 0.3% of plans carry an `issue_number`.
- The planner sees `GAP_CONTEXT_CAPS["recent_rejections"] = GapCap(5, 300)`, but the median human reason is about 1,750 characters.
- `propose_plan` has no "no plan" output, which produced 27 plan-shaped abstentions or placeholders.
- `check_plan_scope` runs only after approval.
- `curate_pending_plans`, `_replan_for_scope` and `propose_plan_chain` rewrite plan bodies without re-grounding.

**What works**
- Plans that received `reviewer_feedback` (proposal 145) merged **5 of 6** times.
- Approved plans tend to be corrective, 1–3 files, `DEFECT_PRESENT` (24% approved, against 8% for `BEHAVIOR_ABSENT`), and add no new flag (20% against 8%).

**Current state**
- Proposal 155's fuel-gated `evolve` is live in production (`d731ea2f0`) and has minted nothing since 10-10.
- `fuel_class_of` (in `maestro/evolution_fuel.py`) ranks an operator `gap:maestro` issue as **class 3, the lowest**.
- Two plans are pending. 9346a4c1fcbc re-mints rejected 34088f, a premature `curate_skip_serviced` graduation.

**Metric discrepancy to settle.** The tree-checkable share is 68% (92/135) when computed with `audit_checks.is_tree_checkable_rejection` over the full reason, and 53–61% with proposal 143's keyword proxy. Phase 0 pins one oracle before anything is judged against it.

### 2. Definition of a valid plan

A plan is valid only if V1–V9 all hold. Each criterion has **one** enforcement owner.
- **Pre-spend** means before `EvolutionEngine.propose_plan`.
- **Draft** means after the draft and before `notify_plan_for_review`. Nothing that fails a draft check reaches Thomas.
- Every refusal goes through `Memory.mark_plan_obsolete` (reversible) with a typed `[invalid:V<n>:<detail>]` reason and exactly one `gate_activations.jsonl` row.

| # | Criterion | Mechanism (owner) | Where |
|---|---|---|---|
| V1 | **External fuel.** The plan closes exactly one trusted `gap:*` issue: one labelled or opened by an operator login, or the red-main CI detector's `maestro:gate`. | `evolution_fuel.select_evolution_fuel` plus the trust check, both unchanged; `pin_gap_plan` stamps `issue_number`. | pre-spend |
| V2 | **Reviewable WIP.** At most `pending_plan_submit_block_threshold` live plans (set to 2 in production), at most 1 per gap, and within the `max_plans_per_gap` budget. | New `plan_admission.admit_mint` (Phase 4). Until then, the existing `generation_gate.may_mint_plan` and `_live_backlog_saturated`. | pre-spend |
| V3 | **Not a re-mint.** The plan's mechanism keys do not hit a *closed* lineage. A hit on an *open* lineage must carry an `answers_prior[]` entry for each prior plan id. There is no age limit, and obsolete-for-duplication rows count. | New `plan_lineage.mechanism_keys` / `lineage_hits` (Phase 3). | pre-spend (keys from the gap issue) and draft (keys from the draft) |
| V4 | **Real targets.** Each `files_affected` path exists or is declared `create`. Every backticked symbol resolves. The file that defines every edited symbol is listed. `existing_owner` resolves, or the plan declares `none`. | New `plan_validity.check_targets`, reusing `tree_retrieval.find_definition` and `resolve_tool_path`. | draft |
| V5 | **Shape.** At most 3 non-test, non-docs files. No new `*_enabled` flag. No change to an `EXPERIMENTAL_FLAGS` / `CUTOVER_FLAGS` entry or to an effective TOML key unless the operator-authored gap body names that key. No edit to a `Config` dataclass default whose key the effective overlay already sets (the 8a7304 class). | `plan_validity.check_shape`, using the `flag_lifecycle` registries and the `toml_config` overlay. | draft |
| V6 | **Verifiable.** 1–10 acceptance criteria (`types.validate_acceptance_criteria_count`). At least one criterion names a test path, a resolvable symbol, or a shipped `maestro …` / `pytest` command. No placeholder or empty body. `planner.check_plan_scope` passes. | `plan_validity.check_criteria`; `check_plan_scope` moves here from `loop/implementation.py`. | draft |
| V7 | **Honest abstention.** If no valid plan exists, the output is `{"decision":"no_plan", …}`, not a plan-shaped decline. | `propose_plan` schema union; `_plan_from_spec` returns `PlanDraft \| Abstention`. | draft |
| V8 | **True premise, not already shipped, sound mechanism.** Covers reviewer classes A, B and G. | Independent critic `plan_critic.critique` (Phase 5). Its citations are verified mechanically, and an unverifiable REJECT is downgraded to KEEP. | draft |
| V9 | **The human decides.** | Unchanged: `update_plan_status` with `expect_content_hash`. The critic and validator can only reach `obsolete`. | human |

### 3. The offline evaluation harness (Phase 0: everything else depends on it)

**Purpose.** No validity mechanism ships, enforces or is deleted without a replay number from this harness.

**Corpus.** `maestro/plan_corpus.py::build_labelled_corpus(memory_dir)` builds the labelled set.
- **Sources.** The last row per `plan_id` from `evolution_plans.jsonl`, joined with `rejection_history.jsonl`.
- **Labels:**
  - `ACCEPT`: merged.
  - `ACCEPT_IMPL_FAIL`: approved, then failed for an implementation reason. Reported separately.
  - `REJECT`: carries the human `rejection_category` plus a taxonomy class A–G. Classes come from one pinned oracle, `audit_checks.is_tree_checkable_rejection` extended with the C/D/F regex families from the dossier. Multi-label tags are kept as well.
  - `DOOR_REFUSED`: the 41 content refusals.
  - `EXCLUDED`: saturation and value-door obsoletes.
- **Mint commit.** Each row stores `mint_sha = git rev-list -1 --before=<created_at> origin/main`.

**Temporal fidelity, so the replay does not leak the answer**
- **Tree.** A validator sees the tree at `mint_sha`. Because `tree_retrieval.TreeView` is a `root: Path` plus `tracked`, the operator-run harness materialises each distinct `mint_sha` once with `git archive <sha> | tar -x` into a scratch cache. The existing tools then run unchanged against `TreeView(root=<cache>, tracked=<ls-tree>)`.
  - Unit tests never do this. They mock `subprocess` and build `TreeView` over `mem_fs`.
- **Ledgers.** Plan and rejection ledgers are cut off at `created_at`. A leakage test asserts that a verdict dated after `created_at` is invisible.
- **Ledger-dependent claims (class B).** Historical `data/` state cannot be recreated, so B is reported as "tree-only replay" and graduated on live metrics instead.

**Splits.** Tune on 08-16 → 09-30; judge on the held-out set 10-01 → 10-10 (67 rejected, 10 merged). Thresholds are pre-registered below and are not changed after the held-out set has been seen.

**Validators**
- A validator is a `Callable[[LabelledPlan, ReplayContext], Verdict]`.
- Deterministic validators replay for free.
- Priced validators (the critic) run through `call_policy.single_use_call` under a `--budget-usd` clamp, the same pattern as the `workspace-counterfactual` clamp.

**CLI.** `maestro plan-eval [--validator NAME|door|all] [--split train|test] [--budget-usd N] [--json]`.
- Read-only apart from metered SDK rows.
- Reports, per validator: catch rate by class, false refusals on `ACCEPT` rows, Wilson 80% intervals, and cost.

**Baseline replay.** Replay today's `submit_for_review` arms at each `mint_sha`. The harness is trusted only if it reproduces the recorded door outcome on at least 95% of the 41 door-refused plus 190 rejected rows. If it does not, nothing below graduates.

**Pinned regression fixtures.** A frozen 40-row sample, stratified by class and including 9346a4c1fcbc / 34088f, bba40b → f3c5c7 and 8a7304, is committed as a `mem_fs` fixture. CI then catches a regression after any deletion PR.

### 4. Phased roadmap (ordered by expected impact per cost)

Every phase lands as one or more small PRs that Thomas reviews. Every flag goes through `flag_lifecycle.EXPERIMENTAL_FLAGS` with a `review_by` date, and through `PROD_ONLY_CANARIES` when canaried. **Each phase has a written kill criterion that deletes code rather than extending a burn-in window.**

---

#### Phase 0: Eval harness, pinned objective, rubric repair (zero runtime change)

**Changes**
- `maestro/plan_corpus.py` and `maestro/plan_replay.py` (§3), plus the `cmd_plan_eval` subcommand in `maestro/cli.py`.
- `maestro/plan_validity_report.py` with the `maestro plan-validity [--since] [--json]` CLI. It computes:
  - accept rate over the rolling last 20 decisions and per month;
  - premise accuracy, using the pinned tree-checkable oracle;
  - re-mint rate;
  - refusals by V-tag;
  - mint, curate and critic spend per accepted plan, using the existing `usage.jsonl` window attribution;
  - reviewer load in reason characters per decision.
- Repair drift in `.claude/commands/review-plan.md` and `review-plans.md`:
  - remove the stage model, `p.stage` and `p.expected_stage_impact`;
  - remove the `reflect()` aggregation, which was deleted by proposal 155.

  This rubric becomes the critic's spec in Phase 5.
- Add a CLAUDE.md CLI line for the two new read surfaces.

**Deletions**
- Fold `measure-dead-on-arrival-mints`, `measure-planning-grounding` and `measure-rejection-classes` (with their `audit_checks` measure functions) into `plan-validity`, migrating their tests.
- Remove the retired value-claim rows in `audit_checks._DOOR_REFUSAL_REASON_TABLE`.

**Flag / rollout.** None; this is offline tooling.

**Tests**
- `tests/test_plan_corpus.py`: label join, the excluded-saturation branch, an unparseable `created_at`, and a missing rejection row.
- `tests/test_plan_replay.py`: mocked git (missing path, renamed file, a commit before repo start), the leakage guard, split boundaries, and budget clamp exhaustion.
- `tests/test_plan_validity_report.py`: empty ledger, all-obsolete ledger, and cost rows outside every window.

**Success metric**
- `plan-validity --since 2026-09-01` reproduces 11.7% accept and the pinned tree-checkable share within ±2 points.
- The door replay reproduces at least 95% of recorded outcomes.
- **Kill:** if the harness cannot reproduce history, stop and repair it. No later phase graduates on an untrusted harness.

---

#### Phase 1: Refuel with external work and cut the inward planner context

**Changes**
- **Human operator step.** Set `[evolution_fuel] operator_github_logins = ["<thomas-login>"]` in `maestro.production.toml`. It is `[]` in `maestro.toml` today and not overridden in production.
  - The existing preflight already refuses the loop's own login.
- **`evolution_fuel.fuel_class_of`** re-ranks fuel:

  | Class | Fuel |
  |---|---|
  | 1 | Red `maestro:gate` (CI is external truth) |
  | 2 | Operator-labelled or operator-opened gap (today class 3) |
  | 3 | Detector `toolchain`, source-budget, `gap:capability` |

  The docstring is updated to match.
- **`render_gap_block`** stops consuming `GAP_CONTEXT_CAPS["recent_rejections"]`, the global 5×300 tail that has nothing to do with the gap. `citing_reasons` stays, because it is specific to the gap. Lineage-matched verdicts in full replace the tail in Phase 3.
- **Planner system prompt** (decision D2).
  - For the `propose_plan` and `plan_critic` callers, `evolution_slot_system` takes the identity **stable** slab only.
  - It drops `open_questions`, `limitations_known` and `next_task_directive`. In production these are currently 8 inward questions plus "Do NOT mint any plan…".
  - The CLAUDE.md "Identity context in every call" line gains a one-clause scoped exception, and `tests/test_identity_prompt_slabs.py` asserts it.
- **`problem_ref` stops being fuel.** It is removed from the `propose_plan` schema and normalised on read (schema-normalisation invariant). `rejection:*`, `sensor:*` and `audit:*` values were all self-generated.
- **Optional (decision D1).** A `/gap <title>\n<body>` Telegram or dashboard command calls `open_gap_issue` with a new `GapOpener` value `"operator_message"`.
  - It runs strictly after the existing inbound `chat_id` authorisation.
  - The text enters prompts only through `taint.mark_untrusted`.
  - A negative test asserts that an unauthorised chat writes no `gap_opens` row.

**Deletions**
- The `reality_inventory.clear_mint` door arm in `submit_for_review`: 5 lifetime hits, and inert because gap plans pin `problem_ref=None`.
- `_REALITY_NAMES_FIELDS_PROMPT` and the `new_capability_names` schema field.
- `reality_inventory` itself stays as a read source for the critic.

**Flag / rollout.** No new flag; the change is additive to proposal 155's live path. The identity-slab change ships in its own PR so it can be reverted alone.

**Tests**
- `tests/test_evolution_fuel*`: class order (operator 2 above detector 3, red gate 1), and a door-written `operator_message` row being trusted.
- If D1 is accepted: an unauthorised `chat_id` opening nothing.
- `tests/test_identity_prompt_slabs.py`: the planner system prompt excludes the volatile fields, and the other callers are unchanged.

**Success metric (production, 14 days)**
- At least 3 operator-sourced `gap_opens` rows or labels (baseline 0).
- 100% of new plans carry `issue_number` (baseline 0.3%).
- 0 new plans carry a self-generated `problem_ref` (baseline 53).
- **Kill:** none. If no operator gaps appear, Maestro correctly does nothing, and the replay metrics carry the later phases.

---

#### Phase 2: Abstention plus one deterministic draft validator (zero SDK; covers classes D and F, placeholders and declines)

**Changes**
- **Abstention (V7)**
  - The `propose_plan` structured output becomes a union:
    - `{"decision":"plan", …}`, or
    - `{"decision":"no_plan", "reason":"already_shipped|not_reproducible|needs_human|out_of_scope", "evidence":[file::symbol…]}`.
  - `EvolutionEngine._plan_from_spec` returns `PlanDraft | Abstention`.
  - An `Abstention` writes no plan row. It records `plan_abstained` through `Journal.record_event`, comments its evidence on the gap issue, counts against `max_plans_per_gap`, and, once the budget is spent, routes to the existing `format_gap_decision_ask`.
  - `UNPARSEABLE_PLAN_PLACEHOLDER` stops being saved. A parse failure is a typed event, retried once.
- **New schema fields:**
  - `existing_owner` (`file::symbol` or `none`);
  - `files_affected[].mode ∈ {edit, create}`;
  - `answers_prior[]`, which is used in Phase 3.
- **`maestro/plan_validity.py`** is the single post-draft owner of the deterministic checks:
  - `check_targets` (V4), with `tree_retrieval.find_definition` and `resolve_tool_path` over the live `TreeView`;
  - `check_shape` (V5), using `flag_lifecycle.EXPERIMENTAL_FLAGS` and `CUTOVER_FLAGS` plus the effective overlay through `toml_config`;
  - `check_criteria` (V6), with `planner.check_plan_scope_detailed` moved here.
  - It returns a typed `ValidityVerdict`.
  - On the first failure, one in-budget "fix exactly these defects" turn goes back to the planner. On the second, the plan becomes `obsolete [invalid:V<n>]`.
  - It runs at the top of `submit_for_review`.
- **Every rewrite re-enters the validator.** That covers:
  - callers of `Memory.refine_plan` (`curate_pending_plans`);
  - `loop/implementation._replan_for_scope`;
  - `propose_plan_chain` slices at promotion.
- **`loop/implementation.implement_plan`** keeps only a cheap defensive re-check. Scope is now settled before notification, so no approval is spent on an out-of-scope plan.
- **Read budget.** Raise the per-caller budget for `propose_plan` from `MAX_TREE_TOOL_CALLS = 8` to 16. The validator now refuses an unlisted wiring file, so the planner needs room to find it. Keep this only if the Phase 0 replay of planner variants shows a gain (D8).

**Deletions**
- The `unread_affected_paths` re-prompt, which is subsumed by the validator's fix turn.
- The `flag_lifecycle.flag_graduation_grounding_verdict` call and `_FLAG_FLIP_INTENT_RE`. V5's registry diff keys on the mechanism, not on regex. The regex was bypassed by 9346a4c1fcbc and then patched in #4607.
- `_cli_grounding_verdict` and `_evidence_cli_grounding_verdict`, with their helpers (`_cited_cli_tokens`, `_extract_added_cli_surface`): 0 lifetime hits, and V4 resolves cited CLI tokens against `_shipped_cli_surface`. If their AST walk is still used elsewhere, keep `_shipped_cli_surface` as a V4 helper.
- These land in the graduation PR. Add `RETIRED_CONCEPTS` entries `cli_grounding_door` and `flag_flip_intent_regex`.

**Flag / rollout**
- `[loop] plan_validity_enabled`, default off.
- Production shadow mode (verdict ledgered, plan still notified) for 10 drafts or 2 weeks, whichever comes later.
- Thomas flips enforcement, and the flag collapses through `CUTOVER_FLAGS`.

**Tests**
- `tests/test_plan_validity.py`, with pass, fail and fallback cases for:
  - a missing path, and a `create` path;
  - a symbol defined in two files;
  - an edited symbol defined outside `files_affected` (the "`submit_for_review` lives in `evolution_submission.py`" class);
  - an `existing_owner` that does not resolve;
  - 4 source files;
  - a new `_enabled` flag;
  - an `EXPERIMENTAL_FLAGS` flip that the gap does or does not name;
  - an overlay-shadowed `Config` default;
  - a placeholder body;
  - zero criteria;
  - the fix turn followed by a second failure.
- `tests/test_evolution_propose_abstention.py`: the union parse, abstention side effects (no plan row, and the event is recorded), and the parse-failure retry.
- Rewrite re-validation for all three rewrite paths.

**Success metric**
- **Replay, held-out October split:**
  - refuses at least 70% of class-D-tagged rejections;
  - refuses at least 80% of F-tagged rejections;
  - refuses 100% of placeholder and decline rows;
  - passes at least 34 of 35 merged plans;
  - refuses 9346a4c1fcbc.
- **Live:** 0 placeholder or decline plans and 0 class-D rejections over the first 20 human decisions.
- **Kill:** a merged-plan false-refusal rate above 10% on replay means the failing check is deleted, not loosened ad hoc.

---

#### Phase 3: Mechanism-keyed lineage memory (classes C and E, at any age)

**Changes**
- **New module.** `maestro/plan_lineage.py` (zero SDK).
- **`mechanism_keys(text | plan) -> frozenset[str]`**
  - Keys are deterministic: `[section] key` and `Config` field tokens; symbols resolved through `find_definition`; normalised edit-site paths; CLI tokens; sensor tags.
  - Keys are **symbol plus config key, not bare file**, so that every plan touching `evolution_submission.py` does not collide.
- **`lineage_hits(keys, as_of)`**
  - An index over every `rejected`, `failed` and duplicate- or lineage-obsoleted row in `evolution_plans.jsonl`, plus `rejection_history.jsonl`, with **no age cutoff**.
  - It returns one of:
    - `CLOSED`: at least 2 human rejections on a shared primary key, or 1 rejection plus at least 2 lineage obsoletes, with no later `reviewer_feedback` and no `invited`;
    - `OPEN(prior_ids)`;
    - `CLEAR`.
  - `invited` is set when Thomas's reason contains an explicit re-proposal invitation (bba40b → f3c5c7), or when the plan reached him through request-changes.
- **Pre-spend check.** `self_health.evolve_with_fuel` computes keys from the gap issue's title, body and cited symbols.
  - On `CLOSED`, skip `propose_plan` and send one `[gap-decision #N]` ask ("lineage rejected N times: build/buy/drop?").
  - `apply_gap_decision` "proceed" is the only reopen. The loop never reopens a lineage itself.
- **Draft check.** `submit_for_review` re-matches on the draft's keys.
  - On `OPEN`, `answers_prior[]` must cover every prior plan id (checked mechanically). Whether the answers are real is judged by the critic in Phase 5.
  - On `CLOSED`, the plan becomes `obsolete [invalid:V3:closed]`.
- **Planner context.** `render_gap_block` adds a new cap `GAP_CONTEXT_CAPS["lineage_verdicts"] = GapCap(3, 2000)`: the three key-matched human reasons **in full**, plus live-plan edit sites (class E).
  - This replaces the global 5×300 tail removed in Phase 1.
- **Tree tool.** `tree_retrieval.search_rejections` becomes `search_plan_ledger`, covering all statuses (including obsolete and failed) plus `version_archive.jsonl`, at up to 2,000 characters.
- **Stop the self-model prose loop.** `EvolutionEngine.learn_from_rejection` stops writing `capabilities_known`, `limitations_known` and journal inner-thought. The classifier category row stays as lineage input. No priced grounds-extraction backfill is needed, because the full reason text is the stored ground.

**Deletions** (at enforcement)
- The rejection cooldown loop (`_REJECTION_COOLDOWN_DAYS` with `is_plan_restatement` over rejections).
- The inline exact-title arm.
- `memory.is_source_task_recited`, replaced by a branch key.
- `find_theme_cluster_pending_plans` and `find_pending_plan_cluster`: 0 lifetime hits.
- `find_duplicate_pending_plan` as a Jaccard primary: 1 lifetime hit. Key overlap against `LIVE_STATUSES` replaces it.
- `consciousness.detect_restatement` stays for self-model list items only.

**Flag / rollout.** `[loop] plan_lineage_enabled`, moving off → shadow (log `LineageMatch` and inject full verdicts, refuse nothing) → enforce → collapse.

**Tests**
- A `tests/test_plan_lineage.py` key-extraction table built from real paraphrase pairs: the `pre_mint` "graduate" and "evidence-gated" rewordings, CI-pending hold, and `curate_skip_serviced`.
- The `invited` and feedback release paths.
- The `CLOSED` pre-spend path: assert through SDKMock that no SDK call is made.
- Partial `answers_prior` coverage.
- An unresolved symbol: the key is dropped and a gate row is recorded, never swallowed.
- An AST guard that `plan_lineage` is the sole lineage-index builder.

**Success metric**
- **Replay, held-out October:**
  - flags at least 70% of class-C-tagged rejections and at least 60% of class E;
  - flags at most 1 of 10 October merged plans and 0 `invited` merges;
  - flags at most 2 of 35 across all merged plans.
- **Live:** re-mint rate of at most 10% over the next 20 decisions (baseline 46%).
- **Kill:** a class-C catch below 50% on replay means the keys do not capture the semantic axis. Delete the module; do not tune it in production.

---

#### Phase 4: One pre-spend admission owner and one refusal ledger (mostly subtraction; can run in parallel with Phase 3)

**Changes**
- **New function.** `maestro/plan_admission.py::admit_mint(fuel, live_plans, lineage) -> AdmissionVerdict`, called from `self_health.admitted_evolution_fuel`.
- **Checks, in order:**
  1. WIP primacy (`agent._wip_owns_slot`, unchanged);
  2. live count against `pending_plan_submit_block_threshold`, set to **2** in production (D3);
  3. one live plan per gap;
  4. the `max_plans_per_gap` budget;
  5. the Phase 3 pre-spend `lineage_hits`.
- **Red-gate exemption.** `fuel.bypasses_gates` is preserved for a live red `maestro:gate`.
- **One refusal ledger.** Every refusal, before or after the spend, writes exactly one `gate_activations.jsonl` row through `_record_obsolete_duplicate` or its new pre-spend twin. That removes the silent `return` arms and the four-way split across obsolete text, gate rows, events and logs.

**Deletions**
- `generation_gate.may_mint_plan`, including its dead theme arm (`candidate_is_self_measurement=False` is hard-coded).
- `agent._pre_mint_generation_verdict` and `self_health._live_backlog_saturated`.
- The door-side admission (338) and submit-block (165) arms in `submit_for_review`.
- The `pre_mint_generation_gate_enabled` and `generation_admission_enabled` flags, collapsed through `CUTOVER_FLAGS`. Collapsing the most re-minted flip in the corpus also removes the subject of about 72 plans.
- The `GENERATION_STANDDOWN_DIRECTIVE` self-model write. An admission refusal is a ledger row, not a directive.
- Proposal 120 moves to `retired` in Thomas's PR.

**Flag / rollout.** No new flag. It is a refactor with identical semantics, shown by replaying admission over the corpus.

**Tests.** `tests/test_plan_admission.py`, one test per branch (cap, per-gap, budget, lineage, red-gate exemption, WIP), plus a ledger-row assertion for each refusal.

**Success metric**
- 0 saturation-class obsoletes after a priced call (baseline 503).
- The live count never exceeds 2.
- At most 1.5 priced `propose_plan` calls per human-decided plan (baseline 908/225 ≈ 4.0).
- Net reduction of at least 400 production LOC.

---

#### Phase 5: Independent critic applying the human rubric (classes A, B and G), backtested before it gates

**Changes**
- **New modules.** `maestro/plan_critic.py::critique(draft, gap) -> CriticVerdict` and `maestro/prompts/plan_critic.py`.
- **Call shape**
  - A fresh `single_use_call` with the caller `plan_critic` registered in `CALL_POLICIES` and its own read-only `ToolSurface`.
  - It is never the planner's session and never sees the planner transcript.
  - The system task is the repaired `review-plan.md` rubric (needed, valid, improvement, plus the reject signals), loaded from one owner.
- **Tools.** The existing `tree` server plus new read-only tools in `maestro/evidence_tools.py`:

  | Tool | What it does |
  |---|---|
  | `search_plan_ledger` | From Phase 3 |
  | `list_live_plans` | Wraps `select_live_plans` |
  | `read_effective_config(key)` | The `maestro.toml` ⊕ `maestro.{env}.toml` overlay through `toml_config` |
  | `git_log_search(literal, path?)` | Fixed argv `git log --oneline -S<x> -n 20 -- <confined path>`; no shell; an AST test pins the argv builder against write verbs and `--exec`-style input |
  | `pr_settled(n)` | Reads `settled_verdicts.jsonl` first, then the `is_pr_settled` chokepoint |
  | `read_ledger_metric(name)` | An allowlist over shipped zero-SDK readers (`plan-validity`, `reality_inventory.build_reality_inventory`, `cost_tracking.cost_per_task`); never raw `data/`, never `journal.jsonl` or `self_model.json` |

  The budget is 24 calls, on a separate constant.
- **Output.** `KEEP | REQUEST_CHANGES | REJECT`, plus a V-criterion, plus **required citations** (`path::symbol`, `plan_id`, `commit`, or a ledger reading).
- **`verify_citations`.** Each citation must resolve: through `find_definition`, a plan-id lookup, `git cat-file -e`, or a re-run of the allowlisted reader. Any unresolved citation downgrades the verdict to KEEP, so the critic cannot refuse "on a vibe". Ties also go to KEEP.
- **Outcomes**
  - **REJECT:** `obsolete [invalid:V8:critic:<category>]`.
  - **REQUEST_CHANGES:** exactly one planner revision with the findings, then the validator, then a second critique. A second REQUEST_CHANGES goes to Thomas **with the findings attached** to the notice. That uses proposal 145's request-changes path, which merged 5 of 6.
  - **KEEP:** `notify_plan_for_review`.
- **Throttle.** Under `budget_throttle_active` the critic is skipped and the plan is **held unnotified**, never notified unchecked.
- **Untrusted input.** Gap text stays inside `taint.mark_untrusted`, and the critic has no approve path.

**Deletions** (at enforcement)
- **`plan_grounding.py`, entirely:** `confirm`, `GroundingProbe`, `plan_introduces_witness`, `planner_read_tag`, `_PLAN_GROUNDING_PROMPT` and the `grounding` schema writer.
  - The field stays on old rows, normalised on read.
  - Add `RETIRED_CONCEPTS` `_PLAN_GROUNDING_PROBE`.
  - Decision D6 covers keeping `DEFECT_PRESENT` as optional evidence.
- **The `obsolete` arm of `curate_pending_plans`.** The critic owns semantic refusal.

**Flag / rollout**
- `[loop] plan_critic_enabled`, moving off → shadow → enforce.
- In shadow the plan is still notified and `critic_verdict` is recorded on the row.
- Enforcement needs **both** gates in the success metric below, and is a human flip.

**Tests**
- Every verdict branch.
- An uncited or unresolvable REJECT downgraded to KEEP.
- A REQUEST_CHANGES loop bounded at one.
- The throttle hold.
- Tool-budget exhaustion ending in KEEP.
- `git_log_search` argv refusal.
- An AST guard that `plan_critic` never calls `update_plan_status` with an approving status.
- A structural guard that its surface contains read tools only.
- All modules stay under `SPLIT_BUDGET`.

**Success metric**
1. **Replay, held-out October**, using the materialised `mint_sha` tree and costing at most $0.50 per plan, about $40 in total:
   - validator plus lineage plus critic together catch at least 70% of tree-checkable rejections (A+B+D);
   - they pass at least 90% of merged plans (no more than 3 false refusals out of 35).
2. **Live shadow,** over at least 15 human decisions:
   - critic REJECT agrees with Thomas at least 75% of the time;
   - the human approval rate on critic-KEEP plans is at least 40%.
3. **Kill:**
   - a merged false-refusal rate above 20%, or a catch rate below 50%, deletes the critic;
   - after enforcement, an accept rate below 30% over 20 decisions also deletes it.

---

#### Phase 6: Delete the thicket and close the burn-in windows

**Changes**

After Phases 2–5 are enforced, `submit_for_review` is reduced to:
1. `plan_validity`
2. `plan_lineage`
3. `plan_critic`
4. save and notify

The admission decision lives in `admit_mint`. The target size is under 300 lines, down from 1,452.

**Deletions** (each PR quotes its replay row)

| Item | Evidence |
|---|---|
| Remaining sibling-exemption web and `self_initiated` / `exempt_saturation` interaction rules in `submit_for_review` | Shrinks with the arms it exempted |
| `Memory.sweep_clustered_pending_plans`, `sweep_restatement_pending_plans`, `sweep_expired_pending_plans` (`loop/task_generation.py` callers) | 0 identifiable hits; under a cap of 2 there is no backlog to sweep |
| `audit_checks._DOOR_REFUSAL_REASON_TABLE` regex reconstruction | One structured ledger since Phase 4 |
| `curate_pending_plans` cadence. In production set `curate_every = 0` and keep `plan_feedback_enabled = true`; the curator services `reviewer_feedback` only (D5) | 75% of refined plans were later rejected; $277 |
| Door pieces of proposals 114, 136 and 143 | 143 misses its own target of ≤25% tree-checkable (53–59% measured). Proposals move to `retired` / `superseded` in `docs/proposals/README.md`. The 143 `tree` server stays as the planner and critic tool surface. |
| CLAUDE.md "Restatement gate", "Pending-plan saturation guards" and "Plan grounding" paragraphs | Each becomes one line naming `plan_validity` / `plan_lineage` / `plan_critic` / `admit_mint` |
| `_ENTRY_HANDLER_BASELINE` / structural-guard pins for the deleted code | Shrunk to match |

**Flag / rollout.** No new flags. Each deletion PR collapses its flag through `CUTOVER_FLAGS`.

**Tests**
- Delete the test modules of the deleted arms.
- Add `tests/test_retired_concepts.py` entries.
- The frozen 40-row replay fixture passes, so the door is no worse on any class than before the deletion.
- Coverage stays at 100%.

**Success metric**
- Net removal of at least 3,000 production LOC across the plan-gating modules (baseline ≈5,160).
- Zero silent arms remain.
- The accept rate over the next 20 decisions is no worse than the Phase 5 live figure. A regression of more than 10 points reverts the offending deletion PR.

---

#### Phase 7: Online verdict loop

**Changes**
- **Disagreement corpus.** `plan-validity` records `critic_verdict` against the human verdict.
  - A plan the critic kept and Thomas rejected is appended to the replay corpus as a regression row.
  - A plan the critic rejected and Thomas reopened through `[gap-decision]` is appended as a false-refusal row.
  - The critic prompt is versioned, and a new version must beat the old one on replay before it ships.
- **Optional verdict capture (D7).** The dashboard and Telegram reject actions get checkboxes for "V-criterion" and "close this lineage". These remain plan-status writes, so the dashboard stays a thin layer, and they set `CLOSED` directly.
- **Accept-rate floor.** `[loop] accept_rate_floor_enabled`: if the rolling accept rate is below 25% over 20 decisions, `evolve` stands down mechanically and sends Thomas one message.

**Tests.** Disagreement-row append, critic version comparison, and the floor trigger and release.

**Success metric (next 20 human decisions after Phase 5 enforcement)**

| Metric | Baseline | Target | Kill / revert |
|---|---|---|---|
| Accept rate | 11.7% | ≥ 50% | < 25% |
| Premise accuracy (pinned oracle) | 32–47% | ≥ 80% | < 60% |
| Re-mint rate | 46% | ≤ 10% | > 25% |
| Mint + curate + critic $ per accepted plan | $29.5 | ≤ $10 | > $20 |
| Post-spend door refusals per priced mint | 70% | ≤ 15% | > 35% |
| Rejection essays per merge | 5.4 | ≤ 1 | — |

Point estimates are reported with Wilson 80% intervals. A phase does not graduate when its interval crosses the kill line.

### 5. Delete and consolidate summary

| Today (≈12 door arms plus 3 pre-mint checks plus probe and curator) | Lifetime yield | Replaced by |
|---|---|---|
| `generation_gate.may_mint_plan`, `_pre_mint_generation_verdict`, `_live_backlog_saturated`, door admission and submit-block | 503 post-spend saturation refusals | `plan_admission.admit_mint`, pre-spend |
| `plan_grounding.confirm`, `plan_introduces_witness`, `_PLAN_GROUNDING_PROMPT` | 20 refusals; 107/107 rejected probes passed | `plan_validity` (V4–V6) plus `plan_critic` |
| Rejection cooldown, exact-title, `find_duplicate_pending_plan` (Jaccard), theme-cluster, pending-cluster, `is_source_task_recited`, three sweeps | about 7 hits; 0/59 duplicates caught | `plan_lineage` |
| `_cli_grounding_verdict`, `_evidence_cli_grounding_verdict` | 0 | `plan_validity.check_targets` |
| `flag_graduation_grounding_verdict` regex | 9; bypassed | `plan_validity.check_shape` registry diff |
| `reality_inventory.clear_mint` door arm, `new_capability_names`, `problem_ref` fuel | 5 | Removed; the inventory becomes a critic read source |
| `unread_affected_paths` re-prompt | — | Validator fix turn |
| Curator cadence and obsolete arm | 33 free-text obsoletes, $277 | Critic, plus feedback-only curator |
| `learn_from_rejection` self-model and journal prose | 190 classified, no effect | Lineage index over the structured rows |
| Four refusal ledgers and the regex reconstruction | — | One `gate_activations.jsonl` row per refusal |
| Three `measure-*` read surfaces | — | `plan-validity` |

### 6. Risks

1. **Starvation.** With no operator fuel there are zero plans, which is "valid" only vacuously.
   - Mitigation: Phase 1 is first, the fuel re-rank, the optional `/gap`, and red-main detection.
   - Replay metrics carry Phases 2–5 until live decisions accrue, and `plan-validity` reports the decision count so starvation is visible.
2. **Replay leakage or infidelity.** Today's tree makes "already shipped" trivially true.
   - Mitigations: the `mint_sha` materialisation, the ledger cutoff, the leakage test, and the held-out month.
   - Class B (ledger-dependent) cannot be replayed faithfully and is graduated on live data only.
3. **Small n.** The held-out set is 77 decided rows and the live window is 20 decisions. Mitigations: Wilson intervals and pre-registered thresholds.
4. **Lineage over-blocks a legitimate retry.** Mitigations:
   - symbol-plus-config keys, not bare files;
   - the bound of at most 2 of 35 false refusals on merged plans;
   - release by `invited` / `reviewer_feedback` / `apply_gap_decision`.
5. **Critic false rejections, or correlated blind spots with the planner (same model family).** Mitigations:
   - a fresh context and an adversarial rubric;
   - citations verified mechanically, with unverifiable verdicts going to KEEP;
   - `obsolete` is reversible;
   - shadow mode first;
   - a written deletion criterion.
6. **Validator brittleness, for example a symbol defined in two files or a dynamic attribute.** Mitigations: the shadow window, the bound of at most 1 false refusal among merged plans per check, and the one fix turn before refusal.
7. **Invariant pressure.**
   - The identity-slab amendment (Phase 1) and the `/gap` trust-chain expansion are explicit decisions, each with its own PR and test.
   - New SDK calls are `single_use_call` only.
   - New modules stay under `SPLIT_BUDGET`.
   - No broad excepts: an unresolved key is recorded.
   - No retired concept returns: no `reflect`, no self-model prose loop.
8. **The guard mill repeats inside this plan.** Each enforcement PR must name the arms it retires, with replay evidence. A phase that adds without deleting what it subsumes is incomplete. Every kill criterion deletes code; none extends a window.
9. **Cost.** The critic adds about $0.40–0.50 per draft. Pre-spend admission and lineage remove most of the 70% dead-on-arrival spend. The tripwire is mint plus critic above $20 per accepted plan.

### 7. Open decisions for Thomas

| ID | Decision | Options and notes |
|---|---|---|
| D1 | Fuel sources | (a) GitHub labels only, after populating `operator_github_logins`; or (b) also a Telegram/dashboard `/gap`, which widens the trust chain onto the `chat_id` check. Also: should detector fuel (source-budget, `gap:capability`) remain admissible at all, or only red-main? |
| D2 | Identity slab | Drop the volatile slab (`open_questions`, `limitations_known`, `next_task_directive`) from planner and critic prompts. This amends the "Identity context in every call" invariant. The alternative keeps it and accepts the inward prior. |
| D3 | WIP cap | 2, as proposed, or the current 5. |
| D4 | Closed-lineage threshold | "2 human rejections, or 1 rejection plus 2 lineage obsoletes" as proposed, or stricter or looser. Should an obsolete-for-duplication alone ever close a lineage? |
| D5 | Curator | Retire it entirely, or keep it feedback-only. Proposed: feedback-only with `curate_every = 0`. |
| D6 | Grounding probe | Delete `plan_grounding` entirely in Phase 5, or keep `DEFECT_PRESENT` and `LINT_PRESENT` as optional evidence. They test text the planner did not write and approve at 24%. |
| D7 | Rejection UI | Add the V-criterion and "close lineage" checkboxes to the dashboard and Telegram rejection flow. |
| D8 | Mint shape | One call with a larger read budget (proposed), or ground-first's two-call investigate→plan with receipts. Decide only on a Phase 0 replay of both variants. |
| D9 | Proposals 114 / 120 / 136 / 143 | Retire their door pieces as soon as the replay shows they are subsumed (proposed), or wait for their `review_by` dates (some fall in 2027). |
| D10 | Pending plans | 9346a4c1fcbc is a premature `curate_skip_serviced` graduation that re-mints 34088f; reject or leave pending as the Phase 2 live fixture. 02595f9c588b also needs a decision. |
| D11 | Proposal number and placement | Author this as `docs/proposals/core/159-…`. 156–158 were deleted on 10-15 and should not be reused. |
| D12 | Accept-rate floor | Enable the mechanical stand-down below 25% over 20 decisions, or keep the loop advisory-only. |

**Files this plan touches or retires:**
- `/home/maestro/maestro.dev/maestro/evolution_fuel.py` (`fuel_class_of`, `GAP_CONTEXT_CAPS`, `render_gap_block`, `GapOpener`)
- `/home/maestro/maestro.dev/maestro/loop/self_health.py` (`admitted_evolution_fuel`, `evolve_with_fuel`, `_live_backlog_saturated`)
- `/home/maestro/maestro.dev/maestro/evolution.py` (`propose_plan`, `_plan_from_spec`, `UNPARSEABLE_PLAN_PLACEHOLDER`, `unread_affected_paths`, `curate_pending_plans`, `propose_plan_chain`, `learn_from_rejection`)
- `/home/maestro/maestro.dev/maestro/evolution_submission.py` (`submit_for_review`, `_REJECTION_COOLDOWN_DAYS`, `_cli_grounding_verdict`, `_evidence_cli_grounding_verdict`, `_record_obsolete_duplicate`)
- `/home/maestro/maestro.dev/maestro/plan_grounding.py`
- `/home/maestro/maestro.dev/maestro/generation_gate.py`
- `/home/maestro/maestro.dev/maestro/tree_retrieval.py` (`TreeView`, `find_definition`, `search_rejections`, `MAX_TREE_TOOL_CALLS`)
- `/home/maestro/maestro.dev/maestro/memory.py` (`refine_plan`, `mark_plan_obsolete`, `find_*`, `sweep_*`, `is_source_task_recited`)
- `/home/maestro/maestro.dev/maestro/planner.py` (`check_plan_scope`)
- `/home/maestro/maestro.dev/maestro/loop/implementation.py` (`_replan_for_scope`, `_slice_scope_rejected_plan`)
- `/home/maestro/maestro.dev/maestro/flag_lifecycle.py`
- `/home/maestro/maestro.dev/maestro/audit_checks.py` (`is_tree_checkable_rejection`, `_DOOR_REFUSAL_REASON_TABLE`)
- `/home/maestro/maestro.dev/maestro/call_policy.py` (`single_use_call`)
- `/home/maestro/maestro.dev/.claude/commands/review-plan.md`
- `/home/maestro/maestro/maestro.production.toml`