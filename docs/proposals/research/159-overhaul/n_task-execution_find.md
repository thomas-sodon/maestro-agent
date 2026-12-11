# Task-execution subsystem: what dynamic workflows can replace

**Headline:** most of the task pipeline is either dead in production or mechanical truth. Only two parts are worth turning into workflows: the self-review/auto-fix loop in implementation, and Thomas's question tasks. The largest saving is a retirement that needs no workflow at all: the self-directed generation cluster, about 4.9k production LOC and 13k test LOC.

Data comes from `/home/maestro/maestro/data`, frozen 2026-10-15. Call counts include only rows with cost above $0, because `cost_samples.jsonl` still holds about 1.3k leaked $0 test rows for `planner` and `execute_step` (cost 0, duration 100ms). Dollar totals are unaffected by those rows.

## 1. Facts that drive the verdicts

**Self-directed generation has been off in production since August.**
- `maestro.production.toml` sets `self_directed_tasks_enabled = false` (proposal 116). `loop/lifecycle.py` `_phase_will_run("generate_task")` therefore never schedules the phase.
- Spend on `generate_task` is $6.45 over 19 calls, and **$0 since 08-18**. The last `self_directed` task in `task_history.jsonl` is dated 08-18; 12 of the 61 tasks were self-directed.
- `task_queue.json` has been `[]` since 08-25.
- `premise_observations.jsonl` and `dropped_directives.jsonl` **do not exist** in production.

**The directive slot is write-only, and it leaks.**
- `SelfModel.next_task_directive` is cleared only by `generate_task`, so in production nothing ever clears it.
- Writers keep filling it:
  - `self_health._fill_standdown`;
  - `evolution_submission` (the admission directive);
  - `plan_holds` (inherited-base and environment repair);
  - `implementation._implement_approved_plans`;
  - the bridges.
- It is listed in `consciousness._PROMPT_FIELDS`. The live value is *"Do NOT mint any plan, including a restraint/meta plan… Author zero new plans this cycle"*. If the identity renderer includes every `_PROMPT_FIELDS` entry, this stale order reaches every identity-carrying call, including the planned mint workflow's author. I confirmed the field list but not the rendering path, so this needs a one-line check before relying on it.

**`GATE_CHAIN` activations** (`gate_activations.jsonl`):
- `cost_risk` fired 306 times, all `blocked`, all the same byte-identical "80% of recent task duration…" detail, the last on 08-21.
- `concreteness`, `quiet_skip`, `integration_cadence`, `investigation_*`, `partial_construction` and `instrument_consumption` fired once or twice each, the last on 08-18.
- Nothing has fired in about 2 months, and `deed_ledger.jsonl` holds no deed from any of these gates (all 7 deeds are `handoff_delivered`).

**Implementation lineage** (`implement_plan`, `self_review`, `auto_fix`):

| Caller | Spend | Calls | Per call |
|---|---|---|---|
| `implement_plan` | $459.6 | 116 | $3.96 |
| `self_review` | $554.3 | 117 | $4.74 |
| `auto_fix` | $231.5 | 43 | $5.38 |
| **Total** | **$1,245** (lifetime) | | |

- That is $497 since 09-15, or **≈$35.6 per merged plan** (35 merged).
- **`self_review` rarely finds anything.** `self_review_terminal` reached green in 48 of 52 runs, 47 of them in round 1 and 1 in round 2. Logs show "Self-review round 1 (ceiling 20): LGTM" again and again, even under the production `self_review_own_session_enabled = true`.
- **CI review still finds the defects.** In `task_history.jsonl`, 21 distinct evolution PRs needed 30 remediation laps (2 `success`, the rest `partial`).
- **Failures are mostly environment, not reviewer judgment.** Of the 11 `failed` plans:
  - 7 were environment problems: "Tests: could not run" ×4, `tests:TIMEOUT` ×2, a Starlette deprecation red ×1;
  - 1 was a CLI 1 MiB frame overflow;
  - 2 were self-review non-convergence.

**Tasks are mostly remediation and questions.**
- Of the 61 recorded tasks, 30 are "Remediate PR #…" laps, 15 are Thomas questions ("How are you?", "Is the canary working?", "Why could you not apply feedback?") and 12 are the old self-directed tasks.
- Every question runs the full `run()` pipeline: decompose, then a mean of 4.4 Bash-capable `execute_step` calls, then `distill_findings` and reflection.
- `execute_step` costs $703 over 326 real calls (mean $2.16). By that mean, a question costs about $5–10. This is an estimate: per-task cost attribution (`task_cost_usd`) is sparse.

