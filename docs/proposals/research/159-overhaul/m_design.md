## A. Multi-step evolution plans (proposals of ordered slices)

### A.1 Starting point

- **The code is present but has never run.** Proposal 118 is wired end to end: `EvolutionProposal`, `parent_plan_id`/`phase_index`, `submit_proposal_chain`, `next_eligible_slice`, `_advance_slice_rollouts`, `promote_slice` and `list-proposals`. It sits behind `multi_pr_proposals_enabled`, which is false everywhere.
- **Production has no chain data.** In `data/evolution_plans.jsonl`, 0 of 895 rows have a parent, and there is no `evolution_proposals.jsonl`.
- **There is demand.** 114 plans touched more than 3 core files. They merged 6% of the time, against 18% for plans with 3 or fewer core files. All 114 would be refused by V5's 3-file limit, so a proposal is the only legitimate place for that work to go.
- **Three defects have to be fixed first:**
  1. `_slice_pr_settled` reads `MergeTruth.settled`, which is true for a closed-but-unmerged PR. So a PR Thomas closes still advances the chain and can mark it `complete`.
  2. `sweep_expired_pending_plans` ages a slice from `created_at`, not from when it was promoted.
  3. `promote_slice` skips every check. It only flips the status.

### A.2 Author contract (S3)

The S3 flat schema's `decision` enum becomes `plan | proposal | no_plan`. `propose_plan_chain`'s separate prompt and schema are deleted, and the single S3 author emits:

```
decision: "proposal"
proposal_title, proposal_goal
slices[1..5]: {                      # _MAX_PROPOSAL_SLICES stays 5
  kind: change | rollout | observe | promote | collapse | retire | rollback
  title, edits[{path, symbol, mode}], acceptance_criteria[{text, verify_ref}],
  depends_on: [slice_idx],           # v1: must equal [idx-1] (serial)
  ships_alone: str,                  # what is useful if the chain stops here
  observation: ObservationContractSpec | null   # required on kind=observe
}
answers_prior[], out_of_scope[], evidence[]
```

- The author may emit `change`, `rollout` and `observe` freely.
- `promote`, `collapse`, `retire` and `rollback` are **lifecycle kinds**. The author may emit them only when the fuel is `observation-due` (see B.5).
- A slice's `edits[]` may use `mode: create` for a file that an earlier slice creates. V4 resolves those paths against a *virtual tree*: the current tree plus the creates declared by predecessor slices.
- `depends_on` is accepted now so the schema can stay stable. In v1, S4 refuses anything other than a strict serial chain. That matches the one-slice-open rule in `next_eligible_slice`.

### A.3 S4 and the critic, per slice and for the whole proposal

**Per slice (zero SDK).**
- V4 runs over the virtual tree.
- V6 requires at least one criterion with a `verify_ref` that resolves.
- V5 caps each slice at 3 core files. For lifecycle slices, the files listed by `lifecycle_edits.required_edits(flag, verb)` (B.6) do not count toward the 3.

**Whole proposal (new `plan_validity.check_proposal`).** Each check below refuses with the tag shown.

