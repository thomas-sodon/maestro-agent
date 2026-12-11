# Review, publication and comms: verification of the finder's candidates

Every REPLACE/RETIRE candidate was checked through two lenses: safety/invariants, and value/evidence. The method was read-only:
- prod ledgers in `/home/maestro/maestro/data`;
- `cost_samples.jsonl` re-aggregated per caller (lifetime / since 2026-09-15);
- AST function sizes and greps;
- `gh` reads (150 merged PRs, the last 100 `code-review.yml` runs, `ai-review` issues);
- the cached PR comments, re-parsed with the production `_AI_FINDING_RE`.

Every spend figure matched exactly:

| Caller | Calls | Lifetime | Last 30 days |
|---|---|---|---|
| `rejection_classifier` | 190 | $35.40 | $21.01 |
| `respond_to_messages` | 421 | $132.16 | $57.02 |
| `artifact_review` | 33 | $17.94 | $7.97 |
| `distill_findings` | 1,205 | $14.38 | $6.40 |
| `assess_criteria_outcome` | 12, last on 08-18 | $0.47 | $0 |
| `self_review` | 117 | $554.29 | — |

## Confirmed candidates (with corrections)

### 1. `maestro_review` single-call reviewer → `review_pr` workflow: CONFIRMED, with three amendments

**What checks out**
- `PRReviewer.review` is 81 LOC and makes one call (`REVIEW_MODEL="claude-opus-5-5"`, `REVIEW_EFFORT`).
- `_FUZZY_THRESHOLD = 0.6` and `_DEFAULT_MAX_DIFF_CHARS = 80_000` are as described.
- The function sizes add up to about 383 LOC: `_truncate_diff` 50, `_match_finding_to_thread` 33, `_normalize_title` 9, `_fuzzy_title_match` 6, `_find_matching_issue` 26, `_extract_keywords` 4, `_filter_tracked_findings` 25, `_is_finding_tracked` 6, `_handle_disagreements` 109, `_create_issue_for_disputed_finding` 25, `_thread_disputes_finding` 6, `_thread_has_issue_link` 3, plus `review`. That is consistent with the finder's 386.
- Package size: `maestro_review/*.py` is 2,591 LOC, of which `review.py` is 1,329. Tests are 5,358.
- `code-review.yml` (last 100 runs): 55 success, 37 failure, 5 cancelled, 3 skipped.
- `ai-review` issues: the 400-row query cap was hit (all closed). There were 161 in April, 223 in May, 12 in June, 2 in July, and 1 each in August and September, so the path is effectively dormant.

**Corrected numbers**
- **Findings:** 97 across 25 PRs (31 🐛, 51 💡, 15 ✏️), as claimed.
- **Dispositions:** 88 "Fixed…", **1 "could not prove"** (not 0), 4 other, 4 none. The 4 "other" are 2 "Surfaced for human review" on #4671 and 2 "Declined" on #4693.
- **Diff truncation is worse than "head-truncation".** `_truncate_diff` drops the *largest* files first, which is usually the core change. In the last 150 merged PRs, 27 (about 18%) exceed roughly 1,300 changed lines (about 80k chars, an estimate). This is the strongest evidence for sharding.
- **Test retirement is smaller than claimed.** `test_review_issue_linking.py` (987 LOC) also holds `TestCIWorkflowPermissions`, `TestReplyCoverageWorkflow` and `TestReplyCoverageStepInReviewJob` (lines 736–987, about 250 LOC), which must be kept. Realistic retirement is about 0.9–1.2k test LOC.

**What does not check out**
- "92% fixed means poor precision" is an inference with nothing behind it; no false-positive rate is measured anywhere.
- The recall evidence is one anecdote: #4677 had 0 AI comments, and #4681 fixed gaps on the same two files 70 minutes later.
- So the case for the workflow rests on the dropped largest files, plus a deterministic citation check (S2). It does not rest on measured precision.

**Safety**
- The AI review is LLM judgment from end to end, so no git, host or safety oracle is replaced.
- **Amendment A:** the S3 refuter must not silently suppress findings on a required check. Each verified refutation goes into the posted summary as "dropped: <title> — refuted by <quote>", so a human sees it.
- **Amendment B:** keep a slimmed `_handle_disagreements`. When a thread already carries "Could not prove" and S3 *fails* to refute, still file or link the issue mechanically, using `duplicate_of` in place of keyword matching. Removing it outright would delete the only human-visible sink for a dispute between two LLMs. It is cheap: about 60 LOC once the fuzzy/keyword helpers are gone.
- **Amendment C:** `code-review.yml` sets no `timeout-minutes` (default 360). A multi-call workflow needs an explicit job timeout below the typed-halt budget.

