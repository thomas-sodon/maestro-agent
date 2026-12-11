# In-loop plan workflow: what the human's commands and workflows actually do, drift to fix, and a proposed stage list

## 1. The human's procedure

### (1) Investigate a concern against the live tree
Sources: `.claude/commands/plan.md`, `bug-fix.md` and `propose.md`.

1. **Get onto a current tree first.** Every command switches to `main` and fast-forwards from `origin/main` before grounding. `bug-fix-backlog.js` goes further: a plan verdict reached on a tree that is behind `origin/main` is sent to a human (`stalePlans`), and a close verdict is only judged when the checkout equals `origin/main` exactly (`atMain`).
2. **Pin down the concern** (`plan.md`, "Read the concern"):
   - the observable, quoted verbatim;
   - the nouns (symbols, config keys, CLI tokens, data files);
   - the shape: bug, feature, refactor or docs;
   - the stated remedy, treated as a hypothesis only;
   - the constraints.
   If it is too vague, stop with `error=concern_too_vague`.
3. **Routing checks before spending effort.** Each one stops the run:
   - the concern names an issue → hand it to `/bug-fix`;
   - an open proposal already covers it (grep `docs/proposals/**`) → `/plan-proposal`;
   - it is one more case of a recurring class (a trail of `fix-NNN` commits) → `/propose`.
4. **Ground it yourself.** `plan.md` says verification is never delegated to subagents.
   - Read the implicated functions in full, plus their callers.
   - Confirm the observable exists. If it does not, stop with `concern_not_reproducible` and cite `git log -S<symbol>`.
   - Read the CLAUDE.md invariants and the AST guards that apply.
   - Read the adjacent tests, which may already assert the behaviour.
   - Search the config surface for an existing key before adding one.
5. **`/bug-fix` adds an "already fixed" check.** It runs `git log --since=<issue.createdAt> -- <path>` and inspects the diffs. It sorts what it finds into three kinds: evidence the bug is gone, anchor drift (which never decides the verdict), and invariant collision.
6. **`/propose` adds production mining and a history of repeated point fixes.** It reads counts with stated windows from `evolution_plans.jsonl`, `rejection_history.jsonl`, `version_archive.jsonl` and `gate_activations.jsonl`, and builds a table of prior point fixes. Its honesty check stops on a single point defect.

### (2) Author a plan
Source: `plan.md`, "Scope to one increment" and "Write the plan file".

- State the core change. Move everything adjacent to `## Out of scope`. About 7 steps is the limit for one increment.
- Forbidden remedies:
  - bumping a cap or timeout;
  - silencing a failure;
  - auto-recovery;
  - one more special-case gate.
- Step order depends on the shape. A bug plan starts with the regression test, written in the same commit as the fix. Loop behaviour sits behind a flag that defaults to today's behaviour.
- Layout: Context, Implementation steps (file plus symbol for each), Critical files, Reused functions, Verification (named tests and gate commands), Out of scope.
- **Exploring is allowed but bounded:** one Explore call by default, at most 3 in parallel, and only for discovery.

### (3) Verify a plan adversarially
Sources: `bug-fix-backlog.js` (the Verify stage) and the `plan-to-merged-pr.js` review loop.

- **A plan verdict gets two independent checks run in parallel:**
  - a *reproducer*, which writes a test that must fail for exactly the reason stated (`REPRO_SCHEMA.reproduced` / `behaviour_correct`);
  - a read-only *skeptic*, which looks for an upstream guard, a caller that never produces the input, a fix already on `origin/main` (`git log -S/-G`, `git show origin/main:<path>`), or a misread (`REFUTE_SCHEMA`).
- **A close verdict, which is a public act, gets two refuters with different lenses.** One traces the call path end to end. The other searches sibling sites and alternative inputs.
- **Refutations need quoted code.** `refuted=true` is only allowed "with concrete quoted code evidence".
- **The review loop in `plan-to-merged-pr`** re-reviews after every fix and passes `history` (findings, what was fixed, what was declined with reasons) so a reviewer does not re-report settled items. Only `bug` and `concern` severities block; `suggestion` and `nit` never do.

