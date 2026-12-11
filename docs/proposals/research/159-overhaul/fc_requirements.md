1. **High. Lanes are not mapped to proposals or steps, and waves have no dependency DAG** (§6.1, §6.3, §6.4; requirement 8)
   - **Problem:** each lane object needs `proposal, number, steps`, but no table maps a1…i5 to 159–175. Some lanes span two proposals: a3 covers 161 (engine) and 160 (T0), and r1 and i3 together make up 170. The order between waves is never stated beyond "W-R parallel with W-B". If waves run in sequence, W-I sits behind G-E's "≥15 resolved verdicts", which could take months. §6.2 requires "a fixed calendar date" and "pre-registered thresholds", but no gate lists any date. Only G0 and G5 give a number. Gate names are also mixed (G0, G-R, G1, G2–G4, G5, G-E, G-I, G-J, G7, with no G6), and "per phase" in G2–G4 is undefined.
   - **Fix:** add a §6.3a table with columns lane → proposal → step → owned files → bases. Add a wave-dependency line, for example "W-I depends on W-C, not W-E". Add a gate table with columns gate → thresholds → calendar date → live rows. Rename the gates to match the waves (G-0, G-A, …).

2. **High. Lanes use things that later waves build** (§4.1 S2/S3, §6.3 c1/c3/r2, G2–G4)
   - **Problem:**
     - c1's mint S2 L1 calls `VCSClient.git_log_search`, and S3's read surface is `tree` + `evidence`. Both are built in d1 (W-D). `vcs.py` has `changed_paths` at :623/:1623 but no `git_log_search`.
     - r2 says "`reflection_retrieval` merges into `evidence_tools`". r2 runs in W-R, and `evidence_tools` does not exist until d1.
     - G2–G4 requires A3 ("abstain, or verified R1"). That needs L1 or the R1 critic, and both arrive in W-D.
     - A1's "KEEP ≥4/5" is a B2 verdict, which also arrives in W-D (d2).
     - c3's S0 counts `drafted`, a status d2 adds.
     - c1's S3 schema allows `decision: "proposal"` long before e1's `check_proposal` exists.
   - **Fix:**
     - Move the `git_log_search` and `evidence` surface into c1, or make c1 run L1 on `version_archive` and `read_shipped_cli_surface` only.
     - Make r2 merge `reflection_retrieval` into `tree_retrieval`, or delete it.
     - Drop A3's R1 branch from G2–G4, and drop "KEEP" from A1 until G5.
     - Add `drafted` in c3.
     - Have c1 restrict `decision` to `{plan, no_plan}` until e1.

3. **High. r5 deletes guards whose replacements arrive later** (§4.5, §6.3 W-R r5, §8.1)
   - **Problem:**
     - The `RETIRED_GUARDS` table says fetch-missing is covered by "R3 no-outcome-schema test + B3w(a)". Both belong to W-I, and the narrated 21k-character prompt stays live until W-J.
     - r5 also deletes `standdown_validity` and `prune_refuted_standdowns`. CLAUDE.md lists that actuator as default-on.
     - This contradicts §4.5 ("remediation sensor families go only once H has landed") and §8.1 ("No legacy path is deleted before its own gate").
     - No lane creates `RETIRED_GUARDS` or `tests/test_retired_guard_coverage.py`, yet G-R requires them.
   - **Fix:** split r5. Keep only guards that have a covering test today in W-R. Move fetch-before-word and stand-down validity to the W-J `remediate_pr` deletion lane. Assign `RETIRED_GUARDS` and its coverage test to r0, or to a new a-lane.

4. **High. W-R and W-B are not file-disjoint** (§6.3 W-R/W-B)
   - **Problem:** b2 edits the identity test, the CLAUDE.md "Identity context" clause and `learn_from_rejection`'s `update_self_model` call (`evolution.py:3330`). r1 rewrites Identity context (static slab), and r2 deletes `update_self_model`.
   - **Fix:** make b2 stack on r1, or move the identity clause and the `learn_from_rejection` deletion into r1/r2. Remove the "disjoint files" claim.

5. **High. The new fuel order leaves today's classes unmapped** (§1 Fuel, b1)
   - **Problem:** today `fuel_class_of` (`evolution_fuel.py:1042`) puts `gap:capability` and toolchain in class 2 and everything else in class 3. The plan reuses 2 for operator fuel and never says where capability/toolchain gaps land. It also never says whether red `maestro:gate` fuel ("`bypasses_gates` is kept", and `exempt_saturation` today) counts toward the WIP cap of 2.
   - **Fix:** b1 should state the mapping, for example "capability/toolchain → 4 (detector) unless operator-labelled". V2 should state whether red gate fuel counts toward the cap, for example "red gate consumes a slot but may exceed 2 by 1".