**Replanning never fires.**
- `planner.replan` has **0 calls in its lifetime**, and `TaskRecord.replans` is 0 in all 61 records.
- `replan_for_scope` has 5 calls costing $1.99.
- `planner.decompose` costs $22.0 over 62 calls ($0.36 each).

**Other cheap mechanisms show little or no recent activity** (logs cover 09-18 to 10-15):
- executor tool-loop detection: 0 log hits;
- STREAM_STALL: 5 hits;
- checkpoint resume: 0 hits (`checkpoints/` is empty);
- `merge_clean=True` is stamped on 6 of 61 tasks;
- `_assess_criteria_outcome`: 12 calls, $0.47, 0 since 09-15. It only runs on self-directed tasks that carry criteria.

## 2. Component verdicts

### A. Self-directed generation cluster: RETIRE (no workflow)

**What it contains:**
- `agent.generate_task` and `loop/task_generation.py` (1,403 LOC; `_vet_goal_content` alone is lines 292–458; `rebase_curated_queue`);
- `task_gates.py` (2,270 LOC: 20 pre-call `TaskGate`s plus the post-call family, and the `maestro list-gates` CLI);
- `directive_ledger.py` (387, dropped-directive replay);
- `loop/obsolete_directive.py` (77);
- the directive bridges: promotable-backlog, investigation-streak, `audit_directive_bridge` (3 fires) and `apply_merge_clean_promotion_directive`;
- `task_queue.sort_queue_oldest_bugs_first`, whose only caller is `task_generation.py:503`;
- the generation-context injectors;
- the premise-observation ledger in `audit_checks_calibration.py` (about 260 LOC: `PremiseObservation`, `log_premise_observation`, `measure_premise_accuracy`), plus `cli.cmd_measure_premise_accuracy` and the `state_store` seeding.

**Size:** about **4.9k production LOC** and **about 13k test LOC** (`test_task_gates*` 4,713; generate_task/vet tests 6,161; directive 1,348; obsolete_directive/lever_capture 778; premise ~90 plus shares of other files).

**Value evidence:** none in about 60 days. There is $0 spend, no activations after 08-21, the ledgers are empty, and the 306 `cost_risk` blocks were a stuck loop.

**Why it is not a workflow:** this cluster is the textbook case the principle describes, roughly 20 accreted guards wrapped around one unreliable LLM goal generator. The successor already exists in the overhaul plan: gap fuel feeds the mint workflow, and lenses L1–L6 do the job those gates attempted (already shipped, repetition, investigation streaks, comfort clusters). A second generator workflow would rebuild an ungated channel that bypasses plan approval.

**The directive slot specifically:** delete `next_task_directive` from `_PROMPT_FIELDS` and the schema, and delete every writer. This fixes the stale "Do NOT mint" text described in section 1.

**Invariants touched:**
- delete: Directive slot, Directive bridges, Task-gate registry, Oldest-bug-first sort, Optional generation context;
- rewrite: Identity context (the prompt field set).

The three pending-plan sweeps also live inside `generate_task`, so they never fire in production either. The plan already deletes them.

**Risk:** low. The flag has been off since proposal 116 and git keeps the history. The real work is the AST and structural-guard test churn, about 13k lines to delete.

### B. WIP-primacy (`wip_primacy.py` 164 LOC, `agent._wip_owns_slot`): KEEP-MECHANICAL, then re-home

It is a deterministic read of PR owed-act state. Move it to `planning/plan_admission.admit_mint` (plan S0) and delete its `GATE_CHAIN` arm. There are no activations, because its only caller is the dormant chain. Tests: 293 LOC.

### C. Implementation verify loop: REPLACE-BY-WORKFLOW (`implement` workflow)

**Today:** `loop/implementation.implement_plan` (about 800 lines, 302–1104) runs: Session C `evolution.implement`, then `evolution_quality.self_review`, then `converge_to_green` with `auto_fix`, then `_check_uncalled_symbol_gate`, then `create_pr`.

