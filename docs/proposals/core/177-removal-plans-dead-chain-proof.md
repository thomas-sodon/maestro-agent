# 177: Removal Plans — Declare the Targets, Prove the Dead Chain, Derive the Edits

| Field | Value |
|-------|-------|
| **Impact** | HIGH |
| **Status** | proposed |
| **Affects** | new `maestro/planning/dead_chain.py`, `maestro/planning/plan_workflow.py`, `maestro/planning/plan_validity.py`, `maestro/planning/plan_edits.py`, `maestro/planning/plan_critics.py`, `maestro/planning/lenses.py`, `maestro/planning/plan_lineage.py`, `maestro/planning/plan_replay.py`, `maestro/planning/reference_precision.py`, `maestro/tree_retrieval.py`, `maestro/prompts/plan_critic.py`, `maestro/memory.py`, `maestro/evolution.py`, `maestro/evolution_fuel.py`, `maestro/plan_review_message.py`, `maestro/loop/implementation.py`, `maestro/loop/self_health.py`, `maestro/cli.py`, `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, `maestro.production.toml`, `tests/structural_guards.py`, `docs/self-evolution.md`, tests |
| **Depends on** | 163 (mint workflow: M2 lenses, M3 author, M4 validator); 164 (lineage keys); 167 (slice chains, which this proposal deliberately keeps a removal out of); 172 (implement_review: the completeness gate migrates into its I2 stage when 172 lands); relates to 166 (critic rubric class N), 175 (human-run legacy deletion) and 176 (static dead-code sensors) |
| **Derived from** | live production data via /propose, 2026-12-11; gap #4828 and its seven-wall mint history; operator direction (2026-12-11) for a first-class removal plan kind; three adversarial reviews (2026-12-11, see *Review notes*) |

## Description

The failure class: **in Maestro's planning, a deletion costs one model-enumerated,
cap-counted edit per reference, while an addition costs one edit per symbol — so
any removal whose references fan out across files is refused, abstained on, or
hand-split, and the dead code stays.** The operator named this as the failure
that sank the original Maestro: "It was easier to create new code than delete
old code so it never cleaned up old code." It is not a defect in one validator
clause. Each of the seven walls gap #4828 hit over 2026-12-08 to 2026-12-11 was
a different clause, and each fix (#4878, #4879, #4880, #4881) moved the mint
to the next wall. The asymmetry is in the plan's *unit of account*. The plan
schema has one shape, a list of `{path, symbol, mode}` edits that the author
enumerates and every cap counts (`MAX_CODE_FILES`, `MINT_DRAFT_LIST_MAX_ITEMS`,
`UNAFFECTED_SITES_MAX_ITEMS`, `MAX_FORCED_CALLSITE_FILES`). That shape suits a
small additive change, where each edit is a design decision. In a removal, the
design decision is *which symbols die*. The edits after that are mechanical
consequences that the tree already determines.

This proposal adds a fourth mint decision, `removal`, next to `plan`,
`no_plan` and `proposal`. A removal draft **declares targets** (symbols,
parameters, fields, modules) and, where a same-named live symbol exists,
**declares keeps** rather than edits. A pure, zero-SDK, **new** node-level and
scope-aware AST analysis (`maestro/planning/dead_chain.py`) then **proves the
targets dead**: every production occurrence of a target's word is positively
placed as a target's own definition, a side-effect-free write into a target, a
read whose value sinks only into a target, or a site of a different symbol.
Anything the analysis cannot place **refuses** (fail-closed). Any real reader
refuses the draft and is named. The analysis also **derives** every production
site the implementation must edit. Caps count the declared targets; a separate
hard ceiling, in a defined unit, bounds the derived reach so the whole list
renders without truncation. The reviewer sees the targets, the keeps, the
proof and the derived reach in the review message and PR body. The
implementation edits from a checklist the analysis re-derives at the
implementation base. After implementation, a blocking production-only
completeness check runs beside the uncalled-symbol gate, with the same
demote-on-failure semantics that gate has today.

**Scope, stated plainly.** v1 covers *closed write-only chains*: targets whose
every production read sinks into another target, reached through Python
syntax the analysis can place. It does **not** cover flag retirement (a flag
read is a branch condition, so it is a `reader`), delete-and-migrate refactors
(the migrated callers are `reader`s), or targets named from non-Python
production files (TOML keys, dashboard JS, entry points). Those refuse with
the site named, and keep using today's plain-plan route, which this proposal
does **not** close (see step 10 and *Out of scope*).

This proposal is **new; it does not extend 175**. Proposal 175 is a set of
human-implemented deletion lanes for the overhaul's legacy. Each lane is gated
on a runtime zero-caller observation window and on `RETIRED_GUARDS` coverage. Its
question is *when may this legacy go*. This proposal's question is *how can
the loop author, validate and land a removal at all*. 175's lanes can use this
proposal's read-only `maestro dead-chain` CLI as acceptance evidence, but they
need neither its plan kind nor its flag. Proposal 176 step 2 plans its own
`static_sensors.dead_parameters` and `static_sensors.write_only_fields`, which
*enumerate* candidates over the whole tree; `dead_chain.prove` *verifies*
declared targets. The two are complementary, and this proposal does not claim
single ownership of liveness or require 176 to change (see *Review notes*).

End state: a dead-code gap whose targets form a closed write-only chain the
tree proves dead takes one mint and one human-reviewed PR, whatever its
reference fan-out (within the ceiling). A gap whose premise is false is
refused at $0, with the live reader named. "Removal changes no behaviour —
only churn" stops being an available abstention for a proven dead chain. The
deletion-only point fixes (author disclaims, the forced call-site `delete` /
`remove-parameter` arms) retire once replay shows the kind covers every
historical use of them.

## Production Evidence

`$DATA_DIR` resolved through the `maestro-loop` bind mount
(`/home/maestro/maestro/data`); all reads were read-only. Windows are stated
per figure.

- **Delete-bearing mints merge at half the rate.** In `evolution_plans.jsonl`,
  32 mint-workflow plans carry `edits` (2026-12-04 → 2026-12-11). Of the 10 with a
  `delete` edit, **2 merged (20%)** and 8 ended `obsolete`. Of the 22 without
  one, **9 merged (41%)**. The 8 refusals were `V6:scope` ×3,
  `V4:unlisted-reference` ×2, `V5:files` ×1, `V4:symbol` ×1 and
  `V3:answers_prior` ×1: five different clauses for one shape of plan.
- **Every operator-filed dead-code gap in the window needed a workaround** (gh
  issues and PRs, 2026-12-05 → 2026-12-11):

  | Gap | Mint attempts | How it closed |
  |---|---|---|
  | #4797 `EvolutionPlan.problem_ref` | 1 refused (`V3`) | merged on the next plan (#4808, 13 files) |
  | #4818 `check_construction_dominance` | 2 refused (`V5:files:4`, `V4:symbol`) → `needs-decision` | operator replied "build"; merged (#4854, 9 files) |
  | #4825 dead messaging surface | 3 refused (`V6:scope` ×3) → `needs-decision` | **operator split it by hand** into three single-file PRs (#4873, #4875, #4876) |
  | #4828 `NodeOutcome.untrusted_input` chain | 7 plans (6 obsolete, 1 rejected), 1 abandoned 3-slice proposal, 5 abstentions | **still open**, labelled `needs-decision` |

- **#4828 in numbers** (2026-12-08T23:34 → 2026-12-11T14:12): 25 admitted
  `fuel_selections.jsonl` rows; 5 `plan_workflow` `no_plan` rows in
  `gate_activations.jsonl`; ≈$38.5 of `plan_author` spend in
  `cost_samples.jsonl`. That last figure is an estimate: it sums `plan_author`
  cost in the 35 minutes after each admitted selection of the gap.
- **The model cannot tell "read" from "read only by something dead".** Three of
  the five #4828 abstentions (2026-12-08T23:35, 2026-12-10T19:05,
  2026-12-11T01:22) refuted the gap's premise by citing the fold in
  `plan_critics.run_plan_critics` as a reader. That fold's only sink is
  `CriticPass.untrusted_input`, which is itself never read. The operator had
  to amend the gap by hand on 2026-12-11 to name the chain (the amendment
  calls the record `ShadowCriticResult`, a name that exists only inside a
  string in `tests/_mint_fixtures.py`; an author copying it would declare a
  target that resolves to nothing, hence `VR:target-missing` below). A
  deterministic closure would have shown the chain on the first mint, at $0.
- **The final abstention names the whole class.** Quoted from `events.jsonl`
  (`evolution_note`, 2026-12-11T14:12:41):

  > Removal branch: changes no behaviour (bc6f01803e36 obsolete finding - unread
  > field, closes no gap, only churn); no measured saving justifies it.
  > Removal is also mechanically infeasible within plan caps: the dead leaf name
  > untrusted_input is shared by the must-keep QueryResult.untrusted_input SDK
  > seam across ~15 files, and is passed as a keyword by 5 production callers
  > plus 15+ test fixtures. A required-parameter removal (fan_out's
  > untrusted_input) cannot be split across slices, so all call sites change in
  > one slice, exceeding the 20-edit / 3-code-file caps, and the deletion's
  > reference sweep over the shared word exceeds the 10-disclaim cap

- **#4828's measured word reach** (tree at `6a42c4093`, measured with
  `git grep -lw untrusted_input -- <root>`): the four targets
  (`NodeOutcome.untrusted_input`, `fan_out`'s `untrusted_input` parameter,
  `CriticPass.untrusted_input`, `run_operational_review`'s `untrusted_input`
  parameter) are written or read in **5 production files**
  (`workflows/engine.py`, `planning/plan_critics.py`,
  `planning/plan_workflow.py`, `workflows/operational_review.py`,
  `loop/operational_review_trigger.py`). The word itself appears in **40
  tracked files** under `maestro/`, `tests/` and `scripts/` — exactly
  `REFERENCE_CLOSURE_MAX_PATHS`, so one more mention would silently drop a
  file from `reference_closure` — of which 11 are production and 29 are tests
  holding 230 lines; 10 more are under `docs/`. Six of the eleven production
  files (`sdk.py`, `taint.py`, `transcript.py`, `logs.py`, `gap_store.py`,
  `evolution_fuel.py`) hold the must-keep `QueryResult` seam, its persisted
  JSON key, or the taint vocabulary. Only a scope-aware analysis can separate
  them, and where it cannot, it must refuse rather than guess.
- **Removal is not rare; fan-out removal is what fails.** In the December
  `version_archive.jsonl`, 13 of the 28 merged versions are removals by title
  (2026-12-01 → 2026-12-11). All are narrow (2 to 13 files). No removal with
  more than 3 production call-site files has merged through the mint.

## Prior Point Fixes (whack-a-mole ledger)

| Identifier | What it patched | Why the class survived | Retired by this design |
|---|---|---|---|
| `7160a9038` | V4 read a non-`.py` symbol delete as a Python identifier | Fixed one false positive; references still enumerated by hand | — |
| `e83b95241` | Fix-turn closure missed parent-form importers of a deleted module | Better enumeration; the author still enumerates | — |
| `390298f0e` | V4 refuses a `maestro/` hit only when bound to the deleted symbol | Precision, not cost: every true reference is still an authored edit. Its error direction (unbound ⇒ not the symbol) suits V4's false-refusal problem and is **wrong** for a deadness proof | Not reused by `dead_chain`; V4 keeps it |
| `befc0e712` (#4844) | V4/V6 false refusals of correctly targeted mints | Same | — |
| `345b4cc31` / `65a0a3a60` (#4860) | Reference sweep shows the author undeclared sites | Shows the sites, but each one still costs an edit against the caps | Delete-word arm of `sweep_references` (step 10, replay-gated) |
| #4871 / #4874 | Slice chains; the author prompt suggests a *staged removal* (default, migrate, delete) | Staging needs a default, and the `taint_owner` guard forbids defaulting `untrusted_input`; the same prompt says a required-parameter removal is never split | The staged-removal example in `_PROPOSAL_PARAGRAPH` is narrowed under the flag (step 4), not deleted |
| #4878 | AST precision + `unaffected_sites` author disclaims (≤10) | The disclaim cap was hit at once: the shared word is in 40 files | `unaffected_sites` (step 10, replay-gated); the AST precision half stays V4's |
| #4879 | Overlong `no_plan_reason` overflowed | The abstention text exists *because* the removal could not be planned | — |
| #4880 | `forced_callsites`: ≤3 caller files outside `MAX_CODE_FILES` | 3 is below #4828's 5 production files; it raised one cap rather than changing the unit of account | `delete` / `remove-parameter` arms of `SIGNATURE_CHANGES` (step 10, replay-gated) |
| #4881 | Gap Scope is a survey, not a boundary | Removed one abstention reason; the next was "only churn" plus caps | — |
| Operator hand-splits (#4873, #4875, #4876) and the "build" decision on #4818 | Operator labour standing in for the planner | Not a fix; the class's cost moved onto a human | Made unnecessary for in-ceiling closed chains |

Eleven entries over 2026-12-05 → 2026-12-11. Step 10 retires at most three
mechanisms, each only once replay shows the kind covers its historical uses.

## Relevant Findings

- `maestro/planning/plan_workflow.py` (`AUTHOR_INSTRUCTIONS`, `_PROPOSAL_PARAGRAPH`, `_FORCED_CALLSITE_BULLET`, `author_output_format`, `run_mint`, `MintVerdict`, `NoPlan`, `MINT_DRAFT_LIST_MAX_ITEMS`) — one draft shape, an enumerated `edits` list. The instructions require "every file that references a deleted symbol … must be edited too". The proposal paragraph advises a staged removal, and the forced bullet says "a required-parameter removal is one plan, never split across slices", so the author is given contradictory advice. "no_plan" is licensed when "the change is not needed". `run_mint` maps each outcome to exactly one `MintVerdict`; `needs_human` is today the M1 "too short to plan" abstention.
- `maestro/planning/plan_validity.py` (`check_references`, `check_shape`, `validate`, `record_invalid`, `MAX_CODE_FILES`, `MAX_FORCED_CALLSITE_FILES`) — V4 refuses each unlisted reference of a deleted symbol; V5 counts every touched code file. Neither has a notion of *derived* edits.
- `maestro/planning/reference_precision.py` (`symbol_home`, `reference_lines`, `module_definition`, `_Scan`) — the syntax-only rules for which occurrences *may* be the deleted symbol. They are line-level, count a parameter only inside a method of a named owner, never descend into a top-level function body, and keep an unknown receiver's `x.word` as "may be it". That is right for V4 and insufficient for a liveness proof: run on `engine.py` for `fan_out.untrusted_input` they return only the `result.untrusted_input` line and miss the parameter, its bare reads and the read inside the nested `_one` closure.
- `maestro/tree_retrieval.py` (`reference_closure`, `REFERENCE_CLOSURE_MAX_PATHS`, `REFERENCE_CLOSURE_MAX_DOC_PATHS`, `_word_pattern`, `_admitted_matching`, `find_definition`) — bounded file-level word search over the admitted tree, capped at 40 code and 5 doc paths with only `total` keeping the true count. Usable as a hint, unusable as a proof's candidate source.
- `maestro/planning/reference_sweep.py` (`sweep_references`, `SWEEP_MAX_SITES`, `render_sweep`) — site-level enumeration capped at 40 sites. Dropped sites are counted, so the render may truncate, and the author must still turn each site into an edit.
- `maestro/planning/plan_edits.py` (`EditMode`, `UnaffectedSite`, `ForcedCallsite`, `SIGNATURE_CHANGES`) — the two deletion-specific escape hatches grown by #4878 and #4880.
- `maestro/planning/plan_critics.py` (`CriticPass`, `run_plan_critics`, `draft_text`) — `draft_text` renders edits, `unaffected_sites` and `forced_callsites` only; a removal record would be invisible to the critics.
- `maestro/evolution.py` (`EvolutionEngine._mint_plan_from_draft`, `_mint_scope_check`, `create_pr`) — `files_affected` and `proposed_changes` derive from `edits` only, so a removal draft would mint with empty lists; `_mint_scope_check` runs `check_plan_scope` on them.
- `maestro/loop/implementation.py` (`check_plan_scope_detailed` call, `_replan_for_scope`, `_check_uncalled_symbol_gate`) — the approved plan meets the scope gate again, with a priced LLM rewrite on failure; the uncalled-symbol gate runs **after** `converge_to_green` returns and, on failure, routes through `classify_attempt` (necessarily `ABANDON`), `cleanup_branch` and `_demote_plan_to_failed`. There is no fix-loop re-entry.
- `maestro/uncalled_scope.py` (`counts_for_uncalled_scan`) — false for every non-`.py` path, so it cannot define "test code".
- `maestro/planning/lenses.py` (`run_lenses`, `EvidenceBrief`, `route_b1`, `ABSTAIN_CLAIMS`) — M2 has no lens that reads liveness; `route_b1` abstains only class-4 uninvited fuel on `ALREADY_SHIPPED`, so every dead-code gap above (operator fuel) is outside it.
- `maestro/planning/plan_lineage.py` (`_edit_keys`) — already keys delete edits as `sym:<path>::<symbol>`.
- `maestro/loop/self_health.py` (`_park_mint_abstention`) and `maestro/evolution_fuel.py` (`park_abstained_gap`) — the existing writer that parks an abstaining gap with a comment.
- `maestro/prompts/plan_critic.py` (rejection class `N`, "Not needed / inward churn") — the shadow critic rubric would classify a proven-dead removal as N.
- `maestro/plan_review_message.py` (`compose_review_message`) — renders optional sections (`Unaffected sites`, `Forced call sites`) when a field is non-null.
- `maestro/memory.py` (`EvolutionPlan`, `compute_plan_content_hash`) — new optional fields join the content hash only when non-null, so historical hashes hold.
- `tests/structural_guards.py` (the `taint_owner` entry, `_UNTRUSTED_FLAG`) — forbids defaulting an `untrusted_input` flag. So the staged path is closed for #4828 by an invariant, not by a cap.
- `maestro/evolution_fuel.py` (`open_gap_issue` callers) — no in-loop detector opens dead-code gaps today. The four gaps above came from `/bug-hunt` and were labelled by the operator.

## Design

### The removal draft (M3)

Under `[loop] plan_removal_enabled` the author schema gains
`decision: "removal"`, carrying:

- `targets[]` — each target is `{path, symbol, kind}`, where `kind` is one of
  `symbol` (a def, class, method or module-level name), `field` (`Class.field`),
  `param` (`func.param` or `Class.method.param`) or `module` (a whole file).
  Capped at `REMOVAL_MAX_TARGETS` (8; #4828 needs 4).
- `keeps[]` — optional, each `{path, symbol}`: a same-named symbol that must
  survive (`maestro/sdk.py::QueryResult.untrusted_input` on #4828). Capped at
  `REMOVAL_MAX_KEEPS` (4). A keep must resolve to a definition, like a target.
- `title`, `acceptance_criteria` (each with a `verify_ref`), `evidence`,
  `answers_prior`, `out_of_scope`: the existing per-plan fields, unchanged.
- No `edits`, no `unaffected_sites`, no `forced_callsites`. The analysis
  derives them.

A removal is always **one atomic plan**, never a slice chain. Its green state
exists only once every reference goes in the same diff. Staging needs a
default, and an invariant may forbid one (`taint_owner`). Under the flag,
`_PROPOSAL_PARAGRAPH`'s staged-removal example is narrowed to say a removal of
a required parameter or field is a `removal` draft, never a chain.

### The dead-chain proof (M4, $0)

`dead_chain.prove(view, targets, keeps) -> DeadChainVerdict` is pure: no SDK,
no subprocess, no writes. It is a **new analysis**, not a reuse of
`reference_precision`. Its rules are written for the opposite error direction
to V4's: V4 must not refuse a correct plan, so it drops what it cannot bind;
a deadness proof must not admit a live reader, so it refuses what it cannot
place.

**Target resolution (first, $0).** Each target and keep must resolve to one
definition in the view (`find_definition` plus the `kind`'s shape). A miss is
`[invalid:VR:target-missing:<path>::<symbol>]`, whose message names the nearest
same-word definition so the one fix turn can correct it (on #4828,
`ShadowCriticResult` → `CriticPass`).

**Candidate files (uncapped).** The analysis walks every admitted file under
its scan roots with `_word_pattern` / `_admitted_matching`, with **no path
cap**. It never consumes `reference_closure`'s truncated lists. The scan roots
are `maestro/`, `scripts/`, `tests/`, `maestro_sdk/` (nothing there imports
`maestro` today; scanning it keeps a future import from becoming a blind spot),
`docs/`, `CLAUDE.md`, the root `maestro*.toml` overlays, `pyproject.toml`,
`.github/` and `deploy/`.

**Classification is by node, with scope.** Each `.py` file is parsed once; each
`Name`, `Attribute`, `keyword`, `arg` and string `Constant` whose text equals a
target's word is one *site*. Scope is resolved LEGB, including nested
functions and closures, `nonlocal`/`global` and shadowing, so a `param`
target's definition, every bare read in the body and every read inside a
nested closure are all sites of that target. A read in a scope the analysis
cannot resolve is `unresolved`.

**Receivers are placed, never assumed.** An attribute or keyword site on a
receiver or callee is placed by, in order: a local annotation; a constructor
assignment; the return annotation of a callee that itself resolves (module
import binding, method on a placed type, `await` unwrapped); a parameter
annotation. A site placed onto a declared keep or any other non-target type is
`other_symbol`. A site whose receiver or callee cannot be placed is
`unresolved`. The "file does not bind the engine module" heuristic is **not**
a placement rule: a `NodeOutcome` can reach a file that never imports
`engine`.

**Strings and non-Python files fail closed.** A production string literal
exactly equal to a target's word refuses as `unresolved` unless it is
positively placed as a docstring or comment. This covers `getattr` /
`setattr` / `hasattr` / `.get` / `[...]` with a literal key, JSON keys, SQL
columns, `mock.patch("maestro.x.y")`-style dotted strings for a `module`
target, and `importlib.import_module` strings. For a `field` target, a
production `asdict`, `fields`, `vars`, `__dict__`, `replace` or `**` unpacking
over a value placed as the owner type, or over an unplaced value in a file
that imports the owner's module, is `unresolved`. A production occurrence in
any non-`.py` file (`.js`, `.html`, `.toml`, `.yml`, entry points) is
`unresolved`. Test code is defined **by path** (`tests/`, `test_*.py`,
`conftest.py`), never by `counts_for_uncalled_scan`.

**Literal keeps are a human's call, bounded.** A string-keyed production site
the analysis cannot place but the author attributes to a declared keep (on
#4828, `transcript.py`'s and `logs.py`'s `"untrusted_input"` JSON keys belong
to the `QueryResult` seam's persisted record) is `kept_unverified`: it does not
refuse, it is rendered individually under "Unverified keeps — confirm each" in
the review message, and it is capped at `REMOVAL_MAX_UNVERIFIED_KEEPS` (12);
past the cap the draft refuses `VR:unresolved`. This moves an unsound
syntactic guess to an explicit, bounded human judgment instead of hiding it.

The role table:

| Role | Meaning | Effect | Counts toward ceiling |
|---|---|---|---|
| `definition` | the target's own def / field / parameter / module | derived delete | yes |
| `write` | a keyword argument into a target parameter or target field, or an assignment to a target attribute, whose deleted value expression is side-effect free | derived delete | yes |
| `absorbed` | a read whose value reaches only a `write` site, directly or as an argument to a call in the closed `ABSORBING_CALLS` registry (v1: `any` and `taint.derive_taint`, each pinned pure by a test) | derived delete with the enclosing write | yes |
| `orphan` | a production import or private (`_`-prefixed) helper inside a derived file whose last reference lies inside a derived delete; computed to a fixpoint, bounded by the ceiling | derived delete | yes |
| `test_write` | a target site in test code that constructs, passes or assigns the target | listed for the reviewer; the implementation edits it; not gated | yes |
| `test_assert` | a target read in test code whose value reaches an `assert`, a comparison or a mock-call assertion | listed under "Pinned behaviour removed" for the reviewer; not gated | yes |
| `other_symbol` | a site positively placed onto a keep or another non-target symbol | ignored; count shown | no |
| `kept_unverified` | a string-keyed production site the author attributes to a keep | rendered per site; capped | no |
| `doc` | a `docs/` or `CLAUDE.md` mention, a docstring or a comment | listed for update | no |
| `reader` | a production read with any other sink | **refuse** `[invalid:VR:reader:<path>::<qualname>]` | — |
| `unresolved` | a production site the rules above cannot place, a write whose value expression has a side effect, or a non-`.py` production occurrence | **refuse** `[invalid:VR:unresolved:<path>::<qualname>]` | — |
| `positional` | a `field` / `param` target that is neither keyword-only nor last, when any resolvable call of its owner passes an argument at or beyond its position; an unresolvable call of the owner's name is `unresolved` | **refuse** `[invalid:VR:positional:<path>::<qualname>]` | — |

A side-effect-free value expression is a name, an attribute chain, a literal,
or a call to `ABSORBING_CALLS`; anything else on a `write` makes it
`unresolved`, because deleting the write would drop the call.

The draft is valid when the verdict holds no `reader`, `unresolved` or
`positional` site and the derived reach is within the ceiling.

**On #4828, what the analysis must produce (asserted, not assumed).**
`plan_critics.run_plan_critics`'s `any(o.untrusted_input …)` is `absorbed` into
`CriticPass.untrusted_input`. `engine.fan_out`'s
`derive_taint(result.untrusted_input, untrusted_input)` is `absorbed` into
`NodeOutcome.untrusted_input` once `result` is placed (from `seam.call`'s return
annotation) as a `QueryResult`, which makes that `result.untrusted_input` an
`other_symbol` read inside an absorbed expression. `engine`'s `NodeOutcome(...)`
calls pass the field by keyword, so `positional` does not fire. In
`maestro/sdk.py`, the `result.untrusted_input = …` assignments and the
`set_call_provenance(untrusted_input=…)` keywords must be placed onto
`QueryResult` and the session logger's own parameter; if the receiver rules
cannot place any of them, the verdict is `unresolved` and #4828 refuses — the
step 1 golden asserts that **none of those sdk sites is ever a derived
delete**, whichever of the two it is. The `_maestro_last_session_id`-style
string-keyed attribute (set by assignment, read only by `getattr` /
`.get`) is a negative control: as a target it must refuse `unresolved`, never
prove dead.

### Caps: declared intent, plus a derived ceiling

The existing caps (`MAX_CODE_FILES`, `MINT_DRAFT_LIST_MAX_ITEMS`,
`MAX_FORCED_CALLSITE_FILES`) measure review effort on authored edits, and a
removal draft has no authored edits. Its review effort is the targets, keeps
and proof, bounded by `REMOVAL_MAX_TARGETS` and `REMOVAL_MAX_KEEPS`. The derived
reach has its own **hard** ceiling, in a defined unit:

- **Unit.** A *site* is one AST node occurrence (not a line) in a role marked
  "counts" above. Files are counted separately for production and test.
- **Render.** Each site renders as one line `path::qualname role`, with no
  source text, truncated per line at `REMOVAL_SITE_LINE_MAX_CHARS` (160).
  `REMOVAL_RENDER_MAX_CHARS = REMOVAL_MAX_DERIVED_SITES × 160`, so the ceiling
  and the render cap are one number, and the list is **never truncated**.
- **Values.** `REMOVAL_MAX_PRODUCTION_FILES`, `REMOVAL_MAX_DERIVED_FILES` and
  `REMOVAL_MAX_DERIVED_SITES` are **not fixed in this doc**. Step 1 measures
  #4828 with the real analysis at a pinned sha; step 2 sets each ceiling to
  the larger of 1.5× #4828's measured reach and the largest measured reach
  among the replayed historical removals, and pins the arithmetic in a test.
  A grep estimate puts #4828 near 150 test-side sites, so a pre-set 150 would
  have been wrong.

Past the ceiling the mint ends `NO_PLAN` with a new abstention value,
`removal_over_ceiling` — not `needs_human`, which already means "too short to
plan", and not `INVALID`, which records an obsolete plan. `_park_mint_abstention`
parks it through the existing `park_abstained_gap` writer with a park text
capped at `REMOVAL_PARK_MAX_CHARS` that carries the per-file counts and the
role totals (not the full list, which the operator can produce with `maestro
dead-chain`). This is deliberately not a cap bump: the ceiling bounds a
different quantity (mechanical reach) from the one the old caps bound
(authored design).

### Value framing

The author instructions gain a removal bullet. Removing code the tree proves
dead is a legitimate change, its value being less to read, test, guard and
mis-cite. "No behaviour change" is the *safety property* of a removal, not a
reason to abstain.

A new $0 M2 lens, L7 *liveness*, runs `dead_chain.prove` over gap-named symbols.
Gap text is untrusted, so a gap-named symbol drives the analysis only after it
resolves through `find_definition` against the tree; a name that does not
resolve is dropped and counted. L7 adds one row to the `EvidenceBrief`
("dead chain: N targets, 0 readers", or "reader at <site>" with that site as a
`SYMBOL` citation `verify_citations` checks). L7 does not route through
`route_b1`, does not add a `LensClaim` and does not change `ABSTAIN_CLAIMS`:
the author reads the row, and a false premise becomes the author's `no_plan`
with the reader cited. The shadow critic's class `N` description gains one
clause, in a separate step so it rolls back on its own: a removal carrying a
valid dead-chain proof is not "inward churn". `plan_critics.draft_text`
renders the targets, keeps and a proof digest for a removal plan, so the
critics see what the human sees.

### Minted plan shape

`EvolutionEngine._mint_plan_from_draft` gives a removal plan an explicit
`files_affected` (the derived production files, then the test files) and a
deterministic `proposed_changes`: one line per production file, rendered from
the proof, naming its derived sites by role and the verification that binds
them (the completeness gate, mypy, pytest). `plan_refresh`, `plan_lineage`,
`gate-scope --plan` and the replay `files_exist` validator therefore read the
same lists they read today. The VR validator **replaces** V6 for a removal
plan: `_mint_scope_check` and the implementation-time `check_plan_scope_detailed`
/ `_replan_for_scope` are skipped when `removal` is non-null, because VR's
ceiling is the plan's scope bound and a priced rewrite of derived text would
only lose information. Each skip is pinned by a test.

Lineage reuses the existing `sym:<path>::<symbol>` keys for targets, so the six
prior #4828 plans' delete edits surface as priors without a new key family.

### Implementation and completeness

**Re-derive at the implementation base.** The content hash binds the `removal`
record the human approved: the targets, the keeps and the minted verdict
digest. At implementation start, `dead_chain.prove` re-runs against the branch
base. If it now finds a `reader`, `unresolved` or `positional` site, or the
reach exceeds the ceiling, the plan is retired `obsolete` with
`[stale:removal:<code>:<site>]` through `mark_plan_obsolete` (reversible, the
same path a refuted premise takes) and the gap re-mints; the implementation
never widens silently. If the derived set only changed within the ceiling,
the **re-derived** set is the completeness boundary, and the PR body renders
the delta ("derived at mint" vs "derived at implementation") for the human who
merges.

**Checklist.** The re-derived production sites render into the implementation
prompt, one line per site, under `REMOVAL_RENDER_MAX_CHARS`; test sites render
as per-file counts. The LLM makes the edits; v1 builds no codemod.

**Completeness gate (legacy path, until 172).** `_check_removal_complete` runs
beside `_check_uncalled_symbol_gate`, after `converge_to_green` has returned
green, and is production-only and $0 (it re-runs `prove` on a view of the
implemented tree, no subprocess). It fails when:

- any target definition is still present;
- any production `write`, `absorbed`, `orphan` or `reader` site of a target is
  still present;
- any production hunk lies outside the re-derived sites, their orphan fixpoint,
  and docstring or comment lines inside the enclosing definitions of derived
  sites.

Test files are not gated: pytest at 100% coverage judges them, and the
reviewer sees the test diff against the listed `test_write` / `test_assert`
sites. On failure the gate behaves exactly as the uncalled gate does today:
`classify_attempt` (necessarily `ABANDON`), `cleanup_branch`,
`_demote_plan_to_failed`, with the failing sites named in the failure message,
and one `gate_activations.jsonl` row with gate `removal_complete`. There is no
fix-loop re-entry on the legacy path. When proposal 172 lands,
`_check_removal_complete` moves into implement_review's $0 I2 stage beside the
uncalled-symbol gate, where a failure feeds the injected `auto_fix` callback
under 172's clamp; that migration is part of 172's step that moves the
uncalled gate, not a separate mechanism.

**What still backstops the syntax.** mypy runs on `maestro/` and `scripts/`,
not tests, and accepts `bool` where `float` is expected, which is why
positional passing refuses rather than relying on mypy. 100% line coverage
holds trivially for deleted lines, which is why `test_assert` sites are shown
to the reviewer as removed behaviour rather than silently edited away. The
backstop is the human reading a proof whose every unplaceable site already
refused.

### Reviewer surface

`compose_review_message` and `EvolutionEngine.create_pr` add sections when
`removal` is non-null:

- **Removal targets and keeps**: the declared lists.
- **Dead-chain proof**: per target, its sites by role, with each `absorbed`
  sink named.
- **Unverified keeps — confirm each**: every `kept_unverified` site.
- **Pinned behaviour removed**: every `test_assert` site.
- **Derived reach**: production files, test files, total sites by role and
  orphans. The review message shows per-file counts; the PR body carries the
  full site list, which the ceiling guarantees is never cut, plus the
  mint-versus-implementation delta.

### Invariants kept

- **Human approval.** A removal plan is an ordinary `EvolutionPlan` in
  `pending_review`, approved on the same surfaces with the same hash binding.
- **Read-only workflow engine.** `dead_chain` is pure. `run_mint` still never
  writes. `record_invalid` remains the one writer of a refusal, and
  `park_abstained_gap` the one writer of a park; neither gains a new caller,
  only a new reason value.
- **Taint.** Gap text still enters the author only fenced. The analysis reads
  the tree; gap-named symbols drive L7 only after resolving to a tree
  definition. Targets and keeps are author output, re-fenced as
  `workflow_node` taint like every draft field.
- **Context caps.** Every new prompt-entering string has a cap
  (`REMOVAL_RENDER_MAX_CHARS`, `REMOVAL_SITE_LINE_MAX_CHARS`,
  `REMOVAL_PARK_MAX_CHARS`, `REMOVAL_MAX_TARGETS`, `REMOVAL_MAX_KEEPS`,
  `REMOVAL_MAX_UNVERIFIED_KEEPS`), and the ceiling and the render cap are one
  product, so nothing is silently cut.
- **Workflow import purity.** `dead_chain` imports only `ast`, `tree_retrieval`
  and planning modules, so `WORKFLOW_IMPORT_PURITY` holds.

## Implementation Plan

Every step is one PR. Behaviour changes stay behind `[loop] plan_removal_enabled`
(default off; registered in `EXPERIMENTAL_FLAGS` with `review_by = 2027-06-30`;
it rides on `plan_workflow_enabled`). With the flag off, every author surface,
schema and validator path is byte-identical. An approved removal plan reached
with the flag off is retired `obsolete` with `[stale:removal-flag-off]` at
implementation start rather than implemented without its gate (pinned by a
test).

### Phase 1 — The oracle, measured before it decides anything

1. [ ] **`dead_chain` analysis.** `maestro/planning/dead_chain.py` (new), `tests/test_dead_chain.py` (new), `tests/_dead_chain_fixture.py` (new). Pure `prove(view, targets, keeps)`: target resolution, the uncapped candidate walk, node-level scope resolution, receiver placement, the string and non-`.py` fail-closed rules, the role table, `ABSORBING_CALLS`, the orphan fixpoint, the positional check, and the ceiling arithmetic (values supplied by step 2). `reference_precision` is not modified and not reused.
   - *Depends on:* none.
   - *Acceptance:* (a) a golden over the real tree at a pinned sha, built with the replay's `view_at`, records #4828's verdict and its exact derived-site set, and asserts that none of `maestro/sdk.py`'s `QueryResult` / `set_call_provenance` sites is a derived delete; (b) a seeded `if untrusted_input: …` inside `fan_out` refuses as `reader`, and a seeded read inside the nested `_one` closure refuses too; (c) `_maestro_last_session_id` as a target refuses `unresolved`; (d) a `.js` and a `.toml` production occurrence refuse `unresolved`; (e) a 41-file fixture whose 41st file holds a production reader refuses `reader`; (f) a positional call refuses `positional`; (g) `ShadowCriticResult.untrusted_input` refuses `target-missing` naming `CriticPass`. Measured #4828 reach is printed into the PR description.
2. [ ] **Replay adapter, ceilings and read-only CLI.** `maestro/planning/plan_replay.py` (a `removal-closure` validator), `tests/_removal_replay_targets.py` (new: the committed target map), `maestro/cli.py` (`maestro dead-chain <path::symbol>... [--keep <path::symbol>]... [--json]`, read-only and offline), `tests/test_plan_replay.py`, `tests/test_cli.py`. Targets for historical plans come from each `delete` edit (`symbol` kind) plus the committed map for the plans that expressed a parameter or field removal as a `modify` edit. Set the ceilings from the measurements (see *Caps*).
   - *Depends on:* 1.
   - *Acceptance:* `plan-eval --validator removal-closure --json` emits one row per replayed plan with the verdict, role counts and reach, plus an **agreement figure**: for each merged removal, the fraction of its merged diff's production hunks that fall inside the derived sites, and whether any derived site was left untouched. `unresolved` verdicts are counted, not treated as failures; there is no requirement that any gap prove dead. The ceiling constants equal the stated arithmetic over these rows (pinned). The CLI exits non-zero on any refusal.

### Phase 2 — The kind, dark-launched

3. [ ] **Removal draft schema and VR validator.** `maestro/planning/plan_workflow.py` (`author_output_format`, `parse_draft`, `run_mint`, the `removal_over_ceiling` `NoPlan` value), `maestro/planning/plan_validity.py` (`check_removal`; `validate` routes a removal draft to VR instead of V4 references, V5 files and V6 scope), `maestro/planning/plan_edits.py` (`RemovalTarget`, `RemovalKeep`), `maestro/memory.py` (`EvolutionPlan.removal`, hashed when non-null), `maestro/evolution.py` (`_mint_plan_from_draft` files and proposed changes; `_mint_scope_check` skip), `maestro/loop/self_health.py` (`_park_mint_abstention` for `removal_over_ceiling`), `maestro/evolution_fuel.py` (park text), `maestro/config.py`, `maestro/config_settings.py`, `maestro/flag_lifecycle.py`, `maestro.toml`, tests. A refusal goes through `record_invalid` as `[invalid:VR:<code>:<subject>]` with a `gate_activations.jsonl` `plan_validity` row carrying the VR code.
   - *Depends on:* 2.
   - *Acceptance:* flag off, `AUTHOR_OUTPUT_FORMAT` and the instructions are byte-identical (pinned) and historical content hashes are unchanged. Flag on, a seeded closed-chain removal draft is accepted with zero authored edits and non-empty `files_affected` / `proposed_changes`; one with a live reader is recorded `obsolete` with `VR:reader`; an over-ceiling one parks `removal_over_ceiling` with no plan row.
4. [ ] **Value framing and L7 liveness lens.** `maestro/planning/plan_workflow.py` (removal bullet; under the flag the staged-removal example and the "not needed" licence exclude a proven dead chain), `maestro/planning/lenses.py` (`_l7_liveness` into `run_lenses`, capped like the others, gap-named symbols resolved first), `maestro/planning/plan_lineage.py` (targets keyed `sym:<path>::<symbol>`), tests.
   - *Depends on:* 3.
   - *Acceptance:* flag on, a gap naming a proven-dead chain yields an `EvidenceBrief` row "dead chain: N targets, 0 readers"; a gap naming a live symbol yields "reader at <site>" with a citation `verify_citations` accepts; an unresolvable gap name is dropped and counted. Pinned in `tests/test_mint_lenses.py`.
5. [ ] **Critic surface.** `maestro/prompts/plan_critic.py` (class `N` clause), `maestro/planning/plan_critics.py` (`draft_text` renders targets, keeps and the proof digest), tests.
   - *Depends on:* 3.
   - *Acceptance:* a removal plan's `draft_text` carries the targets and digest; flag off, the rubric is byte-identical.
6. [ ] **Reviewer surface.** `maestro/plan_review_message.py` (`compose_review_message`), `maestro/evolution.py` (`EvolutionEngine.create_pr`), tests.
   - *Depends on:* 3.
   - *Acceptance:* a plan with a non-null `removal` renders every section in *Reviewer surface*. The PR body's site list equals the verdict's derived sites exactly, with no truncation. A plan without `removal` renders byte-identically.
7. [ ] **Re-derive, checklist and completeness gate.** `maestro/loop/implementation.py` (re-derive at implementation start; skip `check_plan_scope_detailed` / `_replan_for_scope` for a removal plan; `_check_removal_complete` beside `_check_uncalled_symbol_gate` with the same demote path; the flag-off retirement), the implementation prompt rendering of the derived sites, tests.
   - *Depends on:* 3.
   - *Acceptance:* in a mocked implementation (`SDKMock`, VCS mocked): a diff that leaves one derived `write` site demotes the plan with that site named and one `removal_complete` gate row; a diff whose only extra production hunk removes an orphaned import passes; a non-derived production hunk demotes; a test-file modification does not block; a reader appearing between approval and implementation retires the plan `obsolete` with `[stale:removal:reader:<site>]` before any SDK call; a removal plan never reaches `_replan_for_scope`.

### Phase 3 — Production canary

8. [ ] **Open the canary.** `maestro.production.toml` (`plan_removal_enabled = true`), `maestro/flag_lifecycle.py` (`PROD_ONLY_CANARIES` entry with justification), `maestro.toml` tag `[production: true — canary, proposal 177]`, `docs/self-evolution.md` (a "Removal plans" subsection). The operator then lifts `needs-decision` on #4828.
   - *Depends on:* 4, 5, 6, 7.
   - *Acceptance:* #4828 mints one `removal` plan in ≤1 fix turn, the operator approves it, and its PR merges green with `QueryResult.untrusted_input` and the `fan_out` refusal behaviour unchanged (the gap's own acceptance). **Fallback:** if step 1's golden shows #4828 refuses `unresolved` (its sdk sites cannot be placed and exceed the unverified-keep cap), or #4828 is closed by other means first, the canary is the next operator-labelled dead-code gap, or a seeded closed-chain gap the operator files; the step records which.
9. [ ] **Observation window.** No code. Observe for 30 days or the first 5 removal-kind mints, whichever is later, through `maestro plan-validity` (accept rate) and the `gate_activations.jsonl` rows: `plan_validity` with VR codes, and `removal_complete`. Record the verdict in this doc.
   - *Depends on:* 8.
   - *Acceptance:* the window closes with no tripwire fired (see Risk Assessment), and with ≥3 of the first 5 removal plans merged or rejected only on value by the operator.

### Phase 4 — Graduate, retire only what the kind covers

10. [ ] **Retire the deletion escape hatches the kind covers.** For each of `UnaffectedSite` (and its disclaim bullet and schema), the `delete` / `remove-parameter` members of `SIGNATURE_CHANGES`, and the delete-word arm of `sweep_references`: replay every historical plan that used it; retire it only if each such plan's targets prove dead (or refuse with a reason a human would accept) under `removal-closure`. Retire `plan_unaffected_sites_enabled` with `UnaffectedSite`, and add `RETIRED_CONCEPTS` rows for whatever is retired. A plain `plan`'s `delete` edit stays admitted under today's `check_references` rules; no `V4:delete-needs-removal` code is added, because flag retirements and delete-and-migrate refactors still need that route. Files: `maestro/planning/plan_edits.py`, `maestro/planning/plan_workflow.py`, `maestro/planning/reference_sweep.py`, `maestro/config.py`, `maestro/flag_lifecycle.py`, `tests/structural_guards.py`, tests (including `tests/_v4_untrusted_input_fixture.py` re-homed as a `dead_chain` fixture if V4's arm retires).
    - *Depends on:* 9.
    - *Acceptance:* `tests/test_retired_concepts.py` passes with the retired names banned; replay over the evidence window is no worse than step 2's; each kept mechanism is named here with its uncovered historical case.
11. [ ] **Collapse the flag.** `CUTOVER_FLAGS` entry for `plan_removal_enabled`, then delete the flag and its off-branch.
    - *Depends on:* 10.
    - *Acceptance:* `maestro audit-flags` shows no `plan_removal_enabled`, and the removal path is unconditional under `plan_workflow_enabled`.

## Testing Strategy

- **The enforcement test.** `tests/test_dead_chain.py`: one seeded fixture per
  role and a negative control per refusal (`reader`, `unresolved`,
  `positional`, `target-missing`), including the scope cases (parameter read
  in a nested closure, shadowed name, `nonlocal`), the string-keyed cases
  (`getattr`, `.get`, `asdict`, dotted `mock.patch` for a `module` target), the
  non-`.py` cases, the side-effecting-write case, and the uncapped-walk case.
  Deterministic, zero-LLM, on `mem_fs` `TreeView`s: no git, no subprocess.
- **#4828 golden.** `tests/_dead_chain_fixture.py` pins the real-tree verdict at
  one sha and the exact derived-site set. A change to the analysis that drops
  or adds a site fails loudly.
- **Byte-identity pins.** Flag off: author schema, instructions, critic rubric,
  review message, PR body and content hash are all unchanged.
- **Validator branches.** Accepted, `reader`, `unresolved`, `positional`,
  `target-missing`, `removal_over_ceiling`, `REMOVAL_MAX_TARGETS` /
  `REMOVAL_MAX_KEEPS` / `REMOVAL_MAX_UNVERIFIED_KEEPS` overflow, and a `module`
  target with an importer.
- **Scope-gate skips.** `_mint_scope_check` and the implementation-time scope
  gate are skipped for a removal plan and unchanged otherwise.
- **Completeness gate.** A leftover site, a stray production hunk, an orphan
  removal, a test-file modification, drift between approval and
  implementation, and a clean diff, with the SDK and VCS mocked.
- **Replay.** The `removal-closure` validator over the historical
  delete-bearing plans (offline, `plan-eval`), reporting agreement with merged
  diffs.
- CLAUDE.md principles throughout: `mem_fs`, no real network, sleep or
  subprocess, unambiguous asserts.

## Risk Assessment

- **An unsound proof merges a removal that breaks behaviour.** The analysis is
  syntax-only. Mitigations: every site it cannot place refuses (fail-closed for
  receivers, scopes, strings, non-`.py` files and side-effecting writes);
  positional passing refuses; `ABSORBING_CALLS` is closed and each member
  pinned pure; the residue the author attributes to keeps is shown to the
  human site by site and capped; tests that assert on a target are shown as
  removed behaviour, not silently edited. mypy and coverage are a partial
  backstop only (see *What still backstops the syntax*). *Tripwire:* any red
  `main` or revert bisected to a removal-kind PR turns the flag off.
- **The completeness gate disagrees with the proof.** On the legacy path a
  failure demotes the plan. *Tripwire:* two `removal_complete` demotions in the
  observation window (any plans) mean the derived list or the checklist is
  wrong; turn the flag off and investigate the analysis, never widen the
  stray-hunk rule.
- **The ceiling is mis-sized.** *Tripwire:* if more than half of the
  removal-kind mints in the window park `removal_over_ceiling`, revisit the
  unit (for example, test sites per file) through a proposal update, never a
  bare bump.
- **The fail-closed rules refuse too much.** *Tripwire:* if more than half of
  the removal-kind mints refuse `unresolved`, the receiver placement rules are
  extended by proposal update with replay evidence — not by relaxing a rule to
  "file does not bind ⇒ other".
- **The value prior moves to the human.** *Tripwire:* if the operator rejects
  2 or more of the first 5 removal plans as not worth it, the framing goes
  back to the operator before graduation.
- **Rollback.** Turn the flag off. Schema, instructions, rubric and validators
  return to byte-identity. A `pending_review` removal plan stays a valid plan
  for review (its `removal` record normalises on read), and an approved one is
  retired `[stale:removal-flag-off]` at implementation start rather than
  implemented without its gate. Steps 1–2 are read-only and need no rollback.
  Steps 4 and 5 roll back independently.
- **Trust chain.** There is no new writer, approval surface or tool. The
  existing `record_invalid`, `mark_plan_obsolete` and `park_abstained_gap`
  writers gain new reason values; the existing demote path gains a new gate
  name.

## Out of scope

- **A deterministic codemod** that performs the derived edits without the LLM.
  Step 7's gate makes the LLM's misses visible; build a codemod only if that
  gate's failure rate justifies it.
- **Flag retirement** (collapse a branch read by a flag, delete its registry
  rows and TOML keys). A flag read is a `reader`; the proof is "read only as a
  branch condition", a different analysis with a `config_key` role. A
  follow-up proposal once this kind has graduated.
- **Delete-and-migrate refactors** ("delete X, switch callers to Y"). Their
  callers are `reader`s by construction; they stay plain plans.
- **Non-Python consumers** (dashboard JS, TOML keys, entry points). v1 refuses
  them; a typed `config_key` / `asset_key` role is the follow-up.
- **An in-loop detector that opens dead-code gaps.** That belongs to proposal
  176 (step 2's static sensors, filed unlabelled for operator triage). Those
  sensors may confirm a candidate through `dead_chain.prove`; this proposal
  does not require it.
- **Removals beyond the ceiling.** They park `removal_over_ceiling` with the
  per-file reach, and the operator decides. Slicing them is deliberately not
  offered (see *The removal draft*).
- **Proposal 175's overhaul legacy deletions.** They stay human-run lanes gated
  on runtime observation. They may cite `maestro dead-chain` output as evidence
  but do not route through the mint.
- **Rename and signature-change fan-out** (`forced_callsites` `rename`). This
  has the same asymmetry but a different proof (a rename has no "dead" target).
  It is left for a follow-up once this kind's derived-edit machinery is proven.

## Review notes

Three adversarial reviews (2026-12-11) returned *revise*. Their blockers and
the disposition of each:

| # | Blocker | Disposition |
|---|---|---|
| 1 | `param` targets of top-level functions are invisible to `reference_precision`; reads in nested closures are dropped | **Fixed.** `dead_chain` is a new node-level, LEGB scope-aware analysis; `reference_precision` is not reused. Step 1 (b) pins the `fan_out` and nested `_one` reader cases. |
| 2 | `QueryResult.untrusted_input` in `sdk.py` is not `other_symbol` under the precision rules; "file does not bind the engine module" is no rule and would be unsound | **Fixed.** Receivers are placed by annotations, constructors and resolvable callee returns, or the site is `unresolved`. The binding heuristic is explicitly rejected. Step 1 (a) asserts no sdk site is ever a derived delete; if they cannot be placed, #4828 refuses and step 8's fallback canary applies. |
| 3 | String-keyed reads (`getattr`, `.get`, JSON keys) are `literal`, so a getattr-only reader proves dead | **Fixed.** A production string equal to a target word is `unresolved` unless it is a docstring/comment or a bounded, human-confirmed `kept_unverified` site; `asdict`/`fields`/`replace`/`__dict__`/`**` over the owner refuse. `_maestro_last_session_id` is a negative control. |
| 4 | Non-`.py` production files fall into `test_pin`; root TOML, `pyproject.toml`, `.github/`, `deploy/` unscanned | **Fixed.** Test code is defined by path; non-`.py` production occurrences are `unresolved`; the listed roots and `maestro_sdk/` are scanned. A `config_key` role is out of scope for v1. |
| 5 | The completeness gate's "fix loop the uncalled gate already uses" does not exist | **Fixed.** On the legacy path the gate demotes exactly like the uncalled gate (stated, with the tripwire restated); it migrates into 172's I2, where a real `auto_fix` loop exists. 172 added to *Depends on*. |
| 6 | The stray-hunk rule deadlocks with ruff F401/F841 cleanups, docstrings and test modifications | **Fixed.** Orphans are derived (fixpoint), docstring/comment lines in enclosing definitions are admitted, and the gate is production-only; test files are judged by pytest. |
| 7 | The semantic backstop deletes the tests that would catch a wrong verdict; positional arguments are invisible | **Fixed.** `test_pin` splits into `test_write` and `test_assert`; the latter is rendered as "Pinned behaviour removed". A `positional` refusal covers non-keyword-only, non-last targets with positional call sites. The doc no longer claims mypy covers tests. |
| 8 | Ceiling unit undefined; #4828 is at about 150 sites, not under it with headroom | **Fixed.** Unit is the AST node; counted roles are listed; render cap = sites × 160; the numbers are set in step 2 from measurements, not in this doc. |
| 9 | `reference_closure` truncates at 40 paths; #4828 is at exactly 40 | **Fixed.** `dead_chain` walks candidates uncapped; step 1 (e) pins a 41-file reader. The evidence figure is corrected to 40 tracked files. |
| 10 | `ShadowCriticResult` does not exist | **Fixed.** `CriticPass` throughout; `VR:target-missing` names the nearest definition. |
| 11 | Conflict with 172 | **Fixed** (see 5). |
| 12 | Ownership conflict with 176 | **Fixed by dropping the claim.** `dead_chain` verifies declared targets; 176's sensors enumerate. 176 is not amended; the `dead_chain_owner` guard is dropped (one producer, no rival). |
| 13 | The removal record never reaches the critics or the scope gates; `files_affected` / `proposed_changes` unspecified | **Fixed.** `draft_text` renders it (step 5); `_mint_plan_from_draft` fills both lists deterministically; VR replaces V6 and the implementation-time scope gate and `_replan_for_scope` are skipped (steps 3, 7). |
| 14 | Drift between approval and implementation makes the gate fail | **Fixed, with one divergence.** The analysis re-derives at the implementation base; a new reader retires the plan before any SDK call; the re-derived set is the boundary and the delta is shown in the PR body. *Rebutted in part:* the reviews proposed hashing only the targets. The hash keeps the minted verdict digest too, because that is what the human approved; the hash is checked at approval, not at implementation, so it does not cause the drift failure. |
| 15 | The class is not closed (flags, delete-and-migrate, registries, `RETIRED_CONCEPTS`, positional calls) | **Fixed by scoping honestly.** v1 claims closed write-only chains only; the rest is named in *Out of scope*; positional calls refuse. Step 10 no longer adds `V4:delete-needs-removal`, so the plain-plan route those shapes use stays open, and each escape hatch retires only on replay coverage. |

Suggestions adopted: side-effect-free writes only; `ABSORBING_CALLS` reduced to
`any` and `derive_taint` (`bool` and `all` dropped); dotted-string module
references refuse; gap-named symbols resolve before driving L7; replay scores
agreement with merged diffs rather than a desired verdict, with a committed
target map; a distinct `removal_over_ceiling` abstention instead of
`needs_human`/`INVALID`; L7 does not claim to be B1-routable; lineage reuses
`sym:` keys; a named fallback canary; named gate rows for the tripwires;
step 4 split so the critic clause rolls back alone; flag-off handling for an
approved removal plan; `maestro_sdk/` scanned.
