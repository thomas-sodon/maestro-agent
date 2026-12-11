# Feature/flag lifecycle: what exists, what's missing, and what the human rejected

Read-only investigation. Data comes from `/home/maestro/maestro/data`, which goes to 2026-10-15 18:51 (last shutdown, iteration 13469). Code is at `/home/maestro/maestro.dev` HEAD `cfeffe3de`. "Today" is 2026-10-17.

## 1. The machinery and who acts

### 1.1 `maestro/flag_lifecycle.py`

The module calls itself "a lightweight, **advisory** manifest … Nothing is auto-deleted: the manifest reports, the human decides".

| Registry | Record | Count | Notes |
|---|---|---|---|
| `EXPERIMENTAL_FLAGS` | `ExperimentalFlag(flag, review_by, gate, note)` | **47** | 15 name a `gate`; 32 have `gate=None`. 0 are overdue today. 4 fall due within 90 days (all 2026-12-31). 33 of 47 have `review_by` between 2027-08 and 2027-10. |
| `CUTOVER_FLAGS` | `CutoverFlag(flag, proposal, cutover_cycle, off_path_symbol, review_by, stage, gate)` | **10** | 7 at `cutover`, 3 at `retain`, 0 at `collapse_eligible`. **0 of 10 have a divergence `gate`.** Earliest floor is 2027-02-28. |
| `PROD_ONLY_CANARIES` | `EnvOverlayCanary(flag, env, review_by, note, justification)` | **32** | 26 of them are also in `EXPERIMENTAL_FLAGS`. 5 are grandfathered in `PROD_ONLY_CANARY_BASELINE`. |
| `PROD_ONLY_DISABLED` | `EnvOverlayCanary` | **4** | All have `review_by` 2026-10-31. They were re-dated once by a human: `9101d9bdf`, "neither graduation nor retirement is ready". |
| `PROD_ONLY_OPERATIONAL` | `EnvOverlayDivergence` | 2 | Permanent; no horizon. |
| `_UNMANIFESTED_DEFAULT_OFF` (`tests/test_config_flag_lifecycle.py`) | allow-list | 22 | Grandfathered default-off flags with no horizon. |

For scale, `maestro/config.py` has 80 `bool = False` fields and 55 `bool = True` fields.

**Forcing functions:**
- `find_overdue_flags` turns CI red once a horizon passes, but CI checks against **`FREEZE_DATE = date(2026, 10, 15)`**, not the real date (commit `91762aa8b`).
- Nine entries reach their horizon on 2026-10-31: 5 canaries (proposals 090 ×4 and 124) and the 4 `PROD_ONLY_DISABLED` entries. **The frozen CI will never go red for them.**
- `find_stage_violations` ties a `CutoverFlag.stage` to whether its `off_path_symbol` still exists.
- `find_unjustified_canaries` requires a `justification` on any canary added after the baseline.
- `format_flag_horizon_summary` puts a FLAG-HORIZON line into `contemplate()`, behind `[audit] flag_horizon_display_enabled`. That flag is `false` in `maestro.toml` and set in no overlay, so **this sensor has never run.**

**Refusal door:** `flag_graduation_grounding_verdict(plan, today)` refuses a self-initiated plan when all three hold:
1. it touches a path in `_FLAG_CUTOVER_PATHS` (`maestro.toml`, `maestro/config.py`, `maestro/flag_lifecycle.py`);
2. one clause names an `EXPERIMENTAL_FLAGS` key and matches `_FLAG_FLIP_INTENT_RE`;
3. the flag's `review_by` is still in the future.

A flag past its horizon passes. The docstring says "the post-window graduation is the human's to make". The door has fired 9 times (`flag_graduation_grounding` in `gate_activations.jsonl`).

### 1.2 The `audit-flags` CLI (`cmd_audit_flags`, `maestro/cli.py`)

It joins the manifests against `measure_gate_triggers(backend, n=100)`, then runs `audit_flags_report` and `cutover_burn_in_report`. Its main defects:

