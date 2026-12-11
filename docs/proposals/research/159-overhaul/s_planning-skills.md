# Audit: planning skills (plan, plan-proposal, propose, update-proposals, impl, backlog)

Line ranges refer to `/home/maestro/maestro.dev/.claude/commands/*.md`. The overhaul plan cites proposal 167 ("promote or retire-after-observation sections", the W-E row), but the plan file has no section with that content. The observation-contract fields proposed below are therefore my inference from the W-E row, not a copied spec.

## Cross-cutting findings (all six)

1. **Duplicated boilerplate costs tokens in every fresh stage.** The "Switch to main" block (~20 lines) appears in plan.md L14-29, plan-proposal.md L9-22 and update-proposals.md L10-23, and impl.md has its own variant. The "Record the plan pointer" block appears in plan.md L126-137, plan-proposal.md L165-178 and backlog.md L147-158.
   - Skill sizes: impl.md is 49 KB (~12k tokens), plan-proposal.md 35 KB, plan.md 26 KB.
   - Every lane loads plan-proposal plus impl, so ~20k tokens of skill text per lane, most of it unreachable in workflow mode (auto-pick, auto-reconcile, branch-suffix rules).
   - **Edit:** move both blocks into `scripts/refresh-main.sh` and `scripts/record-plan-pointer.sh`. The pointer script should take `flock`: today the tmp+rename read-modify-write loses updates when parallel lanes write at once. Each skill keeps a one-line call.
2. **Gate commands contradict the workflow.**
   - impl.md L145-168 hard-codes `gate-lease`, runs in the foreground with a 600000 ms timeout, and forbids background runs. `plan-to-merged-pr.js` `GATES` has to override that ("these override any skill instruction…").
   - plan.md L118-121 and plan-proposal.md L138-141 leave `scripts/` out of the ruff/mypy targets, but CLAUDE.md includes it.
   - **Edit:** one shared gate paragraph: run through `${GATE:-scripts/gate-slot.sh}`, run long jobs in the background and monitor the log, and use the targets `maestro/ tests/ scripts/`.
3. **No live, replay or deferred acceptance class.** Under the new structure, Acceptance rows name unit tests plus `plan-eval` replay rows plus live rows (A1…B9, k/n). impl.md L166 and L182 say "each criterion must be demonstrably met". A lane agent will then either stop or try `live-check.sh`, which spends money and needs a dedicated credential.
   - **Edit:** every skill sorts Acceptance rows into three classes:
     - `unit`: must be green in the lane;
     - `replay`: main-session gate, `maestro plan-eval`;
     - `live`: main-session gate, `scripts/live-check.sh --tier`.
   - Lanes run `unit` only, never run `tests/live` or `-m live`, and report the other two as `deferred_to_gate: [...]`.
4. **Stale concepts.**
   - impl.md L104 "stage model integrity". CLAUDE.md no longer mentions stages (proposal 148 retired the concept). Replace it with the plan's per-PR invariant checklist: session attachment, no approval path, fail-loud, mem_fs/fake seam, SPLIT_BUDGET.
   - The `income/` category in plan-proposal.md L28/35-39, update-proposals.md L6 and propose.md L10. That folder no longer exists, and the README decision tree now has 8 rules, not "nine" (propose.md L98).
   - The service-offering flavor (plan-proposal.md L36-40, 74-84, 146-155) is part of the retired revenue lineage. Delete it.
5. **No lane-mode contract.** The plan's concern string carries proposal number, steps, owned files, acceptance rows, and "do not edit outside this list". The skills take free prose, and `plan-to-merged-pr.js` L231 has to say "Plan exactly this scope… whatever the skill would pick by default". That fights plan-proposal.md L7, which tells the skill to choose its own increment.
   - **Edit:** add the same structured flags to `/plan-proposal` and `/impl`: `--steps=163.1,163.2 --owned=<csv> --lane=<key> --bases=<csv> --no-reconcile --no-switch`.
   - Add `steps` and `owned_files` lane fields to `proposal-build-chain` and pass them through as these flags.

