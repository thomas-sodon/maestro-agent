#!/usr/bin/env bash
# Run the opt-in live LLM suite (tests/live, proposal 160) and verify its report.
#
# HUMAN-RUN ONLY. Agents never run this script: it spends real money against
# the production default model. It is a deliberate act at a phase gate.
#
# Usage: MAESTRO_LIVE_LLM=1 scripts/live-check.sh [--tier S|B|A|all] [--only IDS] [--k N] [--budget USD]
#   --only IDS  comma-separated scenario ids or prefixes (e.g. S4,A4), exported as MAESTRO_LIVE_ONLY
#   MAESTRO_LIVE_PRODUCTION_DATA  production data dir whose cost_samples.jsonl must
#                                 stay unchanged (default: $HOME/maestro/data)
set -euo pipefail

if [[ -n "${CI:-}" || -n "${GITHUB_ACTIONS:-}" ]]; then
    echo "live-check: refused under CI" >&2
    exit 2
fi
if [[ "${MAESTRO_LIVE_LLM:-}" != "1" ]]; then
    echo "live-check: refused; export MAESTRO_LIVE_LLM=1 to opt in (human-run only)" >&2
    exit 2
fi

tier="all"
k=""
only=""
budget="15"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --tier|--k|--budget|--only)
            if [[ $# -lt 2 ]]; then
                echo "live-check: $1 needs a value" >&2
                exit 2
            fi ;;
    esac
    case "$1" in
        --tier) tier="$2"; shift 2 ;;
        --k) k="$2"; shift 2 ;;
        --budget) budget="$2"; shift 2 ;;
        --only) only="$2"; shift 2 ;;
        *) echo "live-check: unknown argument: $1" >&2; exit 2 ;;
    esac
done
case "$tier" in S|B|A|all) ;; *) echo "live-check: --tier must be S, B, A or all" >&2; exit 2 ;; esac

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
export MAESTRO_LIVE_TIER="$tier"
export MAESTRO_LIVE_BUDGET_USD="$budget"
[[ -n "$k" ]] && export MAESTRO_LIVE_K="$k"
[[ -n "$only" ]] && export MAESTRO_LIVE_ONLY="$only"
export MAESTRO_LIVE_PRODUCTION_DATA="${MAESTRO_LIVE_PRODUCTION_DATA:-$HOME/maestro/data}"
export MAESTRO_LIVE_GIT_SHA="$(git rev-parse HEAD)"
# The code that runs is the working tree, while the sha and the fixture repo
# (git archive HEAD) describe HEAD: refuse a dirty tree unless the operator
# opts in, and stamp the flag into the report either way. Untracked files
# count: the suite globs scenario JSON (and imports modules) from the working
# tree, so an untracked draft would run under a sha that does not contain it.
if [[ -n "$(git status --porcelain --untracked-files=all)" ]]; then
    if [[ "${MAESTRO_LIVE_ALLOW_DIRTY:-}" != "1" ]]; then
        echo "live-check: refused; working tree is dirty (MAESTRO_LIVE_ALLOW_DIRTY=1 to override)" >&2
        exit 2
    fi
    export MAESTRO_LIVE_GIT_DIRTY="1"
else
    export MAESTRO_LIVE_GIT_DIRTY="0"
fi
sdk_dir="$(python3.14 -c 'import claude_agent_sdk, os; print(os.path.dirname(claude_agent_sdk.__file__))')"
export MAESTRO_LIVE_CLI_VERSION="$("$sdk_dir/_bundled/claude" --version 2>/dev/null || echo unknown)"
export MAESTRO_LIVE_REPORT_DIR="$repo_root/artifacts/live/$stamp"

status=0
python3.14 -m pytest tests/live -m live --no-cov -p no:xdist -o timeout=900 -v || status=$?

if [[ -f "$MAESTRO_LIVE_REPORT_DIR/report.json.sha256" ]]; then
    (cd "$MAESTRO_LIVE_REPORT_DIR" && sha256sum -c report.json.sha256)
    echo "live-check: report $MAESTRO_LIVE_REPORT_DIR/report.json"
else
    echo "live-check: no report written" >&2
    [[ $status -eq 0 ]] && status=1
fi
exit "$status"
