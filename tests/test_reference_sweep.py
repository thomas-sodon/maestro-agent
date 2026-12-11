"""``planning.reference_sweep``: the site-level reference sweep the mint author sees."""

from __future__ import annotations

import ast
import logging
from pathlib import Path

import pytest

from maestro.planning import reference_sweep as rs
from maestro.planning.plan_edits import PlanEdit, UnaffectedSite
from maestro.planning.reference_sweep import (
    SWEEP_MAX_CHARS,
    SWEEP_MAX_SITES,
    SWEEP_MAX_SITES_PER_FILE,
    ReferenceSite,
    ReferenceSweep,
    closure_word,
    enclosing_sites,
    render_sweep,
    site_covered,
    sweep_references,
    sweep_words,
)
from maestro.tree_retrieval import (
    REFERENCE_CLOSURE_MAX_DOC_PATHS,
    REFERENCE_CLOSURE_MAX_PATHS,
    TreeView,
)
from tests._v4_untrusted_input_fixture import DELETE_FIELD, REAL_EDITS, build_tree
from tests._v4_untrusted_input_fixture import ROOT as V4_ROOT

ROOT = Path("/fake/sweep")

MOD_PY = '''\
def target_fn():
    return 1


def caller():
    return target_fn()
'''

TEST_PY = '''\
from maestro.mod import target_fn

ALIAS = target_fn


@pytest.mark.parametrize("x", [target_fn])
def test_decorated(x):
    pass


def test_nested():
    def helper():
        return target_fn()
    return helper


class TestGroup:
    attr = target_fn

    def test_method(self):
        assert target_fn() == 1

    def test_other(self):
        pass
'''


def _view(mem_fs: dict[str, str], files: dict[str, str]) -> TreeView:
    for rel, text in files.items():
        mem_fs[str(ROOT / rel)] = text
    return TreeView(ROOT, frozenset(files))


# ── enclosing_sites ──────────────────────────────────────────────────────────


def test_enclosing_sites_maps_each_line_to_its_top_level_name() -> None:
    sites = enclosing_sites(TEST_PY, ast.parse(TEST_PY), "target_fn")
    assert sites == (
        "", "test_decorated", "test_nested", "TestGroup.attr", "TestGroup.test_method",
    )


def test_enclosing_sites_class_level_line_and_word_boundary() -> None:
    text = "class Holder:\n    '''target_fn here'''\n    x = 1\n\nmy_target_fn = 2\n"
    assert enclosing_sites(text, ast.parse(text), "target_fn") == ("Holder",)


def test_enclosing_sites_numbering_matches_ast_past_form_feed() -> None:
    # ``str.splitlines`` would split this comment's \x0c (and \x85, U+2028),
    # shifting every later line off its ``ast`` ``lineno``.
    text = "def first():\n    pass  # a\x0cb\x85c\u2028d\n\n\ndef second():\n    target_fn()\n"
    assert enclosing_sites(text, ast.parse(text), "target_fn") == ("second",)


def test_enclosing_sites_annotated_and_tuple_class_members() -> None:
    text = "class C:\n    a: int = target_fn\n    b, c = target_fn, 1\n"
    assert enclosing_sites(text, ast.parse(text), "target_fn") == ("C.a", "C")


def test_shared_locator_listed_once(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {"tests/test_a.py": "def test_a():\n    one()\n    two()\n"})
    edits = [PlanEdit("maestro/m.py", "one", "delete"), PlanEdit("maestro/m.py", "two", "delete")]
    sweep = sweep_references(view, edits)
    assert [s.locator for s in sweep.sites] == ["tests/test_a.py::test_a"]
    assert sweep.dropped == 0


def test_closure_word_and_module_name() -> None:
    assert closure_word(PlanEdit("maestro/a.py", "Cls.meth")) == "meth"
    assert closure_word(PlanEdit("maestro/pkg/__init__.py", "", "delete")) == "maestro.pkg"
    assert closure_word(PlanEdit("maestro/a.py", "", "modify")) is None


