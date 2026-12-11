# Review, publication and comms: which single-call reviewers should become workflows

**Bottom line.** Only one component in this subsystem clearly earns a fan-out workflow: the `maestro_review` CI reviewer. One more call becomes a node in the planned lineage workflow: `rejection_classifier`. Most of the rest is either mechanical truth/safety machinery to keep, or LLM scaffolding that measures as dead and should be retired outright, not wrapped in a workflow.

Sources: prod ledgers in `/home/maestro/maestro/data` (read-only), `wc -l`, AST function sizes, and `gh` reads of the last 150 merged PRs and the last 100 `code-review.yml` runs. Spend figures are lifetime and the last 30 days (Sep 15 – Oct 15) from `cost_samples.jsonl`.

---

## 1. `maestro_review` (CI AI code review): REPLACE-BY-WORKFLOW

**Today.** `PRReviewer.review()` (`maestro_review/review.py`, 81 LOC) makes one bare `query()`:
- model `claude-opus-5-5`, effort `high`, tools `Read/Glob/Grep`;
- prompt `CODE_REVIEW_PROMPT`;
- the diff is head-truncated to 80k chars by `_truncate_diff`.

Output is parsed JSON, then posted. Around that single call sit about 300 LOC of lexical machinery that make up for its unreliability:
- **Cross-run dedupe.** `_match_finding_to_thread` has a fuzzy-title fallback (`_normalize_title`, `_fuzzy_title_match`, `_FUZZY_THRESHOLD = 0.6`) "to absorb wording drift across review runs".
- **Issue-tracked filter.** `_find_matching_issue`, `_extract_keywords` and `_filter_tracked_findings` match a file name plus at least 2 overlapping keywords.
- **Dispute escalation.** `_handle_disagreements`, `_create_issue_for_disputed_finding` and `_thread_disputes_finding` handle a thread that carries "Could not prove this defect".
- **Diff truncation.** `_truncate_diff` (50 LOC) drops whatever falls past the cut instead of reviewing it.

**LOC.** The package is 2,591 prod / 5,358 test. The retire-able functions above, plus `review()`, measure **386 LOC**. On the test side, `test_review_issue_linking.py` (987) and about 58 tests in `test_review.py` target them.

**Spend.** Not in `cost_samples.jsonl`: CI runs on `CLAUDE_CODE_OAUTH_TOKEN`, so the reviewer is unmetered. Commit e79646ea3 ("re-trigger AI review after the reviewer's usage limit reset") shows that subscription limits do bite.

**Value evidence (last 150 merged PRs)**
- **Findings.** 97 inline AI findings across 25 PRs: 31 bug, 51 suggestion, 15 nit.
- **Dispositions.** 89 got a "fixed" reply (92%), 4 some other reply, 4 none. 0 got "Could not prove this defect".
- **CI runs.** Of the last 100, 55 succeeded and 37 failed. Exit 1 on any posted finding is by design, so most failures are findings, not crashes.
- **Escalation issues.** At least 200 `ai-review` issues, of which 184 date from May 2026 and only 1 per month since August.

So the reviewer is valued: its findings get acted on. The escalation path, though, is nearly dormant. And a 92% "fixed" rate with zero disputes is a precision red flag, not a quality signal. Downstream, the loop's `tend_evolution_prs` and the human-paced `/process-comments` both reflexively fix every thread. A false positive therefore becomes code churn plus a remediation task (`execute_step` cost $703 lifetime).

**Recall misses also show.** #4677 ("ground graduation door on bare TOML key") was followed by #4681 ("match bare TOML keys…") on the same code.

**Proposed workflow: `review_pr`.** It is the Claude Code `/code-review` shape, run in CI.

