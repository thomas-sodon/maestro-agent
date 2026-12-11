# Dev workflows & skills optimized for the overhaul

## Bootstrapping order

The tooling has to change before the overhaul lanes use it, so add a pre-wave **W-0** with two file-disjoint chains. Both are built with today's engine. Launch each with `plan-to-merged-pr {concern, planner:'plan'}`, or with `plan_text` written by the main session. No proposal doc exists for this work yet, so `/plan-proposal` cannot run.

- Do not edit `.claude/workflows/*.js` while any chain is running. A run resumed with `resumeFromRunId` after the script changed can replay stale cache entries.
- W-A lanes start only after W-0 has merged.
- Skill edits that need `plan-eval` / `live-check` / proposal 167 surfaces ride the lane that ships those surfaces, or a lane after it.

| Lane | Wave | Owns |
|---|---|---|
| **t0** engine | W-0 | `.claude/workflows/{plan-to-merged-pr,proposal-build-chain,bug-fix-backlog}.js`, `.claude/workflows/README.md` |
| **t1** skill hygiene | W-0 | `.claude/commands/{plan-proposal,impl,review-changes,polish,process-comments,quality-gates,propose,bug-fix,backlog,rca,merge-main}.md` + their `tests/test_*_command_doc.py` pins |
| **a1** L-docs | W-A | `docs/proposals/TEMPLATE.md`, README (reserved numbers), 159–168 |
| **a6** rubric owner | W-A | `maestro/prompts/plan_critic.py`, `review-plan(s).md`, parity test |
| **a7** gate tokens | W-A, after a2 and a4 | `quality-gates.md`, `create-pr.md`, `wtf.md` |
| e2-tools | W-E | `rollout.md`, `graduate-proposal.md` |
| f-tools | W-F | `bug-hunt.md`, `fix-inconsistencies.md` |

---

## P0: t0, the engine (extend, don't add)

### `proposal-build-chain.js` (47 lines)

**What it does now**
- Lanes run one after another (L22–46) and the chain breaks at the first lane that does not push.
- Lane fields are `{key, dir, branch, bases, proposal, number, concern}` (L11).
- `efforts` is only passed at the chain level (L18).

**Edits**
1. Accept `chains: [{key, lanes}]` and keep `lanes` as the single-chain form. Run `parallel(chains.map(runChain))` with each chain serial inside it. This keeps the nesting at 2 levels, the same as today. Wrap each chain in try/catch. Add `max_parallel` (default 4, per plan §5).
2. New lane fields:
   - `steps`, `owned_files`, `shared_append` (default `['docs/modules.md','docs/proposals/README.md']`), `acceptance`, `deletes`, `title`, `efforts` (merged over the shared values), `loc_cap: 400`, `invariant_lane: false`, `gate_rows`.
3. Pre-flight checks in JS, refusing to start on failure:
   - keys, dirs and branches are unique;
   - `owned_files` are disjoint across chains, with glob-prefix overlap counted and `shared_append` excluded;
   - each `bases` entry is an earlier lane in the same chain;
   - each `dir` is outside the repo.
4. Build the concern string from the structured fields in code (proposal, steps, owned, shared-append, acceptance, deletes, "an edit outside this list is a blocker to report") instead of hand-writing it.
5. Add `dry_run: true`. It validates and returns the concern strings and the `ship_queue` without spawning agents, at $0.
6. Return `{lanes, ship_queue:[{key,branch,dir,title,after,gate_rows}], not_started}`.
7. Add `rebuild_from: <key>`. It salts the prompts of that lane and every later one, so a re-planned step misses the cache.

**Acceptance**
- `dry_run` on the W-A lane table shows the a2/a4 `cli.py` collision unless a4 stacks on a2.
- A deliberate overlap is refused.
- `ship_queue` lists the lanes in merge order.

### `plan-to-merged-pr.js` (471 lines)

**1. `GATES` (L85).** Append the live rule:
> never set `MAESTRO_LIVE_LLM`, never pass a `-m` selecting `live`/`tier_*`, never run `scripts/live-check.sh` or `tests/live` — main-session only; real-model needs become SDKMock/fake-seam tests.

