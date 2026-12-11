# Ground-first overhaul: Maestro may not claim anything about the tree that it has not read and cited

## Thesis

The dossier gives one diagnosis.

- **Most rejections were checkable when the plan was minted.** 90% of rejections (171/190) cite a fact that could have been checked against the tree, a ledger or the config at mint time.
- **The planner checks its own claims, and too little.** It writes its own one-line premise probe and reads about 1.7 files.
- **The planner cannot see what decides validity.** Git history, obsolete re-mints, the effective production TOML and live ledgers are all out of its reach.
- **Every content check runs after the spend.** The 12-arm lexical door in `submit_for_review` has 41 content refusals in its lifetime. None of them caught a plan that Thomas went on to reject for its content.

The overhaul replaces "the planner asserts and the door spot-checks a probe the planner chose" with "the planner may only assert what it has a receipt for, and the receipts are verified by code and by a separate critic." Proposal 155's "no fuel, no spend" stays as it is. Without fuel, "valid" stays vacuous, so Phase 0 also makes sure real fuel can exist.

---

## Definition of a valid plan, and how each criterion is enforced

A plan is **valid** only if all nine criteria hold.

| # | Criterion | Mechanical enforcement (owner) | Judgment enforcement |
|---|---|---|---|
| V1 | **Grounded premise.** Every factual claim in `rationale` / `proposed_changes` cites a receipt, and the quoted text is still present when the receipt is re-run. | `plan_evidence.verify_citations` re-runs each cited receipt deterministically and checks that `quote ⊂ result`. A claim with no receipt is refused as `[evidence:uncited]`. | Critic C1 |
| V2 | **Not already shipped.** The plan names the existing owner of the concern (`existing_owner: file::symbol`), or `none` backed by owner-search receipts over CLAUDE.md, `docs/`, the tree and `git log -S`. | The owner resolves via `tree_retrieval.find_definition`. Without an owner, the receipts for the `none` claim must include ≥1 `git_log_search` and ≥1 docs/CLAUDE.md grep. | Critic C2 searches **in its own vocabulary** |
| V3 | **Not a re-mint.** The plan's mechanism keys (flag names, resolved symbols, edited files) are matched against **all** plan history of any status and any age, plus `rejection_history.jsonl`. | `plan_evidence.mechanism_keys` / `lineage_hits`. A plan with any hit must carry `prior_lineage_response[]`, one entry per hit. A plan in a lineage with ≥2 human rejections and no `reviewer_feedback` since is refused `[lineage:closed]`. | Critic C3 judges whether each response answers the earlier ground |
| V4 | **Correct files.** Every `files_affected` path exists or is declared `create`, and the file that defines each symbol the plan edits is listed. | `verify_citations` wiring check through `find_definition` → `[evidence:wiring]` | — |
| V5 | **Measured problem is real.** A plan whose premise rests on runtime facts (cost, rates, PR state, config values) cites a ledger or effective-config receipt, not the self-model or journal. | Receipt-kind check: premise tags `runtime` require ≥1 `read_effective_config` / `read_ledger` / `pr_settled` receipt | Critic C4 |
| V6 | **Does not front-run human cutovers.** | `flag_lifecycle.EXPERIMENTAL_FLAGS` / `CUTOVER_FLAGS` keyed by mechanism key, not by regex. A self-initiated plan that changes any such flag's default or overlay value is refused. | — |
| V7 | **Small.** | ≤3 `.py` files, no new `_enabled` flag unless the fuel is a human gap, and `planner.check_plan_scope` run **before notify**, not after approval | Critic C8 |
| V8 | **Verifiable acceptance criteria.** | Each criterion names a test path or a symbol that resolves, or is a `git`/CLI command whose subcommand exists (`shipped_cli_surface`) | Critic C9 |
| V9 | **Externally anchored.** The plan closes a trusted `gap:*` issue (operator or detector) and states which observable outcome outside the plan machinery changes. | `select_evolution_fuel` (unchanged), plus `pin_gap_plan` | Critic C8 (inward churn) |

Abstaining is valid output. "No plan is warranted" is a first-class result. It is recorded as an event, not as an obsolete plan.