| Stage | Cost | What it does |
|---|---|---|
| **S0 Shard** | zero | Split the diff by file group instead of `_truncate_diff`. Mechanically attach the CLAUDE.md invariant lines whose backticked symbols or paths appear in the diff, plus the touched modules' `tests/structural_guards.py` owners. |
| **S1 Lenses** (fan-out, width ≤4, Read/Glob/Grep, schema `findings[{file, line, severity, title, claim, quote, citation}]`) | priced | **L1** correctness/logic. **L2** failure handling and fail-loud (`test_no_silenced_exceptions` doctrine), concurrency and persistence (`file_lock`/`atomic_write`/JSONL append). **L3** invariants and guard owners (the AST-enforced sole-owner list). **L4** test coverage that would let a defect slip. Each runs per shard for large diffs. |
| **S2 Mechanical verify** | zero | `file` is in the diff. `line` is in `_parse_diff_lines` (otherwise overflow). The `quote` is a substring of the new file. The cited symbol resolves at its path. Unverifiable findings are dropped. This is the same rule as the plan critic's `verify_citations`. |
| **S3 Adversarial refute** (fan-out per surviving finding, batched per file, medium effort) | priced | A fresh context gets only the finding plus the repo and must refute it with a quoted, mechanically checked line or concede. A verified refutation drops the finding. Prior "Could not prove" replies on a matching thread go in as refutation evidence, which retires `_handle_disagreements` and the issue escalation. |
| **S4 Merge/dedupe** | zero, plus an optional single call | Exact `**title**` thread match is kept. The fuzzy and keyword fallbacks are replaced by giving S3/S4 the open threads and open `ai-review` issues as input and having them emit `duplicate_of: <thread_id or issue#>`. That id is mechanically checked to exist on the same path. |
| **Halts** | — | A typed `BUDGET \| CALLS \| THROTTLE` halt posts the verified findings so far plus a "review incomplete" summary and exits non-zero. It never goes silently green. |

Budget: about 8–12 calls, width 4, wall time under the job timeout.

**Packaging.** `maestro_review` cannot import `maestro` (`tests/test_packaging_boundary.py`), so the plan's `maestro/planning/workflow.py` is not reusable directly. Vendor a minimal `maestro_review/workflow.py` (`fan_out` with a semaphore before session creation, two-pass gather, typed halts; about 120 LOC) over `maestro_review/sdk.query`. Pin it with a cross-package parity test, following the proposal 064 precedent for overflow sentinels.

**Kept as mechanical.**
- `github.py`;
- overflow fingerprints and sentinels (`_overflow_fingerprint`, `_OVERFLOW_SENTINEL_*`, parsed core-side by `maestro/evolution.py`);
- `markers.py`;
- the reply-coverage audit (`find_unreplied_comments`), which is zero-LLM and the job's enforcement step;
- `_parse_diff_lines`.

**Retires** the about 386 LOC above plus about 1.2–1.5k test LOC. **Adds** about 400 LOC (engine, lens and verify prompts, schema). The win is precision and recall on a required check, not LOC.

**Invariants touched:** the packaging boundary, plus the `TestCIWorkflowPermissions` and `TestReplyCoverageStepInReviewJob` pins.

**Risk: medium.**
- Latency and flake on a required check.
- An unmetered multi-call workload inside the subscription limit.
- The posted wording must not drift, or `_AI_FINDING_RE` and the remediation loop break.

---

## 2. `artifact_review` (ArtifactReviewer) plus publication proposals and `Publisher`: RETIRE

**LOC.** About 2.5k prod:
- `artifact_review.py` 904, `prompts/artifact_review.py` 103, `publication.py` 959;
- about 520 LOC of publication/artifact functions in `memory.py`, `dashboard/routes.py`, `notifications/telegram.py`, `cli.py`, `agent.py` and config.

Dedicated tests are about 5.3k (`test_artifact_review.py` 2,695, `test_artifact_review_prompt_bounds.py` 125, `test_publication.py` 2,276, `tests/browser/test_publications.py` 213).

**Spend.** $17.94 lifetime over 33 calls; $7.97 in the last 30 days.

