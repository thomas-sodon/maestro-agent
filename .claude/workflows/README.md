# Pipeline workflows

One engine takes a change from plan to a merged PR; the proposal pipeline is the
same engine run lane by lane. Every stage is a fresh session, so context stays
small, and the plan, implement, review, polish and PR stages each run their
project skill.

| Workflow | What it does |
|---|---|
| `plan-to-merged-pr` | **Plan** (`/plan`, or `/plan-proposal` for a proposal lane; medium) → **Implement** (`/impl`; low) → **Review** (`/review-changes` framed by the plan and, for a lane, the proposal; high) with fixes (low), re-reviewed until no bug or concern finding remains (suggestions and nits go to the fixer but never block) — a defect left after `max_review_rounds` fixes stops the run before any push; a stacked branch is reviewed against its last base, not `main` → **Polish** (`/polish` until a clean round; low) → **PR** (commit, merge check against `origin/main` and any stacked bases, then `/create-pr`) → **Monitor** (CI, AI review, conflicts and comments via `/merge-main`, `/process-comments` and CI fixes, until the PR merges or settles). |
| `bug-fix-backlog` | Per lane of open bug issues (one issue, or several sharing a code site): **Triage** (`/bug-fix <n> --dry-run` in the lane worktree, one combined plan; medium) → **Verify** every verdict independently (a plan verdict gets a failing regression test written against today's code plus a read-only skeptic, and survives on a reproduction or an unrefuted skeptic; a close verdict needs two refuters with different lenses to both fail; high) → **Close** the confirmed-fixed issues after a state/linked-PR re-check (a refuted close is re-planned instead) → **Ship** the confirmed bugs through `plan-to-merged-pr` with the verified plan as `plan_text` and `Fixes #N` in the PR body. Anything neither reproduced nor surviving the skeptic is reported for a human, never closed. |
| `proposal-build-chain` | Runs a **wave**: `chains[]` of structured lanes, each lane through `plan-to-merged-pr` in **build-only** mode under the LANE contract. A $0 JS **pre-flight** refuses a hazardous wave before any agent runs (duplicate key/dir/branch, a `main` or `maestro/evolve/*` branch, a relative or in-repo dir, a base that is not an earlier lane / an `after` chain's lane / a `pushed_bases` entry, owned files overlapping across concurrent chains, two non-concurrent lanes owning one file without one stacking on the other — path-shaped `deletes` and an invariant lane's `CLAUDE.md` count as owned — lane text that adds a `gap:*` label or carries `[live-check`, an unknown or cyclic `after`). Lanes run serially inside a chain; chains run in parallel (`max_parallel`, default 4) in `after`-depth levels. A lane that does not push stops its chain; its later lanes and every dependent chain land in `not_started`. `dry_run` makes zero calls. Returns `{ lanes, ship_queue, not_started }`. |

Modes of `plan-to-merged-pr`:

| Mode | args | Use |
|---|---|---|
| full (default) | `{ concern }` | one concern from plan to a watched PR |
| build-only | `{ concern, ship: false, branch, dir, bases }` (+ `planner: 'plan-proposal', proposal_number, proposal` for a lane) | a stacked lane whose predecessors are not merged yet |
| ship-only | `{ ship_only: true, branch, dir, title \| existing_pr, predecessor_prs }` | open (or ready) the PR for a built lane once every PR below it has merged, then monitor |
| monitor-only | `{ pr, branch, dir }` | babysit an existing PR |

## Wave orchestration

A wave is one `proposal-build-chain` call. Each lane is structured — the
workflow writes the concern string from its fields, so no lane carries
hand-written scope:

- `steps`, `title`, `owned_files` (globs: `{a,b}`, `**`, `*`, `?`, trailing `/`),
  `shared_append` (default `docs/modules.md`, `docs/proposals/README.md`),
  `acceptance` (becomes `AC1..ACn`), `deletes`;
- `efforts` (merged over the shared ones), `loc_cap` (400; `null` waives),
  `invariant_lane` (false), `gate_rows`, `requires_evidence`.

Under the LANE contract every building and monitoring prompt says: owned files
only; shared files append-only, union on conflict; `CLAUDE.md` only in an
`invariant_lane`, otherwise report it as `doc_debt`; new tests in new test
modules; nothing added to `maestro/audit_checks.py`. The plan stage runs
`/plan-proposal "<n> --steps=… --owned=… --lane=<key> --no-reconcile"`,
which writes `~/.claude/plans/lane-<key>.md` and never the shared plan
pointer (these flags come from the t1 skill-hygiene lane; until it merges, run
lanes only after it). Review runs `/review-changes … --plan <path> --no-session`,
framed by the umbrella's *Lane rules*, *V1–V9* and *Invariant checklist* plus the
lane's steps, and returns a `criteria` row per `ACn`: an unmet or missing row
blocks like a defect, and `deferred_to_gate` rows come back as
`deferred_gate_rows`. A no-blocker round goes straight to polish with its nits;
lane polish runs at most 3 rounds on `--gates scoped`, and a clean scoped round
jumps to a final full-gate round (only a full round counts as clean).

The merge check only reports facts (`base_ref`, `changed_files`,
`added_files`, `numstat`, `new_flag_keys`); the JS judges them before a separate
push step: **ownership** (owned ∪ shared ∪ `CLAUDE.md` if invariant ∪ new
`tests/**/test_*.py`) → `blocked_at_ownership`; **LOC** (added+deleted under
`maestro/` over `loc_cap`, a pure deletion exempt — a deletion lane that
also adds wiring lines is not pure, so give it `loc_cap: null`) → `blocked_at_loc`; **flag
registry** (a new `*_enabled` key with no `flag="<key>"` in
`maestro/flag_lifecycle.py`) → `blocked_at_flag_registry`. Nothing is pushed on
any of them.

`ship_queue` lists every pushed lane in merge order as
`{ key, chain, branch, dir, title, after, gate_rows, owned_files, deletes, requires_evidence, plan_path, lane }`;
`gate_rows` is the lane's rows plus the review's deferred ones. Ship each with
`plan-to-merged-pr {ship_only: true, branch, dir, title, owned_files, deletes, requires_evidence, evidence, lane: row.lane, plan_path: row.plan_path}`
once the PRs below it merge (the row's `owned_files` / `deletes` render the PR
body's *Owned files* / *Deletes* sections). Lane `steps` are normalised to
`NNN.M[,NNN.M…]` at pre-flight (`160.2–6` → `160.2,…,160.6`; a bare `1-2` takes
the lane's `number`).
Monitor and ship-only runs pass `--plan` to `/process-comments` only when that plan file
exists and is non-empty (`test -s`); otherwise they run it without `--plan`, never stopping on
`plan_not_found`, and tell it that any plan file it loads from `~/.claude/plans` is unrelated
(work from the PR diff and the code only).
`rebuild_from: <lane>` (+ `rebuild_attempt`) salts that lane, the later lanes of
its chain and every chain after it. Resume caches only the longest unchanged
prefix of `agent()` calls, and the lanes of one level run concurrently, so their
calls interleave: every call recorded after the salted lane's first call also
runs live, including those of already-pushed concurrent lanes in the same or a
later level, which are then re-planned/re-built on their existing worktrees and
pushed again. A rebuild therefore re-runs *at least* the salted set, not only it;
to re-run a single lane cheaply, start a fresh run whose chains hold just that
lane and pass the lanes below it as `pushed_bases`.

**Overhaul runs must pass `commit_trailers`** (the session's attribution lines).

## Gate evidence (main session only)

Workflow agents never run live checks: they never set `MAESTRO_LIVE_LLM`, never
pass `-m live` / `-m tier_*`, never run `scripts/live-check.sh` or `tests/live`;
a real-model need becomes an SDKMock / fake-seam test. The main session gathers
graduation evidence and passes it to ship-only as `evidence`
(`{ sha, model, rates, budget, inconclusive }`). A lane with
`requires_evidence` and no `evidence` stops at `blocked_at_evidence` before any
agent runs; evidence the PR agent cannot confirm (sha not an ancestor of HEAD,
a missing field) also stops at `blocked_at_evidence` before any create/ready.
The PR body gains `Deletes:`, *Owned files* and *Graduation evidence* sections.

## Shared append-only docs

`shared_append` files (default `docs/modules.md`, `docs/proposals/README.md`)
may be touched by concurrent lanes: each lane only appends its own rows, and a
merge conflict there is resolved as the union of both sides. A file is excluded
from the pre-flight ownership overlap only when both lanes list it as
`shared_append`; one lane owning it while the other shares it still conflicts. They are allowed by the lane judge.

## Label and identity hygiene

The host `gh` login is the operator login gap fuel trusts, so no workflow agent
adds, removes or changes a `gap:*` label or posts a `[live-check` comment. A
lane whose text would do either is refused at pre-flight: any field carrying the
exact `[live-check` literal (negated or not), a command that adds or removes a
`gap:*` label (`gh issue/pr edit --add-label/--remove-label gap:…`,
`gh issue/pr create --label gap:…`, a `gap:` entry anywhere in a comma-separated
label list, `gh label create/edit/delete gap:…`, the REST labels endpoint), or
prose in either word order ("add the `gap:maestro` label", "add the label
`gap:maestro`", "label the issue `gap:maestro`", "post a live-check comment",
"post a comment with the live-check result") unless
a negation governs the verb itself ("never add a `gap:*` label" and "must not
post a live-check comment" pass; "don't forget to add the `gap:maestro` label"
does not). `bug-fix-backlog` skips `gap:*` / `maestro:gate` issues as
`gap_fuel` whatever the triage says.
`maestro/evolve/*` PRs belong to Tend: every mode refuses such a `branch` up
front, and a PR whose observed head is one
stops at `refused_evolve_branch`.

## Proposal orchestration (the part the main session does)

1. **Triage.** Read each proposal's *What is missing* and its steps' *Depends on*.
   Group steps that land together into one lane (one plan, one PR). Stack a lane
   after any lane that edits the same files; lanes with disjoint files can run as
   separate chains in parallel. Stop and report anything blocked by another
   proposal, an operator act or an unmet gate observation (a count, never a
   time window), unless the operator waives it
   (record the waiver in the PR and the proposal doc).
2. **Build.** Run `proposal-build-chain` with the wave's chains (first with
   `dry_run: true`); each lane's `bases` lists the earlier, still-unmerged lanes
   (by key or branch) it stacks on.
3. **Ship in merge order.** Mergify merges any ready PR into `main`, so a stacked
   lane's PR must not exist — not even as a draft someone readies — until every
   PR below it has merged. Watch for those merges from the main session (a
   read-only loop on `gh pr view <n> --json state`), then run
   `plan-to-merged-pr` in ship-only mode for the lane, passing those PRs as
   `predecessor_prs`; the PR stage refuses to open anything until each reads
   `MERGED`. Workflow agents cannot wait for hours, so all waiting stays in the
   main session.
4. **Report** each PR as it opens and merges, and every blocker.

## Gate slots

Every stage that may run ruff / mypy / the test suite (directly or through a
skill) runs it through `scripts/gate-slot.sh`, or a host wrapper passed as
`gate`. The wrapper derives how many concurrent gate runs the machine admits,
and which CPUs each owns, from the usable CPUs (affinity grouped by SMT
sibling, capped by a cgroup CPU quota) and the total memory bound, via
`maestro.gate_capacity.measure_gate_slots` — so the same workflows fit an
8 vCPU / 24 GB host (two 4-CPU slots), a 16-core host (four), a memory-starved
host (fewer slots, each pinned to its memory-clamped width) or a small container
(one). A pinned slot is locked CPU by CPU, so two runs never hold an overlapping
CPU; the run is pinned with `taskset` to exactly its slot's CPUs, and the gate
lease reads that affinity and scopes its own slot files by it, so concurrent
slots run in parallel and `-n auto` and the lease both size to the slot. Under a
CFS quota with no cpuset, a slot still claims its CPU ids from the same pool but
is not confined to them, so the CPUs claimed by every run on a host never
exceed the CPUs it has. Exit 75 means
every slot is busy (re-run the same command); exit 125 (with a `gate-slot:`
line on stderr) means the wrapper itself cannot run (no command given, no `flock`, an unwritable lock directory, slots
that could not be planned, or a CPU that cannot be pinned) — report it, never
bypass the wrapper. A host whose own tooling requires a different wrapper (for
example a PreToolUse guard that only admits its fleet semaphore) passes it as
`gate`; never mix two semaphores on one host, since they lock different files.
Every other exit code is the gated command's own. Every checkout and agent on a
host must share `GATE_LOCK_DIR` (default `$HOME/.maestro/gate-slot-locks`). The
default wrapper path is resolved in each checkout, so a checkout whose tree
predates `scripts/gate-slot.sh` must be given a `gate` that exists (exit 127 =
wrapper missing: report, never bypass). Long runs are backgrounded and monitored
through their logs — no hard timeouts.

**No `git stash`.** All worktrees of a repo share one stash list (`refs/stash`),
so an agent in a parallel worktree never runs `git stash` in any form (push,
pop, apply, drop): another lane's pop can take its entry, or it can pop another
lane's (two salvage lanes swapped fixes this way on 2026-10-12). To show a test
failing before the fix, save only the fix's own source paths to a file in the
agent's own scratch area (`git add -N` any new fix files first, then
`git diff --binary HEAD -- <fix paths> > <file>`), `git checkout HEAD -- <fix
paths>` and remove any new fix files, leaving the tests in place, run the test,
then `git apply <file>`; a WIP commit on the agent's own branch also works.

## Args

`bug-fix-backlog`:

```js
{
  lanes: [{ key: 'redrain', issues: [4602, 4577] }, { key: 'regex', issues: [4571] }],  // + optional branch, dir, stack_on: { branch }, evidence: { 4602: '/abs/evidence.json' }
  repo_root: '/home/maestro/maestro.dev',        // root and dirs inside it are refused
  root: '/abs/worktrees/dir', date: '20261012',  // root default <parent of repo_root>/ovh; lane defaults: dir <root>/fix-<issues>, branch bugfix/<key>-<issues>-<date>
  frozen_files: ['maestro/cli.py'],              // a plan touching one → needs_human 'frozen' (unless the lane has stack_on)
  ship: true, close: true,                       // ship false = build only; close false = report confirmed-fixed issues instead
  efforts: { triage: 'medium', verify: 'high', close: 'low', ... },  // plus the plan-to-merged-pr keys, passed through
  gate, commit_trailers, max_review_rounds, max_polish, max_monitor_rounds,
}
```

Lanes must not share a key, issue, `dir` or `branch`; the workflow refuses to start otherwise.

Each lane result carries the engine's `status` (or `nothing_to_ship` / `failed_at_triage` /
`branch_mismatch`) plus `closed`, `needs_human`, `skipped` and `bugs` (with the regression tests
written). A lane issue the triage returns no verdict for, or conflicting verdicts for, lands in `needs_human`;
one that an open PR already closes is `skipped` rather than shipped again. A close verdict is acted on
only when the lane worktree is exactly `origin/main` and the triage wrote a close comment; otherwise
it lands in `needs_human`, as does a plan verdict judged in a worktree behind `origin/main`. A `nothing_to_ship`
lane that had plan verdicts removes the reproducer's uncommitted tests and reports what is still
uncommitted as `dirty` (or `cleanup_failed` when that step fails).

An issue labelled `gap:*` or `maestro:gate` is skipped with reason `gap_fuel` and
never relabelled; a plan touching a `frozen_files` path lands in `needs_human` with
`why: 'frozen'`. No agent runs `git stash`.

`plan-to-merged-pr` also takes `plan_text` (with `branch`): an already-written plan, so the
planning skill is skipped. Under `lane`, setup writes the text to `~/.claude/plans/lane-<key>.md`
and returns it as `plan_path`, so the later lane skills get it as `--plan` (the text stays the
fallback if the file is missing). The path is kept only when the file's byte count matches the
text's UTF-8 length (a trailing newline allowed); otherwise the text alone travels.

`plan-to-merged-pr` (a plain string is taken as `concern`):

```js
{
  concern: 'what to change',                    // for planner 'plan-proposal': the steps in scope for this lane
  planner: 'plan',                              // or 'plan-proposal'
  proposal_number: 148,                         // planner 'plan-proposal': the skill's argument
  proposal: 'docs/proposals/…/148-….md',        // frames the review for a proposal lane
  context: 'scouting hints for the planner',
  dir: '/abs/path/to/checkout',                 // work only here; created from the last base if absent
  branch: 'feat/…',                             // use this branch instead of letting the planner create one
  bases: ['feat/149-step5-…'],                  // stacked-on branches, ordered so the last contains the others; needs `branch`,
                                                //   and, unless ship: false, `predecessor_prs` (a ready PR must not carry unmerged bases)
  ship: true,                                   // false = build only (push, no PR)
  ship_only: false, existing_pr: 4650,          // ship-only: open, or update + ready, the PR
  predecessor_prs: [4642, 4646],                // must read MERGED before any PR is opened or readied
  title: 'PR title', pr_note: 'extra PR-body text, e.g. an operator waiver',
  gate: './scripts/gate-slot.sh',
  commit_trailers: ['Co-Authored-By: …'],       // the workflow's own commits (create-pr keeps its own trailer)
  max_review_rounds: 5, max_polish: 6, max_monitor_rounds: 10,
  efforts: { plan: 'medium', impl: 'low', review: 'high', fix: 'low', polish: 'low', merge_check: 'low', monitor: 'low' },  // pr unset = session effort
  lane: { key, steps, owned_files, shared_append, acceptance, deletes, invariant_lane, loc_cap, gate_rows },  // LANE contract (set by proposal-build-chain)
  umbrella: 'docs/proposals/…/159-….md',        // frames a lane review
  plan_text: '# Plan: …',                       // an already-written plan (needs `branch`); a lane saves it to lane-<key>.md
  plan_path: '/home/maestro/.claude/plans/lane-<key>.md',   // monitor/ship-only: --plan for process-comments, only if the file exists
  salt: 'rebuild-a4-1',                         // prefixed to every prompt
  evidence: { sha, model, rates, budget, inconclusive }, requires_evidence: true,  // ship-only graduation
}
```

`proposal-build-chain` (the W-A wave):

```js
{
  chains: [
    { key: 'c0', lanes: [
      { key: 'a0', dir: '/home/maestro/ovh/a0', branch: 'feat/160-a0-…', number: 160, steps: '1-2', title: '…',
        proposal: 'docs/proposals/…/160-….md', owned_files: ['maestro/config.py', 'maestro.toml'],
        acceptance: ['…'], gate_rows: ['…'] },
      { key: 'a1', bases: ['a0'], /* … */ },
    ] },
    { key: 'c2', after: ['c0'], lanes: [
      { key: 'a2', bases: ['a1'], owned_files: ['maestro/cli.py', /* … */] /* … */ },
      { key: 'a4', bases: ['a2'], /* also owns maestro/cli.py: legal only stacked in a2's chain */ },
      { key: 'a3', bases: ['a4'] /* … */ },
    ] },
    { key: 'c5', after: ['c0'], lanes: [{ key: 'a5', bases: ['a1'], /* … */ }] },  // c6, c8 alike
  ],
  max_parallel: 4, dry_run: true,               // dry_run: zero calls; returns schedule, concerns, ship_queue
  repo_root: '/home/maestro/maestro.dev', pushed_bases: [],
  rebuild_from: 'a4', rebuild_attempt: 1,       // salts a4, a3 and chains after c2; see the resume limitation above
  umbrella: 'docs/proposals/…/159-….md',
  gate, commit_trailers, max_review_rounds, max_polish, efforts,  // passed through to every lane (lane efforts win)
}
```

`lanes: [...]` alone is accepted as a single chain.

Results carry a `status`: `pushed` (build-only); `failed_at_plan`,
`failed_at_impl`, `review_failed` (a review or fix stage did not report),
`blocked_at_review` (defects left at the cap, or — in lane mode — unmet or
missing acceptance criteria, listed in `unmet_criteria`), `blocked_at_predecessors`,
`failed_at_merge_check`, `blocked_at_merge_check` (gates not green),
`blocked_at_ownership`, `blocked_at_loc`, `blocked_at_flag_registry` (the lane
judge; nothing pushed), `failed_at_push`, `blocked_at_evidence`, `blocked_at_pr`,
`refused_evolve_branch`; or, after monitoring, the PR's last observed
state (`OPEN` / `MERGED` / `CLOSED`) or `monitor_failed`. They also carry
`deferred_gate_rows`, `doc_debt` and `lane_judgement`. A build chain lane that
throws reports `failed`; `bug-fix-backlog` adds `gap_fuel` (skipped) and
`frozen` (`needs_human`). To resume a stopped run, re-invoke with the same args and
`resumeFromRunId`; completed stages replay from cache.
