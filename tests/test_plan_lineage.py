"""Plan lineage: keys, priors, and the mint wiring (proposal 164)."""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import evolution as evolution_module
from maestro.config import Config
from maestro.consciousness import Consciousness
from maestro.evolution import EvolutionEngine
from maestro.flag_lifecycle import OVERHAUL_FLAGS, flag_graduation_grounding_verdict
from maestro.issues import Issue, IssueTracker
from maestro.journal import Journal
from maestro.memory import Memory
from maestro.notifications.base import NullNotifier
from maestro.planning import plan_lineage as pl
from maestro.planning.plan_corpus import HOST_CLOSED_PREFIX
from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import Defect, ValidityVerdict
from maestro.planning.plan_workflow import MintOutcome, MintVerdict
from maestro.tree_retrieval import TreeView
from tests._lineage_fixtures import Seam, lineage_evidence, mint, plan_row
from tests._mint_fixtures import abstention as _abstention
from tests._mint_fixtures import mint_fuel as _fuel
from tests.test_mint_b1_park import MOD, ROOT

FLAG = "refutable_standdown_enabled"


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> Iterator[TreeView]:
    mem_fs[str(ROOT / "maestro/mod.py")] = MOD
    with patch.object(Path, "is_dir", lambda self: str(self) == str(ROOT)):
        yield TreeView(root=ROOT, tracked=frozenset({"maestro/mod.py"}))


VAGUE = "Please make the planner remember earlier rejected plans better."


# ── AC1/AC2/AC3: keys ────────────────────────────────────────────────────────


def test_key_forms_from_edits() -> None:
    plan = plan_row(
        "a", edits=[
            PlanEdit("./maestro/x.py", "f", "modify"),
            PlanEdit("maestro/new.py", "", "create"),
            PlanEdit("maestro/y.py", "", "modify"),
        ],
        changes=["maestro/x.py::g"], files=["maestro/x.py"], parent="prop1",
    )
    assert pl.keys_of_plan(plan) == {
        "sym:maestro/x.py::f", "create:maestro/new.py", "issue:9", "proposal:prop1",
    }


def test_symbol_create_yields_no_create_key() -> None:
    # A symbol create in an existing file is keyed by its ``sym:`` branch alone
    # (AC1/AC2); a whole-file create still yields ``create:`` (AC4).
    plan = plan_row(
        "a", issue=None, edits=[
            PlanEdit("tests/test_evolution.py", "test_new", "create"),
            PlanEdit("maestro/brand_new.py", "", "create"),
        ],
    )
    assert pl.keys_of_plan(plan) == {
        "sym:tests/test_evolution.py::test_new", "create:maestro/brand_new.py",
    }


def test_symbol_creates_in_shared_file_share_no_lineage_key() -> None:
    # Two plans each creating a different function in the same existing test
    # file must share no key, and lineage must find no prior (AC3).
    one = plan_row(
        "one", issue=None,
        edits=[PlanEdit("tests/test_evolution.py", "test_a", "create")],
    )
    two = plan_row(
        "two", issue=None,
        edits=[PlanEdit("tests/test_evolution.py", "test_b", "create")],
    )
    assert pl.keys_of_plan(one).isdisjoint(pl.keys_of_plan(two))
    verdict = pl.lineage_verdict(pl.keys_of_plan(two), [one], own_plan_id="two")
    assert verdict == pl.LineageVerdict("clear")


def test_whole_file_create_links_plans_creating_same_file() -> None:
    # Two plans creating the same whole file share the ``create:`` key and are
    # priors of each other (AC4).
    one = plan_row(
        "one", issue=None, edits=[PlanEdit("maestro/shared_new.py", "", "create")],
    )
    two = plan_row(
        "two", issue=None, edits=[PlanEdit("maestro/shared_new.py", "", "create")],
    )
    assert pl.keys_of_plan(one) == {"create:maestro/shared_new.py"}
    verdict = pl.lineage_verdict(pl.keys_of_plan(two), [one], own_plan_id="two")
    assert verdict == pl.LineageVerdict("open", ("one",))


