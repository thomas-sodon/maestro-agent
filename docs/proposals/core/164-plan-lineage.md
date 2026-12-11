# 164: Plan Lineage — Refuse a Re-Mint of a Closed Lineage Before It Costs Anything

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/planning/plan_lineage.py`, new `maestro/planning/plan_ledger_search.py`, `maestro/planning/plan_workflow.py`, tests |
| **Depends on** | 163 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (V3); research `r_rejection-taxonomy.md`, `critique.md` |

## Description

87 of 190 rejections were re-mints of a rejected lineage, and the content-word
Jaccard guard caught none of 59 labelled duplicates. Lineage keys a plan by
what it touches and what it closes, not by its wording: a closed lineage refuses
pre-spend; an open lineage requires an `answers_prior[]` entry per prior id; an
operator label counts as an invitation. Closed-lineage threshold (D4): 2
rejections, or 1 rejection plus 2 lineage obsoletes. The closure refusal was
deleted after it failed G-C; keys, priors and `answers_prior[]` remain (see
[Decisions](#decisions)).

## Relevant Findings

- `maestro/evolution_submission.py` (`is_plan_restatement`, `find_duplicate_pending_plan`) — Jaccard guards this replaces.
- `maestro/memory.py` (`get_live_plan_records`) — the live corpus the lineage search reads.

## Implementation Plan

1. [ ] **`plan_lineage`.** Lane c2. Lineage key set from edited paths and symbols, `issue:<n>`, `flag:<name>:<verb>` and `proposal:<id>`; pre-spend refusal of a closed lineage; draft check of `answers_prior[]`; behind default-off `plan_lineage_enabled`.
   - *Files:* `maestro/planning/plan_lineage.py` (new), `maestro/planning/plan_workflow.py` (wiring), `tests/test_plan_lineage.py` (new).
   - *Depends on:* 163.5 (lane-chain predecessor, c4 → c2), 163.3.
   - *Acceptance:* (unit) a fixture closed lineage is refused with `[invalid:V3:closed]` before any priced node; (replay) held-out C ≥70%, ≤2/35 merged flagged.
   - *Deletes:* none (Jaccard arms go in 175.4).
   - *LOC:* ~300.
2. [ ] **`search_plan_ledger` evidence tool.** Lane c2. Bounded, read-only search over plan history for the L3 lens and the critics.
   - *Files:* `maestro/planning/plan_ledger_search.py` (new), `tests/test_plan_ledger_search.py` (new).
   - *Depends on:* 164.1.
   - *Acceptance:* (unit) results are capped and fenced.
   - *Deletes:* none.
   - *LOC:* ~120.

## Testing Strategy

Fixture ledgers with clear and open lineages under `mem_fs`; replay
for E and C rates.

## Risk Assessment

With the closure refusal deleted, a re-mint of a rejected lineage is no longer
refused pre-spend; the priors block and `answers_prior[]` still put each prior
in front of the author, and a human still decides at review.

## Decisions

### G-C (2026-12-02): DELETE the closure refusal

The offline replay caught 1 of 14 held-out C rejections (0 of 14 on tune)
against the 70% bar, so the per-key closure check (D4) was deleted.

- Nothing on this corpus reaches 70%: every candidate within the ACCEPT budget catches at most 4/14, and 806/895 plans carry no lineage keys.
- The C denominator is mostly not re-mints: by hand, 3 of the 14 held-out C plans are true re-mints.
- Redefining C after seeing the results would loosen the bar.

A re-mint guard for issue-keyed gap fuel may return as a new lane, with a
pre-registered, hand-labelled re-mint denominator measured on burn-in traffic.
