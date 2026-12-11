"""``reference_precision``: which occurrences of a deleted name can be that symbol."""

from __future__ import annotations

import ast
import textwrap

from maestro.planning.reference_precision import (
    SymbolHome,
    _Scan,
    defined_names,
    reference_lines,
    symbol_home,
)

HOME = SymbolHome("maestro/eng.py", "maestro.eng", frozenset({"Owner"}))
TOP = SymbolHome("maestro/eng.py", "maestro.eng", frozenset())
#: ``(module, name)`` pairs the fake ``defines`` resolves, to the source of their definition.
DEFINED = {
    ("maestro.other", "Other"): "class Other: ...",
    ("maestro.other", "word"): "word = 1",
    ("maestro.eng", "fan_out"): "def fan_out(nodes, *, word): ...",
    ("maestro.other", "SubOwner"): "class SubOwner(Owner): ...",
    ("maestro.other", "make"): "def make(**kw): ...",
    ("maestro.other", "factory"): "factory = dict",
    ("maestro.other", "Alias"): "Alias = Owner",
    ("maestro.other", "Plain"): "Plain = Other",
    ("maestro.other", "Mid"): "class Mid(Base): ...",
    ("maestro.other", "Base"): "class Base(Owner): ...",
    ("maestro.other", "Leaf"): "class Leaf(Other): ...",
    ("maestro.other", "Opaque"): "class Opaque(Unknown): ...",
}


def _defines(module: str, name: str) -> ast.stmt | None:
    source = DEFINED.get((module, name))
    return None if source is None else ast.parse(source).body[0]


def _lines(
    source: str, home: SymbolHome = HOME, *, path: str = "maestro/user.py", strings: bool = False,
) -> list[int]:
    text = textwrap.dedent(source)
    module = ast.parse(text)
    found = reference_lines(
        module, text, "word", [home], path=path, strings=strings, defines=_defines,
    )
    return sorted(found)


# ── symbol_home ──


def test_symbol_home_dotted_member_is_owned_by_its_class() -> None:
    module = ast.parse("class Owner:\n    word: int = 0\n")
    assert symbol_home("maestro/eng.py", "Owner.word", module) == HOME


def test_symbol_home_bare_member_is_owned_by_each_holding_class() -> None:
    module = ast.parse("class Owner:\n    word = 1\nclass Else:\n    other = 2\n")
    assert symbol_home("maestro/eng.py", "word", module).owners == frozenset({"Owner"})


def test_symbol_home_top_level_and_unparsed_have_no_owner() -> None:
    assert symbol_home("maestro/eng.py", "word", ast.parse("def word(): ...\n")) == TOP
    assert symbol_home("maestro/eng.py", "word", None) == TOP


def test_symbol_home_package_init_module_name() -> None:
    assert symbol_home("maestro/pkg/__init__.py", "x", None).module == "maestro.pkg"


def test_defined_names_covers_defs_classes_and_assignments() -> None:
    module = ast.parse("def a(): ...\nclass B: ...\nc = 1\nd: int = 2\ne.f = 3\n")
    assert defined_names(module.body) == {"a", "B", "c", "d"}


# ── AC4: provably another symbol ──


def test_other_class_member_definition_and_assignment_are_dropped() -> None:
    assert _lines("""
        class Other:
            word: bool = False
            def word(self): ...
    """) == []


def test_owner_class_member_definition_counts() -> None:
    assert _lines("class Owner:\n    word: bool = False\n") == [2]


def test_top_level_definition_outside_the_home_file_is_dropped() -> None:
    assert _lines("def word(): ...\nword = 1\n", TOP) == []
    assert _lines("def word(): ...\n", TOP, path="maestro/eng.py") == [1]


def test_nested_local_definition_is_ambiguous() -> None:
    assert _lines("def f():\n    def word(): ...\n") == [2]


def test_parameter_outside_the_owner_class_is_dropped() -> None:
    assert _lines("""
        def fan_out(nodes, word=False, *a, **k):
            return lambda word: word
        class Other:
            def m(self, word): ...
    """) == []


def test_parameter_of_an_owner_method_counts() -> None:
    assert _lines("class Owner:\n    def __init__(self, word): ...\n") == [2]


def test_parameter_is_always_dropped_for_a_top_level_symbol() -> None:
    assert _lines("class Owner:\n    def m(self, word): ...\n", TOP) == []


