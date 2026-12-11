# Plan: closing the verdict loop so Maestro produces valid evolution plans

## 0. Thesis

Maestro has produced 895 plans and has 190 rejection essays from Thomas, totalling about 318k characters. Almost none of that judgment feeds back into Maestro in a form it can act on:

- The planner sees `GAP_CONTEXT_CAPS["citing_reasons"]`/recent rejections at 5 entries × 300 characters. The median human reason is about 1,750 characters.
- Duplicate detection is content-word Jaccard (`memory.is_plan_restatement`). The best match any of the 59 human-labelled duplicates scored against an earlier plan was 0.35, below the 0.5 threshold.
- `EvolutionEngine.learn_from_rejection` turns each verdict into self-model prose. That prose then feeds the next mint about the rejection.
- None of the roughly 12 door arms has been tested against the human labels. One-probe grounding (`plan_grounding.confirm`) passed 107 of 107 plans that were later rejected.

So the overhaul does not add a 13th guard. It turns the human verdict ledger into three things:

1. **a labelled eval set** that every validity mechanism must pass before rollout;
2. **a structured, mechanism-keyed verdict memory** that constrains the planner before the priced call;
3. **one measured objective**: the accept rate of human-decided plans, plus premise accuracy.

Every lexical door arm that the eval shows to be subsumed is then deleted.

Baselines from production, used as the falsification line for every phase:

| Metric | Baseline (since 2026-09-01) |
|---|---|
| Accept rate (merged ÷ human-decided) | 18 / 154 = **11.7%** |
| Tree-checkable rejection share (`audit_checks.is_tree_checkable_rejection`) | 92 / 135 = **68%** |
| Rejections citing a prior lineage (multi-label) | 87 / 190 = **46%** |
| Mint + curate spend per merged plan | **$29.5** |
| Dead-on-arrival mints (obsoleted < 60 s after the priced call) | 629 / 895 = **70%** |

## 1. Definition of a valid plan, and how each criterion is enforced

A plan is **valid** iff it satisfies V1–V9. Each criterion has one enforcement owner. "Pre-spend" means before `EvolutionEngine.propose_plan`. "Draft" means after the draft and before `notify_plan_for_review`.

