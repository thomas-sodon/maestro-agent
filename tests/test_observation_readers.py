"""The closed, ``as_of``-cut observation-reader registry (proposal 166)."""

from __future__ import annotations

import ast
import copy
import dataclasses
import hashlib
import inspect
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType

import pytest

from maestro.audit_checks import GateActivation
from maestro.cost_tracking import CostSample
from maestro.memory import EvolutionPlan, RejectionRecord
from maestro.planning import observation_readers as obs
from maestro.planning.plan_corpus import HOST_CLOSED_PREFIX
from maestro.planning.plan_replay import wilson_interval
from maestro.planning.plan_status_history import PlanStatusChange
from maestro.planning.plan_validity_report import build_plan_validity_report

AS_OF = "2026-12-01T00:00:00Z"
AFTER = "2026-12-01T00:00:01Z"
BEFORE = "2026-11-30T00:00:00Z"
EARLY = "2026-11-01T00:00:00Z"

#: name -> (reader_version, sha256 over the docstring-stripped ``ast.dump`` of
#: the reader's FunctionDef and every same-module top-level def or assignment
#: it references, transitively — so ``_cut`` or ``_REFUSAL_GATES`` is pinned too).
#: Deliberately module-bounded: imported code a reader reaches
#: (``plan_status_history.status_as_of``, ``build_plan_validity_report``,
#: ``INVALID_ACTION`` / ``PLAN_VALIDITY_GATE``) is not hashed, so a change there
#: that shifts a reading needs a by-hand ``reader_version`` bump; the fixture
#: tests below are what catch such a drift.
_READER_PINS: dict[str, tuple[int, str]] = {
    "refusals_by_vtag": (
        1, "b2980a13f01f06810252fb38419fa1271bc89d86913ae81467ff0e1dc92bb49b",
    ),
    "plan_validity": (
        6, "6d30cd12934616a4235935d8b84764dc00f17df1629e1bea670e3fd20e37342b",
    ),
    "cost_by_caller": (
        1, "899461ea52b2091c7e915300abc0ad79d1749e356a34501460b221a2b1a7fbf8",
    ),
    "gate_rate": (
        1, "fc314e65596f9bd2f364fa603d06b8755ad23420b38667ad6429bc9740899513",
    ),
}


def _gate(gate: str, action: str, ts: str, detail: str = "") -> GateActivation:
    return GateActivation(gate=gate, action=action, timestamp=ts, detail=detail)


def _plan(plan_id: str, created_at: str, **overrides: object) -> EvolutionPlan:
    fields: dict[str, object] = dict(
        plan_id=plan_id, title="t", category="capability", rationale="r",
        proposed_changes=["c"], files_affected=["maestro/x.py"],
        expected_impact="i", created_at=created_at,
    )
    fields.update(overrides)
    return EvolutionPlan(**fields)  # type: ignore[arg-type]


def _sample(caller: str, cost: float, ts: str) -> CostSample:
    return CostSample(
        timestamp=ts, cost_usd=cost, input_tokens=0, output_tokens=0,
        cache_read_tokens=0, cache_creation_tokens=0, caller=caller, duration_ms=0,
    )


def _rej(plan_id: str, ts: str) -> RejectionRecord:
    return RejectionRecord(
        plan_id=plan_id, title="t", category="capability", priority="capability",
        rejection_reason="r", timestamp=ts,
    )


def _history(ts: str) -> PlanStatusChange:
    return PlanStatusChange(
        timestamp=ts, plan_id="x", kind="refine",
        from_status="pending_review", to_status="pending_review",
    )


def _decision(plan_id: str, ts: str, to_status: str) -> PlanStatusChange:
    return PlanStatusChange(
        timestamp=ts, plan_id=plan_id, kind="status",
        from_status="pending_review", to_status=to_status,
    )


# -- T1 types ---------------------------------------------------------------


def test_value_types_are_frozen() -> None:
    reading = obs.Reading(1.0, 1, "usd")
    ref = obs.ReaderRef("cost_by_caller", {"caller": "x"}, 1)
    sources = obs.ReaderSources()
    with pytest.raises(dataclasses.FrozenInstanceError):
        reading.n = 2  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        ref.name = "y"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        sources.plans = ()  # type: ignore[misc]
    assert isinstance(ref.args, MappingProxyType)
    with pytest.raises(TypeError):
        ref.args["caller"] = "z"  # type: ignore[index]