def test_sweep_words_adds_stem_for_module_delete() -> None:
    edits = [
        PlanEdit("maestro/oldmod.py", "", "delete"),
        PlanEdit("maestro/mod.py", "Holder.helper", "delete"),
        PlanEdit("oldtop.py", "", "delete"),
        PlanEdit("maestro/new.py", "", "create"),
        PlanEdit("maestro/x.py", "helper", "modify"),
        PlanEdit("maestro/y.py", "", "modify"),
        PlanEdit("maestro/z.py", "touched", "modify"),
    ]
    assert sweep_words(edits) == {
        "maestro.oldmod": "delete", "oldmod": "delete", "helper": "delete",
        "oldtop": "delete", "touched": "modify",
    }


# ── site_covered ─────────────────────────────────────────────────────────────

_T = "tests/test_mod.py"


@pytest.mark.parametrize(
    ("enclosing", "edits", "covered"),
    [
        ("test_a", [PlanEdit(_T)], True),
        ("test_a", [PlanEdit(_T, "test_a")], True),
        ("TestGroup.test_m", [PlanEdit(_T, "TestGroup")], True),
        ("TestGroup.test_m", [PlanEdit(_T, "TestGroup.test_m")], True),
        ("TestGroup.test_m", [PlanEdit(_T, "test_m")], True),
        ("", [PlanEdit(_T, "test_other")], True),
        ("TestGroup", [PlanEdit(_T, "TestGroup.test_m")], True),
        ("TestGroup", [PlanEdit(_T, "TestOther.test_m")], False),
        ("TestGroup", [PlanEdit(_T, "TestGroupX.test_m")], False),
        ("test_a", [PlanEdit(_T, "test_other")], False),
        ("TestGroup.test_m", [PlanEdit(_T, "TestGroup.test_other")], False),
        ("test_a", [PlanEdit("tests/test_else.py", "test_a")], False),
        ("test_a", [], False),
    ],
)
def test_site_covered_rules(enclosing: str, edits: list[PlanEdit], covered: bool) -> None:
    assert site_covered(_T, enclosing, edits) is covered


def test_non_py_site_covered_by_any_edit_on_its_path() -> None:
    assert site_covered("docs/a.md", "", [PlanEdit("docs/a.md", "Heading")]) is True
    assert site_covered("docs/a.md", "", [PlanEdit("docs/b.md")]) is False


# ── sweep_references ─────────────────────────────────────────────────────────


def test_modify_sweep_lists_uncovered_sites_only(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "maestro/mod.py": MOD_PY, "tests/test_mod.py": TEST_PY,
        "docs/mod.md": "`target_fn` documented\n", "CLAUDE.md": "target_fn invariant\n",
        "docs/proposals/research/old.md": "target_fn research\n",
    })
    edits = [
        PlanEdit("maestro/mod.py", "target_fn", "modify"),
        PlanEdit("tests/test_mod.py", "TestGroup", "modify"),
    ]
    sweep = sweep_references(view, edits)
    assert [s.locator for s in sweep.sites] == [
        "tests/test_mod.py::test_decorated", "tests/test_mod.py::test_nested",
        "maestro/mod.py::caller", "CLAUDE.md", "docs/mod.md",
    ]
    assert {s.mode for s in sweep.sites} == {"modify"}
    assert sweep.dropped == 0
    assert sweep.too_common == ()


def test_delete_sites_come_first(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "maestro/mod.py": MOD_PY + "\ndef other():\n    pass\n",
        "tests/test_a.py": "def test_a():\n    other()\n",
        "tests/test_b.py": "def test_b():\n    target_fn()\n",
    })
    edits = [
        PlanEdit("maestro/mod.py", "target_fn", "modify"),
        PlanEdit("maestro/mod.py", "other", "delete"),
    ]
    sweep = sweep_references(view, edits)
    assert [s.locator for s in sweep.sites] == [
        "tests/test_a.py::test_a", "tests/test_b.py::test_b", "maestro/mod.py::caller",
    ]
    assert sweep.sites[0] == ReferenceSite("other", "delete", "tests/test_a.py", "test_a")