| # | Criterion | Enforcement (mechanical first, judgment second) | Where |
|---|---|---|---|
| V1 | **Fuelled by an external gap.** It cites a trusted `gap:*` issue: operator-labelled, or written by a CI-red detector. | Existing `evolution_fuel.select_evolution_fuel`. No fuel means no spend (proposal 155). | pre-spend |
| V2 | **Not a re-mint of a closed lineage.** Its mechanism keys do not match a lineage the human rejected at least twice, or once without an invitation. If they match a once-rejected lineage, it answers every prior ground. | New `verdict_memory.match_lineage` runs over the fuel's resolved keys (pre-spend) and again over the draft's keys (draft). `answers_prior` coverage is checked mechanically: one answer per stored ground id. | pre-spend + draft |
| V3 | **Edit sites resolve.** Every `files_affected` path exists, or is declared `create`. Every symbol named in `proposed_changes`, `rationale` or `acceptance_criteria` resolves. The defining file of every edited symbol is listed in `files_affected`. | New `plan_claims.resolve_claims` over a `tree_retrieval.TreeView` symbol index (the `find_definition` machinery). Zero SDK. | draft |
| V4 | **Premise true against today's facts.** Cited PR numbers are re-read through `is_pr_settled`. Cited flag values are read from the **effective** config (`maestro.toml` overlaid with `maestro.{env}.toml`), never from `Config` defaults. Cited CLI commands come from `_shipped_cli_surface`. Cited sensor tags come from the reality inventory. | `plan_claims.resolve_claims` (extends `reality_inventory.clear_mint` inputs), plus the critic for claims that need prose. | draft |
| V5 | **Not already shipped.** The plan names the existing owner symbol of its concern, or says `owner: none`, and the critic confirms the claim with a cited read. | `_OBJECTIVE_DISCIPLINE` already asks for this. It becomes a required schema field, `existing_owner`, checked by `resolve_claims` (it must resolve) and by the critic (does the owner already do it?). | draft |
| V6 | **Small and non-escalating.** At most 3 non-test source files. No new `_enabled` flag and no flip of an `EXPERIMENTAL_FLAGS` or `CUTOVER_FLAGS` entry unless the gap issue asks for it. | Deterministic counts over `files_affected` and a diff of declared flags against `flag_lifecycle.EXPERIMENTAL_FLAGS`. `check_plan_scope` moves here, from after approval to before notification. | draft |
| V7 | **Verifiable acceptance criteria.** 1–10 criteria, each naming a test, a symbol or a measurable ledger reading. No placeholder body. | `types.validate_acceptance_criteria_count` plus a rule that each criterion contains a resolvable symbol, path or ledger name (V3's resolver). A body that is `"placeholder"` or empty is refused. | draft |
| V8 | **Mechanism sound, invariants respected.** It does not reuse a verdict or enum against its docstring, revert a deliberate fix, or break a CLAUDE.md invariant. | Adversarial critic (§Phase 3), with `git log -S` and blame reads. Its citations are mechanically checked. | draft |
| V9 | **Honest abstention allowed.** If no valid plan exists for the gap, the output is `{"decision":"decline","reason":…}`, not a plan-shaped decline. | Schema change in `propose_plan`. A decline routes to the existing `[gap-decision #N]` ask (`format_gap_decision_ask`). | draft |

Every refusal lands as `obsolete` via `Memory.mark_plan_obsolete`, tagged `[invalid:V<n>:<detail>]`, in **one** gate ledger (`gate_activations.jsonl`). The critic never approves. Only Thomas approves, which keeps the human-in-the-loop invariant intact.

## 2. Phases

Each phase ships behind a flag, through `EXPERIMENTAL_FLAGS` with a `review_by` date, a production canary via `PROD_ONLY_CANARIES`, and a written kill criterion. Phases 0 and 1 change no runtime behaviour.

### Phase 0: labelled corpus and offline replay harness (zero runtime risk)

**Goal.** No validity change may ship until it has been replayed against the 895-plan corpus, with human verdicts as labels.

**Changes**

- **`maestro/plan_corpus.py` (new).** `build_labelled_corpus(memory_dir) -> list[LabelledPlan]` joins `evolution_plans.jsonl` (last row per `plan_id`) with `rejection_history.jsonl`.
  - Labels: `ACCEPT` = merged, or approved-then-failed for an implementation reason. `REJECT` = carries the human `rejection_category` plus a taxonomy class (A already shipped, B false premise, C re-mint, D wrong module, E live duplicate, F cutover, G unsafe). `UNLABELLED` = saturation obsoletes, which are excluded.
  - Taxonomy classes are assigned once by the existing `audit_checks.is_tree_checkable_rejection` / `measure_rejection_classes` regex families, extended with the C/D/F patterns from the dossier.
  - Each row records `mint_sha = git rev-list -1 --before=<created_at> main`.
- **Temporal fidelity, the core of the harness.** `TreeView.at_commit(sha)` builds the in-memory tree from `git ls-tree` / `git show`, which is read-only. `tree_retrieval` already guarantees "the leaf reads no filesystem; the caller materialises", so the existing tools run unchanged against the historical tree. Verdict memory and rejections are cut off at `created_at`. Without these two cutoffs the eval leaks the answer.
- **`maestro/plan_replay.py` (new).** `replay(validator, corpus, split) -> ReplayReport`.
  - Per class: catch rate. On `ACCEPT` rows: false-refusal rate. Also cost.
  - Splits are by time. Train covers 08-16 to 09-30; the held-out test covers 10-01 to 10-10 (67 rejected, 10 merged). That prevents tuning on the test month.
  - A validator is any `Callable[[LabelledPlan, ReplayContext], Verdict]`. Deterministic validators replay at zero SDK cost. Priced validators (the critic) run through `single_use_call` under a hard call budget, mirroring `workspace-counterfactual`'s clamp.
- **CLI.** `maestro plan-eval [--validator NAME] [--split test] [--budget-usd N] [--json]`, read-only except for metered SDK rows.
- **Baseline replay of today's door.** Replay `submit_for_review`'s current arms over the corpus and publish the number per arm. Expected result, from the dossier: about 41 content refusals across all arms, 0 of 59 duplicates caught by Jaccard, 20 of 107 caught by the probe.

**Deleted.** Nothing yet. This phase produces the evidence for the Phase 4 deletions.

**Flags.** None; this is offline tooling.

**Tests.**
- `mem_fs` corpus fixtures: label join, the saturation-excluded branch, and an unparseable `created_at` row.
- `TreeView.at_commit` with a mocked `subprocess` git (missing path, renamed file).
- A leakage guard test: a rejection dated after `created_at` must not be visible to the validator.
- Split boundaries, and budget clamp exhaustion.

**Success metric (falsifiable).** The harness reproduces the production door's recorded outcome on at least 95% of the 41 content-refused plus 190 rejected rows when it replays the door at each row's `mint_sha`. If it cannot reproduce history, its counterfactuals are not trusted and Phase 2 does not start.

### Phase 1: one validity objective, measured continuously

**Goal.** Replace six scattered read surfaces with one objective that the loop and the proposal process both answer to.

**Changes**

- **`maestro/plan_validity.py` (new).** It computes:
  - **Accept rate**: merged plus approved over human-decided, rolling over the last 20 decisions and by month.
  - **Premise accuracy**: 1 − (tree-checkable rejections ÷ human-decided).
  - **Re-mint rate**: rejections whose reason cites a prior plan id or lineage.
  - **Draft-refusal rate by criterion**: V-tags.
  - **Spend per accepted plan**: from `cost_samples.jsonl` via the existing `usage.jsonl` window attribution.
  - **Reviewer load**: reason characters per decision, as a proxy for human minutes.
- **CLI.** `maestro plan-validity [--json]`.
- **Health summary.** `health_check.summarize_health` gets one line: accept rate and premise accuracy. This is the only objective signal shown to the model. It replaces sensor tags such as FORCED-QUIET-RATIO, which sat pinned at 1.0 as constant inward pressure.

**Deleted.**
- The `measure-dead-on-arrival-mints`, `measure-planning-grounding` and `measure-rejection-classes` subcommands and their `audit_checks` measure functions. They are folded into `plan_validity`, and their tests are migrated.
- The retired value-claim rows in `audit_checks._DOOR_REFUSAL_REASON_TABLE`.

**Flags.** None. The `contemplate()` injection reuses the existing health-summary gate.

**Tests.** Each metric over `mem_fs` ledgers: empty ledger, all-obsolete, a merged plan with no rejection row, and cost rows outside every window.

**Metric.** The CLI output for 2026-09-01 to 2026-10-10 must equal the dossier's hand-computed baselines (11.7% accept, 68% tree-checkable). That pins the oracle before it is used as an objective.

### Phase 2: semantic verdict memory (mechanism-keyed, not lexical)

**Goal.** A rejected idea cannot come back reworded or eight days later. A re-proposal must answer every prior ground. The planner sees the relevant verdicts in full, not 300-character stubs of the latest five.

**Changes**

- **`maestro/verdict_memory.py` (new; append-only `verdict_memory.jsonl`, JSONL appends under `file_lock`).** One `VerdictRecord` per human decision and per content refusal. Saturation refusals are excluded.
  - **`mechanism_keys`.** Extracted **deterministically**:
    - flag names, matched against `Config` fields and the effective TOML keys;
    - seam symbols, resolved through the Phase 3 symbol index;
    - edit-site files;
    - CLI tokens, via `_shipped_cli_surface` grammar;
    - sensor tags.

    This is the "semantic" axis. Two paraphrased plans that both flip `pre_mint_generation_gate_enabled`, or both edit `submit_for_review`'s cooldown loop, share keys whatever their wording. The dossier's lineages (`pre_mint_generation_gate_enabled` at 72 mints, CI-pending hold at 97, the `submit_for_review` door at 87) are all key-identical.
  - **`grounds`.** The numbered grounds from the human reason, extracted once per verdict by a priced extraction call. That call replaces `learn_from_rejection`'s self-model update in `loop/rejection_sessions.py`, and both go through the same session-attached seam. Each ground gets a stable id and a `checkable_by` hint: `tree`, `ledger`, `config`, `git` or `judgment`.
  - **`invited`.** Set when the reason contains an explicit re-proposal invitation (bba40b leading to f3c5c7), or when the human used request-changes.
- **Backfill.** A one-time `maestro verdict-memory backfill --budget-usd` covers the 190 historical rejections (about $0.19 each at today's classifier cost, so about $36), plus the 41 content refusals. These records form the Phase 0 eval set's lineage index.
- **`match_lineage(keys, as_of) -> LineageMatch`** returns `CLOSED` (at least 2 human rejections on a shared primary key, or 1 rejection plus at least 2 content refusals, with no `invited`), `OPEN_WITH_GROUNDS` (prior grounds the plan must answer), or `CLEAR`.
  - **Pre-spend.** `self_health.evolve_with_fuel` resolves the fuel issue's keys. If the lineage is `CLOSED`, it skips `propose_plan` and asks once via `[gap-decision #N]`: "this lineage was rejected N times: build/buy/drop?" The human can reopen it. The system never self-reopens.
  - **Draft.** `submit_for_review` re-matches on the draft's resolved keys. For `OPEN_WITH_GROUNDS`, the schema's `answers_prior: [{ground_id, answer}]` must cover every ground id. The critic (Phase 3) judges whether the answers are real.
- **Planner input.** `render_gap_block` replaces the global `recent_rejections` tail with the top 3 key-matched verdicts **in full**, up to 2,000 characters each, inside the existing context-cap discipline (a new `GapCap(3, 2000)`). Verdicts on live-plan edit sites are included too (class E).
- **Cut the closed loop.**
  - `problem_ref` values `rejection:*` / `audit:*` / `sensor:*` stop being admissible fuel declarations.
  - `learn_from_rejection` no longer writes to `capabilities_known` or `limitations_known`, or to the journal as inner thought.

**Deleted (at enforcement, after the replay passes).**
- The M1 rejection cooldown (`_REJECTION_COOLDOWN_DAYS`) and its `is_plan_restatement`-over-rejections loop.
- `memory.find_theme_cluster_pending_plans` and `find_pending_plan_cluster`: zero lifetime hits, subsumed by key overlap against live plans.
- `is_source_task_recited`: a source branch becomes one more mechanism key.
- The `search_rejections` tool's lexical `RejectionEntry` path is replaced by a `search_verdicts` tool over keys plus grounds, which also includes obsolete and failed rows.

**Flags.** `[evolution] verdict_memory_enabled`, rolled out in three steps:
1. `shadow`: compute and log `LineageMatch`; inject full verdicts; refuse nothing.
2. `enforce`.
3. Collapse via `CUTOVER_FLAGS`.

**Tests.**
- Key extraction over paraphrase pairs taken from the corpus (the "graduate" vs "evidence-gated" `pre_mint` rewording).
- The `invited` branch, the unresolved-symbol branch (the key is dropped and a warning is raised to the gate ledger, not silenced), the CLOSED pre-spend path (no SDK call, asserted via SDKMock), and partial `answers_prior` coverage.
- An AST guard that `verdict_memory` is the sole writer of `verdict_memory.jsonl`.

**Metric (replay, held-out October split).**
- `match_lineage` flags at least 70% of class C (re-mint) rejections and at least 60% of class E.
- It falsely flags at most 1 of the 10 October merged plans, and no `invited` merges.
- **Kill criterion:** below 50% class-C catch on replay means key extraction is not capturing the semantic axis. In that case, delete the module and do not tune it in production.
- **Online, after enforcement:** the re-mint rate among the next 20 human-decided plans is at most 10% (baseline 46%).

### Phase 3: deterministic claim resolution, plus a calibrated adversarial critic

**Goal.** Check the plan's **actual** claims against facts the planner did not choose, before Thomas spends review time, and prove it on replay first.

**Changes**

- **`maestro/plan_claims.py` (new, zero SDK).** `resolve_claims(plan, tree, effective_config, settled) -> ClaimReport` enforces V3, V4 (the mechanical part), V5 (the owner resolves), V6 and V7.
  - Symbol mentions are extracted from backticked or `name()` tokens and from `files_affected`.
  - Its owner-file rule ("the defining file of an edited function is in `files_affected`") targets class D directly. Class D accounts for 42 tagged rejections, including three for "`submit_for_review` lives in evolution_submission".
  - `planner.check_plan_scope` moves here, ahead of notification.
- **Critic.** `maestro/plan_critic.py` (new); `EvolutionEngine.critique_plan` runs as a fresh `single_use_call` and is never the planner's session.
  - **System task:** the `review-plan.md` rubric, fixed first for drift. It drops "stage model", `p.stage` and the `reflect()` references.
  - **Tools:** the existing `tree` server, plus read-only additions:
    - `git_log_symbol` (`git log -S`, capped);
    - `search_verdicts`;
    - `list_live_plans` (wraps `select_live_plans`);
    - `read_effective_config`;
    - `read_ledger_metric`, which reuses shipped `measure_*` / `reality_inventory` readers, never raw `data/`.
  - **Budget:** 25 calls. The tools are dropped under `budget_throttle_active`, and the critic is then skipped. It is not bypassed: the plan waits.
  - **Output:** `KEEP | REQUEST_CHANGES | REJECT`, plus a V-criterion, plus **required citations** (`path::symbol`, `plan_id`, a ledger reading, or `ground_id`).
  - **`verify_citations`** mechanically checks that each `path::symbol` resolves, each `plan_id` exists, and each `ground_id` exists. A verdict with an unverifiable citation is downgraded to KEEP, so the human decides and the plan is not killed on a hallucination.
  - **REJECT** leads to `mark_plan_obsolete("[invalid:critic:V<n>] …")`.
  - **REQUEST_CHANGES** leads to one planner revision with the critic's grounds attached, then a re-critique. This is the machine analogue of proposal 145's request-changes path, the corpus's best lever (5 of 6 merged).
- **Rewrite paths re-enter the door.** `Memory.refine_plan` (curate), `_replan_for_scope` and chain slices (`submit_proposal_chain` promotion) all run `resolve_claims` plus the critic before a rewritten body returns to `pending_review`. This closes the post-door ungrounded rewrite hole.
- **Planner side.**
  - Make `existing_owner`, `answers_prior` and `decision: plan|decline` schema fields (V5, V2, V9).
  - Raise `MAX_TREE_TOOL_CALLS` for `propose_plan` only if the Phase 0 replay of planner variants shows a gain. Do not assume one: the dossier shows reads alone did not move outcomes.

**Deleted (only after the critic graduates, per the replay table).**
- `plan_grounding.confirm`'s `BEHAVIOR_ABSENT` and `SYMBOL_ABSENT` kinds. Those self-authored probes approved 32 of 65 later-"already shipped" rejections. `DEFECT_PRESENT` and `LINT_PRESENT` stay as optional evidence, because they test text the planner did not write.
- `_cli_grounding_verdict` and `_evidence_cli_grounding_verdict` (0 lifetime hits; subsumed by `resolve_claims`).
- The `flag_graduation_grounding_verdict` regex, replaced by V6's deterministic flag diff.
- `find_duplicate_pending_plan`'s Jaccard primary, replaced by key overlap against live plans.
- `curate_pending_plans`' obsolete arm. The critic owns semantic refusal, and the curator keeps only feedback servicing.
- The `plan_introduces_witness` patch.

Every deletion also updates the CLAUDE.md "Restatement gate" invariant line, which shrinks to one sentence naming `verdict_memory` and `plan_claims` as owners.

**Flags.** `[evolution] claim_resolution_enabled` and `[evolution] plan_critic_enabled`, each `off → shadow → enforce`.

- **Shadow** runs the full critic but still notifies Thomas. It records the critic's verdict on the plan row as `critic_verdict`, which gives a live agreement measurement against the human label.
- **Enforcement for the critic** requires **both** gates below.

**Tests.**
- `resolve_claims` on each V-criterion's pass, fail and edge branches: a declared-create path, a symbol defined in two files, overlay-overrides-default config, and an unknown PR number.
- `verify_citations` downgrade.
- REQUEST_CHANGES loop bound: exactly one revision.
- Throttle skip.
- SDKMock for the critic.
- Structural guard: the critic's tool surface contains only read tools (`tool_surface` declared surface), and the critic call is session-attached via `single_use_call`.
- Every new module stays under `SPLIT_BUDGET`.

**Metrics (graduation gates).**
1. **Replay, October held-out.**
   - `resolve_claims` alone catches at least 60% of class D and at least 40% of class B.
   - `resolve_claims` plus the critic catches at least 70% of the tree-checkable rejections (A+B+D).
   - Across all 35 merged plans, at least 90% are passed (≤3 false refusals).
   - Critic spend is at most $0.40 per plan.
2. **Shadow, live.**
   - Over at least 15 human decisions, the critic's REJECT agrees with the human at least 75% of the time.
   - Critic KEEP precision is at least 40%, against the 11.7% baseline.
3. **Kill criterion.** If the replay shows a merged-plan false-refusal rate above 20%, or a catch rate below 50%, the critic is deleted and not tuned. A critic that kills valid plans is worse than no critic, because Thomas is the cheaper oracle on the rare valid plan.

### Phase 4: staged retirement and closing the windows

**Goal.** Shrink the door to its owners and resolve the burn-in debt.

**Changes.** After Phases 2 and 3 reach `enforce`, `submit_for_review` becomes:
1. `match_lineage`;
2. `resolve_claims`;
3. `critique_plan`;
4. the live-backlog cap;
5. save and notify.

That replaces about 12 arms across roughly 840 lines.

**Deleted, each with its replay evidence quoted in the deleting PR.**
- The arms listed in Phases 2 and 3.
- The dead theme arm of `generation_gate.may_mint_plan` (`candidate_is_self_measurement=False` is hard-coded).
- The duplicate cap check, either `self_health._live_backlog_saturated` or the door submit-block. One owner stays.
- The `reality_inventory.clear_mint` `problem_ref` arm. Gap plans pin `problem_ref=None`, so it is inert.
- Proposals 114, 136 and 143 graduate or decommission using `plan-validity` numbers, not calendar `review_by` dates. Proposal 143 already misses its own ≤25% tree-checkable target (53–59% measured), so its door pieces are deleted and the read tools are kept for the planner and critic.

**Tests.** Existing door tests are migrated and their LOC deleted. The target is a net reduction of at least 3,000 production LOC across the plan-gating modules and roughly 50% of the about 17.5k test LOC. That figure is an estimate.

**Metric.** After deletion, a Phase 0 replay of the full door is no worse than the pre-deletion replay on any class. That replay runs as a test fixture over a frozen 40-row corpus sample, so CI catches a regression.

### Phase 5: the online loop, where human verdicts drive the next iteration

**Goal.** Each human decision improves the system within one cycle, and each mechanism change is justified by the objective.

**Changes**

- **Verdict capture.** Dashboard and Telegram rejection keeps its free text but adds optional checkboxes for the V-criterion and "close this lineage". These are still plan-status writes, so the dashboard stays a thin layer. They write `ground` rows with `checkable_by=human`, removing the extraction call for that case.
- **Disagreement queue.** For each decision, `plan_validity` records `critic_verdict` against `human_verdict`.
  - A plan the critic KEPT that the human REJECTED is appended to the replay corpus as a regression row.
  - A plan the critic REJECTED that the human reopened via `[gap-decision]` is appended as a false-refusal row.
  - The eval set therefore grows with every disagreement.
- **Objective in the loop.** If the rolling accept rate stays below 25% over 20 decisions, evolve stands down mechanically, using the existing `GENERATION_STANDDOWN_DIRECTIVE` path, and asks Thomas through one message. The objective is enforced by the loop; the model is not exhorted to meet it.
- **Fuel ranking.**
  - `fuel_class_of` puts operator-labelled `gap:maestro` first, ahead of `gap:capability` and toolchain. A human-raised gap is the strongest predictor of a true premise.
  - Detector fuel stays at the lowest rank.
  - Populating `operator_github_logins` in production is a human ops step, and this plan names it as a prerequisite. Without fuel, the online metrics accrue nothing, and only the replay metrics apply.

**Flags.** `[evolution] accept_rate_floor_enabled`, `off → enforce`.

**Metrics (production, next 20 human-decided plans after Phase 3 enforcement)**

| Metric | Baseline | Target | Kill below |
|---|---|---|---|
| Accept rate | 11.7% | ≥ 50% | < 25% (revert to shadow) |
| Premise accuracy | 32% | ≥ 80% | < 60% |
| Re-mint rate | 46% | ≤ 10% | > 25% |
| Mint + critique $ per accepted plan | $29.5 | ≤ $10 | > $20 |
| Dead-on-arrival mints (post-spend door refusal) | 70% | ≤ 15% | > 35% |

## 3. Sequencing and dependencies

- **Phase 0 → 1** can run in parallel.
- **Phase 2** depends on Phase 0, for replay, and on Phase 3's symbol index, which is shared code. So build `plan_claims`' symbol index first, as Phase 3a, then build Phase 2.
- **Phase 4** requires Phases 2 and 3 in `enforce`.
- **Phase 5** requires live fuel.

Each step is one small PR, sized to meet the project's "one thing well" rule. Nothing self-modifies: every phase lands through Thomas's PR review, and all flag transitions are human-gated, as `flag_lifecycle` intends.

## 4. Risks and mitigations

1. **Temporal leakage in replay.** Validating against today's tree or later verdicts would overstate the catch rate. Mitigations:
   - `TreeView.at_commit(mint_sha)` serves the tree as of the plan's mint commit.
   - Memory is cut off at `created_at`.
   - An explicit leakage test.
   - The held-out month is never used for tuning.
2. **Overfitting to one reviewer's 190 essays.**
   - Validity is defined by the written rubric (V1–V9) and enforced mechanically where possible.
   - The critic is judged on held-out data and on live agreement, not on fitting the training reasons.
   - The thresholds are pre-registered in this plan.
3. **Small n.** The test split has 77 decided rows; the online targets use 20 decisions. Report Wilson intervals in `plan-validity`, and do not graduate on a point estimate whose 80% interval crosses the kill line.
4. **The critic is the same model family as the planner.** Correlated blind spots are possible. Mitigations:
   - fresh context;
   - an adversarial rubric;
   - mandatory citations verified mechanically;
   - an unverifiable verdict falls to the human, never to an automatic kill.
5. **Starvation.** Correct gates plus no fuel means zero plans, which is "valid" only vacuously. This is mitigated by the Phase 5 fuel ranking and the ops prerequisite. `plan-validity` reports a decision count, so a period with no decisions is visible.
6. **Key-extraction brittleness.** A renamed symbol could break lineage. Mitigations:
   - Keys are resolved at both mint and match time.
   - `git log --follow` / `-S` aliases a renamed key.
   - The extraction call's grounds carry the semantic content, so a lost key still leaves `answers_prior` coverage judged by the critic.
7. **Invariant pressure.**
   - All new calls are session-attached (`single_use_call`).
   - New modules stay under `SPLIT_BUDGET`.
   - Broad excepts are forbidden: an unresolvable key is recorded, not swallowed.
   - No retired concept returns: no `reflect` call, and no self-model prose loop.
   - 100% coverage holds, including the shadow, throttle and downgrade branches.
8. **The guard-mill repeats itself.** Phase 4 is mandatory, not optional. Every enforcement PR in Phases 2 and 3 must name the arms it retires and their replay evidence. A phase that adds a mechanism without deleting what the replay shows it subsumes is not complete.