def test_registry_is_read_only_and_well_formed() -> None:
    assert isinstance(obs.READER_REGISTRY, MappingProxyType)
    with pytest.raises(TypeError):
        obs.READER_REGISTRY["x"] = obs.READER_REGISTRY["gate_rate"]  # type: ignore[index]
    for entry in obs.READER_REGISTRY.values():
        assert type(entry.reader_version) is int
        assert all(isinstance(t, type) for t in entry.arg_types.values())
        assert callable(entry.reader)
        param = inspect.signature(entry.reader).parameters["as_of"]
        assert param.kind is inspect.Parameter.KEYWORD_ONLY
        assert param.default is inspect.Parameter.empty


# -- T2 purity ----------------------------------------------------------------

_ALLOWED_IMPORTS = frozenset({
    "__future__", "re", "collections", "collections.abc", "dataclasses", "types",
    "typing", "datetime", "maestro.planning.plan_validity",
    "maestro.planning.plan_status_history", "maestro.planning.plan_validity_report",
})


def _runtime_imports(tree: ast.Module) -> list[str]:
    modules: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            modules.append(node.module)
        elif isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
    return modules


def test_module_is_pure() -> None:
    source = Path(obs.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)
    offenders = [m for m in _runtime_imports(tree) if m not in _ALLOWED_IMPORTS]
    assert offenders == []
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert names.isdisjoint({"open", "Path", "subprocess", "sdk"})


# -- T3 dispatcher ------------------------------------------------------------


def _refused(result: object) -> str:
    assert isinstance(result, str)
    assert result.startswith("refused:")
    return result


def test_unknown_reader_refused() -> None:
    result = obs.read_ledger_metric("nope", {}, obs.ReaderSources(), as_of=AS_OF)
    assert "unknown reader" in _refused(result)


def test_missing_arg_refused() -> None:
    result = obs.read_ledger_metric("gate_rate", {"gate": "g"}, obs.ReaderSources(), as_of=AS_OF)
    assert "missing arg 'action'" in _refused(result)


def test_extra_arg_refused() -> None:
    result = obs.read_ledger_metric(
        "cost_by_caller", {"caller": "c", "x": "y"}, obs.ReaderSources(), as_of=AS_OF,
    )
    assert "unexpected arg 'x'" in _refused(result)


@pytest.mark.parametrize("bad", [3, True])
def test_wrong_type_refused(bad: object) -> None:
    result = obs.read_ledger_metric(
        "cost_by_caller", {"caller": bad}, obs.ReaderSources(), as_of=AS_OF,
    )
    assert "must be str" in _refused(result)


def test_choice_out_of_range_refused() -> None:
    result = obs.read_ledger_metric(
        "plan_validity", {"metric": "vibes"}, obs.ReaderSources(), as_of=AS_OF,
    )
    assert "not one of" in _refused(result)


def test_well_typed_call_returns_reading() -> None:
    sources = obs.ReaderSources(cost_samples=[_sample("c", 1.5, BEFORE)])
    result = obs.read_ledger_metric("cost_by_caller", {"caller": "c"}, sources, as_of=AS_OF)
    assert result == obs.Reading(1.5, 1, "usd")


# -- T4 refusals_by_vtag --------------------------------------------------------


def _refusal_fixture() -> list[GateActivation]:
    return [
        _gate("plan_validity", "invalid", BEFORE, "[invalid:V4:a] x"),
        _gate("plan_validity", "invalid", EARLY, "[invalid:V4:b] y"),
        _gate("plan_validity", "invalid", BEFORE, "[invalid:V5:c] z"),
        _gate("plan_lineage", "invalid", BEFORE, "[invalid:V3:answers_prior]"),
        _gate("plan_validity", "invalid", BEFORE, "untagged"),
        _gate("plan_workflow", "halted", BEFORE, "[invalid:V4:q]"),
        _gate("plan_validity", "ok", BEFORE, "[invalid:V4:q]"),
        _gate("plan_validity", "invalid", AFTER, "[invalid:V4:late]"),
        _gate("plan_validity", "invalid", "", "[invalid:V4:undated]"),
    ]