def test_bare_path_yields_nothing() -> None:
    plan = plan_row("a", issue=None, changes=["touch maestro/x.py"], files=["maestro/x.py"])
    assert pl.keys_of_plan(plan) == frozenset()


def test_keys_of_gap_and_draft() -> None:
    issue = Issue(number=42, title="g", labels=[], body="", created_at="2026-01-01")
    assert pl.keys_of_gap(issue) == {"issue:42"}
    draft = {"edits": [{"path": "maestro/x.py", "symbol": "f"}], "title": f"Disable {FLAG}"}
    assert pl.keys_of_draft(draft, issue_number=42) == {
        "sym:maestro/x.py::f", f"flag:{FLAG}:rollback", "issue:42",
    }
    assert pl.keys_of_draft({"title": 3}, issue_number=None) == frozenset()


@pytest.mark.parametrize(
    ("changes", "files", "expected"),
    [
        (["edit maestro/x.py::f"], ["maestro/x.py"], {"sym:maestro/x.py::f"}),
        (["edit ./maestro/x.py::f"], ["./maestro/x.py"], {"sym:maestro/x.py::f"}),
        (
            ["`maestro/evolution.py` (`propose_plan`, `_plan_from_spec`)"],
            ["maestro/evolution.py"],
            {"sym:maestro/evolution.py::propose_plan", "sym:maestro/evolution.py::_plan_from_spec"},
        ),
        (["edit maestro/x.py::f", "`maestro/x.py` (`g`)"], ["maestro/y.py"], set()),
        (
            ["`maestro/x.py` (`foo()`, `bar`)"],
            ["maestro/x.py"],
            {"sym:maestro/x.py::foo", "sym:maestro/x.py::bar"},
        ),
        (["Edit maestro/x.py::submit_for_review."], ["maestro/x.py"], {"sym:maestro/x.py::submit_for_review"}),
        (["Edit maestro/x.py::Cls.meth."], ["maestro/x.py"], {"sym:maestro/x.py::Cls.meth"}),
    ],
)
def test_historical_text_keys(changes: list[str], files: list[str], expected: set[str]) -> None:
    assert pl.keys_of_plan(plan_row("a", issue=None, changes=changes, files=files)) == expected


def test_edits_suppress_text_mining() -> None:
    plan = plan_row("a", issue=None, edits=[], changes=["maestro/x.py::f"], files=["maestro/x.py"])
    assert pl.keys_of_plan(plan) == frozenset()


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        (f"Graduate {FLAG} to on", {f"flag:{FLAG}:flip"}),
        (f"Promote [loop] {FLAG} to true", {f"flag:{FLAG}:flip"}),
        (f"Disable {FLAG}", {f"flag:{FLAG}:rollback"}),
        (f"Delete the {FLAG} flag", {f"flag:{FLAG}:retire"}),
        (f"Collapse {FLAG} into its default", {f"flag:{FLAG}:collapse"}),
        (f"Mention {FLAG} in docs", set()),
        ("Graduate not_a_manifested_flag_enabled", set()),
    ],
)
def test_flag_keys(title: str, expected: set[str]) -> None:
    assert pl.keys_of_plan(plan_row("a", issue=None, title=title)) == expected


# ── AC4: verdicts ────────────────────────────────────────────────────────────

GAP = frozenset({"issue:9"})


def test_clear_and_open() -> None:
    assert pl.lineage_verdict(GAP, []) == pl.LineageVerdict("clear")
    v = pl.lineage_verdict(GAP, [plan_row("a", "failed")])
    assert v.state == "open"
    assert v.prior_ids == ("a",)


