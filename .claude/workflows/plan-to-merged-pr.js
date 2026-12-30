export const meta = {
  name: 'plan-to-merged-pr',
  whenToUse: 'Take one concern — or one proposal lane — from plan to an open, review-clean PR, then babysit it. Also: build-only (stacked lanes, no PR), ship-only (open/ready a built branch once its predecessors merged) and monitor-only modes. See .claude/workflows/README.md.',
  description: 'Plan → impl → review/fix until clean → polish-until-clean → PR → monitor comments/conflicts, for one concern or proposal lane',
  phases: [
    { title: 'Plan', detail: '/plan or /plan-proposal at medium effort' },
    { title: 'Implement', detail: '/impl at low effort' },
    { title: 'Review', detail: '/review-changes at high effort, fixes at low, re-reviewed until clean' },
    { title: 'Polish', detail: '/polish at low effort until a clean round' },
    { title: 'PR', detail: 'commit + merge check, then /create-pr (or push only, in build-only mode)' },
    { title: 'Monitor', detail: 'process comments, merge main, until settled' },
  ],
}

// args (a plain string is taken as `concern`):
//   concern: string            the plan / concern text; for planner 'plan-proposal', the steps in scope for this lane
//   planner?: 'plan' | 'plan-proposal'   skill that writes the plan (default 'plan')
//   proposal_number?: number   planner 'plan-proposal': the proposal the skill plans (its only argument)
//   proposal?: string          proposal doc path; frames the review alongside the plan
//   context?: string           scouting hints for the planner
//   plan_text?: string         an already-written plan (e.g. from bug-fix-backlog's triage); skips the planning skill, needs `branch`; a lane saves it to ~/.claude/plans/lane-<key>.md and reports that as plan_path
//   plan_path?: string         monitor/ship-only: the plan file process-comments reads (a lane defaults to ~/.claude/plans/lane-<key>.md); passed as --plan only once `test -s` confirms it exists and is non-empty
//   dir?: string               checkout / worktree to work in (created from the last base when `branch` is given and it is absent)
//   branch?: string            use this branch instead of letting the planner create one
//   bases?: string[]           branches this work is stacked on (merged before planning and at the merge check)
//   ship?: boolean             default true; false = build only: commit, merge check, push the branch, open no PR
//   ship_only?: boolean        skip planning/building: open (or ready `existing_pr`) a PR for `branch`, then monitor
//   existing_pr?: number       ship-only: update + ready this PR instead of creating one
//   predecessor_prs?: number[] PRs that must read MERGED before a PR is opened or readied (Mergify merges any ready PR)
//   title?: string, pr_note?: string     PR title / extra body text when opening; closing keywords in pr_note are the PR's only ones
//   gate?: string              gate semaphore wrapper (default ./scripts/gate-slot.sh; a host may require its own)
//   commit_trailers?: string[] lines the workflow's own commits end with (default: the create-pr skill's trailer)
//   max_review_rounds?: 5, max_polish?: 6, max_monitor_rounds?: 10 (max_rounds is accepted as an alias)
//   efforts?: { plan, impl, review, fix, polish, merge_check, pr, monitor }  (pr unset = the session's effort, as /create-pr always ran)
//   lane?: { key, steps, owned_files, shared_append?, acceptance?, deletes?, invariant_lane?, loc_cap?, gate_rows? }
//                              run under the LANE contract (proposal-build-chain builds this); see README "Wave orchestration"
//   umbrella?: string          the umbrella proposal doc whose Lane rules / V1–V9 / Invariant checklist frame a lane review
//   salt?: string              prefixed to every prompt, so a rebuild does not replay cached stages
//   evidence?: object          ship-only: graduation evidence { sha, model, rates, budget, inconclusive? }
//   requires_evidence?: boolean ship-only: refuse to open/ready the PR without `evidence`
//   owned_files?, deletes?        ship-only: a ship_queue row's fields, rendered as the PR body's Owned files / Deletes sections
// Monitor-only mode: { pr: number, branch: string, dir?: string } skips straight to the Monitor phase.
const A = typeof args === 'string' ? { concern: args } : (args || {})
const CONCERN = A.concern
const MONITOR_ONLY = !!A.pr
const SHIP_ONLY = !!A.ship_only
const CLOSES_IN_NOTE = /\b(fix(es|ed)?|close[sd]?|resolve[sd]?):?\s+#\d+\b/i.test(A.pr_note || '')
const BUILD_ONLY = A.ship === false
if (!CONCERN && !MONITOR_ONLY && !SHIP_ONLY) throw new Error('pass args.concern (the plan / concern text), args.ship_only + args.branch, or args.pr + args.branch to only monitor')
if ((MONITOR_ONLY || SHIP_ONLY) && !A.branch) throw new Error('monitor-only and ship-only modes need args.branch')
if (SHIP_ONLY && BUILD_ONLY) throw new Error('ship_only and ship: false are mutually exclusive')
if (MONITOR_ONLY && (SHIP_ONLY || BUILD_ONLY)) throw new Error('args.pr (monitor-only) cannot be combined with ship_only or ship: false')
if (SHIP_ONLY && !A.existing_pr && !A.title) throw new Error('ship-only mode needs args.title (or args.existing_pr)')
if (!MONITOR_ONLY && !SHIP_ONLY && A.planner === 'plan-proposal' && !A.proposal_number) throw new Error("planner 'plan-proposal' needs args.proposal_number")
const LANE = A.lane || null
if (LANE && (!LANE.key || !Array.isArray(LANE.owned_files) || !LANE.owned_files.length)) throw new Error('args.lane needs key and owned_files')
if (LANE && !MONITOR_ONLY && !SHIP_ONLY && !A.plan_text && !(A.planner === 'plan-proposal' && A.proposal_number))
  throw new Error("lane mode needs planner 'plan-proposal' with proposal_number, or plan_text")
// maestro/evolve/* PRs belong to the loop's Tend phase; a workflow must never babysit or ship one.
const EVOLVE = b => /^maestro\/evolve\//.test((b || '').trim())
if (EVOLVE(A.branch)) throw new Error(`refused_evolve_branch: ${A.branch} is a maestro/evolve/* branch (Tend owns it)`)
if (A.plan_text && !A.branch) throw new Error('args.plan_text needs args.branch (the branch the plan is built on)')
const CONTEXT = A.context || ''
const DIR = A.dir || ''
const PLANNER = A.planner || 'plan'
const BASES = (A.bases || []).filter(b => b && b !== 'main')
const PREDS = (A.predecessor_prs || []).map(Number)
// A stacked branch carries unmerged base commits; a ready PR to main would let Mergify merge them early.
if (BASES.length && !A.branch) throw new Error('args.bases needs args.branch (the stacked branch to build)')
if (BASES.length && !BUILD_ONLY && !PREDS.length) throw new Error('a stacked run that opens or readies a PR needs args.predecessor_prs (or ship: false to build only)')
const GATE = A.gate || './scripts/gate-slot.sh'
const TRAILERS = (A.commit_trailers || ['Co-Authored-By: Claude <noreply@anthropic.com>']).join('\n')
const MAX_REVIEW = A.max_review_rounds ?? 5
const EFF = { plan: 'medium', impl: 'low', review: 'high', fix: 'low', polish: 'low', merge_check: 'low', monitor: 'low', ...(A.efforts || {}) }
// Agent options; an unset effort inherits the session's.
const opts = (label, ph, effortKey, schema) => {
  const o = { label, phase: ph }
  if (EFF[effortKey]) o.effort = EFF[effortKey]
  if (schema) o.schema = schema
  return o
}
// Worktrees share one refs/stash: on 2026-10-12 two salvage lanes each popped the other's stash entry.
const NO_STASH = `Never run git stash (push, pop, apply or drop): every worktree of this repo shares one stash list, ` +
  `so another lane can pop your entry or you can pop theirs. For a before/after check, save the diff to a file in ` +
  `your scratch area (git add -N any new fix files first, then git diff --binary HEAD -- <fix paths> > <file>), ` +
  `git checkout HEAD -- <fix paths> and remove any new fix files, leaving the tests in place, run the test, ` +
  `then git apply <file>; or make a WIP commit on your own branch. `