def test_refusals_by_vtag_counts_window() -> None:
    sources = obs.ReaderSources(gate_activations=_refusal_fixture())
    rows = obs._refusal_rows(sources, AS_OF)
    assert obs.vtag_counts(rows) == {"V3": 1, "V4": 2, "V5": 1}
    reading = obs.refusals_by_vtag(sources, as_of=AS_OF, vtag="V4")
    assert reading == obs.Reading(2.0, 5, "refusals")


def test_refusals_by_vtag_empty_window() -> None:
    sources = obs.ReaderSources(gate_activations=_refusal_fixture())
    reading = obs.refusals_by_vtag(sources, as_of="2026-01-01T00:00:00Z", vtag="V4")
    assert reading == obs.Reading(0.0, 0, "refusals")


# -- T5 plan_validity -------------------------------------------------------------


def _validity_sources() -> obs.ReaderSources:
    return obs.ReaderSources(
        plans=[
            _plan("p1", EARLY, status="merged", reviewed_at=EARLY),
            _plan("p2", BEFORE, status="merged", reviewed_at=BEFORE),
            _plan("p3", BEFORE, status="rejected", rejection_reason="re-mint of old", reviewed_at=BEFORE),
            _plan("p4", BEFORE, status="rejected", rejection_reason="wrong idea", reviewed_at=BEFORE),
            _plan("p5", BEFORE, status="rejected", rejection_reason=f"{HOST_CLOSED_PREFIX} x", reviewed_at=BEFORE),
            _plan("late", AFTER, status="merged", reviewed_at=AFTER),
            _plan("undated", "", status="merged", reviewed_at=BEFORE),
        ],
        rejections=[_rej("p3", BEFORE), _rej("late", AFTER)],
        cost_samples=[
            _sample("propose_plan", 4.0, BEFORE),
            _sample("propose_plan", 100.0, AFTER),
            _sample("run_task", 7.0, BEFORE),
        ],
        history=[
            _history(BEFORE), _history(AFTER),
            *(_decision(pid, ts, status) for pid, ts, status in (
                ("p1", EARLY, "merged"), ("p2", BEFORE, "merged"),
                ("p3", BEFORE, "rejected"), ("p4", BEFORE, "rejected"),
                ("p5", BEFORE, "rejected"), ("late", AFTER, "merged"),
            )),
        ],
    )


def test_plan_validity_cuts_every_input() -> None:
    sources = _validity_sources()
    expected = build_plan_validity_report(
        plans=list(sources.plans[:5]),
        rejections=[sources.rejections[0]],
        cost_samples=[sources.cost_samples[0], sources.cost_samples[2]],
        history=[h for h in sources.history if h.timestamp <= AS_OF],
    )
    accept = obs.plan_validity(sources, as_of=AS_OF, metric="accept_rate")
    assert accept.n == expected.decided
    assert accept.value == expected.accept_rate
    assert accept.interval == expected.accept_rate_interval
    assert accept.n == 4
    assert accept.value == 0.5
    assert accept.interval == wilson_interval(2, 4)
    assert accept.unit == "ratio"
    usd = obs.plan_validity(sources, as_of=AS_OF, metric="usd_per_accepted")
    assert usd == obs.Reading(2.0, 2, "usd")
    assert usd.value == expected.usd_per_accepted_plan
    remint = obs.plan_validity(sources, as_of=AS_OF, metric="remint_rate")
    assert remint == obs.Reading(0.5, 2, "ratio")
    assert remint.value == expected.remint_rate


def test_plan_validity_cut_matters() -> None:
    sources = _validity_sources()
    uncut = build_plan_validity_report(
        plans=list(sources.plans), rejections=list(sources.rejections),
        cost_samples=list(sources.cost_samples), history=list(sources.history),
    )
    accept = obs.plan_validity(sources, as_of=AS_OF, metric="accept_rate")
    usd = obs.plan_validity(sources, as_of=AS_OF, metric="usd_per_accepted")
    assert uncut.decided == 6
    assert accept.n == 4
    assert uncut.usd_per_accepted_plan != usd.value