**Value evidence: none.**
- `artifact_reviews.jsonl` has 59 verdicts: **54 skip, 5 reuse, 0 publish, 0 improve**. The latest skip reads "internal diagnostic reports … no standalone value for strangers".
- **`publication_proposals.jsonl` does not exist in prod.** No proposal was ever created, so the zero-SDK `Publisher.tick` (TOCTOU flip, `published_url` checkpoint, push retry) has never had work.
- The revenue lineage that motivated publishing was just retired (#4697/#4698).

A workflow would make a classifier more rigorous when its input (inward diagnostic bundles) has nothing worth classifying. Retire the phase:
- `review_artifacts` and `execute_approved_publications` in `loop/phases.py` and `loop/iteration.py`;
- the dashboard and Telegram publication approve/reject surfaces;
- the `[artifacts]` and `[publication]` TOML sections.

Keep `secret_scan.py`: it has independent consumers in `vcs.py` push, `crash.py`, `workspace_candidates.py` and the overlay-safety test.

**Invariants touched:**
- the "Feature surfaces → Artifact review / Publication approval" CLAUDE.md lines are deleted;
- `PUBLIC_FRAMING` and the `_LOOP_PHASES` fidelity test (`tests/test_public_surface_fidelity.py`) need the phase removed;
- `RETIRED_CONCEPTS` gains `publication`.

**Risk: low.** It is reversible from git if an external-publishing goal returns. That goal would deserve a fresh design: a critic lens "would a stranger use this?" plus a mechanical secret scan.

---

## 3. `rejection_classifier` (`EvolutionEngine.learn_from_rejection`): REPLACE-BY-WORKFLOW node (in `plan_lineage`)

**Today.** One low-effort call per rejection returns a single word from 6 categories. A token loop parses it against `VALID_REJECTION_CATEGORIES`, and a transient failure yields "other".

**LOC.** `learn_from_rejection` is 165 LOC and `loop/rejection_sessions.py` 96. Tests: `test_rejection_sessions.py` 159 and `test_sdk_session_rejection.py` 182. Consumers of the category are `reality_inventory.py`, the `audit_checks.py` `not_needed` rule, and the lexical `measure-rejection-classes` CLI.

**Spend.** $35.40 over 190 calls (**$0.19 per one-word label**); $21.01 in the last 30 days.

**Value evidence: lossy.** The distribution is duplicate 93, wrong_approach 53, not_needed 40, quality 3, other 1. But the overhaul plan measured that Thomas's reasons are multi-label (2–5 grounds, 90% citing a checkable fact), and 0 of the 59 "duplicates" reached the Jaccard guard. The single label feeds nothing that changes minting.

**Workflow shape.** One structured node in `plan_lineage` ingestion (Phase 3):
- schema `{grounds[A|B|C|D|E|F|G|N], cited_refs[{kind: pr|commit|symbol|path|plan_id, ref}], mechanism_key}`;
- `cited_refs` mechanically resolved, with unresolved refs dropped;
- output keyed into lineage memory that S0/L3 read pre-spend.

It **retires** the single-label classifier, the token parse, `RejectionCategory` as a free-text label, and the lexical `measure-rejection-classes`.

The priced `update_self_model` inside `learn_from_rejection` is already slated for deletion (plan Phase 1.6, T3, ≤$1.1/day).

**Keep mechanical:**
- `record_rejection`;
- the `record_event` `realization` idempotency guard (`triggered_by=rejection:<id>`);
- `mark_rejection_learned`.

**Risk: low.** Gate the switch on the plan's B6 live gold set (≥5/6).

---

## 4. `respond_to_messages` / messaging / Telegram

**Priced reply (`MaestroAgent._respond_to_messages`, 79 LOC): KEEP-AS-IS, but narrowed.**
- **Spend.** $132.16 over 421 calls lifetime; $57.02 in the last 30 days. It fell to $7.98 for Oct 1–15.
- **Evidence.** Of the 476 messages Maestro sent, **352 begin "Acknowledged"** in reply to machine pre-deploy notices; the last one was 2026-10-03, when the `is_pre_deploy_notice` filter took effect. That was about $100 of pure waste, now fixed.
- **Real human input.** 35 messages in two months: 22 `instruction` and 13 `plan_feedback`. Both are already routed mechanically: instructions go to `pending_user_requests`, and plan feedback is folded into `reviewer_feedback` and never enqueued.
- **Recommendation.**
  - Replace the LLM reply for `instruction` and `plan_feedback` with a deterministic receipt ("queued as …" / "folded into plan …").
  - Keep one priced reply only for genuine questions, such as "Why could you not apply feedback?" (10-06). Give that reply the plan's read-only `evidence_tools` surface so it answers from ledgers, not from `_iter_reflection` prose.
  - This is a single grounded call, not a fan-out: at about one question a week, a workflow does not pay.

**`messaging.py` (254), `notifications/telegram.py` (901), `plan_decision.py` (169), `telegram_tools.py` (228), `plan_review_message.py` (64): KEEP-MECHANICAL.**
- These own `chat_id` authorization, `reply_to` threading, and the content-hash-bound approve/reject buttons that feed `update_plan_status(expect_content_hash)`.
- The plan's B2 only adds critic findings into `_compose_review_message`.
- Tests: `test_telegram.py` 1,990, `test_telegram_approval.py` 1,145, `test_messaging.py` 315, `test_agent_messaging.py` 1,026.

**`email.py` (309) and `email_tools.py` (172), with 1,056 test LOC: RETIRE-candidate, not a workflow question.**
- 59 days of SDK transcripts mention `mcp__maestro_telegram__*` 330 times and **no email tool at all**.
- Confirm that the `MAESTRO_EMAIL_*` variables are unset in prod before deleting.

---

## 5. `distill_findings`: RETIRE (fold into structured output)

**Today.** A low-effort call after each `run()` turns step results into prose `key_findings`.
- **LOC.** 40, plus `FINDINGS_DISTILLATION_PROMPT`; test `test_distill_task_findings.py` 107.
- **Spend.** $14.38 over 1,205 calls; $6.40 in the last 30 days.
- **Evidence of harm.** `outcome_grounding._scrub_resolution_keywords` rewrites the resolution narration that this prose (and `result_summary`) carries, which is a regex classifier compensating for LLM text. The main consumer, `generate_task`'s prior-task context, has not run since 2026-08-18 (19 calls ever).

**Replacement.** No workflow. Build `key_findings` mechanically from step statuses, error tails and git facts, or have the run's final turn emit a schema field. Keep the scrubber while `result_summary` still carries model narration; that belongs to the remediation subsystem.

**Risk: low.**

---

## 6. `assess_criteria_outcome`: RETIRE

**Today.** One call asks the model to grade MET/UNMET per criterion, parsed by `_CRITERION_VERDICT_RE` and `_CRITERION_VERDICT_EVIDENCE_RE`, with a parse-completeness fallback. This is textbook regex-over-LLM-text.
- **LOC.** `loop/implementation._assess_criteria_outcome` 135, the agent delegate 11, the regexes and prompt. Tests: `test_task_outcome_criteria.py` 1,054 and `test_criteria_verdict_evidence.py` 65.
- **Spend.** $0.47 lifetime over **12 calls, all 2026-08-16 to 08-18**; 0 since.
- **Evidence.** 0 of 61 hot task rows carry acceptance criteria.
- **Already superseded.** `outcome_authority` authors every landing verdict (success iff landed), and plan criteria are judged by `self_review`.

If task-level criteria come back, judge them as a verify lens with structured output, never with a regex.

**Risk: very low.**

---

## 7. Issue triage (`issues.py`, 209 LOC / 559 tests) and `gap:*` intake: KEEP-MECHANICAL

- `IssueTracker` is a thin `CodeHost` wrapper.
- Trust lives in `evolution_fuel` (`operator_github_logins`, the `[gap_issue_owner]` guard): "Bug triage stays human".
- The plan's S1 Frame and S2 lenses already do the LLM-side triage of gap content.
- Making an LLM the judge of whether a label is trusted would breach the taint and trust boundary.

---

## Cross-boundary note (implementation subsystem's call)

`self_review` is the biggest single-call reviewer in the system: **$554.29 over 117 calls ($4.74 per call)**, plus 52 `self_review_terminal` gate activations. It runs on a `REPO_MUTATING` surface, so the plan keeps it out of workflows. A read-only review fan-out (the `review_pr` lenses, S2 verify and S3 refute above) could feed verified findings to the gated `auto_fix`, keeping mutation where it is. That is for the implementation report to decide.

---

## Candidate table

| Component | Class | Workflow shape / replacement | Prod LOC | Test LOC | Spend (life / 30d) | Value evidence | Invariants touched | Risk |
|---|---|---|---|---|---|---|---|---|
| `maestro_review` `review()` + lexical dedupe/escalation | **REPLACE-BY-WORKFLOW** | Shard → 4 lenses (correctness, failure/persistence, invariants/guards, tests) → mechanical citation verify → adversarial refute per finding → merge with `duplicate_of`; ~8–12 calls, width 4, typed halt goes red | 386 retired of 2,591; +~400 new | ~1.2–1.5k retired of 5,358 | unmetered (CI OAuth) | 97 findings / 150 PRs, 92% "fixed", 0 disputed; escalation dormant (1 issue/mo) | packaging boundary, CI permission pins, `_AI_FINDING_RE`/overflow parity | Med |
| `maestro_review` posting, overflow, markers, reply-coverage audit | KEEP-MECHANICAL | — | ~900 | ~1.4k | $0 | required-check enforcement | proposal 064 parity | — |
| `artifact_review` | **RETIRE** | none | 1,007 | 2,820 | $17.94 / $7.97 | 54 skip, 5 reuse, 0 publish | Feature-surfaces lines, `_LOOP_PHASES` fidelity | Low |
| Publication proposals + `Publisher` + approval surfaces | **RETIRE** | none | 959 + ~520 wiring | ~2.5k | $0 (zero-SDK) | 0 proposals ever | Publication invariant, middleware approval routes, `RETIRED_CONCEPTS` | Low |
| `rejection_classifier` | **REPLACE-BY-WORKFLOW** (node) | one multi-label structured node in `plan_lineage` with verified `cited_refs`, keyed to `mechanism_key` | ~120 of 165 + 96 | ~340 | $35.40 / $21.01 | single label is lossy; 0/59 duplicates met the Jaccard bar | rejection-learning idempotency kept | Low |
| `respond_to_messages` | KEEP-AS-IS (narrowed) | deterministic receipts; one grounded call with `evidence_tools` for real questions | 88 | 1,026 | $132.16 / $57.02 | 352 of 476 replies acked bot notices; 35 human messages | Bidirectional messaging | Low |
| Telegram notifier, `plan_decision`, `messaging`, `telegram_tools` | KEEP-MECHANICAL | — | ~1,550 | ~3.9k | $0 | content-hash approvals, `chat_id` auth | Plan content-hash binding | — |
| `email` / `email_tools` | RETIRE-candidate | none (check prod env) | 481 | 1,056 | $0 | 0 tool mentions in 59 days | Secrets matrix | Low |
| `distill_findings` | **RETIRE** | mechanical digest or schema field | ~40 + prompt | 107 | $14.38 / $6.40 | output regex-scrubbed; main consumer dead since 08-18 | — | Low |
| `assess_criteria_outcome` | **RETIRE** | none (verify lens if criteria return) | ~150 + prompt | ~1,120 | $0.47 / $0 | 12 calls ever, 0 since 08-18 | "Criteria-anchored outcome" line | Very low |
| `issues.py` / gap intake | KEEP-MECHANICAL | — | 209 | 559 | $0 | operator trust boundary | `[gap_issue_owner]` | — |
| `secret_scan` | KEEP-MECHANICAL | — | 265 | 481 | $0 | used by push, crash, overlay test | overlay safety | — |

The PR evidence pulled with `gh` is cached under `/tmp/claude-1002/-home-maestro-maestro-dev/5129edbd-40a6-45b1-8c8c-2fbb83eac527/scratchpad/` (`prs.txt` and `c_<pr>.json`).