## /propose (propose.md)

**What it does now.** It mines production data (L13-44), builds a whack-a-mole ledger (L46-54), reads the code (L55-62), checks overlap and the honesty valve (L64-74), designs the remedy (L76-93) and writes **one** doc with **one** README row (L95-109). It never edits existing proposals (L123).

**Can it author a family? No.**
- **Number reuse bug (confirmed).** L97 sets NNN = max over filenames and README tables. Today that max is 155, so it would mint **156**, a removed number the plan says must not be reused (150, 152–154, 156–158). Fix:
  - add a "Reserved/removed numbers" line to `docs/proposals/README.md` § "How to pick the number" and have the skill read it;
  - or also take the max over `git log --diff-filter=D --name-only -- docs/proposals`.
- **Add `--family` mode.**
  - Write the umbrella (status `proposed`, no code steps; it holds Context, V-table, metrics/kill, graduation table, lane DAG) plus children numbered consecutively.
  - Each child gets the README row.
  - Allow the one bounded edit to existing docs: a `> Superseded by NNN` banner plus README status `superseded` (needed for 114/120/136/143). L68-70 and L123 forbid this today.
- **Step shape.** L104 says "Acceptance: one testable invariant" and "Depends on: step numbers". Replace with:
  - **Files**: owned, with `(new)` marked;
  - **Depends on**: `none | 3 | 160.3`;
  - **Acceptance**: unit test path plus `replay:` row plus `live:` row, each tagged with its class;
  - **Deletes**: the arm this step retires (plan rule "each mechanism names the arm it deletes");
  - **LOC**: ≤400;
  - **Observation** (flagged steps only, per 167): metric/sensor, window, promote criterion, retire criterion, hard date.
  - Mirror these fields in `TEMPLATE.md` L57-80, where `tests/test_template_names_flag_lifecycle.py` already pins template text.
- **Rollback posture.** L83 makes "flag by default" the rule. That contradicts no-flag replacements such as `plan_refresh`. Change it to: flag only for risky behaviour, registered in `EXPERIMENTAL_FLAGS` with `review_by`, in the same lane.
- **Lane-rule lint before writing:** hot-file thin wiring only, nothing new in `audit_checks.py`, new tests in new `tests/test_plan_*.py` modules, no two same-wave lanes owning one file, cross-doc dependencies resolve to existing steps and form an acyclic graph.
- **Verify (L113).** Add `test_proposal_status_vocabulary.py` and `test_proposals_filename.py`.
- **Evidence (L32-44).** Stale entries:
  - "crash milestones in `journal.jsonl`": template rows now go to `events.jsonl`;
  - `self_model`, `predictions` and `question_resolutions` stores tie to contemplation, which is paused.

  Prefer the shipped readers (`maestro plan-validity --json`, `cost-report --json`, `pr-lap-ledger`) over ad-hoc one-liners. The plan folds `measure-*` into `plan-validity`.

## /plan-proposal (plan-proposal.md)

**What it does now.** Switches to main, resolves the doc, auto-picks from Recommended Order (L43-59), verifies by reading **every `Affects` file in full** (L67), reconciles checkboxes and the README (L86-116), runs Explore (L118-122) and writes `proposal-NNN-<slug>.md` (L128).

**Mismatches:**
- **Context bloat.** L67 makes it read every `Affects` file in full. For children that list `evolution.py`, `agent.py` or `audit_checks.py` (317 KB) that is ruinous. **Edit:** in lane mode, read only the in-scope steps plus `--owned` files, and grep cited symbols with targeted reads. Skip Explore unless the lane owns more than 3 files.
- **Cross-doc deps.** L71 checks *proposal-level* README status and "includes the prerequisite work" if unshipped.
  - With stacked `bases`, that re-plans the base lane's work. With `160.3` it misreads.
  - **Edit:** resolve `NNN.M` by grepping only that step line in that doc, then verify its symbols in the **current tree, bases included**. Work present on bases counts as landed. Today that rule lives only in the workflow's `STACK` prompt, which the impl stage does not receive.
