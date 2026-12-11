# Report: what the human counts as a valid evolution plan, and what Maestro's planner doesn't check

## 0. Bottom line

- **The human's definition.** In `.claude/commands/review-plan.md` / `review-plans.md` (`## Review rubric`), a plan earns KEEP "only when it is **needed and valid and an improvement**; any of the reject signals is sufficient to reject." Every verdict has to rest on evidence the reviewer gathered first-hand: the live tree, the other pending plans, the rejection and version history, and git log.
- **Maestro has no step that applies this rubric before a plan reaches the human.** What it has instead:
  - a planner prompt that only *asks* for grounding;
  - a planner-chosen single grounding probe;
  - about 15 deterministic lexical refusal arms in `submit_for_review` (`maestro/evolution_submission.py`).
- **The human keeps rejecting the same classes.** Since 2026-09-01 there were 135 human rejections against 18 merges. Applying the repo's own `is_tree_checkable_rejection` regexes (`maestro/audit_checks.py`) to the full `rejection_reason` text: 92/135 (68%) are "already shipped / false premise", which one tree read settles. Adding duplicate/lineage, wrong-wiring-file and human-gated-cutover signals, **116/135 (86%)** fall into classes a critic with tree, ledger and registry access could have caught.
- **The procedure can be ported.** Most of the tools already exist in `maestro/tree_retrieval.py`. What's missing is three read sources (git history, the full plan ledger including obsolete rows, and live-data sensors), a larger call budget, and a *separate adversarial critic call* in place of the planner checking itself.

---

## 1. The human's checklist (quoted from the skills, then from what the rejections show)

### 1a. The written rubric (`review-plan.md`, `## Review rubric`)

> **Needed** — addresses a real gap, bug, or capability that the tree does *not* already cover. The `rationale` points at a concrete problem, not a restatement of existing behavior.
> **Valid** — technically sound and consistent with the load-bearing invariants … Cites files/symbols that actually exist. `acceptance_criteria` are concrete and testable (not vacuous).
> **Improvement** — a net gain in capability or clarity that outweighs its cost, and it is small and focused ("one thing well") …

Reject signals:

> **Already done** … cite the file/symbol that implements it. **Duplicative** — overlaps another pending plan … or re-proposes a recently merged or already-rejected idea. **Overly complex** — adds a flag, knob, module, or abstraction disproportionate to the benefit … **Not needed / churn** — solves a non-problem, or only touches its own measurement/scaffolding (a plan to measure the measuring) … **Invalid** — conflicts with a load-bearing invariant or an AST-enforced guard, cites files/symbols that do not exist …

The required evidence-gathering (step 2, "Gather review context"):

> **The current tree** — open the files it names in `files_affected` and the symbols its `proposed_changes` describe. A plan proposing something the code *already does* is dead weight (the self-referential proposal-mill failure mode).
> **The other pending plans** — cross-compare … to catch a theme-clustered / restated duplicate that slipped past `detect_restatement` / the saturation guards.
> **What already landed or was already rejected** — `git log --oneline -30`, `data/version_archive.jsonl`, `data/rejection_history.jsonl`, `maestro list-versions`.

Discipline rules: "Cite the specific evidence … never a vibe"; "If you are genuinely unsure, default to KEEP"; "When the idea is sound and only the body is wrong, prefer REQUEST_CHANGES over REJECT."

### 1b. Sibling skills add more criteria

- **`/plan`** (`## Ground the concern in today's tree`):
  - "Read the implicated functions **in full, plus their direct callers**."
  - "If the behavior is **not** reproducible in today's tree … stop with `error=concern_not_reproducible`, cite … `git log -S<symbol>`."
  - "Check the config surface … Reusing a key beats adding a rival one."
  - Its `### Forbidden remedies` includes "Adding one more special-case gate or marker to an existing pile for this one symptom — that is the next mole."
  - It also says "A plan whose `Implementation steps` exceed roughly seven entries is a signal the increment was not cut."
