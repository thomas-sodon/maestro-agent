Give me a blunt, read-only account of what Maestro has actually been spending its time and money on.

This is a read-only forensic report over the **running loop's** persisted ledgers — no git mutations, no SDK calls, no code-host calls, no edits. It answers one question: for the requested window, where did the iterations, the dollars, and the wall-clock go, and what — if anything — came out the other end.

`$ARGUMENTS` is optional:
- A window: `24h` (default), `7d`, `90m`, `2w`, or `all`.
- `--data-dir <dir>` to point at a different state directory. The default comes from `$MAESTRO_DATA_DIR` when that is set in the environment, otherwise the live loop's `/home/maestro/maestro/data` (the checkout path in docs/vps-setup.md), falling back to `./data`. Each ledger is read hot tier plus its `Memory.archive()` cold sibling, so "all time" survives a dream-cycle rotation.
- `--top <n>` to widen the ranked tables (default 10).

The digest reads JSONL only. When `[paths] sqlite_state_enabled` has moved a ledger into `state.db`, the empty sidecar is flagged with a `!!` banner — carry that into the report as *unmeasured*, never as a measured zero.

Anything unrecognized: warn and use the defaults.

## Steps

1. **Run the digest.** `python3.14 scripts/wtf.py $ARGUMENTS` from the repo root. It prints the pulse, cost-by-caller, iterations, tasks, plan fates, gate/audit/deed firings, journal mix, and the current self-model. If it errors (missing data dir, unparseable window), surface the one-line message and stop — do not go rummaging through the ledgers by hand.

1b. **Compose the three report JSONs.** Run each from the repo root, passing the same `--data-dir` as step 1 when one was given (`python3.14 scripts/ledger_read.py --data-dir <dir> <subcommand> …`); without it, `scripts/ledger_read.py` reads `$MAESTRO_DATA_DIR`, else the live loop's `/home/maestro/maestro/data` (it has no `./data` fallback, so pass `--data-dir` whenever step 1 fell back). It runs this checkout's CLI against the live ledgers, admits only read-only report subcommands, and writes nothing. It exits 2 under the SQLite posture (`[paths] sqlite_state_enabled` on, or a `state.db` present), because the SQLite backends write on open; carry that into the report as *unmeasured*, like the digest's `!!` banner:
   ```
   python3.14 scripts/ledger_read.py cost-report --json --by-caller --days <window in whole days, at least 1; 3650 for all>
   python3.14 scripts/ledger_read.py plan-validity --json [--since <window start as YYYY-MM-DD; omit for all>]
   python3.14 scripts/ledger_read.py audit-flags --json
   ```
   Use them to cross-check and extend the digest rather than repeating it:
   - **`cost-report`** — `total_cost_usd` and `caller_spend` are the CLI's own aggregate over `usage.jsonl`. If its window spend and the digest's cost-sample total disagree by more than a few percent, say so and quote both: the two ledgers are written by different seams, and a gap between them is a finding.
   - **`plan-validity`** — the accept rate with its Wilson 80% interval, plan premise accuracy, re-mint rate and `$` per accepted plan. These are the headline output figures: put `usd_per_accepted_plan` next to the digest's plan fates.
   - **`audit-flags`** — flags past their `review_by` date (`overdue: true`) and flags with zero activations in the window. Name them under **Loops and stalls**: an overdue experimental flag nobody promoted or deleted is spend on machinery with no verdict.

   A subcommand that exits non-zero gets one line in the report naming it and its error; never fall back to reading the ledgers by hand.

2. **Add the two facts the ledgers can't see.** Cheap, read-only, and skip either with a noted reason if it fails.

   A PR is the loop's **own** iff its `headRefName` starts with `maestro/evolve/` — that prefix is the ownership test the loop itself applies (`vcs.py::get_open_evolution_pr_states`, called with that literal at every site). Filter on it, never on `--author @me`: the `GITHUB_TOKEN` is shared with the human-paced sessions, so `@me` resolves to whichever account holds the token and returns the *wrong* set — hand-authored `feat/*` PRs the loop cannot see, while omitting the `maestro/evolve/*` PRs it is actually working. `gh` supplies its own `--jq`; a system `jq` is not needed.

   - Open own PRs — how much of the "output" is still sitting unmerged:
     ```
     scripts/with-env.sh gh pr list --state open --limit 100 \
       --json number,title,headRefName,createdAt,isDraft,mergeStateStatus \
       --jq '[.[] | select(.headRefName | startswith("maestro/evolve/"))]'
     ```
   - Merged in window — filter to the window yourself:
     ```
     scripts/with-env.sh gh pr list --state merged --limit 60 \
       --json number,title,headRefName,mergedAt \
       --jq '[.[] | select(.headRefName | startswith("maestro/evolve/"))]'
     ```

   Report both counts as *owned*. If you also want the human-paced PRs for contrast, list them as a separate line and label them as such — they are not the loop's output and must never be folded into its spend-vs-landed ratio, nor read as loop rot when they go stale.

3. **Report.** Lead with the verdict, not the tables. Structure:
   - **One line up top:** what it spent (dollars, iterations, hours), what landed (merged PRs / merged plans) and `plan-validity`'s accept rate and `$` per accepted plan. If spend and output are wildly out of proportion, say so in plain words.
   - **Top consumers:** the three or four callers that ate the budget, with the share. Name what each one *is* (e.g. `auto_fix`/`self_review` = fixing and re-reviewing its own implementation attempts; `execute_step` = task work; `introspect`/`contemplate` = thinking about itself).
   - **Output:** plans minted vs. merged vs. killed, with the actual kill reasons quoted. All-time status breakdown for context — a rounding-error merge rate is the headline, not a footnote.
   - **Loops and stalls:** repeated audit findings, gates firing on the same thing, remediation churn, any `!!` line from the pulse section. This is where "spending its time" usually turns out to mean "re-litigating the same thing".
   - **What it thinks it's doing:** the open questions — against what the ledgers say it actually did.
   - **Close with a one-line answer** to the literal question, and at most three concrete things worth doing about it.

   Be direct and specific. Quote real numbers and real strings from the digest — no hedging, no filler, and no inventing a charitable explanation the data doesn't support. If the honest answer is that it burned $N re-reviewing its own rejected proposals, say exactly that.

## What this command does NOT do

- Does not modify any file, commit, push, or touch the running loop's state.
- Does not call the SDK, spend budget, or start/stop the loop or dashboard. The only CLI it runs is `scripts/ledger_read.py`'s read-only report subcommands.
- Does not fix anything it finds — it reports. Route follow-ups to `/plan`, `/bug-hunt`, or `/review-plan --all`.