### (4) Decide
- **Combining the bug-fix checks:**
  - a reproduction is decisive;
  - otherwise the plan survives only if the skeptic could not refute it;
  - a close needs both refuters to fail, and votes are counted per report, not per row;
  - anything left over goes to `needsHuman`, never to an automatic action.
- **The cost asymmetry:** a wrong plan costs a file delete, while a wrong close is public. So the default is plan, and closing needs converging evidence.
- **`review-plan.md`:** KEEP / REQUEST_CHANGES / REJECT, cite evidence, never a vibe. When unsure, KEEP. Prefer REQUEST_CHANGES when only the plan body is wrong. Do not stack feedback while there is unaddressed feedback.
- **For the loop the asymmetry runs the other way.** Notifying Thomas spends his attention and cannot be taken back. `obsolete` is private and reversible. So one refutation with a *verified* citation should be enough to stop a plan, while an unverifiable refutation counts for nothing (it becomes KEEP).

## 2. What can run in parallel and where the barriers go

**Independent, so they can run in parallel.** Each reads only the gap or draft plus read-only sources:
- L1 already shipped;
- L2 premise re-check;
- L3 lineage and rejection history;
- L4 owner and wiring resolution;
- L5 proposal direction, CLAUDE.md invariants and cutover flags;
- L6 live duplicates and open PRs.

**Post-draft refuters also run in parallel.** They are independent by construction: fresh contexts that never see the author's transcript, which is the same rule bug-fix-backlog follows.

**Barriers are required in three places:**
- **B1 (after the pre-author lenses):** deduplicate citations, apply the routing checks (abstain or ask before any priced authoring), and cap the bundle that goes into the author prompt.
- **B2 (after the refuters):** verify citations, combine votes and route the verdict.
- **The revision loop:** strictly sequential, with at most one revision. The prior findings are fed back as `history`.

**Constraint:** `sdk_max_concurrent_queries` defaults to 2 (`maestro/config.py`). Priced fan-out above about 2 effectively runs one after another. So L1, L3, L4, L5 and L6 should be **zero-SDK deterministic** functions. Only the semantic parts of the premise lens and the refuters are priced.

## 3. Drift in `review-plan.md` / `review-plans.md` to repair before they become a spec

1. **The JSONL fallback is broken today.** It reads `p.stage` and `p.expected_stage_impact`, and neither attribute exists on `EvolutionPlan` (`maestro/memory.py`). The field is `expected_impact`; `expected_stage_impact` survives only as a key in `types.PLAN_FIELD_KEY_ALIASES` and an identifier in `_EVOLUTIONARY_STAGE` in `tests/structural_guards.py`. The fallback raises `AttributeError`. This affects both docs.
2. **The stage model is retired.** These all refer to it, and it was retired by proposals 148/149 (`_EVOLUTIONARY_STAGE`):
   - the step 6 "category/priority/stage" column;
   - "the stage model" in the Valid and Improvement criteria;
   - "skips or rushes an evolutionary stage".
3. **Step 4 is stale.** It says "`learn_from_rejection()` (`maestro/agent.py`) … aggregates into `reflect()`". The method is `EvolutionEngine.learn_from_rejection` in `maestro/evolution.py` (agent.py only dispatches it), and `reflect` was deleted by proposal 155 (`_REFLECT_CALL`). The reason-quality rationale should be restated: the full reason text becomes lineage evidence.
4. **Step 2 names the wrong guard.** It says plans "slipped past `detect_restatement`", but `detect_restatement` applies only to self-model items. The plan guards are `is_plan_restatement` and `find_duplicate_pending_plan`, which the overhaul replaces.
5. **The step 2 comparison sources are too shallow:**
   - `git log --oneline -30` only, with no `-S`;
   - no obsolete or failed rows;
   - `rejection_history.jsonl` described as "if present", although `REJECTION_HISTORY_FILENAME` is always written, or `state.db` is used under `sqlite_state_enabled`.
