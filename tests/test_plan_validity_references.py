"""``plan_validity.check_references``: V4 ``unlisted-reference`` and V5 ``orphan-flag``."""

from __future__ import annotations

from pathlib import Path

import pytest

from maestro.planning import plan_validity as pv
from maestro.planning.plan_corpus import PlanDraft
from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_replay import ReplayContext
from maestro.planning.plan_validity import (
    Criterion,
    ValidityDraft,
    VirtualTree,
    check_references,
    closure_word,
    validate,
)
from maestro.tree_retrieval import ReferenceHits, TreeView

ROOT = Path("/fake/refs")
FILES = {
    "maestro/config.py": (
        "class Config:\n    grounding_enabled: bool = False\n    shared_enabled: bool = True\n"
    ),
    "maestro/config_settings.py": "MAP = {'grounding_enabled': 1}\n",
    "maestro/spec.py": (
        "def problem_ref_from_spec(config):\n"
        "    if config.grounding_enabled:\n"
        "        return config.shared_enabled\n"
        "    return None\n\n"
        "class Holder:\n"
        "    def gone(self, config):\n"
        "        return config.grounding_enabled\n\n"
        "def keeper(config):\n"
        "    return config.shared_enabled\n"
    ),
    "maestro/user.py": "from maestro.spec import problem_ref_from_spec\n",
    "maestro/other.py": (
        "from maestro.config import Config\n\n"
        "def x(config: Config):\n    return config.shared_enabled\n"
    ),
    "maestro/broken.py": "def (:\n",
    "maestro/flags.py": "FLAG = 'grounding_enabled'  # a mention, not a read\n",
    "maestro/notes.md": "grounding_enabled is a flag\n",
    "maestro/oldmod.py": "VALUE = 1\n",
    "maestro/pkg/__init__.py": "",
    "maestro/importer.py": "import maestro.oldmod\nimport maestro.pkg\n",
    "maestro/parent_importer.py": "from maestro import oldmod\n",
    "maestro/stem_mention.py": "oldmod = 1  # a stem without the parent import\n",
    "tests/test_spec.py": "from maestro.spec import problem_ref_from_spec\n",
    "tests/test_config_guard.py": "FIELDS = ['grounding_enabled']\n",
    "docs/spec.md": "`problem_ref_from_spec` and `keeper` are documented.\n",
}


@pytest.fixture
def tree(mem_fs: dict[str, str]) -> VirtualTree:
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    return VirtualTree(TreeView(ROOT, frozenset(FILES)))


def _draft(*edits: PlanEdit) -> ValidityDraft:
    return ValidityDraft(
        title="Remove the spec helper", edits=edits, existing_owner=None,
        criteria=(Criterion("a", "tests/test_spec.py"),),
    )


def _reasons(draft: ValidityDraft, tree: VirtualTree) -> list[str]:
    return [d.reason for d in check_references(draft, tree)]


DELETE_HELPER = PlanEdit("maestro/spec.py", "problem_ref_from_spec", "delete")
CLEAR_FLAG = PlanEdit("maestro/config.py", "Config.grounding_enabled", "modify")


def test_closure_word() -> None:
    assert closure_word(PlanEdit("maestro/a.py", "Cls.meth")) == "meth"
    assert closure_word(PlanEdit("maestro/a/b.py", "", "delete")) == "maestro.a.b"
    assert closure_word(PlanEdit("maestro/pkg/__init__.py", "", "delete")) == "maestro.pkg"
    assert closure_word(PlanEdit("docs/a.md", "", "delete")) is None
    assert closure_word(PlanEdit("maestro/a.py", "", "modify")) is None


def test_delete_with_unlisted_test_reference_is_refused(tree: VirtualTree) -> None:
    assert _reasons(_draft(DELETE_HELPER, CLEAR_FLAG), tree) == [
        "[invalid:V4:unlisted-reference:problem_ref_from_spec@2 unlisted:maestro/user.py,tests/test_spec.py]",
    ]


def test_delete_listing_every_reference_passes(tree: VirtualTree) -> None:
    draft = _draft(
        DELETE_HELPER, CLEAR_FLAG,
        PlanEdit("maestro/user.py", "", "modify"),
        PlanEdit("tests/test_spec.py", "", "modify"),
    )
    assert check_references(draft, tree) == ()


