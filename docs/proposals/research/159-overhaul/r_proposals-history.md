# Proposals history: past attempts to make Maestro's evolution plans valid

## 1. Bottom line

- **Outcomes never moved.** Between 2026-08-16 and 2026-10-10 the planner produced 895 plans: 35 merged (3.9%), 190 rejected, 655 obsolete and 11 failed. The share of human-reviewed plans that were rejected stayed around 85% in every window, whichever quality proposal was live (see §3).
- **At least ten proposals tried to fix plan quality.** Each one added a refusal gate, a sensor or a prompt change around a generator whose input is still its own story about itself, and whose output schema has no "nothing worth proposing" answer.
- **Most of those proposals are still in burn-in, and none has graduated (§4).** One graduated by waiver without any measurement, and some observation windows are paused.
- **The current human direction is subtraction.** Evolution has been reduced to "plan only against an operator-labelled or detector-opened `gap:*` issue" (proposal 155). In production that path is starved:
  - `operator_github_logins = []`;
  - `gaps.db` `gap_opens` has 0 rows;
  - GitHub has no `gap:maestro` or `gap:capability` issues;
  - no plan has been created since 2026-10-10;
  - the loop last shut down on 2026-10-15 18:51 (`data/lifecycle.json`).

## 2. TEMPLATE.md: what a new proposal must contain

Source: `docs/proposals/TEMPLATE.md` and README "Authoring new proposals".

- **Metadata table.** Impact (HIGH/MEDIUM/LOWER), Status (one token from the closed vocabulary; burn-in must be written `burn-in:ready|observing|graduated`), Affects, optional Depends on, optional Derived from.
- **Description.** Two to four paragraphs: what it does, why now, and the end state. No implementation detail.
- **Relevant Findings.** One fact per bullet about current code, cited as file path plus symbol. Line numbers are forbidden (`tests/test_no_line_citations_in_docs.py`). No speculation.
- **Implementation Plan.** Numbered steps, each mergeable on its own, each with a `[ ]`/`[x]` checkbox, a bold title, the files touched, 1–3 sentences, *Depends on* and *Acceptance* (one testable invariant). Phased proposals use `### Phase N` headings with continuous numbering.
- **Flag lifecycle for flagged work.**
  1. Dark-launch default-off in `EXPERIMENTAL_FLAGS` with a `review_by` date.
  2. Production canary: a `maestro.production.toml` line plus a `PROD_ONLY_CANARIES` entry with a `justification`.
  3. A bounded window measured against written tripwires.
  4. Graduate, then collapse the flag via `CUTOVER_FLAGS`.
- **Testing Strategy.** Name the tests and the branches they cover (happy path, fallback, guard). Respect `mem_fs`, no real I/O, no real sleep.
- **Risk Assessment.** Include the rollback path. Trust-chain changes must name the attack surface and the test that proves the control fires.
- **Optional sections:** Migration, Performance, What landed / What is missing, Out of scope.
- **Housekeeping.** Number = max+1. Choose the category from the 8-rule tree; plan-quality work lands in `core/`. Add a row to Open Proposals and open a PR. Human PR review is the only approval.

## 3. Production baseline the proposals were judged against

Read from `/home/maestro/maestro/data/evolution_plans.jsonl`, last row per `plan_id`.

| Window (plans created) | n | merged | rejected | rejected / human-decided | rejections a tree read would settle* |
|---|---|---|---|---|---|
| 08-16 → 09-14 (before 114) | 628 | 17 | 76 | 82% | 44/76 (58%) |
| from 09-14 (114 door grounding on) | 267 | 18 | 114 | 86% | 70/114 (61%) |
| from 10-03 (143 planner reads tree) | 161 | 9 | 45 | 83% | 24/45 (53%) |
| from 10-07 (136 reality inventory) | 138 | 5 | 29 | 85% | 17/29 (59%) |

\*Keyword proxy from proposal 143 ("already implemented/exists", "false premise", "wrong module", "does not exist", and similar).