def test_plan_decided_after_as_of_is_undecided() -> None:
    sources = obs.ReaderSources(plans=[
        _plan("m", BEFORE, status="merged", reviewed_at=AFTER),
        _plan("r", BEFORE, status="rejected", rejection_reason="no", reviewed_at=AFTER),
    ])
    accept = obs.plan_validity(sources, as_of=AS_OF, metric="accept_rate")
    assert accept.n == 0
    assert accept.value is None
    assert build_plan_validity_report(
        plans=list(sources.plans), rejections=[], cost_samples=[], history=[],
    ).decided == 2


def test_no_history_plans_count_as_undecided() -> None:
    sept = "2026-09-15T00:00:00Z"
    sources = obs.ReaderSources(plans=[
        _plan("m", sept, status="merged", reviewed_at=sept),
        _plan("r", sept, status="rejected", rejection_reason="no", reviewed_at=sept),
    ])
    accept = obs.plan_validity(sources, as_of=AS_OF, metric="accept_rate")
    assert accept.n == 0
    assert accept.value is None
    remint = obs.plan_validity(sources, as_of=AS_OF, metric="remint_rate")
    assert remint.n == 1


def test_history_rejection_still_decided_beside_no_history_plan() -> None:
    sources = obs.ReaderSources(
        plans=[
            _plan("old", EARLY, status="rejected", rejection_reason="no", reviewed_at=EARLY),
            _plan("h", BEFORE, status="rejected", rejection_reason="no", reviewed_at=BEFORE),
        ],
        history=[_decision("h", BEFORE, "rejected")],
    )
    accept = obs.plan_validity(sources, as_of=AS_OF, metric="accept_rate")
    assert accept.n == 1
    remint = obs.plan_validity(sources, as_of=AS_OF, metric="remint_rate")
    assert remint.n == 2


@pytest.mark.parametrize("name", [["gate_rate"], 3, None])
def test_non_string_name_refused(name: object) -> None:
    result = obs.read_ledger_metric(
        name, {}, obs.ReaderSources(), as_of=AS_OF,  # type: ignore[arg-type]
    )
    assert isinstance(result, str)
    assert result.startswith("refused: reader name")


@pytest.mark.parametrize("args", [None, ["caller"], "caller"])
def test_non_mapping_args_refused(args: object) -> None:
    result = obs.read_ledger_metric(
        "cost_by_caller", args, obs.ReaderSources(), as_of=AS_OF,  # type: ignore[arg-type]
    )
    assert isinstance(result, str)
    assert result.startswith("refused: args")


def test_plan_status_rebuilt_from_history() -> None:
    sources = obs.ReaderSources(
        plans=[_plan("h", EARLY, status="rejected", rejection_reason="no", reviewed_at=AFTER)],
        history=[_decision("h", AFTER, "rejected")],
    )
    remint = obs.plan_validity(sources, as_of=AS_OF, metric="remint_rate")
    assert remint.n == 0
    later = obs.plan_validity(sources, as_of="2026-12-02T00:00:00Z", metric="remint_rate")
    assert later.n == 1


@pytest.mark.parametrize("metric", sorted(obs.PLAN_VALIDITY_METRICS))
def test_plan_validity_empty_window(metric: str) -> None:
    reading = obs.plan_validity(_validity_sources(), as_of="2026-01-01T00:00:00Z", metric=metric)
    assert reading.value is None
    assert reading.n == 0


# -- as_of normalisation ------------------------------------------------------


def test_dispatcher_normalises_z_as_of() -> None:
    sources = obs.ReaderSources(cost_samples=[
        _sample("c", 1.0, "2026-12-01T00:00:00+00:00"),
        _sample("c", 9.0, "2026-12-01T00:00:00.500000+00:00"),
    ])
    result = obs.read_ledger_metric("cost_by_caller", {"caller": "c"}, sources, as_of=AS_OF)
    assert result == obs.Reading(1.0, 1, "usd")