def test_docs_only_reference_never_refuses(tree: VirtualTree) -> None:
    # ``keeper`` is named only in its own file and in docs.
    assert _reasons(_draft(PlanEdit("maestro/spec.py", "keeper", "delete")), tree) == []


def test_modify_reference_never_refuses(tree: VirtualTree) -> None:
    assert check_references(_draft(PlanEdit("maestro/spec.py", "problem_ref_from_spec")), tree) == ()


def test_non_python_symbol_delete_never_refuses(tree: VirtualTree) -> None:
    # Dropping a TOML pin removes no Python identifier, though readers share its name.
    draft = _draft(PlanEdit("maestro.prod.toml", "loop.shared_enabled", "delete"))
    assert check_references(draft, tree) == ()


def test_whole_module_delete_uses_dotted_name(tree: VirtualTree) -> None:
    assert _reasons(_draft(PlanEdit("maestro/oldmod.py", "", "delete")), tree) == [
        "[invalid:V4:unlisted-reference:maestro.oldmod@2 unlisted:maestro/importer.py,maestro/parent_importer.py]",
    ]
    assert _reasons(_draft(PlanEdit("maestro/pkg/__init__.py", "", "delete")), tree) == [
        "[invalid:V4:unlisted-reference:maestro.pkg@1 unlisted:maestro/importer.py]",
    ]


def test_orphaned_config_reader_is_refused(tree: VirtualTree) -> None:
    draft = _draft(
        DELETE_HELPER, PlanEdit("maestro/spec.py", "Holder.gone", "delete"),
        PlanEdit("maestro/user.py"), PlanEdit("tests/test_spec.py"),
    )
    # The test guard, config_settings, a string and a note naming the field are not readers.
    assert _reasons(draft, tree) == ["[invalid:V5:orphan-flag:grounding_enabled]"]


def test_orphan_flag_cleared_by_config_edit(tree: VirtualTree) -> None:
    draft = _draft(
        DELETE_HELPER, PlanEdit("maestro/spec.py", "Holder.gone", "delete"),
        PlanEdit("maestro/user.py"), PlanEdit("tests/test_spec.py"), CLEAR_FLAG,
    )
    assert check_references(draft, tree) == ()


def test_orphan_flag_cleared_by_predecessor_config_edit(tree: VirtualTree) -> None:
    """An earlier slice's ``maestro/config.py`` edit names the field for V5 too."""
    draft = _draft(
        DELETE_HELPER, PlanEdit("maestro/spec.py", "Holder.gone", "delete"),
        PlanEdit("maestro/user.py"), PlanEdit("tests/test_spec.py"),
    )
    chained = VirtualTree(tree.view, predecessor_edits=(CLEAR_FLAG,))
    assert check_references(draft, chained) == ()


def test_other_reader_keeps_flag_alive(tree: VirtualTree) -> None:
    # Holder.gone still reads grounding_enabled in the same file.
    draft = _draft(DELETE_HELPER, PlanEdit("maestro/user.py"), PlanEdit("tests/test_spec.py"))
    assert check_references(draft, tree) == ()


def test_whole_file_delete_counts_every_read(tree: VirtualTree) -> None:
    draft = _draft(
        PlanEdit("maestro/spec.py", "", "delete"), PlanEdit("maestro/user.py"),
        PlanEdit("tests/test_spec.py"), PlanEdit("maestro/importer.py"),
    )
    # shared_enabled survives in maestro/other.py; grounding_enabled does not.
    assert _reasons(draft, tree) == ["[invalid:V5:orphan-flag:grounding_enabled]"]


def test_uncheckable_deletes_refuse_nothing(tree: VirtualTree) -> None:
    edits = (
        PlanEdit("maestro/broken.py", "", "delete"),
        PlanEdit("maestro/spec.py", "Nope.gone", "delete"),
        PlanEdit("maestro/spec.py", "Holder.nope", "delete"),
        PlanEdit("maestro/config.py", "Config.shared_enabled", "delete"),
        PlanEdit("docs/spec.md", "", "delete"),
        PlanEdit("maestro.toml", "[loop] x", "delete"),
    )
    assert _reasons(_draft(*edits), tree) == [
        "[invalid:V4:unlisted-reference:shared_enabled@1 unlisted:maestro/other.py]",
    ]