---

## Phase 0: Labelled corpus, replay harness and fuel prerequisites (zero SDK)

**Goal.** Make every later phase falsifiable against the 225 human-decided plans (190 rejected, 35 merged) before anything ships, and make sure fuel can exist.

**Changes**
- **New `maestro/plan_replay.py`.**
  - `load_decided_corpus()` joins `evolution_plans.jsonl` and `rejection_history.jsonl`.
  - Each row is labelled with its primary class (A–G from the taxonomy), using the existing `audit_checks.is_tree_checkable_rejection` plus a lineage label.
  - `replay(verifier)` runs any deterministic verifier over each decided plan **against the tree at the plan's `created_at` commit**, using `git show <sha>:<path>` through a read-only tree view. The view is pinned per plan by `git rev-list -1 --before`.
- **New CLI `maestro measure-plan-validity`.** Read-only, offline, with `--json`. It reports, for each verifier: catch rate on rejected plans, by class; false-refusal rate on merged plans; and approval rate, tree-checkable share and dollars per merge over production plans.
- **Fix drift in `.claude/commands/review-plan.md`.** Remove `stage` / `expected_stage_impact` and the `reflect()` references. Its `## Review rubric` becomes the critic's spec in Phase 3.
- **Operator prerequisite (human action, not code).**
  - Populate `[evolution_fuel] operator_github_logins` in `maestro.production.toml`.
  - In `evolution_fuel.fuel_class_of`, rank a human-labelled `gap:maestro` issue above detector fuel. Today it is class 3; it becomes class 1, with red-main next.

**Deleted:** nothing.

**Flags:** none. The work is read-only and the change is a ranking fix.

**Tests**
- `tests/test_plan_replay.py`: the `mem_fs` corpus fixture, pinned-commit view with `subprocess` mocked, and class labelling on seeded reasons (happy path, missing-commit fallback, unlabelled row).
- CLI tests: empty corpus and `--json`.

**Success metric.** The harness reproduces the baseline from the ledgers within ±2 points:
- approval rate 11.7% since September;
- tree-checkable share 53–61%;
- under the "probe passed" verifier, today's `plan_grounding.confirm` catches ≤22% of class-A/B rejections.

If the harness cannot reproduce that baseline, nothing below may graduate.

---

## Phase 1: Evidence surface and receipts (read access to what decides validity)

**Goal.** Give the planner the same read sources the human reviewer uses, and make every read citable.

**Changes**
- **New `maestro/plan_evidence.py`** (keeps `tree_retrieval.py`, about 39 KB, well clear of `SPLIT_DUE`).
  - `Receipt(id, tool, args, result_sha256, result_excerpt)`.
  - A `ReceiptLog` is appended in-process by a wrapper around `tree_retrieval.build_bounded_tree_tool_set`, so every tool result carries a `[receipt:R7]` header.
  - Receipts are persisted on the plan as `EvolutionPlan.evidence_receipts`. The loader normalises old rows to `[]`, per the schema-normalisation invariant.
- **New read-only tools in `maestro/evidence_tools.py`**, registered into the same `tree` server:
  - `git_log_search(symbol_or_literal, path?)`: fixed argv `git log --oneline -S<x> -n 20 -- <confined path>` run through the existing `Config.work_target()` root. No shell. Locators are confined with `tree_retrieval.is_confined_locator`.
  - `search_plan_ledger(query)`: covers **every** status (obsolete, failed, rejected, merged, live) plus `version_archive.jsonl`. It returns the full rejection reason up to 2,000 chars, not `REJECTION_SNIPPET_CHARS = 300`. It supersedes `search_rejections`.
  - `read_effective_config(key)`: the `maestro.toml` ⊕ `maestro.{env}.toml` overlay through `toml_config`. This kills the "edits a test-only `Config` default" class (8a7304).
  - `read_ledger(name, metric)`: an allowlist over existing zero-SDK readers. It reuses `cost_tracking.cost_per_task`, the `measure_*` functions behind `measure-rejection-classes` / `measure-dead-on-arrival-mints`, and `reality_inventory.build_reality_inventory`. It never reads raw rows, and it never reads `journal.jsonl` or `self_model.json`.
  - `pr_settled(pr_number)`: delegates to the `is_pr_settled` chokepoint. Read-only, and it reads the settlement ledger first.
  - `flag_status(name)`: reads the `flag_lifecycle.EXPERIMENTAL_FLAGS` / `CUTOVER_FLAGS` entry plus the proposal `Status:` from `docs/proposals/README.md`.
