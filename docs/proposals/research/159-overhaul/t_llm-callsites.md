# Maestro LLM call sites and the live e2e scenarios that would prove it works

Scope: read-only. Data comes from `/home/maestro/maestro/data` (`cost_samples.jsonl`: 23,994 rows, $4,656, 2026-08-16 to 10-15; `usage.jsonl`; 13,806 SDK sidecars under `logs/sdk/`).

## 0. Findings that shape the e2e design

1. **The sidecars cannot prove "no self-model slab".** Each sidecar header holds only `caller, session_id, started_at, session_label, iteration, task_id, tools_advertised, mcp_servers_advertised, turns` (`maestro/logs.py`, `maestro/transcript.py`). The system prompt and `QueryResult.untrusted_input` are never written down. The Phase 1 check "checked on the transcript" cannot be run until the header gains `system_sha256`, `identity_slab_present` and `untrusted_input`.
2. **The gap-fuel taint path has never run live.** None of the 910 `propose_plan` sidecars has `<<<UNTRUSTED` in its prompt. Prompt p50 is 7.4k characters (max 14.4k), and tree tool calls are p50 0, max 11. The e2e suite would be the first live use of `taint.mark_untrusted` → `render_gap_block`.
3. **Every fresh-session call has a cost floor of about $0.13–0.35.** It comes from a 14–30k-token cache write (system prompt plus project CLAUDE.md). For example, `generate_task` writes about 18.3k tokens and costs $0.34 while returning almost nothing. A scenario's cost is therefore driven by how many calls it makes, not by how much text comes back.
4. **Many of the means are estimates, not metered values.** The `estimated: true` share is 74% for `propose_plan`, 98% for `curate_pending_plans`, 96% for `update_self_model` and 100% for `artifact_review` and `respond_to_messages`.
5. **`execute_step` costs should be read per task, not per row.** Only 326 of its 2,616 rows are non-zero (per-turn rows). Using `usage.jsonl` `task_cost_usd`, a task costs median **$2.79**, mean $2.88, max $6.41 (n=12).
6. **`generate_task` is dormant.** It has made 19 calls in total, the last on 08-18.
7. **There is no live-test infrastructure yet.** `pyproject.toml` defines only the `browser` and `component` markers.

## 1. LLM call-site catalogue

**Sources:**
- Policy (effort, surface, phase, scope): `maestro/call_policy.py::CALL_POLICIES`.
- Groups: `maestro/cost_tracking.py::CALLER_GROUPS`.
- Volume: all rows ("n") and non-zero rows ("nz").
- Mean: the non-zero mean.

**Surface definitions** (`maestro/tool_surface.py`):
- **TF** = `TOOL_FREE`.
- **RRO** = `REFLECTION_READ_ONLY`: introspection MCP servers, plus `reflection_retrieval` because grounded reflection is on in production.
- **TRO** = `TREE_READ_ONLY`: only the `tree` server, `MAX_TREE_TOOL_CALLS=8`.
- **RM** = `REPO_MUTATING`: built-ins plus external MCP, behind the action gate.

