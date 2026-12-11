"""``tree_retrieval.reference_closure``: the $0, path-only, unbudgeted reference scan."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from maestro import tree_retrieval
from maestro.tree_retrieval import (
    GREP_MAX_BYTES_SCANNED,
    REFERENCE_CLOSURE_MAX_DOC_PATHS,
    REFERENCE_CLOSURE_MAX_PATHS,
    REFERENCE_CLOSURE_MAX_WORDS,
    ReferenceHits,
    TreeView,
    reference_closure,
)

ROOT = Path("/fake/closure")


def _view(mem_fs: dict[str, str], files: dict[str, str]) -> TreeView:
    for rel, text in files.items():
        mem_fs[str(ROOT / rel)] = text
    return TreeView(ROOT, frozenset(files))


def test_closure_finds_referencing_test_files(mem_fs: dict[str, str]) -> None:
    # A file past grep_source's byte budget is still scanned.
    filler = "x = 1\n" * (GREP_MAX_BYTES_SCANNED // 6 + 1)
    view = _view(mem_fs, {
        "maestro/mod.py": "def problem_ref():\n    pass\n",
        "tests/a_big.py": filler,
        "tests/test_late.py": "from maestro.mod import problem_ref\n",
        "tests/test_prefix.py": "problem_ref_extra = 1\nmy_problem_ref = 2\n",
        "docs/x.md": "`problem_ref` is described here.\n",
        "README.md": "problem_ref at the root is outside the roots\n",
    })
    [hit] = reference_closure(view, ["problem_ref"])
    assert hit == ReferenceHits(
        "problem_ref", ("maestro/mod.py", "tests/test_late.py"), 2, ("docs/x.md",), 1,
    )


def test_closure_matches_dotted_module_and_overlapping_words(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "maestro/a.py": "import maestro.planning.gone\n",
        "maestro/b.py": "from maestro.planning.gone_too import x\ngone = 1\n",
    })
    hits = reference_closure(view, ["maestro.planning.gone", "gone"])
    assert hits == (
        ReferenceHits("maestro.planning.gone", ("maestro/a.py",), 1),
        ReferenceHits("gone", ("maestro/a.py", "maestro/b.py"), 2),
    )


def test_closure_is_bounded(mem_fs: dict[str, str]) -> None:
    count = REFERENCE_CLOSURE_MAX_PATHS + 5
    view = _view(mem_fs, {f"tests/test_{i:03}.py": "wanted()\n" for i in range(count)})
    words = ["wanted", *(f"w{i}" for i in range(REFERENCE_CLOSURE_MAX_WORDS + 3))]
    hits = reference_closure(view, words)
    assert len(hits) == REFERENCE_CLOSURE_MAX_WORDS
    assert hits[0].total == count
    assert len(hits[0].paths) == REFERENCE_CLOSURE_MAX_PATHS
    assert hits[0].paths[0] == "tests/test_000.py"
    assert hits[1] == ReferenceHits("w0", (), 0)


def test_closure_reads_each_file_once(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {"maestro/a.py": "alpha beta\n", "maestro/b.py": "gamma\n"})
    real = tree_retrieval._read_admitted
    reads: list[str] = []

    def _spy(v: TreeView, path: str) -> str | None:
        reads.append(path)
        return real(v, path)

    with patch.object(tree_retrieval, "_read_admitted", _spy):
        hits = reference_closure(view, ["alpha", "beta", "gamma"])
    assert reads == ["maestro/a.py", "maestro/b.py"]
    assert [h.total for h in hits] == [1, 1, 1]


def test_closure_skips_unadmitted(mem_fs: dict[str, str]) -> None:
    files = {
        "maestro/a.py": "target\n",
        "tests/data/x.py": "target\n",  # denied part
        "scripts/s.py": "target\n",  # scripts/ is a closure root (the mypy gate covers it)
        "deploy/d.py": "target\n",  # outside the closure roots
    }
    view = _view(mem_fs, files)
    untracked = TreeView(ROOT, frozenset({"maestro/a.py", "deploy/d.py", "tests/data/x.py"}))
    mem_fs[str(ROOT / "tests/untracked.py")] = "target\n"
    assert reference_closure(view, ["target"]) == (
        ReferenceHits("target", ("maestro/a.py", "scripts/s.py"), 2),
    )
    assert reference_closure(untracked, ["target"])[0].paths == ("maestro/a.py",)


def test_closure_skips_unreadable(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {"maestro/a.py": "target\n"})
    gone = TreeView(ROOT, frozenset({"maestro/a.py", "maestro/missing.py"}))
    assert reference_closure(gone, ["target"])[0].paths == ("maestro/a.py",)
    assert reference_closure(view, ["absent"]) == (ReferenceHits("absent", (), 0),)


def test_closure_rejects_non_identifier_words(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {"maestro/a.py": "a.*b ok\n"})
    assert reference_closure(view, ["a.*b", "", "1abc", "x y", "trailing."]) == ()
    assert reference_closure(view, ["ok", "ok", ".*"]) == (ReferenceHits("ok", ("maestro/a.py",), 1),)


def test_docs_hits_are_capped_apart_from_code(mem_fs: dict[str, str]) -> None:
    files = {f"docs/d{i:03}.md": "wanted\n" for i in range(REFERENCE_CLOSURE_MAX_PATHS + 5)}
    files["tests/test_z.py"] = "wanted()\n"
    [hit] = reference_closure(_view(mem_fs, files), ["wanted"])
    assert hit.paths == ("tests/test_z.py",)
    assert hit.total == 1
    assert len(hit.docs) == REFERENCE_CLOSURE_MAX_DOC_PATHS
    assert hit.docs_total == REFERENCE_CLOSURE_MAX_PATHS + 5


def test_claude_md_is_docs_evidence(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "CLAUDE.md": "The `wanted` invariant.\n",
        "README.md": "wanted at the root stays out\n",
        "tests/test_a.py": "wanted()\n",
    })
    assert reference_closure(view, ["wanted"]) == (
        ReferenceHits("wanted", ("tests/test_a.py",), 1, ("CLAUDE.md",), 1),
    )
    untracked = TreeView(ROOT, frozenset({"tests/test_a.py"}))
    assert reference_closure(untracked, ["wanted"])[0].docs == ()


def test_research_records_are_never_read(mem_fs: dict[str, str]) -> None:
    view = _view(mem_fs, {
        "docs/proposals/research/r.md": "wanted\n",
        "docs/proposals/core/p.md": "wanted\n",
    })
    real = tree_retrieval._read_admitted
    reads: list[str] = []

    def _spy(v: TreeView, path: str) -> str | None:
        reads.append(path)
        return real(v, path)

    with patch.object(tree_retrieval, "_read_admitted", _spy):
        [hit] = reference_closure(view, ["wanted"])
    assert reads == ["docs/proposals/core/p.md"]
    assert hit.docs == ("docs/proposals/core/p.md",)