Inside `evolution_quality.py` (2,547 LOC, 4,754 test LOC), the parts that are LLM-judgment scaffolding are:
- `self_review` (about 426 LOC): three session arms; `_is_lgtm` and `_LGTM_PATTERN`, a regex over the last line of LLM text; proposal 110's progress gate; proposal 124's verify-only grace.
- `_attribute_review` and `_review_terminal` (about 230 LOC).
- `auto_fix` and `_auto_fix_diagnosis` (about 320 LOC). The fix call inherits the implementer's context; one October row read 6.36M tokens.

**Workflow shape.** The engine stays read-only. Mutation stays in one action-gated session, so the plan's "not used for implementation" rationale (action-gated lineages) still holds: only the review nodes are workflow nodes.

| Stage | Cost | What it does |
|---|---|---|
| **I0 Scope** | zero | `planner.check_plan_scope_detailed`, which moves to `plan_validity` V6. A defensive re-check is kept. `_replan_for_scope` is retired in favour of the mint workflow's S4 fix turn. |
| **I1 Author** | 1 call | The existing gated session: `make_task_tool_hooks` scoped to the evolve branch, `[project]` setting sources. Unchanged. |
| **I2 Gate** | zero | `run_quality_gates` (gate lease, `gate_observation`, `gate_environment` runnability), plus `_check_uncalled_symbol_gate` and the frame-cap check, run *before* review. Their outputs become evidence. Environment reds route to the existing `INHERITED` / `blocked` paths and never reach an LLM; that is where 7 of the 11 failures came from. |
| **I3 Lenses** | 3 calls | `fan_out` at width 2–3, fresh sessions on the review tier, using the read-only `tree` and evidence surface plus the diff. Inputs are the plan, the diff and the I2 output, never the author transcript. Schema: `findings[{lens, severity, file, line, claim, citation{kind: diff_hunk\|symbol\|test\|invariant, ref}, quote}]`, verified mechanically (the hunk or line exists, the quote matches, the symbol resolves). Lenses are listed below. |
| **I4 Fix** | 1 call per round | Only *verified blocking* findings plus capped gate output go to **one fresh gated fix session** (plan T6), then back to I2. The loop runs until dry: it stops when the verified-blocking set is empty, or when its fingerprint stops shrinking. The termination verdict stays with `_convergence_terminal` and `attempt_disposition.classify_attempt`, which are AST-guarded and unchanged. |
| **I5 Verify** | zero | Green gate, uncalled-symbol clean, every criterion MET with a verified citation; then `create_pr`. The landing verdict stays with `outcome_authority`. |

The I3 lenses:
- **L-criteria:** each acceptance criterion is MET or UNMET, with a test or hunk citation. This replaces the self-review LGTM and `_assess_criteria_outcome`.
- **L-wiring:** dead or unwired code, seeded with the `_find_uncalled_symbols` output.
- **L-invariant:** the CLAUDE.md invariant lines and structural guards that the touched files hit.
- **L-ci-review:** the `maestro_review/prompt.py` rubric, parity-tested, so CI-review threads are predicted before the push.

**Retires:**
- `_is_lgtm` / `_LGTM_PATTERN`;
- the three-arm `self_review` session selection and the `self_review_own_session_enabled` canary;
- the verify-only review grace;
- `_attribute_review` / `_review_terminal`;
- the `self_review_terminal` activation family;
- `_auto_fix_diagnosis` prose framing;
- `_assess_criteria_outcome` and `CRITERIA_ASSESSMENT_PROMPT` (`prompts/acceptance.py`, 99 LOC);
- `self_review_max_rounds`.

That is about 1.1k production LOC and about 2–3k test LOC.

**Kept:** `converge_to_green`'s gate loop, `gate_convergence.py`, `attempt_disposition.py`, `uncalled_scope.py`, the version archive (`_snapshot_version`), and `check_merge_clean`.

**Budget clamp:** `budget_usd = 15`, `max_calls = 10`, `width = 3`, with the existing `THROTTLE` halt. Expected cost is $1 per lens × 3 per round, against $4.74 per `self_review` round now.

**Success metric:** the remediation laps per merged PR, about 0.86 today (30/35) and to be lowered, and $/merge from the current ≈$35.6. Both are measurable from `task_history.jsonl`, `cost_samples.jsonl` and `version_archive.jsonl`.

