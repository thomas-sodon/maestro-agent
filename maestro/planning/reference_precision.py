"""Which occurrences of a deleted symbol's name can be that symbol (proposal 163, V4).

The V4 reference check (:func:`maestro.planning.plan_validity.check_references`)
and the second-turn sweep (:func:`maestro.planning.reference_sweep.sweep_references`)
find candidate files by a whole-word text search for a deleted symbol's last
name segment. This module narrows a candidate file to the lines whose
occurrence the syntax alone does not prove to be a *different* symbol that only
shares the name.

- :class:`SymbolHome` / :func:`symbol_home` — where a deleted symbol lives: its
  file, dotted module and owning class names (empty for a top-level symbol).
- :func:`reference_lines` — the line numbers of a parsed module on which the
  word may still be the deleted symbol.

The rules are syntax only; a receiver's type is never inferred, so
``x.word`` on an unknown ``x`` stays ambiguous and counts. Pure: no I/O of its
own (the caller's ``defines`` callback reads other modules), no SDK import.
"""

from __future__ import annotations

import ast
import builtins
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

#: ``defines(dotted_module, name)``: the top-level statement of that module
#: binding *name*, or ``None`` when it binds none (or no such module parses).
Defines = Callable[[str, str], "ast.stmt | None"]

_SELF_NAMES = frozenset({"self", "cls"})
_QUALIFIER_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\.$")


def module_name(path: str) -> str:
    """The dotted module name of the ``.py`` file *path* (a package by its dir)."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def defined_names(body: Sequence[ast.stmt]) -> set[str]:
    """The names a statement list binds by def, class or simple assignment."""
    names: set[str] = set()
    for stmt in body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            names.update(t.id for t in stmt.targets if isinstance(t, ast.Name))
        elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
            names.add(stmt.target.id)
    return names


def top_definition(body: Sequence[ast.stmt], name: str) -> ast.stmt | None:
    """The last statement of *body* binding *name* (as :func:`defined_names` counts)."""
    found: ast.stmt | None = None
    for stmt in body:
        if name in defined_names([stmt]):
            found = stmt
    return found


def module_definition(
    dotted: str, name: str, load: Callable[[str], ast.Module | None],
) -> ast.stmt | None:
    """The top-level binding of *name* in module *dotted*, its ``.py`` or
    ``__init__.py`` file parsed by *load* (``None`` when absent or unparseable)."""
    base = dotted.replace(".", "/")
    for path in (f"{base}.py", f"{base}/__init__.py"):
        module = load(path)
        if module is not None:
            return top_definition(module.body, name)
    return None


@dataclass(frozen=True)
class SymbolHome:
    """Where a deleted symbol lives: its file, module and owning class names."""

    path: str
    module: str
    owners: frozenset[str]


def symbol_home(path: str, symbol: str, module: ast.Module | None) -> SymbolHome:
    """The home of *symbol* in *path* (parsed as *module*).

    ``Class.member`` is owned by ``Class``; an undotted name with no
    module-level match is owned by each class holding a member of that name.
    """
    owner, _, last = symbol.rpartition(".")
    owners: set[str] = {owner.rpartition(".")[2]} if owner else set()
    if not owner and module is not None and last not in defined_names(module.body):
        owners = {
            stmt.name for stmt in module.body
            if isinstance(stmt, ast.ClassDef) and last in defined_names(stmt.body)
        }
    return SymbolHome(path, module_name(path), frozenset(owners))


def absolute_from(path: str, node: ast.ImportFrom) -> str:
    """The absolute module an ``ImportFrom`` in *path* names (relative forms resolved)."""
    if not node.level:
        return node.module or ""
    package = list(PurePosixPath(path).parts[:-1])
    if node.level - 1 > len(package):
        return ""
    base = package[:len(package) - (node.level - 1)]
    return ".".join([*base, *([node.module] if node.module else [])])


#: How many class or alias hops :meth:`_Scan.may_be_owner` follows before it
#: gives up and treats the class as possibly owner-based.
_RESOLVE_DEPTH = 4
_BUILTIN_CLASSES = frozenset(
    name for name, value in vars(builtins).items() if isinstance(value, type)
)


def _base_name(base: ast.expr) -> str | None:
    """The last name of a base expression (``Owner[int]`` looks through to ``Owner``)."""
    if isinstance(base, ast.Subscript):
        base = base.value
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return None


def _stdlib(dotted: str) -> bool:
    return dotted.partition(".")[0] in sys.stdlib_module_names


def _own_members(cls: ast.ClassDef) -> set[str]:
    """The names *cls*'s body binds, plus ``self.<name>`` assignments in its methods."""
    names = defined_names(cls.body)
    for node in ast.walk(cls):
        targets: list[ast.expr] = []
        if isinstance(node, ast.Assign):
            targets = list(node.targets)
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        names.update(
            t.attr for t in targets
            if isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
            and t.value.id in _SELF_NAMES
        )
    return names


