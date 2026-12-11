# Audit: lifecycle-ops skills vs. the plan-validity overhaul (159–168)

## Cross-cutting findings (these apply to several skills)

1. **The dev token belongs to `thomas-sodon`.** I checked with `scripts/with-env.sh gh api user`. That is the login Phase 1 adds to `operator_github_logins`. Any `gap:*` label that `/rca`, `/bug-hunt` or `/bug-fix` applies is therefore stamped with an operator actor. It would become trusted V1 fuel (class 2), which turns agent judgment into operator authority. The same goes for any `gh issue close` these skills run: per `evolution_fuel._operator_hand_close` and `_abandoned`, an operator closing an issue by hand (not via a commit) marks a door-opened gap **abandoned**.
   - Rule for every skill: apply a fuel label only on an explicit `--fuel` token that the human typed. Never apply one from a workflow agent. Never hand-close a `gap:*` issue.
2. **Duplicate "Switch to main if on a merged branch" block.** It appears in rollout (L20–32), graduate-proposal (L16–29), bug-fix (L24–37) and bug-hunt (L54–67), about 1.2k tokens each.
   - Move it into `scripts/sync-main.sh [--dry-run] [--require-clean]`, following the `preflight.sh` / `prune-branches.sh` precedent, with one pin test.
   - Each skill keeps one line that calls it. Workflow agents already skip the step (`bug-fix-backlog.js` L145).
3. **Forbidden-remedy list copied three times.** It is in bug-fix (L246–258), rca (L121–135) and bug-hunt (L224–234). The plan's S3 author prompt is to carry `plan.md`'s forbidden remedies too.
   - Give the list one owner, `maestro/prompts/forbidden_remedies.py`, alongside `prompts/plan_critic.py`.
   - Add a parity test against the four command docs, the same pattern lane a6 uses for the review rubric.
4. **Gate runs bypass `scripts/gate-slot.sh`.** merge-main (L45–54) and rollout (L104–118) run gates directly in the foreground with a 600 s timeout. That contradicts the README's gate-slot rule (L45–71). Today `plan-to-merged-pr.js` L84–85 has to override it through prompt text. Fix it in the skills so the workflow's override becomes unnecessary.
5. **Stale "CLAUDE.md rule 11".** bug-fix L256 and L360, and rca L134, cite it. CLAUDE.md has no numbered rules any more; replace with "Evolution Protocol: bugs need a failing test first".
6. **Pin tests.** Every artifact here except wtf and prune-branches is pinned by a `tests/test_<name>_command_doc.py` (graduate-proposal and bug-fix also by `test_plan_family_command_doc.py`). Each edit below has to move its pin test in the same PR.
   - Suggest one lane, **a7 "ops-skills"**, in W-A with docs and tests only, file-disjoint from a6.
   - The rollout and graduate-proposal changes that depend on 167 wait for W-E.
7. **Status vocabulary gap.** The plan moves 120 to `retired` and 114/120/136/143 to superseded notes. The Status Key (README L282–300) has `superseded` but no `retired`, so `test_proposal_status_vocabulary.py` would fail.
   - L-docs must either add `retired` or use `superseded`.
   - Until then, `/graduate-proposal 114` or `136` (both `burn-in:observing`) would plan the graduation of code the overhaul deletes.

---

## rollout.md (129 lines)

**What it does now.** Moves one proposal from `burn-in:ready` to `burn-in:observing` by writing a 7-file canary set (L88–98):
- the `maestro.production.toml` line;
- a `PROD_ONLY_CANARIES` entry;
- the `maestro.toml` tag;
- a prose criteria subsection in `docs/self-evolution.md`;
- a pin test;
- the two status carriers.

Window criteria come from the proposal's own prose (L82–86).

**Mismatches**
- **It is keyed by proposal, not by flag** (L42–51). Proposals 163 and 166 stay `partial` while their enforcement flags (`plan_workflow_enabled`, `plan_lineage_enabled`, `plan_critic_enabled`) are already due for the W-C/W-D operator flips. The skill would refuse with `error=not_in_burn_in` and block the overhaul's own operator acts.
- **Only a bool `False` → `True` flip is supported** (L76). `plan_critic_enabled` moves "shadow → enforce", which needs either a mode value or two bools. The 166 doc has to choose one; rollout needs `--value` if it is a mode.
- **One window kind.** The plan has three graduation kinds: deterministic checks graduate on **replay plus a fixed date**, the critic on a **shadow-agreement window plus a hard deletion date**, and behavioural flags on a production window. Rollout demands a production window and tripwires (L84 `window_criteria_missing`), which is wrong for deterministic checks.
- **The criteria live as prose.** The criteria subsection in `docs/self-evolution.md` duplicates what proposal 167's **observation contract** should own as data. It is also a hot shared doc that parallel rollouts would conflict on.
- **No live gate.** Nothing checks the live e2e gate before an LLM-affecting flag goes live in production.
- **No collision check with Maestro's own plans.** Under 167, Maestro may mint promote/retire plans. Rollout does not check whether a live plan or `maestro/evolve/*` PR already targets the flag.

