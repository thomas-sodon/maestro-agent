1. **Critical: W-R does not run on files separate from W-B, and the W-R chains share files with each other** (§6.3 W-R row says "parallel with W-B, disjoint files"; chains r0→r1→r2, r3→r3b→r5 and r4).
   - **Problem:** the lanes edit the same hot files without stacking.
   - **Evidence:**
     - `maestro/call_policy.py` holds `introspect` and `update_self_model` (lines 92–93), `generate_task` (105), `artifact_review` (106), `workspace_counterfactual` (107), `rejection_self_model_session` (126) and the lineage groups (164–174). Lanes r2, r3 and r4 delete these rows. b2 deletes the `learn_from_rejection` priced call, which shares the same `update_self_model` row. b3 adds per-caller `setting_sources`. `tests/test_call_policy.py` is touched by all of them.
     - `maestro/reality_inventory.py` is edited by three lanes: b2 (`clear_mint`/`new_capability_names`, 6 refs), r2 (`SensorReading`/sensor problems, lines 37 and 189) and r3 (`task_gates.gate_order`, line 283).
     - `consciousness.py` has `next_task_directive` ×20 (r3b), `pending_pr_requests` ×31 (r1) and `introspect`/`update_self_model` (r2).
     - `loop/pr_remediation.py` has `pending_pr_requests` ×20 (r1), `next_task_directive` ×6 (r3b) and `prune_refuted`/`gate_remediation_verdict` (r5).
     - `escalation_bridge.py` and `loop/self_audit.py` carry both `reality_refutation` (r2) and `standdown_validity`/`orphaned_cure`/`check_reconcile_near_miss` (r5). r5 stacks only on r3b, not on r2.
     - `loop/self_health.py` carries `conscious_workspace` (r2), `_arm_standdown_directive` at line 370 (r3b) and `select_fuel` at 153 (b1).
     - `_LOOP_PHASES` (`loop/iteration.py:56`) and `PHASE_META` (`dashboard/static/public.js`) are edited by r0, r2 (contemplate), r3 (generate_task) and r4 (review_artifacts, execute_approved_publications).
     - The CLAUDE.md "Identity context" line and `tests/test_identity_prompt_slabs.py` are edited by both b2 and r1.
   - **Fix:**
     - Make W-R one serial chain: r0→r1→r2→r3→r3b→r4. r5 moves out (see item 2).
     - Move b2's `learn_from_rejection`/`update_self_model` deletion into r2.
     - Run W-B **after** W-R, or stack b1 on r3b, b2 on r2 and b3 on r4.
     - Strike "disjoint files" from the W-R row.

2. **Critical: r5 deletes remediation code that is still live, in W-R, before i2 replaces it** (§4.5 "Unreachable remediation guards"; W-R r5).
   - **Problem:** the code is reachable, Tend still runs it during the freeze, and the plan's own coverage rows point at i2 tests that don't exist yet.
   - **Evidence:**
     - `gate_remediation_verdict` is called unconditionally on every remediation record (`loop/remediation_stamps.py:481`). It never fired, but it is reachable.
     - `prune_refuted_standdowns` runs every Tend pass (`loop/pr_remediation.py:1521`) under `refutable_standdown_enabled = true` (`maestro.production.toml:147`).
     - `sweep_orphaned_cures` is live (`loop/self_audit.py:308`, `orphaned_cure_retire_enabled = true`).
     - The §4.5 `RETIRED_GUARDS` coverage rows for these guards ("fetch-missing → R3 no-outcome-schema test + B3w(a)", "costume → R0") are i2 tests from W-I. `tests/test_retired_guard_coverage.py` and `RETIRED_GUARDS` don't exist (grep finds nothing), and no lane before W-R creates them.
     - §8.1 says "No legacy path is deleted before its own gate and burn-in".
   - **Fix:**
     - Move r5 to W-J, after i2 passes its 14-day burn-in.
     - Add `RETIRED_GUARDS` and `test_retired_guard_coverage.py` to a W-A lane (a1 or a2) so the G-R check has an owner.
     - Rename the row "remediation guards replaced by `remediate_pr`".

3. **High: the overlay-removal operator PR comes after the deletion lanes, which breaks Config loading** (W-R gate "Operator overlay PR removes the dead production flags"; W-B `curate_enabled = false` → d3 curator deletion).
   - **Evidence:**
     - `config_settings.py:114` uses `extra="forbid"`, so an unknown key raises at load.
     - The tracked `maestro.production.toml` still sets `curate_enabled` (29), `contemplate_every` (37), `self_directed_tasks_enabled` (48), `grounded_reflection_enabled` (93), `refutable_standdown_enabled` (147), `reality_refutation_*` (305–306) and `calibration_verdict_authority_enabled` (327).
   - **Fix:** each lane that deletes a Config field removes the matching overlay line in the same PR. This includes d3 for the curate keys and c3 for the `generation_gate` flags. Drop the post-gate overlay PR.

4. **High: live scenarios at the W-C gate need W-D features, and S2/B1 has no lane** (G2–G4; §4.1).
   - **Problem:** G2–G4 runs live A1 ("KEEP ≥4/5") and A3 ("verified R1"). KEEP comes from B2 and R1 from the S5 critic, both built in d2. A3's shipped lens needs `git_log_search` (d1). c1's S3 author declares a "`tree` + `evidence`" read surface, but `evidence_tools` comes from d1. No lane owns the S2 lenses L1–L6 or the B1 route (`verify_citations` wiring). G5's A7 (conditional L2) therefore has no builder.
   - **Fix:**
     - Add an S2+B1 lane, either a c4 stacked on c1 or d1 extended.
     - At G2–G4, assert only V4–V6 and `pending_review` for A1, and move A3 and A1-KEEP to G5.
     - In c1, declare the S3 surface as `tree` only until d1 lands.