_FORWARDING_DUNDERS = frozenset({"__init__", "__new__", "__call__"})
#: Standard-library decorators that return the class or def they decorate.
_TRANSPARENT_DECORATORS = frozenset(
    {"dataclass", "total_ordering", "final", "runtime_checkable", "unique"},
)


def _transparent_decorator(decorator: ast.expr) -> bool:
    """Whether *decorator* (bare, dotted, or called) is a standard-library
    decorator that returns its target unchanged in kind."""
    target = decorator.func if isinstance(decorator, ast.Call) else decorator
    name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", None)
    return name in _TRANSPARENT_DECORATORS


class _Scan:
    """One pass over a module collecting the reference lines of one word."""

    def __init__(
        self, path: str, word: str, homes: Sequence[SymbolHome], defines: Defines,
        module: ast.Module,
    ) -> None:
        self.path = path
        self.word = word
        self.owners = frozenset().union(*(h.owners for h in homes))
        self.top = any(not h.owners for h in homes)
        self.home_paths = frozenset(h.path for h in homes)
        self.home_modules = frozenset(h.module for h in homes)
        self.defines = defines
        self.lines: set[int] = set()
        self.handled: set[int] = set()
        self.top_defs: dict[str, ast.stmt] = {
            stmt.name: stmt for stmt in module.body
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        }
        self.imported: dict[str, tuple[str, str]] = {}
        for node in ast.walk(module):
            if isinstance(node, ast.ImportFrom):
                source = absolute_from(path, node)
                for alias in node.names:
                    self.imported[alias.asname or alias.name] = (source, alias.name)

    def add(self, line: int | None) -> None:
        if line is not None:
            self.lines.add(line)

    # ── the rules ──

    def on_definition(self, line: int, cls: ast.ClassDef | None, *, direct: bool) -> None:
        if direct and cls is not None:
            if self.may_be_owner(cls, None):
                self.add(line)
        elif direct:
            if self.path in self.home_paths:
                self.add(line)
        else:
            self.add(line)  # a nested local definition: ambiguous

    def on_parameter(self, node: ast.arg, method_of: str | None) -> None:
        if method_of is not None and method_of in self.owners:
            self.add(node.lineno)

    def on_keyword(self, node: ast.keyword, call: ast.Call) -> None:
        if self.callee_may_take(call.func):
            self.add(node.lineno)

    def on_match_class(self, node: ast.MatchClass) -> None:
        for attr, pattern in zip(node.kwd_attrs, node.kwd_patterns, strict=True):
            if attr == self.word and self.callee_may_take(node.cls):
                self.add(pattern.lineno)

    def callee_may_take(self, func: ast.expr) -> bool:
        """Whether a keyword (or a class-pattern keyword) at *func* may name the symbol."""
        callee = func.id if isinstance(func, ast.Name) else (
            func.attr if isinstance(func, ast.Attribute) else None
        )
        if callee is not None and callee in self.owners:
            return True
        if not self.owners:
            return False  # a keyword never names a top-level function
        if isinstance(func, ast.Name):
            local = self.top_defs.get(func.id)
            if local is not None:
                return self.may_forward(local, None, _RESOLVE_DEPTH)
            source = self.imported.get(func.id)
            if source is not None and source[1] not in self.owners:
                definition = self.defines(*source)
                if definition is not None and not self.may_forward(
                    definition, source[0], _RESOLVE_DEPTH,
                ):
                    return False
        return True

    # ── class and alias resolution ──
    # ``module`` is the dotted module a statement was read from; ``None`` is
    # the scanned file itself (its top-level defs and ``from`` imports).

    def resolve(self, name: str, module: str | None) -> tuple[ast.stmt | None, str | None, bool]:
        """``(definition, its module, external)`` for *name* as bound in *module*."""
        if module is not None:
            return self.defines(module, name), module, False
        local = self.top_defs.get(name)
        if local is not None:
            return local, None, False
        source = self.imported.get(name)
        if source is None:
            return None, None, False
        if _stdlib(source[0]):
            return None, None, True
        return self.defines(*source), source[0], False

    def may_forward(self, definition: ast.stmt, module: str | None, depth: int) -> bool:
        """Whether a call to *definition* may still pass a keyword on to an owner:
        a class that may be owner-based, a function taking ``**kwargs``, or an
        alias assignment, unless it is a bare name resolving to a def or class
        that may not. A decorated def or class may be replaced by anything, and a
        class whose ``__init__``/``__new__``/``__call__`` takes ``**kwargs`` may
        pass the keyword on (its own, or one inherited from a base it resolves),
        so both stay ambiguous."""
        if (
            isinstance(definition, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and any(not _transparent_decorator(d) for d in definition.decorator_list)
        ):
            return True
        if isinstance(definition, ast.ClassDef):
            return self.may_be_owner(definition, module, depth) or self.class_forwards(
                definition, module, depth,
            )
        if isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return definition.args.kwarg is not None
        value = definition.value if isinstance(definition, (ast.Assign, ast.AnnAssign)) else None
        if not isinstance(value, ast.Name) or value.id in self.owners or depth <= 0:
            return True
        target, home, _ = self.resolve(value.id, module)
        if isinstance(target, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            return self.may_forward(target, home, depth - 1)
        return True

    def class_forwards(self, cls: ast.ClassDef, module: str | None, depth: int) -> bool:
        """Whether *cls*, or a base the scanner resolves to a class within *depth*
        hops, defines an ``__init__``/``__new__``/``__call__`` taking ``**kwargs``."""
        if any(
            isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            and item.name in _FORWARDING_DUNDERS
            and item.args.kwarg is not None
            for item in cls.body
        ):
            return True
        # An attribute base (``logging.Formatter``) was already classified as
        # standard library by ``may_be_owner`` and cannot forward to an owner;
        # resolving its last name could loop back to *cls* itself.
        bases = (
            self.resolve(base.id, module)
            for base in (b.value if isinstance(b, ast.Subscript) else b for b in cls.bases)
            if isinstance(base, ast.Name)
        )
        # Past the hop budget a resolved class base stays ambiguous.
        return any(
            isinstance(target, ast.ClassDef)
            and (depth <= 0 or self.class_forwards(target, home, depth - 1))
            for target, home, _ in bases
        )

    def may_be_owner(
        self, cls: ast.ClassDef, module: str | None, depth: int = _RESOLVE_DEPTH,
    ) -> bool:
        """Whether *cls* is an owner or may derive from one, following local and
        imported bases *depth* hops; an unresolvable base counts as possibly
        owner-based, while a builtin or standard-library base does not."""
        if cls.name in self.owners:
            return True
        if not self.owners:
            return False  # a top-level symbol has no owner class to derive from
        return any(not self.base_is_other(base, module, depth) for base in cls.bases)

    def base_is_other(self, base: ast.expr, module: str | None, depth: int) -> bool:
        """Whether the base expression *base* provably is neither an owner nor derived from one."""
        name = _base_name(base)
        if name is None or name in self.owners:
            return False
        root = base.value if isinstance(base, ast.Subscript) else base
        if isinstance(root, ast.Attribute):
            head: ast.expr = root
            while isinstance(head, ast.Attribute):
                head = head.value
            return (
                isinstance(head, ast.Name)
                and head.id not in self.imported
                and _stdlib(head.id)
            )
        target, home, external = self.resolve(name, module)
        if external:
            return True
        if target is None:
            return name in _BUILTIN_CLASSES
        if isinstance(target, ast.ClassDef) and depth > 0:
            return not self.may_be_owner(target, home, depth - 1)
        return False

    def is_other_class(self, name: str) -> bool:
        """Whether *name*, as bound in the scanned file, provably is a class
        neither an owner nor based on one; an unresolved, module, variable or
        possibly owner-based qualifier is not."""
        if name in self.owners:
            return False
        target, home, _ = self.resolve(name, None)
        return isinstance(target, ast.ClassDef) and not self.may_be_owner(target, home)

    def on_attribute(self, node: ast.Attribute, cls: ast.ClassDef | None) -> None:
        value = node.value
        if (
            isinstance(value, ast.Name) and value.id in _SELF_NAMES and cls is not None
            and not self.may_be_owner(cls, None) and self.word in _own_members(cls)
        ):
            # Only a class that itself binds the word provably reads its own
            # member: an unrelated-looking class may be a mixin of the owner.
            return
        self.add(node.end_lineno or node.lineno)

    def on_name(self, node: ast.Name, owner_class: bool) -> None:
        if self.top or owner_class:
            self.add(node.lineno)

    def on_import_from(self, node: ast.ImportFrom, alias: ast.alias) -> None:
        if not self.top:
            return
        source = absolute_from(self.path, node)
        if source not in self.home_modules and (
            self.defines(source, self.word) is not None or _stdlib(source)
        ):
            return
        self.add(alias.lineno)

    # ── the walk ──

    def visit(
        self, node: ast.AST, cls: ast.ClassDef | None, in_owner: bool, method_of: str | None,
        *, direct: bool,
    ) -> None:
        word = self.word
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name == word:
                self.on_definition(node.lineno, cls, direct=direct)
            for deco in node.decorator_list:
                self.visit(deco, cls, in_owner, method_of, direct=False)
            if isinstance(node, ast.ClassDef):
                for expr in (*node.bases, *node.keywords):
                    self.visit(expr, cls, in_owner, method_of, direct=False)
                inner = in_owner or node.name in self.owners
                for stmt in node.body:
                    self.visit(stmt, node, inner, None, direct=True)
                return
            method = cls.name if (direct and cls is not None) else None
            self.visit_args(node.args, cls, in_owner, method)
            if node.returns is not None:
                self.visit(node.returns, cls, in_owner, method_of, direct=False)
            for stmt in node.body:
                self.visit(stmt, cls, in_owner, None, direct=False)
            return
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and direct:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name) and target.id == word:
                    self.handled.add(id(target))
                    self.on_definition(target.lineno, cls, direct=True)
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == word:
                    self.handled.add(id(kw))
                    self.on_keyword(kw, node)
        if isinstance(node, ast.keyword) and node.arg == word and id(node) not in self.handled:
            self.add(node.lineno)  # a class-statement keyword: ambiguous
        if isinstance(node, ast.MatchClass):
            self.on_match_class(node)
        if isinstance(node, ast.Attribute) and node.attr == word:
            self.on_attribute(node, cls)
        if isinstance(node, ast.Name) and node.id == word and id(node) not in self.handled:
            self.on_name(node, in_owner)
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == word:
                    self.on_import_from(node, alias)
            return
        if isinstance(node, ast.Import):
            for alias in node.names:
                if word in (alias.name.rpartition(".")[2], alias.asname):
                    self.add(alias.lineno)
            return
        if isinstance(node, ast.Lambda):
            self.visit_args(node.args, cls, in_owner, None)
            self.visit(node.body, cls, in_owner, method_of, direct=False)
            return
        for child in ast.iter_child_nodes(node):
            self.visit(child, cls, in_owner, method_of, direct=False)

    def visit_args(
        self, args: ast.arguments, cls: ast.ClassDef | None, in_owner: bool, method_of: str | None,
    ) -> None:
        every = [*args.posonlyargs, *args.args, *args.kwonlyargs]
        every += [a for a in (args.vararg, args.kwarg) if a is not None]
        for arg in every:
            if arg.arg == self.word:
                self.on_parameter(arg, method_of)
            if arg.annotation is not None:
                self.visit(arg.annotation, cls, in_owner, None, direct=False)
        for default in (*args.defaults, *(d for d in args.kw_defaults if d is not None)):
            self.visit(default, cls, in_owner, None, direct=False)


def _string_lines(
    module: ast.Module, text: str, word: str, other_class: Callable[[str], bool],
) -> set[int]:
    """The lines of string constants naming *word*, unless written ``Other.word``
    where *other_class* proves the qualifier ``Other`` names a different class."""
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])")
    lines = text.split("\n")
    found: set[int] = set()
    for node in ast.walk(module):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        # A parsed constant always carries its end position.
        end_line, end_col = node.end_lineno or node.lineno, node.end_col_offset or 0
        # ``col_offset`` counts UTF-8 bytes; slice the encoded lines.
        encoded = [line.encode("utf-8") for line in lines[node.lineno - 1:end_line]]
        if len(encoded) == 1:
            encoded[0] = encoded[0][node.col_offset:end_col]
        else:
            encoded[0] = encoded[0][node.col_offset:]
            encoded[-1] = encoded[-1][:end_col]
        segment = "\n".join(part.decode("utf-8", "replace") for part in encoded)
        for match in pattern.finditer(segment):
            qualifier = _QUALIFIER_RE.search(segment[:match.start()])
            if qualifier is not None and other_class(qualifier.group(1)):
                continue
            found.add(node.lineno + segment.count("\n", 0, match.start()))
    return found


