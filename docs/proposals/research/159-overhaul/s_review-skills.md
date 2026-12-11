## Audit: review-group skills against the overhaul structure

Read-only audit; nothing was edited, committed or run.

### Problems shared by all six skills

1. **They restate invariants that are now stale.** The architecture checklists in `review-changes.md` step 5 (L103-109) and `polish.md` step 4 (L25-31) still have:
   - the 5-stage model "awakening → purpose_found". It is retired: `_EVOLUTIONARY_STAGE` is in `RETIRED_CONCEPTS`.
   - a "Purpose hypothesis ≤ 500" cap. `_PURPOSE_HYPOTHESIS` is retired too.
   - hard-coded caps, which goes against the CLAUDE.md rule "don't restate constants".

   **Fix:** replace both lists with one short pointer: "grep CLAUDE.md invariant lines for the nouns in this diff". Add a doc test that fails if a `_EVOLUTIONARY_STAGE`, `_PURPOSE_HYPOTHESIS` or `_REFLECT_CALL` identifier, or the words "stage model", appear in `.claude/commands/*.md`.
2. **They read whole files, which costs a lot of context.**
   - `review-changes` step 4 (L101) and `polish` step 3 (L23) say "read the full file" for every modified file.
   - The hot files are 165-317 KB each (`evolution.py` 165 KB, `memory.py` 237 KB, `agent.py` 281 KB, `audit_checks.py` 317 KB). That is 40-80k tokens per file, paid again in every review round (up to 5) and polish round (up to 6).
   - `review-plan` / `review-plans` step 2 say "Read CLAUDE.md". CLAUDE.md is 53 KB, and Claude Code already loads it automatically, so it is read twice.

   **Fix:** read a file whole only when it is under about 40 KB. For larger files, read the changed hunks ±60 lines plus the enclosing def/class (Grep, or Serena `find_symbol`). Drop the explicit CLAUDE.md read and grep invariant lines by noun instead, the same way `evidence_tools.claude_md_invariant` does.
3. **Gate commands have drifted.**
   - `polish` L68-70 and `process-comments` L102 run `ruff check maestro/ tests/` and `mypy maestro/` without `scripts/`. `review-changes` L130-132 has the same drift.
   - `quality-gates` L49 points at a CLAUDE.md section, "Environment Prerequisites", that no longer exists (it is now docs/deployment.md).

   **Fix:** have every skill call `scripts/quality-gates.sh <scope>`, which `GATE` already wraps, and stop spelling out raw commands.
4. **Commit trailers are hard-coded.** `quality-gates` L65 and `process-comments` L130-137 hard-code `Co-Authored-By: Claude <noreply@anthropic.com>`. Workflows pass `commit_trailers`.

   **Fix:** "use the trailers given in the prompt/args, else the session attribution".
5. **Plan-context resolution is unsafe for parallel lanes.**
   - `review-changes` 1a/1b (L15-73) and `process-comments` "Load the implementation plan" (L39-46) fall back to the globally most-recent `~/.claude/plans/*.md`. A fresh worktree has no folder pointer, and a ship-only run did not write a plan in that session.
   - The fallback can therefore pick the 841-line overhaul master plan or another lane's plan. 1b also parses whichever transcript is newest.

   **Fix:** add a `--plan <path>` argument and a `--no-session` flag (skip 1a/1b; the caller supplies the plan). The workflow already sends `AUTHORITATIVE` plan text (`plan-to-merged-pr.js` L259), so it should pass `--no-session` too.

---

### review-plan.md / review-plans.md

**What they do now.** `review-plan` (186 lines, 21 KB) takes the oldest pending plan, grounds it, and returns KEEP, REQUEST_CHANGES or REJECT with a prepared payload; it only POSTs with `--submit`. `review-plans` (152 lines, 15 KB) covers the whole queue or given ids, returns only KEEP or REJECT, and copies about 70% of `review-plan` word for word.

**Mismatches**

- **The JSONL fallback crashes.** L72-81 (and `review-plans` L72-80) read `p.stage` and `p.expected_stage_impact`. Neither field exists on `memory.EvolutionPlan`; the field is `expected_impact`. The script raises `AttributeError`, so offline review is broken today.
- **Stage model references:**
  - "category/priority/stage" (L151);
  - "the stage model" (L165-166);
  - "skips or rushes an evolutionary stage" (L175).
- **Step 4 (L108) is stale.** It says `learn_from_rejection()` (`maestro/agent.py`) "aggregates into `reflect()`".
  - The method is `EvolutionEngine.learn_from_rejection` in `evolution.py`.
  - `reflect` has been deleted.
  - After Phase 1.6 the rejection reason feeds lineage (`search_plan_ledger`, `GAP_CONTEXT_CAPS["lineage_verdicts"]`), not the self-model.