def test_no_config_fields_no_orphan(mem_fs: dict[str, str]) -> None:
    mem_fs[str(ROOT / "maestro/a.py")] = "def f(c):\n    return c.x\n"
    tree = VirtualTree(TreeView(ROOT, frozenset({"maestro/a.py"})))
    assert check_references(_draft(PlanEdit("maestro/a.py", "f", "delete")), tree) == ()


def test_config_method_and_property_are_not_flags(mem_fs: dict[str, str]) -> None:
    files = {
        "maestro/config.py": (
            "from typing import ClassVar\n\n"
            "class Config:\n    flag: bool = False\n    KNOWN: ClassVar[int] = 1\n\n"
            "    def auth_label(self):\n        return ''\n\n"
            "    @property\n    def log_dir(self):\n        return ''\n"
        ),
        "maestro/user.py": (
            "def show(config):\n"
            "    return config.auth_label(), config.log_dir, config.KNOWN\n"
        ),
    }
    for rel, text in files.items():
        mem_fs[str(ROOT / rel)] = text
    tree = VirtualTree(TreeView(ROOT, frozenset(files)))
    assert check_references(_draft(PlanEdit("maestro/user.py", "show", "delete")), tree) == ()


def test_missing_config_module_has_no_fields(mem_fs: dict[str, str]) -> None:
    mem_fs[str(ROOT / "maestro/a.py")] = "def f(c):\n    return c.flag\n"
    tree = VirtualTree(TreeView(ROOT, frozenset({"maestro/a.py"})))
    assert check_references(_draft(PlanEdit("maestro/a.py", "f", "delete")), tree) == ()


def test_reader_in_unparseable_file_keeps_flag_alive(mem_fs: dict[str, str]) -> None:
    files = {
        "maestro/config.py": "class Config:\n    lone: bool = False\n",
        "maestro/a.py": "def f(c):\n    return c.lone\n",
        "maestro/b.py": "def (:\n c.lone\n",
    }
    for rel, text in files.items():
        mem_fs[str(ROOT / rel)] = text
    tree = VirtualTree(TreeView(ROOT, frozenset(files)))
    draft = _draft(PlanEdit("maestro/a.py", "f", "delete"), PlanEdit("maestro/b.py", "", "delete"))
    assert check_references(draft, tree) == ()


def test_truncated_reader_list_keeps_flag_alive(
    tree: VirtualTree, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pv, "reference_closure", lambda _v, words: tuple(
        ReferenceHits(w, (), 99) for w in words
    ))
    draft = _draft(DELETE_HELPER, PlanEdit("maestro/spec.py", "Holder.gone", "delete"))
    assert check_references(draft, tree) == ()


def test_validate_runs_references_after_targets(tree: VirtualTree) -> None:
    verdict = validate(_draft(DELETE_HELPER, CLEAR_FLAG), tree, require_verify_ref=False)
    assert [d.code for d in verdict.defects][:1] == ["unlisted-reference"]


def test_replay_adapters_skip_reference_check(
    tree: VirtualTree, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*_a: object, **_k: object) -> tuple[pv.Defect, ...]:
        raise AssertionError("replay must not run the reference check")

    monkeypatch.setattr(pv, "check_references", _boom)
    draft = PlanDraft(
        plan_id="p", title="Remove the spec helper", category="maintenance", rationale="r",
        proposed_changes=("delete problem_ref_from_spec",),
        files_affected=("maestro/spec.py",), acceptance_criteria=("a",),
        created_at="2026-12-01T00:00:00Z", source_task_id=None, parent_plan_id=None,
    )
    ctx = ReplayContext(
        cutoff="2026-12-01T00:00:00Z", tree=tree.view, prior_plans=(), prior_status={},
        prior_rejections=(),
    )
    for adapter in (pv.v4_targets, pv.v5_shape, pv.v6_criteria, pv.v4_v6):
        assert adapter(draft, ctx) in ("keep", "refuse")


def test_field_over_the_word_cap_is_presumed_read(
    tree: VirtualTree, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pv, "reference_closure", lambda _v, _words: ())
    draft = _draft(DELETE_HELPER, PlanEdit("maestro/spec.py", "Holder.gone", "delete"))
    assert check_references(draft, tree) == ()


