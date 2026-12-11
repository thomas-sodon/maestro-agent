# Workflows audit: `plan-to-merged-pr.js`, `proposal-build-chain.js`, `bug-fix-backlog.js`, `README.md`

None of the four files mentions a retired concept (stage model, `reflect()`, curate cadence, `detect_restatement`, revenue). The drift is structural. The workflows have no idea of waves, lane ownership, gate evidence, the live suite, or the operator-login hazard. Several of the skills they call do things that conflict with the lane rules.

## 1. `proposal-build-chain.js` (47 lines)

**What it does now.** Lines 15–18 check the args and pass through the shared keys `gate`, `commit_trailers`, `max_review_rounds`, `max_polish` and `efforts`. Lines 21–46 run one lane at a time through `workflow('plan-to-merged-pr', {planner:'plan-proposal', ship:false, …})` and stop at the first lane that does not push. The lane fields are `{key, dir, branch, bases, proposal, number, concern}`.

**Mismatches with the new structure**
- **No parallel chains.** Each wave (W-A has a1–a6) needs one invocation per chain, launched together (plan §4.1–2). Nothing checks that file ownership is disjoint across chains (§2).
- **`efforts` is set for the whole chain only** (line 18). Plan §5 asks for `review: 'xhigh'` only on the trust lanes (b2, b3, c3, d2, W-F).
- **`concern` is free text.** §2 needs a self-contained concern: the proposal number, the step numbers, the owned files, the acceptance rows, and "do not edit outside". Nothing builds or enforces that.
- **No ship handoff.** Results (line 42) have no `title`, `dir` or predecessor order. Lanes that were never started after a break are dropped silently.
- **Resume is fragile.** If the main session edits the proposal doc to re-plan a step, a run resumed with `resumeFromRunId` may replay the stale cached plan, because the prompt did not change.