- **Step 2 (L90) names the wrong guard.** It says plans "slipped past `detect_restatement`", which covers self-model items only. The plan guards are `is_plan_restatement` / `find_duplicate_pending_plan`, which Phase 3 replaces with `plan_lineage`.
- **Grounding sources are too shallow.**
  - `git log --oneline -30` has no `-S<symbol>` and no `--since=<created_at>`.
  - Obsolete and failed rows are ignored.
  - `rejection_history.jsonl` is described as "if present", although it is always written (or lives in `state.db`).
- **REQUEST_CHANGES text (L110, L156) assumes the cadence curator** (`curate_pending_plans`, `render_feedback_section`). In the overhaul, feedback is the FEEDBACK trigger of the `revise` workflow. Phase 1 sets `curate_enabled=false`, so the 409 "not being serviced" branch becomes the normal path until the `revise` workflow lands.
- **The rubric has gaps.** It does not cover:
  - class B (read the effective `Config`, not TOML);
  - C (lineage, including obsolete rows);
  - D (wiring owner);
  - F (front-runs a cutover: proposal README burn-in states, `CUTOVER_FLAGS` / `EXPERIMENTAL_FLAGS`);
  - V5 shape (at most 3 non-test files, no flag flip);
  - N (inward or not externally useful).
- **The verdict is not tied to a V-criterion, and the rubric is copied in two files.** The copies have already diverged: `review-plans` has no REQUEST_CHANGES.
- **They don't use the plan's new fields:** `edits[]`, `answers_prior`, `critic_verdict`, evidence citations, `base_sha` / `refresh_trigger`, and the inert `drafted` status.

**Rubric owner: Python owns the text, the skill consumes it**

`maestro/prompts/plan_critic.py` should own the rubric, and the skill should read it, not the other way round. Reasons:

- The runtime must not parse `.claude/commands/` at import. That directory is dev tooling, may be absent in the container, and is free-text that anyone can edit, which makes it an injection surface.
- Phase 7 versions the critic prompt and ships a new version only if it wins on `plan-eval`. An edit to the skill doc would silently change the critic.

Concretely:

- `plan_critic.py` exports `RUBRIC_VERSION`, a structured `CRITERIA` table (V-id, class A-N, lens R1/R2/R3, signal text, verdict effect), the B2 decision rule, and `render_markdown()`.
- The skill embeds the rendered output between `<!-- plan_critic:rubric v=<ver> sha=<sha> -->` sentinels. Embedding keeps the skill usable offline and lets it be read without running Python.
- `tests/test_plan_critic_rubric_parity.py` asserts the block matches `render_markdown()` byte for byte, and that both skills hold the same block (or only `review-plan` holds it; see the merge below). A `scripts/` regen helper rewrites the block.
- Shared decision semantics:
  - for the critic: a verified refutation means REJECT, and an unverifiable one counts as a KEEP vote;
  - for the human-side skill: "unsure → KEEP" and "body-only defect → REQUEST_CHANGES".

**Edits**

1. **Merge the two skills.** `review-plan` takes `--all | <plan_id>…` and keeps oldest-only as the default. `review-plans` becomes a thin alias, or is deleted along with its test (`tests/test_review_plans_command_doc.py`). This removes about 15 KB of duplicate text.
2. **Fix the fallback to be schema-proof:** `json.dumps({**asdict(p), "content_hash": compute_plan_content_hash(p)})`. Add a pin test that every attribute the doc references is in `dataclasses.fields(EvolutionPlan)`.
3. **Rewrite step 2 as evidence-first.**
   - Read the plan's `critic_verdict` and evidence digest (from the API, or a new read-only `maestro plan-evidence <id> --json` if it gets added).
   - Spot-check two or three citations against the tree instead of re-deriving everything.
   - Fall back to `git log -S<symbol> --since=<created_at> origin/main`, a lineage read across rejected, obsolete and failed rows, `version_archive`, and the effective config.
4. **D7: record the V-criterion and critic-vs-human disagreement.**
   - On REJECT, name the V-criterion and class, e.g. `[V8:A]`, and add a `close_lineage` recommendation.
   - Until the reject body accepts the new fields (today `RejectBody` is `extra="forbid"`, so they would 400), put the tag as the reason's first token so `plan_validity_report` can parse it.
   - Once D7 adds `v_criterion` / `close_lineage` to the status write, send them as fields.
   - Show the critic's verdict next to the human verdict and flag a disagreement explicitly. The `critic_vs_human` row is written by the loop at S6; the skill never writes ledgers.
