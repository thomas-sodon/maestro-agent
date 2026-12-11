# 160: Measurement, Replay and the Live Harness — Prove Plan Validity Before Changing How Plans Are Made

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | in-progress |
| **Affects** | `maestro/config.py`, `maestro.toml`, `maestro/loop/lifecycle.py`, new `maestro/planning/plan_status_history.py`, new `maestro/planning/plan_corpus.py`, new `maestro/planning/plan_replay.py`, new `maestro/planning/plan_validity_report.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `docs/loop-lifecycle.md`, `maestro/cli.py`, new `tests/live/`, new `scripts/live-check.sh`, `pyproject.toml`, `tests/conftest.py`, tests |
| **Depends on** | 159 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (§5 Verification); research `r_pipeline-trace.md`, `t_design.md`, `t_test-infra.md`, `t_token-telemetry.md` |

## Description

Before the overhaul changes how plans are made it must be able to *measure*
whether a plan is valid, replay history against a candidate pipeline, and run a
fenced live e2e suite against the production default model. This proposal adds
the production freeze switch (lane a0), the plan status history, one
`plan-validity` read surface that folds four scattered `measure-*` commands, a
replay harness with pinned trees and ledger cut-offs, and the live harness.

The token-metering half (T0) is designed here and built in lane a3 as step
161.3, next to `run_label`, because both edit the same SDK seam.

## Relevant Findings

- `maestro/loop/lifecycle.py` (`phase_will_run`) — the phase gate the `implementation_enabled` kill switch hooks into.
- `maestro/cli.py` (`measure-dead-on-arrival-mints`, `measure-planning-grounding`, `measure-rejection-classes`, `measure-premise-accuracy`) — four read surfaces over the same plan ledger that `plan-validity` folds.
- `maestro/memory.py` (`update_plan_status`, `refine_plan`, `mark_plan_obsolete`) — status writers with no append-only history; replay needs one.
- `tests/conftest.py` (`_block_real_sdk_transport`, `_fake_auth`, `_block_external_commands`) — the fixtures the live suite overrides by same-name fixtures.
- `tests/_live_state_fence.py` — the fence the live suite reassigns to include the production data root.

## Implementation Plan

1. [x] **`[loop] implementation_enabled` kill switch.** Lane a0.
   - *Status:* merged (PR #4702).
   - *Files:* `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py` (the `CutoverFlag` `retain` row), `maestro/loop/lifecycle.py`, `maestro.toml`, `docs/loop-lifecycle.md`, `tests/test_implementation_enabled_flag.py` (new), `tests/test_cutover_flag_collapse.py`, `tests/component/test_config_integration.py`.
   - *Depends on:* none.
   - *Acceptance:* (unit) with the flag false the implementation phase does not run while Tend and remediation still do.
   - *Deletes:* none.
   - *LOC:* ~40.
2. [x] **Append-only `plan_status_history.jsonl`.** Lane a2. Every status change, refine and obsolete appends one row under `file_lock`; it has its own archive rule and is not `events.jsonl`.
   - *Status:* merged (PR #4711).
   - *Files:* `maestro/planning/plan_status_history.py` (new), `maestro/memory.py` (wiring only), `tests/test_plan_status_history.py` (new).
   - *Depends on:* 160.1.
   - *Acceptance:* (unit) each of `update_plan_status`, `refine_plan` and `mark_plan_obsolete` appends exactly one row.
   - *Deletes:* none.
   - *LOC:* ~150.
3. [x] **`maestro plan-validity` read surface.** Lane a2. Accept rate, premise accuracy, re-mint rate, $ per accepted plan, refresh calls and decision counts, `--since` / `--json`.
   - *Status:* merged (PR #4711).
   - *Files:* `maestro/planning/plan_validity_report.py` (new), `maestro/cli.py` (wiring), `tests/test_plan_validity_report.py` (new).
   - *Depends on:* 160.2.
   - *Acceptance:* (unit) the four folded measures reproduce their current outputs on a `mem_fs` fixture.
   - *Deletes:* `measure-dead-on-arrival-mints`, `measure-planning-grounding`, `measure-rejection-classes`, `measure-premise-accuracy` subcommands and their bodies.
   - *LOC:* ~250 added / ~400 deleted.
4. [x] **Corpus, replay and `maestro plan-eval`.** Lane a2. Labels ACCEPT, ACCEPT_IMPL_FAIL, REJECT (A–G tags), DOOR_REFUSED, EXCLUDED; `mint_sha` from the deploy `ref=`; tree via `git archive` into a `TreeView` (mocked in unit tests); ledger cut-offs at `created_at` / `reviewed_at`; tune 08-16→09-30, hold out 10-01→10-10; Wilson 80% intervals; `--record` writes `replay_result` rows; a frozen 40-row `mem_fs` regression fixture.
   - *Status:* merged (PR #4711). G-A replay (2026-11-10): keep-all over plans from 2026-09-01 on gives 12.9% (20/155) at the `reviewed_at` cut-off, against `plan-validity`'s 11.8% (18/153); Thomas accepted the `reviewed_at` reading. At `created_at` only 31 plans score, since plans refined after creation are not scored. *2026-11-19:* `reviewed_at` is now `plan-eval`'s default cut-off, and `--split baseline` (created from 2026-09-01 on) replays that window without a script; it reads 12.9% (20/155).
   - *Files:* `maestro/planning/plan_corpus.py` (new), `maestro/planning/plan_replay.py` (new), `maestro/cli.py` (wiring), `tests/test_plan_replay.py` (new).
   - *Depends on:* 160.2.
   - *Acceptance:* (unit) the leakage test proves no ledger row after the cut-off reaches a validator; (replay) `plan-eval` reproduces the 11.7% accept rate ±2.
   - *Deletes:* none.
   - *LOC:* ~400.
   - *Size exemption (steps 2–4, lane a2):* the lane ships as one PR of about 1,040 production lines, over the umbrella's ~400-LOC lane rule. Steps 3 and 4 both read step 2's history and share the corpus, so a split would ship a read surface with nothing to read; Thomas accepted the size on 2026-11-07.
5. [x] **Live-suite fences and harness.** Lane a4. `addopts` gains `-m 'not browser and not live'`; opt-in checked in `pytest_runtest_setup` (needs `MAESTRO_LIVE_LLM=1` plus a real credential, refuses under CI); same-name fixture overrides; mandatory tmp `CLAUDE_CONFIG_DIR`; a `BudgetedCostSampleStore` over a tmp dir; a finaliser asserting production `cost_samples.jsonl` unchanged; `cli.configure_sdk_runtime` extracted; `make_agent` wiring with `FullMockVCS`, `MockCodeHost` and `RecordingNotifier`.
   - *Status:* merged (PR #4713).
   - *Files:* `pyproject.toml`, `tests/live/conftest.py` (new), `maestro/cli.py` (extract only), `tests/test_live_fences.py` (new).
   - *Depends on:* 160.4.
   - *Acceptance:* (unit) the default pytest run deselects `tests/live/` and keeps 100% coverage; opt-in without credential refuses.
   - *Deletes:* none.
   - *LOC:* ~300.
6. [x] **Scenario pack, H2 header and `scripts/live-check.sh`.** Lane a4. Sidecar header fields `system_sha256`, `identity_slab_present`, `untrusted_input`, `setting_sources`; tier S/B scenario JSON and `baselines.json`; the report records sha, config fingerprint, model, CLI version, billing, tokens, USD and assertions with a sha256.
   - *Status:* merged (PR #4713). G-A baseline (2026-11-10, k=3, `claude-opus-4-8`, OAuth billing, $4.09): S1, S2, B1 and B2 each passed 3/3 with no retries; recorded in `baselines.json`.
   - *Files:* `scripts/live-check.sh` (new), `tests/live/scenarios/` (new), `maestro/logs.py` (header fields), `tests/test_transcript_header_fields.py` (new).
   - *Depends on:* 160.5.
   - *Acceptance:* (unit) header fields are written and parsed by `maestro/logs.py`; (live) the G-A baseline run of tiers S and B at k=3 writes `baselines.json`.
   - *Deletes:* none.
   - *LOC:* ~250.
   - *Observation:* flake policy — a D failure is real; one transient retry; one k/n re-run; two misses fail.
   - *Scenario gap (accepted 2026-11-08):* the pack ships S1 and S2 (`propose_plan` shape, rejection-classifier label) and B1 and B2 (`propose_plan` grounded `files_affected`, rejection classifier on an already-shipped reason). The G-A baseline records this pack as built. The umbrella's planned L-B1 (`planner.decompose`), L-B2 (sandboxed `run()` on a toy repo), L-B9 (`respond_to_messages`) and the L-W0b cache experiment are owed by a later lane before G-R, which compares against this baseline; only B2 corresponds to the planned L-B6. *Update 2026-11-11:* L-B1, L-B9 and L-W0b now ship as B3, B4 and S3 and are owed a human baseline run; L-B2 stays owed, because it executes model-written Bash and the devbox has no OS sandbox (`bubblewrap`/`socat`) for Claude Code's Bash sandbox to use. *Baselined 2026-11-12* (report `20261112T004334Z`, k=3): B3, B4 and S3 each pass 3/3. L-W0b finding for T4: two separate sessions sharing a byte-identical system prompt read the whole 22,836-token prefix from cache (99.99%) once it is warm. On a cold prefix, the second session started right after the first still wrote the prefix again. A shared prefix therefore carries over across sessions, but a fan-out has to warm it with one node before releasing the others. *2026-11-12:* with both installed, L-B2 ships as B5 (sandboxed `run()` on a toy repo, `tests/live/sandbox.py`) and is owed its baseline run. *Baselined 2026-11-18* (report `20261118T154643Z`, k=3): B5 passes 3/3 with all five oracles 3/3, after the managed-settings `bwrapPath` fix let Claude Code's sandbox jail Bash on the devbox (#4729, #4730); every tier S and B scenario G-R compares against the G-A baselines (L-B1, L-B2, L-B9) now has one; G-R's L-B5w is still owed by proposal 170's `operational_review`. *2026-11-26:* for proposal 159's G-B gate, L-S4 ships as S4 (isolated probes and the floor-token canary) and L-A4's phase-1 subset as A4 (tier A: author framing, setting sources and tool surface, with the `smoke_probe` slab inverse), selectable with `MAESTRO_LIVE_ONLY` / `live-check.sh --only`; both are unbaselined and owed a human run.

## Testing Strategy

Unit tests per step under `mem_fs` with mocked VCS and SDK; the replay leakage
test and the 40-row fixture; the live suite runs only by hand at gates and never
in CI.

## Risk Assessment

The live suite could touch production state or spend uncontrolled money; the
fence reassignment, the cost-sample finaliser, per-tier budgets and the CI
refusal mitigate it. Replay could overfit; the held-out month and
pre-registered thresholds mitigate it. Every step is additive and revertible.
