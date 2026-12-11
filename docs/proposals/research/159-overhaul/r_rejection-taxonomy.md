# Why humans rejected Maestro's evolution plans: a taxonomy

## Scope and method

- **What I read.** All 190 `status=rejected` rows in `/home/maestro/maestro/data/evolution_plans.jsonl`. All 190 rows in `/home/maestro/maestro/data/rejection_history.jsonl`; every one maps to a rejected plan, and the dates run from 2026-08-18 to 2026-10-10. I checked these against `rejections.txt`, which holds 136 entries from September onward, the same text. I also read all 35 `merged` rows.
- **No rejections after 2026-10-10.** The last review is dated 2026-10-10T10:36 and the last plan was created 2026-10-10T12:35.
- **How I classified.** Regex over each rejection reason, in two passes:
  - a **primary** class taken from the reviewer's opening verdict sentence (about the first 260 characters), using a fixed priority order;
  - **multi-label** tags over the full text, because almost every rejection gives 2 to 5 grounds (the median is 3).
- **Caveat.** The counts come from keyword rules, not hand-labels. I spot-checked them against the reasons, and they are good to roughly ±10%.
- **The human's own labels**, from `rejection_category` in `rejection_history.jsonl`: duplicate 93, wrong_approach 53, not_needed 40, quality_issue 3, other 1.

## 1. The taxonomy

### Primary class (one per rejection, n=190) and monthly trend (by review month)

| # | Class | Total | Aug | Sep | Oct* |
|---|---|---|---|---|---|
| A | **Already shipped** in the tree (behaviour or symbol already exists) | **67** (35%) | 16 | 32 | 19 |
| C | **Re-mint of a previously rejected or obsoleted idea** | **37** (19%) | 9 | 11 | 17 |
| B | **False or stale premise**, refuted by live ledgers, git, the host or the production config | **36** (19%) | 7 | 8 | 21 |
| E | **Duplicate of a live sibling plan, an approved plan, or an in-flight proposal** | 17 (9%) | 11 | 3 | 3 |
| G | **Unsafe or invalid mechanism** (regression, safety hazard, breaks an invariant, cannot reach its target) | 13 (7%) | 5 | 4 | 4 |
| D | **Wrong module, or cites a symbol or file that does not exist** | 12 (6%) | 1 | 7 | 4 |
| F | **Front-runs a human-owned cutover or flag graduation** | 6 (3%) | 1 | 3 | 2 |
| – | Other (over-complex, 149b77; approved but the PR was closed, 823d62) | 2 | 1 | 0 | 1 |

*October covers only the 1st to the 10th, so its 71 rejections in 10 days are the highest rate of the three months.*

### Multi-label prevalence (any ground cited)