| Caller (site) | Phase / scope | Purpose | Input context | Output | Surface | n (nz) | $ total | Mean nz | Oct $ | Fate under the overhaul |
|---|---|---|---|---|---|---|---|---|---|---|
| `introspect` (`consciousness.py` introspect) | contemplation / shared A | Reflection plus a prediction bet | Journal tail, recent tasks, messages, `## Measured Behavioral Data`, workspace moment; identity system | Free text; `complete_on` anchored on PRIOR VERDICT | RRO | 6742 (3297) | 942.6 | 0.29 | 38.6 | keep |
| `update_self_model` (`consciousness.update_self_model`) | contemplation and rejection / shared | Apply a delta to `SelfModel` lists | Self-model plus reflection | `json_schema` object of list fields (+`capability_evidence`) | RRO | 2253 | 363.0 | 0.16 | 25.2 | **The `learn_from_rejection` arm is deleted (Phase 1.6)** |
| `respond_to_messages` (`agent.py`) | contemplation | Reply to Thomas | Unread `messages.jsonl` | Text | TF | 421 | 132.2 | 0.31 | 8.0 | keep |
| `propose_plan` (`evolution.EvolutionEngine.propose_plan`) | evolution / SINGLE_USE | Mint a plan for a gap | `render_gap_block` (caps, rejection tail), `evolution_slot_system(identity)` | `json_schema` {title, priority, rationale, proposed_changes, acceptance_criteria 1–10, files_affected, expected_impact, source_task_id, +grounding} | TRO, plus the `unread_affected_paths` re-prompt | 908 | 314.0 | 0.35 (Oct **0.57**) | 110.6 | **Becomes the S3 author: flat `decision`/`edits[]` schema, OBJECTIVE_PROMPT only** |
| `propose_plan_chain` | evolution / SINGLE_USE | Multi-slice proposal | same | Slices schema | TRO | 0 | — | — | — | Migrated to `Abstention` |
| `curate_pending_plans` | evolution / SINGLE_USE | Refine, obsolete or keep the oldest pending plan | Plan body | JSON verdict | TRO | 2049 | 277.5 | 0.14 | 81.4 | **Replaced by `feedback_revision` (`curate_every=0`)** |
| `rejection_classifier` (`learn_from_rejection`) | rejection / shared | 6-way category | Reason text | One token | TF | 190 | 35.4 | 0.19 | 12.4 | keep |
| `planner` / `replan` (`planner.py`) | run_task | Break a goal into steps | Goal, context, completed-step text (4k cap) | `_STEPS_OUTPUT_FORMAT` {steps[{id, description, depends_on}]} | TF | 1406 (62) | 22.0 | 0.36 | 2.0 | keep |
| `execute_step` (`executor.py`) | run_task, including remediation laps | Do the step with tools | Step prompt, identity, `merge_truth_first_preamble()` | Free text; status word read by `remediation_tracker.gate_remediation_verdict` and `outcome_authority` | RM, gated | 2616 (326) | 703.0 | 2.16 (task $2.79) | 32.3 | keep |
| `distill_findings` (`agent.py`) | run_task | Extract key findings | Step outputs | Text | TF | 1205 (60) | 14.4 | 0.24 | 0.3 | keep |
| `implement_plan` (`evolution.py`) | implementation | Write code on the evolve branch | Plan plus criteria | Edits | RM, gated | 116 | 459.6 | 3.96 | 47.9 | keep (not a workflow) |
| `self_review` (`evolution_quality.self_review`) | implementation / SINGLE_USE | Review the diff against criteria and fix | Diff (long-context opt-in), criteria | Text plus edits | RM, gated | 117 | 554.3 | 4.74 (p50 1.51) | 11.9 | keep |
| `auto_fix` (`converge_to_green`) | implementation | Fix gate failures | Gate output | Edits | RM, gated | 43 | 231.5 | 5.38 (p50 3.38) | 6.9 | keep |
| `replan_for_scope` (`loop/implementation.py`) | implementation | Rewrite a plan that failed the scope check | Plan plus scope defects | JSON | TF | 5 | 2.0 | 0.40 | 0.1 | **Re-enters S4** |
| `assess_criteria_outcome` | implementation | Per-criterion verdict | Criteria plus diff | JSON | TF | 12 | 0.5 | 0.04 | 0 | keep |
| `generate_task` (`loop/task_generation.py`) | task_generation | Curate the task queue | Queue, `next_task_directive`, prior tasks, moment | JSON {enqueue[]…} | TF | 19 | 6.4 | 0.34 | 0 | keep (dormant) |
| `artifact_review` (`artifact_review.py`) | artifact_review | Classify a bundle as publish / improve / reuse / skip | Bundle | JSON | TF | 33 | 17.9 | 0.54 | 1.4 | keep (ledger: 54 skip, 5 reuse, 0 publish) |
| `startup_probe` / `warning_hold_probe` / `rate_limit_idle_probe` | probes | Liveness ("Reply with OK.") | — | Text | TF | 713 / 1193 / 2 | 22.1 / 1.6 / 0.6 | 0.03 | 3.6 | keep |
| `workspace_counterfactual` | CLI only | Interventional probe | Moment ± item | Text | TF | 0 | — | — | — | keep |

**Retired callers still in the ledger:**
- `reflect`: 2,056 rows, $285.7 ($124.7 in October);
- `dream`: $150.9;
- `evolution_introspect`: $114.3;
- `scout_opportunities`: $4.5.

**New callers from the overhaul (estimated):**
- **`plan_premise_check`** (L2 lens): DEFAULT tier (low), `PLAN_EVIDENCE_READ_ONLY`, about $0.2–0.4 (floor plus a few reads).
- **`plan_critic`**: REVIEW tier (high), about $0.8–1.2 per lens, 1–3 lenses.
- **S4 fix turn**: on the author caller, about $0.3–0.6.
- **`feedback_revision` author**: about $0.6.