def test_rejections_and_obsoletes_only_open() -> None:
    """Any number of rejections and lineage obsoletes opens, never closes."""
    plans = [
        plan_row("a", created="1"),
        plan_row("b", created="2"),
        plan_row("c", "obsolete", created="3", obsolete="curated away"),
        plan_row("d", "obsolete", created="4", obsolete="superseded by a"),
        plan_row("own"),
    ]
    v = pl.lineage_verdict(GAP, plans, own_plan_id="own")
    assert v == pl.LineageVerdict("open", ("d", "c", "b", "a"))


@pytest.mark.parametrize(
    "reason",
    [
        "Admission gate refused net-new mint: full",
        "[stale: moved]",
        "[invalid:V4:missing:x]",
    ],
)
def test_door_refusal_obsoletes_neither_count_nor_prior(reason: str) -> None:
    plans = [plan_row("a"), plan_row("b", "obsolete", obsolete=reason), plan_row("c", "obsolete", obsolete=reason)]
    v = pl.lineage_verdict(GAP, plans)
    assert v.state == "open"
    assert v.prior_ids == ("a",)


def test_cooldown_obsolete_excluded() -> None:
    from maestro.audit_checks import DEFERRED_COOLDOWN_TAG

    plan = plan_row("b", "obsolete", obsolete=f"{DEFERRED_COOLDOWN_TAG} x")
    assert pl.is_lineage_obsolete(plan) is False
    assert pl.is_lineage_obsolete(plan_row("c", "rejected")) is False


def test_host_closed_and_failed_are_priors() -> None:
    plans = [
        plan_row("a", rejection=f"{HOST_CLOSED_PREFIX} closed"),
        plan_row("b", rejection=f"{HOST_CLOSED_PREFIX} closed"),
        plan_row("c", "failed"),
        plan_row("d", "pending_review"),
        plan_row("e", issue=10),
    ]
    v = pl.lineage_verdict(GAP, plans)
    assert v.state == "open"
    assert set(v.prior_ids) == {"a", "b", "c"}


def test_priors_capped_newest_first() -> None:
    plans = [plan_row(f"p{i:02d}", "failed", created=f"2026-01-{i + 1:02d}") for i in range(12)]
    v = pl.lineage_verdict(GAP, plans)
    assert v.prior_ids == tuple(f"p{i:02d}" for i in range(11, 3, -1))


# ── AC5/AC6: rendering and answers ───────────────────────────────────────────


def test_render_priors() -> None:
    plans = [
        plan_row(f"p{i:02d}", "failed", created=f"2026-01-{i + 1:02d}", failure="x" * 400)
        for i in range(12)
    ]
    v = pl.lineage_verdict(GAP, plans)
    text = pl.render_lineage_priors(v, plans, issue_number=9)
    assert text.startswith(pl.LINEAGE_PRIORS_MARKER)
    body = [line for line in text.splitlines() if line.startswith("p")]
    assert len(body) == 8
    assert all(len(line) <= 300 for line in body)
    assert pl.render_lineage_priors(pl.LineageVerdict("clear"), plans, issue_number=9) == ""
    ghost = pl.render_lineage_priors(pl.LineageVerdict("open", ("gone",)), [], issue_number=9)
    assert "gone: (unknown) " in ghost


def test_missing_answers() -> None:
    v = pl.LineageVerdict("open", ("a1", "b2"))
    assert pl.missing_answers(pl.LineageVerdict("clear"), []) == ()
    assert pl.missing_answers(v, ["a1: new path", "b2: other"]) == ()
    assert pl.missing_answers(v, ["a1: new path"]) == ("b2",)
    assert pl.missing_answers(v, ["zz: x", 3, "a1:  ", "b2"]) == ("a1", "b2")
    # The id is the whole token ahead of the colon, never a substring.
    assert pl.missing_answers(pl.LineageVerdict("open", ("p1",)), ["p10: x"]) == ("p1",)
    # Every head token counts: "a1 b2" answers both.
    assert pl.missing_answers(v, ["a1 b2: x"]) == ()
    assert pl.missing_answers(v, [": x", "  : y"]) == ("a1", "b2")
    # The rendered "<id> (<status>)" head echoed back, and a backticked or
    # quoted id, each answer the prior.
    p1 = pl.LineageVerdict("open", ("p1", "p2", "p3"))
    assert pl.missing_answers(p1, ["p1 (rejected): new approach", "`p2`: x", '"p3": y']) == ()


