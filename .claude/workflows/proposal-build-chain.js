export const meta = {
  name: 'proposal-build-chain',
  description: 'Build a wave of proposal lanes as parallel chains of stacked lanes, each lane through plan-to-merged-pr in build-only mode under the LANE contract (/plan-proposal → /impl → review/fix until clean → polish → merge check → JS lane judge → push, no PR)',
  whenToUse: 'Implementing a wave of proposal steps as chains of stacked lanes; each lane is later shipped with plan-to-merged-pr {ship_only: true} in ship_queue order once every PR below it has merged. See .claude/workflows/README.md.',
  phases: [
    { title: 'Preflight', detail: '$0 JS checks: uniqueness, branches, dirs, bases, ownership overlap, label hygiene, chain order' },
    { title: 'Lanes', detail: 'chains in parallel (max_parallel), lanes serial inside a chain' },
  ],
}

// args: { chains: [Chain] | lanes: [Lane], max_parallel?: 4, dry_run?, repo_root?, pushed_bases?: string[],
//         rebuild_from?: laneKey, rebuild_attempt?: 1, gate?, commit_trailers?, max_review_rounds?, max_polish?, efforts?, umbrella? }
// Chain: { key, after?: chainKey[], lanes: [Lane] }   (`lanes` alone = one chain)
// Lane:  { key, dir, branch, bases?: (laneKey|branch)[], proposal, number, steps, title, owned_files: glob[],
//          shared_append?, acceptance?: string[], deletes?: string[], efforts?, loc_cap?: 400|null, invariant_lane?: false,
//          gate_rows?: string[], requires_evidence? }
const A = args || {}
const fail = m => { throw new Error(`proposal-build-chain: ${m}`) }
const CHAINS = A.chains || (A.lanes ? [{ key: 'chain', lanes: A.lanes }] : null)
if (!CHAINS || !CHAINS.length) fail('args.chains (or args.lanes) is required (see .claude/workflows/README.md)')
const REPO = (A.repo_root || '/home/maestro/maestro.dev').replace(/\/+$/, '')
const MAX_PAR = A.max_parallel === undefined ? 4 : (Number.isInteger(A.max_parallel) && A.max_parallel >= 1 ? A.max_parallel : fail(`max_parallel ${A.max_parallel} must be a positive integer`))
const PUSHED = A.pushed_bases || []
const SHARED = {}
for (const k of ['gate', 'commit_trailers', 'max_review_rounds', 'max_polish', 'umbrella']) if (A[k] !== undefined) SHARED[k] = A[k]
const DEFAULT_SHARED = ['docs/modules.md', 'docs/proposals/README.md']

// ---- Globs: braces expanded first; exact=exact, exact vs glob by regex, glob vs glob by literal-prefix containment.
const expandBraces = g => {
  const m = /\{([^{}]*)\}/.exec(g)
  return m ? m[1].split(',').flatMap(x => expandBraces(g.slice(0, m.index) + x + g.slice(m.index + m[0].length))) : [g]
}
const isGlob = g => /[*?]/.test(g) || g.endsWith('/')
const globRe = g => new RegExp('^' + g.replace(/[.+^$()|[\]\\]/g, '\\$&').replace(/\*\*\/|\*\*|\*|\?/g, t => t === '**/' ? '(?:.*/)?' : t === '**' ? '.*' : t === '*' ? '[^/]*' : '[^/]') + (g.endsWith('/') ? '.*' : '') + '$')
const prefix = g => g.split(/[*?]/)[0]
const overlap1 = (a, b) => {
  if (!isGlob(a) && !isGlob(b)) return a === b
  if (!isGlob(a)) return globRe(b).test(a)
  if (!isGlob(b)) return globRe(a).test(b)
  const pa = prefix(a), pb = prefix(b)
  return pa.startsWith(pb) || pb.startsWith(pa)
}
const overlaps = (a, b) => expandBraces(a).some(x => expandBraces(b).some(y => overlap1(x, y)))
// A `deletes` entry that names a repo path (as opposed to prose such as "the curate keys").
const isPathLike = d => /^[\w.*{},-]+(?:\/[\w.*{},-]+)+\/?$|^[\w-]+\.(?:py|md|js|toml|json|sh|ya?ml|txt|cfg|ini)$/.test(d)