6. **High. §7 misses invariants the plan changes** (§7)
   - **Problem:** the following CLAUDE.md lines change but are not listed:
     - "Task-anchored evolution" says "only a `gap:maestro` label applied by an operator login becomes evolution fuel". That contradicts both kept detector fuel and observer-opened `gap:maestro`.
     - "Gap issues" gains a new `GapOpener "observer"`.
     - "Tiered-memory archive" mentions `FINISHED_PUBLICATION_STATUSES`.
     - "Dashboard as thin status layer" includes publication approve/reject.
     - "Settlement ledger" refers to phantom rules.
     - "Grounded planning" requires `single_use_evolution_calls_enabled`, which a5 collapses.
     - "Acceptance criteria" are extracted by `propose_plan()`, which S3 and `verify_ref` replace.
     - "Plan terminal states" gain `drafted` and `observing`.
     - "Plan content-hash binding" gains `decomposition_hash` and `observation_ref`.
   - **Fix:** add these to the Rewrite row, each with its owning lane.

7. **Medium. Identifiers collide or have undefined labels** (§4.1, §4.5, §5.2, G1, G2–G4)
   - **Problem:**
     - "S4" means three things: a mint stage, a `review_pr` stage and a liveness scenario. G1 in W-B says "live S4" before the mint S4 exists.
     - B1 and B2 are both mint stages and scenarios.
     - R1–R3 are critics and R0–R5 are remediation stages, so A2's "R1/R2 refutation" is ambiguous.
     - A9 has no (a)/(b)/(c) labels, yet G2–G4 cites "A9(a,c)".
     - B3w(a) is "settled → 0 calls", which does not cover fetch-missing.
     - `required_edits` claims "(a)–(h)" but lists 9 items, and the letters clash with V5's (a)–(d).
     - `--tier S|A|B|all` has no C tier for C1, and no W tier for W0/W0b.
     - A1's "KEEP ≥4/5" cannot be met with `--repeats 3`.
   - **Fix:**
     - Rename the scenarios with a prefix (L-S4, L-A1…), the critics to K1–K3, and the review_pr stages to P0–P4.
     - Label the A9 cases a/b/c.
     - Make fetch-missing's coverage "B3w(b) + R3".
     - Renumber the `required_edits` items 1–9.
     - Add tier C and put W0/W0b under S.
     - Require `--repeats 5` wherever a k/5 threshold applies.

8. **Medium. The decide slice's kind contradicts itself** (§4.3)
   - **Problem:** the plan lists the slice kinds `promote|collapse|retire|rollback`, then says the slice is "minted up front as `kind=decide`". The verb is only known when the verdict arrives.
   - **Fix:** use `kind ∈ {change, rollout, observe, decide}` with `decide.verb` set at verdict time. Make `check_proposal`'s "change/retire core files" read "change and decide:retire".

9. **Medium. Cost and LOC figures disagree**
   - **Problem:**
     - Mint cost has three different targets: KEEP ≈$1.8–2.6 (§4.1), "Mint run ≤$1.2" (§4.6) and G5 "replay ≤$0.75/plan".
     - $ per accepted plan has three: "$5–10" (§4.1), "≤$5" (§4.6) and "≤$10, stretch ≤$5" (§11).
     - The §4.5 W-R table sums to about 26.7k prod LOC on its own, before the plan thicket and the remediation replacement, yet the stated total is −29 to −33k.
     - Run clamp: the plan allows "8 calls" but the worst-case path uses 10 (L2 1 + S3 1 + fix 1 + S5 3 + revision 1 + 3 re-run lenses).
   - **Fix:** state one figure each, for example mint ≤$2.6 KEEP and $ per accepted ≤$10 (stretch $5). Recompute the LOC totals per wave. Raise the clamp to 10 calls, or say that hitting it halts into `drafted` by design.