**Invariants touched:**
- Quality-gate + self-review: rewrite.
- Criteria-anchored outcome: rewrite, keeping the `VersionRecord`.
- Human-in-the-loop evolution: unchanged. Lenses are read-only and only I1/I4 are gated, via `make_task_tool_hooks`.
- Gate terminals: unchanged.
- Context bloat caps: lens input caps go in `GAP_CONTEXT_CAPS` / `prompt_caps`.

**Risk:** medium.
- False-positive lenses could churn fix rounds. Mitigations: verified citations, and a severity floor so that only `blocking` findings drive I4.
- Cost per implementation could rise. The tripwire: a 14-day $/merge above $40 triggers rollback to the flag-off path.
- Graduation needs live rows B4/B2 and a replay over the 35 merged plus 11 failed plans: would the lenses have flagged what CI review later threaded?

### D. Thomas's question tasks: REPLACE-BY-WORKFLOW (`answer` workflow)

**Today:** `pending_user_requests` enter `run()`: a task branch, `planner.decompose`, Bash-capable `execute_step` steps, `distill_findings`, criteria and reflection. That is 15 of 61 tasks, at roughly $5–10 each, given full shell access to answer "Give me a status update".

**Workflow shape:**

| Stage | Cost | What it does |
|---|---|---|
| **Q0 Route** | zero | A Telegram/dashboard request that `messaging` flags as a reply-only question, or an LLM route field `{kind: answer\|act}`. A misroute to `answer` is safe: the node cannot act, and it may enqueue a `pending_user_requests` act item. |
| **Q1 Evidence lenses** | 1–3 cheap calls | `fan_out`, read-only. **Ledgers:** `reflection_retrieval` tools, `cost-report`, `pr-owed-act`, `plan-validity`. **Tree and git:** `tree_retrieval`, plus `git log` through `vcs`. **Live state:** open PRs and plans. |
| **Q2 Compose** | 1 call | Cites lens findings; citations are verified. Sent via the `messages.jsonl` reply thread. |

Budget: $1.5, 4 calls.

**Retires for this class:** branch creation, decompose, Bash-capable steps, `distill_findings`, the task record and reflection. It also overlaps `respond_to_messages` ($132 lifetime), which belongs to the messaging subsystem.

**Invariants touched:** Bidirectional messaging (the reply path, unchanged) and taint (Thomas's text is trusted, but tool output is not re-fenced, so apply the plan's `"workflow_node"` source).

**Risk:** low to medium. The main one is the routing boundary, and action requests stay on `run()`.

### E. `run()` for action tasks and remediation: KEEP-MECHANICAL

The action path stays as it is: `task_setup` (branch isolation, resume checkpoint), `step_execution._build_execution_groups` (topo-sort, gather), `executor`, `task_delivery`, `task_outcome`, and `task_record` (`outcome_authority` binds). Remediation is the PR-servicing subsystem, and its delivery and merge truth must stay deterministic.

**Executor** (717 LOC, 3,353 test LOC):
- `_compress_bash_output` and `_BASH_HARD_CAP`: KEEP-AS-IS (deterministic token cap).
- Empty-response layering (STREAM_STALL in `sdk.py`, retry in the executor, resume in `iteration.py`): KEEP-MECHANICAL, as SDK infrastructure, and it does fire.
- `_detect_tool_loop`: KEEP-AS-IS. It costs nothing but shows 0 fires in the 4-week log window; it becomes a deletion candidate if it is still 0 after 90 days.

**`run()` checkpointing** (`checkpoints/<id>.json`, 656 test LOC): KEEP-AS-IS. It is deterministic persistence with no observed resumes; re-measure it rather than build a workflow.

### F. Planner: split

- **`decompose`:** KEEP-AS-IS for act tasks. It is cheap at $0.36 per call.
- **`replan`, `_splice_replan`, the replan-prompt caps and `TaskRecord.replans`:** RETIRE, with 0 calls in its lifetime.
- **`check_plan_scope*`:** KEEP-MECHANICAL, moving to `planning/plan_validity`.
- **`_replan_for_scope`:** RETIRE into mint S4 (5 calls, $1.99).

### G. `check_merge_clean` (`contributions.py`): KEEP-MECHANICAL

This is git merge-tree truth. Retire only the promotion directive it fires into the dead slot (see A).

## 3. Guardrails that stay outside any workflow