Everything else is right:
- vendoring the engine, since `maestro_review` has zero `maestro` imports and the boundary is enforced by `tests/test_packaging_boundary.py`;
- keeping the overflow/`_AI_FINDING_RE` parity, `_categorize_by_thread_state`, `find_unreplied_comments` and `_parse_diff_lines` mechanical.

**Risk:** medium.

### 2. `rejection_classifier` → structured node in `plan_lineage`: CONFIRMED, but it is planning machinery the plan already covers

- `learn_from_rejection` is at `maestro/evolution.py:3175`, 165 LOC; `loop/rejection_sessions.py` is 96.
- `rejection_history.jsonl` has 190 rows (08-18 to 10-10): duplicate 93, wrong_approach 53, not_needed 40, quality_issue 3, other 1.
- **The label changes no minting.** `rejection_category` is read only by `reality_inventory.py:220` and `audit_checks.measure_rejection_classes` (6446, the `not_needed` arm); no prompt reads it.
- The plan already owns this:
  - T3 lists "Optional: the lexical `rejection_classifier`, only if B6 gold agreement holds".
  - Phase 1.6 deletes the priced `update_self_model` call (`evolution.py:3330`).
- It is a single schema call, not a fan-out. File it under the plan's W-C c2 lane, not as a new non-planning workflow.
- **Correction:** do *not* retire `measure-rejection-classes`. It is a deterministic read over human reasons and is the falsifiability measure for this very change. Point its `not_needed` arm at the new `grounds`.
- **Keep:** `record_rejection`, the `record_event` `triggered_by=rejection:<id>` idempotency guard, and `mark_rejection_learned`.

**Risk:** low.

### 3. `artifact_review` plus publication: CONFIRMED RETIRE (not a workflow)

**Evidence**
- `artifact_reviews.jsonl`: 59 rows, 54 skip and 5 reuse; 0 publish or improve.
- No `*publication*` file exists anywhere under prod data.
- LOC: `artifact_review.py` 904, `prompts/artifact_review.py` 103, `publication.py` 959.

**Wiring to remove**
- `loop/iteration.py:66-67` and `loop/phases.py:53-54`;
- `public.js` `PHASE_META` (`review_artifacts`, `execute_approved_publications`);
- the `index.js` publications panel and `dashboard/ratelimit.py`;
- telegram callbacks (`iteration.py:417-418`);
- `audit_checks._MODULE_FAMILIES` ("publication");
- `cost_tracking.py:216-217`;
- `VCSClient.create_public_repo`, which only publication uses;
- the `[artifacts]`/`[publication]` sections in `maestro.toml`.

**Safety:** retiring it *shrinks* the outward-act surface; `create_public_repo` was the one sanctioned public-repo path. No human-in-the-loop gate is weakened, because the gate goes away along with the act.

**Corrections**
- `secret_scan` has one more consumer the finder missed: `conscious_workspace.py` (`has_hard_block`). Keep it.
- The overhaul plan's B7 eval row and the line 185 `setting_sources` list both name `artifact_review` and must be edited.

**Risk:** low.

### 4. `distill_findings`: CONFIRMED as a mechanical replacement (not a workflow), with the consumer analysis corrected

**The finder's claim that "the main consumer is dead since 08-18" is wrong.** `generate_task` is dormant (19 calls, the last on 08-18), but `key_findings` is read widely:
- `consciousness.py:1815`, the `introspect` task summary, which is the top spender at $942 lifetime;
- `agent._build_self_directed_pairs` (around line 2511);
- `tools.py:540`, `loop/known_state.py:76` and `task_gates.py:1002`;
- `loop/self_audit.py:125` and `audit_checks` (1469, 4481 `_INVESTIGATION_SIGNAL_RE`, 6856, 6973);
- `evolution_tend.py:3218`, which scans `result_summary+key_findings` for push markers (`DELIVERED_AWAITING_MERGE`, `OWNED_PUSH_AVAILABLE`).

Those markers are prepended by loop-authored binds (`apply_mechanical_outcome_authority`, `apply_remediation_narration_framing`, `loop/record_binds.py`), not by the distill call. A mechanical digest still works, as long as the bind chain at `agent.py:2104-2216` keeps writing the markers into `key_findings`.

The replacement is still sound: build `key_findings` from step statuses, error tails and git facts, which removes a source the `_scrub_resolution_keywords` regex has to police.