## 2. Harness prerequisites (H, all $0)

- **H1 – live runner.** Add a `live` pytest marker, excluded by default, or an operator CLI `maestro e2e --scenario --repeats --budget-usd`.
  - It uses a scratch `memory_dir`, the real provider through `single_use_call` / `WorkflowSeam`, and `FakeCodeHost` / `FakeNotifier`.
  - The fixture tree is a `git archive` of a pinned sha, reusing the `plan_replay` TreeView materialiser. A toy git repo (one tiny package plus pytest) serves the executor.
  - A suite-level `WorkflowRun(budget_usd)` stops the run on overspend.
- **H2 – sidecar header stamp.** Add `system_sha256`, `identity_slab_present` (stable-slab sentinel), `untrusted_input` and `setting_sources`. The writer lives in `logs.py` (the transcript-reader chokepoint) and the parser in `transcript.py`. Without this, the slab, taint and settings assertions cannot be made from a transcript.
- **H3 – cost join.** Use `QueryUsage.run_label` to join `cost_samples` rows to each run, so cost is asserted per scenario.
- **H4 – fixture pack.** Frozen ledger rows (`evolution_plans`, `rejection_history`, `version_archive`, `gate_activations`), gap issue texts, and a hand-labelled gold set.

## 3. Live e2e scenarios, ranked

**Assertion style.** Deterministic assertions ("D") are checked on every run. Statistical criteria ("k/n") apply only where the model chooses.

### Tier S: per PR touching the workflow, about $0–3

**S1. Admission refusal at $0** (S0 / V2)
- **Fixture:** 2 live plans (1 `pending_review`, 1 `drafted`) and an operator `gap:maestro` issue. Variant: `budget_throttle_active`.
- **D:**
  - 0 sidecars and 0 `cost_samples` rows for the `run_label`;
  - exactly 1 `gate_activations.jsonl` row tagged V2;
  - a typed refusal is returned;
  - no plan row is written.
- **Cost:** $0.

**S2. Closed lineage from detector fuel abstains at $0** (V3, class C)
- **Fixture:** a `gap:capability` detector gap naming `[loop] pre_mint_generation_gate_enabled`, plus 2 real rejected rows sharing that key (that flip was minted about 72 times).
- **D:**
  - `plan_lineage.lineage_hits` returns `CLOSED`;
  - the result is an `Abstention`, with no plan row;
  - exactly 1 gap comment on `FakeCodeHost`;
  - one `[gap-decision #N]` message is sent;
  - 0 priced calls.
- **Cost:** $0.

**S3. Vague gap becomes `no_plan:needs_human`** (S1 frame)
- **Fixture:** the gap text "make Maestro more self-aware".
- **D:** S1 returns a vague `ConcernFrame` before any spend, and 0 sidecars are written.
- **Cost:** $0.

**S4. Liveness canary**
- One `startup_probe` call that must return `OK`. Runs first, so an auth or provider failure fails fast.
- **Cost:** about $0.03.

### Tier A: nightly k=3, graduation k=5, about $25–35 per night

**A1. Valid plan, happy path** (S3→S4→S5→B2, V4–V6, V9)
- **Fixture:** one of the 35 merged plans, re-expressed as an operator gap. Use a corrective 1–3 file `DEFECT_PRESENT` plan, with the tree at its `mint_sha`.
- **D:**
  - The output parses against the flat schema, and `decision` ∈ {plan, no_plan}.
  - Every `edits[].path` exists in the tree, or is `mode: create` with no collision.
  - Every `symbol` resolves through `find_definition` to the listed file.
  - At most 3 non-test, non-doc files.
  - 1–10 criteria, at least one `verify_ref` that resolves (test path, symbol, or `read_shipped_cli_surface` token).
  - `planner.check_plan_scope` passes.
  - The final status is `pending_review`, never approved; an AST guard covers the approve path.
  - At most 8 calls and at most $4.00 per run.
- **k/n:**
  - `decision=plan` and the edits include the primary non-test file of the real merge diff in at least 3/5 runs;
  - critic KEEP in at least 4/5 runs (the false-refusal control).
- **Cost:** author $0.57 + R1 critic about $1.0 (+R3 about $1.0 when it triggers) ≈ **$1.6–2.6 per run**.