def _tree_of(mem_fs: dict[str, str], files: dict[str, str]) -> VirtualTree:
    for rel, text in files.items():
        mem_fs[str(ROOT / rel)] = text
    return VirtualTree(TreeView(ROOT, frozenset(files)))


def test_test_file_delete_never_orphans_a_field(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/config.py": "class Config:\n    lone: bool = False\n",
        "tests/test_lone.py": "def test_lone(c):\n    assert c.lone is False\n",
    })
    draft = _draft(PlanEdit("tests/test_lone.py", "test_lone", "delete"))
    assert check_references(draft, tree) == ()


def test_word_over_the_path_cap_is_uncheckable(
    tree: VirtualTree, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pv, "reference_closure", lambda _v, words: tuple(
        ReferenceHits(w, ("tests/test_spec.py",), 500) for w in words
    ))
    assert check_references(_draft(PlanEdit("maestro/spec.py", "keeper", "delete")), tree) == ()
    module = _draft(PlanEdit("maestro/oldmod.py", "", "delete"))
    assert check_references(module, tree) == ()


def test_module_stem_over_the_path_cap_still_refuses_dotted_hits(
    tree: VirtualTree, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pv, "reference_closure", lambda _v, words: tuple(
        ReferenceHits(w, ("maestro/importer.py",), 1 if "." in w else 500) for w in words
    ))
    assert _reasons(_draft(PlanEdit("maestro/oldmod.py", "", "delete")), tree) == [
        "[invalid:V4:unlisted-reference:maestro.oldmod@1 unlisted:maestro/importer.py]",
    ]


def test_docs_hits_never_overflow_the_code_cap(
    tree: VirtualTree, mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The faked hit must really name ``keeper``: V4 now keeps only reference
    # lines, so a hit on a file that never names the word could never break.
    mem_fs[str(ROOT / "tests/test_spec.py")] = "from maestro.spec import keeper\n"
    docs = tuple(f"docs/d{i}.md" for i in range(5))
    monkeypatch.setattr(pv, "reference_closure", lambda _v, words: tuple(
        ReferenceHits(w, ("tests/test_spec.py",), 1, docs, 500) for w in words
    ))
    reasons = _reasons(_draft(PlanEdit("maestro/spec.py", "keeper", "delete")), tree)
    assert "[invalid:V4:unlisted-reference:keeper@1 unlisted:tests/test_spec.py]" in reasons


def test_bare_method_delete_orphans_its_flag(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/config.py": "class Config:\n    knob_enabled: bool = False\n",
        "maestro/engine.py": (
            "class Engine:\n    def _gone(self):\n        return self.config.knob_enabled\n"
        ),
    })
    bare = _draft(PlanEdit("maestro/engine.py", "_gone", "delete"))
    assert "[invalid:V5:orphan-flag:knob_enabled]" in _reasons(bare, tree)


def test_comment_or_string_mention_in_maestro_never_refuses(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/a.py": "def gone():\n    return 1\n",
        "maestro/b.py": "# gone is retired\nPROMPT = 'gone'\n",
        "maestro/c.py": "def f(gone=1):\n    return g(gone=gone)\n",
        "maestro/d.py": "def (:\n gone\n",
        "scripts/s.py": "from maestro.a import gone as g\n",
        "tests/test_a.py": "PATCH = 'maestro.a.gone'\n",
    })
    # c.py's ``gone`` argument and keyword never import maestro.a: an unbound
    # same-name identifier is evidence only. The unparseable d.py counts
    # conservatively; the scripts/ importer and the tests/ text match refuse.
    assert _reasons(_draft(PlanEdit("maestro/a.py", "gone", "delete")), tree) == [
        "[invalid:V4:unlisted-reference:gone@3 unlisted:maestro/d.py,scripts/s.py,tests/test_a.py]",
    ]


