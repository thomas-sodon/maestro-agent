# AI Code Review Process

End-to-end documentation for the automated code review pipeline.

## Overview

The review pipeline has two stages:

1. **AI Reviewer** — runs in CI on every pull request: posts inline comments for bugs, nits, and suggestions; on re-runs, resolves its threads whose defect is fixed, reopens resolved threads whose defect persists, and escalates previously disputed findings
2. **Comment Remediation** — for each unresolved finding, either fixes it, files an issue, or replies that the defect could not be proven. This stage no longer runs in CI: the human-paced surface is the `/process-comments` slash command (`.claude/commands/process-comments.md`), which addresses every unresolved comment on the PR in one run and adds the prior session's implementation plan as context; the unattended surface is Maestro's autonomous loop, which routes unresolved review threads of every severity (🐛 bug, 💡 suggestion, ✏️ nit), human inline threads, and overflow findings (all severities) into remediation tasks (`maestro/evolution_tend.py::tend_evolution_prs`).

Every inline comment terminates in one of three outcomes: fixed, linked
to an issue, or dismissed by mutual agreement between the reviewer and the
remediation workflow.

## Stage 1: AI Reviewer (Answerable)

The reviewer is [Answerable](https://github.com/thomas-sodon/answerable-ai-review),
an external tool that replaced the in-tree `maestro_review` package. Its flow
(diff fetch and truncation, the read-only Claude query, issue-tracked filtering,
disputed-finding escalation, thread deduplication, posting), its exit codes, and
its configuration are documented in that repository's `README.md` and
`docs/REFERENCE.md`; they are not restated here. In outline: it posts one review
of inline 🐛 bug / 💡 suggestion / ✏️ nit comments plus an *Additional findings*
block for findings it cannot anchor to a diff line, and exits `1` whenever it
posts something new (or reopens a resolved thread whose defect persists), so the
`review` check goes red. Before posting, fresh read-only sessions verify each
finding, drop ones that repeat feedback already on the PR, and check the
reviewer's open threads against the current code: a thread whose defect is gone
is resolved with a reply opening "Resolved automatically: this defect is no
longer present", and a resolved thread whose defect persists gets a reply
opening "This finding was previously resolved, but the defect persists" and is
unresolved. Since 0.3.0 the same check judges a dispute ("Could not prove this
defect", `disputed: <reason>`) against the code: if the reason holds, the thread
is resolved with a reply opening "Dispute accepted"; if the code contradicts it,
the thread gets a reply opening "Dispute not accepted" and the dispute stops
counting; otherwise it stands. This happens when a review runs, not when the
reply is posted.

### How Maestro runs it

Every review workflow installs the `answerable` CLI from a **full commit SHA**
(`uv pip install "answerable @ git+https://github.com/thomas-sodon/answerable-ai-review@<sha>"`)
after the shared `py-setup` composite, then run it directly. A SHA rather than a
tag because the job hands it `CLAUDE_CODE_OAUTH_TOKEN`; the CLI rather than
Answerable's composite action so the job keeps the repository's single
`setup-python` pin and Node 24 action floor
(`tests/test_workflow_action_runtime.py`). `pyproject.toml`'s `[dev]` extra pins
the same SHA, and `tests/test_answerable_pin.py` fails if any copy differs —
bump them together. Answerable's built-in defaults (diff and file caps, `gh`
timeout) are the values Maestro used to set in `maestro.toml`'s retired
`[review]` table, so no `answerable.toml` is needed.

Since 0.2.0, Answerable doesn't load the checkout's `CLAUDE.md`, Claude Code
settings, hooks or MCP servers into its sessions, because a pull request could use
them to steer its own review or run commands in the job that holds the token. The
reviewer can open `CLAUDE.md` as a file but isn't told to, so don't count on it to
enforce the invariants there.

### The wire contract the loop depends on

Maestro never imports Answerable at runtime. The autonomous loop reads the
reviewer's output through constants duplicated in `maestro/evolution_tend.py`:
the comment icons and bold-title shape, the terminal reply markers, the
`<!-- answerable:overflow -->` sentinel pair around the overflow block, the
legacy `**Additional findings**` header, the `of-<hash>` fingerprint scheme and
title stop-list, the `<!-- answerable:overflow-ack -->` acknowledgement
sentinel, and the openings of the reviewer's own "defect persists", "resolved
automatically", "dispute accepted" and "dispute not accepted" replies. The loop counts a terminal verdict only when
it comes after the reviewer's latest such reply
(`maestro/evolution_tend.py::_replies_since_reopen`), so a thread the reviewer
reopens is routed again, and it never resolves a thread someone unresolved after
the reviewer resolved it. After a rejected dispute it resolves the thread only
once the finding is fixed or tracked: the reviewer takes a resolve by the loop's
login for a person overruling it, and then never reopens the thread. It posts
each terminal marker on a line of its own, because the reviewer reads that line to
its end and the wording of a note there could make it discount the answer. `tests/test_tend_bug_comments.py` imports the pinned `answerable` dev
dependency and asserts each copy equals the producer's, so a reviewer bump that
changes the contract fails the suite instead of silently blinding the loop. Because the
suite depends on that package, `maestro/gate_environment.py`'s
`_PINNED_DEV_DEPENDENCIES` and `deploy/runtime_contract.toml` both declare it: a
container without it reads as `UNPROVISIONED` (repaired by the `[dev]` install)
rather than as a red charged to the diff.

PRs reviewed before the switch carry the retired reviewer's
`<!-- maestro:overflow -->` blocks. Both sides read those through the legacy
header fallback (that reviewer rendered the header ahead of its sentinel, with
the `of-<hash>` handles embedded), so they yield the same fingerprints. A
roll-up written under the retired `<!-- maestro:overflow-ack -->` sentinel is
ignored by Answerable's audit, so the loop ignores it too and re-acknowledges
those findings under the live sentinel.

### Reply-Coverage Gate (`--require-comment-replies`)

This flag turns the reply discipline into a non-zero exit code. It is
**check-only**: the run skips the diff review and posting entirely and audits
the PR's current comment state via Answerable's
`PRReviewer.find_unreplied_comments`. The audit makes **no Claude call and
posts nothing**.

A finding is "answered" by kind:

- **Inline** — an open thread, outdated ones included, is *unreplied* iff its root comment is an AI
  finding (the reviewer's icon + bold title) and no reply since the reviewer's
  own latest one states an answer. Since 0.3.0 that takes a line such as
  `fixed in <commit>`, `disputed: <reason>`, `tracked in #N` or one of the
  terminal markers, written by someone with write access (both
  `maestro-ai-agent` and `thomas-sodon` have it).
- **Overflow** — a thread-less finding listed in the review body is *unreplied*
  iff its `of-<hash>` fingerprint is absent from the `<!-- answerable:overflow-ack -->`
  acknowledgement roll-up, written by someone with write access, on a line
  carrying a terminal verdict.

The gate covers the **reviewer's own findings only** — human comments are out of
scope. It exits `1` if any such finding is still unanswered, `0` otherwise, and
**fails closed**: a `gh`/GraphQL outage exits `1` rather than being mistaken for
"all comments replied".

In CI the audit is the `replies` check of Answerable's two-part workflow: the
`replies` job of `code-review.yml` runs after each push's review (so threads the
review just resolved as fixed count as answered), and `code-review-replies.yml`
re-runs it on every reply or review, so answering a finding turns the gate green
without another push. It also survives as the `workflow_dispatch`-only
`reply-coverage.yml` for ad-hoc audits of an arbitrary PR (see
[docs/ci.md](ci.md)).

## Stage 2: Comment Remediation (`/process-comments` and the autonomous loop)

Stage 2 is no longer a CI job, and the standalone `maestro-process-comments`
CLI that once implemented it has been retired (proposal 063). The human-paced
surface is the `/process-comments` slash command, which runs the validate →
fix → reply flow below across **all** unresolved bug comments on the PR and
adds the prior session's implementation plan as fixing context. The unattended
counterpart is Maestro's autonomous loop: `tend_evolution_prs` detects the same
threads mechanically at zero SDK cost (`maestro/evolution_tend.py::_eligible_bug_comments`)
and routes them into a remediation task whose directive carries the same
discipline (`maestro/agent.py::_format_bug_comments_problem`).

### Flow

1. Fetch unresolved review threads on the PR
2. Skip **outdated** threads (the commented code has changed), unless the
   last reply is the reviewer's, saying the defect is still there
3. Skip non-AI comments — only those matching the reviewer's emoji-prefixed
   format are processed
4. Skip **terminally processed** findings (already received "Could not prove",
   "Fixed automatically", "Fixed locally", or "Tracked in #").
   The legacy phrase "Could not prove this bug" is still recognized so threads
   closed under the old wording stay closed. A verdict posted before the
   reviewer's latest own reply ("defect persists", "resolved automatically" or a
   dispute verdict) no longer counts: the thread needs a new answer.