5. **Replace the step-4 rationale.** New text: "reason text becomes lineage evidence; name mechanism keys (symbol, `[section] key`, flag, CLI token)."
6. **Change REQUEST_CHANGES to address the `revise` workflow.** Update the 409 guidance for when curation is off.
7. **Note that `drafted` plans never appear** on the pending surface.

---

### review-changes.md

**What it does now.** Recovers plan context (1a/1b, L13-73), determines scope (L77-94), reads the full diff and full files (L96-101), runs a stale invariant checklist (L103-109), a bug/test/leftover review (L111-127), optional gates (L129-135), and writes the per-branch ledger (L146-190).

**Mismatches**

- It has the stale checklist and the full-file reads described above.
- Step 8 (L125) requires CLAUDE.md updates for "adds/removes modules, changes CLI". That contradicts both the CLAUDE.md doc discipline and the lane rule "CLAUDE.md only in the invariant lane".
- It has no lane-rule checks.
- It does not check for observation-contract evidence (proposal 167).
- It does not police the live marker.
- When the workflow runs it at high effort, step 10 can trigger full gate runs that polish and merge-check repeat anyway.

**Edits**

1. **New args:** `--lane <json-file>` (`owned_files`, `invariant_lane: bool`, `loc_cap: 400`, `proposal`, `steps`), `--plan`, `--no-session`, `--no-gates`.
2. **Mechanical lane checks belong in a zero-LLM script,** `scripts/lane-check.py` (new). Its findings come in as concern-severity findings; the high-effort reviewer does not re-derive them. The script checks:
   - every changed path ⊆ `owned_files` plus `tests/test_plan_*.py`;
   - production LOC is at most 400, unless the lane is a pure deletion;
   - the byte delta of `audit_checks.py` is ≤ 0, and `agent.py` / `sdk.py` change only at seams (flag hunks that add a `def`);
   - no new tests land in `test_evolution.py` or `test_memory.py`;
   - `CLAUDE.md` is touched only if `invariant_lane`;
   - every file stays under `source_budget` `SPLIT_DUE`.
3. **Judgement checks stay with the LLM reviewer:**
   - the PR "names the arm it deletes";
   - a new flag is registered in `EXPERIMENTAL_FLAGS` with `review_by`, and carries a 167 observation contract (metric, window, promote/retire criterion) once 167 defines the schema;
   - a retired symbol gets its `RETIRED_CONCEPTS` entry;
   - workflow modules do not import `sdk.query` and have no approving `update_plan_status`;
   - priced nodes go through `single_use_call`;
   - new priced callers are registered (`CALL_POLICIES`, `CALLER_GROUPS`, surfaces);
   - tests under `tests/live/` carry `live` plus `tier_*`, and no non-live test reaches a real transport;
   - acceptance rows (unit, replay, live) named in the proposal step exist.
4. **Effort:** keep `review: high`. Make `xhigh` a per-lane override (b2, b3, c3, d2, W-F). `proposal-build-chain` would then need to pass per-lane `efforts`; today `SHARED` only forwards one global value.
5. **Ledger:** add a `declined` status. Today a finding the workflow's fixer validly declined disappears from the next review round and is reconciled as `fixed`, which falsifies history.

---

### polish.md

**What it does now.** Review → fix every ledger issue plus fresh bugs → run gates → update the ledger (L13-102). The workflow loops it until `issues_found_and_fixed===0 && gates_green`, at most 6 times (`plan-to-merged-pr.js` L311-323).

**Mismatches and inefficiencies**

- **A clean round always costs at least two full core-suite runs** (about 11.7k tests): round 1 fixes and runs gates, round 2 finds nothing and runs them again. Merge-check may then run a third (L332-334). With about 4 parallel chains contending for gate slots, this is the main cost driver.
- It reads full files, as described above.
- It has the stale invariants list (L25-31).
- Step 7 (L56) updates CLAUDE.md/`docs/modules.md` on any added module, which breaks the lane rule.
- Fresh suggestions that are out of lane get appended to the ledger and are then always fixed, which pulls edits outside `owned_files`.

**Edits**

1. **Gate memo.** Record `last_green_tree` (`git write-tree` after `git add -N`) in the ledger. If the tree is unchanged on the next round, skip the gates and report `gates_green: true (memo)`. The second clean round then costs one read.
2. **`--gates scoped|full`.**
   - Intermediate rounds run `maestro gate-scope` over the changed files and pytest only those test modules, plus ruff and mypy.
   - The final round, or any round with 0 fixes, runs the full suite.
   - The workflow passes `scoped` for rounds before the last.
3. **Honour `--lane` (see `review-changes`).** A fresh finding outside `owned_files` is reported as `out-of-lane` and never appended to the ledger. CLAUDE.md is edited only in an invariant lane; docs edits go to the lane that owns them.
4. **Replace the invariant list with the CLAUDE.md pointer** and remove the raw gate commands.

