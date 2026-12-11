# 176: Review Candidates — a Self-Scheduled, Widened `operational_review` That Files Verified Findings as Unlabelled Issues

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | `maestro/workflows/operational_review.py`, `maestro/prompts/operational_review.py`, `maestro/loop/operational_review_trigger.py`, new `maestro/loop/review_evidence.py`, new `maestro/static_sensors.py`, new `maestro/review_candidates.py`, new `maestro/dashboard/response_ledger.py`, `maestro/dashboard/app.py`, `maestro/lever_capture.py`, `maestro/evolution_fuel.py`, `maestro/loop/lifecycle.py`, `maestro/loop/iteration.py`, `maestro/loop/implementation.py`, `maestro/evolution.py`, `maestro/memory.py`, `maestro/cli.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `tests/structural_guards.py`, `CLAUDE.md`, `docs/self-evolution.md`, tests |
| **Depends on** | 155, 161, 168, 170 |
| **Derived from** | live production data via /propose, 2026-12-03; operator request 2026-12-03 |

## Description

Maestro has no fuel unless Thomas files a gap issue, and it has no way to find
a defect on its own. Each earlier way it could find defects ended in one of two
ways. Some flooded the tracker: crash triage filed 644 issues in 19 days and was
removed. Others reasoned from Maestro's own self-model: self-directed
generation and reflection were retired by 169. The one finder still running,
`operational_review` (170), is accurate but narrow. Its critic recomputes every
figure, but its evidence pack reads only five ledgers, three of them by row
count rather than by time. It posts to `messages.jsonl` and keeps no record
afterwards. Over nine runs it repeated a seven-week-old version-cost figure in
every post. It found none of the six defects a Claude Code session found the
same week.

**The failure class.** Maestro's own defect discovery has no owner that does all
three of these: reads evidence anchored to code, checks that evidence
mechanically before it acts, and writes to a bounded channel that a human
gates and that records its own yield. Every earlier attempt had at most two of
the three, so it either flooded, hallucinated, or evaporated.

**The remedy.** Keep the `operational_review` engine and its clamps, and add
three things around it.

1. Every pack section is read over a time window, and every evidence row is
   tied to a code anchor that `verify_citations` re-checks.
2. A self-scheduled weekly cadence runs under the throttle and the focus dial.
3. One injected mutating stage, the review-candidate door, files each
   surviving finding as an **unlabelled** issue. Each filed finding must cite a
   row whose anchor `verify_citations` returned `VERIFIED`. Filing is capped,
   deduplicated, and never repeats a fingerprint Thomas closed.

Thomas's `gap:maestro` label stays the only thing that turns a candidate into
fuel: `classify_gap_trust` is unchanged, and the loop never applies a label.
A falsifiable rule deletes the stage if fewer than about 30% of its first 20
candidates are labelled, or if it breaks a cost ceiling.

## Production Evidence

Data came from the loop container's bind mount (`/home/maestro/maestro/data`).
All reads were read-only. GitHub reads used `gh` and were read-only.

- **No fuel.** Over all time, `gaps.db` has 0 rows in `gap_opens` and 0 in
  `red_main_watch`. Of the 2,000 most recent issues (created 2026-03-27 to
  2026-11-24), none carries a `gap:*` label. The newest row in
  `evolution_plans.jsonl` was created 2026-10-10, 54 days ago. The production
  overlay has had `evolve_every = 5` live since the G-C flip (#4792, merged
  2026-12-02), but fuel selection still has nothing to pick.
- **`operational_review` repeats itself from stale ledgers.** It ran 9 times
  (messages rows from 2026-11-22 to 2026-12-03) and kept 43 findings, dropping
  24. One shipped version cost `$8.3947`: that figure appears in **9 of 9**
  posts. "0 open own PRs" appears in 8, and "7 fired deeds" in 7. Those
  figures come from `version_archive.jsonl`, whose newest row is 2026-10-10,
  and `deed_ledger.jsonl`, whose newest row is 2026-09-18. Both are read by
  count (`read_version_records(MAX_VERSIONS)`, `recent(MAX_DEEDS)`). Gate
  counts come from `measure_gate_triggers(n=100)` over `gate_activations.jsonl`
  (1,134 rows, the newest 2026-10-11). Even so, the 11-28, 11-29 and 11-30
  posts report "dream_digest 34, value_claim 24" as though it were current
  activity.
- **The review is cheap.** In `cost_samples.jsonl`, `ops_review_lens` made 36
  calls ($10.05) and `ops_review_synth` 9 ($2.60). That is $1.36 to $1.49 per
  run, $12.65 across 9 runs, all under the $3 clamp.
- **The current pack cannot see the defect classes.**
  - `maestro.log` (2026-10-08 to 2026-12-03) has 138 WARNING-or-worse lines in
    28 normalised classes, 8 of them first seen since 2026-11-20 (for example,
    `tend_evolution_prs: fetch origin failed`, 10 lines on 2026-12-02). No pack
    section reads them: `health.error_count` counts only ERROR lines in a
    recent tail, and `DiagnosticSnapshot.blind_spots` already says "warnings
    are invisible".
  - The dashboard writes no persisted response record. Its only record is the
    container's stdout, which a recreate wipes. Since its 2026-12-03 12:48 UTC
    start: 611 responses (577 `200`, 32 `401` across 31 distinct unauthenticated
    scanner paths, 2 `405`, 0 `409`).
  - `lever_attempts.jsonl` holds one row (2026-08-23 by file mtime), and
    `LeverAttempt` carries no timestamp, so it cannot be read by window.
  - `replay_results.jsonl` does not exist; no `plan-eval --record` has run in
    production.
  - Review threads on the 30 most recently updated merged PRs (merged
    2026-11-25 to 2026-12-03): 35 threads, 0 unresolved.
- **Precedents for issue floods.**
  - The loop's login has authored 797 issues: 644 `Crash detected: …` issues
    filed 2026-04-07 to 2026-04-25 (88 closed `NOT_PLANNED`), and 35
    `[Maestro] Implementation failed / Quality gate failed` issues filed
    2026-04-02 to 2026-09-11 (median 48.6 days to close).
  - GitHub Actions filed 886 `ai-review` issues from 2026-03-27 to 2026-09-27
    (375 `suggestion`, 317 `nit`).
  - The human-run `/bug-hunt` skill filed 301 `[bug-hunt]` issues between June
    and October, all now closed. It is the finder that actually works, and it
    runs outside the loop.

## Prior Point Fixes (whack-a-mole ledger)

| Identifier | What it patched | Why the class survived | Retired by this design |
|---|---|---|---|
| `f8c878936` → `a5b5f8cae` (crash auto-triage) | Filed an LLM-triaged issue per crash | No dedup, cap or verification: 644 issues in 19 days; removed as "noise" | Its role returns, capped and verified, through the step 4 door |
| `loop/implementation.py` terminal-failure `create_issue(labels=["bug"])` | Filed an issue per terminally failed plan | A loop-authored issue site outside any door, with no dedup or yield measurement | Step 8 routes it through the door; `EvolutionEngine.create_issue` is deleted |
| GitHub Actions `ai-review` issue filing (ended 2026-09-27) | Filed reviewer findings as issues | 886 issues, mostly `suggestion`/`nit`; no human gate on volume | Superseded by step 2's reviewer-finding rows feeding the capped door |
| Self-directed generation (`loop/task_generation.py`, deleted by 169 r3) | Let the loop invent its own work | Reasoned from its self-model and journal; 87 of 190 rejections were re-mints (164) | Evidence rows come only from ledgers and the tree, never the journal or self-model (step 2 guard) |
| Reflection / contemplation (169 r2) | Gave the loop introspective findings | Targeted code that no longer existed (plan `02595f9c588b`, `[V8:K3:D] The target no longer exists`) | Each filed row needs a `VERIFIED` code anchor (step 5) |
| Self-health detectors (155 step 2: `detect_red_main`, `detect_source_budget`) | Gave the loop zero-SDK detectors | Cover two facts only; 0 `gap_opens` rows ever | Kept; the door adds a wider, human-gated channel next to them |
| `operational_review` (170) | Gave Thomas an on-demand review | Count-based stale reads, no durable output, no cadence; same finding 9 of 9 times | Step 1 (windowing) and steps 4 to 6 |

## Relevant Findings

- `maestro/workflows/operational_review.py` (`run_operational_review`, `build_evidence_pack`, `critique`, `judge_finding`, `EvidenceInputs`, `BUDGET_USD`, `MAX_CALLS`, `LENS_WIDTH`) — a pure module that does no I/O. Stage 3 is the one injected `post` callback. Findings cite only figure ids, and the critic recomputes each one from `EvidenceInputs`. The four lenses plus one synth make 5 of the 8 allowed calls.
- `maestro/loop/operational_review_trigger.py` (`collect_evidence_inputs`, `make_post`, `service_banked_review`, `handle_review_command`, `run_cli_review`, `_mutate_slot`, `WINDOW`) — the one I/O layer. It reads by count (`measure_gate_triggers(..., n=GATE_TRIGGER_TAIL)`, `deed_backend.recent(MAX_DEEDS)`, `memory.read_version_records(MAX_VERSIONS)`), shares one 24h slot between `/review` and the CLI, and runs nothing on a schedule.
- `maestro/workflows/engine.py` (`fan_out`, `_validate`) and the CLAUDE.md *Read-only workflow engine* invariant — a node may never mutate. A mutating stage is an injected callback, and Stage 3's message post is the first one wired. `WORKFLOW_IMPORT_PURITY` in `tests/structural_guards.py` keeps `maestro/workflows/` away from `executor` and `tool_gating`.
- `maestro/workflows/citations.py` (`verify_citations`, `CitationReport.keeps`, `CitationVerdict`, `_READERS`) — `keeps` passes both `VERIFIED` and `UNVERIFIED`, so filing needs a stricter predicate, `VERIFIED` only. `VERIFIER_ERROR` raises `CitationVerifierError`. Readers re-run only over the tree (`read_source`, `grep_source`, `find_definition`), never over the data directory.
- `maestro/tools.py` (`issues_tools` → `create_issue`) — the gap-label refusal lives only in this MCP tool handler. `maestro/issues.py` (`IssueTracker.create`) and `maestro/vcs.py` (`CodeHost.create_issue`, documented as best-effort and returning `None` on failure) refuse nothing. Today an in-process caller is fenced only by the `gap_issue_owner` guard's literal-spelling detector, which catches a `gap:` string literal but not a label taken from `GAP_LABELS`.
- `maestro/evolution_fuel.py` (`classify_gap_trust`, `_operator_labelled`, `select_evolution_fuel`, `render_gap_block`, `is_gap_label`) — a bot-authored issue labelled by an operator login reads as `operator` trust and ranks as class 2 (`fuel_class_of`). A label applied by the loop's own login reads as `unverified`. `render_gap_block` already fences the issue body as untrusted. A candidate therefore becomes fuel only by Thomas's hand, with no change here.
- `maestro/lever_capture.py` (`fire_and_capture`, `LeverAttempt`) — the house pattern for recording a fire and verifying it on re-read. `LeverAttempt` has no timestamp.
- `maestro/loop/lifecycle.py` (`phase_will_run`, `_BUDGET_GATED_PHASES`, `_FOCUS_SUPPRESSED_PHASES`) — the sets that hold the throttle and the focus dial (`work_target().focus_profile`). `maestro/loop/iteration.py` calls `service_banked_review` at the iteration boundary.
- `maestro/diagnostics.py` (`build_diagnostic_snapshot`, `DiagnosticSnapshot.blind_spots`) — counts ERROR lines in a recent tail only.
- `maestro/dashboard/app.py` (`create_app`) — sets the middleware order. CLAUDE.md *Dashboard as thin status layer* allows the dashboard to write only plan status and messages.
- `maestro/flag_lifecycle.py` (`EXPERIMENTAL_FLAGS`, `ExperimentalFlag.gate`) — flag horizons and gate-fire counts, which read `gate_activations.jsonl`. That ledger has been silent since 2026-10-11 because the loop minted nothing.
- `maestro/secret_scan.py` (`redact_credentials`, `has_hard_block`) — the redaction applied before any body leaves the host.

### The six operator-reported defects against the design

| Defect (Claude Code session, week of 2026-11-26) | Today's pack | Section that would surface it |
|---|---|---|
| Dashboard 409 on legacy plan hashes | none | Step 3 response ledger: a `409` count on `POST /api/plans/{plan_id}/reject` and `/approve` (only once it fires in production) |
| Two-write refusal path (`_record_obsolete_duplicate`; `e9e0df4c8` fixed only `record_invalid`) | none | **Not closed.** It is a crash-window race with no runtime trace (see Out of scope) |
| Replay flag drift | none | Step 2 replay-delta rows, once `plan-eval --record` runs (blind spot until then) |
| Write-only field | none | Step 2 static rows (`static_sensors.write_only_fields`) |
| Dead parameter (`gap_pinned`: refuted on re-check, it is still read) | none | Step 2 static rows (`static_sensors.dead_parameters`) would have tested the claim |
| Missing accessor | none | Only as a runtime `AttributeError` log class (step 2). A static "missing accessor" sensor is out of scope |

## Implementation Plan

### Phase 1 — Evidence that cannot be stale and is anchored to code

1. [ ] **Window every pack section by time.** `maestro/loop/operational_review_trigger.py`, `maestro/workflows/operational_review.py`, `maestro/lever_capture.py`. In `collect_evidence_inputs`, read versions, deeds and gate activations over the activity window's start time instead of by count. Each section renders its ledger's newest-row date. A ledger with no row in the window yields zero figures and a blind-spot line (for example, `version archive: no row in window (newest 2026-10-10)`). `LeverAttempt` gains an optional `timestamp`, defaulting to `None` for legacy rows, which never enter a window.
   - *Depends on:* none.
   - *Acceptance:* (unit, `mem_fs`) With a `version_archive` whose newest row predates the window, the rendered pack contains no `version.*` figure. A finding citing `version.0.cost_usd` drops as `unknown_figure`.
   - *Deletes:* the count-based reads (`GATE_TRIGGER_TAIL`, `MAX_DEEDS` and `MAX_VERSIONS` as row counts) from the pack path.
2. [ ] **Anchored evidence rows.** New `maestro/loop/review_evidence.py` (the I/O readers) and new `maestro/static_sensors.py` (pure `ast`). Add a frozen `EvidenceRow`: section, entity key, fingerprint, count in window, first seen, last seen, and an anchor `Citation`. `EvidenceInputs` gains `rows`, and each row renders as figure `row.<section>.<fingerprint>`, so the existing critic recomputes it. The readers, all $0 in SDK terms:
   - normalised WARNING/ERROR/CRITICAL classes from `Config.app_log_path` and its rotated siblings, with first seen across retained logs (anchor: `grep_source` of the template's literal head);
   - `gate_activations` counts by `(gate, action)` in the window (anchor: the gate name at its `log_gate_activation` call site);
   - lever attempts with `result` or `verified` false;
   - unresolved or recurring reviewer findings on PRs merged in the window, read through the existing `CodeHost` (anchor: the cited path);
   - per-validator deltas between the last two `replay_results.jsonl` rows (anchor: `find_definition` of the validator);
   - step 3's response ledger;
   - `static_sensors.dead_parameters` and `static_sensors.write_only_fields` over `Config.work_target().gate_source_path`, skipping test code by `counts_for_uncalled_scan` (anchor: `SYMBOL`).
   One new lens, `defects`, reads only the `row.*` sections. That makes 6 calls, under `MAX_CALLS`.
   - *Depends on:* 1.
   - *Acceptance:* (unit) A seeded log class, gate row and dead parameter each render as a recomputable `row.*` figure with a non-empty anchor. A structural test proves `review_evidence` never opens `journal.jsonl` or reads the self-model.
   - *Deletes:* none.
3. [ ] **Dashboard response ledger.** New `maestro/dashboard/response_ledger.py` and `maestro/dashboard/app.py`. A middleware installed *inside* `BearerAuthMiddleware` appends one row per `>=400` response to `http_responses.jsonl` (route template, method, status, timestamp) under `file_lock`, but only for a request that passed the credential check: `BearerAuthMiddleware` sets `request.state.authenticated = True` on that branch alone (never for a `_PUBLIC_PATHS` / `_PUBLIC_PREFIXES` pass-through), and the ledger records nothing without the flag. With no `dashboard_token` configured BearerAuth is not installed, so the ledger is not installed either. An unmatched route collapses to `<unmatched>`, so the 31 scanner paths cannot inflate the keys. `Memory.archive()` rotates the file with the telemetry sidecars. This step amends CLAUDE.md *Dashboard as thin status layer* to name the ledger. Gated by `[dashboard] response_ledger_enabled`, default off.
   - *Depends on:* none.
   - *Acceptance:* (unit) An unauthenticated scanner `401`, a `/static/<anything>` `404`, and a failed `/login` POST each write no row, and with no `dashboard_token` the ledger middleware is absent. A `409` from `approve_plan_action`'s `PlanContentHashMismatchError` branch writes one row keyed `POST /api/plans/{plan_id}/approve`.
   - *Deletes:* none.

### Phase 2 — One door, a human-gated channel

4. [ ] **The review-candidate door.** New `maestro/review_candidates.py`. Its one opener, `file_review_candidate(row, finding, *, tracker, ledger, operators)`, works like this:
   - The title is deterministic and unique per fingerprint, `[review-candidate] <section>: <entity key> (<fp8>)`, where `<fp8>` is the first 8 hex characters of the fingerprint. No model text reaches a title (the `_TITLE_SUMMARY` precedent). Because no by-number host read returns an issue body (`IssueMeta` carries only state, title and labels), the title is what ties an issue to its fingerprint; the body marker is for humans and search only.
   - The body is the critic-surviving finding, the evidence row, its verified anchor, and a `review-candidate:<fingerprint>` marker, passed through `redact_credentials` and refused before the create call when `has_hard_block` matches the final body.
   - The door has **no `labels` parameter**.
   - It follows the `evolution_fuel.open_gap_issue` pattern: the issue number `tracker.create` returns is appended to an append-only `review_candidates.jsonl` (under `file_lock`), and that ledger row is the authoritative dedup key. Host state is read by number (`tracker.meta` / `IssueTracker.closure`), never through search: the `CodeHost.list_issues` contract forbids backing an idempotency check with `title_contains`, whose index is eventually consistent. A `title_contains` search may run only as an advisory extra check whose hits are re-checked against the exact title; a search miss never means "not filed" or "safe to file". A fingerprint closed by an operator login (`IssueTracker.closure`) is recorded `declined` and never filed again. An unreadable host files nothing (fail closed).
   - A `None` create return (best-effort `CodeHost.create_issue`: a timeout or unparsed response may follow a real create) appends a `pending_unconfirmed` row for the fingerprint, which blocks automatic refiling. A later run reconciles it with an exact-title search on the fingerprint-suffixed title, whose hits are re-checked by number (exact title equality, so another fingerprint's issue can never match): a confirmed hit records that number as the fingerprint's filed row; refiling is allowed only after an operator clears the row or after three runs whose searches all confirm a miss.
   - The create call goes through `fire_and_capture(lever="file_review_candidate", verify=...)`, whose verify is a by-number read (`tracker.meta(number)`: the issue exists, is open, and its title exactly equals the fingerprint-suffixed title), so `filed` stamps only from that re-read. No body read is needed, so `IssueMeta`, `maestro/vcs.py` and `maestro/issues.py` are unchanged.
   A new `review_candidate_owner` entry in `tests/structural_guards.py` makes this module the sole in-process caller of `IssueTracker.create` / `CodeHost.create_issue` (the `IssueTracker.create` wrapper itself, the MCP `issues_tools.create_issue` handler and `evolution_fuel.open_gap_issue` are permanent allowlist entries — the last is proposal 155's operator-trust gap door, which labels by design and is never routed here; two shrink-only rows, both deleted in step 8: `maestro/evolution.py`'s `EvolutionEngine.create_issue`, and `maestro/loop/implementation.py`'s terminal-failure `agent.evolution.create_issue(...)` call, which a detector keyed on the `.create_issue` attribute matches too). It also proves no `labels=` keyword appears at its create call and that the module never calls `add_label` / `remove_label`.
   - *Depends on:* none.
   - *Acceptance:* (unit, mocked tracker) The guard is green on today's tree with `open_gap_issue` as a permanent entry. A second call with the same fingerprint files nothing. An operator-closed fingerprint records `declined`. A `None` create return records `pending_unconfirmed`, and when the issue in fact exists the next run files nothing and records its number. A search-index miss right after create (search returns nothing, `meta(number)` finds the issue) neither re-files nor records `result=false`. Two fingerprints sharing a section and entity key get distinct titles, and reconciling one never records the other's issue. A body that `has_hard_block` matches is never sent. The guard's synthetic bypass (`tracker.create(t, b, labels=[...])` in another module) fails.
   - *Deletes:* none.
5. [ ] **Stage 4: file what survives.** `maestro/workflows/operational_review.py` (signature only) and `maestro/loop/operational_review_trigger.py`. `run_operational_review` takes an optional injected `file_candidates` callback, called once after `post`. The pure module still does no I/O. The trigger's callback admits a finding only if all of these hold:
   - it survived the critic (and the synth, when one ran);
   - it cites at least one `row.*` figure;
   - every cited row's anchor is `VERIFIED` by `verify_citations`. `UNVERIFIED` does not file, even though `CitationReport.keeps` would keep it. `CitationVerifierError` propagates after the post, so the review stays posted and the failure is loud.
   Admitted findings are capped at `[loop] ops_review_max_candidates_per_run` (default 3), newest first-seen first. The post's footer names each filed issue number. Gated by `[loop] ops_review_candidate_issues_enabled`, default off and registered in `EXPERIMENTAL_FLAGS`.
   - *Depends on:* 2, 4.
   - *Acceptance:* (unit, `WorkflowSeam` fake) A finding citing only `spend.*` figures files nothing. A finding citing a row whose anchor is `UNVERIFIED` files nothing. Five eligible findings file exactly the cap. With the flag off, the posted text and the call count are byte-identical to today.
   - *Deletes:* none.
6. [ ] **Self-scheduled cadence.** `maestro/loop/lifecycle.py`, `maestro/loop/iteration.py`, `maestro/loop/operational_review_trigger.py`. A new cadence phase, `scheduled_review`, joins `_BUDGET_GATED_PHASES` and `_FOCUS_SUPPRESSED_PHASES`. When `phase_will_run` admits it, `bank_scheduled_review` banks a request in the existing slot (with `source = "schedule"`) once `started_at` is at least `[loop] ops_review_schedule_days` old (default 0, meaning off). It then runs through `service_banked_review`, sharing the 24h refusal, the $3 / 8-call clamp, and the throttle with `/review`. The run label is `operational_review:scheduled:<stamp>`, so `cost-report --by-run-label` separates scheduled runs from manual ones.
   - *Depends on:* none (useful alone; it files only with step 5's flag).
   - *Acceptance:* (unit) The phase does not bank under `budget_throttle_active`, under `external_delivery`, under `--smoke`, or inside the cadence. A banked scheduled request after a manual run inside 24h is cleared `superseded`, as today.
   - *Deletes:* none.

### Phase 3 — Measured yield, and deletion if it fails

7. [ ] **Graduation readout.** `maestro/cli.py`, `maestro/evolution_fuel.py`, `maestro/flag_lifecycle.py`, `docs/self-evolution.md`. A read-only `maestro review-candidates` (with `--json`) joins `review_candidates.jsonl` to host state. For each candidate it reports filed, open, labelled, declined, or closed some other way. "Labelled" means a gap label whose latest actor is an operator login, read through a new `evolution_fuel.operator_labelled_gap` (the owner keeps every `gap:*` spelling). The readout also shows $/run and $/labelled candidate from `cost_samples` by run label. The readout shows the sample close and the evaluation date (close + 14-day triage grace). The `EXPERIMENTAL_FLAGS` notes for both flags carry the rule below, including that evaluation date, so `audit-flags` shows it.
   - *Depends on:* 4.
   - *Acceptance:* (unit) On fixture rows, two of five labelled by an operator and one labelled by the loop's own login reads as a label rate of 2/5. The bot label counts as a tripwire, not a label.
   - *Deletes:* none.
8. [ ] **Retire the ad hoc issue site.** `maestro/loop/implementation.py`, `maestro/evolution.py`. The terminal implementation-failure branch files through the door's second opener, `file_impl_failure(plan, *, tracker, ledger)`, keyed `impl_failed:<plan_id>`, unlabelled and deduplicated. It needs no evidence row or anchor, and its ledger rows carry `source="impl_failed"`, which the graduation sample, the label rate, the $/labelled figure and the per-run cap tripwire all exclude (they count only `source="review"`). Then `EvolutionEngine.create_issue` and both shrink-only allowlist rows in `review_candidate_owner` (it and the `loop/implementation.py` call site) are deleted.
   - *Depends on:* 4 (and step 4's door having filed in production without a tripwire).
   - *Acceptance:* (unit) A terminal failure on the same plan twice files one issue. An `impl_failed` row is absent from the `review-candidates` readout's sample and rate. The guard's allowlist no longer names `evolution.py` / `EvolutionEngine.create_issue` or the `loop/implementation.py` call site.
   - *Deletes:* `EvolutionEngine.create_issue`; the `labels=["bug"]` literal.

### Graduation rule (falsifiable)

The rule is judged on the first **20 filed review candidates** (`source="review"`; `impl_failed` filings never count), with a deadline of
**12 scheduled runs**, whichever comes first. The sample closes at that point,
but the rule is evaluated only after a **14-day triage grace period** from the
sample's close, so every counted candidate (including the last run's) has had at
least 14 days for an operator to label or close it; filings after the close are
not counted. With n filings in the sample (n >= 10), the label threshold is
ceil(0.3 x n), which is 6 for a full sample of 20. Step 7's `review-candidates`
readout and both flags' `EXPERIMENTAL_FLAGS` notes state the evaluation date as
sample close + 14 days, so `audit-flags` shows the correct horizon.

- **Promote.** At least ceil(0.3 x n) are labelled `gap:*` by an operator
  login, the mean cost per run is at most **$2.00**, and the cost per labelled
  candidate is at most **$5.00**. Then promote: production canary first, then
  base default, then collapse through `CUTOVER_FLAGS`.
- **Delete.** If the label rate is below 30%, or either cost ceiling is broken,
  or fewer than 10 candidates were filed by the deadline (too little signal to
  justify the cadence), delete step 5, `file_review_candidate` and both flags. Step 8's `file_impl_failure` stays (with the door's dedup ledger), so terminal implementation failures keep an issue-filing path rather than losing it. Add
  a `RETIRED_CONCEPTS` row. The evidence widening (steps 1 to 3) stays, because
  it serves `/review` on its own merits.
- **Tripwires** halt filing, by turning the flag off, before the window closes:
  - any `gap:*` label on a candidate whose actor is the loop's own login or an
    automation actor;
  - any fingerprint filed twice;
  - more than the cap filed in one run;
  - any body that `has_hard_block` matches at the pre-send check (it is refused, counted, and halts filing for the run).

## Testing Strategy

- **Unit, all under `mem_fs`, with `SubprocessCodeHost` / `IssueTracker`
  mocked.** Window boundaries, including a row exactly at the window start.
  Log normalisation stays stable across digits, quoted strings and hex ids.
  Static sensors are checked on synthetic modules covering overrides,
  `Protocol` methods, `_`-prefixed and `*args` parameters, and fields read only
  by tests. Door dedup covers open, closed, operator-closed,
  host-unreadable and search-index-miss issues. `fire_and_capture` records the re-read, not the
  create return.
- **Workflow.** The `WorkflowSeam` fake drives lens and synth replies through
  `critique` into stage 4. A `CitationVerifierError` raised after the post
  leaves exactly one `messages.jsonl` row.
- **Structural** (`tests/structural_guards.py`).
  - `review_candidate_owner`: sole creator outside its permanent entries (the
    `IssueTracker.create` wrapper, the MCP handler, 155's
    `evolution_fuel.open_gap_issue`) and its two shrink-only rows until step 8
    (`EvolutionEngine.create_issue`, `loop/implementation.py`'s
    `agent.evolution.create_issue` call), no `labels=`, no label calls; its
    synthetic bypass must fail.
  - `gap_issue_owner` stays green: the door spells no `gap:` literal.
  - `WORKFLOW_IMPORT_PURITY` stays green: `operational_review.py` imports no
    issue tracker.
- **Component.** One test runs a scheduled run end to end with a fake seam and
  a fake host: banked, run, posted, filed, readout.
- No test runs `tests/live`. No test sets `MAESTRO_LIVE_LLM`.

## Risk Assessment

- **Self-fuelling.** The loop never labels. `classify_gap_trust` reads a label
  applied by its own login as `unverified`. The new guard forbids `labels=` and
  label calls in the door, and a bot label on a candidate is a tripwire.
- **Noise.** The crash-issue flood and the `ai-review` flood both came from
  filing without a cap or dedup. Here filing is capped at 3 per run and once
  per fingerprint for all time. An operator close is never re-filed, and the
  graduation rule deletes the stage on low yield.
- **Untrusted text.** A candidate body mixes model prose with log text. When
  Thomas labels it, `render_gap_block` already fences the body as untrusted.
  Bodies are redacted and refused on a hard-block match.
- **Dashboard write.** This is a new write surface, so the invariant amendment
  ships in step 3 and the step stays default off. Recording only requests that passed the credential
  check (`request.state.authenticated`) keeps scanners and public-path probes out.
- **Cost.** The run is bounded by the existing $3 / 8-call clamp, and its
  measured average is $1.41. A fifth lens adds about $0.28 per run.
- **Rollback.** Each flag turns off independently. With all flags off, the
  loop's behaviour is unchanged except for step 1's windowing of a read-only,
  operator-triggered surface. That change only removes stale figures, and
  reverting the commit restores the old reads.

## Out of scope

- **The two-write refusal path** (`_record_obsolete_duplicate`) and other crash-window races.
  They leave no runtime row, so no ledger section can see them.
  `/bug-hunt` remains their finder.
- **A static "missing accessor" sensor.** Only its runtime `AttributeError`
  shape is covered.
- **Scheduling `plan-eval --record` inside the loop.** Its `git archive`
  replays are heavy, so the replay section stays a declared blind spot until
  recorded runs exist.
- **Applying any label, opening any `gap:*` issue, or changing fuel ranking.**
  `evolution_fuel` keeps all three.
- **Re-deriving `ExperimentalFlag.gate` counts.** 168 step 4 owns the
  `audit-flags` rewrite.