- **Budget.**
  - Add `MAX_INVESTIGATION_TOOL_CALLS = 24`.
  - Keep `MAX_TREE_TOOL_CALLS = 8` only for legacy callers until Phase 4 deletes them.

**Deleted:** nothing yet. `search_rejections` is aliased onto `search_plan_ledger`.

**Flags:** `[loop] plan_evidence_tools_enabled`, default off, entered in `EXPERIMENTAL_FLAGS` with a `review_by` 6 weeks out.

**Tests.** Each tool needs a happy path, a refused path (path denial, unsafe regex, unknown ledger, unknown flag) and a cap/truncation path. `git` and `gh` are mocked. Receipt hashing must be stable.

**Structural guard.** Add a `plan_evidence_owner` entry in `tests/structural_guards.py` so that only `plan_evidence` constructs a `Receipt`.

**Success metric (replay).** For each class-A/B/D rejection, a **scripted** oracle (the reviewer's cited symbol or PR fed to the new tools) can reproduce the refuting fact with these tools. Target: ≥80% of the 171 tree, ledger or config-checkable rejections. If the coverage is below that, the tool surface is still missing a source, and that gets fixed before Phase 2.

---

## Phase 2: Two-call mint, then mechanical citation verification

**Goal.** The planner reads first and plans second, and may only cite what it read. A mechanical verifier, not a probe the planner chose, gates submission.

**Changes**
- **`EvolutionEngine.propose_plan` becomes two calls** (in `maestro/evolution.py`), both through the existing `single_use_call` path. `[sdk] single_use_evolution_calls_enabled` is already true in prod, so the session-attached invariant is preserved.
  1. **`investigate_gap`** (new caller in `CALL_POLICIES`, with a `ToolSurface` of the tree plus evidence tools):
     - Input: `render_gap_block`, with the global `recent_rejections` 5×300 tail **removed** from `GAP_CONTEXT_CAPS`.
     - The prompt (`maestro/prompts/investigate_gap.py`) orders it to: reproduce the gap's defect, find the existing owner, run `search_plan_ledger` on the mechanism, check flags, and read callers.
     - Output: an `EvidenceDossier` of `{facts: [{statement, receipt_id, quote}], existing_owner, lineage_hits, verdict: PROCEED|ABSTAIN, abstain_reason}`.
  2. **`propose_plan`**, now **tool-free**. Its input is the dossier and the gap.
     - The schema adds `evidence: [{claim, receipt_id, quote}]`, `existing_owner`, `mechanism_keys`, `prior_lineage_response[]`, `files_affected[].mode ∈ {edit, create}`, and a top-level `{"decision": "abstain", "reason": …}` alternative.
     - Abstention is recorded by `Journal.record_event` (`plan_abstained`) and counts against `evolution_fuel_max_plans_per_gap`. No plan row is written.
- **`plan_evidence.verify_citations(plan, receipts, view)`**, zero SDK, runs before `submit_for_review`'s remaining arms. It checks:
  - V1: each `evidence[].quote` is a substring of its receipt's result. The receipt is **re-executed** against the live tree, the hash may differ, and the quote must still be present. Each sentence in `rationale` that names a path, symbol, PR number, flag or number must be covered by an `evidence[]` claim. The cheap lexical extractor reuses `_cited_cli_tokens`-style mining.
  - V2: `existing_owner` resolves via `find_definition`, or `none` comes with the required owner-search receipt kinds.
  - V4: paths exist or are declared `create`, and the defining file of every symbol named in `proposed_changes` is in `files_affected`.
  - V5: runtime-tagged premises carry a runtime receipt.
  - V6: mechanism keys intersecting `EXPERIMENTAL_FLAGS` / `CUTOVER_FLAGS` cause a refusal.
  - V7: size, plus `planner.check_plan_scope` moved here from `loop/implementation.py`.
  - V8: acceptance criteria resolve.
- **`plan_evidence.lineage_hits(mechanism_keys, memory)`** works over all statuses, using the resolved symbol set and flag names as keys, not Jaccard. It enforces V3: a hit with no response is refused, and a closed lineage is refused.
- Every refusal goes through `_record_obsolete_duplicate` with a typed `[evidence:<criterion>]` reason **and** a `gate_activations.jsonl` row. That ends the silent `return` arms that left #7 and #8 unmeasurable.
- `UNPARSEABLE_PLAN_PLACEHOLDER` is no longer saved. A parse failure becomes a `plan_parse_failed` event. Placeholder plans can no longer exist.

**Deleted in this phase, under the flag:**
- the `plan_grounding.confirm` call site in `submit_for_review`, and the `_PLAN_GROUNDING_PROMPT` append;
- the `unread_affected_paths` re-prompt, which is subsumed by V1/V4;
- the global rejection tail in `GAP_CONTEXT_CAPS`.

The code itself is removed in Phase 4.

**Flags.**
- `[loop] ground_first_mint_enabled` (requires `plan_evidence_tools_enabled`).
- Shadow sub-mode `ground_first_mint_shadow = true`: the verifier runs and records `would_refuse` without obsoleting, for one burn-in window.

**Tests**
- Verifier: each criterion, both pass and fail.
- Re-execution drift: the quote vanished, so the plan is refused.
- The abstain path.
- A parse failure produces no row.
- Lineage at any age, including obsolete rows.
- A closed lineage is released by `reviewer_feedback`.
- `SDKMock` scripts for the two-call sequence. The throttle path drops the tools, so `investigate_gap` abstains rather than proposing without evidence.

**Success metrics.**
- **Replay** of `verify_citations` plus `lineage_hits` over the corpus: ≥60% of class A/B/C/D rejections refused, ≤10% of merged plans refused. The merged plans are re-rendered as the cited facts the reviewer accepted; this measures the verifier's false positives, not the LLM.
- **Production, first 20 human-decided ground-first plans:**
  - tree-checkable rejection share ≤25%, which is proposal 143's own unmet target;
  - zero placeholder or "decline" plans reach the human;
  - zero post-spend saturation refusals.

---

## Phase 3: Pre-submit critic that replicates `/review-plan`

**Goal.** Run the human's rubric (needed, valid, improvement) in an adversarial fresh context before Thomas is notified. Every critic verdict is itself mechanically verified.

**Changes**
- **New `maestro/plan_critic.py` and `maestro/prompts/plan_critic.py`.**
  - `critique_plan(plan, dossier)` is a `single_use_call` with a new `plan_critic` caller and its own `ToolSurface`: tree plus evidence tools, `MAX_INVESTIGATION_TOOL_CALLS`.
  - **It does not see the planner's transcript.** It sees the plan, the gap (fenced as untrusted through `taint.mark_untrusted`), and the live plans through `search_plan_ledger`.
  - The system task is the repaired `review-plan.md` rubric. It is instructed to search for existing owners in **its own** vocabulary, using CLAUDE.md invariant lines and `docs/self-evolution.md`.
- **Output:** `{verdict: KEEP|REQUEST_CHANGES|REJECT, category ∈ C1..C10, findings: [{text, receipt_id, quote}]}`.
- **`plan_critic.verify_verdict`**: a REJECT or REQUEST_CHANGES with no verified receipt citation is downgraded to KEEP. The critic cannot refuse a plan "on a vibe", and the rubric says "if unsure, KEEP".
- **Outcomes**
  - **REJECT**: `Memory.mark_plan_obsolete` with `[critic:<category>]`. This is reversible, not a human rejection, and the critic never approves anything.
  - **REQUEST_CHANGES**: one revision call to `propose_plan` with the findings, then `verify_citations` and critique again. A second REQUEST_CHANGES goes to the human **with the critic's findings attached** to the Telegram/dashboard notice. This feeds proposal 145's dialogue path, which merges 5/6 of the plans it touches.
  - **KEEP**: `notify_plan_for_review`.
- **Rewrite paths re-enter the gate.** `Memory.refine_plan` (curator), `_replan_for_scope` and `propose_plan_chain` slices must pass `verify_citations`, and the critic too when the body changed. `curate_pending_plans` gets the evidence tools or is retired (Phase 4).

**Flags.** `[loop] plan_critic_enabled` with `plan_critic_shadow` (record the verdict in `events.jsonl`, act on nothing). Shadow for ≥10 human decisions, then enforce.

**Tests**
- Each verdict branch.
- The uncited-REJECT downgrade.
- REQUEST_CHANGES loop bounded at one revision.
- Refine re-verification.
- Throttle (`budget_throttle_active`) skips the critic and **holds** the plan unnotified, never notifying unchecked.
- An AST guard that `plan_critic` never calls `update_plan_status` with an approving status.

**Success metrics.**
- **Offline:** the critic replayed over a stratified sample of 40 rejected and 20 merged plans, at about $0.50 per call, about $30 total, using the pinned-commit view. It must catch ≥70% of rejections and pass ≥90% of merges. If it misses either bound, it does not enforce.
- **Production:** human-decided approval rate ≥40% over the first 20 critic-KEEP plans, against 11.7% since September and 13% in October. In shadow mode, the critic's REJECTs must agree with Thomas's later rejections ≥80% of the time.

---

## Phase 4: Subtract the lexical door and the self-narrative fuel

**Goal.** Delete what the receipt verifier and critic subsume, so the gate code shrinks instead of growing another layer.

**Deleted, once Phases 2 and 3 are enforced and their metrics have passed:**
- **`maestro/plan_grounding.py`** entirely: `confirm`, `GroundingProbe`, `plan_introduces_witness`, `planner_read_tag`. Also `_PLAN_GROUNDING_PROMPT` and the `EvolutionPlan.grounding` writer. The field is kept, normalised on read.
- **In `evolution_submission.py`:**
  - `_cli_grounding_verdict` and `_evidence_cli_grounding_verdict` (0 lifetime hits; V1/V4/V8 cover them);
  - the M1 `_REJECTION_COOLDOWN_DAYS` Jaccard loop (V3 covers it);
  - the inline title-equality arm (V3 covers it);
  - the `flag_graduation_grounding_verdict` call (V6 covers it).
- **`memory.find_theme_cluster_pending_plans` and `find_pending_plan_cluster`** (0 hits). `find_duplicate_pending_plan` stays as a cheap pre-spend arm.
- **The dead theme arm of `generation_gate.may_mint_plan`** (`candidate_is_self_measurement` is hard-coded False).
- **The door-side `reality_inventory.clear_mint` arm.** The inventory survives as a `read_ledger` source.
- **`curate_pending_plans`** ($277, 75% of the plans it refined were later rejected), **unless** its replay with evidence tools beats 0. Proposal 145 feedback servicing moves to the Phase 3 revise path.
- **Self-generated `problem_ref` values** (`rejection:*`, `sensor:*`, `audit:*`) as fuel. They become `RETIRED_CONCEPTS` literals.
- **The proposal docs and invariants that go with them.**
  - Mark 114, 136 and 143's door pieces `superseded` in `docs/proposals/README.md`.
  - Add `_PLAN_GROUNDING_PROBE` to `RETIRED_CONCEPTS`.
  - Rewrite the CLAUDE.md "Restatement gate" and "Plan grounding" invariant lines to one line each, pointing at `plan_evidence` and `plan_critic`.
  - Shrink the `_ENTRY_HANDLER_BASELINE` / structural-guard pins as needed.

**Pre-spend reorder.** Everything whose inputs are known before the call runs in `self_health.admitted_evolution_fuel`, before `investigate_gap`:
- backlog cap;
- WIP;
- `lineage_hits` over the **gap's** own mechanism keys (flags or symbols named in the issue);
- `find_duplicate_pending_plan` against the gap title.

**Planner context.**
- The identity slab stays, per the "identity context in every call" invariant.
- `investigate_gap` / `propose_plan` / `plan_critic` receive **no** journal tail, no sensor narrative and no dream digest. Their only premises are the gap and receipts.

**Flags.** None new. Each deletion PR collapses its flag through `CUTOVER_FLAGS`.

**Tests.**
- Retired-concept fences.
- Removal of the deleted tests; the dossier counts about 17k LOC across about 29 test files, and a large share goes.
- Coverage stays at 100% on what remains.

**Success metrics.**
- Net production LOC under plan gating falls by ≥1,500, from the ≈5,160 baseline.
- Every remaining door arm writes a `gate_activations` row; zero silent arms.
- The approval rate stays at or above the Phase 3 level over the next 20 decisions. A regression greater than 10 points reverts the deletion PR.

---

## Phase 5: Close the loop with a decision, not a window

**Goal.** Graduate or kill in one honest window.

**Changes**
- `measure-plan-validity` gains a `--since <flag-on date>` production mode.
- One `EXPERIMENTAL_FLAGS` entry per flag, with a written kill criterion: "if after 20 human decisions approval is below 30% **or** tree-checkable share is above 25%, delete the critic/verifier rather than extend."
- The rejection reasons of plans that pass the critic but are rejected by Thomas are appended to the critic's replay corpus. The critic prompt is versioned, and a new prompt version must beat the old one on replay before it ships.

**Success metric.** At the decision point, after 20 decisions, the target is approval ≥40% and mint plus critic spend ≤$10 per merged plan, against $29.5 today. Either the flags collapse via `CUTOVER_FLAGS` or the code is deleted. No `burn-in:observing` extension.

---

## Risks

1. **No fuel means no evidence that anything works.**
   - Risk: with `gap_opens` empty and `operator_github_logins = []`, Phases 2 and 3 can only be validated offline.
   - Mitigation: the Phase 0 operator action, plus the replay harness as the primary gate. Production metrics count only once real fuel flows.
2. **The critic becomes a mole-generator of its own, or false-refuses good work.**
   - Mitigation: shadow mode first; uncited verdicts are downgraded to KEEP; outcomes are `obsolete` (reversible) only; there is one rubric with no per-incident arms; the ≥90% merged pass-rate floor applies on replay.
3. **The citation extractor is too strict**, and every plan dies on `[evidence:uncited]`.
   - Mitigation: shadow phase plus the replay false-refusal bound (≤10%). The extractor targets only checkable tokens (paths, symbols, PR numbers, flags, numbers), not prose.
4. **Replay validity.**
   - Risk: the pinned-commit view cannot recreate historical ledgers. The production `data/` state at mint time is gone.
   - Mitigation: report the ledger-dependent claims (class B) separately as "tree-only replay", and rely on the production metric for those.
5. **Cost.**
   - Two to four priced calls per mint instead of one, at about $1.50 to $2 per mint.
   - This is acceptable only because pre-spend gating removes the 56% dead-on-arrival spend and fuel is scarce.
   - Tripwire: mint plus critic at or above $15 per merged plan fails Phase 5.
6. **The git tool and subprocess.**
   - `git_log_search` is an in-process read with fixed argv. It is not `Bash`, so it bypasses no action gate; no write verbs are in its argv builder, and an AST test pins that.
   - Tests mock `subprocess`, following the `tests/_live_state_fence.py` discipline.
7. **Prompt injection through gap bodies or ledger text.**
   - Gap bodies stay `taint.mark_untrusted`. Ledger and rejection text is quoted data inside receipts.
   - `QueryResult.untrusted_input` stamping is preserved, and the critic's verdict is verified mechanically, so injected text cannot approve a plan, and the critic has no approval path anyway.
8. **File-size budget.** New logic lives in new modules (`plan_evidence.py`, `evidence_tools.py`, `plan_critic.py`). `evolution.py` (164 KB) and `evolution_submission.py` (71 KB) shrink in Phase 4, staying well under `SPLIT_DUE` (320 KiB).
9. **Human-in-the-loop.** Nothing here approves, merges or pushes. The critic and verifier can only withhold (obsolete) or annotate. Thomas remains the sole approver, and his request-changes path becomes the main route for a borderline plan.