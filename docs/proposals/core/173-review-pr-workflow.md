# 173: `review_pr` Workflow — Sharded CI Review With Verified, Refuted Findings

| Field | Value |
|-------|-------|
| **Impact** | MEDIUM |
| **Status** | proposed |
| **Affects** | new `maestro_review/workflow.py`, new `maestro_review/_vendored_engine.py`, `maestro_review/`, `.github/workflows/code-review.yml`, `tests/test_packaging_boundary.py`, tests |
| **Depends on** | 159, 161 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Layer 3); research `w_review-rubric.md`, `n_review-publication-comms_verify.md` |

## Description

The single-call `maestro_review.review()` truncates large diffs (about 18% of PRs
exceed 80k). `review_pr` shards instead: P0 shards the diff, P1 runs 4 lenses,
P2 verifies citations with a vendored verifier, P3 runs one refuter per finding
and lists everything dropped, P4 de-duplicates. A typed halt posts the verified
findings and fails red; the job has an explicit `timeout-minutes`.

## Relevant Findings

- `maestro_review/` (`review`) — the single-call reviewer.
- `tests/test_packaging_boundary.py` — pins "no `maestro` import" in the sibling package, so the engine and verifier are vendored with a parity test.

## Implementation Plan

1. [ ] **`review_pr` with a vendored engine and verifier (i4).**
   - *Files:* `maestro_review/workflow.py` (new), `maestro_review/_vendored_engine.py` (new), `.github/workflows/code-review.yml`, `tests/test_maestro_review/test_review_workflow.py` (new), `tests/test_review_engine_vendor_parity.py` (new).
   - *Depends on:* 161.2.
   - *Acceptance:* (unit) the vendored engine equals the source engine under the parity test; a typed halt fails red with verified findings; (live) L-C1.
   - *Deletes:* none (old `review()` goes in 175.3).
   - *LOC:* ~400.
   - *Observation:* G-I minimum sample — at least 40 PRs reviewed in shadow beside the single-call `review()`, at least 8 of them over 80k of diff; promote if its verified findings that led to a fix are no fewer than the single-call reviewer's on the same PRs, retire if fewer than half; tripwire — a typed halt that does not fail red.

## Testing Strategy

Fixture diffs above and below the shard size; seeded false positives dropped by
P3; parity test between vendored and source engine.

## Risk Assessment

Vendored code can drift; the parity test fails on any divergence.