- Already shipped: **90**.
- False or stale premise: **94**, and rising: 21 in Aug, 42 in Sep, 47 in Oct.
- Re-mint of a rejected or obsoleted lineage: **87**.
- Wrong module or nonexistent symbol: **42**.
- **At least one of these four: 171 of 190 (90%).** In other words, 90% of rejections cite a fact that was checkable against the tree, the ledgers or the configuration when the plan was minted.
- Grounds that need judgment:
  - unsafe, regression or broken invariant: 64;
  - against a settled design or an accepted proposal direction (mostly proposal 143's "strengthen the producer, not the door"): 37;
  - inward churn or self-referential proposal-mill output: 33;
  - no runtime effect, e.g. editing a `Config` default that is only used by tests: 24;
  - front-runs a cutover or graduation: 15;
  - over-complex: 9;
  - acceptance criteria that cannot be met: 4.

### Class detail: exemplar quotes and what would have prevented each

**A. Already shipped (67 primary, 90 tagged).**
- 46de06 (Aug 19): "already implemented on main. The --json flag already exists on the deed-ledger subparser (cli.py: p_deed_ledger.add_argument('--json', ...))".
- 408d4f (Sep 1): "The plan's premise, 'No pre-spend saturation guard exists in evolve() before propose_plan,' is false. evolve() … already runs the 'Pre-mint generation gate (proposal 120, Phase B)'". The same claim was re-minted again as 43082c, 912815 and 713d12.
- bde0b3 (Oct 2): "the plan's BEHAVIOR_ABSENT grounding only 'confirmed' absence because it searched for its own invented literal 'wip-land'."
- **What would have prevented it:** a tree-wide search for the behaviour in the vocabulary the reviewer uses, not the planner's invented name. That means CLAUDE.md invariant lines, `docs/self-evolution.md`, `find_definition` for the owning seam, and `git log -S`. The planner should also be required to name the existing symbol that already owns the concern. The absence probe in `maestro/plan_grounding.py::confirm` (`BEHAVIOR_ABSENT` / `SYMBOL_ABSENT`) cannot catch this class, because the planner picks the locator or witness itself, and an invented name is always absent. Of the 65 rejected plans with `BEHAVIOR_ABSENT` grounding, **32 (49%)** were still rejected as already shipped.

**C. Re-mint of a rejected idea (37 primary, 87 tagged). This is the class growing fastest in absolute terms: 9, then 11, then 17.**
- d5b0a9 (Oct 5): "this is the ~46th self-minted plan on pre_mint_generation_gate_enabled (37 obsolete, 5 rejected, 3 failed) … Rewording it as 'graduate' or 'evidence-gated' does not change the class."
- 149920 (Oct 7): "put live pending-plan context into the propose_plan prompt … was rejected twice: ed0f76e8144f … and 0116e37011b1 … Using files_affected instead of titles doesn't change the class."
- 6ce6a1 (Sep 3): "this exact change was already implemented and failed the quality gate three times."
- **Lineage sizes across the whole plan file:**

  | Lineage | Rejected | Obsolete | Other |
  |---|---|---|---|
  | `pre_mint_generation_gate_enabled` flip | 7 | 62 | 3 failed |
  | CI-pending hold | 28 | 69 | – |
  | stand-down | 47 | 79 | – |
  | `submit_for_review` door gates | 24 | 63 | – |
  | salvage / `DISENGAGE_PERMITTED` | 18 | – | – |

- **What would have prevented it:** a search of `rejection_history.jsonl` and failed plans keyed on the **mechanism** (the flag name, gate name or seam symbol), not on title or rationale Jaccard. The reviewer's backtest for 026496 shows that `is_plan_restatement` over obsolete plans "matched nothing". A re-proposal should also have to address each enumerated ground of the prior rejection.
- **Live evidence that this is not fixed.** Both plans pending right now include "Promote curate_skip_serviced default to on…". That is the class rejected on Oct 10 as 34088f, and it was minted after `grounded_planning_rejection_tool_enabled = true` (`tree_retrieval.search_rejections`) went live in production.

**B. False or stale premise (36 primary, 94 tagged). This is the class growing fastest in rate: 7, then 8, then 21.**
- 1676f9 (Oct 5): "PR #3971 merged 2026-09-23T21:45Z … They only still fill the last-20 window because task_history.jsonl has recorded no task since 2026-09-24."
- 8a7304 (Oct 7): "The dataclass default it edits (Config.loop_contemplate_every …) is a default for tests only … maestro.production.toml … already sets contemplate_every = 5."
- f80d05 (Sep 27): "Main was never red on this test."
- f1d065 (Oct 2): "Fabricated evidence. The rationale rests on 'the measure-reservice-laps evidence'. No such CLI or symbol exists … It was plan d091b64bacb4, rejected on 2026-10-01."
- **Stale-evidence fixation:** #3971 is cited by 23 rejected plans, and **22 of them were minted after it merged**. #4055 is cited by 12 rejected plans.
- **What would have prevented it:** re-reading every piece of cited evidence at mint time, with provenance:
  - `is_pr_settled` and `settled_verdicts.jsonl` for each PR number cited;
  - the **effective** configuration value (`maestro.toml` overlaid with `maestro.production.toml`), not `Config` defaults;
  - main's CI conclusion for any "red test" claim;
  - a replay of the proposed rule over the ledger it targets. The reviewer did this by hand for 026496, 62f388 and da1d8d.
  - A narrated number or tool that cannot be traced to a shipped reader should block the plan.

**E. Duplicate of a live sibling plan or in-flight proposal (17 primary). Mostly August, falling: 11, then 3, then 3.**
- 41/43 (Aug 28): "owned by in-flight proposal 120; Thomas is completing it."
- 4a334f (Oct 7): "rewrites the same evolve() lines as plan 823d62217106 … which Thomas approved … and which has no PR yet."
- **What would have prevented it:** the live corpus (pending, approved and implemented plans) plus each proposal doc's `Status:` (burn-in or in-progress), matched by edit site.
- The August-to-September drop is consistent with the live-corpus dedup work in proposal 100 (`find_duplicate_pending_plan`) and with proposal 120.

**G. Unsafe or invalid mechanism (13 primary, 64 tagged).**
- c7356a (Sep 23): "It keys an irreversible-in-practice close on a verdict that also means 'ready, waiting for a human' … it would close every merge-ready PR sitting in Thomas's review queue."
- 728e8a (Aug 25): "red_root's demanding gates are ruff -> mypy only; pytest is deliberately excluded … A green local read therefore says nothing about the full pytest suite."
- e08c12 (Oct 5): "this reverts the deliberate #2595 fix."
- **What would have prevented it:** reading the docstring of every enum or verdict being reused (here `assess_pr_salvage`), checking the CLAUDE.md invariants that touch the seam, and running `git log` / blame on the lines being changed to find deliberate fixes.

**D. Wrong module or nonexistent symbol (12 primary, 42 tagged).**
- cf0b61 (Sep 1): "submit_for_review and its cooldown loop live in maestro/evolution.py … consciousness.py owns neither symbol."
- 9282ce (Sep 29): "there is no maestro/loop/pr_dequeue_gates.py, no such symbol anywhere under maestro/ … `git log --all -S classify_owed_act_dequeue` finds it on no branch ever."
- 127af2 (Oct 3): "Wrong module again" (the third rejection for placing `submit_for_review` outside `evolution.py`).
- **What would have prevented it:** resolving every symbol named in `files_affected` or `proposed_changes` with `find_definition`, and requiring that each edited function's defining file appears in `files_affected`.

**F. Front-runs a human-owned cutover (6 primary, 15 tagged).**
- 34088f (Oct 10): "graduating an EXPERIMENTAL_FLAGS flag before its review_by date … dark-launched default-off … about 2.5 hours before this plan was minted."
- 71a6e6 (Sep 15): "premature … submitted before that canary's burn-in has produced any evidence."
- **What would have prevented it:** checking `flag_lifecycle.EXPERIMENTAL_FLAGS` `review_by` and the proposal Status, and refusing any self-initiated plan that flips a `_FLAG_CUTOVER_PATHS` value. `flag_graduation_grounding_verdict` exists for this, but 34088f "avoided the guard".

**H/I. Inward churn and no runtime effect (secondary grounds, 33 and 24).**
- 0cab02: "pure inward scaffolding with no external-observable gain."
- ed5116: "self-referential proposal-mill output … the 21st mint of this gate."
- 9a6461: "churn (measuring the measurement)."
- **What would have prevented it:** a value test, i.e. which measured outcome outside the plan machinery changes, plus a check that the edit reaches the effective production configuration.

## 2. Grounding coverage: the grounding features did not prevent rejection

| Field | Rejected plans with it | Aug | Sep | Oct | Since |
|---|---|---|---|---|---|
| `grounding` (premise probe) | **107 / 190 (56%)** | 0% | 62% (43/69) | 96% (64/67) | first appears 2026-09-15 |
| `grounded_reads` | **45 / 190 (24%)** | – | – | 45 of 67 Oct mints | first appears 2026-10-03 |

- Rejected plans with `grounded_reads` read only **1.8 files** on average.
- Grounding kinds on rejected plans: `BEHAVIOR_ABSENT` 65, `DEFECT_PRESENT` 26, `SYMBOL_ABSENT` 16. Every one of these probes passed, otherwise the plan would have been obsoleted.
- The 45 plans with grounded reads were rejected anyway:

  | Ground cited | Count |
  |---|---|
  | False premise | 31 (69%) |
  | Re-mint | 21 (47%) |
  | Already shipped | 14 |
  | Wrong module | 5 |

- Where the reviewer named a `maestro/*.py` file, in 7 of 15 cases the planner had read none of the named files.
- **The approval rate fell after grounding launched.** Merged ÷ (merged + rejected), by creation month: **Aug 24% → Sep 10% → Oct 13%**.

## 3. Clustering by mint channel, category and topic

**Channel fields carry almost no signal.**
- `source_task_id`: 11 of 190 rejected (6%) against 2 of 35 merged (6%).
- `issue_number`: 2 rejected, 1 merged (#4166).
- `problem_ref`: 14 rejected, 2 merged.
- `workspace_moment_id` and `parent_plan_id`: 0 in both groups.
- Task-anchored and `gap:maestro` channels are essentially unused. Almost every plan comes from the discretionary `evolve()` / `propose_plan` path.

**Category and priority.**
- Category is `capability` for 128 of 190 rejected plans (67%). Approval rate by category: capability 10%, infrastructure 24%, awareness 28%.
- Approval rate by priority: maintenance 33%, resilience 20%, capability 13%, experiment 10%.

**Topic (from titles). Every one of the 190 rejected plans is inward-facing; none is aimed at an external user or product.**

| Topic | Rejected | Share |
|---|---|---|
| PR-remediation, CI-pending, handoff and stand-down plumbing | 81 | 43% |
| The plan-mint machinery itself (`submit_for_review` gates, restatement, saturation, grounding, planner prompts) | 58 (55 + 3 "other") | ~30% |
| Self-calibration, sensors, audit rules, contemplation | 29 | 15% |
| Test or environment repair | 10 | 5% |
| Flag flips | 8 | 4% |
| Cost or cadence | 3 | 2% |

- About 30% of rejected plans are Maestro proposing guards on its own plan generator, which is the recursion that proposal 116 diagnosed.

**Shape of the plans.**

| Signal | Rejected | Merged |
|---|---|---|
| Title is a gate, guard, refuse, hold, evict or suppress | 83 / 190 (44%) | 15 / 35 (43%) |
| Plan adds or mentions a default-off `_enabled` flag | **48%** | **20%** |
| Title starts with fix, correct, remove, delete, trim, register or put | **2 / 190** | **9 / 35** |

## 4. What distinguishes the 35 merged plans

1. **Corrective, not additive.**
   - 9 of 35 are fix, correct or remove plans.
   - 4 change only `CLAUDE.md` and correct stale invariant lines (59ecbf, 9d2e4c for #4166, ced316). Plans that touch no `.py` file have a 57% approval rate (4 of 7).
   - Examples: deleting a Goodhart audit arm (46e575), deleting a redundant introspect call (edaee9), registering a pytest marker (29581f), the mypy path fix (96d886).
2. **Defect-present grounding.**
   - Approval is 24% for `DEFECT_PRESENT` against 8% for `BEHAVIOR_ABSENT` and 11% for `SYMBOL_ABSENT`.
   - Among merged plans that have grounding, 8 of 16 are `DEFECT_PRESENT`; among rejected plans it is 26 of 107.
   - The difference is the direction of the claim. "This bad thing is present in file X" is checked against text the planner did not write. "This thing does not exist yet" is checked against a needle the planner chose.
3. **Small.**
   - 28 of 35 touch 1 to 3 files.
   - Approval is 31% for 1-file plans and 9% for plans touching 4 or more files.
   - Approval is 8% for plans touching a TOML or `config.py` flag, against 20% for those that don't.
4. **Human-shaped.**
   - Plans that received `reviewer_feedback` (dashboard "request changes") were approved **5 of 6 times (83%)**, against 14% for the rest.
   - Some merged plans are re-proposals the reviewer explicitly invited. bba40b was rejected with "without this single caveat I would have approved this plan", and the follow-up f3c5c7 merged.
   - Many August merges carry a #PR or "Thomas" reference to a concrete operator-observed problem.
5. **Not task- or issue-anchored either.** Only 2 merged plans have a `source_task_id` and 1 an `issue_number`, so neither channel explains success.
6. **Merged plans are still inward-facing.** Of the 35, 13 are PR plumbing, 8 plan-mint machinery and 7 sensors. What separates them from rejected plans is correctness of premise and size, not external value.

## 5. Implications for the overhaul

- **Absence probes cannot validate a premise when the planner writes the probe.** `plan_grounding.confirm` (`BEHAVIOR_ABSENT` / `SYMBOL_ABSENT`) only shows that the planner's chosen name is absent. Replace it with a mint-time check that resolves the target concern against owners chosen by someone other than the planner (CLAUDE.md invariants, `docs/`, `find_definition` on seams), and require the plan to name the existing owner.
- **Re-measure cited evidence at mint time.** PR settlement, the effective production TOML, main's CI status, and a backtest of any proposed rule over its ledger. This would have addressed most of class B (94 tagged), including the #3971 fixation in 22 plans.
- **Deduplicate by mechanism.** Key on flag name, gate name or seam symbol against `rejection_history.jsonl`, failed plans and proposal Status, not on text Jaccard. A re-proposal must answer each prior ground. Classes C, E and F together account for 60 primary and more than 100 tagged rejections.
- **Resolve symbols and edit sites mechanically** before the plan is submitted. That covers class D (42 tagged).
- **Favour the shape that gets approved:** defect-present, corrective, 1 to 3 files, no new flag. Treat self-initiated flag flips and new default-off flags as presumptively invalid.
- **Use the reviewer's feedback loop.** Approval is 83% after feedback against 14% without, and the reviewer's rejection text is itself a set of mechanizable checks (greps, ledger replays, `git log -S`). Those checks belong in the producer, which matches proposal 143's direction ("strengthen the producer-side read, not the door").
- **Tracked anchors are almost unused.** Nearly every plan comes from the discretionary `evolve()` / `propose_plan` path with no `gap:maestro` issue or task anchor.

**Key files**
- `/home/maestro/maestro/data/evolution_plans.jsonl`
- `/home/maestro/maestro/data/rejection_history.jsonl`
- `/home/maestro/maestro.dev/maestro/plan_grounding.py` (`confirm`, `_has_definition`)
- `/home/maestro/maestro.dev/maestro/tree_retrieval.py` (`search_rejections`)
- `/home/maestro/maestro.dev/maestro/memory.py` (`is_plan_restatement`, `find_duplicate_pending_plan`)
- `/home/maestro/maestro.dev/maestro/generation_gate.py` (`may_mint_plan`)
- `/home/maestro/maestro.dev/maestro/flag_lifecycle.py` (`flag_graduation_grounding_verdict`)
- `/home/maestro/maestro/maestro.production.toml`