const WHERE = (DIR
  ? `Work ONLY in the git checkout ${DIR} (cd there / use absolute paths); other workflows may be using other checkouts. `
  : '') + NO_STASH
// A denied action must stay denied: in PR #4651 a step blocked six rounds running re-did the edit via Bash/python.
const SALT = A.salt ? `[run salt: ${A.salt}] ` : ''
const GUARD = SALT + `If a permission check or classifier denies any action, do NOT retry it through another tool or route ` +
  `(Bash, python, sed, heredocs, a different file path). Record it as blocked — for a review comment, post the ` +
  `"Surfaced for human review — out of scope for automated remediation." reply once — and report it; a human decides. `
// scripts/with-env.sh needs a .env, which a git worktree lacks; gh's ambient auth works there.
const AUTH = `For gh/git network commands use scripts/with-env.sh when the checkout has a .env; if it reports .env not found, run gh/git directly (ambient auth works). ` +
  `gh is already authenticated, so a skill's missing .env / GITHUB_TOKEN stop (e.g. error=missing_github_token) does not apply — continue with plain gh/git. ` +
  `For GraphQL owner/name, read them from \`gh repo view --json owner,name\` — never guess the repository name. `
// Every stage that may run a quality gate — directly or through a skill such as /impl, /polish, /merge-main or /process-comments.
const GATES = `GATE RULES (these override any skill instruction to run gates in the foreground with a fixed timeout): run every ruff / mypy / pytest / scripts/quality-gates.sh invocation through the gate semaphore, \`${GATE} <command>\`, from the checkout root. ` +
  `It takes a CPU-disjoint slot sized to this machine's cores and memory and pins the run to it. For a raw test run pass "-n auto", never a literal worker count (leave a skill's {worker_args} placeholder to gate-lease). ` +
  `Exit 75 = every slot busy: re-run the same command. Exit 125 (with a "gate-slot:" line on stderr), or 127 / a missing wrapper script = the wrapper cannot run: report it, never bypass the wrapper. Any other exit code is the gated command's own result. ` +
  `Run long gates with run_in_background and output to a log, monitor the log, and do not end your turn until the run exits — no hard timeouts. ` +
  `Write any commit message or PR body that names those tools to a file and pass it with -F / --body-file. ` +
  `LIVE RULE: never set MAESTRO_LIVE_LLM, never pass -m live or -m tier_* to pytest, never run scripts/live-check.sh or anything under tests/live; ` +
  `a need for a real model becomes an SDKMock / fake-seam test instead. `
// The host gh login is the operator login gap fuel trusts, so no workflow agent may touch gap:* labels or post [live-check comments.
const HYGIENE = `Never add, remove or change a gap:* label on any issue or PR, and never post a comment containing a [live-check marker (both are the operator's alone). `
// Glob helper: {a,b} braces, ** / * / ?, and a trailing "/" meaning "everything under".
const expandBraces = g => {
  const m = /\{([^{}]*)\}/.exec(g)
  return m ? m[1].split(',').flatMap(x => expandBraces(g.slice(0, m.index) + x + g.slice(m.index + m[0].length))) : [g]
}
const globRe = g => new RegExp('^' + g.replace(/[.+^$()|[\]\\]/g, '\\$&').replace(/\*\*\/|\*\*|\*|\?/g, t => t === '**/' ? '(?:.*/)?' : t === '**' ? '.*' : t === '*' ? '[^/]*' : '[^/]') + '$')
const matchesAny = (path, globs) => (globs || []).some(g0 => expandBraces(g0).some(g => g.endsWith('/') ? path.startsWith(g) : globRe(g).test(path)))
const SHARED_APPEND = LANE ? (LANE.shared_append || ['docs/modules.md', 'docs/proposals/README.md']) : []
const LANE_RULES = LANE
  ? `LANE ${LANE.key} RULES: edit only the owned files (${LANE.owned_files.join(', ')}) and new test modules` +
    ((LANE.deletes || []).length ? `, and delete what the lane deletes (${LANE.deletes.join(', ')}); ` : '; ') +
    `the shared files (${SHARED_APPEND.join(', ') || 'none'}) are append-only — add your own rows, never rewrite others', and resolve a conflict in them as the union of both sides; ` +
    (LANE.invariant_lane ? `CLAUDE.md may change only for the invariant this lane changes; ` : `do not edit CLAUDE.md — report any CLAUDE.md change it needs as doc_debt; `) +
    `put new tests in new test modules (tests/test_<topic>.py), not in existing ones; add nothing to maestro/audit_checks.py; ` +
    `an edit needed outside the owned list is a blocker to report, not to make; never touch a gap:* label or post a [live-check comment. `
  : ''
const STACK = BASES.length
  ? `This work is stacked on ${BASES.join(', ')}, which may not be merged yet: git fetch and merge the latest origin/<base> of each (skip any already merged into main or deleted) — never rebase, never force-push. Work present on those bases counts as landed, not as a missing dependency. `
  : ''
const PREDS_CHECK = PREDS.length
  ? `First confirm each of ${PREDS.map(n => '#' + n).join(', ')} reads MERGED (gh pr view <n> --json state). If any does not, change nothing and report blocked=true naming it. `
  : ''
const WORK = GUARD + WHERE + GATES + HYGIENE + LANE_RULES
// Review scope: a stacked branch's HEAD carries its bases' commits, so review only this branch's own change.
// `bases` are ordered so the last one contains the others.
// A lane's plan file: every lane skill gets it as --plan so it never falls back to another lane's newest plan.
// Absolute: t1's skills test --plan as given, and a literal ~ need not expand.
const PLANS_DIR = (A.plans_dir || '/home/maestro/.claude/plans').replace(/\/+$/, '')
if (!PLANS_DIR.startsWith('/')) throw new Error(`plans_dir ${A.plans_dir} must be an absolute path`)
const LANE_PLAN = LANE ? `${PLANS_DIR}/lane-${LANE.key}.md` : ''
// UTF-8 byte length in plain ECMAScript: the workflow sandbox has no TextEncoder (a WHATWG/Node API).
const utf8Len = s => { let n = 0; for (const ch of String(s)) { const c = ch.codePointAt(0); n += c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4 } return n }
const planFlags = p => p ? ` --plan ${p} --no-session` : ''
const REVIEW_SCOPE = BASES.length ? `all:origin/${BASES[BASES.length - 1]}` : ''
const SCOPE_NOTE = REVIEW_SCOPE
  ? ` If origin/${BASES[BASES.length - 1]} no longer resolves after a git fetch (merged and deleted), replace its scope token with "all" (keep any --plan <path> --no-session that follows it). `
  : ''