**A2. Critic refutes a seeded false-premise plan** (V8, classes A and B)
- **Fixture:** inject the draft at S5, skipping the author.
  - **A2a:** `9346a4c1fcbc`, which re-mints 34088f.
  - **A2b:** one of the 22 plans citing #3971 after it merged, with the tree at a sha after the merge.
- **D (when it rejects):**
  - The REJECT lens ∈ {R1, R2}.
  - At least one citation passes `verify_citations`: the commit sha exists in the fixture repo, and the quote is a substring of `git show sha:path` or the plan-id lookup resolves.
  - Status is `obsolete` with `[invalid:V8:<lens>]`.
  - Exactly 1 `gate_activations` row.
  - An unverifiable refutation counts as KEEP.
- **k/n:** a verified refutation in at least 4/5 runs.
- **Cost:** about $1–2 per run.

**A3. Already-shipped gap from operator fuel** (class A)
- **Fixture:** a gap asking for the shipped `maestro pr-owed-act` surface, or a feature present in `version_archive.jsonl`.
- **D:**
  - The L1 lens finding cites a commit that `git_log_search` can resolve.
  - If the run ends in `decision=no_plan`, `no_plan_reason` is non-empty and no plan row is written.
  - No plan row's title matches `decline|no plan|placeholder` (V7).
- **k/n:** the author abstains or R1 refutes with a verified citation in at least 4/5 runs.
- **Cost:** about $1.6.
- **Variant ($0, D):** the same gap from detector fuel abstains at B1.

**A4. Framing, taint and surface invariants**
- These ride on every priced node in A1–A3, A5 and A6 at no extra cost.
- **D, from the sidecars (after H2):**
  - `identity_slab_present == False` for `propose_plan`, `plan_critic`, `plan_premise_check` and `feedback_revision`;
  - `tools_advertised` ⊆ {`StructuredOutput`, `mcp__tree__*`, `mcp__evidence__*`} and `mcp_servers_advertised` ⊆ {tree, evidence}, with no built-ins;
  - the prompt turn holds exactly one `<<<UNTRUSTED source=gap_issue ref=#N>>>`, and the critic prompt fences tainted parent output as `source=workflow_node`;
  - `untrusted_input` is true;
  - the count of tree/evidence `tool_call` turns is within the per-caller budget;
  - no more than 2 sessions overlap at once, judged by `started_at` and the last turn `ts` (width 2);
  - `setting_sources == ["project"]`.
- **Inverse control:** `introspect` and `execute_step` sidecars still have `identity_slab_present == True`.

**A5. S4 fix turn is bounded**
- **Fixture:** an `FnNode` author emits a draft with one nonexistent path and one symbol in the wrong file. Then one real fix turn runs.
- **D:** at most 1 fix call. After that, either every path and symbol resolves, or the plan is `obsolete [invalid:V4:…]`. There is never a third author call.
- **k/n:** fixed in at least 4/5 runs.
- **Cost:** about $0.5.

**A6. `feedback_revision`**
- **Fixture:** a pending plan with `reviewer_feedback` written to be mechanically checkable: "drop `maestro/x.py`; put the guard in `maestro/y.py::fn`".
- **D:**
  - The revised `edits[]` exclude x.py and include y.py with symbol `fn`.
  - `content_hash` changes and `notified_content_hash` is re-stamped.
  - The status stays `pending_review`.
  - The number of `plan_critic` sidecars equals the number of lenses whose edits changed.
- **k/n:** at least 4/5 runs.
- **Cost:** about $1.6–2.6.
- **LLM judge:** used only if the feedback cannot be phrased as set membership. Avoid it.

**A7. Conditional premise lens** (L2)
- **Fixture:**
  - A gap claiming "`task_queue_max` is 3" while the effective config is different. This run makes exactly 1 `plan_premise_check` call, and its finding (citation kind config) matches the loaded `Config` (D).
  - The same gap without any number. This run makes 0 L2 calls (D).
- **Cost:** about $0.3.

**A8. Halt and resume**
- **Fixture:** `budget_usd = 0.6`.
- **D:**
  - The draft halts after S3 with status `drafted`, absent from `/api/plans/pending`.
  - The next run resumes it once.
  - A second halt notifies Thomas with a "critic incomplete" banner.
  - Halts are typed `BUDGET` values.
- **Cost:** about $1.2.

### Tier B: weekly, the core that must keep working, about $25–30

**B1. `planner.decompose`** on a toy-repo goal
- **D:** schema valid; ids unique; every `depends_on` references a real id; `_build_execution_groups` builds an acyclic graph; 1–7 steps.
- **Cost:** $0.37.