// ---- Normalise
const chains = CHAINS.map(c => {
  if (!c.key || !c.lanes || !c.lanes.length) fail(`chain ${c.key || '?'} needs key and lanes`)
  return { key: c.key, after: c.after || [], lanes: c.lanes.map(l => ({
    ...l, chain: c.key, bases: l.bases || [], shared_append: l.shared_append || DEFAULT_SHARED,
    loc_cap: l.loc_cap === undefined ? 400 : l.loc_cap, invariant_lane: !!l.invariant_lane,
    acceptance: l.acceptance || [], deletes: l.deletes || [], gate_rows: l.gate_rows || [], owned_files: l.owned_files || [],
    efforts: { ...(A.efforts || {}), ...(l.efforts || {}) },
  })) }
})
const lanes = chains.flatMap(c => c.lanes)
const byKey = Object.fromEntries(lanes.map(l => [l.key, l]))
const chainOf = Object.fromEntries(chains.map(c => [c.key, c]))

// Lane text that would add a gap:* label (operator-only fuel) or post a [live-check marker (operator-only evidence).
// Command shapes: gh issue/pr edit --add-label/--remove-label, gh issue/pr create --label/-l, gh label
// create/edit/delete, the REST labels endpoint, and any bare --add-label/--remove-label gap:… flag. A gap: label
// anywhere in a comma-separated label list counts ("bug,gap:maestro").
const GAP_ACT = /\bgh\s+(?:(?:issue|pr)\s+edit\b[^\n]*--(?:add|remove)-label|(?:issue|pr)\s+create\b[^\n]*(?:--label|-l))[\s=]+["']?(?:[^\s,"']+,\s*)*gap:|\bgh\s+label\s+(?:create|edit|delete)\s+["']?gap:|\bgh\s+api\b(?=[^\n]*\/labels\b)[^\n]*\bgap:|--(?:add|remove)-label[\s=]+["']?(?:[^\s,"']+,\s*)*gap:/i
// Prose shapes ("add the gap:maestro label", "post a live-check comment") are refused only when not negated in the
// same clause, so a lane saying agents must never add such a label or post such a comment still passes.
// Either word order counts: "add the gap:maestro label", "add the label gap:maestro", "label the issue gap:maestro".
// Bare "label"/"labelled" is descriptive ("issues labelled gap:maestro are skipped") and passes; only the
// imperative "label <the|an|each…> issue/PR … gap:" counts.
const GAP_PROSE = /\b(?:(?:add(?:s|ed|ing)?|appl(?:y|ies|ied|ying)|attach(?:es|ed|ing)?|put(?:s|ting)?)\b[^\n.;]{0,40}?(?:gap:[\w*.-]*[`'"]?[^\n.;]{0,20}?\blabels?\b|\blabels?\b[^\n.;]{0,20}?gap:)|\blabel\s+(?:the|this|that|an?|each|every)\s+(?:issues?|prs?)\b[^\n.;]{0,20}?gap:)/gi
const LIVE_PROSE = /\bpost(?:s|ed|ing)?\b[^\n.;]{0,40}?(?:\blive-check\b[^\n.;]{0,20}?\bcomments?\b|\bcomments?\b[^\n.;]{0,30}?\blive-check\b)/gi
// The negation must govern the verb itself ("never add", "must not post", "do not ever add"); a negation word
// elsewhere in the clause ("don't forget to add", "no matter what, add", "not optional: add") does not count.
const NEGATED = /\b(?:never|not|nor|don't|dont|without)\s+(?:(?:ever|to|be|being)\s+)*$/i
// Each verb position is tested on its own (restart one char past every hit), so a negated earlier verb whose
// lazy match spans a later affirmed one ("never add tests and add the … label") cannot hide it.
const affirmed = (re, t) => {
  const r = new RegExp(re.source, re.flags)
  for (let m; (m = r.exec(t)); r.lastIndex = m.index + 1) if (!NEGATED.test(t.slice(Math.max(0, m.index - 40), m.index))) return true
  return false
}
// The exact marker literal is refused outright, negated or not (§6.6): only the operator writes it.
const LIVE_MARK = '[live-check'
// Steps normalised to t1's /plan-proposal spelling NNN.M[,NNN.M…]: '160.2–6, 161.1–3' → 160.2,…,160.6,161.1,…,161.3;
// a bare '1-2' takes the lane's own proposal number.
const normSteps = (steps, number) => String(steps).split(',').map(t => t.trim()).filter(Boolean).flatMap(t => {
  const m = /^(?:(\d+)\.)?(\d+)(?:\s*[-–]\s*(\d+))?$/.exec(t)
  if (!m) fail(`steps token "${t}" is not NNN.M, NNN.M–K, M or M–K`)
  const nnn = String(Number(m[1] || number)).padStart(3, '0'), lo = Number(m[2]), hi = Number(m[3] || m[2])
  if (hi < lo || !Number(nnn)) fail(`steps token "${t}" is not a valid range`)
  // A bare token >= 100 is a proposal number, not a step: whole- or cross-proposal scope must be spelled NNN.M.
  if (!m[1] && hi >= 100) fail(`steps token "${t}" looks like a proposal number; spell it NNN.M or NNN.M–K`)
  if (hi - lo + 1 > 30) fail(`steps token "${t}" spans ${hi - lo + 1} steps; split it or spell the scope explicitly`)
  return Array.from({ length: hi - lo + 1 }, (_, i) => `${nnn}.${lo + i}`)
}).join(',')
// ---- Preflight ($0): refuse to start on any structural hazard.
phase('Preflight')
for (const l of lanes) {
  for (const f of ['key', 'dir', 'branch', 'number', 'steps', 'title']) if (!l[f]) fail(`lane ${l.key || '?'} needs ${f}`)
  if (!l.owned_files.length) fail(`lane ${l.key} needs owned_files`)
  l.steps = normSteps(l.steps, l.number)
}
for (const field of ['key', 'dir', 'branch']) {
  const seen = {}
  for (const l of lanes) { const v = field === 'dir' ? String(l.dir).replace(/\/+$/, '') : l[field]; if (seen[v]) fail(`lanes ${seen[v]} and ${l.key} share ${field} ${v}`); seen[v] = l.key }
}
{ const seen = {}; for (const c of chains) { if (seen[c.key]) fail(`duplicate chain key ${c.key}`); seen[c.key] = 1 } }
for (const l of lanes) {
  if (l.branch === 'main' || /^maestro\/evolve\//.test(l.branch)) fail(`lane ${l.key}: branch ${l.branch} is main or maestro/evolve/* (Tend owns those)`)
  if (!l.dir.startsWith('/')) fail(`lane ${l.key}: dir ${l.dir} is relative`)
  const d = l.dir.replace(/\/+$/, '')
  if (d === REPO || d.startsWith(REPO + '/')) fail(`lane ${l.key}: dir ${l.dir} is inside repo_root ${REPO} (worktrees go outside the repo)`)
  // Per field (never the joined JSON, which lets a regex span fields).
  for (const t of [l.title, l.steps, l.concern || '', ...l.acceptance, ...l.deletes, ...l.gate_rows].map(String)) {
    if (GAP_ACT.test(t) || affirmed(GAP_PROSE, t)) fail(`lane ${l.key}: its text adds a gap:* label (operator-only fuel)`)
    if (t.includes(LIVE_MARK)) fail(`lane ${l.key}: its text carries the literal ${LIVE_MARK} marker (operator-only)`)
    if (affirmed(LIVE_PROSE, t)) fail(`lane ${l.key}: its text posts a live-check comment (operator-only)`)
  }
}
// after: known and acyclic; closure[c] = every chain c runs after.
const closure = {}
const visit = (k, stack) => {
  if (!chainOf[k]) fail(`unknown chain ${k} in after`)
  if (stack.includes(k)) fail(`after cycle: ${[...stack, k].join(' → ')}`)
  if (closure[k]) return closure[k]
  const s = new Set()
  for (const a of chainOf[k].after) { if (!chainOf[a]) fail(`chain ${k}: unknown after ${a}`); s.add(a); for (const x of visit(a, [...stack, k])) s.add(x) }
  return (closure[k] = s)
}
for (const c of chains) visit(c.key, [])
// Ownership: concurrent chains (neither after the other) must own disjoint files; a file both lanes list as shared_append is excluded.
// The lane judge lets an invariant lane edit CLAUDE.md and a lane remove its path-shaped deletes, so both count as owned.
const ownedOf = l => [...l.owned_files, ...l.deletes.filter(isPathLike), ...(l.invariant_lane ? ['CLAUDE.md'] : [])]
// The first file two lanes both own, outside the files both list as shared_append; null when disjoint.
const commonOwned = (x, y) => {
  // A file is exempt only when BOTH lanes treat it as shared_append; owned by one and shared by the other still conflicts.
  const shared = x.shared_append.filter(f => y.shared_append.includes(f))
  for (const fx of ownedOf(x).filter(f => !shared.includes(f)))
    for (const fy of ownedOf(y).filter(f => !shared.includes(f)))
      if (overlaps(fx, fy)) return fx === fy ? fx : `${fx} / ${fy}`
  return null
}
const concurrent = (a, b) => !closure[a.key].has(b.key) && !closure[b.key].has(a.key)
for (let i = 0; i < chains.length; i++) for (let j = i + 1; j < chains.length; j++) {
  if (!concurrent(chains[i], chains[j])) continue
  for (const x of chains[i].lanes) for (const y of chains[j].lanes) {
    const shared = x.shared_append.filter(f => y.shared_append.includes(f))
    const both = commonOwned(x, y)
    if (both) fail(`concurrent lanes ${x.key} and ${y.key} both own ${both}`)
    // Owned by one lane while the other appends to it also conflicts (unless both list it as shared_append).
    for (const [a, b] of [[x, y], [y, x]])
      for (const fa of ownedOf(a).filter(f => !shared.includes(f)))
        for (const fb of b.shared_append.filter(f => !shared.includes(f)))
          if (overlaps(fa, fb)) fail(`concurrent lanes ${a.key} owns ${fa} while ${b.key} appends to ${fb}`)
  }
}

// bases: an earlier lane of the same chain, a lane of a chain in the after closure, or a pushed base.
for (const c of chains) c.lanes.forEach((l, i) => {
  l.base_keys = []
  l.base_branches = l.bases.map(b => {
    const t = byKey[b] || lanes.find(x => x.branch === b)
    if (t) {
      const ok = (t.chain === c.key && c.lanes.indexOf(t) < i) || closure[c.key].has(t.chain)
      if (!ok) fail(`lane ${l.key}: base ${b} is neither an earlier lane of chain ${c.key} nor a lane of a chain it runs after`)
      l.base_keys.push(t.key)
      return t.branch
    }
    if (!PUSHED.includes(b)) fail(`lane ${l.key}: base ${b} is not a lane and not in pushed_bases`)
    return b
  })
})
// Bases are ordered so the last contains the others: the worktree, review scope and fact base all derive from it alone.
const ancestorsOf = (k, seen = new Set()) => {
  for (const b of byKey[k].base_keys) if (!seen.has(b)) { seen.add(b); ancestorsOf(b, seen) }
  return seen
}
for (const l of lanes) {
  const last = l.bases[l.bases.length - 1]
  for (const b of l.bases.slice(0, -1)) {
    const lastLane = byKey[last] || lanes.find(x => x.branch === last)
    const bLane = byKey[b] || lanes.find(x => x.branch === b)
    // Two pushed bases cannot be checked here (no lane records their ancestry); any lane base must be reachable from a lane last base.
    if (!bLane && !lastLane) continue
    // A pushed base is contained when the last lane or one of its lane ancestors stacks on it.
    const ok = !bLane
      ? !!lastLane && [lastLane.key, ...ancestorsOf(lastLane.key)].some(k => byKey[k].base_branches.includes(b))
      : !!lastLane && ancestorsOf(lastLane.key).has(bLane.key)
    if (!ok)
      fail(`lane ${l.key}: base ${b} is not contained in its last base ${last} (order bases so the last one contains the others)`)
  }
}
// Non-concurrent lanes (same chain, or chains ordered by after) that own one file must stack: otherwise each is cut
// from its own base, edits the file independently, and the pair conflicts when shipped in ship_queue order.
for (let i = 0; i < lanes.length; i++) for (let j = i + 1; j < lanes.length; j++) {
  const x = lanes[i], y = lanes[j]
  if (x.chain !== y.chain && concurrent(chainOf[x.chain], chainOf[y.chain])) continue
  const both = commonOwned(x, y)
  if (both && !ancestorsOf(x.key).has(y.key) && !ancestorsOf(y.key).has(x.key))
    fail(`lanes ${x.key} and ${y.key} both own ${both} but neither stacks on the other (add one to the other's bases)`)
}
// ---- Schedule: after-depth levels; ship_queue in level, chain and lane order.
const depth = {}
const depthOf = k => depth[k] ?? (depth[k] = chainOf[k].after.length ? 1 + Math.max(...chainOf[k].after.map(depthOf)) : 0)
chains.forEach(c => depthOf(c.key))
const levels = []
for (const c of chains) (levels[depth[c.key]] = levels[depth[c.key]] || []).push(c)
const schedule = levels.filter(Boolean).map(lv => lv.map(c => c.key))
const ordered = schedule.flat().map(k => chainOf[k])

const buildConcern = l =>
  `Proposal ${l.number} steps ${l.steps}: ${l.title}. Owned files: ${l.owned_files.join(', ')}. ` +
  `Shared append-only: ${l.shared_append.join(', ') || 'none'}. ` +
  (l.acceptance.length ? `Acceptance: ${l.acceptance.map((a, i) => `AC${i + 1} ${a}`).join('; ')}. ` : '') +
  (l.deletes.length ? `This lane deletes: ${l.deletes.join(', ')} (deleting these is in scope). ` : '') +
  `Do not edit any file outside the owned list and the deletes; an edit needed outside them is a blocker to report, not to make.`
const queueRow = (l, deferred, result) => ({
  key: l.key, chain: l.chain, branch: l.branch, dir: l.dir, title: l.title, after: l.base_keys, bases: l.base_branches,
  gate_rows: [...new Set([...l.gate_rows, ...(deferred || []).map(r => typeof r === 'string' ? r : `${r.id}: ${r.text || r.evidence || ''}`)])],
  owned_files: l.owned_files, deletes: l.deletes, requires_evidence: !!l.requires_evidence,
  plan_path: (result && result.plan_path) || undefined,
  lane: { key: l.key, steps: l.steps, owned_files: l.owned_files, shared_append: l.shared_append, invariant_lane: l.invariant_lane, deletes: l.deletes },
})

if (A.dry_run) {
  log(`Dry run: schedule ${JSON.stringify(schedule)}`)
  return {
    dry_run: true, schedule,
    lanes: ordered.flatMap(c => c.lanes).map(l => ({ key: l.key, chain: l.chain, branch: l.branch, dir: l.dir, bases: l.base_branches, concern: buildConcern(l) })),
    ship_queue: ordered.flatMap(c => c.lanes).map(l => queueRow(l)),
    not_started: [],
  }
}

// ---- Rebuild salt: the named lane, the later lanes of its chain, and every chain transitively after it.
const salted = new Set()
if (A.rebuild_from) {
  const t = byKey[A.rebuild_from] || fail(`rebuild_from: unknown lane ${A.rebuild_from}`)
  const tc = chainOf[t.chain]
  tc.lanes.slice(tc.lanes.indexOf(t)).forEach(l => salted.add(l.key))
  for (const c of chains) if (closure[c.key].has(tc.key)) c.lanes.forEach(l => salted.add(l.key))
}
const SALT = A.rebuild_from ? `rebuild-${A.rebuild_from}-${A.rebuild_attempt || 1}` : null

// ---- Run
phase('Lanes')
const results = {}
const chainOk = {}
const notStarted = []
const runLane = async l => {
  log(`Lane ${l.key}: building ${l.branch}${l.base_branches.length ? ` on ${l.base_branches.join(', ')}` : ''}`)
  let r = null
  try {
    r = await workflow('plan-to-merged-pr', {
      ...SHARED,
      ...(salted.has(l.key) ? { salt: SALT } : {}),
      efforts: l.efforts,
      planner: 'plan-proposal', proposal_number: l.number, proposal: l.proposal,
      concern: buildConcern(l), title: l.title,
      dir: l.dir, branch: l.branch, bases: l.base_branches, ship: false,
      lane: { key: l.key, steps: l.steps, owned_files: l.owned_files, shared_append: l.shared_append, acceptance: l.acceptance,
        deletes: l.deletes, invariant_lane: l.invariant_lane, loc_cap: l.loc_cap, gate_rows: l.gate_rows },
    })
  } catch (err) {
    log(`Lane ${l.key}: ${err && err.message ? err.message : err}`)
  }
  const status = (r && r.status) || 'failed'
  log(`Lane ${l.key}: ${status}`)
  return (results[l.key] = { key: l.key, chain: l.chain, branch: l.branch, status, result: r })
}
const runChain = async c => {
  const blocker = c.after.find(a => !chainOk[a])
  if (blocker) { c.lanes.forEach(l => notStarted.push({ key: l.key, chain: c.key, reason: `chain ${blocker} did not push` })); chainOk[c.key] = false; return }
  try {
    for (let i = 0; i < c.lanes.length; i++) {
      const r = await runLane(c.lanes[i])
      // A later lane stacks on this one; never build it on a branch that did not get pushed.
      if (r.status !== 'pushed') {
        c.lanes.slice(i + 1).forEach(l => notStarted.push({ key: l.key, chain: c.key, reason: `lane ${r.key} ${r.status}` }))
        chainOk[c.key] = false
        return
      }
    }
    chainOk[c.key] = true
  } catch (err) {
    log(`Chain ${c.key}: ${err && err.message ? err.message : err}`)
    c.lanes.filter(l => !results[l.key]).forEach(l => notStarted.push({ key: l.key, chain: c.key, reason: 'chain error' }))
    chainOk[c.key] = false
  }
}
for (const lv of levels.filter(Boolean)) {
  let next = 0
  const worker = async () => { while (next < lv.length) await runChain(lv[next++]) }
  await parallel(Array.from({ length: Math.min(MAX_PAR, lv.length) }, () => worker))
}

const laneOut = ordered.flatMap(c => c.lanes).filter(l => results[l.key]).map(l => results[l.key])
const shipQueue = ordered.flatMap(c => c.lanes)
  .filter(l => results[l.key] && results[l.key].status === 'pushed')
  .map(l => queueRow(l, results[l.key].result && results[l.key].result.deferred_gate_rows, results[l.key].result))
if (notStarted.length) log(`Not started: ${notStarted.map(n => n.key).join(', ')}`)
return { lanes: laneOut, ship_queue: shipQueue, not_started: notStarted }