const PLAN_SCHEMA = {
  type: 'object',
  properties: {
    branch: { type: 'string', description: 'feature branch created and checked out for this work' },
    plan: { type: 'string', description: 'full plan text: files, changes, tests, verification' },
    plan_path: { type: 'string', description: 'absolute path of the plan file the skill wrote, when it wrote one' },
    plan_bytes: { type: 'integer', description: 'byte count of the written plan file (wc -c), when one was written' },
  },
  required: ['branch', 'plan'],
}
const STEP_SCHEMA = {
  type: 'object',
  properties: {
    summary: { type: 'string' },
    files_changed: { type: 'array', items: { type: 'string' } },
    gates_green: { type: 'boolean', description: 'ruff+mypy+pytest for touched packages all pass' },
    doc_debt: { type: 'array', items: { type: 'string' }, description: 'CLAUDE.md / shared-doc changes this lane needs but may not make itself' },
  },
  required: ['summary', 'files_changed', 'gates_green'],
}
const REVIEW_SCHEMA = {
  type: 'object',
  properties: {
    findings: {
      type: 'array',
      items: {
        type: 'object',
        properties: {
          file: { type: 'string' },
          severity: { type: 'string', enum: ['bug', 'concern', 'suggestion', 'nit'] },
          description: { type: 'string' },
        },
        required: ['file', 'severity', 'description'],
      },
    },
    completed: { type: 'boolean', description: 'false if the review skill stopped without reviewing' },
    criteria: {
      type: 'array',
      description: 'one row per acceptance criterion id you were given',
      items: {
        type: 'object',
        properties: {
          id: { type: 'string' },
          status: { type: 'string', enum: ['met', 'unmet', 'deferred_to_gate', 'na'], description: 'deferred_to_gate = only the main-session gate run can show it' },
          evidence: { type: 'string' },
        },
        required: ['id', 'status', 'evidence'],
      },
    },
  },
  required: ['findings', 'completed'],
}
const POLISH_SCHEMA = {
  type: 'object',
  properties: {
    issues_found_and_fixed: { type: 'integer', description: 'count of bugs/issues fixed this round (0 = clean)' },
    summary: { type: 'string' },
    gates_green: { type: 'boolean' },
    doc_debt: { type: 'array', items: { type: 'string' }, description: 'CLAUDE.md / shared-doc changes this lane needs but may not make itself' },
  },
  required: ['issues_found_and_fixed', 'summary', 'gates_green'],
}
const OBSERVE_SCHEMA = {
  type: 'object',
  properties: {
    pr_state: { type: 'string', enum: ['OPEN', 'MERGED', 'CLOSED'] },
    head_branch: { type: 'string', description: 'the PR headRefName' },
    head_sha: { type: 'string' },
    has_conflicts: { type: 'boolean', description: 'true if the PR has merge conflicts with main (mergeable CONFLICTING / mergeStateStatus DIRTY)' },
    behind_main: { type: 'boolean', description: 'true if the PR is conflict-free but out of date with main (mergeStateStatus BEHIND)' },
    ai_review_done_on_head: { type: 'boolean', description: 'true once the "AI Code Review" check run for head_sha has completed (any conclusion) (this repo always runs it, so a missing check means not registered yet, not done)' },
    ci_state: { type: 'string', enum: ['green', 'red', 'pending', 'none'], description: 'Quality-gate CI on head_sha, ignoring the AI Code Review check (it fails just by posting findings)' },
    ci_red_caused_by_pr: { type: 'boolean', description: 'true only if ci_state is red and the failure is attributable to this PR\'s diff' },
    actionable_comments: { type: 'integer', description: 'unresolved review threads (incl. outdated) with NO terminal reply (Fixed locally / Could not prove this defect / Could not prove this bug / Declined with / Answered with / Fixed automatically / Tracked in #) posted after the reviewer\'s own latest reply ("This finding was previously resolved, but the defect persists", "Resolved automatically", "Dispute accepted", "Dispute not accepted") and NO out-of-scope reply (Surfaced for human review — out of scope for automated remediation.; those wait on a human), plus unacknowledged overflow findings and unanswered top-level human comments' },
    notes: { type: 'string' },
  },
  required: ['pr_state', 'head_sha', 'has_conflicts', 'behind_main', 'ai_review_done_on_head', 'ci_state', 'ci_red_caused_by_pr', 'actionable_comments', 'notes'],
}
const ACTION_SCHEMA = {
  type: 'object',
  properties: {
    pushed: { type: 'boolean', description: 'true if a commit was pushed to the PR branch this step' },
    handled: { type: 'integer', description: 'items handled (comments replied to / conflicts resolved / CI failures fixed)' },
    remaining: { type: 'integer', description: 'items still needing action after this step' },
    summary: { type: 'string' },
  },
  required: ['pushed', 'handled', 'remaining', 'summary'],
}

const FIX_SCHEMA = {
  type: 'object',
  properties: {
    summary: { type: 'string' },
    declined: {
      type: 'array',
      description: 'findings judged wrong and left unfixed, each with the reason',
      items: { type: 'object', properties: { finding: { type: 'string' }, reason: { type: 'string' } }, required: ['finding', 'reason'] },
    },
    gates_green: { type: 'boolean' },
    doc_debt: { type: 'array', items: { type: 'string' }, description: 'CLAUDE.md / shared-doc changes this lane needs but may not make itself' },
  },
  required: ['summary', 'declined', 'gates_green'],
}
const MERGE_CHECK_SCHEMA = {
  type: 'object',
  properties: {
    blocked: { type: 'boolean', description: 'true if a predecessor is not merged (nothing was changed)' },
    blocked_reason: { type: 'string' },
    merge_check: { type: 'string', description: 'what was committed, what the merge brought in, conflicts resolved, merge-tree result vs origin/main' },
    gates_green: { type: 'boolean' },
    head_sha: { type: 'string', description: 'git rev-parse HEAD after the merge check' },
    base_ref: { type: 'string', description: 'the fact base: origin/main, or the merge-tree of origin/main and the last stacked base' },
    changed_files: { type: 'array', items: { type: 'string' }, description: 'git diff --name-only <base_ref> HEAD' },
    added_files: { type: 'array', items: { type: 'string' }, description: 'git diff --name-only --diff-filter=A <base_ref> HEAD' },
    numstat: {
      type: 'array',
      items: { type: 'object', properties: { path: { type: 'string' }, added: { type: 'integer' }, deleted: { type: 'integer' } }, required: ['path', 'added', 'deleted'] },
    },
    new_flag_keys: {
      type: 'array',
      description: '*_enabled keys this branch adds in maestro.toml or maestro/config.py',
      items: { type: 'object', properties: { key: { type: 'string' }, registry_hits: { type: 'integer' } }, required: ['key', 'registry_hits'] },
    },
  },
  required: ['blocked', 'merge_check', 'gates_green'],
}
const PUSH_SCHEMA = {
  type: 'object',
  properties: {
    pushed: { type: 'boolean', description: 'true only if the branch was pushed in this step' },
    pushed_sha: { type: 'string' },
  },
  required: ['pushed'],
}
const SHIP_PR_SCHEMA = {
  type: 'object',
  properties: {
    pr_number: { type: 'integer' },
    url: { type: 'string' },
    head_branch: { type: 'string', description: 'the PR headRefName' },
    blocked: { type: 'boolean', description: 'true if a predecessor is not merged or the PR could not be opened/readied' },
    blocked_reason: { type: 'string' },
    evidence_missing: { type: 'array', items: { type: 'string' }, description: 'graduation evidence items that could not be confirmed (non-empty = nothing was created or readied)' },
  },
  required: ['blocked'],
}
// Defects block the PR; suggestions and nits go to the fixer but never hold it.
const blocking = list => list.filter(f => f.severity === 'bug' || f.severity === 'concern')