- **Reading the tree did not help.** All 45 rejected plans since 10-03 carry `grounded_reads`, and 24 of them were still tree-checkable rejections ("read and still wrong").
- **Duplication dominates.** About 91% of all rejection reasons (173/190) mention duplication, restatement or "already…".
- **Self-referential targets.** By a coarse title regex (gate/guard/audit/sensor/plan/curate/self-model/CLAUDE.md…), about 72% of rejected and 69% of merged plans target Maestro's own plan or measurement machinery.
- **What merged is mostly maintenance:** "Correct stale … in CLAUDE.md" (×3), audit-rule tweaks, and "Grounded planner gets a bounded rejection-ledger search tool".
- **Disguised abstentions.** 27 plans are refusals forced through a schema that has no abstain option: titles "placeholder" (×8), "Abstain: no non-duplicate burn lever exists", "Decline to mint…".
- **Spend since 08-16** (`cost_samples.jsonl`): $4,656 in total. Plan generation (propose_plan $314 + reflect $286 + curate $277 + evolution_introspect $114) cost about $991, roughly $28 per merged plan. The self-model narrative that feeds it (introspect $943 + update_self_model $363) cost $1,306. Thomas also wrote 190 long rejection essays.

## 4. Prior attempts, one by one

| # | Status | What it tried | What the data shows |
|---|---|---|---|
| **005** Structured feedback loop | shipped | `RejectionCategory`, `learn_from_rejection`, rejection patterns fed into `reflect` | 190/190 rejections are `rejection_learned=True`, yet the rejection rate never fell. Learning does not carry over to the next plan. |
| **009** Plan scope estimation | proposed (never built) | Estimate plan size and complexity | Never attempted. 136 names it as the owner of the "over-complexity" axis. |
| **054** `source_task_id` bridge | shipped, then reversed by 116 | Task branches as the base for a plan | Fed the "stranded branch" mill. 116 turned it off; only 3.6% of plans now carry `source_task_id`. |
| **060** `curate_pending_plans` | shipped | LLM refinement of stale pending plans | 202 plans refined: 151 rejected (75%), 27 merged. Curation does not rescue a bad premise and costs $277. |
| **100** Live-work oracle | shipped | One `LIVE_STATUSES` corpus so dedup and saturation guards see approved and implemented plans | Produced the 165 "Live-work backlog saturated" obsoletes (week 34). Dedup got better, but only after the priced mint. |
| **114** Plan-premise grounding | burn-in:observing (prod canary since 09-14; `review_by` 2027-08-31) | A `GroundingProbe` (kind, locator, expectation) checked at the `submit_for_review` door by `plan_grounding.confirm` | 20 `[ungrounded:*]` door refusals against 70 tree-checkable human rejections in the same window (about 22% catch). The probe is written by the model that cannot see the tree, and self-certifying probes needed a patch (#4581). |
| **116** Close the self-referential mill | burn-in:graduated (Step 10 retirement deletion pending) | `INSTRUMENTAL_PROMPT` re-framing, `self_directed_tasks_enabled=false`, branch-promotion retired, backlog/theme admission gate | Coupling was cut. The admission gate refused after `reflect` + `propose_plan` had already been paid for: 338 "Admission gate refused net-new mint: backlog saturated" obsoletes. The prompt re-framing had no measurable effect (136 calls it "tried and did not work"). |
| **120** Pre-mint generation gate | burn-in:observing (canary 09-07) | Move the saturation decision before the priced call (`generation_gate.may_mint_plan`, `_pre_mint_generation_verdict`); external-anchor filter on `update_self_model` | **Worked for its narrow goal:** saturation obsoletes went from 50 in week 36 to 0 afterwards. Did not change the human rejection rate. Step 9 decommission is still pending. |
| **129 / 132** Measured consciousness; grounded contemplation | burn-in:observing | Self-calibration oracle; read-only retrieval tools for `introspect` | No measurable effect on plan validity. Contemplation has been paused in prod since 10-10 (`contemplate_every = 0`), so their windows accrue no evidence. |
| **136** Ground the generator in the tree (reality inventory) | burn-in:observing (canary 10-07) | `reality_inventory.build_reality_inventory`; `clear_mint` on `problem_ref` / `new_capability_names`; `[ungrounded-generation:*]` at the door | 5 refusals. 53 plans carry `problem_ref`. Rejection rate unchanged at 85%. One rejection called the "anchor-less bypass" premise itself false. |
| **139** Single-use evolution sessions | burn-in:observing | Session B replaced by `single_use_call` | Plumbing only; no quality claim. |
| **143** Grounded planning | burn-in:observing (canary 10-03; rejection-ledger tool 10-09) | Read-only `tree` MCP server (`tree_retrieval.py`: `read_source`, `grep_source`, `find_definition`, `list_cli_surface`) for `reflect` / `propose_plan`; `grounded_reads` stamped on each plan | The planner now reads (137/143 recent plans), but the tree-checkable share is 53–59% against the proposal's own ≤25% graduation target. **On the available data it fails its own tripwire.** |
| **144** Net burn as objective + value door | retired 10-15 (`_PLANNING_OBJECTIVE` in `RETIRED_CONCEPTS`) | `ValueClaim` on every plan; `[value-refused:*]` at the door | 78 `[value-refused:*]` obsoletes in week 41, 44 of them `kind-none`, including "Decline duplicate…" non-plans. Deleted. |
| **145** Reviewer feedback on pending plans | burn-in:observing (canary 10-05) | A third decision, "request changes", folded into the plan and serviced by the curator | **Best signal in the corpus:** 6 plans got feedback and 5 merged (small n). |
| **146** Opportunity scouting | "graduated" 10-11 by operator waiver, "no verdict was measured"; deleted 10-15 | WebSearch/WebFetch briefs as external evidence | Never measured; retired with the revenue lineage. |
| **148** Retire the stage concept | shipped | The `RETIRED_CONCEPTS` hard ban (`tests/test_retired_concepts.py`) | Cleanup; now also bans `_PURPOSE_HYPOTHESIS`, `_PLANNING_OBJECTIVE`, `_REFLECT_CALL`, `_REVENUE_CHARTER`. |
| **149** Solvency charter (step 0 production pause) | deleted 10-15 | `evolve_every` / `contemplate_every` / `curate_every` set to 0 in prod (commit 5196df124, by Thomas) | Plan creation stopped on 10-10. The charter (Apify → "verified-printables" stream) was then abandoned. |
| **155** Gap-fed evolution | shipped (steps 1–5 on 10-13/14, all authored by Thomas) | "No fuel, no spend": `evolve` plans only against a trusted `gap:*` issue (`evolution_fuel.select_evolution_fuel` → `self_health.evolve_with_fuel` → `propose_plan(gap=…)`); the priced `reflect` call is deleted; red-main and source-budget detectors; `[gap-decision #N]` ask once `max_plans_per_gap = 2` is spent | Not exercised: no gap has ever been opened, and the operator login list is empty, so no human-labelled gap can be admitted. Only the red-main detector (main red > 12 h) or the source-budget detector can fuel a plan. |

Other shipped pieces of the same lineage: 021 content-hash binding, 082 acceptance criteria surfaced, 118 multi-PR proposals (burn-in:ready, never canaried).

## 5. Why the fixes kept failing

1. **The checks sit downstream of the priced call.** `evolution_submission.submit_for_review` is now about 840 lines with 12 `_record_obsolete_duplicate` refusal arms, in this order:
   - reality inventory (136)
   - premise probe (114)
   - duplicate pending plan / Jaccard restatement (100)
   - theme cluster
   - rejection cooldown
   - source-task recited
   - CLI grounding and evidence-CLI grounding
   - flag-graduation guard
   - saturation
   - gap cooldown

   Of 655 obsoletes, at least 600 were refused after `propose_plan` (and `reflect`) had already run. Only 120 moved a decision before the call, and only for saturation.
2. **The objective was re-pointed repeatedly; the input stayed the same.** 144 lists six re-points itself: telos/purpose, vanity filters, 113's instrumental prompt, 116's "external-observable capability", 116/120's theme admission, and 136/143's grounding. Two more followed: 144's net burn and 149's charter. Each replaced one self-judged criterion with another, enforced by a refusal gate. The fuel stayed the self-model's open questions, limitations and journal, so plans kept aiming at Maestro's own plumbing.
3. **Access to the code was necessary but not sufficient.** Once 143 let the planner read, the false-premise share hardly moved. The dominant rejection is duplicate or "already ships" (about 91% of reasons), plus "not needed". That is a **target-selection** failure (what is worth doing) more than a fact-recall failure.
4. **The planner cannot abstain.** The structured output always yields a plan, so the model emits "placeholder" or "Decline to mint" plans that a gate then kills.
5. **Flags never graduate, so retirements never happen.** Of 27 proposals in burn-in, 22 are `observing`, many with graduation floors in 2027. Several windows are paused (113, 130; 129/132 through the contemplation pause). The only "graduation" in this lineage (146) was a waiver. The superseded door guards from 114, 136 and 143 (for example `_cli_grounding_verdict`, `_evidence_cli_grounding_verdict`) therefore all still run: each new mechanism was added and none was removed.
6. **Measurement grew in place of decisions.** Read surfaces such as `measure-plan-mill`, `measure-dead-on-arrival-mints`, `measure-planning-grounding`, `measure-rejection-classes`, `measure-premise-accuracy` and `reality-inventory` each came with a canary. None triggered a revert when its tripwire was hit (143's ≤25% target is being missed today).
7. **The proposal process mirrors the plan mill.** Most of these docs were "Derived from live production data via /propose". Each diagnoses the previous fix as insufficient and adds one more owner or oracle with a flag.
8. **Human dialogue is what works.** 145's request-changes path (5/6 merged) and externally sourced tasks (116: the single early merge came from a Thomas-requested task) beat every autonomous filter.

## 6. Current human direction

- **2026-10-10.** Thomas paused evolve, contemplate and curate in production (149 step 0).
- **2026-10-13/14.** Thomas personally implemented 155 steps 1–5 (gap issues, detectors, fuel-gated evolve, tripwire). The 150 charter store and 153 human-task ledger landed the same days and were deleted on 10-15. He also hardened the Claude Code `.claude/workflows` (`bug-fix-backlog`, `plan-to-merged-pr`): human-driven issue → plan → PR lanes that run outside Maestro's own generator.
- **2026-10-15.**
  - a0b989bf2 "retire revenue lineage … never exercised end to end": charter, intake, quotes, scouting, streams, net_burn, value realizations, `human_tasks`. It removes about 8.2k lines of code and tests.
  - 91762aa8b "retire revenue-lineage docs and freeze CI surface": deletes 21 proposals (049, 115, 144, 146, 149, 150, 152–154, 156–158, income 041–052, and others), adds `tests/test_docs_links_resolve.py`, and adds LICENSE files. That commit touches no `.github/` file; the "freeze" amounts to locking the doc and test surface against drift.
- **Framing now.** `OBJECTIVE_PROMPT` reads: *"a self-improving engineering agent that resolves gaps a human or CI raises, under human approval. Self-improvement is justified only by the gap it closes or by a material measured saving."* `RETIRED_CONCEPTS` bans stage, purpose hypothesis, planning objective, the reflect call and the revenue charter.
- **Implied direction.** Shrink Maestro to an issue-driven engineer: plans exist only to close a concrete externally raised gap (issue or CI), the human stays the selector, the narrative and self-measurement machinery is subtracted rather than gated, and CI/docs are kept stable. Two things are still open:
  - The gap supply that would make 155 produce anything is not configured: `operator_github_logins = []` and no labelled issues exist.
  - The 22 observing burn-ins (114/120/136/143 door and pre-mint machinery) were not retired alongside it.

## 7. What this means for an overhaul proposal

- **Drop the guard-adding pattern.** Do not add another door guard or sensor. Collapse the 114/136/143/116/120 door stack into one admission decision before any priced call, and plan the retirements explicitly instead of leaving them as "burn-in" debt.
- **Fix the input, not the filter.** Fuel the planner only from external, concrete work items: operator-labelled issues (populate `operator_github_logins`), CI red, and human-filed bugs. The `bug-fix-backlog` workflow already consumes these. Keep 155's "no fuel, no spend".
- **Make abstention a first-class output** of `propose_plan`.
- **Use 145's dialogue path as the main quality lever**, and measure success by merged / human-decided and spend per merge, not by refusal counts.
- **Close the windows with a decision.** Use one honest window with a written kill criterion (143 already misses its own), and let a missed criterion delete code rather than extend the window.

Files referenced: `/home/maestro/maestro.dev/docs/proposals/README.md`, `/home/maestro/maestro.dev/docs/proposals/TEMPLATE.md`, `/home/maestro/maestro.dev/docs/proposals/core/{100,114,116,120,136,143,145,155}-*.md`, `/home/maestro/maestro.dev/maestro/evolution_submission.py`, `/home/maestro/maestro.dev/maestro/loop/self_health.py`, `/home/maestro/maestro.dev/maestro/prompts/defaults.py`, `/home/maestro/maestro/maestro.production.toml`, `/home/maestro/maestro/maestro.toml`, `/home/maestro/maestro/data/evolution_plans.jsonl`, `/home/maestro/maestro/data/cost_samples.jsonl`, `/home/maestro/maestro/data/gaps.db`, `/home/maestro/maestro/data/lifecycle.json`.