def test_create_and_symbol_less_modify_sweep_nothing(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {"maestro/mod.py": MOD_PY})
    edits = [PlanEdit("maestro/mod.py", "", "modify"), PlanEdit("maestro/n.py", "target_fn", "create")]
    assert sweep_references(view, edits) == ReferenceSweep()


def test_unparseable_and_unreadable_files(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "maestro/mod.py": MOD_PY, "tests/test_bad.py": "def broken(:\n    target_fn\n",
    })
    view = TreeView(ROOT, view.tracked | {"tests/test_gone.py"})
    sweep = sweep_references(view, [PlanEdit("maestro/mod.py", "target_fn", "modify")])
    assert [s.locator for s in sweep.sites] == ["tests/test_bad.py", "maestro/mod.py::caller"]
    reader = rs._SweepReader(view)
    assert rs._hit_sites(reader, "tests/test_gone.py", "target_fn", "modify") == []
    assert rs._hit_sites(reader, "../escape.py", "target_fn", "modify") == []


def test_module_level_site_only_without_def_sites(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "maestro/mod.py": MOD_PY,
        "tests/test_both.py": "from maestro.mod import target_fn\n\n\ndef test_x():\n    target_fn()\n",
        "tests/test_import.py": "from maestro.mod import target_fn\n",
    })
    sweep = sweep_references(view, [PlanEdit("maestro/mod.py", "target_fn", "modify")])
    assert [s.locator for s in sweep.sites] == [
        "tests/test_both.py::test_x", "tests/test_import.py", "maestro/mod.py::caller",
    ]


def test_each_hit_file_read_and_parsed_once(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "maestro/mod.py": "def one():\n    pass\n\n\ndef two():\n    pass\n",
        "tests/test_a.py": "def test_a():\n    one()\n    two()\n",
    })
    edits = [PlanEdit("maestro/mod.py", "one", "modify"), PlanEdit("maestro/mod.py", "two", "modify")]
    reads: list[str] = []
    real_read = rs.read_door_text
    parses: list[str] = []
    real_parse = rs.ast.parse

    def _read(root: Path, path: str) -> str | None:
        reads.append(path)
        return real_read(root, path)

    def _parse(text: str) -> ast.Module:
        parses.append(text)
        return real_parse(text)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(rs, "read_door_text", _read)
        mp.setattr(rs.ast, "parse", _parse)
        sweep = sweep_references(view, edits)
    assert [s.locator for s in sweep.sites] == ["tests/test_a.py::test_a"]
    assert reads.count("tests/test_a.py") == 1
    assert parses.count("def test_a():\n    one()\n    two()\n") == 1


def test_non_py_symbol_delete_swept_as_modify(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {"docs/a.md": "stale_key documented\n", "maestro.toml": "stale_key = 1\n"})
    edits = [PlanEdit("maestro.toml", "loop.stale_key", "delete")]
    assert sweep_words(edits) == {"stale_key": "modify"}
    sweep = sweep_references(view, edits)
    assert [(s.locator, s.mode) for s in sweep.sites] == [("docs/a.md", "modify")]


