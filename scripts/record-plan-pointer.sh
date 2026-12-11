#!/usr/bin/env bash
# Record a plan as this folder's most-recent plan in the shared pointer file
# ~/.claude/last-plan-by-folder.json — the read-modify-write the plan-writing
# commands (/plan-proposal, /bug-fix, /backlog) used to restate in prose, now
# serialised under an flock so two lanes writing at once cannot lose an entry.
#
# Usage: scripts/record-plan-pointer.sh <abs-plan> [--cwd <abs-dir>]
#   <abs-plan>   absolute path of the plan file just written.
#   --cwd        working directory to key the entry on (default: $PWD).
#
# Shape: {"<abs cwd>": {"plan": "<abs plan>", "written_at": "YYYY-MM-DDTHH:MM:SSZ"}}
# Other keys are preserved. A missing file is treated as {}; a malformed file is
# copied to <file>.corrupt.<ts> with a warning, then treated as {}; when
# that copy fails, or the file cannot be read at all, nothing is written (exit 1). The write
# goes to <file>.tmp.<pid> and is moved into place with os.replace.
#
# Exit: 0 on success, 2 on a bad argument, 1 on an I/O failure (lock timeout,
# write error). Callers treat any failure as best-effort: warn and proceed.
set -uo pipefail

usage() {
    echo "record-plan-pointer: $1 (usage: scripts/record-plan-pointer.sh <abs-plan> [--cwd <abs-dir>])" >&2
    exit 2
}

plan=""
cwd="$PWD"
while [[ $# -gt 0 ]]; do
    case "$1" in
        --cwd)
            [[ $# -ge 2 ]] || usage "--cwd needs a value"
            cwd="$2"
            shift 2
            ;;
        --cwd=*) cwd="${1#--cwd=}"; shift ;;
        -*) usage "unknown argument '$1'" ;;
        *)
            [[ -z "$plan" ]] || usage "more than one plan path"
            plan="$1"
            shift
            ;;
    esac
done

[[ -n "$plan" ]] || usage "missing plan path"
[[ "$plan" == /* ]] || usage "plan path must be absolute"
[[ "$cwd" == /* ]] || usage "--cwd must be absolute"

pointer="$HOME/.claude/last-plan-by-folder.json"
mkdir -p "$(dirname "$pointer")" || { echo "record-plan-pointer: cannot create $(dirname "$pointer")" >&2; exit 1; }

command -v flock >/dev/null 2>&1 || { echo "record-plan-pointer: flock is not installed" >&2; exit 1; }
exec 9>"$pointer.lock" || { echo "record-plan-pointer: cannot open lock file" >&2; exit 1; }
if ! flock -w 10 9; then
    echo "record-plan-pointer: timed out waiting for $pointer.lock" >&2
    exit 1
fi

POINTER="$pointer" PLAN="$plan" CWD="$cwd" python3.14 -I - <<'PY'
import json
import os
import shutil
import sys
import time

path = os.environ["POINTER"]
data: dict = {}
try:
    with open(path, encoding="utf-8") as fh:
        loaded = json.load(fh)
    if not isinstance(loaded, dict):
        raise ValueError("pointer file is not a JSON object")
    data = loaded
except FileNotFoundError:
    data = {}
except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError are ValueErrors
    backup = f"{path}.corrupt.{time.time_ns()}.{os.getpid()}"
    try:
        shutil.copyfile(path, backup)
    except OSError as copy_exc:
        print(f"record-plan-pointer: malformed pointer file ({exc}) and backup failed ({copy_exc}); not overwriting", file=sys.stderr)
        sys.exit(1)
    print(f"record-plan-pointer: warning: malformed pointer file ({exc}); saved to {backup}", file=sys.stderr)
    data = {}
except OSError as exc:
    print(f"record-plan-pointer: cannot read pointer file: {exc}", file=sys.stderr)
    sys.exit(1)

data[os.environ["CWD"]] = {
    "plan": os.environ["PLAN"],
    "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
}
tmp = f"{path}.tmp.{os.getpid()}"
try:
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)
except OSError as exc:
    print(f"record-plan-pointer: write failed: {exc}", file=sys.stderr)
    try:
        os.remove(tmp)
    except FileNotFoundError:
        pass
    except OSError as rm_exc:
        print(f"record-plan-pointer: could not remove {tmp}: {rm_exc}", file=sys.stderr)
    sys.exit(1)
PY