def test_keyword_at_a_locally_defined_function_is_dropped() -> None:
    assert _lines("def run(x): ...\nclass Plain: ...\nrun(word=True)\nPlain(word=1)\n") == []


def test_keyword_at_a_local_subclass_of_the_owner_or_kwargs_forwarder_counts() -> None:
    assert _lines("""
        class Sub(Owner):
            pass
        def make(**kw):
            return Owner("n", **kw)
        Sub(word=True)
        make(word=True)
    """) == [6, 7]


def test_keyword_at_a_class_whose_init_forwards_kwargs_counts() -> None:
    assert _lines("""
        class Wrapper:
            def __init__(self, **kw):
                self.o = Owner("n", **kw)
        class Shut:
            def __init__(self, x): ...
            def other(self, **kw): ...
        def t():
            Wrapper(word=True)
            Shut(word=True)
    """) == [9]


def test_keyword_at_a_class_inheriting_a_forwarding_init_counts() -> None:
    assert _lines("""
        class Base:
            def __init__(self, **kw):
                self.o = Owner("n", **kw)
        class Wrapper(Base):
            pass
        class Plain:
            def __init__(self, x): ...
        class Shut(Plain):
            pass
        def t():
            Wrapper(word=True)
            Shut(word=True)
    """) == [12]


def test_keyword_at_a_decorated_def_or_class_counts() -> None:
    assert _lines("""
        def deco(f):
            return Owner
        @deco
        def make(): ...
        @deco
        class Made: ...
        make(word=True)
        Made(word=True)
    """) == [8, 9]


def test_keyword_at_a_dataclass_decorated_class_is_dropped() -> None:
    assert _lines("""
        import dataclasses
        @dataclass
        class A: ...
        @dataclasses.dataclass(frozen=True)
        class B: ...
        A(word=1)
        B(word=2)
    """) == []


def test_keyword_at_an_imported_subclass_or_kwargs_forwarder_counts() -> None:
    assert _lines("""
        from maestro.other import SubOwner, make
        SubOwner(word=1)
        make(word=2)
    """) == [3, 4]


def test_keyword_at_an_imported_assigned_name_counts() -> None:
    """An alias whose value does not resolve to a non-owner def or class may
    still construct the owner, so its keyword stays ambiguous."""
    assert _lines("from maestro.other import factory\nfactory(word=1)\n") == [2]


def test_keyword_at_an_imported_alias_of_the_owner_counts() -> None:
    assert _lines("from maestro.other import Alias\nAlias(word=1)\n") == [2]


def test_keyword_at_an_alias_of_a_plain_class_is_dropped() -> None:
    assert _lines("from maestro.other import Plain\nPlain(word=1)\n") == []


def test_two_level_subclass_of_the_owner_counts() -> None:
    assert _lines("""
        class A(Owner): ...
        class B(A):
            def m(self):
                return self.word
        B(word=1)
    """) == [5, 6]


def test_imported_two_level_subclass_counts_and_a_resolved_other_drops() -> None:
    assert _lines("""
        from maestro.other import Leaf, Mid, Opaque
        Mid(word=1)
        Leaf(word=2)
        Opaque(word=3)
    """) == [3, 5]


def test_subscripted_owner_base_counts() -> None:
    assert _lines("""
        class A(Owner[int]):
            def m(self):
                return self.word
    """) == [4]


def test_builtin_and_stdlib_bases_are_not_owner_based() -> None:
    assert _lines("""
        import enum
        from dataclasses import dataclass
        class A(Exception, enum.Enum, dataclass):
            word = 1
            def m(self):
                return self.word
    """) == []


def test_project_module_sharing_a_stdlib_name_is_not_stdlib() -> None:
    assert _lines("""
        from maestro import email
        class A(email.Base):
            def m(self):
                return self.word
    """) == [5]


def test_unresolvable_or_dynamic_base_counts_as_possibly_owner_based() -> None:
    assert _lines("""
        import thirdparty
        class A(Mystery):
            word = 1
        class B(thirdparty.Base):
            word = 2
        class C(make_base()):
            word = 3
    """) == [4, 6, 8]


def test_class_member_of_a_top_level_delete_never_derives() -> None:
    assert _lines("class A(Mystery):\n    word = 1\n", TOP) == []