- **The window is the last 100 rows, not a time window, and not anchored to the date a canary was deployed.** In prod those 100 rows cover only 2026-10-09 to 2026-10-11. One gate, `calibration_verdict_authority`, accounts for 533 of all 1,134 rows (47%), so it dominates any tail.
- Only fire counts are read. The row's `action` field (agree/blocked/rejected…) is ignored, so the report cannot tell a useful fire from a harmful one.
- `recommend_collapse_eligible = past_floor and divergences is not None and divergences <= _MAX_BURN_IN_DIVERGENCES`. Because every `CutoverFlag.gate is None`, **the recommendation can never be True for any current cut-over flag.** The retirement half of the report is unreachable by construction.

**Fire counts for the 15 gate-linked experimental flags** (all of `gate_activations.jsonl`, 2026-08-16 to 2026-10-11, 22 distinct gates):

| Flag | Fires |
|---|---|
| `calibration_verdict_authority` | 533 |
| `gate_convergence_terminal` | 32 |
| `plan_grounding` | 22 |
| `generator_reality_grounding` | 6 |
| `refutation_accountability` | 3 |
| The other 10 | 0 |

Four of the ten zero-fire flags have been **live production canaries** the whole time:
- `phantom_escalation_delivery_enabled` and `unconfirmed_landing_forced_enabled`: live since 2026-07-11 (98 days).
- `refutable_standdown_enabled`: live since 2026-09-18.
- `gate_environment_oracle_enabled`: live since 2026-09-30.

The other six are dark, so zero by construction. The four live ones are real retire-or-hold evidence that nothing currently reads.

### 1.3 Proposal burn-in substates (`docs/proposals/README.md` § Status Key, proposal 123)

- `burn-in:ready`: code landed, no canary deployed.
- `burn-in:observing`: canary live, window running against written tripwires.
- `burn-in:graduated`: cut over; only decommissioning remains.
- "retired" is not a burn-in token. Removed concepts go to `superseded`, or into `RETIRED_CONCEPTS` in `tests/structural_guards.py`.

`tests/test_proposal_status_vocabulary.py` keeps the README row, the doc's `Status`, and the burn-in bullet in agreement.

**Open-table counts:**
- 22 `burn-in:observing`.
- 4 `burn-in:graduated` (094, 111, 116, 122).
- 1 `burn-in:ready`: **118, Multi-PR Evolution Proposals.** Its flag `multi_pr_proposals_enabled` is `false` in base, has no canary, and has `review_by` 2027-08-31.

**How long canaries have been observing.** Ages are from the first-add commit of each overlay line in `maestro.production.toml`:
- Oldest: `context7_mcp_enabled`, 2026-06-21 (118 days).
- Proposal 090's four forced arms: 2026-07-11 (98 days).
- Proposal 116's disables: 2026-08-21 (57 days).
- Median across the 36 canary and disabled entries: about 2026-09-14 (33 days).
- Newest: `grounded_planning_rejection_tool_enabled`, 2026-10-09.

Two windows are explicitly paused: 113 (`contemplate_every = 0` in the prod overlay) and 130 (observer turned off in base). The loop itself has been down since 2026-10-15. Every window is counted in calendar time from the production merge, so **windows keep "elapsing" while no evidence accrues.**

### 1.4 The human skills

**`/rollout NNN`** (`.claude/commands/rollout.md`) moves a proposal only from `ready` to `observing`.
- It writes the canary set: the overlay line, the `PROD_ONLY_CANARIES` entry, the `overlay_tag` on the base key, a `docs/self-evolution.md` criteria subsection, a pin test, and both status carriers.
- It refuses with `window_criteria_missing` if the proposal names no window or tripwire ("Never invent a threshold or a window length").
- It refuses with `canary_unjustified` if there is no reason the evidence can only accrue in production.
- It never commits.

**`/graduate-proposal NNN`** (`.claude/commands/graduate-proposal.md`) plans the next increment only:
- experimental or unmanifested → cutover default-on; or
- canary → base default.