**Risk:** low–medium, because of the many readers. It is not in workflow scope.

### 5. `assess_criteria_outcome`: CONFIRMED RETIRE, conditional

- 12 calls, all from 08-16 to 08-18. 0 of 61 hot `task_history` rows carry `acceptance_criteria`.
- The only producer of criteria is `loop/task_generation.py:1230` (`generate_task`), which is dormant. That is why the gate is dormant.
- The gate is the "4b criteria-anchored override" in `loop/task_outcome.py`.
- **Condition:** retire it together with `acceptance_criteria` in `generate_task`'s schema, plus the CLAUDE.md "Criteria-anchored outcome" line. Otherwise, if task generation revives, non-landing tasks lose their only goal check: `outcome_authority` covers *landing* verdicts only.
- If criteria return, judge them with a verify lens that emits structured output, never with `_CRITERION_VERDICT_RE`.

**Risk:** very low.

## Rejected or downgraded candidates

- **`respond_to_messages` narrowing to deterministic receipts: rejected.**
  - The waste has already been fixed by `is_pre_deploy_notice` (commit a9731f7cb, 10-03). Since then: 19 calls and $2.64 for 20 human messages, about $0.14 per reply.
  - The genuine question "Why could you not apply feedback?" (10-06) was typed `instruction`, so a "receipt for instructions" would have swallowed it. Splitting questions from instructions would need a new classifier, which is exactly the scaffolding the principle warns against.
  - Keep it as is. Giving it read-only `evidence_tools` is optional. No workflow.
- **`email`/`email_tools` retire:** valid but out of scope. There are 0 `mcp__maestro_email*` mentions in 59 days of SDK transcripts, against 196 `telegram_read_messages` and 134 `telegram_send`. It is not a workflow question, and the prod `MAESTRO_EMAIL_*` env still needs checking before deletion.
- **The finder's "92% fixed = precision red flag" premise:** rejected as unsupported (see §1). It should not appear in the case for the workflow.

## Missed candidates and considerations

1. **`agent._is_abandonment_reply`** (`agent.py:513-561`): a lexical classifier over Thomas's reply that decides whether a blocked plan is abandoned or readmitted. **Keep deterministic.** It acts on a human decision, and an LLM reading of the reply would weaken human-in-the-loop. Only 2 plans in prod are currently blocked.
2. **The `self_review` cross-boundary note is supported:** $554.29 over 117 calls ($4.74 per call). A read-only fan-out (the lenses, mechanical verify and refute from §1) that feeds verified findings to the gated `auto_fix` keeps mutation where it is. Decision belongs to the implementation report.
3. **Plan-doc edits forced by these retirements:**
   - B7 (`artifact_review`) and B9 rows;
   - line 185's caller list (`artifact_review`, `assess_criteria_outcome`);
   - line 505 (`publication_enabled=False` in the eval config) becomes moot.

## Final table

| Component | Verdict | Corrected key numbers | Risk |
|---|---|---|---|
| `maestro_review` review + fuzzy/keyword dedupe | **REPLACE-BY-WORKFLOW** (amendments A–C) | about 383 prod LOC retired; about 0.9–1.2k test LOC (CI pins kept); 1 dispute / 97 findings; about 18% of PRs exceed 80k chars | Med |
| `rejection_classifier` | **REPLACE (node in the plan's c2 lane)**; keep `measure-rejection-classes` | 165 + 96 LOC; $35.40 / $21.01; label read by 2 read surfaces only | Low |
| `artifact_review` + publication | **RETIRE** | 1,966 core LOC; 0 publish; 0 proposals; drops `create_public_repo` | Low |
| `distill_findings` | **REPLACE MECHANICALLY** (not a workflow) | about 10 `key_findings` readers incl. `introspect` and tend marker scan | Low–Med |
| `assess_criteria_outcome` | **RETIRE together with `generate_task` criteria** | 12 calls ever; producer dormant | Very low |
| `respond_to_messages` | KEEP | $2.64 since the 10-03 fix | — |
| `email`/`email_tools` | RETIRE-candidate (not a workflow question) | 0 tool uses in 59 days | Low |
| Telegram/`plan_decision`/`messaging`, `issues.py`, `secret_scan`, `_is_abandonment_reply` | KEEP-MECHANICAL | trust/content-hash/human-decision owners | — |

The cached PR evidence is in `/tmp/claude-1002/-home-maestro-maestro-dev/5129edbd-40a6-45b1-8c8c-2fbb83eac527/scratchpad/` (`prs.txt`, `c_<pr>.json`).