6. **The fallback omits fields:** `issue_number`, `grounding`, `grounded_reads`, `refined_at` and `obsolete_reason` of siblings.
7. **The two rubrics have diverged.** `review-plans.md` has no REQUEST_CHANGES, while `review-plan.md` has it. There should be one owner, for example `maestro/prompts/plan_review_rubric.py`, which both docs and the critic load.
8. **Rubric gaps:** nothing covers effective config (class B), proposal direction or cutover (F), lineage including obsolete rows (C), or wiring owner (D).
9. **Nothing pins any of this.** `tests/test_review_plan_command_doc.py` and `tests/test_review_plans_command_doc.py` check none of it. Add two pins:
   - the fallback's attribute names are a subset of `dataclasses.fields(EvolutionPlan)`;
   - no `_EVOLUTIONARY_STAGE` / `_REFLECT_CALL` identifiers appear in `.claude/commands/review-plan*.md`.

## 4. Proposed in-loop plan workflow

Each stage is a typed step. Refusals go through `mark_plan_obsolete` with `[invalid:…]` plus one `gate_activations.jsonl` row. Abstentions go through `record_event` plus a gap comment.

Rejection classes killed, as used in the table: A already shipped, B false premise, C re-mint, D wrong file, E live duplicate, F front-runs a cutover, G unsafe mechanism, N not needed or inward.