@pytest.mark.parametrize("bad", [None, "", "not-a-date", "2026-12-01T00:00:00"])
def test_dispatcher_refuses_bad_as_of(bad: object) -> None:
    result = obs.read_ledger_metric(
        "cost_by_caller", {"caller": "c"}, obs.ReaderSources(), as_of=bad,  # type: ignore[arg-type]
    )
    assert "as_of" in _refused(result)


# -- T6 cost_by_caller / gate_rate -------------------------------------------------


def test_cost_by_caller_window() -> None:
    sources = obs.ReaderSources(cost_samples=[
        _sample("c", 1.0, EARLY), _sample("c", 2.0, BEFORE),
        _sample("c", 50.0, AFTER), _sample("other", 9.0, BEFORE),
    ])
    assert obs.cost_by_caller(sources, as_of=AS_OF, caller="c") == obs.Reading(3.0, 2, "usd")
    empty = obs.cost_by_caller(sources, as_of="2026-01-01T00:00:00Z", caller="c")
    assert empty == obs.Reading(0.0, 0, "usd")


def test_gate_rate_window() -> None:
    sources = obs.ReaderSources(gate_activations=[
        _gate("g", "blocked", BEFORE), _gate("g", "passed", BEFORE),
        _gate("g", "blocked", AFTER), _gate("other", "blocked", BEFORE),
    ])
    reading = obs.gate_rate(sources, as_of=AS_OF, gate="g", action="blocked")
    assert reading == obs.Reading(1.0, 2, "activations")
    empty = obs.gate_rate(sources, as_of="2026-01-01T00:00:00Z", gate="g", action="blocked")
    assert empty == obs.Reading(0.0, 0, "activations")


# -- T7 version pin -------------------------------------------------------------------


def _strip_docstring(node: ast.stmt) -> ast.stmt:
    """*node* without a leading docstring: a docstring edit is not semantic."""
    if not isinstance(node, ast.FunctionDef):
        return node
    body = node.body
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant):
        node = copy.deepcopy(node)
        node.body = body[1:]
    return node


def _top_level(tree: ast.Module) -> dict[str, ast.stmt]:
    """Every same-module top-level def or single-name assignment, by name."""
    nodes: dict[str, ast.stmt] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            nodes[node.name] = node
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                nodes[target.id] = node
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            nodes[node.target.id] = node
    return nodes


def _closure_digest(name: str, nodes: Mapping[str, ast.stmt]) -> str:
    """sha256 over the reader and every module-level def/assignment it reaches."""
    seen: set[str] = set()
    pending = [name]
    while pending:
        current = pending.pop()
        if current in seen or current == "READER_REGISTRY":
            continue
        seen.add(current)
        for sub in ast.walk(nodes[current]):
            if isinstance(sub, ast.Name) and sub.id in nodes:
                pending.append(sub.id)
    dumps = [ast.dump(_strip_docstring(nodes[n])) for n in sorted(seen)]
    return hashlib.sha256("\n".join(dumps).encode("utf-8")).hexdigest()


def _pin_violations(
    source: str,
    registry: Mapping[str, obs.ReaderEntry],
    pins: Mapping[str, tuple[int, str]],
) -> list[str]:
    nodes = _top_level(ast.parse(source))
    violations: list[str] = []
    for name, entry in registry.items():
        pin = pins.get(name)
        if pin is None:
            violations.append(f"unpinned:{name}")
            continue
        fn_name = entry.reader.__name__
        if not isinstance(nodes.get(fn_name), ast.FunctionDef):
            violations.append(f"unresolved:{name}")
            continue
        digest = _closure_digest(fn_name, nodes)
        if entry.reader_version != pin[0]:
            violations.append(f"version:{name}")
        elif digest != pin[1]:
            violations.append(f"unbumped:{name}")
    violations.extend(f"stale:{name}" for name in pins if name not in registry)
    return violations


def _source() -> str:
    return Path(obs.__file__).read_text(encoding="utf-8")


def _exec_registry(source: str) -> Mapping[str, obs.ReaderEntry]:
    namespace: dict[str, object] = {"__name__": obs.__name__}
    exec(compile(source, "<mutated_observation_readers>", "exec"), namespace)
    registry = namespace["READER_REGISTRY"]
    assert isinstance(registry, Mapping)
    return registry