5. **Validate**: Try to build a failing test that proves the defect exists.
   If a test cannot practically be written, fall back to static analysis.
   - If validation fails: reply `Could not prove this defect …`, leave the
     thread unresolved. The next reviewer run picks up the disagreement.
6. **Fix**: Apply a minimal fix, keeping the failing test as its regression
   test, then run the quality gates (ruff + mypy + pytest). Repair any
   pre-existing tests the fix broke rather than weakening the fix. A fix that
   cannot land files a deduplicated tracking issue and replies `Tracked in #N`.
7. **Ship and reply**: Merge upstream changes, push to the PR branch, and only
   then post the per-thread replies, using the canonical marker wording from
   the reviewer's `answerable/markers.py` (duplicated in
   `maestro/evolution_tend.py`). In the autonomous path the remediation task
   commits and run() pushes the PR branch directly; the tend phase is the
   fallback deliverer.

### What Happens When a Test Can't Be Written

This applies uniformly across severities.

- **Defect not proven at all**: Reply explaining why, leaving the thread
  **unresolved**. The next reviewer run checks the reason against the code and
  accepts or rejects it (see Stage 1). In the autonomous path the loop usually
  resolves the thread right after its first dispute, and the reviewer checks only
  open threads, so there it reopens the thread if it finds the bug again instead. If it can't tell and finds the bug again,
  it escalates the finding to an issue.