- **Write races between parallel lanes.**
  - The L86-116 reconcile edits the proposal doc and README. Parallel lanes of the same family then collide in `README.md`, and the plan says the main session ticks `[x]` after its gate. **Edit:** skip reconcile under `--no-reconcile` (the workflow default).
  - L128's output name collides when two lanes of one proposal run in parallel (e.g. 163's c1 lanes). **Edit:** name it `proposal-NNN-<lane>-<slug>.md`.
- **The "never mention the proposal" rule (L5, L129)** loses the traceability the main session needs. Allow one `Lane: 163.2–163.3 (c1b)` metadata line in lane mode.
- **New sections in the output plan:**
  - **Owned files**: anything else is out of scope, a hard rule;
  - **Acceptance mapping**: unit, replay or live;
  - **Deleted arm**;
  - **New-module/SPLIT_BUDGET note**;
  - **Flag registration**.
- **Umbrella guard.** `/plan-proposal 159` should stop with `error=umbrella_no_code_steps` and list the children.
- **The auto-picker (L43-59)** reads a stale Recommended Order (#010 Stage Transition, etc.) that does not list 159-168. It is irrelevant for lanes but should be rewritten or retired.

## /impl (impl.md)

**What it does now.** Resolves the plan via the pointer or proposal-mode first `[ ]` step (L11-54), auto-reconciles via `/update-proposals` (L56-69), reviews drift (L90-104), branches (L120-131), implements, gates (L133-170).

**Mismatches:**
- **Plan resolution.** The workflow passes the plan inline and invokes `/impl` with no args. L19-22 then resolves the cwd pointer or the *global* most-recent plan. With `plan_text` (bug-fix-backlog) no pointer exists, so it picks a random plan, and only the prompt's "ignore any other plan" saves it.
  - **Edit:** accept `--plan=<abs path>` or `--inline`.
  - **Workflow edit:** pass the path the planner returned.
- **Dependency check (L50, L102)** treats an unmerged base as a blocker, so every stacked lane fails. Apply the same tree-based and bases-aware rule as `/plan-proposal`.
- **Owned files and the new-module rule.**
  - L139 tells it to update CLAUDE.md and `docs/modules.md` whenever a module is added. That conflicts with "CLAUDE.md edits only in the invariant lane".
  - `tests/test_module_doc_coverage.py` forces a `docs/modules.md` row for every new module, so parallel lanes all touch that file. Define it as a shared *append-row* file, inserted alphabetically, with conflicts resolved by the merge check.
  - **Edit:** under `--owned`, refuse edits outside the list plus that one allowance. Check the new module stays under `SPLIT_BUDGET`, nothing goes into `audit_checks.py`, hot files get wiring only, and new tests go in new modules. Report the lane's production LOC against 400.
- **Lane mode** skips proposal mode, auto-reconcile (L56-69), branch creation and the unique suffix (L71-131). Gate it behind `--lane` at the top of the file, or ship a slim `/impl-lane` skill of ~5 KB.
- L104 stale stage reference and the gate contradiction: see cross-cutting items 2 and 4.

## /plan (plan.md)

**What it does now.** Reads the concern: observable, nouns, shape, remedy (L31-47). Routing valves (L49-57). First-hand grounding (L59-69). Scope to one increment of ≤7 steps (L77-84). Forbidden remedies (L86-95). Writes the plan (L97-124).

**Should it share V1–V9 with the mint workflow? Yes, for the applicable subset, from one source.**
- Its S1 framing (observable, nouns, shape, stated remedy) is already identical to `ConcernFrame`. Make it a named "Concern frame" so the parity is explicit.
- **Add a "Validity checklist" pass before writing:**

  | Criterion | Applies to /plan as |
  |---|---|
  | V3 lineage | `gh pr list --state closed --search <noun>` and the rejected-plan ledger, on the overlap check |
  | V4 targets | An **Edits** table `{path, symbol, mode: modify\|create}`, every entry resolved |
  | V5 shape | Lane budget; no flag flip unless the concern names it |
  | V6 | Each criterion has a `verify_ref` (test path, symbol or shipped command) |
  | V7 | A typed no-plan outcome: add `error=already_shipped` with an L1 citation |
  | V8 | Run the lenses as a cheap checklist (below) |
  | V1, V2, V9 | Not applicable (loop-only; V9 is the human PR review) |

- **The V8 lenses:**
  - **L1** `git log -S<noun>` for *every* shape (today only bug-shaped, L64);
  - **L5** direction: proposals README rows plus CLAUDE.md lines by noun;
  - **L6** open PRs and live plans, promoted from an optional addendum (L152) to a check.
- **Single owner.** The rubric text lives in `maestro/prompts/plan_critic.py` (the a6 lane). Expose it as a docs anchor, e.g. `docs/self-evolution.md#plan-validity-checklist`, rendered from that module and parity-tested. `/plan`, `/plan-proposal`, `/propose` (per step) and `review-plan.md` then cite the anchor instead of carrying copies.
  - This also fixes `review-plan.md` L90/108/165-175, which still references `detect_restatement`, `reflect()` and the stage model.
  - Each skill reads only the ~40-line checklist.
- L65 "Read the CLAUDE.md sections" duplicates context, because CLAUDE.md is already loaded. Say "consult", not "read".

## /update-proposals (update-proposals.md)

**What it does now.** Covers five drift axes (L32-53), runs per proposal serially (L55-67), reconciles the README (L69-80).

**Mismatches:**
- **No guard for `superseded`.** Status re-derivation (L42-51) would flip superseded 114/143 back to `burn-in` or `shipped` from code presence. **Edit:** skip status derivation for `superseded` docs.
- **Dependency drift (L53)** is proposal-granular. Add step-granular `NNN.M` resolution and soften a step only when *that* step is `[x]`.
- **Scope.** Add `--family=159`: the umbrella plus the children listed in its table. A bare run walks ~100 docs in one context. Use one fresh subagent per proposal, with the main agent applying edits serially.
- **Who may call it.** It is the only tick path for the main session after a wave gate, so it should accept `--steps=163.1,163.2 --gate-evidence=<report path>` to flip exactly those boxes. Forbid calls from lanes (see `/impl --no-reconcile`).
- **Future.** When 167 lands, burn-in substates should come from observation-contract state, not prose matching (L48).

## /backlog (backlog.md)

**What it does now.** Takes the oldest open issue and either closes it (two triggers) or writes a `fix-NNN` plan (L19-145).

**Mismatches:**
- **Fuel collision.** The skip labels (L33) omit `gap:*` and `maestro:gate`. Once `operator_github_logins` is set, Thomas's `gap:maestro` issues are Maestro's mint fuel and `evolution_fuel` owns their comments and closes. `/backlog` could then close them (trigger A) or human-plan them, duplicating a mint. **Edit:** add `gap:*` and `maestro:gate` to the skip list.
- **Lane collision.** Skip, or flag, an issue whose cited files are owned by an in-flight lane: read open PRs' files, or an `--owned-by-wave=<csv>` arg.
- **Shared rules.** Apply the shared validity checklist and acceptance classes to its plan output. Otherwise it is peripheral to the overhaul: mid-wave regressions go through `bug-fix-backlog` → `/bug-fix`, not `/backlog`.

## New skill recommended: `/plan-wave <wave>` (read-only)

This skill reads only the umbrella's (159) lane-DAG row for the wave plus the in-scope child step lines, never full docs. It emits:
- `proposal-build-chain` args, one per parallel chain: `{key, dir: <root>/ovh-<key>, branch: feat/<n>-<key>-<date>, bases, number, steps, owned_files, concern}`;
- the self-contained concern string;
- efforts, with `review: 'xhigh'` for b2, b3, c3, d2 and W-F lanes;
- the wave's main-session gate commands (`plan-eval …`, `live-check.sh --tier …`).

It also lints:
- file-ownership disjointness within the wave;
- hot-file stacking;
- no more than ~4 chains (`measure_gate_slots`).

This keeps the main session's context to one table per wave, where today it reads ten docs.