| # | Stage (cost) | Inputs | Tools | Output schema | Kills |
|---|---|---|---|---|---|
| S0 | **Admission** (zero) | `EvolutionFuel`, `select_live_plans` | `admit_mint`: WIP cap 2 *for mints only*; `_implement_approved_plans` keeps a separate open-PR gate; 1 live plan per gap; `max_plans_per_gap` | `{admitted, reason, fuel_class, invited}`, where `invited` = operator label (`thomas-sodon`) | E, saturation, C (detector fuel only) |
| S1 | **Pin the concern** (zero; parse the gap issue) | gap title, body, labels | regex/AST noun extraction | `ConcernFrame{observable, nouns{symbols, config_keys, cli_tokens, flags, paths}, shape, stated_remedy, constraints}` | vague → `no_plan:needs_human` |
| S2 | **Pre-author lenses**, fan-out (L1, L3–L6 zero; L2 partly priced) | `ConcernFrame` | **L1** `git_log_search` (a new `VCSClient` method next to `get_file_log_p`; fixed argv, `-S<noun>` since the gap's `created_at`), `version_archive`, `shipped_cli_surface`. **L2** `read_effective_config` (read the loaded `Config`, the real runtime value, rather than re-merging TOML; composition lives in `config_settings` via `toml_config._deep_merge`), allowlisted ledger readers. **L3** `search_plan_ledger` (widen `tree_retrieval.search_rejections` from `status=="rejected"` / `REJECTION_SNIPPET_CHARS=300` to all statuses and full reasons) plus mechanism keys. **L4** `find_definition`, `grep_source` for callers, adjacent tests. **L5** `list_proposal_statuses` (README Open table: `burn-in:*`, `proposed`), CLAUDE.md invariant-line lookup by noun, `EXPERIMENTAL_FLAGS` / `CUTOVER_FLAGS`. **L6** live plans plus open evolution PRs. | `EvidenceBrief{lens, findings[{claim, citation{kind: path::symbol\|commit\|plan_id\|config_key\|ledger_reading}, quote}], hint: proceed\|already_shipped\|false_premise\|closed_lineage\|direction_conflict\|duplicate}` | A, B, C, D (pre-resolves owners), E, F before any priced authoring |
| B1 | **Barrier: dedupe and route** (zero) | all briefs | `verify_citations` | `RouteVerdict{proceed\|abstain(reason, evidence)\|ask_operator}`. Closed lineage and invited → proceed with `answers_prior` required. | same; abstention is commented on the gap issue |
| S3 | **Author** (1 priced `single_use_call`, `propose_plan`) | `ConcernFrame`, capped briefs, `OBJECTIVE_PROMPT` plus `identity_statements` only | `tree` server (read budget per caller) | union `{decision: plan, title, shape, edits[{path, symbol, mode: edit\|create}], existing_owner, answers_prior[{plan_id, how_differs}], acceptance_criteria[{text, verify_ref}], out_of_scope[]}` \| `{decision: no_plan, reason, evidence[]}`. Prompt carries plan.md's forbidden remedies and the 7-step limit. Replace the inward "smallest change to your own code" wording in `propose_plan`'s prompt (`maestro/evolution.py`). | N (framing), honest abstention |
| S4 | **Deterministic validator** (zero) | draft | `plan_validity.check_targets` / `check_shape` / `check_criteria` over `edits[]`; `planner.check_plan_scope` moved before notify | `ValidityVerdict{ok, defects[{V, detail}]}` → one fix turn, then obsolete | D, placeholder, over-scope |
| S5 | **Refuters**, fan-out (2–3 priced, fresh contexts, read-only `ToolSurface`) | draft plus S2 citations (not the author transcript) | S2 tools plus `pr_settled` (a callable passed in by the agent over `is_pr_settled`, with `version_archive` first) | `REFUTE{lens, refuted, criterion: needed\|premise\|mechanism, citations[], quote}`. **R1 needed:** shipped on `origin/main` (git `-S` on `edits[].symbol`), a sibling plan or version. **R2 premise:** re-read each cited metric or config key. **R3 mechanism:** CLAUDE.md invariants, AST guard owners, human-in-the-loop, fail-loud, cutover flags. | A, B, G, N |
| B2 | **Barrier: decide** (zero, plus at most 1 revision) | refutations | `verify_citations` | Any verified refutation on `needed` / `premise` → obsolete `[invalid:V8:<lens>]`. A fixable body defect → REQUEST_CHANGES → one revision → S4 → S5 with `history`. Unverified refutation → ignored. Otherwise KEEP → notify with the brief digest attached. Under the budget throttle the plan is held, never notified unchecked. | residual |
| S6 | **Human** (unchanged) | notification | `update_plan_status(expect_content_hash)` | `critic_vs_human` disagreement row | — |

**Where the reproduction step goes.** `bug-fix-backlog`'s decisive reproducer needs write access, so it cannot run on the read-only refuter surface. For bug-shaped gaps, R1 should require a one-sentence code-path statement with a citation, as in `plan.md` step 2. A real failing-test reproducer would run under the `REPO_MUTATING` surface in a scratch worktree with the action gate installed (`make_task_tool_hooks`). That is an open decision.

**"Dynamic workflow" in the loop** means a small orchestrator, for example `maestro/plan_workflow.py`:
- It runs `asyncio.gather` over the lens functions and `single_use_call` refuters, bounded by the SDK concurrency semaphore. This is the same pattern as `_build_execution_groups`.
- Lenses are chosen from `ConcernFrame`:
  - L2 is priced only if the gap asserts a measured number;
  - R3 runs only if `edits` touch an owner guarded in `tests/structural_guards.py` or a flag registry;
  - L5 runs only if the nouns hit a proposal or a flag.
- New callers (`plan_refuter_*`) are registered in `CALL_POLICIES` with a read-only `ToolSurface`.
- Everything is session-attached, and no `update_plan_status` can carry an approving status, enforced by an AST guard.

Paths read:
- /home/maestro/maestro.dev/.claude/commands/review-plan.md
- /home/maestro/maestro.dev/.claude/commands/review-plans.md
- /home/maestro/maestro.dev/.claude/commands/plan.md
- /home/maestro/maestro.dev/.claude/commands/propose.md
- /home/maestro/maestro.dev/.claude/commands/bug-fix.md
- /home/maestro/maestro.dev/.claude/workflows/bug-fix-backlog.js
- /home/maestro/maestro.dev/.claude/workflows/plan-to-merged-pr.js
- /home/maestro/maestro.dev/maestro/memory.py
- /home/maestro/maestro.dev/maestro/types.py
- /home/maestro/maestro.dev/maestro/tree_retrieval.py
- /home/maestro/maestro.dev/maestro/call_policy.py
- /home/maestro/maestro.dev/maestro/vcs.py
- /home/maestro/maestro.dev/maestro/toml_config.py
- /home/maestro/maestro.dev/tests/structural_guards.py