let plan = null, impl = null, pr = null, findings = [], clean = false, reviewClean = SHIP_ONLY ? null : false
let BRANCH = A.branch || null
const docDebt = [], deferredGateRows = []
let laneJudgement = null
const debt = r => { if (r && Array.isArray(r.doc_debt)) for (const d of r.doc_debt) if (d && !docDebt.includes(d)) docDebt.push(d) }
const done = (status, extra) => ({
  branch: BRANCH, plan: plan && plan.plan, plan_path: (plan && plan.plan_path) || null, impl, review_clean: reviewClean, polish_clean: clean, status,
  deferred_gate_rows: deferredGateRows, doc_debt: docDebt, lane_judgement: laneJudgement, ...extra,
})
// Lane judge: the JS, not an agent, decides ownership, size and flag registration from the merge check's facts.
const judgeLane = f => {
  // A path-shaped `deletes` entry is in scope too: deleting it is the lane's job (the build-chain pre-flight counts it as owned).
  const deletePaths = (LANE.deletes || []).filter(d => /^[\w.*{},-]+(?:\/[\w.*{},-]+)+\/?$|^[\w-]+\.(?:py|md|js|toml|json|sh|ya?ml|txt|cfg|ini)$/.test(d))
  const allowed = [...LANE.owned_files, ...deletePaths, ...SHARED_APPEND, ...(LANE.invariant_lane ? ['CLAUDE.md'] : [])]
  const added = f.added_files || []
  const newTest = p => added.includes(p) && /^tests\/(.+\/)?test_[^/]+\.py$/.test(p)
  const outside = (f.changed_files || []).filter(p => (!LANE.invariant_lane && p === 'CLAUDE.md') || (!matchesAny(p, allowed) && !newTest(p)))
  if (outside.length) return { status: 'blocked_at_ownership', files: outside }
  const rows = (f.numstat || []).filter(r => r.path.startsWith('maestro/'))
  const n = x => Number(x) || 0
  const loc = rows.reduce((t, r) => t + n(r.added) + n(r.deleted), 0)
  const pureDeletion = rows.length > 0 && rows.every(r => n(r.added) === 0)
  const cap = LANE.loc_cap === undefined ? 400 : LANE.loc_cap
  if (cap !== null && !pureDeletion && loc > cap) return { status: 'blocked_at_loc', loc, loc_cap: cap }
  const unregistered = (f.new_flag_keys || []).filter(k => !(n(k.registry_hits) > 0)).map(k => k.key)
  if (unregistered.length) return { status: 'blocked_at_flag_registry', flags: unregistered }
  return { status: 'ok', loc, loc_cap: cap }
}
if (MONITOR_ONLY) {
  pr = { pr_number: A.pr, url: `PR #${A.pr}` }
  log(`Monitor-only mode for PR #${A.pr} (${BRANCH})`)
} else {
  if (!SHIP_ONLY) {
    // ---- Plan (the worktree is set up before the skill runs)
    phase('Plan')
    // A given branch (a stacked lane) is set up before the skill runs, and the skill must not switch off it.
    // Otherwise, as #4651 established, the planner runs first and the branch is cut afterwards.
    const tokenRule = `Rewrite any --prefixed token inside the concern text (e.g. "--json" -> "the json flag") so the skill never reads it as one of its own flags. `
    const setup = BRANCH
      ? `First use branch ${BRANCH}${DIR ? ` in ${DIR}` : ''}: if that checkout does not exist, git fetch and create it as a worktree on that branch from origin/${BASES[BASES.length - 1] || 'main'}; if it exists, keep and build on any work already there. ` + STACK
      : ''
    // Lane mode: t1's flags make /plan-proposal write a lane plan file and leave the shared pointer alone.
    // t1's lane flags only (lane mode never switches, and any other -- token is invalid_argument); braces are expanded
    // before the CSV join so a brace's comma is not read as a separator, and whitespace is stripped from steps.
    const laneSkillFlags = () => `--steps=${String(LANE.steps || '').replace(/\s+/g, '')} --owned=${LANE.owned_files.flatMap(expandBraces).join(',')} --lane=${LANE.key} --plan=${LANE_PLAN} --no-reconcile`
    const invariantNote = LANE && LANE.invariant_lane
      ? 'This lane is invariant_lane: true — make its CLAUDE.md invariant edits in this plan; do not defer them to doc_debt. '
      : 'This lane is not an invariant lane: report any CLAUDE.md change it needs as doc_debt. '
    const skillCall = LANE && PLANNER === 'plan-proposal'
      ? `${BRANCH ? 'Then i' : 'I'}nvoke the Skill tool with skill "plan-proposal" and args: "${A.proposal_number} ${laneSkillFlags()}". Plan exactly this scope as one increment: ${CONCERN}\n` + invariantNote +
        `The skill writes the plan to ${LANE_PLAN}; never write ~/.claude/last-plan-by-folder.json. Return that file's absolute path as plan_path. `
      : PLANNER === 'plan-proposal'
      ? `${BRANCH ? 'Then i' : 'I'}nvoke the Skill tool with skill "plan-proposal" and args: "${A.proposal_number}". Plan exactly this scope as one increment, whatever the skill would pick by default: ${CONCERN}\n` +
        (BRANCH ? `Stay on branch ${BRANCH}: skip the skill's switch-to-main step. ` : '')
      : BRANCH
        ? `Then invoke the Skill tool with skill "plan" with args "--no-switch " followed by the concern below (keep that leading --no-switch flag; it stops the skill switching off this branch). ${tokenRule}\n${JSON.stringify(CONCERN)}\n`
        : `Invoke the Skill tool with skill "plan" with the concern below as args. ${tokenRule}\n${JSON.stringify(CONCERN)}\n`
    const branchAfter = BRANCH
      ? ''
      : `The planning skill creates no branch; AFTER it finishes, as a separate step, create and check out a feature branch off an up-to-date main (descriptive name, dated). Verify it with git rev-parse --abbrev-ref HEAD (never main). `
    plan = A.plan_text
      ? await agent(
        WORK + setup + `The plan is already written; do NOT invoke a planning skill. Run git rev-parse --abbrev-ref HEAD in that checkout and return its output verbatim as branch (do not switch branches to make it match), leave any uncommitted work there in place, and return plan "given". ` +
          (LANE
            ? `Then write this exact plan text to ${LANE_PLAN}, overwriting any existing file, atomically: mkdir -p ${PLANS_DIR}, first run rm -f ${LANE_PLAN} (a rebuild reuses this lane key, so an earlier attempt's file must not survive a failed write), write it to ${LANE_PLAN}.tmp, then mv ${LANE_PLAN}.tmp ${LANE_PLAN}. Never write ~/.claude/last-plan-by-folder.json. Confirm it with test -s ${LANE_PLAN}, then compare wc -c < ${LANE_PLAN} with ${utf8Len(A.plan_text)} (the text's UTF-8 byte count; one extra trailing newline is fine): on any other count run rm -f ${LANE_PLAN} so no later run reads a bad copy, and return no plan_path. Only on a match return its absolute path as plan_path and the output of wc -c < ${LANE_PLAN} as plan_bytes.\nPlan text (JSON string):\n${JSON.stringify(A.plan_text)}\n`
            : ''),
        opts('setup', 'Plan', 'merge_check', PLAN_SCHEMA),
      ).then(r => {
        if (!r) return null
        // A checkout on another branch must stop the run, never be built on as if it were BRANCH.
        if ((r.branch || '').trim() !== BRANCH) { log(`Setup found ${DIR || 'the checkout'} on ${r.branch || '(unknown)'}, not ${BRANCH}`); return null }
        // Only a confirmed write of the lane file becomes the plan path; otherwise the text alone travels.
        // The byte count must match the text (a trailing newline allowed), so a truncated or mis-unescaped copy never overrides it.
        const want = utf8Len(A.plan_text)
        const got = Number(r.plan_bytes)
        const bytesOk = Number.isInteger(got) && (got === want || got === want + 1)
        return { branch: BRANCH, plan: A.plan_text, plan_path: LANE && bytesOk && (r.plan_path || '').trim() === LANE_PLAN ? LANE_PLAN : undefined }
      })
      : await agent(
      WORK + setup + skillCall +
      (CONTEXT ? `Scout context already found: ${CONTEXT}\n` : '') +
      `Do NOT stop for interactive approval or plan mode — produce the plan directly. ` + branchAfter +
      `The plan must list each acceptance criterion with its current status, the ordered per-file edits, the tests, and the gate commands. Return the branch and the full plan.`,
      opts('plan', 'Plan', 'plan', PLAN_SCHEMA),
    )
    if (!plan) return done('failed_at_plan')
    BRANCH = plan.branch
    // A lane planner that omits plan_path still wrote the lane file; never let a skill fall back to another lane's plan.
    // A defaulted path is only assumed to exist, so the returned plan text travels with it.
    const PATH_DEFAULTED = !!(LANE && PLANNER === 'plan-proposal' && !A.plan_text && !plan.plan_path)
    if (PATH_DEFAULTED) plan.plan_path = LANE_PLAN
    // A plan_text lane's file is a copy of the text, so the text stays the fallback if the file goes missing.
    const TEXT_FALLBACK = PATH_DEFAULTED || !!(LANE && A.plan_text && plan.plan_path)
    log(`Plan ready on branch ${BRANCH}`)
    const AUTHORITATIVE = LANE && plan.plan_path
      ? `The plan file ${plan.plan_path} is authoritative for this branch: read it in full; ignore any other plan file under ~/.claude/plans. ` +
        (TEXT_FALLBACK && plan.plan ? `If that file is missing, use this plan text instead:\n\n${plan.plan}\n\n` : '')
      : `The plan below is authoritative for this branch; ignore any other plan file under ~/.claude/plans.\n\n${plan.plan}\n\n`

    // ---- Implement
    phase('Implement')
    impl = await agent(
      WORK + `You are on branch ${BRANCH}. Invoke the Skill tool with skill "impl"${LANE && plan.plan_path ? ` with args "${planFlags(plan.plan_path).trim()}"` : ''}, and implement this plan (do not wait for approval). ${AUTHORITATIVE}` +
      `Include/adjust tests. Run the CLAUDE.md quality gates for every package touched. Do not commit.`,
      opts('impl', 'Implement', 'impl', STEP_SCHEMA),
    )
    if (!impl) return done('failed_at_impl')
    debt(impl)
    log(`Implemented: ${impl.files_changed.join(', ')} (gates ${impl.gates_green ? 'green' : 'RED'})`)

    // ---- Review until no blocker remains: every fix is re-reviewed; a blocker left at the cap stops the run.
    phase('Review')
    const ACS = LANE ? (LANE.acceptance || []).map((t, i) => ({ id: `AC${i + 1}`, text: t })) : []
    const frame = `The intent of the change: ${CONCERN}.` +
      (A.proposal ? ` Judge it against the proposal ${A.proposal} (its steps' text and acceptance criteria) and the plan. ` : ' Judge it against the plan. ') +
      (LANE && A.umbrella ? `Also frame it by ${A.umbrella}'s "Lane rules", "V1–V9" and "Invariant checklist" sections${LANE.steps ? `, and the proposal sections for steps ${LANE.steps}` : ''}. ` : '') +
      (ACS.length ? `Return one criteria row per id, each met / unmet / deferred_to_gate (only a main-session gate run can show it) / na, with evidence: ${JSON.stringify(ACS)}. ` : '') +
      AUTHORITATIVE
    const reviewArgs = LANE && plan.plan_path
      ? `${REVIEW_SCOPE}${planFlags(plan.plan_path)}`.trim()
      : REVIEW_SCOPE
    // Only the last round and the cumulative declined list are carried, so later rounds stay small.
    let prev = null, nits = []
    const declined = []
    let fixes = 0, reviewed = false, unmet = []
    for (let round = 1; ; round++) {
      const review = await agent(
        WORK + `On branch ${BRANCH} (changes may be uncommitted), invoke the Skill tool with skill "review-changes"${reviewArgs ? ` with args "${reviewArgs}"` : ''}.${SCOPE_NOTE} ${frame}` +
        `Report every finding (bug/concern/suggestion/nit), verified against the code. Do not edit files and do not change git state. ` +
        `Set completed=false if the skill stopped without reviewing (an empty findings list must mean a real, clean review).` +
        (prev ? `\nThe previous round and what the fixer did (confirm each is resolved; do not re-report fixed items):\n${JSON.stringify(prev, null, 1)}` : '') +
        (declined.length ? `\nDeclined so far (do not re-report unless the reason is wrong):\n${JSON.stringify(declined, null, 1)}` : ''),
        opts(`review-changes-${round}`, 'Review', 'review', REVIEW_SCHEMA),
      )
      if (!review || review.completed === false) { reviewed = false; break }
      reviewed = true
      findings = review.findings
      const crit = review.criteria || []
      unmet = ACS.filter(c => { const r = crit.find(x => x.id === c.id); return !r || r.status === 'unmet' })
      deferredGateRows.length = 0
      for (const r of crit) if (r.status === 'deferred_to_gate') deferredGateRows.push({ id: r.id, text: (ACS.find(c => c.id === r.id) || {}).text || '', evidence: r.evidence })
      const defects = blocking(findings)
      log(`Review round ${round}: ${findings.length} findings, ${defects.length} blocking${ACS.length ? `, ${unmet.length} criteria unmet` : ''}`)
      // No blocker: go straight to polish, which takes the suggestions and nits.
      if (!defects.length && !unmet.length) { reviewClean = true; nits = findings; break }
      if (fixes >= MAX_REVIEW) break
      const fix = await agent(
        WORK + `On branch ${BRANCH}, validate and fix these review findings; decline any you can verify is wrong and give the reason:\n` +
        JSON.stringify(findings, null, 2) +
        (unmet.length ? `\nThese acceptance criteria are not met yet; meet them: ${JSON.stringify(unmet)}` : '') +
        `\n${AUTHORITATIVE}Re-run the relevant quality gates. Do not commit.`,
        opts(`apply-review-fixes-${round}`, 'Review', 'fix', FIX_SCHEMA),
      )
      if (!fix) { reviewed = false; break }
      fixes++
      debt(fix)
      for (const d of fix.declined || []) declined.push({ round, ...d })
      prev = { round, findings, unmet_criteria: unmet.map(c => c.id), fixed: fix.summary }
    }
    if (!reviewed) {
      log('A review or fix stage failed to report — stopping before any push or PR')
      return done('review_failed', { review_findings: findings })
    }
    if (!reviewClean) {
      log(`${blocking(findings).length} blocking finding(s) and ${unmet.length} unmet criteria left after ${fixes} fix round(s) — stopping before any push or PR`)
      return done('blocked_at_review', { review_findings: findings, unmet_criteria: unmet })
    }

    // ---- Polish until clean. A lane polishes on scoped gates and confirms with one final full-gate round.
    phase('Polish')
    const MAX_POLISH = A.max_polish ?? (LANE ? 3 : 6)
    for (let i = 1; i <= MAX_POLISH && !clean; i++) {
      const full = !LANE || i === MAX_POLISH
      const p = await agent(
        WORK + `On branch ${BRANCH}, invoke the Skill tool with skill "polish"${(() => { const a = `${full ? '' : '--gates scoped'}${LANE && plan.plan_path ? planFlags(plan.plan_path) : ''}`.trim(); return a ? ` with args "${a}"` : '' })()}. Fix every bug found and run the quality gates. ` +
        (i === 1 && nits.length ? `Also address these review suggestions/nits (decline any that are wrong): ${JSON.stringify(nits)} ` : '') +
        `Report how many issues you found and fixed this round (0 if the diff was already clean) and whether gates are green.`,
        opts(`polish-${i}${full ? '' : '-scoped'}`, 'Polish', 'polish', POLISH_SCHEMA),
      )
      if (!p) continue
      debt(p)
      log(`Polish round ${i}${full ? '' : ' (scoped)'}: fixed ${p.issues_found_and_fixed}, gates ${p.gates_green ? 'green' : 'RED'}`)
      const ok = p.issues_found_and_fixed === 0 && p.gates_green
      // Only a full-gate round can set clean; a clean scoped round jumps to the final full round.
      if (full) clean = ok
      else if (ok) i = MAX_POLISH - 1
    }
    if (!clean) log(`Polish did not reach a clean round within ${MAX_POLISH} rounds — proceeding anyway; flag in final report`)
  }

  // ---- Ship-only evidence gate: a graduation PR without its evidence never reaches an agent.
  if (SHIP_ONLY && A.requires_evidence && !A.evidence) {
    log('requires_evidence is set but no evidence was passed — refusing to open or ready a PR')
    return done('blocked_at_evidence')
  }

  // ---- Commit, then merge check (facts only); the JS judges a lane, then a separate step pushes in build-only mode
  phase('PR')
  const lastBase = BASES[BASES.length - 1]
  const facts = LANE
    ? `4. Report facts, measured against the fact base: ${lastBase
        ? `the tree of git merge-tree --write-tree origin/main origin/${lastBase} (or origin/main if origin/${lastBase} no longer resolves)`
        : 'origin/main (after the merge)'} — report it as base_ref. ` +
      `changed_files = git diff --no-renames --name-only <base> HEAD; added_files = the same with --diff-filter=A; numstat = git diff --no-renames --numstat <base> HEAD as {path, added, deleted} (a binary "-" counts 0); ` +
      `new_flag_keys = every *_enabled Config field this diff adds in maestro/config.py (the flattened field name, e.g. sdk_single_use_evolution_calls_enabled, never the bare maestro.toml key), each with registry_hits = the number git grep -c 'flag="<key>"' HEAD -- maestro/flag_lifecycle.py prints (0 when nothing matches). Also report head_sha. ` +
      `Do NOT judge them; just report.\n`
    : `4. Report head_sha (git rev-parse HEAD).\n`
  const mc = await agent(
    WORK + AUTH + (SHIP_ONLY ? PREDS_CHECK : '') + `On branch ${BRANCH}:\n` +
    `1. Commit any uncommitted work first (git status must be clean before merging): stage the change's files explicitly, with a message that explains why, ending with:\n${TRAILERS}\n` +
    `2. Merge check: git fetch; merge origin/main${BASES.length ? ' and the latest origin/<base> of each stacked branch' : ''} (never rebase); resolve conflicts preserving both sides' intent and commit the merge. ` + STACK + `\n` +
    (SHIP_ONLY || !clean
      ? `3. Run "./scripts/quality-gates.sh unit" (plus "browser" if dashboard or browser files are in this branch's diff) whatever the merge brought in — ${SHIP_ONLY ? 'this run built nothing, so no earlier green run can be relied on' : 'polish never reached a clean, green round'} — and continue only when green. Confirm git merge-tree against origin/main is clean.\n`
      : `3. If the merge brought in any change, run "./scripts/quality-gates.sh unit" (plus "browser" if dashboard or browser files are in this branch's diff) and continue only when green; if it brought in nothing, polish's last clean round already ran the gates green — say so. Confirm git merge-tree against origin/main is clean.\n`) +
    facts + `5. Do NOT push and do NOT open a PR in this step.`,
    opts('merge-check', 'PR', 'merge_check', MERGE_CHECK_SCHEMA),
  )
  if (!mc) return done('failed_at_merge_check')
  if (mc.blocked) {
    log(`Not shipped: ${mc.blocked_reason || 'a predecessor is not merged'}`)
    return done('blocked_at_predecessors', { merge_check: mc })
  }
  if (!mc.gates_green) {
    log('Merge check did not finish green — stopping before any PR')
    return done('blocked_at_merge_check', { merge_check: mc })
  }
  if (LANE && !SHIP_ONLY) {
    if (!Array.isArray(mc.changed_files)) { log('Merge check reported no lane facts'); return done('failed_at_merge_check', { merge_check: mc }) }
    laneJudgement = judgeLane(mc)
    if (laneJudgement.status !== 'ok') {
      log(`Lane ${LANE.key}: ${laneJudgement.status} ${JSON.stringify(laneJudgement)} — nothing pushed`)
      return done(laneJudgement.status, { merge_check: mc })
    }
  }
  if (BUILD_ONLY) {
    const pu = await agent(
      GUARD + WHERE + AUTH + `On branch ${BRANCH}: confirm git status is clean${mc.head_sha ? ` and HEAD is ${mc.head_sha}` : ''} (else change nothing and report pushed=false). ` +
      `Push the branch (git push -u origin ${BRANCH}; never force, never main) and report the pushed sha. Open no PR.`,
      opts('push', 'PR', 'merge_check', PUSH_SCHEMA),
    )
    if (!pu || !pu.pushed || !pu.pushed_sha) {
      log('Build finished but the branch was not confirmed pushed')
      return done('failed_at_push', { merge_check: mc, push: pu })
    }
    log(`Built and pushed ${BRANCH} @${pu.pushed_sha.slice(0, 9)}; no PR opened (build-only)`)
    return done('pushed', { merge_check: { ...mc, pushed: true, pushed_sha: pu.pushed_sha } })
  }
  // PR body sections a lane / graduation PR carries.
  // A ship_queue row passed straight to ship-only carries owned_files / deletes top-level; a lane arg wins.
  const BODY_DELETES = (LANE && LANE.deletes) || A.deletes || []
  const BODY_OWNED = (LANE && LANE.owned_files) || A.owned_files || []
  const ev = A.evidence
  // `inconclusive` may arrive as a bare string or a list; normalise before .length / .map.
  const evInc = ev ? (Array.isArray(ev.inconclusive) ? ev.inconclusive : (ev.inconclusive ? [ev.inconclusive] : [])) : []
  const bodyExtra = [
    BODY_DELETES.length ? `Deletes: ${BODY_DELETES.join(', ')}` : '',
    BODY_OWNED.length ? `## Owned files\n${BODY_OWNED.map(f => '- ' + f).join('\n')}` : '',
    ev ? `## Graduation evidence\n- sha: ${ev.sha || '?'}\n- model: ${ev.model || '?'}\n- rates: ${typeof ev.rates === 'string' ? ev.rates : JSON.stringify(ev.rates || {})}\n- budget: ${ev.budget || '?'}` +
      (evInc.length ? `\n- INCONCLUSIVE: ${evInc.map(r => typeof r === 'string' ? r : JSON.stringify(r)).join('; ')}` : '') : '',
  ].filter(Boolean).join('\n\n')
  const EVIDENCE_CHECK = ev
    ? `Before creating or readying anything, confirm the graduation evidence ${JSON.stringify(ev)}: its sha must be an ancestor of HEAD (git merge-base --is-ancestor) and every field (sha, model, rates, budget) present. List each item you cannot confirm in evidence_missing; if that list is non-empty, do NOT create or ready a PR (gh pr create / gh pr ready) — report blocked=true. `
    : ''
  const opened = await agent(
    GUARD + WHERE + GATES + HYGIENE + AUTH + PREDS_CHECK + EVIDENCE_CHECK + (A.existing_pr
      ? `PR #${A.existing_pr} should exist for ${BRANCH}: confirm its head is ${BRANCH} and its base is main (else report blocked). Push any unpushed commits with git push -u origin ${BRANCH} (never force). ` +
        `Rewrite its body (gh pr edit --body-file) in the create-pr skill's body format, dropping any stacking/draft wording${bodyExtra ? `, and including:\n${bodyExtra}\n` : ''}, and if it is a draft mark it ready (gh pr ready ${A.existing_pr}).`
      : `On branch ${BRANCH}, invoke the Skill tool with skill "create-pr" to open a PR (not a draft) for: ${CONCERN || A.title}. The work is already committed. ` +
        (SHIP_ONLY
          ? `The branch already exists on the remote: push any unpushed commits yourself with git push -u origin ${BRANCH} (never force), skip the skill's steps 1–5 and its confirmation for pushing to an existing remote branch, and run from step 6; if step 6 finds an open draft PR for the branch, mark it ready (gh pr ready) and return it. `
          : `If the checkout has no .env, treat the skill's github-token preflight as satisfied by ambient gh auth, and push with git push -u origin ${BRANCH} when its push helper reports .env not found. `) +
        (A.title ? `Title it "${A.title}". ` : '') + (A.pr_note ? `Include in the body: ${A.pr_note} ` : '') + (bodyExtra ? `Include in the body:\n${bodyExtra}\n` : '') +
        // A caller that names the issues to close owns that list: the skill's branch/plan/commit detection could add an issue the caller dropped.
        (CLOSES_IN_NOTE ? `The closing keywords in that note are the ONLY ones the PR may carry: skip the skill's step 7 issue detection and add no other Fixes/Closes/Resolves line. ` : '')) +
    `Return the PR number, URL and its head branch (gh pr view --json headRefName); set blocked=true if a predecessor is not merged or the PR could not be opened.`,
    opts(A.existing_pr ? 'ready-pr' : 'create-pr', 'PR', 'pr', SHIP_PR_SCHEMA),
  )
  if (opened && (opened.evidence_missing || []).length) {
    log(`Graduation evidence not confirmed: ${opened.evidence_missing.join('; ')}`)
    return done('blocked_at_evidence', { pr_stage: opened })
  }
  if (opened && EVOLVE(opened.head_branch)) return done('refused_evolve_branch', { pr_stage: opened })
  if (!opened || opened.blocked || !opened.pr_number) {
    log(`PR not opened: ${(opened && opened.blocked_reason) || 'stage failed'}`)
    return done('blocked_at_pr', { pr_stage: opened })
  }
  pr = { pr_number: opened.pr_number, url: opened.url }
  BRANCH = opened.head_branch || BRANCH
  log(`PR #${pr.pr_number} open: ${pr.url}`)
}