def test_caps_count_and_log_drops(mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture) -> None:
    many = "".join(f"def test_{i}():\n    wanted()\n" for i in range(SWEEP_MAX_SITES_PER_FILE + 3))
    files = {f"tests/test_{n}.py": many for n in range(6)}
    files["maestro/mod.py"] = "def wanted():\n    pass\n"
    files.update({f"docs/d{i}.md": "wanted\n" for i in range(7)})
    view = _view(mem_fs, files)
    with caplog.at_level(logging.INFO, logger=rs.__name__):
        sweep = sweep_references(view, [PlanEdit("maestro/mod.py", "wanted", "modify")])
    assert len(sweep.sites) == SWEEP_MAX_SITES
    per_file = [s.path for s in sweep.sites].count("tests/test_0.py")
    assert per_file == SWEEP_MAX_SITES_PER_FILE
    total = 6 * (SWEEP_MAX_SITES_PER_FILE + 3) + 7
    assert sweep.dropped == total - SWEEP_MAX_SITES
    # Every cut file is named with its cut count; the unseen docs stay unnamed.
    assert sweep.overflow[0] == ("tests/test_0.py", 3)
    assert sum(n for _, n in sweep.overflow) == sweep.dropped - (7 - REFERENCE_CLOSURE_MAX_DOC_PATHS)
    assert {path for path, _ in sweep.overflow} == {f"tests/test_{n}.py" for n in range(6)} | {
        f"docs/d{i}.md" for i in range(REFERENCE_CLOSURE_MAX_DOC_PATHS)
    }
    assert "site(s) over the caps not shown" in caplog.text