- **`/propose`** (`## The honesty valve`): "The command must be willing to return 'this does not need a proposal.'" It also requires falsifiability, meaning a named production metric with a stated measurement window.
- **`/plan-proposal`** (picker skip rules): "`burn-in` means all the behaviour-code has landed and only human-gated graduation/decommission steps remain … not planning fodder." `/graduate-proposal` repeats this: "Graduation stays human-in-the-loop."
- **`bug-fix-backlog` workflow** (`.claude/workflows/README.md`): every verdict is independently verified. "a plan verdict gets a failing regression test … plus a read-only skeptic … a close verdict needs two refuters with different lenses."
- **CLAUDE.md Evolution Protocol**: "Keep each evolution small and focused — one thing well. Build on what works … set `source_task_id`."
- **`OBJECTIVE_PROMPT`** (`maestro/prompts/defaults.py`): "Self-improvement is justified only by the gap it closes or by a material measured saving." `_OBJECTIVE_DISCIPLINE` adds: "first name the specific shipped symbol … that your change extends or would collide with, or state explicitly that none exists."

### 1c. The checklist the human actually applies

Derived from the 135 human rejection reasons since Sep 2026. The reasons average 1,714 characters; categories overlap.

| # | Check | Evidence the human uses | Rejections hitting it |
|---|---|---|---|
| C1 | **Premise true against the live tree** (claimed absence or defect really exists) | reads the cited symbol, e.g. `cmd_pr_owed_act` already calls `load_settled_prs` (d93ef79536c4) | false-premise regex: 68 |
| C2 | **Not already shipped** | names the shipping symbol, e.g. `_pre_mint_generation_verdict` (408d4f55d415, 43082c6acef5, 713d1203e354: same "pre-spend saturation gate" minted 3+ times) | already-shipped regex: 39 |
| C3 | **Not a re-mint of a rejected or obsoleted lineage, at any age** | lists sibling plan ids: "minted ~20 times" (bd6d35227515), "rejected five times" (9e61603aedaf), "fourth mint of a thrice-rejected idea" (d9d2bdada7eb) | dup/lineage: 77 |
| C4 | **Measured problem exists in live production data** | replays sensors over `task_history.jsonl`, `usage.jsonl`, `cost_samples.jsonl`: "ratio=0.0 … at every window" (abffe22ab5cb); "introspect … $0.0119/iter, 6th by spend" (eabe07e6426d); "replayed … 845 plans … never would have fired" (026496fea5a3) | cites live data / replay: 75 |
| C5 | **`files_affected` contains the real wiring file** | "submit_for_review lives in maestro/evolution.py … files_affected omits it" (e992fdcdbcf9, cf0b61063316) | wrong-wiring: 20 |
| C6 | **Doesn't front-run a human-gated cutover or burn-in** | `EXPERIMENTAL_FLAGS` `review_by`, proposal status `burn-in` (bd6d35227515, 34088ff029d6) | 10 |
| C7 | **Doesn't contradict a settled design decision or proposal direction** | "struck as 'Superseded by 143 step 4'" (d4b40900e4d4); "against the accepted direction of proposal 143" (e58d2a492415) | (in C3) |
| C8 | **Not inward churn / another gate on the pile** | "This is the fourth door gate keyed on …" (e58d2a492415); "pure inward scaffolding with no external-observable gain" (0cab02e5e1fb) | not-needed: 27 |
| C9 | **The mechanism provably works** (sometimes verified empirically) | "Verified empirically: … raises `ImportError`" (3dd7cb3bcbb3); "polarity backwards" (2f63f0b16c09) | ~7 |
| C10 | **Respects safety invariants** | "re-adds the exact safety hazard" (9e61603aedaf: ruff+mypy green ≠ CI green) | ~7 |

---

## 2. What Maestro checks before submitting, compared with the human

The pipeline today: `evolve` → `select_evolution_fuel` → `EvolutionEngine.propose_plan(gap=…)` (`maestro/evolution.py`) → `submit_for_review` (`maestro/evolution_submission.py`) → human.