def test_member_redeclared_in_a_subclass_of_the_owner_counts() -> None:
    assert _lines("class Sub(Owner):\n    word: bool = False\n") == [2]


def test_class_pattern_keyword_follows_the_keyword_rules() -> None:
    assert _lines("""
        from maestro.other import Other
        match o:
            case Owner(word=True):
                pass
            case Other(word=True):
                pass
            case x.Unknown(word=1, other=2):
                pass
    """) == [4, 8]


def test_too_deep_module_counts_every_line_naming_the_word() -> None:
    text = "x = " + " + ".join(["a"] * 3000) + "\ny = word  # word\nz = 1\n"
    module = ast.parse(text)
    found = reference_lines(
        module, text, "word", [HOME], path="maestro/user.py", strings=False, defines=_defines,
    )
    assert found == frozenset({2})


def test_keyword_at_an_imported_other_function_or_class_is_dropped() -> None:
    assert _lines("""
        from maestro.other import Other
        from maestro.eng import fan_out as fo
        Other(word=1)
        fo(word=2)
    """) == []


def test_keyword_never_names_a_top_level_function() -> None:
    assert _lines("unknown(word=1)\n", TOP) == []


def test_bare_name_of_a_member_outside_the_owner_class_is_dropped() -> None:
    assert _lines("def f(o):\n    word = o\n    return word\n") == []


def test_import_of_a_member_name_is_dropped() -> None:
    assert _lines("from maestro.eng import word\n") == []


def test_import_from_another_defining_module_is_dropped() -> None:
    assert _lines("from maestro.other import word\n", TOP) == []


def test_comment_never_counts() -> None:
    assert _lines("x = 1  # word is gone\n", strings=True) == []


def test_string_written_as_other_dot_word_is_dropped() -> None:
    assert _lines('class QueryResult: ...\nX = "QueryResult.word stays"\n', strings=True) == []
    assert _lines('from maestro.other import Leaf\nX = "Leaf.word"\n', strings=True) == []


def test_string_patch_target_through_a_consumer_module_counts() -> None:
    source = 'patch("maestro.consumer.word")\n'
    assert _lines(source, TOP, strings=True) == [1]


def test_string_qualified_by_an_owner_subclass_or_unresolved_name_counts() -> None:
    source = 'class SubOwner(Owner): ...\nA = "pkg.SubOwner.word"\nB = "o.word"\nC = "Else.word"\n'
    assert _lines(source, strings=True) == [2, 3, 4]


def test_self_attribute_in_an_unrelated_class_is_dropped() -> None:
    assert _lines("class Other:\n    word = 1\n    def m(self):\n        return self.word\n") == []


# ── AC5: ambiguous, still counts ──


def test_attribute_on_an_unknown_receiver_counts_on_its_last_line() -> None:
    assert _lines("y = (o\n     .word)\n") == [2]


def test_self_attribute_in_owner_or_subclass_counts() -> None:
    assert _lines("""
        class Owner:
            def m(self):
                return self.word
        class Sub(base.Owner):
            def m(self):
                return cls.word
    """) == [4, 7]


def test_keyword_at_an_unresolved_callee_counts() -> None:
    assert _lines("""
        import dataclasses
        from maestro.unknown import thing
        dataclasses.replace(o, word=1)
        o.method(word=2)
        thing(word=3)
    """) == [4, 5, 6]


def test_keyword_at_the_owner_constructor_counts() -> None:
    assert _lines("Owner(word=1)\nmod.Owner(word=2)\n") == [1, 2]


def test_keyword_at_a_function_imported_under_an_owner_name_counts() -> None:
    assert _lines("from maestro.other import Owner as Alias\nAlias(word=1)\n") == [2]


def test_class_statement_keyword_is_ambiguous() -> None:
    assert _lines("class K(Base, word=1): ...\n") == [1]


def test_owner_dot_word_counts() -> None:
    assert _lines("x = Owner.word\n") == [1]


def test_bare_name_inside_the_owner_class_counts() -> None:
    assert _lines("class Owner:\n    x = word\n") == [2]


def test_bare_name_of_a_top_level_symbol_counts() -> None:
    assert _lines("y = word\n", TOP) == [1]