def test_unbound_same_name_identifiers_in_maestro_never_refuse(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/a.py": "class Holder:\n    def gone(self):\n        return 1\n\ndef top():\n    return 2\n",
        "maestro/method.py": "class Other:\n    def gone(self):\n        return self.gone\n",
        "maestro/attr.py": "def f(obj):\n    return obj.gone\n",
        "maestro/local.py": "def f():\n    gone = 1\n    return gone\n",
        "maestro/kwarg.py": "def f(g):\n    return g(gone=1)\n",
        "maestro/aside.py": "from maestro.a_sibling import gone\n",
        "maestro/deep.py": "from ......x import gone\n",
        "maestro/pkg/rel.py": "from .a import gone\n",
        "docs/a.md": "`gone` is documented\n",
    })
    for symbol in ("Holder.gone", "gone"):
        assert _reasons(_draft(PlanEdit("maestro/a.py", symbol, "delete")), tree) == []


def test_importer_of_the_defining_module_refuses(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/a.py": "def gone():\n    return 1\n",
        "maestro/b.py": "import maestro.a\n\ndef f():\n    return maestro.a.gone()\n",
        "maestro/c.py": "from maestro import a\n\ndef f():\n    return a.gone()\n",
        "maestro/d.py": "from . import a\n\ndef f():\n    return a.gone()\n",
        "maestro/sub/e.py": "from ..a import gone\n",
        "maestro/f.py": "from maestro.a import *\n\ndef f():\n    return gone()\n",
    })
    assert _reasons(_draft(PlanEdit("maestro/a.py", "gone", "delete")), tree) == [
        "[invalid:V4:unlisted-reference:gone@5 unlisted:maestro/b.py,maestro/c.py,maestro/d.py,+2 more]",
    ]


def test_member_reached_through_its_class_refuses(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/a.py": "class Holder:\n    def gone(self):\n        return 1\n",
        "maestro/reexport.py": "from maestro.a import Holder\n",
        "maestro/b.py": "from maestro.reexport import Holder\n\ndef f(h):\n    return Holder.gone(h)\n",
        "maestro/c.py": "import maestro.reexport as r\n\ndef f(h):\n    return r.Holder.gone(h)\n",
        "maestro/d.py": "def f(h):\n    return h().gone()\n",
    })
    expected = ["[invalid:V4:unlisted-reference:gone@2 unlisted:maestro/b.py,maestro/c.py]"]
    assert _reasons(_draft(PlanEdit("maestro/a.py", "Holder.gone", "delete")), tree) == expected
    # The bare-member form is owned by every class holding a member of that name.
    assert _reasons(_draft(PlanEdit("maestro/a.py", "gone", "delete")), tree) == expected


def test_tests_text_match_still_refuses(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/a.py": "def gone():\n    return 1\n",
        "tests/test_other.py": "def test_x(obj):\n    assert obj.gone is None\n",
    })
    assert _reasons(_draft(PlanEdit("maestro/a.py", "gone", "delete")), tree) == [
        "[invalid:V4:unlisted-reference:gone@1 unlisted:tests/test_other.py]",
    ]


def test_config_reads_outside_plumbing_keep_a_field_alive(mem_fs: dict[str, str]) -> None:
    config = (
        "class Config:\n    lone: bool = False\n"
        "    def validate(self):\n        return self.lone\n"
        "{extra}"
    )
    files = {"maestro/a.py": "def f(c):\n    return c.lone\n", "tests/test_a.py": "f\n"}
    plumbing_only = _tree_of(mem_fs, {**files, "maestro/config.py": config.format(extra="")})
    draft = _draft(PlanEdit("maestro/a.py", "f", "delete"), PlanEdit("tests/test_a.py"))
    assert _reasons(draft, plumbing_only) == ["[invalid:V5:orphan-flag:lone]"]
    used = config.format(extra="    def path(self):\n        return self.lone\nX = 1\n")
    mem_fs[str(ROOT / "maestro/config.py")] = used
    assert check_references(draft, VirtualTree(plumbing_only.view)) == ()


def test_overlapping_deletes_count_each_read_once(mem_fs: dict[str, str]) -> None:
    tree = _tree_of(mem_fs, {
        "maestro/config.py": "class Config:\n    lone: bool = False\n",
        "maestro/a.py": (
            "class Holder:\n    def gone(self, c):\n        return c.lone\n"
            "    def kept(self, c):\n        return c.lone\n"
        ),
    })
    gone = PlanEdit("maestro/a.py", "Holder.gone", "delete")
    assert check_references(_draft(gone, gone), tree) == ()