| Human check | Maestro equivalent | Gap |
|---|---|---|
| C1/C2 premise and shipped | **Planner prompt only**: `_GROUNDED_PLANNING_PROMPT` says "confirm that every files_affected path and every symbol you cite exists, and that the capability you propose is not already present". **Door**: `plan_grounding` checks *one probe the planner picks itself* (`SYMBOL_ABSENT`/`BEHAVIOR_ABSENT`/`DEFECT_PRESENT`/`LINT_PRESENT`); `generator_reality_grounding` checks only *declared* `new_capability_names` / `problem_ref`. | The planner grades its own homework and picks which claim gets verified. The read budget is `MAX_TREE_TOOL_CALLS = 8`. **Of the 45 human-rejected plans since Sep that carried `grounded_reads`, every one recorded 1–4 reads, and 43/45 left at least one `files_affected` entry unread.** Proposal 150's re-read re-prompt only fires for `.py` files and is limited by the same budget. |
| C3 lineage | `find_duplicate_pending_plan` / `is_plan_restatement` (content-word Jaccard over live plans); M1 rejection cooldown, **`_REJECTION_COOLDOWN_DAYS = 7`**; `is_source_task_recited`; exact title match | Lexical and time-limited. The human treats a 20× re-mint as a duplicate regardless of age or wording. Obsolete plans (655 rows) aren't in the corpus at all. The planner sees only `GAP_CONTEXT_CAPS["recent_rejections"] = GapCap(5, 300)`: 5 reasons × 300 chars, against human reasons averaging 1,714 chars, so the evidence half of each reason is cut off. |
| C4 measured problem | `reality_inventory` (declared `problem_ref` only). The value-claim arm (`[value-refused:*]`) is **retired** (`audit_checks.py` lists it as "the retired value-claim admission arm"). | Nothing queries live sensors (`usage.jsonl`, `task_history.jsonl`) to confirm the problem is real. The tree tools can't read `data/`. |
| C5 wiring file | none | Nothing checks that the file which *defines* the edited or called symbol is in `files_affected`. `find_definition` exists, but nothing on the door side uses it this way. |
| C6 human-gated cutover | `flag_graduation_grounding_verdict` (`maestro/flag_lifecycle.py`): regex on `_FLAG_FLIP_INTENT_RE` and `EXPERIMENTAL_FLAGS` `review_by` | Lexical and bypassable. Pending plan **9346a4c1fcbc** ("Promote curate_skip_serviced default to on…", 2026-10-10) re-mints rejected 34088ff029d6 and reached the human queue. The door was regex-patched afterwards (#4607, 2026-10-12, commits 5ce8d2647 and b6462f588), which is the whack-a-mole pattern. Proposal burn-in status (`docs/proposals/README.md`) is never consulted. |
| C7 design direction | none | — |
| C8 inward churn | `OBJECTIVE_PROMPT` prose; proposal 155 now requires a gap issue | 806/895 plans (90%) touch only `maestro/`, `tests/`, `docs/`, `maestro.toml` or `CLAUDE.md`. |
| C9/C10 mechanism and safety | `check_plan_scope` (verification-verb presence), acceptance-criteria count | Neither checks whether the mechanism actually works. |
| Post-submission | `curate_pending_plans` (prod `curate_every = 5`) has an `obsolete` verdict | Its prompt asks it to "make the human reviewer's decision easier", not to apply the rubric. In prod it has **no tree tools**, because `grounded_planning_callers = ["propose_plan"]`. |

**Structural diagnosis.** Each human rejection class has been answered by adding another deterministic door arm, regex, or flag: plan grounding (114), reality grounding (136), CLI grounding, flag graduation, recited-source, rejection tool (143), re-read (150). The human's own rubric calls that "the next mole". The rubric itself is semantic and evidence-gathering, and it has never been put in the loop. Rejection reason e58d2a492415 says it directly: "This is the fourth door gate keyed on what the planner did or did not ground."

---

## 3. Can the review-plan procedure become an in-loop critic?

Yes. It is mostly read-only reasoning over sources Maestro already owns.

| Step in review-plan | Tool needed | Exists? |
|---|---|---|
| Open `files_affected` and cited symbols; read callers | `read_source`, `find_definition`, `grep_source` | **Yes**: `tree_retrieval.TOOL_READ_ALLOWED_DIRS` covers `maestro`, `tests`, `docs` (so the proposal README and status are readable), plus root `*.md` / `maestro*.toml` |
| Shipped CLI surface | `list_cli_surface` | Yes |
| Rejection lineage | `search_rejections` (`REJECTION_MAX_MATCHES = 20`) | Partial: rejected plans only. Needs **obsolete** rows (refused re-mints) and `version_archive` (merged), with no 7-day expiry |
| Other pending/live plans | plan-ledger read | Partial: `select_live_plans` exists, but isn't exposed as a tool |
| `git log -S<symbol>` / recent merges | read-only git query | **Missing** from the tree surface |
| Flag lifecycle, `review_by`, proposal burn-in | `read_source` on `maestro/flag_lifecycle.py`, `docs/proposals/README.md` | Yes (readable), but the critic has to be told to check them |
| Live-data sensor reads (C4) | sensor tool over `data/` (reusing `measure_*` functions and `reality-inventory`) | **Missing**: only `read_reality_inventory` |
| `gh` | not needed: review-plan is dashboard-based and Maestro holds the plan in-process | n/a |
| Budget | review-plan reads tens of files | `MAX_TREE_TOOL_CALLS = 8` is too small. A critic needs roughly 20–30 calls |

**Constraints from the invariants:**
- The critic has to be a session-attached main-phase call (`query_on_session`) or go through `single_use_call`.
- Its tools stay read-only, which `tree_retrieval` already guarantees.
- It may only land `obsolete` through `mark_plan_obsolete` (reversible, never a human-facing rejection). It must never approve. That keeps human-in-the-loop intact.
- Plan text from a gap issue is untrusted (`taint.mark_untrusted`).

**Recommended shape** (for the overhaul plan to adopt):
1. **Run a separate adversarial critic after `propose_plan`, before `submit_for_review` notifies the human.** It gets a fresh context (not the planner's session), the review-plan rubric verbatim as its system task, and the extended tool surface above. Output: `KEEP | REQUEST_CHANGES | REJECT` plus `category` plus **required citations** (file::symbol, plan id, or sensor reading). Then mechanically check each citation: the symbol resolves via `find_definition` and the plan id exists. That way the critic can't pass or reject on a vibe. REJECT → `obsolete` with `[critic:<category>]`. REQUEST_CHANGES → one replan, then re-critique. KEEP → human.
2. **Calibrate offline before turning it on.** The ledger is a labelled dataset: 135 human rejections with reasons and 18 merges since September (190/35 all time). Backtest the critic on them. Gate graduation on, for example, catching at least 70% of the tree-checkable rejections while passing at least 90% of the merged plans. This follows the "falsifiability" requirement in `/propose`.
3. **Once the critic proves equivalent, retire lexical arms it subsumes** (flag-graduation regex, CLI-evidence regex, restatement Jaccard as primary). This follows `/propose` "Retire the moles."
4. **Give the planner the human's evidence, not just more rules.** Feed lineage at full reason length (not 5×300 chars) and include obsolete re-mints. Give it the `find_definition` → wiring-file check.

## 4. Context the overhaul plan must handle

- **Evolution has been silent since proposal 155 shipped.** The last plan was minted 2026-10-10 12:35. The last loop log line before shutdown (2026-10-15 18:42) reads `Evolution fuel: no admissible gap issue (0 skipped) — standing down`. So right now no invalid plans reach the human because no plans are made at all. The critic is what keeps plans valid once gap fuel flows again.
- **The review-plan skill has drifted from the current schema.** Its rubric still says "respecting the stage model" and "skips or rushes an evolutionary stage", but proposal 148 deleted the stage type (commit 13948fa59). Its JSONL fallback prints `p.stage` and `p.expected_stage_impact`, and neither field exists on today's `EvolutionPlan` rows. It also references `RejectionCategory` aggregation into `reflect()`, but `reflect` was deleted by proposal 155. These need fixing before the rubric is reused as the critic's spec.
- **Two plans are still pending.** 9346a4c1fcbc is a premature-graduation re-mint that slipped through the door. 02595f9c588b is a dedup for the priced reflection.

**Key files:** `/home/maestro/maestro.dev/.claude/commands/review-plan.md`, `/home/maestro/maestro.dev/.claude/commands/plan.md`, `/home/maestro/maestro.dev/maestro/evolution.py` (`propose_plan`, `_gap_context_inputs`), `/home/maestro/maestro.dev/maestro/evolution_submission.py` (`submit_for_review`, `_REJECTION_COOLDOWN_DAYS`), `/home/maestro/maestro.dev/maestro/tree_retrieval.py` (`MAX_TREE_TOOL_CALLS`, `search_rejections`), `/home/maestro/maestro.dev/maestro/prompts/grounded_planning.py`, `/home/maestro/maestro.dev/maestro/flag_lifecycle.py` (`flag_graduation_grounding_verdict`), `/home/maestro/maestro.dev/maestro/audit_checks.py` (`is_tree_checkable_rejection`), `/home/maestro/maestro.dev/maestro/evolution_fuel.py` (`GAP_CONTEXT_CAPS`), `/home/maestro/maestro.dev/maestro/prompts/curate_plan.py`, `/home/maestro/maestro.dev/docs/proposals/core/155-gap-fed-evolution.md`.