def test_crowded_out_caller_file_is_still_named(mem_fs: dict[str, str]) -> None:
    many = "".join(f"def test_{i}():\n    wanted()\n" for i in range(SWEEP_MAX_SITES_PER_FILE))
    files = {f"tests/test_{n}.py": many for n in range(SWEEP_MAX_SITES // SWEEP_MAX_SITES_PER_FILE)}
    files["maestro/mod.py"] = "def wanted():\n    pass\n"
    files["maestro/caller.py"] = "def use():\n    wanted()\n"
    view = _view(mem_fs, files)
    sweep = sweep_references(view, [PlanEdit("maestro/mod.py", "wanted", "modify")])
    assert all(s.path.startswith("tests/") for s in sweep.sites)
    assert sweep.overflow == (("maestro/caller.py", 1),)
    text = render_sweep(sweep)
    assert text.split("\n")[-1] == "- maestro/caller.py: 1 site(s) not listed"
    assert "more sites not shown" not in text


def test_too_common_word_is_not_swept(mem_fs: dict[str, str]) -> None:
    files = {f"tests/test_{i:03}.py": "def test_x():\n    wanted()\n"
             for i in range(REFERENCE_CLOSURE_MAX_PATHS + 1)}
    view = _view(mem_fs, files)
    sweep = sweep_references(view, [PlanEdit("maestro/mod.py", "wanted", "modify")])
    assert sweep == ReferenceSweep((), 0, (("wanted", REFERENCE_CLOSURE_MAX_PATHS + 1),))
    assert render_sweep(sweep) == f"wanted ({REFERENCE_CLOSURE_MAX_PATHS + 1} files): too common to list"


# ── render_sweep ─────────────────────────────────────────────────────────────


def test_render_empty_and_plain() -> None:
    assert render_sweep(ReferenceSweep()) == ""
    site = ReferenceSite("w", "delete", "tests/t.py", "test_a")
    assert render_sweep(ReferenceSweep((site,))) == "- tests/t.py::test_a (names w; you delete it)"
    assert render_sweep(ReferenceSweep((site,), dropped=2)).endswith("\n(+2 more sites not shown)")


def test_render_keeps_whole_lines_within_cap(caplog: pytest.LogCaptureFixture) -> None:
    sites = tuple(
        ReferenceSite("word", "modify", f"tests/test_{'x' * 60}_{i}.py", f"test_{i}")
        for i in range(SWEEP_MAX_SITES)
    )
    with caplog.at_level(logging.INFO, logger=rs.__name__):
        text = render_sweep(ReferenceSweep(sites, dropped=3))
    assert len(text) <= SWEEP_MAX_CHARS
    lines = text.split("\n")
    site_lines = [line for line in lines if " (names word;" in line]
    assert site_lines == [rs._site_line(s) for s in sites[: len(site_lines)]]
    assert len(site_lines) < SWEEP_MAX_SITES
    summaries = [line for line in lines if line.endswith(": 1 site(s) not listed")]
    unnamed = SWEEP_MAX_SITES - len(site_lines) - len(summaries)
    assert lines[-1] == f"(+{3 + unnamed} more sites not shown)"
    assert f"{len(site_lines)} of {SWEEP_MAX_SITES} kept site(s) shown" in caplog.text


def test_render_groups_each_files_count_with_its_sites() -> None:
    site = ReferenceSite("w", "delete", "tests/t.py", "test_a")
    sweep = ReferenceSweep((site,), dropped=24, overflow=(("tests/t.py", 15), ("maestro/c.py", 7)))
    assert render_sweep(sweep).split("\n") == [
        "- tests/t.py::test_a (names w; you delete it)",
        "- tests/t.py: +15 more",
        "- maestro/c.py: 7 site(s) not listed",
        "(+2 more sites not shown)",
    ]


def test_render_names_every_file_with_a_kept_site_when_cut_files_crowd() -> None:
    """Cut files and long site lines that would fill the char cap still leave
    every file with a kept site named, its count covering every unshown site."""
    pad = "x" * 70
    kept_files = [f"tests/test_{pad}_{n}.py" for n in range(SWEEP_MAX_SITES // 4)]
    sites = tuple(
        ReferenceSite("w", "delete", path, f"test_{pad}_{i}")
        for path in kept_files for i in range(4)
    )
    cut_files = tuple((f"tests/test_{pad}_cut_{n}.py", 3) for n in range(14))
    overflow = ((kept_files[0], 5), *cut_files)
    sweep = ReferenceSweep(sites, dropped=sum(n for _, n in overflow), overflow=overflow)
    text = render_sweep(sweep)
    assert len(text) <= SWEEP_MAX_CHARS
    lines = text.split("\n")
    assert "more sites not shown" not in text
    for path in kept_files:
        own = [line for line in lines if line.startswith(f"- {path}")]
        shown = [line for line in own if "::" in line]
        sites_in_file = 9 if path == kept_files[0] else 4
        unshown = sites_in_file - len(shown)
        assert unshown > 0
        assert own[-1] in (f"- {path}: +{unshown} more", f"- {path}: {unshown} site(s) not listed")
    for path, count in cut_files:
        assert f"- {path}: {count} site(s) not listed" in lines


def test_render_counts_unfit_cut_file_line_by_its_sites() -> None:
    sweep = ReferenceSweep((), dropped=5, overflow=(("tests/" + "x" * SWEEP_MAX_CHARS + ".py", 5),))
    assert render_sweep(sweep) == "(+5 more sites not shown)"


def test_render_line_over_cap_shows_only_count() -> None:
    site = ReferenceSite("w", "modify", "tests/" + "x" * SWEEP_MAX_CHARS + ".py")
    assert render_sweep(ReferenceSweep((site,))) == "(+1 more sites not shown)"


def test_render_counts_unfit_too_common_line() -> None:
    sweep = ReferenceSweep(too_common=(("w" * SWEEP_MAX_CHARS, 99),))
    assert render_sweep(sweep) == "(+1 more sites not shown)"


def test_enclosing_sites_lines_filter() -> None:
    text = "def a():\n    w()\n\n\ndef b():\n    w()\n"
    module = ast.parse(text)
    assert enclosing_sites(text, module, "w") == ("a", "b")
    assert enclosing_sites(text, module, "w", lines=frozenset({6})) == ("b",)


def test_deleted_member_sweep_uses_v4_precision_and_disclaims(mem_fs: dict[str, str]) -> None:
    """The sweep drops what V4 drops (a same-named parameter, a comment) and a
    site the author disclaims, so it never asks again about either."""
    view = build_tree(mem_fs).view
    sweep = sweep_references(view, REAL_EDITS)
    # Modify-edit words (``fan_out``) are swept unfiltered, as before.
    # A module-level reference line (the guard's flag string) keeps its bare-path site.
    assert [s.locator for s in sweep.sites if s.mode == "delete"] == [
        "tests/structural_guards.py",
        "tests/structural_guards.py::_detect",
        "tests/support/workflow_seam_fake.py::seam_result",
        "tests/test_sdk_taint_seam.py::test_default_is_clean",
    ]
    disclaimed = sweep_references(view, REAL_EDITS, unaffected=(
        UnaffectedSite("tests/structural_guards.py", "", "guard text"),
        UnaffectedSite("tests/test_sdk_taint_seam.py", "test_default_is_clean", "QueryResult"),
    ))
    assert [s.locator for s in disclaimed.sites if s.mode == "delete"] == [
        "tests/support/workflow_seam_fake.py::seam_result",
    ]
    # Without the real edits, the real readers are swept and the excluded ones are not.
    bare = [s.locator for s in sweep_references(view, [DELETE_FIELD]).sites]
    assert "maestro/planning/plan_critics.py::run_critics" in bare
    assert not any(loc.startswith(("maestro/taint.py", "tests/live/")) for loc in bare)


def test_module_level_use_beside_a_def_site_is_swept_as_the_bare_path(
    mem_fs: dict[str, str],
) -> None:
    """With the home known, a module-level reference line (a constructor call)
    beside a def site is a real use: the sweep shows it as the bare path, and a
    per-site disclaim of the def site leaves it shown."""
    path = "tests/test_mixed.py"
    base = build_tree(mem_fs).view
    mem_fs[str(V4_ROOT / path)] = (
        "from maestro.workflows.engine import NodeOutcome\n"
        'CASES = [NodeOutcome("n", untrusted_input=True)]\n\n\n'
        "def test_reads():\n    assert not QueryResult().untrusted_input\n"
    )
    view = type(base)(base.root, frozenset((*base.tracked, path)))
    per_site = (UnaffectedSite(path, "test_reads", "different symbol: QueryResult.untrusted_input"),)
    shown = [
        s.locator for s in sweep_references(view, [DELETE_FIELD], unaffected=per_site).sites
        if s.path == path
    ]
    assert shown == [path]
    whole = (UnaffectedSite(path, "", "different symbol: QueryResult.untrusted_input"),)
    cleared = sweep_references(view, [DELETE_FIELD], unaffected=whole).sites
    assert [s for s in cleared if s.path == path] == []


def test_sweep_reader_defines_misses_an_absent_module(mem_fs: dict[str, str]) -> None:
    view = build_tree(mem_fs).view
    reader = rs._SweepReader(view)
    assert reader.defines("maestro.sdk", "QueryResult") is not None
    assert reader.defines("maestro.nowhere", "QueryResult") is None


def test_only_a_whole_file_disclaim_covers_the_module_level_site() -> None:
    disclaim = (UnaffectedSite("tests/t.py", "test_a", "different symbol: Other.w"),)
    module_level = ReferenceSite("w", "delete", "tests/t.py")
    assert rs._disclaimed(module_level, disclaim) is False
    whole = (UnaffectedSite("tests/t.py", "", "different symbol: Other.w"),)
    assert rs._disclaimed(module_level, whole) is True
    assert rs._disclaimed(ReferenceSite("w", "delete", "tests/t.py", "test_b"), disclaim) is False
    assert rs._disclaimed(ReferenceSite("w", "delete", "tests/u.py"), disclaim) is False


def test_a_modify_word_site_is_never_disclaimed() -> None:
    # V4 accepts a disclaim only at a deleted word's site, so the sweep must
    # keep showing a modify-word site the author tried to disclaim.
    whole = (UnaffectedSite("tests/t.py", "", "different symbol: Other.fan_out"),)
    per_site = (UnaffectedSite("tests/t.py", "test_a", "different symbol: Other.fan_out"),)
    assert rs._disclaimed(ReferenceSite("fan_out", "modify", "tests/t.py"), whole) is False
    assert rs._disclaimed(ReferenceSite("fan_out", "modify", "tests/t.py", "test_a"), per_site) is False