| Check | Refusal tag |
|---|---|
| Union of core files over all slices ≤ 3. Such a change should be a single plan. | `[invalid:V5:unneeded_split]` |
| Union of core files ≤ 15 | — |
| Every slice has a non-empty `ships_alone` | — |
| Two slices edit the same symbol without one depending on the other | — |
| A slice adds a `Config` `bool` field but the proposal has no matching `observe` slice and contract. This would leave a flag landed and never decided. | `[invalid:V6:no_contract]` |
| A `rollout` slice without a contract (port of `/rollout`'s `window_criteria_missing`) | — |
| A `rollout` slice without a `PROD_ONLY_CANARIES` justification (port of `/rollout`'s `canary_unjustified`) | — |

S4's single fix turn applies to the whole proposal.

**Critic (S5).** The panel sees the whole decomposition: the goal, the ordered slices and their contracts.
- R1 asks whether the goal is needed and not already shipped.
- R3 always runs on a proposal. Its rubric: is the order sound, does each slice deliver its `ships_alone` claim, and does the observation contract measure the goal's claim?

A slice is not critiqued separately at mint.

**At promotion.** Promotion of slice k+1 enters the "trigger-only refresh" ladder with a new trigger, `PROMOTION`. It runs zero-SDK S4 against `origin/main`, plus the L1/L3/L6 lenses restricted to the slice's paths and keys.
- **Clean:** restamp `base_sha` and notify, with no priced call.
- **Defect:** run the priced `revise` workflow. Its inputs are the slice, the predecessor's merged diff (`VCSClient`) and the approved decomposition. Then re-run S4, then only the critic lenses whose inputs changed (R1 if the merged diff touches the slice's nouns), then `Memory.refine_plan` to restamp the content hash, then notify.
- **Second S4 failure:** the proposal goes to `paused`, and Thomas gets an ask (A.7). The chain is never auto-abandoned silently.

### A.4 Approval and content-hash binding

- **Head slice.** `compose_review_message` gains a proposal block: the goal, the numbered slice titles with each slice's `kind` and core paths, and each observation contract in one line.
- **What approving the head records.** It approves the head's `expect_content_hash`, as it does today. It also records `EvolutionProposal.approved_decomposition_hash`, a hash of the goal plus the ordered `(kind, title, sorted core paths, contract_hash)` tuples.
- **Every later slice** still needs its own approval with `expect_content_hash` (V9 is unchanged). Its review message shows how it differs from the approved decomposition. A slice whose core paths fall outside its approved tuple carries a `DRIFT` banner, and that drift is an R3 input at promotion.
- **`observe` slices need no approval.** They carry no code: they move to a new inert status, `observing`, and stay there until a verdict row exists. `observing` is excluded from all pending and approve surfaces, following the `sliced`/`drafted` precedent.
- **`rollout` slices need approval,** because they change production behaviour.
- **Dashboard.** The plan card shows "slice k/N of <proposal_title>". Browser tests cover the new statuses being absent from `/api/plans/pending`.

### A.5 Admission, lineage, base branch

**Admission (`admit_mint`, cap 2).**
- A proposal takes **one slot** while any of its slices is `drafted`, `pending_review`, `approved` or `implemented`.
- `sliced` and `observing` slices take **zero** slots, so a 30-day observation window does not block new mints.
- Promotion is not a mint. It never calls `admit_mint`, so a chain cannot stall behind two unrelated pending plans. Implementation of a promoted slice is still bounded by `max_open_evolution_prs`.
- `sliced`, `observing` and `drafted` stay in `_GAP_LIVE_STATUSES`, so there is one live chain per gap. `count_gap_attempts` keeps counting one attempt per chain.
- New `[loop] max_observing_features = 4` bounds concurrent observation windows. It is checked at mint time when a proposal contains a `rollout` slice.

**Lineage (`plan_lineage`).**
- A proposal's key set is the union of its slices' `mechanism_keys`, plus `proposal:<id>`.
- A human rejection of any slice writes into the proposal's lineage. A later re-mint of an abandoned proposal's goal therefore hits the union keys as class C.
- Lifecycle slices add `flag:<name>:<verb>` keys, where `verb` is one of `flip|collapse|retire|rollback`. The roughly 41-plan `pre_mint_generation_gate_enabled` family then collapses into one CLOSED key. Only an observer verdict or a human invitation reopens it.

**Base branch.** There is no stacking. Each slice branches fresh from `origin/main` after its predecessor has **landed**.
- `_slice_pr_settled` becomes `_slice_pr_landed` and reads `is_pr_settled(n).branch_landed`. The all-settled check that marks a proposal `complete` reads the same field.
- Why not stack: stacked bases need base retargeting and merges in a fixed order. Production has `task_branch_reuse_enabled = false`. The one-open-slice rule already makes the chain serial.
- The cost is one review cycle per slice, at most 5 per proposal.

**Memoize per iteration.** Results of `_advance_slice_rollouts` are memoized per iteration with a dict keyed by `pr_number`, so each slice's PR is read once.

### A.6 Status additions

| Change | Detail |
|---|---|
| New `PlanStatus` | `observing` |
| New `EvolutionProposalStatus` | `paused` |
| Removed `EvolutionProposalStatus` | `slicing` (never used; normalised on read) |
| New `EvolutionPlan` field | `promoted_at`; the expiry and AGE clocks read `promoted_at or created_at` |
| New `EvolutionPlan` field | `slice_kind` |
| New `EvolutionProposal` fields | `approved_decomposition_hash`, `paused_reason` |

All new fields are normalised on read, per the schema-normalisation invariant.

### A.7 Failure semantics

**These outcomes pause the proposal and ask Thomas.** No dormant slice is retired.
- A slice is rejected by Thomas.
- Its PR is closed without merging (settled but not `branch_landed`).
- It fails with its retry budget spent.
- It fails S4 twice at promotion.

The ask is a `[gap-decision #N]` with three answers: `replan`, `abandon` or `hold <date>`.

| Answer | What happens |
|---|---|
| `replan` | Runs `revise` over the **remaining** slices from the current tree, with the rejection reason as input. This counts as the gap's next attempt under `max_plans_per_gap`. |
| `abandon` | The proposal becomes `abandoned` and its dormant slices `obsolete`. |
| `hold <date>` | The proposal stays paused until that date. |

**No answer** within `refresh_obsolete_age_days` (21) → `abandoned`, with one notice to Thomas.

**Abandoning a chain that already landed a default-off flag** does not leave dead code behind. The flag's contract (B.2) has a deadline that runs from landing, so the observer later opens retire fuel for it.

### A.8 Reused vs deleted

**Reused, with the changes listed:**
- `EvolutionProposal` and `get_slices_for_proposal`.
- `submit_proposal_chain`: now takes the validated workflow output. It keeps the rule that a refused head persists nothing.
- `next_eligible_slice`: now uses landed semantics and `slice_kind`.
- `_advance_slice_rollouts`.
- `promote_slice`: now routed through the refresh ladder.
- `slice_ended_without_pr`: now ends in `paused`, not `abandoned`.
- `pin_gap_plan`, the `_sibling_slice_ids` exemptions (until Phase 6), `list-proposals` and `format_multi_pr_rollout_summary`.

**Deleted:**
- The prompt and schema of `propose_plan_chain`.
- The post-approval `_slice_scope_rejected_plan` path. Scope and V5 now run at draft time; the defensive re-check in `implement_plan` obsoletes the plan instead of slicing it.
- The `slicing` status.
- The stale "nothing calls this yet" docstrings.
- The **`multi_pr_proposals_enabled` flag**. It folds into `plan_workflow_enabled`: proposals can only come out of the workflow, so with the workflow off nothing is minted and `_advance_slice_rollouts` is a no-op over zero rows. Removing it subtracts one flag.
- Proposal 118 moves to `superseded` (by 159). The flag gets a `RETIRED_CONCEPTS` entry.

---

## B. Feature lifecycle: promote or retire after observation

### B.1 Starting point

- **Registries.** 47 `EXPERIMENTAL_FLAGS` (32 with `gate=None`), 10 `CUTOVER_FLAGS` (none with a divergence gate), 32 `PROD_ONLY_CANARIES` and 4 `PROD_ONLY_DISABLED`.
- **Observation criteria exist only as prose.** There are 20 canary-criteria subsections in `docs/self-evolution.md` and no evaluator.
- **`audit-flags` cannot judge anything.** It reads the last 100 `gate_activations` rows, which cover only 2026-10-09 to 10-11, and ignores `action`. Because no cutover flag has a gate, `recommend_collapse_eligible` can never be true.
- **Forcing functions are inert.** `find_overdue_flags` checks against `FREEZE_DATE = 2026-10-15`. `flag_horizon_display_enabled` has never been on.
- **Evidence exists that nothing reads.**
  - `calibration_verdict_authority` has `agree` 414 and `diverged` 119.
  - Four live canaries have fired 0 times; two of them have been live for 98 days.
  - Nine horizons fall on 2026-10-31 (proposals 090 ×4, 124, and the 4 `PROD_ONLY_DISABLED` entries).
- **Human-rejected flip plans: 13**, with about 72 re-mints of a single flip. The rejections give one remedy: evidence first, the full mechanism set (a)–(h), sequenced with the decommission step.

### B.2 `ObservationContract` (typed, in code, content-hashed)

```python
@dataclass(frozen=True)
class ObservationContract:
    flag: str                                   # Config field
    treatment: Literal["enable","disable","cutover"]
    reader: ReaderRef                           # name + frozen args, from READER_REGISTRY
    comparison: Threshold | BaselineDelta       # BaselineDelta: pre-window same-length reading frozen at start
    min_samples: int                            # in the reader's unit (rows, decided plans, iterations)
    window: Window                              # min_{iterations|decided_plans|days} AND max_days (deadline)
    promote_if: Rule                            # e.g. Wilson-80% lower bound >= x
    retire_if: Rule                             # e.g. Wilson-80% upper bound < y
    tripwires: tuple[Tripwire, ...]             # any hit -> immediate TRIPPED -> rollback
    falsifier: str                              # one line, rendered in dossier
    paired_flags: tuple[str, ...]
    decommission: DecommissionSpec              # off_path_symbol(s) / feature symbols to delete per verb
    llm_affecting: bool
    live_scenarios: tuple[str, ...]             # ids in tests/live/scenarios; required iff llm_affecting
```

**Where contracts are attached.**
- Add `contract: ObservationContract | None` to `ExperimentalFlag`, `CutoverFlag` and `EnvOverlayCanary`.
- The 47 + 10 legacy entries get contracts by hand in one PR, transcribed from the existing criteria subsections and proposal docs. A threshold is never invented: an entry without written criteria gets `contract=None` and an `UNMEASURABLE` reading.
- For every `CutoverFlag`, the reader must be a divergence reader. A flag that cannot have one is `stage="retain"` or `UNMEASURABLE`.

**Structural tests.**
- Every `EXPERIMENTAL_FLAGS` entry added after a baseline has a contract.
- The grandfathered set (`_CONTRACTLESS_BASELINE` plus `_UNMANIFESTED_DEFAULT_OFF`) can only shrink.
- Every `live_scenarios` id exists.
- `llm_affecting` is true for any flag that is read in a module reachable from a `CALL_POLICIES` caller, checked by an AST import walk.

### B.3 Reader allowlist (one registry, shared with Phase 5)

`maestro/observation_readers.py::READER_REGISTRY` is the single owner of zero-SDK metric readers. Phase 5's `evidence_tools.read_ledger_metric` uses the **same** registry, so there is one allowlist rather than two.

| Reader | Meaning |
|---|---|
| `gate_rate(gate, num_actions, den_actions)` | Rows since the window start, split by `action`. This replaces "last 100 rows". |
| `plan_validity(metric)` | `accept_rate`, `premise_accuracy`, `remint_rate`, `refusals_by_vtag`, `usd_per_accepted` |
| `cost_by_caller(caller)` | — |
| `dead_on_arrival_mints`, `planning_grounding` | Folded into `plan-validity` in Phase 0 |
| `tool_surface(caller)` | — |
| `replay_result(validator, split, sha)` | Reads rows that `maestro plan-eval --record` appends; operator-run, zero SDK for deterministic validators |

Rules for every reader:
- It is pure over ledgers with an `as_of` cutoff, and returns `Reading{value, n, unit, interval}`.
- It does no host calls and no fetch.

### B.4 Ledger and observer

**Ledger: `data/observations.jsonl`.**
- Append-only, appended under `file_lock`.
- Excluded from `Memory.archive()`, like `events.jsonl`.
- Row kinds: `started`, `sample`, `verdict`, `extended`, `fuel_opened`, `decided`.
- Every row carries `contract_hash`. **A contract edited mid-window restarts the window.** This blocks moving the goalposts after the data is in.
- `started` is written the first time the **running loop's** effective `Config` shows the treatment active. The window is therefore anchored to real exposure, not to the merge date.
- Windows count samples and iterations, so a paused loop (down since 10-15) no longer "elapses" its window.

**Observer: `maestro/observation.py`.** `evaluate_contracts(contracts, readers, ledger, effective_config, now) -> list[ObservationVerdict]` is pure and zero SDK.

| Verdict | Condition |
|---|---|
| `PROMOTE` | Minimum window met and `promote_if` holds |
| `RETIRE` | Minimum window met and `retire_if` holds |
| `TRIPPED` | Any tripwire is hit (evaluated every cycle) |
| `INCONCLUSIVE` | Neither rule holds at `max_days`. The first time, write `extended` (one more `max_days` window, once); the second time, the verdict becomes `RETIRE (default)` |
| `UNMEASURABLE` | No contract, or the reader has zero exposure. Routed to an evidence dossier for Thomas, never to a plan |
| `PENDING` | — |

Wiring:
- Full evaluation is a third zero-SDK pass in `_phase_dream`: not budget-gated, deduped per frozen iteration.
- A tripwire-only pass runs in the per-iteration Tend pre-step, which is mechanical and has no SDK calls.
- The observer uses the real clock. CI's `find_overdue_flags` stays on `FREEZE_DATE`, but it is no longer the forcing function: the observer's deadlines are.

**What "retire" means for each kind of treatment:**
- `enable` (experimental or canary): delete the feature code, the flag and the manifest entry, and add a `RETIRED_CONCEPTS` entry.
- `disable` (`PROD_ONLY_DISABLED`): delete the disabled machinery. Never "promote" it. The dossier names the module branch that gets collapsed, per rejection `99cf142c`.
- `cutover`: an `INCONCLUSIVE` with zero measured divergences maps to `collapse_eligible`, not to retiring the new path, because the new path is already production behaviour. This is open decision D17 below.

### B.5 Fuel: `observation-due`

- Add `GapOpener` value `"observer"` and `GAP_PREFIXES["observation"] = ("gap:maestro", frozenset({"observer"}))`, with owner id `observation:<flag>` and the fixed title "an observed feature's window has resolved".
- `open_gap_issue` writes the door row, so the fuel is **trusted by construction** and needs no operator login.
- The evidence body is the **dossier**, at most `MAX_EVIDENCE_CHARS` and fenced through `mark_untrusted` when a prompt reads it. It holds the contract, its hash, the window, the reading with its interval, the tripwire states, the falsifier, the paired flags, the decommission spec and the required live scenarios.
- **Fuel class.** Thomas locked the order as gate 1, operator 2, detector 3. Proposed: **observation-due = 3, detector = 4** (open decision D16). The reason: a landed feature has to be resolved before new detector work, or flags pile up.
- **Routing:**
  - If the flag belongs to a proposal with an `observing` slice, the fuel **appends the decide slice** (`promote`, `retire` or `rollback`) as phase k+1 of that proposal through S3. The decomposition was already approved as "land → observe under contract → decide by verdict". This is a promotion, not a mint, so it takes no `admit_mint` slot.
  - Otherwise (legacy flags), it is an ordinary mint through `admit_mint`.
  - An `UNMEASURABLE` verdict always delivers the dossier alone (as a gap comment or Telegram message), and never a plan. Reviewers asked for exactly this twice (`d8c5ea8b`, `d5b0a96b`).

### B.6 Lifecycle slices and V5

`maestro/lifecycle_edits.py::required_edits(flag, verb) -> RequiredEdits` becomes the one owner of the (a)–(h) mechanism set that `/graduate-proposal` lists today. That covers:
- the `Config` default;
- the `maestro.toml` key and its overlay tag;
- the move between manifests and the census counts;
- the per-flag test rename;
- `_MAX_CUTOVER_FLAGS`;
- removing the overlay line and fixing its count;
- the status carriers;
- **paired flags**;
- for `collapse` and `retire`: the off-path or feature symbols, plus a `RETIRED_CONCEPTS` entry.

The slice kinds:

| Kind | What it does |
|---|---|
| `promote` | Flip the base default, remove the overlay line, move the entry to `CUTOVER_FLAGS` at `stage="cutover"`, and set `cutover_cycle`. It appends an `observe` slice for the cutover's divergence contract with a `collapse` slice after it. This encodes the flip-then-decommission sequencing that rejection `bd6d3522` demanded. |
| `collapse` | Delete the `off_path_symbol` and the manifest entry. Allowed only after `cutover_cycle` + floor. |
| `retire` | Delete the feature. Split into slices if it exceeds 3 core files outside the required set. |
| `rollback` (from `TRIPPED`) | Remove the overlay line only. The smallest possible PR, to stop harm fast. |

**V5's flag clause becomes:** an edit to any manifested flag's default, its registry entry or its effective TOML key is admissible only if one of these holds. Every other case is refused `[invalid:V5:flag]`, which keeps class F out.
- **(a)** The fuel is `observation-due`, the plan carries `observation_ref = (contract_hash, verdict_row_id)` (which is included in the content hash), and the slice verb matches the verdict.
- **(b)** It is the decide slice of an approved proposal, and that same reference re-checks at promotion.
- **(c)** It is operator fuel that names the flag.

Additional V4/V5 checks:
- V4 checks that `edits` ⊇ `required_edits(flag, verb)`, including paired flags.
- The required files do not count toward the 3-file limit.
- S4 re-reads the verdict row at draft time **and** at promotion. A verdict superseded by a later reading (for example, a tripwire hit after a PROMOTE) refuses the slice.

**Live e2e gate for `llm_affecting` flags.**
- The promote slice's acceptance criteria must include `verify_ref: scripts/live-check.sh --tier A --scenarios <ids>`.
- The review message lists those scenarios.
- The ready-for-review ping is withheld until a PR comment carries a `[live-check sha=<head>]` summary block. Tend reads that block mechanically.
- The live suite stays operator-run. The loop never runs it.

### B.7 Existing surfaces, re-pointed

- **`audit-flags`** is rewritten over `observations.jsonl`. Per flag it shows the contract state, samples against `min_samples`, the reading with its interval, the verdict, the deadline and whether it has been extended.
  - Deleted: `measure_gate_triggers(n=100)` as its source, `audit_flags_report`, `cutover_burn_in_report` and `_MAX_BURN_IN_DIVERGENCES`.
- **Burn-in substates map to ledger state:**
  - `ready` = contract and flag landed, no `started` row;
  - `observing` = a `started` row exists;
  - `graduated` = promote slice merged;
  - retired → `superseded` plus `RETIRED_CONCEPTS`.

  The status-carrier edits are in `required_edits`, so `test_proposal_status_vocabulary` stays the consistency check.
- **`/rollout`** emits a typed contract instead of prose and keeps its two refusals.
- **`/graduate-proposal`** calls `maestro observation-status <flag>`. It refuses unless the verdict is resolved, and it generates edits from `required_edits`, so the human path and the loop path share one owner.
- **`review_by`** becomes `contract.window.max_days` from `started`. For entries without a contract, `review_by` stays as the CI-checked fallback until it is backfilled.
- **Deleted:**
  - `flag_graduation_grounding_verdict`, `_FLAG_FLIP_INTENT_RE` and `_FLAG_OFF_INTENT_RE` (already slated for Phase 2; the V5 clause replaces them);
  - `format_flag_horizon_summary` and `[audit] flag_horizon_display_enabled` (never run; add a `RETIRED_CONCEPTS` entry);
  - audit rule 9 `evolution_impact_review` (26 findings surfaced, no reader and no actuator; contracts replace it for flagged changes, acceptance criteria for the rest);
  - re-dating, which is now impossible: the only extension is the single `extended` row.

### B.8 Dogfooding: the overhaul's own flags

`plan_workflow_enabled`, `plan_lineage_enabled` and `plan_critic_enabled` are each born with a contract that **types the phase's existing graduation and kill criteria**. Nothing new is invented.

| Flag | Promote | Retire / kill |
|---|---|---|
| `plan_workflow_enabled` | `replay_result` thresholds (D ≥ 70%, F ≥ 80%, ≤ 3/35 merged refused), plus live `plan_validity` with 0 placeholders and 0 class-D over 20 decisions | > 10% merged refused |
| `plan_lineage_enabled` | — | C catch < 50% |
| `plan_critic_enabled` | — | merged false-refusal > 20% or catch < 50%; its hard deletion date becomes `max_days`, with default-retire |

`llm_affecting = true` for all three, with scenarios taken from the phase-gate table.

**Sequencing:**
- The observer runs in shadow from Phase 1L, so these contracts are evaluated from the day each flag lands.
- The human-run graduation PRs for Phases 2, 3 and 5 record `observer_vs_human` agreement rows. That agreement is the lifecycle mechanism's own falsifier.
- Every later transition of these flags (the collapse of `plan_workflow_enabled`, lineage shadow→enforce→collapse, critic enforce→collapse) goes through `observation-due` fuel once Phase 5L lands.

**First legacy customers:**
- the 9 horizons on 2026-10-31;
- `calibration_verdict_authority` (a 22% diverge rate);
- the 4 live canaries with zero fires (`phantom_escalation_delivery_enabled`, `unconfirmed_landing_forced_enabled`, `refutable_standdown_enabled`, `gate_environment_oracle_enabled`).

---

## C. Roadmap placement

| Phase | Additions |
|---|---|
| **0** | `_slice_pr_landed` (branch_landed) and its all-landed check; `promoted_at` stamp; per-iteration settlement memo. The flag is off in prod, so there is no runtime change. Also: `plan-eval --record` writing `replay_result` rows. |
| **1L (new; parallel with 2, after 1)** | `ObservationContract` and the reader registry; `observations.jsonl`; the observer in **shadow** (ledger rows, no fuel); the `audit-flags` rewrite and `observation-status`; backfilled contracts for legacy entries; deletions of `format_flag_horizon_summary`, its flag and the burn-in report helpers. |
| **2** | S3 `decision: proposal`; `check_proposal`; the virtual-tree V4; proposal block in the review message; `PROMOTION` refresh trigger (zero-SDK steps); `observing`/`paused` statuses; delete the `propose_plan_chain` fork, `_slice_scope_rejected_plan` and `multi_pr_proposals_enabled`; the overhaul's own contracts declared. V5 lands with the lifecycle clause in its refuse-only form: no observation fuel exists yet, so (a) and (b) are unreachable. |
| **3** | Proposal-union and `flag:<name>:<verb>` lineage keys. |
| **4** | `admit_mint` counts one slot per proposal with a live slice; `max_observing_features`. |
| **5** | R3 decomposition lens; priced `revise` for promotion defects and for `replan`. |
| **5L (new; after 3 and 5)** | `observer` opener and `observation-due` fuel class; `lifecycle_edits.required_edits`; V5 admissions (a) and (b); decide-slice append; dossier delivery for UNMEASURABLE; the live-check PR marker; skill ports; audit rule 9 deleted. **Graduation:** the first five resolved contracts each produce a dossier and plan that Thomas approves or rejects, with ≥ 80% `observer_vs_human` agreement. |
| **6** | Delete the sibling-exemption web; the lineage union covers slices. |

## D. Tests

**`tests/test_proposal_validity.py`**
- Virtual-tree create;
- unneeded split;
- missing `ships_alone`;
- an overlapping symbol without a dependency;
- a new flag without an observe slice;
- a lifecycle kind from non-observation fuel → `[invalid:V5:flag]`.

**`tests/test_slice_rollout.py`**
- A closed-unmerged predecessor → `paused`, never promoted or completed;
- `promoted_at` ages the expiry clock;
- the memo makes one `is_pr_settled` call per PR per iteration;
- a refused head persists nothing;
- `replan`, `abandon`, `hold` and timeout via `apply_gap_decision`.

**`tests/test_observation.py`** (`mem_fs`, frozen clock)
- Every verdict branch, including extend-once then default RETIRE;
- a `contract_hash` change restarts the window;
- a paused loop accrues no samples;
- a tripwire beats PROMOTE;
- UNMEASURABLE never opens a plan;
- the cutover INCONCLUSIVE mapping.

**Other unit tests**
- `tests/test_observation_readers.py`: purity and `as_of` cutoff, AST-pinned to no network and no SDK.
- `tests/test_lifecycle_edits.py`: parity against the mechanism list in `.claude/commands/graduate-proposal.md`.

**Structural guards**
- Contract coverage is shrink-only.
- `observation.py` is the only producer of `ObservationVerdict` values (same pattern as `OwedAct`).
- `open_gap_issue` with `opener="observer"` is called only from `observation.py`.

**Live scenarios**
- **A10:** a two-slice gap (flag + rollout + observe) → the proposal parses, every slice passes S4, and an unneeded split is refused.
- **A11:** observation-due promote → `edits ⊇ required_edits`, `observation_ref` present, scenarios listed. Variant: retire.

## E. Metrics

- **Lifecycle:**
  - `observer_vs_human` agreement ≥ 80%;
  - 0 self-minted flip plans reaching Thomas (V5 refusals counted);
  - 0 flags past `max_days` with no verdict or open fuel;
  - median deadline→decision ≤ 7 days;
  - net manifest count (47 + 10 + 32 + 4) falling quarter over quarter.
- **Chains:**
  - proposals minted, and completed vs abandoned;
  - slice approval rate ≥ the single-plan rate;
  - ≥ 80% of `PROMOTION` refreshes resolve at $0;
  - 0 slices promoted after a predecessor that did not land.

Both appear in `plan-validity`.

## F. Risks

1. **Default-retire deletes useful features.** Mitigations: human approval, a single extension, and the dossier shows the reading. If Thomas rejects the retire, the result is `hold <date>`, which counts as a human-set extension. It is never an indefinite one.
2. **Goodhart on readers.** Contracts are fixed per hash, readers come only from the allowlist, and the falsifier is rendered in the review message.
3. **Rollouts need human deploys.** `started` keys on the effective config, so an undeployed canary never starts its window, and the deadline then routes it to a dossier.
4. **Serial latency.** A proposal can take up to 5 review cycles. A DAG via `depends_on` is deferred until the chain metrics justify it.
5. **Fuel ordering.** D16 needs Thomas's sign-off.
6. **Transcription quality.** Legacy contracts transcribed from prose may encode human thresholds badly. Each transcription PR quotes its source subsection.

## G. Open decisions

| ID | Decision | Default |
|---|---|---|
| D16 | Fuel class of `observation-due` | Class 3; detector moves to 4 |
| D17 | Cutover flag that ends INCONCLUSIVE | Maps to `collapse_eligible` |
| D18 | `max_observing_features` | 4 |
| D19 | Fold `multi_pr_proposals_enabled` into `plan_workflow_enabled` | Yes |