---

### quality-gates.md

**What it does now.**
- Runs `scripts/quality-gates.sh` scopes (all, maestro, review, sdk, browser, unit).
- Folds failing PR CI checks into the scope.
- Fixes failures (3 rounds).
- Commits and pushes (L1-149).

The workflows themselves call the script directly, not this skill. For the overhaul, the skill is the main-session gate tool.

**Mismatches**

- **There is no `live` exclusion and no live tier.**
  - H1 changes `addopts` to `-m 'not browser and not live'`, and the script inherits it.
  - But any agent that passes its own `-m` (for example `-m component`) replaces the whole expression, including `not live`, so live tests become selectable. For example, `-m component` with a stray `live` marker would run it.
  - The opt-in in `pytest_runtest_setup` is then the only fence.
- "What it does NOT do" (L134) rules out "maestro CLI", so it cannot run `plan-eval`.
- The CLAUDE.md "Environment Prerequisites" reference is broken, and the commit trailer is hard-coded.

**Edits**

1. **State the live exclusion.** Never pass a `-m` without `and not live`, and never export `MAESTRO_LIVE_LLM` in any fix-mode path. Add a doc test for this.
2. **Opt-in tokens, always report-only.** Failures in these tiers are never auto-fixed.
   - `live:S|A|B|all [repeats=N]` runs `MAESTRO_LIVE_LLM=1 scripts/live-check.sh --tier X --repeats N`.
     - It refuses under `CI` / `GITHUB_ACTIONS`.
     - It requires a dedicated key (D15) and prints the per-tier estimate (S ≈ $0.6, A $25-60, B $14-19).
     - It asks for explicit confirmation and honours `MAESTRO_LIVE_BUDGET_USD_<TIER>`.
     - It runs serially, outside `gate-slot`.
   - `plan-eval[:validator]` runs `maestro plan-eval --split test --json`. The critic validator is priced (`--budget-usd`), so it also needs confirmation.
   - Both write to `artifacts/` and emit a "Graduation evidence" block (sha, config fingerprint, model, rates with Wilson intervals, ±baseline) for the graduation PR.
3. **New skill `/wave-gate <W-x>` (thin).** It reads proposal 159's graduation table row and confirms the wave's PRs are MERGED. On `origin/main` HEAD it then runs `quality-gates unit browser check no-ci`, plus `plan-eval` and `live:<tier>` for that row. It outputs pass or miss against the pre-registered thresholds, and makes no git writes. Ticking `[x]` stays with a graduation lane. (Alternatively, extend `/graduate-proposal`, which is outside this audit group.)

---

### process-comments.md

**What it does now.** Resolves the PR and branch, loads a plan (pointer, then global fallback), selects threads (including outdated ones), overflow findings and top-level human comments, then validates, applies or declines, runs gates once, pushes, and posts terminal markers (L1-199). The doc is 35 KB, about 9k tokens, and is loaded on every monitor round (up to 10).

**Mismatches**

- **Plan fallback.** In ship-only or monitor mode in a worktree there is no folder pointer, so it picks the wrong global plan.
- **No lane fence.** AI-review suggestions such as "also update X / CLAUDE.md" get applied outside `owned_files`.
- Raw gate commands without `scripts/`, and a hard-coded trailer.
- Requests for live or replay evidence have no handling.

**Edits**

1. **New args:** `--plan <path>` or `--proposal <doc> --steps <n,m>`, and `--lane <json>`.
   - The workflow should persist the build-time plan to `<dir>/artifacts/lane-plan.md` (gitignored) and pass it in ship-only and monitor mode.
2. **Out-of-lane changes are declined.** A requested change outside `owned_files`, or a CLAUDE.md change in a non-invariant lane, gets `Declined with implementation-plan context.` plus "outside lane scope; tracked for lane <x>/follow-up".
3. **Never run `live-check` or priced `plan-eval`.** Answer evidence requests from the existing `artifacts/live/<ts>/report.json` summary, or post the out-of-scope marker.
4. **Split the doc.** Move the reply and marker reference (L153-175) into a referenced section or file that is read only when posting, so selection rounds load less.

---

### Changes needed in the workflow JS to carry these

- `plan-to-merged-pr` and `proposal-build-chain` need new lane fields: `owned_files`, `invariant_lane`, `loc_cap`, and per-lane `efforts`.
- Pass `--lane` / `--no-session` / `--plan` to the review, polish and process-comments stages.
- Run `scripts/lane-check.py` in the merge-check stage before pushing; a violation is `blocked_at_merge_check`.
- Polish round N<last passes `--gates scoped`. Merge-check relies on the gate memo when the merge was a no-op.