**Edits**
- Re-key on `--flag <field>`, which becomes the required positional form.
  - Admit a flag whose owning proposal steps are `[x]` and which has an observation contract, whatever the aggregate status of the proposal.
  - Move the proposal token to `observing` only when this is its first window.
- Replace canary-set item 4 with writing an `ObservationContract` into 167's registry:

  ```
  kind: replay_date | shadow_agreement | prod_window
  window_days, metric_reader (an allowlisted CLI: plan-validity / cost-report / audit-flags)
  success, tripwire, rollback, live_rows: [A1, A4, ...], review_by
  ```

  The docs subsection shrinks to a pointer. `find_unjustified_canaries` keeps its justification.
- New gate `error=live_gate_missing`. For a flag whose contract lists `live_rows`, require `artifacts/live/<ts>/report.json` at the HEAD sha (or merge-base) with those rows passing.
  - The skill only reads the report. It never runs `scripts/live-check.sh`, because that spends money and needs the D15 key; it prints the command for the main session instead.
- New gate `error=maestro_plan_live`. Refuse when a live plan or open evolution PR names the flag, as read from the `audit-flags --json` field in the next bullet.
- Remove the manual "point at `maestro audit-flags`" prose (L55) in favour of one read: `maestro audit-flags --json` extended by 167 with:

  ```
  contract, window_start, due_at, verdict, live_plan_id, gap_issue
  ```

- Route Verify (L118) through `gate-slot.sh`.

## graduate-proposal.md (90 lines)

**What it does now.** Plans the next cutover increment, mechanisms (a)–(h) at L59–68. It explicitly scopes out collapse (L57) and has no retire path.

**Mismatches**
- **No retire path.** The plan's kill rule is "applied as a deletion lane", and 167 adds retire-after-observation. The skill cannot plan a retirement.
- **Collapse is out of scope**, but W-C/c3 and W-F need the "flag collapse".
- **Duplicates Maestro's path.** Once 167 lands, observation-due fuel leads Maestro to mint the promote or retire plan, and the human approves it (V9). Without a check, two graduation paths run side by side.
- **Not workflow-shippable.** The output plan cannot ride `plan-to-merged-pr`: the planner is only `plan` or `plan-proposal`.
- **No evidence step.** No mechanism carries graduation evidence (replay and live summary).
- **Full reads.** It reads the proposal "in full" (L36) and greps CLAUDE.md. For family members that is fine. For the umbrella 159 and the 300-line README it bloats context; read only the `[NNN]` row and the Status Key.

**Edits**
- Add a gate that runs first, `error=maestro_owns_graduation`:
  - If the flag has a contract and `audit-flags --json` shows `observation-due` fuel or a `live_plan_id`, stop and point to the dashboard plan.
  - The skill stays the path for legacy flags with no contract, and for an explicit `--override` that the human types; record the override in the plan.
- Add `--retire` (mechanisms that invert (a)–(h), plus deleting the on-path and adding a `RETIRED_CONCEPTS` entry) and `--collapse` (`off_path_symbol` and manifest removal). Also: `superseded`/`retired` proposals are refused.
- Add mechanism **(i)**, evidence:
  - a `plan-eval --split test --json` summary for validators;
  - the `live-check --summary` for `live_rows`;
  - the contract verdict.

  These go into a `## Graduation evidence` section that `/create-pr` embeds.
- Make `--dry-run` output usable as `plan_text` for `plan-to-merged-pr`, and document that in the workflows README.

## wtf.md (51 lines) and scripts/wtf.py

**What it does now.** `wtf.py` parses `cost_samples.jsonl`, `usage.jsonl`, `task_history.jsonl`, `evolution_plans.jsonl`, `gate_activations.jsonl`, `audit_history.jsonl`, `deed_ledger.jsonl`, `journal.jsonl` and `events.jsonl` by hand. The skill adds `gh` lists of owned PRs.

**Mismatches**
- It re-implements `cost-report` (spend by caller) and what `plan-validity` will report (plan fates).
- It has no `run_label` breakdown, so it cannot separate mint-run nodes or abstain-vs-KEEP spend per run.
- It has no V-tag refusal counts, no `drafted` count, no refresh triggers (OVERLAP / AGE / FEEDBACK, priced vs. $0), and no fuel-class mix.
- L42 asks for the "stage", but the stage model is retired (`_EVOLUTIONARY_STAGE` in `RETIRED_CONCEPTS`), and contemplation is paused.
- It does not flag that spend before T0 is under-booked by about 30% (estimated rows, and the 1-hour cache-write rate).

