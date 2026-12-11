#!/usr/bin/env bash
# Land on a current `main` when it is provably safe — the shared "Switch to main
# if on a merged branch" block of the plan-family commands (/plan-proposal,
# /bug-fix, /update-proposals), ported verbatim from their prose so the switch
# rules never drift between copies.
#
# Usage (from anywhere in the repo): scripts/sync-main.sh [--dry-run] [--no-switch]
#   --dry-run    print the action that would run (`would:<action>`) and stop;
#                changes no git state (no fetch, no switch, no fast-forward).
#   --no-switch  never leave the current branch; still refresh when already on
#                a clean `main`.
#
# Output: exactly one stdout line —
#   sync-main: switched | switched:stale | refreshed | stayed:<reason> | would:<action>
# Exit: always 0, except a usage error (exit 2, with a `sync-main:` line on
# stderr). Warnings go to stderr.
#
# SAFETY — enforced here, not just asserted in prose:
#   * NEVER resets, deletes a branch, or forces anything: the only git-state
#     changes are `git switch main` and `git merge --ff-only origin/main`.
#   * NEVER acts on a dirty tree (`git status --porcelain` non-empty).
#   * A switch fires only when every commit on HEAD is already in main
#     (`git merge-base --is-ancestor HEAD origin/main`, or `HEAD main` on the
#     fetch fallback), so it can never discard work.
set -uo pipefail

dry_run=0
no_switch=0
for arg in "$@"; do
    case "$arg" in
        --dry-run) dry_run=1 ;;
        --no-switch) no_switch=1 ;;
        *)
            echo "sync-main: unknown argument '$arg' (usage: scripts/sync-main.sh [--dry-run] [--no-switch])" >&2
            exit 2
            ;;
    esac
done

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

warn() { echo "sync-main: warning: $*" >&2; }
say() { echo "sync-main: $*"; }

branch="$(git rev-parse --abbrev-ref HEAD 2>/dev/null)" || { say "stayed:not-a-repo"; exit 0; }

if [[ "$branch" == "HEAD" ]]; then
    warn "detached HEAD — no branch to evaluate"
    say "stayed:detached"
    exit 0
fi

if [[ -n "$(git status --porcelain)" ]]; then
    warn "uncommitted changes — switch and refresh skipped"
    say "stayed:dirty"
    exit 0
fi

if [[ "$dry_run" -eq 1 ]]; then
    # --dry-run changes no git state: report the intent against the local refs,
    # testing ancestry against origin/main when it exists (as a real run does).
    dry_base="main"
    git rev-parse --verify -q origin/main >/dev/null 2>&1 && dry_base="origin/main"
    if [[ "$branch" == "main" ]]; then
        say "would:refresh"
    elif [[ "$no_switch" -eq 1 ]]; then
        say "stayed:no-switch"
    elif git merge-base --is-ancestor HEAD "$dry_base" 2>/dev/null; then
        say "would:switch"
    else
        say "stayed:unmerged"
    fi
    exit 0
fi

if [[ "$branch" != "main" && "$no_switch" -eq 1 ]]; then
    say "stayed:no-switch"
    exit 0
fi

fetched=1
if ! "$script_dir/with-env.sh" --optional-token git fetch origin main >/dev/null 2>&1; then
    warn "fetch of origin/main failed — falling back to the local main ref"
    fetched=0
fi

if [[ "$branch" == "main" ]]; then
    if [[ "$fetched" -eq 0 ]]; then
        say "stayed:fetch-failed"
    elif git merge --ff-only origin/main >/dev/null 2>&1; then
        say "refreshed"
    else
        warn "local main has diverged from origin/main — not advanced"
        say "stayed:diverged"
    fi
    exit 0
fi

base="origin/main"
[[ "$fetched" -eq 0 ]] && base="main"
if ! git merge-base --is-ancestor HEAD "$base" 2>/dev/null; then
    warn "branch '$branch' carries unmerged work — staying"
    say "stayed:unmerged"
    exit 0
fi

if ! git switch main >/dev/null 2>&1; then
    warn "git switch main failed — staying on '$branch'"
    say "stayed:switch-failed"
    exit 0
fi
if [[ "$fetched" -eq 1 ]] && ! git merge --ff-only origin/main >/dev/null 2>&1; then
    warn "switched to main but it could not be fast-forwarded to origin/main"
    say "switched:stale"
    exit 0
fi
say "switched"
exit 0
