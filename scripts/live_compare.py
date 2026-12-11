#!/usr/bin/env python3.14
"""Compare a finished live-suite report with the recorded baselines.

Read-only and offline: it reads a ``report.json`` that ``scripts/live-check.sh``
already wrote (a human runs that script; agents never do), checks the report
against its ``report.json.sha256`` sidecar, and compares each scenario of the
requested tier with ``tests/live/scenarios/baselines.json``. Nothing is run,
spent or written.

Usage: scripts/live_compare.py REPORT [--tier S|B|A|all] [--baselines PATH]

Pass counts are compared as rates over each side's ``k``; ``NEW`` means
unbaselined: a scenario with no baseline yet is ``NEW`` when it passed and
``NEW-FAILED`` (which fails the run) when it did not. A report whose
``selected`` list records a ``MAESTRO_LIVE_ONLY`` run compares only the
baselines it selected, so a skipped scenario is not ``MISSING``. Prints one line per scenario, any context drift (including a
per-scenario k change), then a verdict line
``LIVE <tier>: MATCH | DEGRADED | INCOMPLETE | REGRESSED``. Exits 0 on MATCH,
1 on any other verdict, 2 on a usage or read error.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_BASELINES = REPO_ROOT / "tests" / "live" / "scenarios" / "baselines.json"
CONTEXT_FIELDS = ("model", "cli_version", "billing", "config_fingerprint")
# Worst first: the verdict is the worst status any scenario reached.
SEVERITY = ("REGRESSED", "INCOMPLETE", "DEGRADED", "MATCH")


def load_json(path: Path) -> dict[str, Any]:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError(f"expected a JSON object, got {type(loaded).__name__}")
        return loaded
    except (OSError, ValueError) as exc:
        # Exit 2, not the 1 a string ``SystemExit`` gives: callers tell a read
        # error (SKIP) from a negative verdict by the exit code.
        print(f"live_compare: cannot read {path}: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


def scenario_table(path: Path, document: Mapping[str, Any], key: str) -> dict[str, Any]:
    """``document[key]`` as a name -> scenario-dict table, or exit 2.

    A hand-edited or truncated file that is valid JSON but the wrong shape is
    a read error, not a verdict: an uncaught exception would exit 1, which
    callers read as a negative verdict.
    """
    table = document.get(key)
    if table is None:
        table = {}
    problem = None
    if not isinstance(table, dict):
        problem = f"{key!r} is a {type(table).__name__}, not an object"
    else:
        for name, entry in table.items():
            if not isinstance(entry, dict):
                problem = f"{key}[{name!r}] is a {type(entry).__name__}, not an object"
            else:
                bad = [field for field in ("passes", "k") if field in entry
                       and (not isinstance(entry[field], int) or isinstance(entry[field], bool))]
                if bad:
                    problem = f"{key}[{name!r}].{bad[0]} is not an integer"
            if problem:
                break
    if problem:
        print(f"live_compare: cannot read {path}: {problem}", file=sys.stderr)
        raise SystemExit(2)
    return table


def object_field(path: Path, document: Mapping[str, Any], key: str) -> dict[str, Any]:
    """``document[key]`` as an object (absent reads as empty), or exit 2."""
    value = document.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        print(f"live_compare: cannot read {path}: {key!r} is a {type(value).__name__}, "
              "not an object", file=sys.stderr)
        raise SystemExit(2)
    return value


def hash_ok(report: Path) -> bool:
    """True iff the report's bytes match the digest its sidecar records."""
    sidecar = report.with_name(report.name + ".sha256")
    try:
        recorded = sidecar.read_text(encoding="utf-8").split()[0]
    except (OSError, IndexError):
        return False
    actual = hashlib.sha256(report.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    return recorded == actual


def compare_scenario(base: Mapping[str, Any] | None, got: Mapping[str, Any] | None) -> str:
    """One scenario's status: NEW, NEW-FAILED, MISSING, REGRESSED, DEGRADED or MATCH."""
    if base is None:
        # No baseline yet, but a failure (including a budget stop, recorded as
        # ``passed: False``) is still a failure, never a match.
        return "NEW" if got is not None and got.get("passed") else "NEW-FAILED"
    if got is None:
        return "MISSING"
    if base.get("passed") and not got.get("passed"):
        return "REGRESSED"
    # Compare pass *rates* (cross-multiplied): ``live-check.sh --k N`` changes
    # the sample count, so raw counts would read a 1/1 run as worse than 3/3
    # and a 3/5 run as equal to it. Without both k values, fall back to counts.
    got_passes, base_passes = int(got.get("passes") or 0), int(base.get("passes") or 0)
    got_k, base_k = int(got.get("k") or 0), int(base.get("k") or 0)
    if got_k and base_k:
        worse = got_passes * base_k < base_passes * got_k
    else:
        worse = got_passes < base_passes
    if worse:
        return "DEGRADED"
    return "MATCH"


def context_drift(run: Mapping[str, Any], report: Mapping[str, Any]) -> list[str]:
    """Run-context differences that make the comparison less like-for-like."""
    drift = [f"{name}: baseline {run.get(name)!r} -> report {report.get(name)!r}"
             for name in CONTEXT_FIELDS if run.get(name) != report.get(name)]
    if str(report.get("git_dirty")) == "1":
        drift.append("git_dirty: the report ran on a dirty tree")
    if not (report.get("production_cost") or {}).get("production_cost_unchanged", False):
        drift.append("production_cost: the run changed (or could not prove unchanged) "
                     "production cost samples")
    return drift


def verdict(statuses: Mapping[str, str], hash_valid: bool) -> str:
    if not hash_valid:
        return "REGRESSED"
    folded = {"MISSING": "INCOMPLETE", "NEW": "MATCH", "NEW-FAILED": "REGRESSED"}
    reached = {folded.get(status, status) for status in statuses.values()} or {"INCOMPLETE"}
    return next(level for level in SEVERITY if level in reached)


def selection_field(path: Path, document: Mapping[str, Any]) -> list[str] | None:
    """``document["selected"]`` as a list of ids (absent or null is no selection), or exit 2."""
    value = document.get("selected")
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        print(f"live_compare: cannot read {path}: 'selected' is not a list of strings",
              file=sys.stderr)
        raise SystemExit(2)
    return value


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="live_compare")
    parser.add_argument("report", type=Path)
    parser.add_argument("--tier", choices=["S", "B", "A", "all"], default="all")
    parser.add_argument("--baselines", type=Path, default=DEFAULT_BASELINES)
    args = parser.parse_args(argv)

    report = load_json(args.report)
    recorded = load_json(args.baselines)
    baselines = scenario_table(args.baselines, recorded, "baselines")
    scenarios = scenario_table(args.report, report, "scenarios")
    run = object_field(args.baselines, recorded, "run")
    object_field(args.report, report, "production_cost")
    selected = selection_field(args.report, report)
    if selected is not None:
        baselines = {n: e for n, e in baselines.items() if n in selected}

    def in_tier(entry: Mapping[str, Any]) -> bool:
        # A tierless entry (an older budget stop recorded before its scenario
        # ran) is kept in every tier: a false red beats a hidden failure.
        return args.tier == "all" or entry.get("tier") in (None, args.tier)

    names = sorted({n for n, e in baselines.items() if in_tier(e)}
                   | {n for n, e in scenarios.items() if in_tier(e)})
    statuses = {name: compare_scenario(baselines.get(name), scenarios.get(name))
                for name in names}
    hash_valid = hash_ok(args.report)

    print(f"report: {args.report}  (sha256 {'ok' if hash_valid else 'MISMATCH or missing'})")
    if selected is not None:
        print(f"selection: {', '.join(selected) or '(empty)'}")
    for name in names:
        base, got = baselines.get(name) or {}, scenarios.get(name) or {}
        print(f"  {statuses[name]:<9} {name}: passes {got.get('passes', '-')}/{got.get('k', '-')}"
              f" (baseline {base.get('passes', '-')}/{base.get('k', '-')}),"
              f" retries {got.get('retries', '-')}, rerun {got.get('rerun', '-')},"
              f" usd {got.get('usd', '-')}")
    drift = context_drift(run, report)
    for name in names:
        base_k = (baselines.get(name) or {}).get("k")
        got_k = (scenarios.get(name) or {}).get("k")
        if base_k is not None and got_k is not None and base_k != got_k:
            drift.append(f"{name}: k baseline {base_k} -> report {got_k}")
    for line in drift:
        print(f"  drift: {line}")
    result = verdict(statuses, hash_valid)
    print(f"LIVE {args.tier}: {result}")
    return 0 if result == "MATCH" else 1


if __name__ == "__main__":
    raise SystemExit(main())