It lists the edits as mechanisms (a)–(h):
- (a) the `Config` default;
- (b) the `maestro.toml` key, dropping its `[production:…]` tag;
- (c) moving the manifest entry and fixing the census counts;
- (d) renaming the per-flag test;
- (e) `_MAX_CUTOVER_FLAGS` (currently 10);
- (f) removing the overlay line and fixing its "Reversion: delete N lines" count;
- (g) both status carriers;
- (h) CLAUDE.md, only if needed.

**It does not check the evidence.** It gates only on the substate token and says "point the operator at `maestro audit-flags`". Deciding whether the criteria were met is left entirely to the human. The collapse (delete the flag, the `off_path_symbol` and the manifest entry) is "a later increment, out of scope", and **no skill performs it.** No skill handles retire or revert either. Reverting is just "delete the canary line".

**Who flips and collapses, in practice:**
- Commits to `flag_lifecycle.py`: Thomas 135, AI Agent 10, Maestro 7.
- Every collapse or retirement was done by Thomas: `live_work_corpus_enabled` (111); the 099 pair (`14c3e0553`); `gate_convergence_enabled`; `mechanical_outcome_authority`; `red_read_oracle_scoped_enabled`; `ci_failure_diagnosis`; `owned_push_marker_delivery`.
- Maestro's merged flips number exactly two: `34f2263ee` (`observed_ready_standdown_enabled`, 2026-08-25) and `02a3de7ae` (`owned_committed_push_actuator_enabled`, 2026-08-26). See §3.

## 2. Is there a structured observation contract? Effectively no.

| Candidate | What it is | Verdict |
|---|---|---|
| `EvolutionPlan.expected_impact` (`maestro/memory.py`) | Free prose, filled on 895 of 895 plans. Read only into the PR body (`evolution.py`), the review message (`plan_review_message.py`) and the restatement hash. | Never read after merge. |
| `VersionRecord` (`version_archive.jsonl`, 34 rows) | Generic `window_*` snapshot: tasks, cost, cache hit rate, errors, `quality_gate_pass`. | Not specific to the plan's claim. |
| `value_claim` / `ValueClaim` | The **only typed contract that ever existed**: `{kind, callers, expected_usd_per_iteration, evidence}` on `VersionRecord`. 78 `value_claim` gate rows. | **Retired 2026-10-15** (`a0b989bf2`, revenue lineage). Now listed in `RETIRED_CONCEPTS`. |
| Audit rule 9, `evolution_impact_review` (`audit_checks.py`) | Fires 7 days after merge. Has surfaced 26 versions (`impact_review_surfaced.json`). | The finding text is only "re-validate its acceptance criteria or retire it". No metric, no reader, no actuator. |
| `predictions.jsonl` (4,518 rows) | Reflection forks and verdicts, keyed by task: wrong 1,382, correct 176, unscored 2,039. | Not keyed to any flag or plan. |
| `sensor_readings.jsonl` (2,260 rows, 09-26 to 10-10) | Only 3 tags: `UNLANDED-REMEDIATION`, `OWNED-NET-DELTA`, `FORCED-QUIET-RATIO`. | Not keyed to any flag. |
| `falsification_baseline.json` | Exists only in `/home/maestro/data.bak` (dated 2026-05-09). Not referenced under `maestro/`. | A retired path. |
| **Canary criteria subsections** in `docs/self-evolution.md` (20 of them) | Prose that **already contains every part of a contract.** Proposal 114: "one full production dream-window", success via `measure-gate-triggers`, "no legitimate plan false-rejected" as the falsifier. Proposal 143: "≥30 human-decided plans", 57%→≤25% via `measure-planning-grounding`, a cost tripwire at >2× $0.51, a parse tripwire, a reasoning falsifier, an attribution rule. | Described there as "documented, not code-enforced". No code parses or evaluates them. |

**Conclusion:** the semantics of an observation contract (window, metric, reader, threshold, tripwire, falsifier, rollback) are written by hand for each canary, but stored as untyped prose. No zero-SDK evaluator turns them into a PROMOTE, RETIRE, HOLD or EXTEND verdict.