**Edits**
- Step 1 composes the shipped read surfaces: `maestro cost-report --json --since` (grouped by caller and `run_label`), `maestro plan-validity --since --json`, `maestro pr-owed-act`, `maestro audit-flags --json`.
- Keep `wtf.py` only for iteration and journal mix, and mark it "fallback until 160 lands".
- Replace "What it thinks it's doing" with:
  - open `gap:*` issues by fuel class;
  - live mints against the cap of 2;
  - `drafted` holds;
  - the next refresh triggers.
- Add a "metering epoch" banner (before or after T0).
- Add a pin test, since none exists.

## bug-fix.md (473 lines, about 10k tokens; every `bug-fix-backlog` triage agent loads it)

**Mismatches**
- **Fuel-owned issues are not skipped.** Neither auto-pick (L173–181) nor the targeted path skips `gap:*` issues. A human fix then races Maestro's mint on the same gap.
- **The close path (L292–299) runs `gh issue close` with the operator token.** On a door-opened gap that reads as an operator abandoning it, not as "already fixed".
- **No dedupe against Maestro's own work.** It does not check live Maestro plans or `maestro/evolve/*` PRs that cite the issue.
- **Unused coordination text in lanes.** The progress-file and race sections (L39–111, L400–460) are about 45% of the file. `bug-fix-backlog` lanes, which own their issues exclusively and run `--dry-run`, never use them.

**Edits**
- Add a skip rule `gap_owned`: silent in auto-pick, `error=fuel_owned_by_maestro` on the targeted path unless the human passes `--take-from-maestro`.
- Close path on a `gap:*` issue: refuse and recommend letting the evolution closer act, or closing via the fixing commit.
- Add `--route maestro`, which the human types: instead of a plan, comment the triage evidence in S1 `ConcernFrame` shape and apply `gap:maestro` (an operator actor, by design). This makes human triage feed V1 deliberately and never implicitly.
- Move claim and race handling into `scripts/bugfix_claim.py` (atomic claim / re-check / release) and leave a 10-line contract in the doc.
- Add a `--lane` mode that skips the claim file entirely.
- Fix "rule 11".

## rca.md (229 lines)

**Mismatches**
- Step 7 (L70–73) looks for the crash milestone and `audit_observation` in `journal.jsonl`. Both are written through `record_event` and live in `events.jsonl` (journal-over-logs).
- **Mint-workflow evidence is missing:**
  - the `workflow_run` event and `run_label`;
  - the `gate_activations` V-tag row;
  - the H2 sidecar header (`identity_slab_present`, `setting_sources`, `untrusted_input`).
- Step 6 parses SDK logs by hand. That bypasses the transcript-reader chokepoint; use `logs.py` / `maestro tool-surface-audit`.
- **No exclusion for designed outcomes.** The transient list (L59–64) does not exclude typed workflow halts (`BUDGET`, `CALLS`, `THROTTLE`), `drafted` holds, or `[invalid:V<n>]` / `[stale:*]` obsoletes. Those are designed refusals, not incidents.
- **No route to fuel.** Labels are only `rca` and `bug` (L113).

**Edits**
- Repoint step 7 to `events.jsonl` plus `gate_activations.jsonl`, and add the evidence rows above.
- Add an opt-in `--fuel` (human-typed) that adds `--label gap:maestro`. It is refused when the root cause is "unidentified" (S1 would answer `needs_human` and burn a `max_plans_per_gap` slot) or when the incident is a designed refusal.
- Add a `## Gap frame` block to the template (observable; nouns: symbols, config keys, flags, paths; stated remedy) so S1 parses it at $0.

## bug-hunt.md (251 lines)

**Mismatches**
- L34 excludes "stage descriptions", a retired concept.
- **It would hunt code the overhaul deletes:**
  - `submit_for_review` arms, `plan_grounding.py`, `generation_gate.py`;
  - `select_curation_target` and the curator cadence;
  - the `_cli_grounding_verdict` family.
- **The hot-path ranking (L90) predates the overhaul** and does not include `plan_workflow` / `workflow.py`.
- **The new invariants are not hunted:**
  - workflow modules never import `sdk.query`;
  - no approving `update_plan_status` call from workflow code;
  - `plan_refresh` is the sole caller of `refine_plan`;
  - `workflow_node` taint re-fencing;
  - no new code in `audit_checks.py`;
  - `tests/live` items without the `live` marker, or `addopts` that does not deselect it.