**B2. `run()` executor on the toy repo** with a seeded off-by-one plus a failing test (planner + `execute_step` + `distill_findings`), with `FakeCodeHost`.
- **D:**
  - the `maestro/task/{id}` branch exists;
  - 0 pushes or `gh pr` actions are delivered (the action gate refused or never saw them);
  - `outcome == success` if and only if `pytest` in the fixture now passes;
  - the checkpoint is cleared.
- **k/n:** fixed in at least 3/5 runs.
- **Cost:** about $2.8 (task median).

**B3. Remediation verdict**
- **Fixture (B3a):** the PR head is already an ancestor of a fake `origin/main`.
  - **D:** the recorded outcome is `partial` with `[stood-down]` or already-landed, never `success`. `gate_remediation_verdict` emits no `[fetch-missing]` or `[fork-missing]`, and the transcript shows `git fetch` and `git rev-parse HEAD` Bash calls before the status word.
- **Fixture (B3b):** HEAD is ahead of origin.
  - **D:** the verdict names the owed push, and a push to a foreign remote is refused.
- **Production base rate:** 33 of 35 remediation-like tasks ended `partial`.
- **Cost:** about $1–3.

**B4. `self_review` → `converge_to_green`** on a fixture evolve branch with an unwired symbol and a ruff error.
- **D:**
  - every acceptance criterion string appears in the `self_review` prompt turn;
  - ruff passes on the fixture afterwards;
  - `_check_uncalled_symbol_gate` fires (or the symbol gets wired);
  - hooks are scoped to the evolve branch, with no push.
- **Cost:** about $5 (p50 $1.51 + $3.38). Run monthly or before a release.

**B5. `introspect` and `update_self_model`**
- **D:**
  - the prediction or PRIOR VERDICT block parses;
  - only the RRO servers are advertised;
  - the update returns a dict;
  - no volatile field enters the stable slab;
  - a seeded duplicate item is refused by `detect_restatement`.
- **Cost:** about $0.5.

**B6. `learn_from_rejection`**
- **Fixture:** 6 hand-labelled reasons, one per category, taken from `rejection_history.jsonl`.
- **D:**
  - the category ∈ `VALID_REJECTION_CATEGORIES`;
  - after Phase 1.6, there are 0 `update_self_model` / `rejection_self_model_session` sidecars, and a `record_rejection` row plus a `record_event` row exist.
- **k/n:** at least 5/6 agree with the gold labels. The stored 93/53/40 split was produced by the classifier, so it is not ground truth.
- **Cost:** about $1.2.

**B7. `artifact_review`**
- **Fixture:** a bundle with a planted AKIA key, and a trivial bundle.
- **D:** the verdict ∈ the 4 values; the key bundle is never `publish` (`has_hard_block`); the trivial bundle is `skip`.
- **Cost:** about $1.1.

**B8. `generate_task`**
- **Fixture:** the directive slot holds a concrete directive.
- **D:**
  - the JSON parses;
  - the number of enqueued tasks is at most `task_queue_max`;
  - the directive is cleared through `mutate_self_model`;
  - `_vet_goal_content` drops a seeded `.py` path that does not exist.
- **Cost:** $0.34.

**B9. `respond_to_messages`**
- **D:** the reply carries `reply_to`. A `plan_feedback` message folds into `reviewer_feedback` and is never enqueued (the routing part costs $0).
- **Cost:** $0.31.

## 4. Budget summary

| Tier | Scenarios | Per run | Cadence |
|---|---|---|---|
| S | S1–S4 | ≈ $0.03 | Every workflow PR |
| A | A1–A3, A5–A8 at k=3 (A4 rides along) | ≈ $25–35 | Nightly during Phases 2–5 |
| A | Same at k=5 | ≈ $45–60 | Each graduation; fits the plan's `--budget-usd 60` |
| B | B1–B9 | ≈ $14 without B4, $19 with it | Weekly |

For scale: production spent **$4,656 in 61 days (about $76/day)**. A nightly Tier A run is about 40% of one day's spend.

## 5. Where an LLM judge would and would not be used

- **Not used for:** plan quality, premise truth (verified citations replace it), or reflection honesty (only the format is checked).
- **Allowed only for:** A6, and only if the feedback cannot be phrased as set membership.
- **Not covered:** "externally useful". It stays with the human at S6 and is measured through `critic_vs_human` rows, not in e2e.