def _seed(source: str, needle: str, replacement: str) -> str:
    assert needle in source
    return source.replace(needle, replacement)


_COST_NEEDLE = 'len(matches), "usd")'
_COST_VERSION_NEEDLE = 'MappingProxyType({"caller": str}), 1,'


def test_live_registry_matches_pins() -> None:
    assert _pin_violations(_source(), obs.READER_REGISTRY, _READER_PINS) == []


def test_semantic_edit_without_bump_fails() -> None:
    mutated = _seed(_source(), _COST_NEEDLE, 'len(matches), "dollars")')
    assert _pin_violations(mutated, _exec_registry(mutated), _READER_PINS) == [
        "unbumped:cost_by_caller",
    ]


def test_version_bump_without_repin_fails() -> None:
    mutated = _seed(_source(), _COST_NEEDLE, 'len(matches), "dollars")')
    mutated = _seed(mutated, _COST_VERSION_NEEDLE, 'MappingProxyType({"caller": str}), 2,')
    assert _pin_violations(mutated, _exec_registry(mutated), _READER_PINS) == [
        "version:cost_by_caller",
    ]


def test_unpinned_entry_fails() -> None:
    pins = {k: v for k, v in _READER_PINS.items() if k != "gate_rate"}
    assert _pin_violations(_source(), obs.READER_REGISTRY, pins) == ["unpinned:gate_rate"]


def test_formatting_only_edit_passes() -> None:
    mutated = _seed(
        _source(),
        "    return Reading(sum(s.cost_usd for s in matches), len(matches), \"usd\")",
        "    # a comment\n\n    return Reading(\n        sum(s.cost_usd for s in matches),"
        "\n        len(matches),\n        \"usd\",\n    )",
    )
    assert _pin_violations(mutated, _exec_registry(mutated), _READER_PINS) == []


def test_shared_helper_edit_without_bump_fails() -> None:
    mutated = _seed(_source(), "if value and value <= as_of:", "if value and value < as_of:")
    assert sorted(_pin_violations(mutated, _exec_registry(mutated), _READER_PINS)) == [
        "unbumped:cost_by_caller", "unbumped:gate_rate",
        "unbumped:plan_validity", "unbumped:refusals_by_vtag",
    ]


def test_refusal_gate_edit_without_bump_fails() -> None:
    mutated = _seed(
        _source(), "frozenset({PLAN_VALIDITY_GATE, _LINEAGE_GATE})",
        "frozenset({PLAN_VALIDITY_GATE, _LINEAGE_GATE, \"x\"})",
    )
    assert _pin_violations(mutated, _exec_registry(mutated), _READER_PINS) == [
        "unbumped:refusals_by_vtag",
    ]


def test_docstring_edit_passes() -> None:
    mutated = _seed(
        _source(), '"""Summed SDK spend of *caller* in the window."""', '"""Reworded."""',
    )
    assert _pin_violations(mutated, _exec_registry(mutated), _READER_PINS) == []


def test_stale_pin_reported() -> None:
    pins = {**_READER_PINS, "gone": (1, "0" * 64)}
    assert _pin_violations(_source(), obs.READER_REGISTRY, pins) == ["stale:gone"]


def test_unresolved_reader_reported() -> None:
    def elsewhere(sources: obs.ReaderSources, *, as_of: str) -> obs.Reading:
        return obs.Reading(None, 0, "x")

    registry = {**obs.READER_REGISTRY, "gate_rate": obs.ReaderEntry(elsewhere, {}, 1)}
    assert _pin_violations(_source(), registry, _READER_PINS) == ["unresolved:gate_rate"]


def test_lineage_gate_matches_evolution_literal() -> None:
    root = Path(obs.__file__).resolve().parents[2]
    tree = ast.parse((root / "maestro" / "evolution.py").read_text(encoding="utf-8"))
    literals = {
        kw.value.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "record_invalid"
        for kw in node.keywords
        if kw.arg == "gate" and isinstance(kw.value, ast.Constant)
    }
    assert obs._LINEAGE_GATE in literals