These are unchanged by every verdict above, and no lens may override them:
- `is_pr_settled` (merge truth) and `ci_diagnosis` (CI truth);
- `gate_observation`, `gate_environment` and the gate lease;
- `tool_gating` and `make_task_tool_hooks`;
- `outcome_authority` ("success iff landed");
- `classify_attempt` and `_convergence_terminal`;
- taint fences and file locks.

An LLM node may only *add* findings, which must carry verified citations. It never stamps a git, CI or landing fact.

**Plan amendment needed:** the overhaul plan says the engine is "Not used for implementation or remediation." Change that to "read-only nodes only; mutation stays in the single gated session." Section 2C depends on that wording.

## 4. Candidate table

| Component | Verdict | Prod LOC | Test LOC | Spend (life / since 09-15) | Value evidence | Retires | Risk |
|---|---|---|---|---|---|---|---|
| `generate_task` + `GATE_CHAIN` + `_vet_goal_content` + curation/rebase | RETIRE | ~3.6k | ~10.9k | $6.45 / $0 | 0 activations after 08-21; flag off (prop 116) | `task_gates.py`, most of `task_generation.py`, `list-gates` | Low |
| Directive slot, bridges, dropped-directive replay, `obsolete_directive` | RETIRE | ~0.6k + writers | ~2.1k | $0 | Write-only; stale "Do NOT mint" text in `_PROMPT_FIELDS` | `directive_ledger.py`, the `next_task_directive` field | Low (one-time prompt cache churn) |
| `sort_queue_oldest_bugs_first` | RETIRE | ~25 | part of 868 | $0 | Queue `[]` since 08-25 | — | Low |
| Premise observations + `measure-premise-accuracy` | RETIRE (→ `plan-validity`) | ~330 | ~90+ | $0 | Ledger file absent in production | `audit_checks_calibration` premise half | Low |
| `wip_primacy` / `_wip_owns_slot` | KEEP-MECHANICAL → `plan_admission` | 164 | 293 | $0 | Deterministic | `GATE_CHAIN` arm | Low |
| `self_review` + `auto_fix` + `_assess_criteria_outcome` | REPLACE: `implement` workflow (I2 gate → I3 4 lenses → I4 gated fix until dry → I5 verify) | ~1.1k retired | ~2–3k | $786 / $320 (+ `implement_plan` $460 / $177) | 48/52 green (47 round 1); 30 remediation laps across 21 PRs after review | `_is_lgtm`, 3 session arms, verify grace, review terminals, criteria prompt | Medium |
| Thomas question tasks via `run()` | REPLACE: `answer` workflow (route → evidence lenses → compose) | new ~200; retires nothing but routing | new | ~$5–10 per question (est.) | 15/61 tasks were questions | decompose/steps/distill for questions | Low–Medium |
| `planner.replan` + `_splice_replan` | RETIRE | ~150 | part of 1,529 | $0 (0 calls ever) | `replans=0` in all 61 records | — | Low |
| `_replan_for_scope` | RETIRE → mint S4 | ~120 | part of 3,756 | $1.99 | 5 calls | — | Low |
| `check_plan_scope*` | KEEP-MECHANICAL → `plan_validity` | ~300 | part of 1,529 | $0 | Deterministic | — | Low |
| `planner.decompose` (act tasks) | KEEP-AS-IS | ~110 | — | $22 | Cheap | — | — |
| `converge_to_green` gate loop, `gate_convergence`, `attempt_disposition`, `_check_uncalled_symbol_gate` | KEEP-MECHANICAL (gate truth; feeds lenses) | ~0.9k | ~2.2k | $0 | AST-guarded terminals | — | — |
| `check_merge_clean` | KEEP-MECHANICAL (drop promotion directive) | ~80 | ~1.1k | $0 | 6 stamps | Directive arm | Low |
| `run()` checkpointing | KEEP-AS-IS (re-measure) | ~300 | 656 | $0 | 0 resumes seen | — | — |
| Executor: bash compression, STREAM_STALL layering | KEEP-MECHANICAL | ~250 | ~2k | (in `execute_step` $703 / $241) | STREAM_STALL fires | — | — |
| Executor `_detect_tool_loop` | KEEP-AS-IS (delete if 0 fires at 90 days) | ~60 | ~0.4k | $0 | 0 log fires since 09-18 | — | Low |