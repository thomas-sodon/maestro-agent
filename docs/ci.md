# CI/CD and Code Review

## CI Runner Placement

CI now runs entirely on `metronome`, a dedicated CI host (`runs-on: metronome`) —
`quality-gates.yml` (its `quality`, `browser-tests` and `package-quality` jobs),
`code-review.yml` (its `review` and `replies` jobs) with its review-event half
`code-review-replies.yml`, `reply-coverage.yml` (`workflow_dispatch`-only, for
ad-hoc audits), and `deploy.yml`. None of them contends with the live Maestro
loop: the production host carries no GitHub Actions runner at all.

The host runs three self-hosted runner slots, and every job gets a **fresh,
ephemeral container** that is destroyed when the job ends:

- **One job per container.** Each slot registers a single-use (JIT) runner,
  starts it in a new container, takes exactly one job, then deletes the
  container and the runner registration. Nothing a job installs, checks out, or
  leaves in `/tmp` survives into the next one.
- **Independent.** Each container has its own filesystem, process namespace, and
  resource ceiling (CPU burst cap, a hard memory limit, a PID limit), so one
  job's OOM or runaway process cannot take a neighbour down.
  `PYTEST_XDIST_AUTO_NUM_WORKERS` is set per container so `pytest -n auto` sizes
  to the container's memory ceiling rather than the host's CPU count.
- **Fast start.** The image pre-seeds `actions/setup-python`'s tool cache with
  Python 3.14 (so `py-setup` resolves locally rather than downloading an
  interpreter) and bakes in Chromium's system libraries. `py-setup` also
  installs a pinned uv, and every dependency step uses `uv pip install`, which
  resolves and installs faster than pip. The uv cache and the Playwright browser
  cache are shared volumes, so installs come from local wheels and
  `playwright install chromium` is a no-op once warm. They are download caches
  only: every job still installs into its own clean interpreter.
- **Isolated from the host.** Containers run under rootless Docker as an
  unprivileged user, and the GitHub token that mints runner registrations never
  enters a container.

With three slots, a PR push's four jobs (the three quality gates plus `review`)
run three at a time, so one waits for a free slot. Host setup (image, launcher,
systemd units, hardening) lives outside this repo, with the host's
configuration.

