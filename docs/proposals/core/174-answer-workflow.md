# 174: `answer` Workflow — Questions Get a Read-Only Answer, Not a Bash Session

| Field | Value |
|-------|-------|
| **Impact** | MEDIUM |
| **Status** | proposed |
| **Affects** | new `maestro/workflows/answer.py`, `maestro/agent.py`, `maestro/call_policy.py`, `maestro/config.py`, tests |
| **Depends on** | 159, 161, 169 |
| **Derived from** | umbrella [159](159-overhaul-valid-plans-on-workflow-core.md) (Layer 3); research `n_review-publication-comms_find.md` |

## Description

Thomas's questions go through full `run()` with Bash today. `answer` routes
deterministically at `agent._process_messages`: a question goes to the read-only
`answer_lens` / `answer_compose` nodes and gets a threaded reply; an act request
still reaches `run()`.

## Relevant Findings

- `maestro/agent.py` (`_process_messages`, `_respond_to_messages`) — the routing point.

## Implementation Plan

1. [ ] **`answer` behind a default-off flag (i5).**
   - *Files:* `maestro/workflows/answer.py` (new), `maestro/agent.py` (wiring), `maestro/call_policy.py`, `maestro/config.py`, `tests/test_answer_workflow.py` (new).
   - *Depends on:* 171.2 (lane-chain predecessor, i2 → i5), 161.2, 169.2.
   - *Acceptance:* (unit) a question gets no Bash and a `reply_to` reply; an act request is enqueued; (live) L-B2q.
   - *Deletes:* none.
   - *LOC:* ~250.
   - *Observation:* G-I minimum sample — at least 15 routed Thomas messages across at least 5 batches, at least 5 of them act requests, with at least 14 of 15 routed correctly; kill — any act request answered but not enqueued, or any question given Bash.

## Testing Strategy

Routing table tests over fixture messages; `WorkflowSeam` fake for the nodes.

## Risk Assessment

A misrouted act request would be answered instead of done; the kill criterion
and the deterministic router's fixture table mitigate it.