## 3. What the human rejected about Maestro flipping flags

**Volume:**
- Of 895 plans, 104 have flip-class titles (flip / graduate / promote / default-on / canary / cutover): 84 obsolete, 13 rejected, 3 merged, 3 failed, 1 pending.
- `pre_mint_generation_gate_enabled` is named in 41 of them.
- 27 of the 190 rejection reasons mention graduation, canary, cutover, burn-in or `review_by`.
- 69 of the 104 were minted in August, before the door existed.

**Quotes:**

1. `d8c5ea8b` "Promote plan-premise grounding canary to default-on": *"Flipping the base default changes nothing in production … Graduation is also not a self-authored flag flip: … a separate human-reviewed PR that first confirms the canary criteria (full production dream-window observed, UNGROUNDED-RATE showing real catches, zero legitimate plans false-obsoleted…), then flips BOTH maestro.toml and maestro/config.py, reconciles EXPERIMENTAL_FLAGS and PROD_ONLY_CANARIES…, records the observed window numbers, and deletes the canary section. … A useful contribution here is evidence rather than a flip: report the plan_grounding obsolete/unevaluated counts and any false-positive obsoletes over the window … so the human can decide on graduation."*
2. `71a6e678`: *"Reject — premature. This plan IS the human-reviewed base-flip graduation PR for proposal 114's plan-grounding canary, submitted before that canary's burn-in has produced any evidence. … Re-propose only after the burn-in window closes and the graduation criteria are evaluated … through the human-gated graduation path."*
3. `bd6d3522`: *"front-runs a human-owned cut-over … flipping the flag is 'a human-gated cut-over held for a separate review PR', sequenced WITH the Step 9 decommission … bd6d's proposed_changes flip only maestro.toml, leaving Step 9's retired stand-downs in place: a partial, out-of-sequence graduation that decouples the flip from the decommission the doc binds it to."*
4. `d5b0a96b` "Graduate pre_mint_generation_gate … (evidence-gated)": *"~46th self-minted plan on pre_mint_generation_gate_enabled … Rewording it as 'graduate' or 'evidence-gated' does not change the class. … omits the paired flag, maestro.toml and the docs, and lands before the canary's review_by … Its evidence check is vacuous: the flag's ExperimentalFlag entry has gate=None, so … 'zero divergences' is true by construction. … If the dead-on-arrival-mints reading shows the canary worked, say so as a contemplation finding for the human."*
5. `99cf142c`: *"Promote to default-on would re-enable machinery the operator deliberately turned off … Worth proposing instead: once a specific PROD_ONLY_DISABLED entry nears its horizon, propose the concrete graduation or retirement of that named flag, citing its measured data and the module branch it collapses. Do not propose re-dating."*

Also relevant: `d0ebb4b7`, a flag-horizon actuator. It was rejected because the 117 sensor has never been enabled. It also says "Zero activations means delete" is wrong when 27 of 40 flags (now 32 of 47) are ungated by design. The reviewer's remedy: enable the display, then add an actuator only if FLAG-HORIZON lines are measured to be ignored.

**What made the two merged flips acceptable** (plans `378466a5`, `366fc1d6`):
- A prior human rejection explicitly invited them. Quoted in the rationale: *"Worth reproposing only as: enable owned_committed_push_actuator_enabled (with the delivery-truth accounting verified)"*.
- The flags had no owning proposal or canary in flight.
- Each cited a measured pathology (9 of 10 laps re-servicing green PRs; AWAITING_PUSH stalls).
- The diff was minimal and complete: `config.py` + `maestro.toml` + a test, with "no new gate".

**So an acceptable promote or retire plan needs all of the following:**
- **(i)** An owner signal: a human invitation, or a horizon or window that has closed.
- **(ii)** The canary's own written criteria, each evaluated, with numbers from the named read surface over the actual window.
- **(iii)** The complete mechanism set (a)–(h), including any **paired** flags.
- **(iv)** The right target. Production already runs canaries, so the real change is base + manifests + removing the overlay line.
- **(v)** Sequencing with the decommission step it is bound to.
- **(vi)** A divergence or success reader that is not vacuous (not `gate=None`).
- **(vii)** For a disable or kill-switch: never "promote". Name the branch it collapses.