`deploy.yml`'s `deploy` job no longer runs `scripts/safe-deploy.sh` on the host.
On the metronome pool it only *publishes the intent*: it creates a `production`
GitHub deployment record and does nothing else. The host-local systemd deploy
agent (`scripts/deploy-agent.sh`) polls that record and runs
`scripts/safe-deploy.sh` locally — owning the ≤30-minute graceful-stop window
(so no dropped connection can sever a deploy mid-flight), the deployment-status
lifecycle, and the Telegram alerting. See §Continuous Deployment in
[deployment.md](deployment.md) and
[deploy/systemd/README.md](../deploy/systemd/README.md#the-deploy-agent-executable-units).

`deploy/placement.toml` is the checked-in source of truth for placement: which
workload runs on which tier, and which `runs-on:` label routes a CI job there.
`tests/test_workload_placement.py` enforces it — the build reds, naming that
file, if any CI job is pointed back at a production-host runner. Read the
manifest for the current placement rather than a runner count restated here,
which has drifted before.

All three `quality-gates.yml` jobs (`quality`, `browser-tests`, `package-quality`)
now start in parallel — none declares a `needs` clause. The old `browser-tests`
and `package-quality` fan-in behind `quality` existed only to ration the single
self-hosted runner slot that used to be the bottleneck; with a runner slot per
job, where each job runs in its own ephemeral container (and neither
sibling package even depends on the `maestro` package `quality` checks), that
serialization bought nothing but a delay to full CI feedback. Dropping it is a
deliberate trade: the heavy jobs now also run when `quality` is red, spending
some extra runner time to gain parallel feedback and learn every failure in
one pass rather than sequentially. Deploy is unaffected — `deploy.yml` fires via
`workflow_run` only on an overall `conclusion == 'success'`, which still requires
all three jobs green, so a red `quality` job still blocks deploy exactly as before.

The `quality` job runs the core test suite across cores with
`pytest -n auto --dist loadfile` — `--dist loadfile` keeps a file's tests on one
worker so the module-scoped whole-tree fixtures are built once, roughly halving
wall clock. A failed parallel run is classified by `maestro gate-classify`, the
same owner the shell runner's lease path uses: a resource artifact — an
OOM-killed worker's crash report or lost coverage, which would trip the 100% gate
spuriously (PR #3385), or a timeout — earns one serial re-run whose result is
authoritative, while a red that already carries its answer (a test failure or
collection error) fails at once rather than spending the job timeout repeating
itself serially. That contract — the scheduler flag and the classified serial
fallback — is pinned by `tests/test_quality_gate_scheduler.py`, which owns it for
the shell runner (`scripts/quality-gates.sh`), the hand-run gate docs, and this
CI step alike, so the workflow and the shell runner cannot drift apart.

The classified fallback only runs once the parallel run exits, so a run that
hangs is cancelled at the job timeout with no verdict (issue #4725). To show
where such a run is stuck, the step tees each pytest run into one log and runs
`scripts/pytest-stall-watchdog.sh` beside it. After 5 minutes without output it
prints the process tree with each process's kernel wait channel (`wchan`) and
memory, then the Python stacks of the xdist controller and every worker. It
repeats every 5 minutes, at most 3 times. The stacks come from a `faulthandler`
on `SIGUSR1` that `tests/_stack_dump.py` registers in every pytest process when
`MAESTRO_PYTEST_STACK_DUMP_DIR` is set. Each process writes its stacks to its
own file, because pytest's output capture would swallow anything sent to stderr
from inside a stuck test. The watchdog only reports: it never kills pytest or
changes the verdict. Local runs leave the variable unset, so they register
nothing. `tests/test_pytest_stall_diagnostics.py` pins the helper, the script and
the step.

The dumps found the hang. Each one followed a worker crash
(`[gwN] node down: Not properly terminated`, then `replacing crashed worker`).
That crash is usually pytest-timeout's thread method calling `os._exit(1)` on a
test over its budget. Its `Timeout` banner goes to the worker's stdout, which
execnet points at `/dev/null`, so nothing else of it reaches the log. xdist 3.8's
`loadfile` scheduler then deadlocked: it put the dead worker's whole history back
on the queue, finished files included, and the run sat idle until the job
timeout. xdist 3.9.0 fixed that (it is the `[dev]` floor). `tests/conftest.py`
still sets xdist's worker-restart limit to 0 (only while xdist is loaded, so
`-p no:xdist` runs are unaffected), to fail fast: the first crash ends the
run. It exits with xdist's `worker 'gwN' crashed while running` report,
which the classifier reads as a resource artifact, so the serial re-run
answers. That re-run prints the `Timeout` banner when the cause was a slow
test. The same test module pins the flag and xdist 3.9's re-queue behaviour.

**Setup** — enable the host deploy agent (one-time on VPS):

The deploy runs from a host-local systemd agent, not an Actions runner. Install
and enable its service + timer per
[deploy/systemd/README.md](../deploy/systemd/README.md#the-deploy-agent-executable-units)
— copy `maestro-deploy-agent.{service,timer}` into `/etc/systemd/system/`,
`systemctl daemon-reload`, then `systemctl enable --now
maestro-deploy-agent.timer`. The agent needs only Docker (it drives the host's
own daemon) and a `GITHUB_TOKEN` to poll the `production` deployment records
`deploy.yml` publishes. No `pip install` or `playwright` step is needed on the
host — the quality gates and `browser-tests` run on the metronome CI pool.

## AI Code Review — Answerable

A separate GitHub Actions workflow (`.github/workflows/code-review.yml`) reviews every pull request to `main` with [Answerable](https://github.com/thomas-sodon/answerable-ai-review), an external reviewer that replaced the in-tree `maestro_review` package. Each job installs the `answerable` CLI from a full commit SHA after the shared `py-setup` composite (`uv pip install "answerable @ git+https://github.com/thomas-sodon/answerable-ai-review@<sha>"`) and runs it directly, rather than through Answerable's composite action, so the repository keeps its single `setup-python` pin and Node 24 action floor. The same SHA is pinned in `pyproject.toml`'s `[dev]` extra for the wire-contract tests; `tests/test_answerable_pin.py` keeps every copy equal. Answerable analyzes the diff with read-only tools via the Claude Agent SDK, has fresh sessions adversarially verify its findings, drop ones that repeat feedback already on the PR, and resolve its own threads whose defect is gone, then posts inline review comments, de-duplicating against open issues and existing review threads, reopening a resolved thread whose defect persists, and escalating disputed findings to issues; its behaviour is documented in its own repository, and what the loop depends on is summarised in [docs/review-process.md](review-process.md).

The `review` job **fails (exit 1) whenever the reviewer produces a comment** — any finding of any severity (🐛 bug, 💡 suggestion, or ✏️ nit) that is newly posted, or a bug flagged as persisting on a resolved thread — blocking the PR from merging until those comments are addressed. Resolving a fixed thread never fails it. Infrastructure failures (SDK crashes, API errors) also exit 1 so a broken review run surfaces in CI rather than silently passing. Authentication uses `CLAUDE_CODE_OAUTH_TOKEN` stored as a GitHub repository secret. The job requires `pull-requests: write` (to post reviews and reply on threads), `contents: write` (GitHub refuses the `resolveReviewThread` mutation to a `GITHUB_TOKEN` without it, so fixed threads would stay open), and `issues: write` (to escalate disputed findings to issues). It checks out the PR head, with `persist-credentials: false` so the write-capable token stays out of git config, so the files its read-only tools open match the diff.

## Reply-Coverage Gate — Answerable's Two-Part Workflow

The reviewer's deterministic reply-coverage audit is the `replies` check, run by
Answerable's two-part workflow:

1. **On each push** — `code-review.yml`'s `replies` job (`needs: review`) runs
   after the review, so threads the review just resolved as fixed count as
   answered. It runs whether the review passed, failed or was skipped (so a
   Dependabot PR still gets the gate), but not when a newer push cancelled the
   review. Its concurrency group ends in `-push`, so a reply never cancels it.
2. **On each reply or review** — `.github/workflows/code-review-replies.yml`
   re-runs only a `replies` job on `pull_request_review_comment` and
   `pull_request_review` events, so answering a finding turns the gate green
   without another push. It carries the same job name, so it updates the same
   check, and lives in its own file so those runs add no skipped `review` check.
   Review events take no branch filter, so the job guards on
   `github.event.pull_request.base.ref == 'main'`. A review with comments fires
   both events at once, so its concurrency group is keyed by event name and
   running jobs are never cancelled — a cancelled required check blocks the merge.

Both jobs run `answerable --require-comment-replies`, which switches the CLI to
its check-only mode: `PRReviewer.find_unreplied_comments` audits the PR's current
comment state and exits `1` if any of the reviewer's own findings — inline review
threads or thread-less overflow findings — still lack an answer. Any reply used
to do; since 0.3.0 it has to state one, by someone with write access, after the
reviewer's own latest reply (see [review-process.md](review-process.md)).
The audit makes **no Claude call and posts nothing**: each job gets only a
`pull-requests: read` / `contents: read` `GITHUB_TOKEN` and no Claude token.

For branch protection, require both `review` and `replies`. Maestro's own loop
reads both as advisory via `ADVISORY_CHECK_NAMES` in `maestro/vcs.py` — it
answers an unanswered finding by routing the thread, never as a CI failure. It
routes an outdated thread for a fix only if its last reply is the reviewer's,
saying the defect is still there, and for a reply only on a stood-down PR, so one nobody ever answered can keep `replies` red until the
reviewer or a person settles it.

The standalone `.github/workflows/reply-coverage.yml` survives as a
**`workflow_dispatch`-only** workflow for ad-hoc audits of an arbitrary PR (a
required `pr` input). It keeps its own least-privilege `pull-requests: read` /
`contents: read` permissions and no Claude token, and a `concurrency` group keyed
on the dispatched PR number supersedes an in-flight run when a newer dispatch
arrives. The dispatch-only shape and read-only posture are pinned against silent
drift by `TestReplyCoverageWorkflow`, and the two-part shape by
`TestTwoPartReviewWorkflow`, both in `tests/test_review_workflows.py`.

## Action Pins — Runtime Floor and Dependabot Feedback

CI's action pins are governed on two axes, each owned by a test module.

*Runtime currency* — that a pinned major runs on a supported Node runtime rather
than a removed one — is enforced across every workflow and composite by
`tests/test_workflow_action_runtime.py`, which owns a `MIN_NODE_RUNTIME` floor and
reds on any below-floor pin, so a stale major is a red build rather than a surprise
outage. The first-party `setup-python` pin the Python jobs share (and the
`python-version` it sets) lives in exactly one place — the
`.github/actions/py-setup` composite — swept by that same floor, and the
single-source property (exactly one `setup-python` pin, under `.github/actions/`,
and exactly one `python-version`) is pinned by the same module.

*Update feedback* — learning a new action major exists *before* its deprecation
deadline rather than when a runtime removal breaks CI — is closed by
`.github/dependabot.yml`: it sweeps the `github-actions` ecosystem weekly and
surfaces each new major as one grouped PR (every bump collapsed via a `groups`
entry matching `"*"`), so one CI run covers the batch and the new major's
`ACTION_NODE_RUNTIME` row lands in the same diff as the pin it describes. One
carve-out keeps the grouped bump PR mergeable on its own merits: `code-review.yml`'s
`review` job skips Dependabot-authored PRs
(`if: github.event.pull_request.user.login != 'dependabot[bot]'`). A workflow
triggered by a Dependabot PR gets a read-only `GITHUB_TOKEN` and no access to
repository secrets, so `CLAUDE_CODE_OAUTH_TOKEN` resolves empty and the reviewer
can neither call the model nor post a review — without the carve-out every grouped
bump PR would carry an unfixable red check against branch protection. The
exclusion is deliberately pinned to that exact bot login rather than a general
`[bot]`-suffix match (which would silently switch AI review off for other bot
authors), and both the sweep's shape and the carve-out expression are guarded by
`tests/test_dependabot_config.py` so a future reader does not "fix" the exclusion
back out and re-wedge the channel. `quality-gates.yml`, which consumes no secrets,
stays the signal that actually matters for an action bump. The `replies` gate
still runs on a Dependabot PR (its job runs when the review is skipped and needs
no secret), and passes, because the audit only ever looks for the reviewer's own
findings and the reviewer never ran.

The same file also sweeps Python dependencies: one weekly `pip` entry at the repo
root, grouped so each sweep is one PR and one CI run. Dependabot's pip fetcher
reads `pyproject.toml` and the root `constraints.txt` (the only root `*.txt`), so a
pin and its range move in one diff; `tests/test_dependency_constraints.py` keeps a
pin that leaves its pyproject range red, so a human reviews any such bump. The
review carve-out above applies to these PRs too. Dependabot *security* updates are
a repository setting only Thomas can enable — the `repo_setting` human-task
template in `maestro/human_tasks.py`. `tests/test_dependabot_config.py` pins the
pip entry's shape and the manifests it covers.

## Merge Queue — Serialize Landings, Test Against the Merge Tip Once

Under strict branch protection a PR can only land when its head is current with
`main` *and* carries a passing required-check run on that current head. So every
time `main` advances, every other open PR goes stale and must merge `main`
forward and re-run the full required suite to regain a landable head — with N
open PRs across M `main` advances, up to N×M required-check runs, almost all
superseded before their PR is ready. Now that CI is billed per runner-minute,
that re-run storm is a direct dollar cost rather than a free queue wait.

A GitHub **merge queue** removes branch-currency as a per-PR landing
precondition. An approved, green PR enters the queue; the queue builds a
temporary branch stacking `main` plus the queued PRs, runs the required suite
once against that merged tip, and merges on green. A behind PR is tested once, at
the front of the queue, against the state it will actually land into — not
re-tested on each `main` advance.

`quality-gates.yml` fires on the queue's **`merge_group`** event: that event is
listed among the workflow's `on:` triggers (alongside `push`, `pull_request`,
and `workflow_dispatch`), so the `quality`, `browser-tests`, and
`package-quality` jobs run on the queue's temporary branch exactly as they do on
a `push: [main]` run. The existing `concurrency` group already routes a
`merge_group` event to a per-`github.sha`, run-to-completion group (its
`cancel-in-progress` is `false` for any non-`pull_request` event), so each queue
entry runs to completion; that concurrency shape is owned by
`tests/test_quality_gates_concurrency.py`, and the `merge_group` trigger contract
by `tests/test_merge_queue_workflow.py`.

The trigger is **inert** until an operator enables the queue: `merge_group` never
fires until "Require merge queue" is turned on. Enabling it is a one-time
operator action on `main`'s branch protection, not a code change:

1. Enable **"Require merge queue"** on `main`.
2. Set the queue's **required status checks** to the `quality-gates.yml` jobs
   (`quality`, `browser-tests`, `package-quality`).
3. **Relax "require branches to be up to date before merging"** — the queue now
   tests each PR against the merged tip at the front of the queue, so per-PR
   branch currency is no longer the landing precondition it was.

The queue serializes the *human's* approved merges and runs CI once each; it
grants the loop no new landing path, because enqueuing still uses the merge
permission the loop is already action-gated against.

### Cutover & observation

Production has cut over to the queue-serialized model: the operator has enabled
"Require merge queue" on `main` and relaxed strict branch currency (the three
steps above), and `maestro.production.toml` sets `tend_main_merge_enabled =
false` in `[loop]`, so the tend phase no longer eagerly merges `origin/main`
into behind PRs and re-pushes on every `main` advance — the redundant
per-`main`-advance re-run storm collapses. Base `maestro.toml` keeps the flag
`true`, so every non-production environment is unchanged and the **kill-switch
is one line**: delete the `tend_main_merge_enabled = false` override (and, if
needed, re-tighten branch protection) to revert production to eager resync.
Config is read once at process start (`Config.from_env`), so the override — and
any reversion — takes effect only on the next loop restart, never mid-run.

Observe over a bounded window, measured since this PR's production merge, and
roll back if any tripwire trips:

- A newly landed PR's check history shows **one** `merge_group` required-check
  run and **no** per-`main`-advance re-run of the required suite.
- No new `maestro: merge main into <branch>` merge commits appear on open PR
  branches, and the tend result's `merged_updated` stays `0` for behind PRs.
- Blacksmith billed minutes fall relative to the pre-cutover rate.
- Median approve-to-land latency does not rise materially week-over-week.

Retiring the now-dead machinery proceeds incrementally now that this window has
closed cleanly: `auto-update.yml` has been removed. The eager-merge branch in
`_tend_single_pr` and the `tend_main_merge_enabled` flag itself remain as later
increments.

## AI Comment Processor — Local, Plan-Aware (`/process-comments`)

The comment processor no longer runs in CI — neither the `process-comments` job (removed from `code-review.yml`) nor the standalone `comment-processor.yml` workflow (deleted) exist. It is now invoked locally, addressing every unresolved bug comment on the PR in one run, via the `/process-comments` slash command (`.claude/commands/process-comments.md`). The command runs on the PR branch and loads the prior session's implementation plan (via the `~/.claude/last-plan-by-folder.json` pointer, the same one `/impl` reads) so each defect is fixed with the original change's intent and reuse map in view — context the CI agent never had. It stops before commit/push; the user ships with `/commit-push`.

The standalone `maestro-process-comments` CLI (`CommentProcessor`, in the since-retired in-tree reviewer package) that once backed this flow has been retired (proposal 063); the steps below describe the validate → fix → reply discipline the command follows when processing unresolved AI review threads:

1. **Fetch**: Retrieves unresolved review threads from the PR via GraphQL.
2. **Filter**: Identifies AI-posted comments by their emoji+bold-title format, skipping human comments.
3. **Validate**: For each AI comment, proves the defect — first by writing a failing test, then by static analysis reasoning when a test is impractical.
4. **Fix valid defects**: Applies a minimal fix, keeping the failing test from validation as the fix's regression test. Runs quality gates (ruff, mypy, pytest) after each fix. If gates pass, commits the fix and replies with an explanation.
5. **File issues for invalid findings**: Creates a GitHub issue (labels: `ai-review`, `needs-triage`) linking the comment details and validation reasoning, then replies with the issue link.
6. **Push once**: After all comments are processed, pushes committed fixes to the PR branch if final quality gates pass.

Running it requires `contents: write`, `pull-requests: write`, and `issues: write` permissions. Issue creation uses the GitHub REST API (`gh api repos/.../issues --method POST`) instead of `gh issue create` because the latter uses GraphQL internally, which fails with the automatic `GITHUB_TOKEN` in GitHub Actions (`Resource not accessible by integration`).

## Package Quality Gates

A `package-quality` job in `quality-gates.yml` runs lint, type checking, and tests for the sibling package `maestro_sdk/` in its own ephemeral runner container. It installs only that package (`uv pip install -e "maestro_sdk/[dev]"`, which does not pull in the main `maestro` package) and declares no `needs` clause, so it starts in parallel with the `quality` and `browser-tests` jobs rather than fanning in behind the fast gate (see §CI Runner Placement for the deliberate runner-time-for-wall-clock trade). The AI reviewer that used to share this job is now Answerable, gated in its own repository.

```bash
# maestro_sdk gates (working-directory: maestro_sdk)
ruff check src/ tests/
mypy src/
pytest tests/ -v
```