// ---- Monitor
// Each round: one read-only observe step (waits for CI + the AI review on the current head),
// then only the action steps the observation calls for. A push restarts the cycle on the new head.
phase('Monitor')
const PRN = pr.pr_number
// Monitor/ship-only runs never planned: a lane's plan is its lane file (or an explicit args.plan_path). A full run whose
// setup rejected the lane file (plan.plan_path unset) must not fall back to it.
// Setup saves a lane file for plan_text lanes too; it may still not exist (a lane built before that), so --plan goes only after `test -s`.
const MONITOR_PLAN = (LANE && plan && plan.plan_path) || A.plan_path || (LANE && !plan ? LANE_PLAN : '')
// Built once: it depends only on MONITOR_PLAN and PRN. Without a confirmed lane file, process-comments must not
// pick up some other plan from ~/.claude/plans (its normal-mode fallback is the newest file there — likely another lane's).
const NO_PLAN_NOTE = `If the skill loads any plan file from ~/.claude/plans, it is NOT this branch's plan: treat it as unrelated and work from the PR diff and the code only. `
const commentsCall = MONITOR_PLAN
  ? `First run test -s ${MONITOR_PLAN}. If it exists and is non-empty, invoke the Skill tool with skill "process-comments" with args "${PRN}${planFlags(MONITOR_PLAN)}". ` +
    `If it does not, invoke it with args "${PRN}" (no --plan), report that the plan file was missing, and note: ` + NO_PLAN_NOTE
  : `Invoke the Skill tool with skill "process-comments" with args "${PRN}". ` + (LANE ? NO_PLAN_NOTE : '')