# ── PlanLineage ──────────────────────────────────────────────────────────────


def test_draft_defects() -> None:
    plans = [plan_row("a", title="A"), plan_row("b", title="")]
    loads = MagicMock(return_value=plans)
    lineage = pl.PlanLineage(loads)
    assert lineage.draft_defects({}, issue_number=9) == (Defect("V3", "answers_prior"),)
    assert lineage.draft_defects(
        {"answers_prior": "x"}, issue_number=9,
    ) == (Defect("V3", "answers_prior"),)
    assert lineage.draft_defects({"answers_prior": ["a: x", "b: y"]}, issue_number=9) == ()
    assert lineage.draft_defects({}, issue_number=10) == ()
    assert loads.call_count == 1


def test_draft_defects_shown_filter() -> None:
    # Two priors share gap #9; the draft answers neither.
    plans = [plan_row("a", title="A"), plan_row("b", title="")]
    lineage = pl.PlanLineage(MagicMock(return_value=plans))
    # With no shown set, both unanswered priors raise the bare V3 defect.
    assert lineage.draft_defects({}, issue_number=9) == (Defect("V3", "answers_prior"),)
    # Shown set holding one unanswered prior still raises V3.
    assert lineage.draft_defects(
        {}, issue_number=9, shown_prior_ids={"a"},
    ) == (Defect("V3", "answers_prior"),)
    # A shown set that names neither unanswered prior leaves no defect: the
    # author was never shown, so was never asked to answer.
    assert lineage.draft_defects({}, issue_number=9, shown_prior_ids={"z"}) == ()
    assert lineage.draft_defects({}, issue_number=9, shown_prior_ids=set()) == ()
    # An answered prior is still clear even when shown.
    assert lineage.draft_defects(
        {"answers_prior": ["a: x", "b: y"]}, issue_number=9, shown_prior_ids={"a", "b"},
    ) == ()


# ── AC12: flag ───────────────────────────────────────────────────────────────


def test_flag_registration() -> None:
    assert Config().plan_lineage_enabled is False
    assert "plan_lineage_enabled" in OVERHAUL_FLAGS
    plan = plan_row(
        "a", title="Graduate plan_lineage_enabled to on", files=["maestro.toml"],
    )
    assert flag_graduation_grounding_verdict(plan, date(2027, 1, 1)) == "plan_lineage_enabled"


# ── AC8-AC11: run_mint ───────────────────────────────────────────────────────


REJECTED = [plan_row("rej1", title="R1"), plan_row("rej2", title="R2")]


PLAN_DRAFT = {"decision": "plan", "title": "x"}


@pytest.mark.asyncio
@pytest.mark.parametrize("fuel_class", [3, 4])
async def test_rejected_lineage_reaches_author_with_priors(tree: TreeView, fuel_class: int) -> None:
    answered = {**PLAN_DRAFT, "answers_prior": ["rej1: a", "rej2: b"]}
    seam = Seam(answered)
    invited = MagicMock(return_value=False)
    fuel = dataclasses.replace(_fuel(2, VAGUE), fuel_class=fuel_class)
    out = await mint(fuel, seam, lineage_evidence(tree, REJECTED, invited=invited))
    assert out.verdict is MintVerdict.PLAN
    assert len(seam.nodes) == 1
    assert pl.LINEAGE_PRIORS_MARKER in seam.nodes[0].prompt
    assert "rej1" in seam.nodes[0].prompt
    assert "rej2" in seam.nodes[0].prompt
    invited.assert_not_called()