- **Defect proven by static analysis**: A fix is attempted normally — there is
  simply no validation test to carry into the fix, so one is written with the
  fix instead. If the fix passes quality gates, it ships and the thread
  receives a terminal "fixed" reply. If the fix cannot land, a tracking issue
  is created via the same failed-fix path as test-confirmed defects.

## CI Workflows

### `code-review.yml` and `code-review-replies.yml`

```
pull_request           → [review job: AI diff review] → [replies job: reply-coverage gate]
review / review comment → [replies job: reply-coverage gate]
```

- **review job**: `cancel-in-progress: true` — safe to cancel and re-run.
  Requires `pull-requests: write` to post reviews and reopen or resolve threads,
  and `issues: write` to escalate disputed findings to GitHub issues. Checks out
  the PR head.
- **replies job** (`code-review.yml`): `needs: review`, and runs unless the
  review was cancelled; runs `answerable --require-comment-replies` under a
  read-only token with no Claude credential.
- **replies job** (`code-review-replies.yml`): the same gate on
  `pull_request_review_comment` / `pull_request_review` events for
  `main`-targeted PRs, under the same job name so it updates the same check;
  per-event concurrency groups, never cancelled in progress.

### Comment processing is human-paced, not CI-triggered

The comment processor no longer runs in CI. The `process-comments` CI job and
the standalone `comment-processor.yml` workflow have been removed, and the
`maestro-process-comments` CLI (`CommentProcessor`) has since been retired
entirely (proposal 063). The human-paced path is the `/process-comments` slash
command (`.claude/commands/process-comments.md`): it runs the
validate → fix → reply flow locally on the PR branch across all unresolved bug
comments, with the prior session's implementation plan loaded as context so each
defect is fixed with the original design in view. Because a human invokes it on
demand, there is no
"Working on a fix..." claim to leave orphaned and no `cancel-in-progress`
concern — the reason the old CI job pinned `cancel-in-progress: false`.

## Labels

| Label | Applied by | Meaning |
|-------|-----------|---------|
| `ai-review` | Reviewer / Remediation | Finding originated from AI code review |
| `nit` | Reviewer / Remediation | Low-severity style/naming issue |
| `suggestion` | Reviewer / Remediation | Code improvement suggestion |
| `bug` | Reviewer / Remediation | Confirmed defect, tracked for manual fix |
| `needs-triage` | Remediation | Issue needs manual review |