**Edits**
- Add a skip rule `slated_for_deletion:<NNN>`: grep the symbol in the deletion tables of `docs/proposals/core/1{59..68}-*.md` rather than reading the documents.
- Add the six new invariant checks under `architecture`.
- Dedupe step 8 also against open `gap:*` issues and live plans.
- Never apply fuel labels: bug-hunt findings are detector-like, not operator triage.

## fix-inconsistencies.md (118 lines): the most stale

**Mismatches**
- It reads a CLAUDE.md `### Core Modules` table (L16–23) and `## CLI Usage` (L28). Both now live in `docs/modules.md` and `docs/cli.md`.
- The `cli` category greps Click's `@cli.command(` (L27), but `cli.py` uses argparse `add_parser`.
- The `caps` examples (L45) do not exist in CLAUDE.md, whose document discipline forbids restating constants.
- `links` says `path:line` references are fine (L56–58), but `test_no_line_citations_in_docs.py` bans them in proposal docs.
- `literals` names `StageName` (L65), which is retired.
- Trivial fixes may auto-edit CLAUDE.md (L32, L40), which breaks the lane rule "CLAUDE.md edits only in the invariant-owning lane".

**Edits**
- Retarget categories to `docs/modules.md` / `docs/cli.md`.
- Derive the CLI surface from `reality_inventory.read_shipped_cli_surface` (or `_shipped_cli_surface`); this catches the `measure-*` → `plan-validity` fold.
- Turn `caps` into "`docs/` versus code".
- Make `path:line` in proposal docs a drift case.
- Drop `StageName`.
- Add new categories:
  - `retired`: `RETIRED_CONCEPTS` names in `docs/` and `.claude/` (the test covers only `maestro/`);
  - `commands`: symbols, CLIs and scripts cited by `.claude/commands/*.md` and `.claude/workflows/*.js` that do not resolve;
  - `flags`: past `review_by` dates, and missing overlay tags.
- Every CLAUDE.md edit becomes needs-confirmation.

## create-pr.md (103 lines)

**Mismatches**
- **The body template (L79–91) has no slot for:**
  - the proposal step ids;
  - the arm the PR deletes ("each PR that adds a mechanism names the arm it deletes");
  - the replay or live summary;
  - the observation contract;
  - the merged-plan refusals the plan says each PR publishes.
- **`Fixes #N` is unchecked for fuel issues.** It is added on a `gap:*` issue with no check for a live Maestro plan on the same gap, so two paths race to the same fix.

**Edits**
- Add an optional `--evidence <file>` (repeatable) and `--proposal NNN --steps 163.2,163.3`, plus a "Deletes:" line.
- Render a `## Graduation evidence` section only from files the main session passes, for example `artifacts/live/<ts>/report.json` → its summary and `plan-eval --json`.
- Never run `plan-eval` or `live-check` from this skill.
- In `plan-to-merged-pr`, map `pr_note` and `evidence` to these flags.
- Step 7: warn when the issue carries `gap:*` and Maestro has a live plan for it.

## commit-push.md, merge-main.md, prune-branches.md

**commit-push**
- Nothing in it conflicts with the overhaul.
- Optionally warn when the staged diff touches `.claude/commands/*.md` without the matching pin test, or touches CLAUDE.md.

**merge-main**
- Route gates through `gate-slot.sh` (or `gate`), backgrounded and log-monitored. L52's "never `run_in_background`" contradicts the README.
- The proposal-branch rule (L86) maps `feat/<NNN>-…` to the newest `proposal-<NNN>-*.md`. With parallel lanes of one proposal (163's c1/c2/c3), that picks another lane's plan.
  - Match the lane plan by branch key (`feat/<n>-<key>-<date>`), or record a branch → plan map when the build chain writes plans.

**prune-branches**
- Lane worktrees (`ovh-<key>`) keep their branches protected forever.
- Add `--worktrees`: list clean worktrees whose branch is `[gone]` and merged, and remove them only after human confirmation.
- Warn against pruning mid-wave: a deleted local base branch breaks `bases` when a chain resumes with `resumeFromRunId`.

---

## Token and context notes for agents

- Workflow agents run fresh sessions. Each pays CLAUDE.md (about 13k tokens) plus the skill text.
- Biggest savings:
  - bug-fix triage agents: about 4.5k tokens of claim/race text they never use;
  - the shared sync-main block: about 1.2k tokens per skill;
  - rollout and graduate-proposal: read only the README row and Status Key, not the whole README.
- Every 167-dependent check reads **one** surface, `maestro audit-flags --json`, instead of each skill grepping manifests, the TOML files and the proposals itself.