Today `addopts` (pyproject L128) only deselects `browser`.

**2. New `LANE` block** for the impl, fix, polish, merge-check and process-comments stages, used when `owned_files` is set:
- edit only owned files; append rows only to the shared files, and on conflict keep the union of both sides;
- edit CLAUDE.md only when `invariant_lane`, otherwise report the change as `doc_debt`;
- put new tests in new `tests/test_plan_*.py` files;
- add nothing to `audit_checks.py`.

**3. Plan stage (L231).** In lane mode, pass:
- `/plan-proposal "<n> --steps=… --owned=… --lane=<key> --no-reconcile --no-switch"`;
- write the plan to `~/.claude/plans/lane-<key>.md` and do not touch `last-plan-by-folder.json`. The pointer is read-modify-written and keyed by cwd, so parallel lanes would race on it.

**4. Review loop (L272–308).**
- Pass the plan by path, not pasted text. Pass `--no-session` so `/review-changes` skips 1a/1b, which would otherwise read the orchestrator's transcript.
- Keep only the previous round's findings plus a running `declined` list, not the whole `history` JSON.
- Give the fixer the plan path.
- When round 1 has nits but no defects, forward the nits to polish and stop. Today L290 spends one extra priced review.
- Add `criteria:[{id,status:met|unmet|deferred_to_gate|na}]` to `REVIEW_SCHEMA`. `unmet` blocks. `deferred_to_gate` rows flow to `ship_queue.gate_rows`.
- Frame the review with an `umbrella` arg (159's Lane rules, V1–V9 and Invariant checklist only) plus the in-scope step sections, not the whole proposal.

**5. Polish (L311–323).**
- Lanes default to `max_polish: 3`.
- Every round except the last passes `--gates scoped`; see t1 polish.

**6. Merge-check (L327–356).**
- `MERGE_CHECK_SCHEMA` gains these verbatim facts: `changed_files` (`git diff --name-only origin/<lastbase|main>...HEAD`), `numstat`, and the added `*_enabled` keys.
- The JS decides and returns `blocked_at_ownership`, `blocked_at_loc` or `blocked_at_flag_registry` before the push. The LLM reports facts; the script judges them.

**7. Ship-only.**
- Add `evidence:[{label,path}]` and `requires_evidence`. With `requires_evidence` set and evidence missing, return `blocked_at_evidence` before `create-pr` or `ready`, because Mergify merges any PR that is ready.
- The PR body gains "Deletes:", "Owned files" and "Graduation evidence" sections.

**8. Monitor-only.** Refuse `args.pr` when the head branch is `maestro/evolve/*`, since Tend owns those branches. Today nothing guards this.

**9. Trailers.** The default trailer (L57) is generic, so overhaul invocations must pass `commit_trailers`. Document this in the README; no code change.

**Acceptance**
- The t0 PR itself runs through the old engine.
- After merge, a W-0 smoke run (`proposal-build-chain {dry_run}` → one real docs lane, a1) returns `pushed`.
- A seeded out-of-lane edit returns `blocked_at_ownership`.

### `bug-fix-backlog.js` (344 lines)

1. Import `NO_STASH`; it is absent today, and the reproducer's before/after check is the risky path.
2. `ROOT` defaults to `.claude/worktrees` inside the repo (L21). Require `root`, or default it outside the repo.
3. Add `frozen_files: {path: laneKey}`. A triage plan that touches a frozen file goes to `needs_human`, or stacks via `stack_on`.
4. The triage and close prompts say never add or remove `gap:*` labels. Issues already carrying `gap:*` or `maestro:gate` are reported as `skipped: gap_fuel`. The `gh` token on this host is **thomas-sodon** (verified), which becomes the operator login in W-B.
5. Add the live rule. A reproduction of a live-suite failure is a replay through SDKMock from `evidence_path`.

### `README.md`

Add these sections: "Wave orchestration" (`chains`, the lane fields, the pre-flight checks, `dry_run`, `ship_queue`, `rebuild_from`), "Gate evidence (main-session only)", "Shared append-only docs", and "Label/identity hygiene".

Replace the free-text lane example (L135–150) with the structured lane, and add the new statuses to L152–159.

---

## P0: t1, skill hygiene (parallel with t0)

- **Stale concepts.**
  - `review-changes.md` L104/L107, `polish.md` L26/L29 and `impl.md` L104: remove the stage model and the purpose-hypothesis cap, and replace them with "grep CLAUDE.md invariant lines for this diff's nouns".
  - `plan-proposal.md` L28/37/78/90: remove `income/` and the service offering (that folder no longer exists).
  - `bug-fix.md` L360, `rca.md` L134 and `quality-gates.md` L102: replace "rule 11" with "Evolution Protocol: failing test first".
  - `rca.md` L70: point at `events.jsonl` instead of `journal.jsonl`.
  - `propose.md` L35: crash milestones are in `events.jsonl`.
- **Lane mode.**
  - `/plan-proposal`, `/impl`, `/review-changes`, `/polish` and `/process-comments` accept `--plan <path>`, `--no-session`, `--lane <json|key>`, `--owned`, `--steps NNN.M` and `--no-reconcile`.
  - In lane mode they read only the in-scope steps and the owned files. Files over about 40 KB are read as hunks ±60 lines plus the enclosing symbol, not "in full" (plan-proposal L67, review-changes step 4, polish step 3).
  - Under `--no-reconcile`, skip the reconcile pass (plan-proposal L86–116). Ticking boxes stays with the main session after the gate.
  - Resolve `NNN.M` dependencies against the current tree with the bases merged in.
- **No CLAUDE.md edits outside the invariant lane.** `polish.md` L56, `review-changes.md` L125 and `impl.md` L139 add "only when the lane is the invariant lane, else report as `doc_debt`". `docs/modules.md` stays required, because `test_module_doc_coverage` forces it, and becomes an append-only shared file.
- **Gates.**
  - Every skill runs gates as `${GATE:-scripts/gate-slot.sh} scripts/quality-gates.sh <scope>`, in the background with the log monitored, and with `scripts/` in its ruff/mypy targets.
  - `polish` adds a gate memo: skip the gates when `git write-tree` is unchanged since the last green round. It also takes `--gates scoped|full`, where scoped uses the shipped `gate-scope`.
- **Trailers.** "Use the trailers given in args, else session attribution." Today they are hard-coded in commit-push, create-pr, quality-gates and process-comments.
- **Ledger.** Add a `declined` status to the review ledger, so validly declined findings are no longer reconciled as `fixed`.
- **Fuel hygiene.**
  - `bug-fix` and `backlog` skip `gap:*` and `maestro:gate` issues.
  - `bug-fix` refuses `gh issue close` on a `gap:*` issue, because an operator hand-close reads as the gap being abandoned.
  - `rca` gets an opt-in `--fuel` flag, typed by the human only.
- **`/propose`.**
  - L97 takes the max over the README tables, but the removed numbers 150, 152–154 and 156–158 are absent from them (verified), so it would mint 156. Also take the max over `git log --diff-filter=D` (a1 adds a reserved-numbers line).
  - Add `--family` (an umbrella plus consecutive children, and `> Superseded by` banners).
- **`merge-main`.** L86–88 maps `feat/<NNN>-…` to the newest proposal plan; key on the lane branch instead.
- **Shared blocks.** Move the shared switch-to-main and pointer blocks into `scripts/sync-main.sh` and a `flock`ed `scripts/record-plan-pointer.sh`. This follows the proposal 065 precedent and saves about 1.2k tokens in each of about 7 skills.

**Acceptance**
- Every `test_*_command_doc.py` is updated in the same PR and green.
- A new pin test fails if "stage model", `awakening`, `p.stage`, `income/` or `rule 11` appears under `.claude/commands/`.

---

## P1: W-A

### a1, L-docs
- `TEMPLATE.md`, pinned by `test_template_names_flag_lifecycle`, gets the step fields **Files** (owned, `(new)`), **Depends on** (`160.3`), **Acceptance** tagged `unit|replay|live`, **Deletes** and **LOC**. Add an **Observation** placeholder that 167 fills in.
- Add a reserved-numbers line to the README.
- Write 159–168 with the new `/propose --family`, or from main-session `plan_text`.
- Decide whether `retired` joins the Status Key or 120 uses `superseded`, so that `test_proposal_status_vocabulary` stays green.

### a6, rubric owner (already in the plan)
- Fix `review-plan.md` / `review-plans.md`:
  - L75/78 read `p.stage` / `p.expected_stage_impact`, which do not exist on `EvolutionPlan` (it has `expected_impact`), so the offline path raises `AttributeError`;
  - L90 cites `detect_restatement`, which covers self-model items, not plans;
  - L108 says rejections aggregate into `reflect()`.
- Merge `review-plans` into `review-plan --all`.
- Embed `plan_critic.render_markdown()` between sentinels, with a byte-parity test.
- `/plan`'s validity checklist cites the same anchor.

### a7, gate tokens (after a2 and a4 land `plan-eval` and `live-check`)
- `quality-gates` gets report-only `plan-eval[:validator]` and `live:<tier> [repeats=N]` tokens:
  - refuse under CI;
  - need explicit confirmation plus the budget env;
  - write their output to `artifacts/`;
  - spell CLI calls `python3.14 -m maestro.cli …`, which `test_command_doc_cli_resolution` requires.
- `create-pr` gets `--evidence <file>`, `--proposal/--steps` and "Deletes:".
- `wtf` composes `cost-report --json`, `plan-validity --json` and `audit-flags --json`, and drops the "stage" ask (L42).

---

## P2: later waves

- **W-E (e2-tools).** `rollout` takes `--flag <field>` instead of being proposal-keyed (L42–51 refuses `partial`), plus `--value` for mode flags.
  - Criteria come from 167's observation contract, read from `audit-flags --json`.
  - New errors: `live_gate_missing` and `maestro_plan_live`.
  - `graduate-proposal` gets `--retire`, `--collapse`, an evidence mechanism (i), and a `maestro_owns_graduation` precheck.
- **W-F (f-tools).**
  - `bug-hunt` gets a `slated_for_deletion:<NNN>` skip and the six new workflow invariants.
  - `fix-inconsistencies`:
    - retarget to `docs/modules.md` and `docs/cli.md`;
    - argparse instead of Click (L27);
    - drop `StageName` (L65);
    - add `retired` and `commands` categories;
    - make every CLAUDE.md edit need confirmation.
- **Optional.** `prune-branches --worktrees`, with a warning against pruning mid-wave.

## New artifacts (minimal)

- No new workflow. `chains` and `dry_run` on `proposal-build-chain` cover wave orchestration.
- The `/plan-wave` and `/wave-gate` skills are optional. `proposal-build-chain {dry_run}` returns the concern strings, and `quality-gates live:/plan-eval` covers the gate. Add them only if the main session's per-wave context proves heavy.

## Verification of the inputs

**Corrected**
- `gate-slot.sh` already waits for a free slot (`GATE_WAIT`, default 300 s, L21), so the proposed `--wait` mode is dropped.
- `plan-eval` and `plan-validity` do not exist yet; only `source-budget`, `gate-scope`, `audit-flags`, `cost-report` and `tool-surface-audit` are shipped. Skill references to the new commands therefore ride a7 or later, never t1.

**Confirmed**
- The engine has no `maestro/evolve` guard and no `gap:` handling.
- `bug-fix-backlog` has no `NO_STASH`.
- `operator_github_logins = []` in `maestro.toml`, and the dev `gh` login is `thomas-sodon`.
- `docs/proposals/income/` is absent.
- The `review-plan` field crash.
- The nits-only extra review round (engine L290).
- All the pin tests named above exist.

**Not verified:** individual line numbers in `rollout.md` / `graduate-proposal.md` past L76.