@pytest.mark.asyncio
async def test_missing_answers_take_fix_turn_then_invalid(tree: TreeView) -> None:
    partial = {**PLAN_DRAFT, "answers_prior": ["rej1: a"]}
    seam = Seam(partial, partial)
    out = await mint(_fuel(2, VAGUE), seam, lineage_evidence(tree, REJECTED))
    assert out.verdict is MintVerdict.INVALID
    assert len(seam.nodes) == 2
    assert out.refusal.defects[0].reason == "[invalid:V3:answers_prior]"


@pytest.mark.asyncio
async def test_open_lineage_with_answers_and_validity_defects(tree: TreeView) -> None:
    priors = [plan_row("f1", "failed")]
    draft = {**PLAN_DRAFT, "answers_prior": ["f1: fixed"]}
    refusal = ValidityVerdict(defects=(Defect("V6", "count"),))
    seam = Seam(draft, draft)
    out = await mint(_fuel(2, VAGUE), seam, lineage_evidence(tree, priors), validate=lambda _p: refusal)
    assert out.verdict is MintVerdict.INVALID
    assert out.refusal == refusal
    clear = await mint(_fuel(2, VAGUE), Seam(PLAN_DRAFT), lineage_evidence(tree, []))
    assert clear.verdict is MintVerdict.PLAN


@pytest.mark.asyncio
async def test_flag_off_mint_has_no_priors(tree: TreeView) -> None:
    seam = Seam(PLAN_DRAFT)
    out = await mint(_fuel(2, VAGUE), seam, lineage_evidence(tree, REJECTED, gate=False))
    assert out.verdict is MintVerdict.PLAN
    assert pl.LINEAGE_PRIORS_MARKER not in seam.nodes[0].prompt


# ── the engine ───────────────────────────────────────────────────────────────

MEM = Path("/fake/lineage/mem")
REPO = Path("/fake/lineage/repo")


def _engine(*, enabled: bool) -> EvolutionEngine:
    vcs = MagicMock()
    vcs.tracked_paths.return_value = frozenset({"maestro/mod.py"})
    consciousness = Consciousness(MEM)
    consciousness.load_self_model()
    config = Config(memory_dir=MEM, workspace=REPO, plan_lineage_enabled=enabled)
    return EvolutionEngine(
        Memory(MEM), consciousness, Journal(MEM), NullNotifier(),
        issues=IssueTracker(github_repo=None), github_repo="o/r", config=config, vcs=vcs,
    )


async def _engine_run(engine: EvolutionEngine, outcome: Any) -> tuple[Any, MagicMock, AsyncMock]:
    run = AsyncMock(return_value=outcome)
    with (
        patch.object(evolution_module, "run_mint", run),
        patch.object(evolution_module, "log_gate_activation") as log,
    ):
        out = await engine.mint_gap_plan(_fuel(4, VAGUE), tree_reads=False, throttled=lambda: False)
    return out, log, run


@pytest.mark.asyncio
async def test_engine_flag_wiring_writes_no_lineage_row(mem_fs: dict[str, str]) -> None:
    _out, log, run = await _engine_run(_engine(enabled=True), _abstention())
    evidence = run.await_args.kwargs["evidence"]
    assert isinstance(evidence.lineage_gate, pl.PlanLineage)
    log.assert_not_called()
    with patch.object(evolution_module, "PlanLineage") as spy:
        _out, log, run = await _engine_run(_engine(enabled=False), _abstention())
    spy.assert_not_called()
    assert run.await_args.kwargs["evidence"].lineage_gate is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("criterion", "gate"), [("V3", "plan_lineage"), ("V4", "plan_validity")])
async def test_engine_invalid_gate_name(mem_fs: dict[str, str], criterion: str, gate: str) -> None:
    engine = _engine(enabled=True)
    plan = plan_row("p1", "pending_review")
    outcome = MintOutcome(
        MintVerdict.INVALID, plan=plan,
        refusal=ValidityVerdict(defects=(Defect(criterion, "answers_prior"),)),  # type: ignore[arg-type]
    )
    with patch.object(evolution_module, "record_invalid", return_value=True) as rec:
        await _engine_run(engine, outcome)
    assert rec.call_args.kwargs["gate"] == gate