**Proposed edits**
1. **Accept `chains: [{key, lanes:[Lane]}]`**, keeping `lanes` as the single-chain form for backward compatibility. Run `parallel(chains.map(c => () => runChain(c)))` with each chain serial inside. Add `max_parallel` (default 4, matching §5's ceiling from `measure_gate_slots`). Wrap each chain in try/catch so one failure never cancels the others.
   - I prefer this over a new 3-level `proposal-wave` → `proposal-build-chain` → `plan-to-merged-pr` nesting, unless the nesting depth is confirmed safe. I did not verify the depth limit.
2. **New lane fields:**
   - `steps: ['163.2','163.3']`
   - `owned_files: [paths or globs]`
   - `shared_append: ['docs/modules.md', 'docs/proposals/README.md']`
   - `acceptance: [rows]`
   - `deletes: 'the arm removed'` (the phase rule "names the arm it deletes")
   - `title`
   - `efforts` (merged over the shared efforts)
   - `loc_cap` (default 400; `deletion: true` waives it)
   - `may_edit_claude_md: bool`
   - `gate_rows: ['live:A1 k=5', 'replay:V4']`
3. **Checks in JS before anything starts** (refuse to start on any failure):
   - keys, dirs and branches are unique;
   - `owned_files` are disjoint across chains (exact paths plus prefix overlap for globs), excluding `shared_append`;
   - every `bases` entry names an earlier lane in the same chain or a branch the caller marks as already pushed;
   - `dir` is outside the repo (see §4).
4. **Build the concern string in code from the structured fields**, not by hand:
   > Proposal 163 steps 2,3. Owned files: …. Shared append-only files: …. Acceptance: …. This lane deletes: …. Do not edit any file outside the owned list; an edit needed outside it is a blocker to report, not to make.
5. **Return `{lanes, ship_queue, not_started}`.**
   - `ship_queue`: `[{key, branch, dir, title, after:[keys], gate_rows, review_criteria}]`, in merge order: chain order within a chain, any order across chains.
   - `not_started`: the keys after the break.
6. **Add `rebuild_from: '<lane key>'`.** It adds a salt (`attempt N`) to the prompts of that lane and every later lane, so a re-planned step misses the cache while earlier lanes still replay.

## 2. `plan-to-merged-pr.js` (471 lines)

**What it does now**
- **Lines 35–59:** arg modes and efforts.
- **Lines 67–102:** shared prompt rules: `NO_STASH`, `GUARD`, `AUTH`, `GATES`, `STACK`, the review scope.
- **Lines 221–258:** Plan, either `/plan`, `/plan-proposal "<n>"` plus the concern, or `plan_text`.
- **Lines 262–269:** Impl.
- **Lines 272–308:** the review loop. The plan is pasted into every round, and the full history JSON is added to every round.
- **Lines 311–323:** up to 6 polish rounds.
- **Lines 327–356:** commit, merge check, and push in build-only mode.
- **Lines 357–377:** `/create-pr`.
- **Lines 383–469:** the monitor loop.

### 2a. Lane contract enforcement (missing)

The lane rules in §2 are never checked, and the skills the workflow calls work against them:
- **`/polish` step 56 and `/review-changes` step 8** tell the agent to update `CLAUDE.md` and `docs/modules.md` whenever a module is added. `tests/test_module_doc_coverage.py` forces the `modules.md` row anyway. Left alone, every new-module lane in every parallel chain touches both files, which breaks the rule "CLAUDE.md edits only in the invariant lane".
- **`/plan-proposal`** does the "Reconcile completed steps" pass. That edits the proposal's checkboxes and status, plus its row in `docs/proposals/README.md`, on the lane branch. The plan gives step ticking to the main session after the wave gate (§4.4), so two places now own it.

**Edits**
- **New `LANE` prompt block** for impl, fix, polish, merge-main and process-comments:
  - edit only `owned_files` and `shared_append`;
  - edit `shared_append` files by appending rows only;
  - edit `CLAUDE.md` only when `may_edit_claude_md`, otherwise report the needed change in a `doc_debt` output field;
  - put new tests in new `tests/test_plan_*.py` modules;
  - add nothing to `audit_checks.py`.
- **Plan stage:** add "skip *Reconcile completed steps*; do not edit `docs/proposals/**`" when `lane` is set.
- **New `ownership` step at the end of merge-check.** Extend `MERGE_CHECK_SCHEMA` with:
  - `changed_files` = `git diff --name-only origin/<lastbase|main>...HEAD`;
  - `prod_loc` = shortstat over `maestro/`, excluding tests;
  - `new_flags` = added `*_enabled` keys in `maestro.toml` / `config.py`;
  - `flag_registered` = an `EXPERIMENTAL_FLAGS` entry with `review_by`;
  - `source_budget_due` = `maestro source-budget --json` rows that newly reach split-due.

  The **JS** then compares `changed_files` against the owned and shared-append sets plus the merge commits, and returns `blocked_at_ownership` / `blocked_at_loc` / `blocked_at_flag_registry` before the push. The LLM reports facts; the script decides.
- **Merge-conflict rule for `shared_append` files:** keep the union of both sides' rows.

### 2b. Review framing against the umbrella and the child step

The current frame (line 274) says "Judge it against the proposal ${A.proposal}". That makes the reviewer read a whole proposal family doc every round, and it never mentions 159.

**Edits**
- **New args:**
  - `umbrella: 'docs/proposals/core/159-….md'`, so the reviewer reads only its *Lane rules*, *V1–V9* and *Invariant checklist* sections;
  - `review_criteria`: the lane's acceptance rows plus the V-ids it touches.
- **Tell the reviewer to read only the `steps` sections** of the child proposal.
- **Add `criteria: [{id, status: met|unmet|deferred_to_gate|na, evidence}]` to `REVIEW_SCHEMA`.**
  - `unmet` counts as blocking.
  - `deferred_to_gate` is for replay or live rows that cannot be proven inside the lane. They pass through to `ship_queue.gate_rows`.
- **Invariant checklist items to cover:**
  - no `sdk.query` import in the workflow modules;
  - no approving `update_plan_status`;
  - halts are typed values;
  - `mem_fs` or a fake `WorkflowSeam`;
  - the "deletes arm X" pairing;
  - a new flag has its registry entry and (once 167 lands) an observation contract.
- **Do not reuse `prompts/plan_critic.py` here.** That rubric judges *plans*; this stage reviews code. The parity work belongs to the `review-plan` skill audit.

### 2c. Gate and evidence hook (missing)

Plan §3 says the main session runs `plan-eval` and `live-check`, and summaries go into the PRs. Mergify merges any ready PR, so a graduation PR opened without its evidence could merge early.

**Edits**
- **Ship-only gets `evidence: [{label, path}]`** (for example `artifacts/live/<ts>/report.json` or a `plan-eval --json` output), plus `requires_evidence: bool`.
  - The PR agent reads each file and renders a "Graduation evidence" section: sha, model, rates, budget, `INCONCLUSIVE` rows. It does not just paste raw JSON.
  - If `requires_evidence` is set and evidence is missing, the run returns `blocked_at_evidence` before `create-pr` or `gh pr ready`.
- **The PR body also gets** "Deletes:", "Owned files" and "Observation contract" (from 167) sections, built from the lane fields.
- **Optional build-time `lane_checks: [cmd]`** for zero-SDK checks only, such as `python3.14 -m maestro.cli plan-eval --validator V4 --split test --json`.
  - The JS refuses any command matching `live-check`, `MAESTRO_LIVE_LLM`, `-m .*live` or `--budget-usd`.
  - Outputs are saved to `<dir>/../lane-evidence/<key>.json`, outside the repo.

### 2d. Live marker exclusion

The `GATES` block (line 85) does not mention the live suite. Today `addopts` (`pyproject.toml:128`) only has `-m 'not browser'`. Lane a4 changes that, but the other W-A lanes run before it lands, and an agent passing `-m live` overrides `addopts` anyway.

**Edit:** add to `GATES`:
> never set `MAESTRO_LIVE_LLM`, never pass a `-m` that selects `live`/`tier_*`, never run `scripts/live-check.sh` or `tests/live` (main-session only). A test needing the real model is written as an SDKMock / fake-seam unit test.

### 2e. Context and token efficiency

- **Review step 1 pulls in unrelated context.** `/review-changes` step 1a reads `~/.claude/last-plan-by-folder.json`, keyed by cwd. Agent cwd resets to the main repo between Bash calls, so parallel lanes can read *each other's* plan pointer. `/plan-proposal` also read-modify-writes that JSON from parallel chains, which is a race.
- **Step 1b loads the most recent `.jsonl` transcript for the main repo's slug.** That is the orchestrating session's transcript, so it adds bloat and misframes the review.
  - **Edit:** the review prompt says "skip step 1a/1b; the plan below is the only plan context".
  - **Edit:** the plan prompt says "write the plan to `~/.claude/plans/lane-<key>.md`, skip the folder pointer". This also fixes the plan-file collision when parallel W-F chains all plan proposal 168 into `proposal-168-*.md`.
- **The plan text is pasted in full** into impl and every review round, and the history JSON grows each round.
  - **Edit:** pass the plan by path, and keep only the previous round's findings plus a running `declined` list.
  - **Edit:** give the fixer the plan path. It has no plan context today, which leads to wrong declines.
- **Extra review round for nits only.** Line 290 runs a fix round and then a second `high`/`xhigh` review when round 1 has only suggestions and nits.
  - **Edit:** when there are no defects, forward the nits to polish and stop the loop. That saves one priced review per lane.
- **Polish runs too many gate cycles.** It runs up to 6 rounds, each a full gate run, and with 4 parallel chains it fights for gate slots.
  - **Edit:** for lanes, set `max_polish` to 3.
  - **Edit:** on exit 75, wait with a Monitor until-loop (about 60 s) instead of re-running at once. `gate-slot.sh` has no wait mode today; adding `--wait` (flock without `-n`) is the better fix.
- **`/plan-proposal` only takes an integer and verifies every `Affects` file and cited symbol in the whole proposal.**
  - **Edit (skill side):** accept `NNN:2,3` and `--lane`.
  - **Interim (workflow side):** pass `${number}`, plus "verify only the files and symbols cited by steps 2,3".
- **Every fresh stage session loads CLAUDE.md** (about 13–14k tokens, roughly 15–25 sessions per lane). There is no knob for this in the workflow. Keep observe and monitor agents at `low` effort, as now.

### 2f. Monitor: Maestro's own PRs vs overhaul PRs

- **Who touches which PR.** Tend only acts on `maestro/evolve/*` heads (`pr_facts._EVOLVE_BRANCH_PREFIX`). Overhaul PRs on `feat/*` are not touched by the loop.
- **Missing guard.** Nothing stops monitor-only mode from being pointed at a `maestro/evolve/*` PR. That would put two writers on one branch next to Tend's merge and remediation.
  - **Edit:** refuse `args.pr` when the branch starts with `maestro/evolve/`.
- **Advisory field in observe:** `foreign_evolve_prs_touching_owned` lists open `maestro/evolve/*` PRs whose files intersect `owned_files`. It is a signal for the main session to pause or close them (or use `/maintenance`) before hot-file waves W-C, W-D and W-F.
- **Commit trailers.** `commit_trailers` defaults to a generic trailer (line 57). The overhaul invocations must pass the session's trailers.

## 3. `bug-fix-backlog.js` (344 lines)

**What it does now.** It runs a `pipeline` over lanes: triage with `/bug-fix --dry-run` (lines 142–152), verify with a reproducer plus skeptic, or two refuters for a close (155–238), close or re-plan (241–267), then ship through `plan-to-merged-pr` with `plan_text` (270–339).

**Mismatches with the new structure**
- **No awareness of in-flight lanes.** A regression fix found mid-wave can edit a file an unmerged lane owns, which breaks exclusive ownership.
  - **Edit:** add `frozen_files: {path: laneKey}`.
  - If the triage plan's files intersect it, either put the lane in `needs_human` ("owned by in-flight lane X"), or take `stack_on: {branch}` and pass it as `bases` with `ship:false`.
- **Live-suite regressions.** The reproducer (187–189) must not reach the real model.
  - **Edit:** add the `GATES` live rule. Count it as a reproduction when a recorded live failure is replayed through SDKMock or a fake `WorkflowSeam` from `artifacts/live/<ts>/report.json`. Accept `evidence_path` per issue.
- **`NO_STASH` is missing** from all of this workflow's own prompts (`where`, line 32). The reproducer's before/after check is the risky one. **Edit:** import the same block.
- **`ROOT` defaults to `.claude/worktrees`, inside the repo** (line 21). Full worktree copies inside the checkout have already broken a doc-link walk (`fb0d6de39`).
  - **Edit:** require `root` explicitly, or default it outside the repo.
- **Label hazard.** `gh` here is authenticated as `thomas-sodon`, the same login W-B makes the operator. Any `gap:*` label applied from this box becomes trusted evolution fuel, and the production loop would mint a plan racing the fix lane.
  - **Edit:** the triage and close prompts say never add or remove `gap:*` labels. Skip (as `skipped: gap_fuel`) any issue carrying `gap:*`. The README says regression issues use `bug` or `rca` only.

## 4. `README.md` (159 lines)

**Add**
1. **A "Wave orchestration" section:**
   - the `chains` arg;
   - the lane contract fields and their JS checks;
   - `ship_queue` and the handoff into ship-only mode;
   - `rebuild_from`.
2. **"Gate evidence":** the main-session-only rule for `plan-eval`, `live-check` and `requires_evidence`; `lane_checks` limited to zero-SDK commands.
3. **"Shared docs":** `docs/modules.md` (forced by `test_module_doc_coverage`) and `docs/proposals/README.md` are append-only shared files, and conflicts keep the union of rows. CLAUDE.md and proposal checkboxes belong to the owning lane or the main session.
4. **Label and identity hygiene** (`gap:*`, the operator login) and the monitor refusal for `maestro/evolve/*`.
5. **Worktree root outside the repo,** the `ovh-<key>` naming, and per-lane plan files.

**Fix**
- **Args (lines 135–150):** the `proposal-build-chain` example still shows only the free-text `concern` lane. Replace it with the structured lane.
- **Status list (152–159):** add the new statuses `blocked_at_ownership`, `blocked_at_loc`, `blocked_at_flag_registry` and `blocked_at_evidence`.

## 5. Efforts per lane

| Lane class | plan | impl | review | fix / polish |
|---|---|---|---|---|
| default | medium | low | high | low |
| trust or invariant (b2, b3, c3, d2, W-F) | medium | low | **xhigh** | low |
| docs-only (a1) | `planner:'plan'` or `plan_text` (proposals 159–168 do not exist yet, so `/plan-proposal` cannot run) | low | medium | low |

## 6. Gaps in the plan that block filling in lane args

- The plan does not say which proposal lanes a5 (canary collapse) and a6 (review-plan rubric) belong to. Proposal 160 covers Phase 0 items 2–5 and 8, not 6 or 7.
- Proposal 167's observation-contract format is not specified anywhere in the plan.

I made no edits. Files audited:
- `/home/maestro/maestro.dev/.claude/workflows/plan-to-merged-pr.js`
- `/home/maestro/maestro.dev/.claude/workflows/proposal-build-chain.js`
- `/home/maestro/maestro.dev/.claude/workflows/bug-fix-backlog.js`
- `/home/maestro/maestro.dev/.claude/workflows/README.md`

Related skills checked:
- `/home/maestro/maestro.dev/.claude/commands/plan-proposal.md`
- `/home/maestro/maestro.dev/.claude/commands/review-changes.md`
- `/home/maestro/maestro.dev/.claude/commands/polish.md`