def reference_lines(
    module: ast.Module,
    text: str,
    word: str,
    homes: Sequence[SymbolHome],
    *,
    path: str,
    strings: bool,
    defines: Defines,
) -> frozenset[int]:
    """The lines of *module* (the file *path*, source *text*) on which *word* may
    still be the deleted symbol at one of *homes*.

    Excluded, as provably another symbol: a definition of *word* inside a
    class neither an owner nor based on one, or at the top level of a non-home
    file; a parameter of any function but a direct method of an owner class; a
    keyword argument when the symbol is top-level, or at a call to a bare name
    resolving to a different function or class (defined at this file's top
    level, or ``from X import``-ed where ``defines(X, name)`` finds it) that is
    neither based on an owner nor takes ``**kwargs`` (for a class: no
    ``__init__``/``__new__``/``__call__`` of its own or of a resolved base takes
    ``**kwargs``), nor carries a decorator other than a standard-library one
    returning its target (``dataclass``, ``total_ordering``, ``final``,
    ``runtime_checkable``, ``unique``) — the same rule for a
    ``case Cls(word=...)`` class pattern; a ``self``/``cls`` attribute inside a
    class neither an owner nor based on one; a bare name of a class member
    outside its owner's class body; ``from X import word`` of a class member,
    or from a non-home module defining it; a comment; and (with *strings*) a
    string occurrence written ``Other.word`` where ``Other`` resolves in this
    file to a class neither an owner nor based on one. Everything else — ``x.word`` on
    an unknown receiver, a keyword at an unresolved callee or at the owner
    itself, ``Owner.word``, a bare or dotted string — counts. A module too deep
    to walk counts every line naming the word.
    """
    scan = _Scan(path, word, homes, defines, module)
    try:
        for stmt in module.body:
            scan.visit(stmt, None, False, None, direct=True)
    except RecursionError:
        # Too deep to walk (a long left-nested expression): every line naming
        # the word counts, so the file is never cleared by a crash.
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])")
        return frozenset(
            number for number, line in enumerate(text.split("\n"), 1) if pattern.search(line)
        )
    lines = set(scan.lines)
    if strings:
        lines |= _string_lines(module, text, word, scan.is_other_class)
    return frozenset(lines)