def test_import_of_a_top_level_symbol_from_its_home_counts() -> None:
    assert _lines("from maestro.eng import word\nimport pkg.word\nimport x as word\n", TOP) == [1, 2, 3]


def test_strings_bare_dotted_and_multiline_count() -> None:
    source = 'A = "word"\nB = "pkg.Owner.word"\nC = """\nline\nhas word\n"""\nD = "eng.word"\n'
    assert _lines(source, strings=True) == [1, 2, 5, 7]


def test_strings_off_ignores_string_constants() -> None:
    assert _lines('A = "word"\n') == []


def test_string_columns_are_utf8_byte_offsets() -> None:
    assert _lines('A = ("é", "word")\n', strings=True) == [1]


def test_decorators_annotations_returns_and_defaults_are_visited() -> None:
    assert _lines("""
        @deco(o.word)
        def f(a: o.word = o.word, *, b=o.word) -> o.word: ...
    """) == [2, 3]


def test_self_attribute_in_a_class_based_on_the_owner_by_name_counts() -> None:
    assert _lines("class Sub(Owner):\n    def m(self):\n        return self.word\n") == [3]


def test_relative_import_resolves_against_the_file_package() -> None:
    # ``from .other import word`` in maestro/user.py is maestro.other: it defines word.
    assert _lines("from .other import word\n", TOP) == []
    # ``from . import word`` names the package itself, which defines nothing here.
    assert _lines("from . import word\n", TOP) == [1]
    # A relative import climbing past the root resolves to no module.
    assert _lines("from ....x import word\n", TOP) == [1]


def test_imported_base_resolves_through_its_module() -> None:
    assert _lines("""
        from maestro.other import Base, Leaf, factory
        class A(Base):
            word = 1
        class B(Leaf):
            word = 2
        class C(factory):
            word = 3
    """) == [4, 8]


def test_base_chain_past_the_resolve_depth_counts() -> None:
    chain = "class C0(Other): ...\n" + "".join(
        f"class C{i}(C{i - 1}): ...\n" for i in range(1, 7)
    )
    assert _lines(chain + "class Z(C6):\n    word = 1\n") == [9]


def test_keyword_at_a_class_shadowing_its_stdlib_base_is_dropped() -> None:
    # ``class Formatter(logging.Formatter)`` must not resolve its attribute
    # base back to itself (an unbounded self-loop whose RecursionError fell
    # back to counting every word line), so the other class's member is dropped.
    assert _lines("""
        import logging
        class Formatter(logging.Formatter):
            pass
        def t():
            Formatter(word=True)
        class Holder:
            word = 1
    """) == []


def test_keyword_at_a_local_assignment_alias_stays_ambiguous() -> None:
    # ``Alias`` is a top-level assignment, not a def or class, so the callee
    # never resolves and the keyword line is kept as ambiguous.
    scan_lines = _lines("""
        class A0: ...
        class A1(A0): ...
        class A2(A1): ...
        class A3(A2): ...
        class A4(A3): ...
        class A5(A4): ...
        Alias = A5
        def t():
            Alias(word=True)
    """)
    assert scan_lines == [10]


def test_class_forwarding_past_the_hop_budget_stays_ambiguous() -> None:
    # Drives the defensive ``depth <= 0`` bound directly: ``may_be_owner``
    # shadows it on the callee path, so a resolvable class base at zero
    # remaining hops counts as possibly forwarding.
    module = ast.parse("class Base: ...\nclass Child(Base): ...\n")
    scan = _Scan("maestro/eng.py", "word", [HOME], lambda *_: None, module)
    child = module.body[1]
    assert isinstance(child, ast.ClassDef)
    assert scan.class_forwards(child, None, 0) is True
    assert scan.class_forwards(child, None, 1) is False


def test_self_attribute_in_a_possible_mixin_of_the_owner_counts() -> None:
    """A class binding no member of that name may be mixed into the owner."""
    assert _lines("class _Mixin:\n    def m(self):\n        return self.word\n") == [3]


def test_self_attribute_in_a_class_assigning_its_own_member_is_dropped() -> None:
    assert _lines("""
        class Other:
            def __init__(self):
                self.other: int = 0
                self.word = 1
            def m(self):
                return self.word
    """) == []


def test_import_of_a_stdlib_name_is_another_symbol() -> None:
    assert _lines("from json import word\n", TOP) == []
