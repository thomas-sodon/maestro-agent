#!/usr/bin/env bash
# Print diagnostics when a CI pytest run stops producing output (issue #4725).
#
# Usage: pytest-stall-watchdog.sh <log> <dump-dir> [stall-seconds] [max-dumps] [poll-seconds]
#
# The quality job's parallel pytest run has hung at ~99% until the job timeout,
# leaving no trace of where it was stuck. Run in the background beside a pytest
# run that is tee'd into <log>. Once <log> has not changed for <stall-seconds>
# (default 300), this prints:
#   - the process tree with state, kernel wait channel (wchan), memory and age;
#   - system memory;
#   - every registered pytest process's Python stacks. tests/_stack_dump.py
#     registers a faulthandler dump on SIGUSR1 in the xdist controller and each
#     worker, writing to <dump-dir>/stacks-<role>-<pid>.txt. Only those pids are
#     signalled, after checking that each is still a live python process. An
#     unregistered process would be killed by SIGUSR1.
# While the log stays silent it dumps again every <stall-seconds>, at most
# <max-dumps> times (default 3). New output resets the count. It never writes to
# <log>, so its own output cannot look like progress. It only reports: it never
# kills or restarts pytest.
set -u

log="$1"
dump_dir="$2"
stall="${3:-300}"
max_dumps="${4:-3}"
poll="${5:-15}"

dumps=0
next_dump_at="$stall"

# Sleep in the background and wait on it, so the caller's kill ends this script
# at once instead of after the current sleep. The TERM trap also kills that
# sleep, so no orphan keeps the step's output pipe open. nap_pid is cleared once
# the sleep is reaped, so a TERM outside nap never kills a reused pid.
nap_pid=""
nap() {
  sleep "$1" &
  nap_pid=$!
  wait "$nap_pid"; nap_pid=""
}
trap 'if [[ -n "$nap_pid" ]]; then kill "$nap_pid" 2>/dev/null; fi; exit 0' TERM

dump_stacks() {
  local file pid
  for file in "$dump_dir"/stacks-*.txt; do
    [[ -e "$file" ]] || continue
    pid="${file##*-}"
    pid="${pid%.txt}"
    [[ "$pid" =~ ^[0-9]+$ ]] || continue
    if [[ -r "/proc/$pid/cmdline" ]] && tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q python; then
      kill -USR1 "$pid" 2>/dev/null || true
    fi
  done
  # faulthandler writes from a C signal handler; give every process a moment.
  nap 3
  for file in "$dump_dir"/stacks-*.txt; do
    [[ -s "$file" ]] || continue
    echo "::group::Python stacks: $(basename "$file")"
    cat "$file"
    echo "::endgroup::"
    # Opened for append by the writer, so truncating leaves no gap for the next dump.
    : >"$file"
  done
}

while ((dumps < max_dumps)); do
  nap "$poll"
  [[ -f "$log" ]] || continue
  idle=$(($(date +%s) - $(stat -c %Y "$log")))
  if ((idle < stall)); then
    next_dump_at="$stall"
    dumps=0
    continue
  fi
  ((idle >= next_dump_at)) || continue
  dumps=$((dumps + 1))
  next_dump_at=$((next_dump_at + stall))
  echo "::warning title=pytest stalled::no pytest output for ${idle}s; dumping process state and stacks (${dumps}/${max_dumps}, issue #4725)"
  echo "::group::Process tree"
  ps -eo pid,ppid,stat,wchan:32,rss,pcpu,etime,args --forest
  echo "::endgroup::"
  echo "::group::Memory"
  free -m
  echo "::endgroup::"
  dump_stacks
done