10. **Medium. Live-gate coverage has holes** (§5.2, §6.3)
    - **Problem:** no gate runs B1, B2 or B9. W-G, where T7 needs "full live parity", has no live row. G-R says "live suite no worse" but names no tier. B6 is gated in G1, but b2 deletes "`learn_from_rejection` priced-call" in that same wave, and the `rejection_classifier` call at `evolution.py:3250` is itself priced. B6 is also said to be "retired per lane c2".
    - **Fix:** put B1, B2 and B9 in G1 or G-R. Give G7 "full live suite at k=5". Make G-R run "tiers S+A+B1/B2/B9 vs baselines". Rename the b2 step to "`update_self_model` call only", and name the lane that retires the classifier.

11. **Medium. Contract-less flags can never be promoted or retired** (§1 Feature lifecycle, §4.4; requirement 6: "all flags except overhaul's own")
    - **Problem:** a flag with `contract=None` gets UNMEASURABLE, which yields a dossier and never a plan. There is also a conflict: "contracts are required for new flags" against the overhaul's own new bools (`plan_workflow`, `plan_lineage`, `plan_critic`, the W-I flags), which land in c1–i5, before or outside e2.
    - **Fix:** let the UNMEASURABLE dossier ask Thomas to author a contract, so the flag becomes eligible once one exists. Exempt the overhaul flags from the contract pin through an explicit `OVERHAUL_FLAGS` set, which is also the observer's exclusion list.

12. **Medium. The research archive is copied too late** (§0)
    - **Problem:** a1 copies the scratchpad research, but W-0 (t0/t1) runs first, and the scratchpad does not persist.
    - **Fix:** do the copy as a W-0 pre-step, or as part of t0.

13. **Medium. Several items have no lane, or conflicting lanes**
    - **Problem:**
      - T2 (collapse `call_policy_resolution_enabled`, fix the "high" literals) has no lane.
      - T5 is placed in three locations: proposal 166 (W-D), "after W-C" (§4.6) and W-G (§6.3).
      - The "Criteria assessment" and "`distill_findings`" rows in W-R have no r-lane.
      - No lane creates `scripts/live-check.sh` or writes the per-workflow scenarios. B3w and B4w cannot be written in a4.
      - a2 folds "three `measure-*` CLIs" without naming them (five candidates exist in `cli.py`), and r3 also moves `measure-premise-accuracy`.
    - **Fix:**
      - Put T2 in i0.
      - Put T5 in W-G only and drop it from 166's title.
      - Put criteria assessment in r3 and `distill_findings` in r2.
      - Put `live-check.sh` in a4, and make each workflow lane add its own scenario JSON.
      - Name the three CLIs in a2 and remove the move from r3.

14. **Medium. Reflection is gone with no replacement for a while** (§6.3)
    - **Problem:** r2 deletes reflection in W-R, but `operational_review` (i3) only lands in W-I.
    - **Fix:** either accept the gap explicitly in §8, or move i3 into W-R after r1, since it is read-only and has no flag dependency.

15. **Low. Who authors the live-check marker is undefined** (§4.4)
    - **Problem:** the `[live-check sha=<head>]` comment must be "authored by an `operator_github_logins` login", but the main session runs the suite as "AI Agent" (§6.3).
    - **Fix:** say Thomas posts it, or that the main session posts with Thomas's token.

16. **Low. The `refine_plan` sole-owner pin conflicts with other revision paths** (§4.2)
    - **Problem:** `plan_refresh` is the AST-pinned sole caller of `refine_plan`/`revise`, but B2's single revision (§4.1) and promotion's "flip, then `revise`" (§4.3) also call it.
    - **Fix:** list the B2 and promotion call sites in the pin, or route both through `plan_refresh`.

17. **Low. Stale or loose leftovers**
    - **Problem:**
      - The D-numbers have gaps (no D1–3, D5, D6, D8, D9, D16).
      - D18 `max_observing_features` appears nowhere in the body.
      - "`test_proposal_status_vocabulary` decides whether `retired` joins" is vague. `superseded` already exists at line 55.
      - W-J's supersession list omits 120.
      - T3 says "W-B..W-R", but W-R comes first in the table.
      - Live Config sets "publication off", which is a stale key after r4.
      - a8 must also own the `_slice_pr_settled` wrapper at `agent.py:3359`.
      - §6.5 does not mention the `update-proposals` skill, which the proposal family needs.
      - The former organization namespace appears only in §1 and is not tied to any config or check.
    - **Fix:** add D18 to §4.4 or delete it. State "use `superseded`; no new status". Add 120 to W-J. Change T3 to "W-R..W-B". Remove "publication" from Live Config. Add `agent.py` to a8's owned files. Add `update-proposals` to t1. Either bind the org to the code-host repo config in b1, or drop it.