5. **High: the i0 registration lane fails the registry liveness pin, and the W-I lanes collide on flag files** (W-I).
   - **Evidence:**
     - `tests/test_call_policy.py:538` (`test_every_registry_key_is_still_live`) requires every `CALL_POLICIES` key to have a call site in the tree. i0 registers the i1–i5 callers before those call sites exist, so the pin fails.
     - i1, i2, i3 and i5 each add a flag to `config.py`, `maestro.toml` and `flag_lifecycle.py` in parallel. After e2, each new flag also needs a contract.
   - **Fix:** drop i0. Each W-I lane registers its own caller next to its call site, and the lanes stack serially on `call_policy.py`/`config.py` (i1→i2→i3→i5, with i4 alone because it lives in `maestro_review`).

6. **High: W-A lanes are mis-stacked.**
   - **Evidence:**
     - a3 edits `cli.py` (`cmd_cost_report` at line 2791 for the T0 `--json` fields) and `sdk.py`/`transcript.py` (`QueryUsage` at `sdk.py:2198`, `session_label` at `transcript.py`). a4's H2 sidecar header fields hit the same `transcript.py`/`sdk.py` code, and a2/a4 edit `cli.py`. Only a4 is stacked on a2.
     - a2 (`maestro/planning/plan_corpus.py`) and a3 (`maestro/workflows/engine.py`) need the package `__init__`s that a1 creates.
     - a8 "CLOSED_UNLANDED → pause" needs proposal status `paused` and the `ask_thomas` pause flow, which §4.3 assigns to e1 in W-E.
   - **Fix:**
     - Chain a1 → {a2→a4→a3}, or a3 based on a4.
     - a8 either adds the `paused` literal to `ProposalStatus` itself, with e1 owning only the reply flow, or holds with an existing status until e1.

7. **Medium: W-C lanes c1 and c3 collide.**
   - **Evidence:**
     - c3 removes `_pre_mint_generation_verdict` arms at `loop/implementation.py:1162,1329` and `loop/self_health.py:350`, and touches `admitted_evolution_fuel`/`_live_backlog_saturated` (`self_health.py:320–356`).
     - c1 rewires `evolve_with_fuel` (`self_health.py:376`) for the mint workflow and deletes the zero-hit arms in `evolution_submission.py`.
     - c3's S0 counts `drafted`, but d2 introduces `drafted`.
   - **Fix:** stack c3 on c1 (c1→c2→c3), and have c3 add the inert `drafted` literal or defer drafted-counting to d2.

8. **Medium: W-E lanes e1 and e2 overlap.**
   - **Problem:** both append fields to `compute_plan_content_hash` (`memory.py:509`): e1 adds `decomposition_hash` and e2 adds `observation_ref`. Both add lines to `compose_review_message` (`plan_review_message.py:23`) and both add `EvolutionPlan` fields. The plan also doesn't say which lane owns `READER_REGISTRY` (e2's `observation_readers`) versus d1/d2's `read_ledger_metric`.
   - **Fix:**
     - Stack e2 on e1.
     - d1 creates `planning/observation_readers.READER_REGISTRY` for `read_ledger_metric`; e2 only extends it.

9. **Medium: r2 merges `reflection_retrieval` into `evidence_tools`, which doesn't exist until d1** (W-D, after W-R).
   - **Fix:** r2 deletes `reflection_retrieval` outright (its consumers are `agent.py`, `config.py`, `prompts/reflection.py` and `flag_lifecycle.py`, all reflection-side). d1 builds `evidence_tools` fresh.

10. **Medium: r2 strands `respond_to_messages`.**
    - **Evidence:** it runs on the contemplation session, is in the `"contemplation"` group (`call_policy.py:94`), and formats a `reflection` input (`agent.py:3189–3198`). The B9 scenario is gated at G1/G-R, but i5 `answer` lands only in W-I.
    - **Fix:** r2 re-homes `respond_to_messages` to its own `TOOL_FREE` session and caller group with no `reflection` input, and states this in the lane's acceptance criteria.

11. **Medium: the freeze has no off-switch for implementation, and curate keeps running** (§1 Freeze; W-A operator PR).
    - **Evidence:**
      - The `implement_approved_plans` phase gate is just `return not smoke` (`loop/lifecycle.py:600`).
      - `max_open_evolution_prs = 0` *disables* the cap rather than blocking (`implementation.py:1174`), so no TOML key freezes implementation.
      - `evolve_every = 0` also suppresses `open_inherited_gate` (`self_health.py:119`).
      - `curate_enabled = true` stays in production until the W-B operator PR, so the curator keeps rewriting pending plans through W-A and W-R.
    - **Fix:**
      - Add a W-A lane a0 with `implementation_enabled` (default-on), landed before the freeze PR, or state that the implementation freeze means "Thomas approves nothing" (all 11 failed plans have spent their 3 attempts).
      - Move `curate_enabled = false` into the W-A freeze PR.

12. **Low: G-E blocks W-I for no reason.** G-E needs at least 15 human-resolved verdicts, which is calendar-bound, yet W-I has no dependency on W-E. Run W-I after W-D in parallel with W-E, or make the 15-verdict count a graduation criterion for the mechanism only.

13. **Low: wrong symbol and double ownership.**
    - §4.5 `answer` cites `_drain_messages`, which doesn't exist. The function is `_process_messages` (`agent.py:2951`).
    - a2 folds three `measure-*` CLIs into `plan-validity` without naming them, and r3 also moves `measure-premise-accuracy` (`cli.py:4463`). Name the three CLIs in a2 and drop the duplicate move from r3.