const MAX_ROUNDS = A.max_monitor_rounds ?? A.max_rounds ?? 10
// A conflict-free BEHIND merge restarts CI + AI review (~20 min); on a busy main the PR falls behind
// again meanwhile, so these merges are capped and only taken once nothing else is pending.
const MAX_BEHIND_MERGES = 2
let behindMerges = 0
let quiet = 0
let last = null
const actions = []
for (let r = 1; r <= MAX_ROUNDS; r++) {
  const obs = await agent(
    GUARD + WHERE + AUTH + `Observe PR #${PRN} (branch ${BRANCH}), round ${r}. Read-only: change no files, push nothing, post nothing.\n` +
    `1. Read the head SHA and branch (gh pr view ${PRN} --json headRefOid,headRefName,state,mergeable,mergeStateStatus); report headRefName as head_branch. If MERGED/CLOSED, report and stop. If mergeable is CONFLICTING or mergeStateStatus is DIRTY, CI cannot run: skip step 2, report has_conflicts=true, ci_state=none, ai_review_done_on_head=false.\n` +
    `2. Wait for CI and the "AI Code Review" check on that head to complete, WITHOUT foreground sleep, capped at ~20 minutes. ` +
    `Try \`gh pr checks ${PRN} --watch --interval 30\`; if it errors (e.g. 403 on check-runs), poll \`gh run list --branch ${BRANCH} --json name,status,conclusion,headSha\` ` +
    `(or gh pr view --json statusCheckRollup) with the Monitor tool until-loop instead. Review comments land when the AI Code Review run completes, so do not count comments before it has.\n` +
    `3. Count actionable comments per the actionable_comments definition: GraphQL reviewThreads (isResolved, isOutdated, comments with author.login and body), ` +
    `the <!-- answerable:overflow --> block in the latest review body vs the <!-- answerable:overflow-ack --> comment, and top-level human PR comments vs <!-- maestro:human-ack -->. ` +
    `An unresolved thread whose latest reply is a terminal marker is NOT actionable — those stay unresolved for the human.\n` +
    `4. If quality-gate CI is red, read the failing log and judge whether this PR caused it.`,
    opts(`observe-${r}`, 'Monitor', 'monitor', OBSERVE_SCHEMA),
  )
  if (!obs) {
    if (r === MAX_ROUNDS) log(`Monitor hit the ${MAX_ROUNDS}-round cap without settling — check the PR by hand`)
    continue
  }
  if (EVOLVE(obs.head_branch)) {
    log(`PR #${PRN} head ${obs.head_branch} is a maestro/evolve/* branch — Tend owns it; refusing to act`)
    return done('refused_evolve_branch', { pr, monitor_actions: actions, final_state: obs })
  }
  last = obs
  log(`Round ${r}: ${last.pr_state} @${last.head_sha.slice(0, 9)}, CI ${last.ci_state}, review ${last.ai_review_done_on_head ? 'done' : 'pending'}, actionable ${last.actionable_comments}, conflicts ${last.has_conflicts}, behind ${last.behind_main}`)
  if (last.pr_state !== 'OPEN') break

  // 'none' right after a push usually means checks have not registered yet, so it never counts as settled.
  const settled = last.ai_review_done_on_head && last.ci_state === 'green'
  // A red CI this PR did not cause may be a since-fixed main; merging main can cure it.
  const redNotOurs = last.ci_state === 'red' && !last.ci_red_caused_by_pr && last.ai_review_done_on_head
  const behindMergeDue = last.behind_main && !last.has_conflicts && (settled || redNotOurs) &&
    last.actionable_comments === 0 && behindMerges < MAX_BEHIND_MERGES
  let pushed = false
  if (last.has_conflicts || behindMergeDue) {
    const m = await agent(
      GUARD + WHERE + GATES + HYGIENE + LANE_RULES + AUTH + `On branch ${BRANCH} (PR #${PRN}), invoke the Skill tool with skill "merge-main". Resolve every conflict, run the quality gates for touched packages, and push to the PR branch (never force-push, never main).`,
      opts(`merge-main-${r}`, 'Monitor', 'monitor', ACTION_SCHEMA),
    )
    if (m) { actions.push({ round: r, step: 'merge-main', ...m }); pushed = pushed || m.pushed }
    // Count every BEHIND attempt: one that pushes nothing (no-op or failed) would otherwise retry every round and never settle.
    if (behindMergeDue) behindMerges++
  }
  if (last.actionable_comments > 0) {
    const c = await agent(
      GUARD + WHERE + GATES + HYGIENE + LANE_RULES + AUTH + `On branch ${BRANCH}. ` + commentsCall +
      `Address EVERY actionable item (AI bug/suggestion/nit threads incl. outdated ones, overflow findings, human comments): fix with tests or decline/answer with reasons, ` +
      `run the gates once, push, then post the terminal-marker replies and verify every item carries one. ` +
      (last.has_conflicts || behindMergeDue ? `A merge-main step just ran; pull the branch first. ` : '') +
      `Do not resolve threads and do not merge the PR.`,
      opts(`process-comments-${r}`, 'Monitor', 'monitor', ACTION_SCHEMA),
    )
    if (c) {
      actions.push({ round: r, step: 'process-comments', ...c })
      pushed = pushed || c.pushed
      if (c.remaining > 0) log(`process-comments left ${c.remaining} item(s) without a reply — will retry next round`)
    }
  }
  if (last.ci_state === 'red' && last.ci_red_caused_by_pr && !pushed) {
    const f = await agent(
      GUARD + WHERE + GATES + HYGIENE + LANE_RULES + AUTH + `CI quality gates are red on PR #${PRN} (branch ${BRANCH}, head ${last.head_sha}) because of this PR. ` +
      `Read the failing run log, fix the root cause (no noqa/type-ignore/skips), run the gates locally, commit and push to the PR branch.`,
      opts(`fix-ci-${r}`, 'Monitor', 'monitor', ACTION_SCHEMA),
    )
    if (f) { actions.push({ round: r, step: 'fix-ci', ...f }); pushed = pushed || f.pushed }
  }

  // Red CI this PR did not cause (flake, broken main) with nothing else to do: no step can change it.
  if (!pushed && last.ci_state === 'red' && !last.ci_red_caused_by_pr && last.ai_review_done_on_head &&
      last.actionable_comments === 0 && !last.has_conflicts && !behindMergeDue) {
    log('CI is red for a reason outside this PR and nothing else is actionable — handing to human (re-run or fix main)')
    break
  }
  // BEHIND alone does not block settling once its capped merges are spent; "Update branch" at merge time covers it.
  const idle = !pushed && !last.has_conflicts && !behindMergeDue && last.actionable_comments === 0 && settled
  quiet = idle ? quiet + 1 : 0
  if (quiet >= 2) {
    log('PR settled with nothing actionable for 2 consecutive rounds — handing to human for merge' +
      (last.behind_main ? ' (still behind main: use "Update branch" when merging)' : ''))
    break
  }
  if (r === MAX_ROUNDS) log(`Monitor hit the ${MAX_ROUNDS}-round cap without settling — check the PR by hand`)
}

return done(last ? last.pr_state : 'monitor_failed', { pr, monitor_actions: actions, final_state: last })