Where the evidence is not decisive, the accepted output is **an evidence report for the human, not a flip.**

## 4. Implications for the overhaul

1. **V5 should carve out an exception, not stay a blanket refusal.** V5 currently refuses flips unless the gap names the flag. It should admit a flip, collapse or retire plan when a zero-SDK verdict owner returns a decisive verdict for that flag over a closed window. The plan must then carry the full (a)–(h) set and the verdict citation. Plans of class F that front-run a window stay refused.
2. **Add a typed `ObservationContract` to each manifest entry**, replacing the per-flag prose. Fields:
   - `window`: one of `calendar_days`, `loop_iterations`, `dream_windows`, `decided_plans`. Anchoring to loop activity fixes the "elapsing while paused" problem.
   - `reader`: a registered pure function behind an existing CLI (`measure-planning-grounding`, `measure-dead-on-arrival-mints`, `tool-surface-audit`, `cost-report`).
   - `success` threshold, `tripwires[]`, `falsifier`, `paired_flags`, `decommission_step`.
   - `/rollout` already extracts these elements; it should emit them typed.
3. **Add a verdict evaluator** (say `flag_verdict.evaluate(entry, readers, as_of)`) returning PROMOTE, RETIRE, HOLD, EXTEND or `UNMEASURABLE`. Rules:
   - Count gate rows from the canary's deploy date and split them by `action`, not by "last 100 rows".
   - Treat zero fires on a live canary as a RETIRE or HOLD signal; treat zero fires on a `gate=None` flag as UNMEASURABLE.
   - Give every `CutoverFlag` a divergence gate, or mark it UNMEASURABLE. The flags behind proposals 090, 124, 116 and 128, at their 2026-10-31 horizons, are the first natural customers.
4. **Run promote/retire as a multi-slice lineage,** which is also where proposal 118 comes in. Slices: flip, then (after the cutover floor) collapse (delete the `off_path_symbol` + manifest entry + `_MAX_CUTOVER_FLAGS` bump + `RETIRED_CONCEPTS` entry for retired names).
   - 118's machinery has never run in prod: 0 of 895 plans have `parent_plan_id`, and every `phase_index` is 0.
   - The flip+decommission coupling that rejected `bd6d3522` is exactly what a sliced proposal encodes.
5. **Unfreeze or decouple `FREEZE_DATE`** for horizon evaluation, or the forcing function stays inert through the overhaul.
6. **Make the default output an evidence dossier.** When the verdict is not decisive, deliver an evidence message through the gap or Telegram channel, which reviewers asked for twice (`d8c5ea8b`, `d5b0a96b`), and never mint a plan.
7. **Lineage keys (Phase 3) should key on `flag_name` + `verb`.** That collapses the 41-plan `pre_mint_generation_gate_enabled` family into one closed lineage, reopened only by the verdict owner or a human invitation.

Relevant paths:
- `/home/maestro/maestro.dev/maestro/flag_lifecycle.py`
- `/home/maestro/maestro.dev/maestro/cli.py` (`cmd_audit_flags`)
- `/home/maestro/maestro.dev/maestro/audit_checks.py` (`measure_gate_triggers`, rule 9)
- `/home/maestro/maestro.dev/.claude/commands/rollout.md`
- `/home/maestro/maestro.dev/.claude/commands/graduate-proposal.md`
- `/home/maestro/maestro.dev/docs/proposals/README.md`
- `/home/maestro/maestro.dev/docs/self-evolution.md`
- `/home/maestro/maestro.dev/tests/test_config_flag_lifecycle.py`
- `/home/maestro/maestro/data/evolution_plans.jsonl`
- `/home/maestro/maestro/data/gate_activations.jsonl`