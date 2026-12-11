"""Deterministic V4-V6 plan validity checks with a typed obsolete refusal (proposal 163).

A pure, tree-reading validator that turns a plan draft into a typed
:class:`ValidityVerdict` over three criteria, at zero SDK cost:

* **V4 targets** (:func:`check_targets`) - every ``modify``/``delete`` path
  exists (tracked, or created by a predecessor slice), every named symbol
  resolves in its file, a ``create`` does not collide with a tracked path or an
  existing symbol, and a declared ``existing_owner`` resolves.
* **V4/V5 references** (:func:`check_references`) - a deleted symbol still
  named by an unlisted ``tests/`` file, or bound to it in an unlisted
  ``maestro/`` or ``scripts/`` file (importing its module, or reaching it
  through its owning class), is V4 ``unlisted-reference``. Only an occurrence
  the syntax does not prove to be a same-named other symbol counts
  (:mod:`maestro.planning.reference_precision`), and a file whose every
  reference site the author disclaims (``ValidityDraft.unaffected``, each
  checked to exist and carry a reason, else V4 ``unaffected-site-unknown`` /
  ``unaffected-site-reason``) is dropped. One still named at an
  undeclared site (a test function or method) of a listed ``tests/`` file is V4
  ``unlisted-site``; a Config field whose only reader is deleted, with no
  ``maestro/config.py`` edit naming it, is V5 ``orphan-flag``. A file an
  earlier slice of a chain edits (``VirtualTree.predecessor_edits``) counts as
  listed, and those edits cover sites and name Config fields. This is a
  deliberate file-level leniency, the same one a lone plan's own edits get: a
  predecessor's modify edit need not name the deleted word (a staged removal's
  caller migration edits the callers, not the symbol), so a predecessor edit on
  an unrelated symbol of that file also lists it, and the CI gate on the
  deleting slice's own PR is the backstop. Only delete
  edits refuse; ``docs/`` hits and modify edits are evidence only. The replay
  adapters do not run it.
* **V5 shape** (:func:`check_shape`) - at most :data:`MAX_CODE_FILES` code
  files (a declared forced call-site file, ``ValidityDraft.forced``, leaves
  the count only when every declaration is proven and at most
  :data:`MAX_FORCED_CALLSITE_FILES` are, else V5 ``forced-callsite-*`` after
  the ``files`` defect; a declared file carrying its own signature change -
  one another edited file references - is ``forced-callsite-home``; a
  ``forced_by`` home must be a non-test, non-doc ``.py`` file, and a
  ``delete`` must name a symbol that home defines), no unadmitted manifested
  experimental flag edited on a flag surface, and no production overlay pin
  left fighting an edited default.
* **V6 criteria** (:func:`check_criteria`) - the acceptance-criteria count
  (owned by :func:`maestro.types.validate_acceptance_criteria_count`), no
  placeholder title/criteria/changes, at least one ``verify_ref`` with every
  ``verify_ref`` resolving (each failure named; a new test in a file the plan
  only edits without a ``create`` is ``verify-ref-undeclared``) and none shared by two
  criteria (``verify-ref-duplicate``), and an optional injected scope gate.

:func:`validate` runs V4 then V5 then V6 over one shared per-call reader, so
each file is read and parsed at most once. :func:`record_invalid` is the one
writer: it persists a refused mint already ``obsolete`` through
``Memory.save_refused_plan`` with a bounded
``[invalid:V<n>:<code>:<subject>]`` reason and one ``plan_validity`` row in
``gate_activations.jsonl``. V3 (lineage) defects share the
:class:`Defect` shape but are produced by :mod:`maestro.planning.plan_lineage`.

The ``v4-targets`` / ``v5-shape`` / ``v6-criteria`` / ``v4-v6`` replay adapters
score the checks offline through ``plan-eval`` over a legacy projection
(:func:`legacy_draft`) of the stored :class:`PlanDraft`, which carries no
``verify_ref`` and no scope gate. Wired into no live path yet.
"""

from __future__ import annotations

import ast
import functools
import re
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from fnmatch import fnmatch
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal

from maestro.audit_checks import GateActivationBackend, log_gate_activation
from maestro.flag_lifecycle import (
    CUTOVER_FLAGS,
    EXPERIMENTAL_FLAGS,
    PROD_ONLY_CANARIES,
    PROD_ONLY_DISABLED,
    PROD_ONLY_OPERATIONAL,
    _flag_token_forms,
    _toml_location_by_field,
)
from maestro.planning.plan_corpus import PlanDraft
from maestro.planning.plan_edits import ForcedCallsite, PlanEdit, UnaffectedSite
from maestro.planning.reference_precision import (
    SymbolHome,
    absolute_from,
    defined_names,
    module_definition,
    reference_lines,
    symbol_home,
)
from maestro.planning.reference_sweep import (
    closure_word,
    enclosing_sites,
    site_covered,
)
from maestro.tree_retrieval import (
    ReferenceHits,
    TreeView,
    is_confined_locator,
    read_door_text,
    reference_closure,
    resolve_tool_path,
    shipped_cli_surface,
)
from maestro.types import validate_acceptance_criteria_count

if TYPE_CHECKING:
    from maestro.memory import EvolutionPlan, Memory
    from maestro.planning.plan_replay import ReplayContext, Verdict

#: The longest ``[invalid:...]`` reason (under ``memory._OBSOLETE_REASON_MAX_CHARS``).
INVALID_REASON_MAX_CHARS = 200
#: The ``gate_activations.jsonl`` gate name a refusal is logged under.
PLAN_VALIDITY_GATE = "plan_validity"
#: The ``gate_activations.jsonl`` action a refusal is logged with.
INVALID_ACTION = "invalid"
#: The most non-test, non-doc files one reviewable plan may touch.
MAX_CODE_FILES = 3
#: The most declared forced call-site files a plan may leave out of the
#: :data:`MAX_CODE_FILES` count (``[loop] plan_forced_callsites_enabled``).
MAX_FORCED_CALLSITE_FILES = 3

#: A private copy of ``evolution.UNPARSEABLE_PLAN_PLACEHOLDER`` (importing
#: ``maestro.evolution`` would break workflow import purity); a test pins equality.
_UNPARSEABLE_PLAN_TEXT = "(Could not parse structured plan from Claude response)"

_PLACEHOLDER_RE = re.compile(r"placeholder|TBD|TODO|N/A|\.\.\.|<\.\.\.>", re.IGNORECASE)
_DECLINE_RE = re.compile(r"(?:abstain:|decline to\b|no plan\b)", re.IGNORECASE)
_PYTHON_RE = re.compile(r"^python(?:3(?:\.\d+)?)?$")
#: pytest short/long options whose value is the next token (``-k foo``).
_PYTEST_VALUE_OPTS = frozenset(
    {"-k", "-m", "-p", "-c", "-o", "-W", "--deselect", "--ignore", "--rootdir",
     "--maxfail", "--tb", "--timeout", "--basetemp", "--confcutdir"},
)
_PARAM_ID_RE = re.compile(r"\[[^\]]*\]$")
_TEST_REF_RE = re.compile(r"^(tests/\S+\.py(?:::\S+)?)$")
_CLI_REF_RE = re.compile(r"^maestro\s+(\S+)")
_CREATE_WORD_RE = re.compile(r"\b(?:new|creat(?:e|es|ed|ing)|add(?:s|ed|ing)?|introduc(?:e|es|ed|ing))\b", re.IGNORECASE)
_CLI_PATH = "maestro/cli.py"
_CONFIG_PATH = "maestro/config.py"
_DEFAULTS_TOML = "maestro.toml"
_FLAG_SURFACES = frozenset(
    {_DEFAULTS_TOML, _CONFIG_PATH, "maestro/config_settings.py", "maestro/flag_lifecycle.py"},
)

#: Every manifested flag across the five lifecycle registries.
MANIFESTED_FLAGS: frozenset[str] = frozenset(
    entry.flag
    for registry in (
        EXPERIMENTAL_FLAGS, CUTOVER_FLAGS, PROD_ONLY_CANARIES,
        PROD_ONLY_DISABLED, PROD_ONLY_OPERATIONAL,
    )
    for entry in registry
)

#: ``(proposed_changes, distinct edit paths) -> (ok, detail)``.
ScopeCheck = Callable[[Sequence[str], Sequence[str]], tuple[bool, str]]
CriterionName = Literal["V3", "V4", "V5", "V6"]


@dataclass(frozen=True)
class Criterion:
    """One acceptance criterion and the optional test/CLI reference that verifies it."""

    text: str
    verify_ref: str | None = None


@dataclass(frozen=True)
class ValidityDraft:
    """The plan content the validator reads."""

    title: str
    edits: tuple[PlanEdit, ...]
    existing_owner: str | None
    criteria: tuple[Criterion, ...]
    proposed_changes: tuple[str, ...] = ()
    #: The author's disclaims of same-named sites (``[loop] plan_unaffected_sites_enabled``).
    unaffected: tuple[UnaffectedSite, ...] = ()
    #: The author's forced call-site files (``[loop] plan_forced_callsites_enabled``).
    forced: tuple[ForcedCallsite, ...] = ()


@dataclass(frozen=True)
class VirtualTree:
    """A tracked tree plus the :class:`PlanEdit` creates of predecessor slices.

    ``VCSClient.tracked_paths()`` returns ``frozenset()`` on a git failure, so an
    empty tracked set is refused here rather than read as "every path missing".
    """

    view: TreeView
    predecessor_creates: tuple[PlanEdit, ...] = ()
    #: Every edit of the earlier slices of a chain: a file one of them edits
    #: counts as listed for V4 references, and its edits cover sites.
    predecessor_edits: tuple[PlanEdit, ...] = ()

    def __post_init__(self) -> None:
        if not self.view.tracked:
            raise ValueError("VirtualTree needs a non-empty tracked set")


@dataclass(frozen=True)
class Defect:
    """One failed check: its criterion, a short code, and an optional subject."""

    criterion: CriterionName
    code: str
    subject: str = ""

    @property
    def reason(self) -> str:
        """``[invalid:V<n>:<code>:<subject>]`` bounded to :data:`INVALID_REASON_MAX_CHARS`."""
        head = f"[invalid:{self.criterion}:{self.code}"
        if not self.subject:
            return f"{head}]"
        room = INVALID_REASON_MAX_CHARS - len(head) - 2
        return f"{head}:{self.subject[:max(room, 0)]}]"


@dataclass(frozen=True)
class ValidityVerdict:
    """The ordered defects of one draft; :attr:`ok` when there are none."""

    defects: tuple[Defect, ...] = field(default=())

    @property
    def ok(self) -> bool:
        """Whether the draft passed every check."""
        return not self.defects


def _norm(path: str) -> str:
    return PurePosixPath(path).as_posix() if path else path


class _TreeReader:
    """Per-call cache: each file is read and parsed at most once."""

    def __init__(self, tree: VirtualTree | None) -> None:
        self.tree = tree
        self._text: dict[str, str | None] = {}
        self._py: dict[str, frozenset[str] | None] = {}
        self._py_nested: dict[str, frozenset[str]] = {}
        self._module: dict[str, ast.Module | None] = {}
        self._py_kw: dict[str, frozenset[str]] = {}
        self._toml: dict[str, dict[str, object] | None] = {}
        self._cli: set[str] | None = None
        self.predecessor_pairs: frozenset[tuple[str, str]] = (
            frozenset() if tree is None
            else frozenset((_norm(e.path), e.symbol) for e in tree.predecessor_creates)
        )
        self.predecessor_paths = frozenset(path for path, _ in self.predecessor_pairs)
        #: ``(path, symbol)`` pairs an earlier slice deletes and no later one
        #: re-creates (``symbol == ""`` removes the whole file): absent from
        #: the tree this slice runs against.
        deleted: set[tuple[str, str]] = set()
        #: Files an earlier slice deletes whole and a later one re-creates
        #: into: only predecessor-created symbols exist there.
        recreated: set[str] = set()
        for e in () if tree is None else tree.predecessor_edits:
            key = (_norm(e.path), e.symbol)
            if e.mode == "delete":
                deleted.add(key)
                if not e.symbol:
                    recreated.discard(key[0])
            elif e.mode == "create":
                # Read the whole-file delete marker before discarding the
                # create's own key, which *is* that marker for a whole-file create.
                was_deleted = (key[0], "") in deleted
                deleted.discard(key)
                if was_deleted:
                    deleted.discard((key[0], ""))
                    recreated.add(key[0])
        self.predecessor_deletes: frozenset[tuple[str, str]] = frozenset(deleted)
        self.recreated_files: frozenset[str] = frozenset(recreated)

    def tracked(self, path: str) -> bool:
        return self.tree is not None and path in self.tree.view.tracked

    def text(self, path: str) -> str | None:
        if path not in self._text:
            resolved = None if self.tree is None else resolve_tool_path(self.tree.view, path)
            # An unreadable admitted file (non-UTF-8, dangling) is uncheckable,
            # like an unparseable one, rather than aborting the whole check.
            self._text[path] = (
                None if resolved is None or self.tree is None
                else read_door_text(self.tree.view.root, path)
            )
        return self._text[path]

    def py_module(self, path: str) -> ast.Module | None:
        if path not in self._module:
            text = self.text(path)
            module: ast.Module | None = None
            if text is not None:
                try:
                    module = ast.parse(text)
                except SyntaxError:
                    module = None
            self._module[path] = module
        return self._module[path]

    def py_symbols(self, path: str) -> frozenset[str] | None:
        if path not in self._py:
            module = self.py_module(path)
            symbols: frozenset[str] | None = None
            keywords: frozenset[str] = frozenset()
            nested: frozenset[str] = frozenset()
            if module is not None:
                symbols = _py_symbols(module)
                keywords = _py_keyword_strings(module)
                nested = _py_nested_defs(module)
            self._py[path] = symbols
            self._py_kw[path] = keywords
            self._py_nested[path] = nested
        return self._py[path]

    def py_nested(self, path: str) -> frozenset[str]:
        """Qualnames of the defs and classes nested inside a function body."""
        self.py_symbols(path)
        return self._py_nested[path]

    def py_keyword_strings(self, path: str) -> frozenset[str]:
        self.py_symbols(path)
        return self._py_kw[path]

    def toml_table(self, path: str) -> dict[str, object] | None:
        if path not in self._toml:
            text = self.text(path)
            table: dict[str, object] | None = None
            if text is not None:
                try:
                    table = tomllib.loads(text)
                except tomllib.TOMLDecodeError:
                    table = None
            self._toml[path] = table
        return self._toml[path]

    def cli_subcommands(self) -> set[str]:
        """Shipped subcommands; ``shipped_cli_surface`` parses cli.py itself, so a
        draft that also names a cli.py symbol parses that one file twice."""
        if self._cli is None:
            text = self.text(_CLI_PATH)
            self._cli = set() if text is None else shipped_cli_surface(text)[0]
        return self._cli

    def defines(self, dotted: str, name: str) -> ast.stmt | None:
        """The top-level binding of *name* in module *dotted* (its ``.py`` or
        ``__init__.py``); ``None`` when absent or no such tracked file parses."""
        return module_definition(
            dotted, name, lambda path: self.py_module(path) if self.tracked(path) else None,
        )

    def symbols(self, path: str) -> frozenset[str] | None:
        """The symbol set of *path*, or ``None`` when symbols cannot be checked."""
        if path.endswith(".py"):
            return self.py_symbols(path)
        if path.endswith(".toml"):
            table = self.toml_table(path)
            return None if table is None else _toml_keys(table)
        return None


def _class_members(node: ast.ClassDef, prefix: str = "") -> set[str]:
    """``Class.member`` for each def, class or assigned name directly in *node*'s
    body, recursing into nested classes as ``Class.Inner.member``."""
    qualified = f"{prefix}{node.name}"
    members = {f"{qualified}.{m}" for m in defined_names(node.body)}
    for stmt in node.body:
        if isinstance(stmt, ast.ClassDef):
            members.update(_class_members(stmt, f"{qualified}."))
    return members


_DefNode = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _child_defs(body: list[ast.stmt]) -> Iterable[_DefNode]:
    """The defs and classes in *body*, looking through compound blocks
    (``if``/``try``/``with``/``for``/``while``/``match``) but not into scopes."""
    for stmt in body:
        if isinstance(stmt, _DefNode):
            yield stmt
            continue
        for attr in ("body", "orelse", "finalbody"):
            yield from _child_defs(getattr(stmt, attr, []) or [])
        for handler in getattr(stmt, "handlers", []) or []:
            yield from _child_defs(handler.body)
        for case in getattr(stmt, "cases", []) or []:
            yield from _child_defs(case.body)


def _py_nested_defs(module: ast.Module) -> frozenset[str]:
    """``__qualname__`` (without ``<locals>``) of every def, async def and class
    defined inside a function body, reached from module-level functions and
    class methods: ``create_router.plan_feedback``, ``Store.load.inner``.

    Module and class bodies are read by direct children only, exactly as
    :func:`_py_symbols` and :func:`_class_members` read them, so a nested name
    is indexed only under a parent those indexes resolve; compound blocks are
    looked through only inside a function body."""
    nested: set[str] = set()

    def walk(node: _DefNode, prefix: str, in_function: bool) -> None:
        qualname = f"{prefix}{node.name}"
        if in_function:
            nested.add(qualname)
        inside = in_function or not isinstance(node, ast.ClassDef)
        children: Iterable[_DefNode] = (
            _child_defs(node.body) if inside
            else (s for s in node.body if isinstance(s, _DefNode))
        )
        for child in children:
            walk(child, f"{qualname}.", inside)

    for stmt in module.body:
        if isinstance(stmt, _DefNode):
            walk(stmt, "", False)
    return frozenset(nested)


def _py_symbols(module: ast.Module) -> frozenset[str]:
    """Module-level names plus qualified class members (``Class.member``).

    A nested def or a method is never a bare module-level name, so a new
    module-level ``create`` does not collide with a same-named method.
    Nested definitions live in :func:`_py_nested_defs` instead, because this
    set also backs pytest node-id resolution and nested tests are not
    collected."""
    names = defined_names(module.body)
    for stmt in module.body:
        if isinstance(stmt, ast.ClassDef):
            names.update(_class_members(stmt))
    return frozenset(names)


def _py_keyword_strings(module: ast.Module) -> frozenset[str]:
    """Strings passed as ``flag=``/``name=`` keywords; a ``modify`` may name one,
    but they never make a ``create`` collide."""
    return frozenset(
        node.value.value for node in ast.walk(module)
        if isinstance(node, ast.keyword) and node.arg in ("flag", "name")
        and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    )


def _toml_pairs(table: Mapping[str, object], prefix: str = "") -> Iterable[tuple[str, str]]:
    for key, value in table.items():
        if isinstance(value, dict):
            yield from _toml_pairs(value, f"{prefix}.{key}" if prefix else key)
        else:
            yield prefix, key


def _toml_keys(table: Mapping[str, object]) -> frozenset[str]:
    keys: set[str] = set()
    for section, key in _toml_pairs(table):
        keys.add(key)
        if section:
            keys.update((f"{section}.{key}", f"[{section}] {key}"))
    return frozenset(keys)


def _resolves(
    reader: _TreeReader, path: str, symbol: str, *, uncheckable: bool = True,
) -> bool:
    """Whether *symbol* is defined in *path*; *uncheckable* answers for a file
    whose symbols cannot be read (``True`` skips a modify check, ``False`` means
    "no collision" for a create).

    A definition nested in a function body resolves by its dotted qualname
    (``create_router.plan_feedback``) or, for a modify, by its bare name; a
    bare name defined in several scopes still resolves, like a bare class
    member, because V4 asks only whether the target exists. Only a dotted
    create collides with a nested qualname."""
    parts = symbol.split(".") if symbol else []
    if (path, "") in reader.predecessor_deletes or any(
        (path, ".".join(parts[:k])) in reader.predecessor_deletes
        for k in range(1, len(parts) + 1)
    ):
        # The symbol, or a scope enclosing it, was deleted by an earlier slice.
        return False
    if (path, symbol) in reader.predecessor_pairs:
        return True
    if path in reader.recreated_files:
        # Re-created after a whole-file delete: the original symbols are gone.
        return False
    if not reader.tracked(path):
        # A whole-file predecessor create has no readable symbols yet.
        return uncheckable and (path, "") in reader.predecessor_pairs
    symbols = reader.symbols(path)
    if symbols is None:
        return uncheckable
    if path.endswith(".py"):
        if symbol in symbols:
            return True
        nested = reader.py_nested(path)
        if "." in symbol and symbol in nested:
            return True
        if not uncheckable:
            # A create collides only with a same-scoped name: an undotted one
            # with a module-level name, a dotted one with that class member
            # or nested qualname.
            return False
        if "." not in symbol and any(
            n.rpartition(".")[2] == symbol for n in nested
        ):
            return True
        if symbol in reader.py_keyword_strings(path):
            return True
        if "." not in symbol and any(s.endswith(f".{symbol}") for s in symbols):
            # A modify may name a class member (a ``Config`` field) bare.
            return True
        owner = symbol.partition(".")[0]
        if symbol.count(".") == 1 and any(s.startswith(f"{owner}.") for s in symbols):
            # ``Class.member`` names a member of a known class: it must be that member.
            return False
        return all(part in symbols for part in symbol.split("."))
    return symbol in symbols


def check_targets(
    draft: ValidityDraft, tree: VirtualTree, *, reader: _TreeReader | None = None,
) -> tuple[Defect, ...]:
    """V4: edit paths exist, symbols resolve, creates do not collide, the owner resolves."""
    reader = reader or _TreeReader(tree)
    predecessor_paths = reader.predecessor_paths
    defects: list[Defect] = []
    seen_creates: set[tuple[str, str]] = set()
    for edit in draft.edits:
        path = _norm(edit.path)
        if not is_confined_locator(path):
            defects.append(Defect("V4", "path-unconfined", path))
            continue
        exists = (
            reader.tracked(path) or path in predecessor_paths
        ) and (path, "") not in reader.predecessor_deletes
        located = f"{edit.symbol}@{path}" if edit.symbol else path
        if edit.mode != "create":
            if not exists:
                defects.append(Defect("V4", "path-missing", path))
            elif edit.symbol and not _resolves(reader, path, edit.symbol):
                defects.append(Defect("V4", "symbol", located))
            continue
        key = (path, edit.symbol)
        if key in seen_creates:
            defects.append(Defect("V4", "create-collision", located))
            continue
        seen_creates.add(key)
        if (not edit.symbol and exists) or (
            edit.symbol and _resolves(reader, path, edit.symbol, uncheckable=False)
        ):
            defects.append(Defect("V4", "create-collision", located))
    owner = (draft.existing_owner or "").strip()
    if owner.lower() not in ("", "none"):
        path, sep, symbol = owner.partition("::")
        path = _norm(path)
        if not (sep and symbol and _resolves(reader, path, symbol)):
            defects.append(Defect("V4", "owner", owner))
    return tuple(defects)


#: The mirror layer that names every Config field by construction: never a reader.
_CONFIG_MIRROR = "maestro/toml_config.py"
#: ``Config`` methods whose ``self.<field>`` reads are plumbing, not readers —
#: the same spans ``tests/test_config_flag_lifecycle.py``'s reader guard drops.
_CONFIG_PLUMBING_METHODS = frozenset({"validate", "_check_cross_field_and_subtable", "from_env"})
#: Roots whose unlisted reference to a deleted symbol refuses (``docs/`` is evidence only).
_REFUSING_ROOTS = ("maestro/", "scripts/", "tests/")
#: Roots whose ``.py`` hit counts only as an AST identifier (a comment, docstring
#: or prompt string breaks nothing there); under ``tests/`` a string patch
#: target does break, so string constants still count there (bar an
#: ``Other.word`` string, see :func:`_precise_lines`).
_AST_ROOTS = ("maestro/", "scripts/")
#: How many whole unlisted paths a V4 subject names before the count alone stands.
_UNLISTED_SHOWN = 3


def _bound_to(module: ast.Module, path: str, home: SymbolHome, word: str) -> bool:
    """Whether *word* in *module* (at *path*) can be the symbol at *home*.

    True inside the defining module, in a file importing that module (``import
    m``, ``from m import ...``, ``from <parent> import <stem>``, relative forms
    included), or where ``<Owner>.word`` reaches it through its owning class.
    """
    if path == home.path:
        return True
    parent, _, stem = home.module.rpartition(".")
    for node in ast.walk(module):
        if isinstance(node, ast.Import) and any(
            a.name == home.module or a.name.startswith(home.module + ".") for a in node.names
        ):
            return True
        if isinstance(node, ast.ImportFrom):
            source = absolute_from(path, node)
            if source == home.module or (
                source == parent and any(a.name == stem for a in node.names)
            ):
                return True
        if isinstance(node, ast.Attribute) and node.attr == word:
            value = node.value
            reached = value.id if isinstance(value, ast.Name) else getattr(value, "attr", None)
            if reached in home.owners:
                return True
    return False


def _symbol_nodes(module: ast.Module, symbol: str) -> list[ast.AST]:
    """The def/class/assignment nodes *symbol* (``name`` or ``Class.member``) names.

    An undotted name with no module-level match falls back to the class
    members of that name, mirroring :func:`_resolves`' bare-member form.
    """
    body: list[ast.stmt] = module.body
    *owners, last = symbol.split(".")
    if not owners:
        top: list[ast.AST] = [stmt for stmt in body if last in defined_names([stmt])]
        if top:
            return top
        return [
            member for stmt in body if isinstance(stmt, ast.ClassDef)
            for member in stmt.body if last in defined_names([member])
        ]
    for part in owners:
        classes = [n for n in body if isinstance(n, ast.ClassDef) and n.name == part]
        if not classes:
            return []
        body = classes[0].body
    return [stmt for stmt in body if last in defined_names([stmt])]


def _attribute_reads(nodes: Iterable[ast.AST], fields: frozenset[str]) -> list[str]:
    # Overlapping roots (``Holder`` and ``Holder.gone``) walk shared nodes once.
    seen: dict[int, ast.Attribute] = {}
    for root in nodes:
        for node in ast.walk(root):
            if isinstance(node, ast.Attribute) and node.attr in fields:
                seen.setdefault(id(node), node)
    return [node.attr for node in seen.values()]


def _config_fields(reader: _TreeReader) -> frozenset[str]:
    """``Config``'s dataclass fields: its non-``ClassVar`` annotated names.

    Mirrors ``dataclasses.fields(Config)``, so a method or property is never
    counted as a flag.
    """
    module = reader.py_module(_CONFIG_PATH)
    if module is None:
        return frozenset()
    names: set[str] = set()
    for stmt in module.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == "Config":
            names.update(
                member.target.id for member in stmt.body
                if isinstance(member, ast.AnnAssign)
                and isinstance(member.target, ast.Name)
                and "ClassVar" not in ast.unparse(member.annotation)
            )
    return frozenset(names)


def _reader_roots(path: str, module: ast.Module) -> list[ast.AST]:
    """The parts of *module* whose ``.field`` reads count as readers.

    In ``maestro/config.py`` the ``Config`` plumbing methods are dropped, as the
    dead-flag guard drops them; elsewhere the whole module counts.
    """
    if path != _CONFIG_PATH:
        return [module]
    roots: list[ast.AST] = []
    for stmt in module.body:
        if isinstance(stmt, ast.ClassDef) and stmt.name == "Config":
            roots.extend(
                member for member in stmt.body
                if not (
                    isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and member.name in _CONFIG_PLUMBING_METHODS
                )
            )
        else:
            roots.append(stmt)
    return roots


def _deleted_field_reads(
    draft: ValidityDraft, reader: _TreeReader,
) -> dict[str, dict[str, int]]:
    """``{field: {path: reads removed}}`` for each Config field a delete edit reads.

    Only a ``maestro/`` delete counts (the dead-flag guard's scope), outside the
    Config module and its mirror; so a removed read is always one the field had.
    """
    deletes: dict[str, list[str | None]] = {}
    for edit in draft.edits:
        path = _norm(edit.path)
        if (
            edit.mode == "delete" and path.startswith("maestro/") and path.endswith(".py")
            and path not in (_CONFIG_PATH, _CONFIG_MIRROR)
        ):
            deletes.setdefault(path, []).append(edit.symbol)
    # Config is parsed only when some delete could orphan a field.
    fields = _config_fields(reader) if deletes else frozenset()
    removed: dict[str, dict[str, int]] = {}
    for path, symbols in deletes.items():
        module = reader.py_module(path)
        if module is None:
            continue
        nodes: list[ast.AST] = []
        for symbol in symbols:
            nodes.extend(_symbol_nodes(module, symbol) if symbol else [module])
        for name in _attribute_reads(nodes, fields):
            per_path = removed.setdefault(name, {})
            per_path[path] = per_path.get(path, 0) + 1
    return removed


def _field_survives(
    field_name: str, removed: Mapping[str, int], hits: tuple[str, ...], total: int,
    reader: _TreeReader,
) -> bool:
    """Whether a ``.field`` read under ``maestro/`` outlives the deletes.

    Conservatively ``True`` when the hit list was capped or a mentioning
    ``.py`` file does not parse.
    """
    if total > len(hits):
        return True
    for path in hits:
        if not path.startswith("maestro/") or path == _CONFIG_MIRROR:
            continue
        module = reader.py_module(path) if path.endswith(".py") else None
        if module is None:
            # An unparseable mention may hide a read; a non-``.py`` file holds none.
            if path.endswith(".py"):
                return True
            continue
        # A string or comment mention is not a read: only ``.field`` attributes count.
        reads = len(_attribute_reads(_reader_roots(path, module), frozenset({field_name})))
        if reads > removed.get(path, 0):
            return True
    return False


def _names_identifier(module: ast.Module, word: str) -> bool:
    """Whether *word* occurs in *module* as an identifier, not only as text.

    A dotted (module) word counts as an import of it or of a submodule; a plain
    word as a name, attribute, def/class, argument, keyword or import alias.
    """
    for node in ast.walk(module):
        if "." in word:
            if isinstance(node, ast.Import) and any(
                a.name == word or a.name.startswith(word + ".") for a in node.names
            ):
                return True
            if isinstance(node, ast.ImportFrom) and node.module and (
                node.module == word or node.module.startswith(word + ".")
            ):
                return True
            continue
        names: list[str | None] = []
        if isinstance(node, ast.Name):
            names = [node.id]
        elif isinstance(node, ast.Attribute):
            names = [node.attr]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = [node.name]
        elif isinstance(node, (ast.arg, ast.keyword)):
            names = [node.arg]
        elif isinstance(node, ast.alias):
            names = [node.name.rpartition(".")[2], node.asname]
        if word in names:
            return True
    return False


def _imports_from_parent(module: ast.Module, dotted: str) -> bool:
    """Whether *module* holds ``from <parent> import <stem>`` for module *dotted*."""
    parent, _, stem = dotted.rpartition(".")
    return any(
        isinstance(node, ast.ImportFrom) and node.module == parent
        and any(a.name == stem for a in node.names)
        for node in ast.walk(module)
    )


def _precise_lines(
    reader: _TreeReader, path: str, word: str, homes: Sequence[SymbolHome],
) -> frozenset[int] | None:
    """The lines of *path* where *word* may still be the deleted symbol at *homes*
    (:func:`~maestro.planning.reference_precision.reference_lines`), or ``None``
    when no precision applies: no known home (a whole-module delete), a
    non-``.py`` file, or one that does not read or parse. String constants
    count outside ``maestro/`` and ``scripts/`` (a ``tests/`` patch target)."""
    if not homes or not path.endswith(".py"):
        return None
    text, module = reader.text(path), reader.py_module(path)
    if text is None or module is None:
        return None
    return reference_lines(
        module, text, word, homes, path=path,
        strings=not path.startswith(_AST_ROOTS), defines=reader.defines,
    )


def _real_reference(
    reader: _TreeReader, path: str, word: str, homes: Sequence[SymbolHome] = (),
) -> bool:
    """Whether a closure hit on *path* is a reference a delete would break.

    A ``maestro/`` or ``scripts/`` ``.py`` hit counts only as an AST identifier
    and, for a deleted symbol, only when bound to one of its *homes*
    (:func:`_bound_to`). With *homes* known, a ``.py`` hit anywhere also needs
    a line :func:`_precise_lines` keeps: an occurrence the syntax proves is a
    same-named other symbol (another class's field, another function's
    parameter, a comment) is evidence, not a defect. Under ``maestro/`` and
    ``scripts/`` the lines are read with strings off, so a file whose only
    occurrence the filter keeps is a string (``getattr(o, "word")``) beside an
    excluded identifier (a parameter of that name) no longer counts. An
    unparseable hit counts conservatively.
    """
    if path.startswith(_AST_ROOTS) and path.endswith(".py"):
        module = reader.py_module(path)
        if module is None:
            return True
        if not _names_identifier(module, word):
            return False
        if homes and not any(_bound_to(module, path, home, word) for home in homes):
            return False
    lines = _precise_lines(reader, path, word, homes)
    return lines is None or bool(lines)


def _file_sites(
    reader: _TreeReader, path: str, word: str, homes: Sequence[SymbolHome],
) -> tuple[str, ...]:
    """The enclosing names of *path*'s reference lines for *word* (``""`` for a
    module-level line); an unparseable or non-``.py`` file naming *word* is
    the one bare site ``""``."""
    text = reader.text(path) or ""
    module = reader.py_module(path) if path.endswith(".py") else None
    if module is None:
        return ("",) if _word_in(text, word) else ()
    return enclosing_sites(text, module, word, lines=_precise_lines(reader, path, word, homes))


def _word_in(text: str, word: str) -> bool:
    return re.search(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])", text) is not None


def _disclaimed(path: str, site: str, unaffected: Sequence[UnaffectedSite]) -> bool:
    """Whether a disclaim names *site* of *path*, or every site of it.

    Only a whole-file disclaim (empty site) covers the module-level site
    ``""``: the sweep shows it as the bare path, and a per-site disclaim of a
    def site must not clear a real module-level use beside it."""
    return any(_norm(u.path) == path and (not u.site or u.site == site) for u in unaffected)


def _disclaim_defects(
    draft: ValidityDraft, reader: _TreeReader, words: Sequence[str],
    homes: Mapping[str, Sequence[SymbolHome]],
) -> list[Defect]:
    """V4 ``unaffected-site-reason`` / ``unaffected-site-unknown`` per bad disclaim.

    A disclaim needs a real reason (not blank, not a placeholder), a tracked
    path, and a site among the reference sites some deleted word has there
    (an empty site: any). The file is read directly, never through the
    closure, so its path cap cannot hide a real site.
    """
    defects: list[Defect] = []
    for item in draft.unaffected:
        path = _norm(item.path)
        subject = f"{path}::{item.site}"
        if _is_placeholder(item.reason):
            defects.append(Defect("V4", "unaffected-site-reason", subject))
        if not reader.tracked(path):
            defects.append(Defect("V4", "unaffected-site-unknown", subject))
            continue
        sites = {site for word in words for site in _file_sites(reader, path, word, homes.get(word, ()))}
        if not sites or (item.site and item.site not in sites):
            defects.append(Defect("V4", "unaffected-site-unknown", subject))
    return defects


def _parent_importers(
    reader: _TreeReader, dotted: str, hit: ReferenceHits,
) -> list[str]:
    """The ``.py`` paths among *hit* (the stem's hits) importing *dotted* via its parent."""
    found: list[str] = []
    for path in hit.paths:
        module = reader.py_module(path) if path.endswith(".py") else None
        if module is not None and _imports_from_parent(module, dotted):
            found.append(path)
    return found


def _unlisted_subject(word: str, unlisted: Sequence[str]) -> str:
    shown = ",".join(unlisted[:_UNLISTED_SHOWN])
    more = len(unlisted) - _UNLISTED_SHOWN
    tail = f",+{more} more" if more > 0 else ""
    return f"{word}@{len(unlisted)} unlisted:{shown}{tail}"


def _unlisted_sites(
    reader: _TreeReader, word: str, listed_paths: Sequence[str], edits: Sequence[PlanEdit],
    homes: Sequence[SymbolHome] = (), unaffected: Sequence[UnaffectedSite] = (),
) -> list[str]:
    """The ``path::enclosing`` sites still naming *word* in listed ``tests/`` ``.py``
    files that no edit declares and no disclaim names; only reference lines
    (:func:`_precise_lines`) count. An unparseable file and module-level sites
    are exempt, as is a site that is itself a same-name definition of *word*
    (``TestB.test_x`` while ``TestA.test_x`` is deleted): its def line names
    the word, not a use."""
    sites: list[str] = []
    for path in listed_paths:
        if not (path.startswith("tests/") and path.endswith(".py")):
            continue
        text, module = reader.text(path), reader.py_module(path)
        if text is None or module is None:
            continue
        lines = _precise_lines(reader, path, word, homes)
        sites += [
            f"{path}::{name}" for name in enclosing_sites(text, module, word, lines=lines)
            if name and name.rpartition(".")[2] != word
            and not site_covered(path, name, edits)
            and not _disclaimed(path, name, unaffected)
        ]
    return sites


def check_references(
    draft: ValidityDraft, tree: VirtualTree, *, reader: _TreeReader | None = None,
) -> tuple[Defect, ...]:
    """V4 ``unlisted-reference`` / ``unlisted-site`` and V5 ``orphan-flag``, over delete edits only.

    One :func:`~maestro.tree_retrieval.reference_closure` call covers every
    deleted word (plus a deleted module's stem, for the ``from <parent> import
    <stem>`` form) and each Config field read inside a deleted span. A deleted
    word still referenced by a ``maestro/``, ``scripts/`` or ``tests/`` file the
    plan does not edit is refused — under ``maestro/`` and ``scripts/`` only as
    an AST identifier bound to the deleted symbol (:func:`_bound_to`), an
    unbound same-name hit there being evidence only; a ``docs/`` hit, a modify edit's references, or a word
    whose hits overflow the path cap (uncheckable) never refuse. A deleted word
    still named inside a ``tests/`` ``.py`` file the plan does list, at a site
    (:func:`~maestro.planning.reference_sweep.enclosing_sites`) no edit declares
    (:func:`~maestro.planning.reference_sweep.site_covered`), is V4
    ``unlisted-site``; a module-level site or an unparseable file is exempt. A field whose
    only ``maestro/`` reads (outside the config plumbing spans and the
    ``toml_config`` mirror) are deleted is refused unless a
    ``maestro/config.py`` edit names it.

    For a deleted symbol whose home is known, only reference lines count
    (:func:`_precise_lines`): a ``tests/`` comment or a same-named other
    symbol never refuses. An unlisted file whose every reference site is
    disclaimed in ``draft.unaffected``, and a disclaimed site of a listed test
    file, refuse nothing; each disclaim is itself checked
    (:func:`_disclaim_defects`).
    """
    reader = reader or _TreeReader(tree)
    deleted = [
        word for edit in draft.edits
        if edit.mode == "delete"
        # A symbol in a non-``.py`` file (a TOML ``section.key``, a doc
        # heading) names no Python identifier: deleting it breaks no reader.
        and not (edit.symbol and not _norm(edit.path).endswith(".py"))
        and (word := closure_word(edit)) is not None
    ]
    stems = {w: w.rpartition(".")[2] for w in deleted if "." in w}
    homes: dict[str, list[SymbolHome]] = {}
    for edit in draft.edits:
        path = _norm(edit.path)
        if edit.mode == "delete" and edit.symbol and path.endswith(".py"):
            homes.setdefault(edit.symbol.rpartition(".")[2], []).append(
                symbol_home(path, edit.symbol, reader.py_module(path)),
            )
    removed = _deleted_field_reads(draft, reader)
    disclaims = _disclaim_defects(draft, reader, list(dict.fromkeys(deleted)), homes)
    if not deleted and not removed:
        return tuple(disclaims)
    closure = {
        hit.word: hit
        for hit in reference_closure(tree.view, [*deleted, *stems.values(), *removed])
    }
    covering = (*tree.predecessor_edits, *draft.edits)
    listed = {_norm(e.path) for e in covering}
    defects: list[Defect] = []
    for word in dict.fromkeys(deleted):
        # A word the closure dropped (not an identifier, over the cap) refuses nothing.
        hit = closure.get(word, ReferenceHits(word, (), 0))
        if hit.total > len(hit.paths):
            continue  # too common to check: evidence only
        paths = [p for p in hit.paths if _real_reference(reader, p, word, homes.get(word, ()))]
        if word in stems:
            stem_hit = closure.get(stems[word], ReferenceHits(stems[word], (), 0))
            # An overflowing stem only loses the ``from <parent> import <stem>``
            # form; the dotted hits themselves still refuse.
            if stem_hit.total <= len(stem_hit.paths):
                paths = sorted({*paths, *_parent_importers(reader, word, stem_hit)})
        word_homes = homes.get(word, ())
        unlisted = [
            p for p in paths if p.startswith(_REFUSING_ROOTS) and p not in listed
            # Every reference site disclaimed: the author named the other symbol.
            and not all(
                _disclaimed(p, site, draft.unaffected)
                for site in _file_sites(reader, p, word, word_homes) or ("",)
            )
        ]
        if unlisted:
            defects.append(Defect("V4", "unlisted-reference", _unlisted_subject(word, unlisted)))
        sites = _unlisted_sites(
            reader, word, [p for p in paths if p in listed], covering, word_homes, draft.unaffected,
        )
        if sites:
            defects.append(Defect("V4", "unlisted-site", _unlisted_subject(word, sites)))
    config_named = {
        edit.symbol.rpartition(".")[2] for edit in covering
        if _norm(edit.path) == _CONFIG_PATH and edit.symbol
    }
    for name, per_path in removed.items():
        # A field the closure dropped (over the word cap) is presumed still read.
        hit = closure.get(name, ReferenceHits(name, (), 1))
        if name in config_named:
            continue
        if not _field_survives(name, per_path, hit.paths, hit.total, reader):
            defects.append(Defect("V5", "orphan-flag", name))
    return (*defects, *disclaims)


def _is_test_path(path: str) -> bool:
    parts = PurePosixPath(path).parts
    name = parts[-1] if parts else ""
    return (
        "tests" in parts[:-1]
        or (name.startswith("test_") and name.endswith(".py"))
        or name == "conftest.py"
    )


def _is_doc_path(path: str) -> bool:
    return path.startswith("docs/") or path.endswith(".md")


def _is_flag_surface(path: str) -> bool:
    return path in _FLAG_SURFACES or ("/" not in path and fnmatch(path, "maestro.*.toml"))


#: The five lifecycle-registry names :data:`MANIFESTED_FLAGS` unions, so a replay
#: can re-derive the manifested set from a pinned tree's ``flag_lifecycle.py``.
_FLAG_REGISTRY_NAMES: frozenset[str] = frozenset(
    {"EXPERIMENTAL_FLAGS", "CUTOVER_FLAGS", "PROD_ONLY_CANARIES",
     "PROD_ONLY_DISABLED", "PROD_ONLY_OPERATIONAL"},
)


@functools.cache
def _flag_form_index(manifested: frozenset[str] = MANIFESTED_FLAGS) -> dict[str, str]:
    """Map every surface form of every flag in *manifested* to its field name.

    Defaults to :data:`MANIFESTED_FLAGS` so the live mint path reads the current
    tree's registries unchanged; replay passes the pinned tree's set
    (:func:`_pinned_manifested_flags`), so flag detection scores against the
    registry as it stood at the plan's deployed sha, not the current one.
    """
    locations = _toml_location_by_field()
    index: dict[str, str] = {}
    for flag in sorted(manifested):
        forms = list(_flag_token_forms(flag))
        location = locations.get(flag)
        if location is not None:
            forms.append(f"{location[0]}.{location[1]}")
        for form in forms:
            index.setdefault(form, flag)
    return index


def _pinned_manifested_flags(reader: _TreeReader) -> frozenset[str]:
    """The flag names across the five lifecycle registries in the pinned tree's
    ``flag_lifecycle.py``; :data:`MANIFESTED_FLAGS` when it is unreadable/unparseable."""
    text = reader.text("maestro/flag_lifecycle.py")
    if text is None:
        return MANIFESTED_FLAGS
    try:
        module = ast.parse(text)
    except SyntaxError:
        return MANIFESTED_FLAGS
    flags: set[str] = set()
    for node in module.body:
        if isinstance(node, ast.Assign):
            names = {t.id for t in node.targets if isinstance(t, ast.Name)}
            value: ast.expr | None = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = {node.target.id}
            value = node.value
        else:
            continue
        if not (names & _FLAG_REGISTRY_NAMES) or not isinstance(value, ast.Tuple):
            continue
        for elt in value.elts:
            if not isinstance(elt, ast.Call):
                continue
            for kw in elt.keywords:
                if (
                    kw.arg == "flag"
                    and isinstance(kw.value, ast.Constant)
                    and isinstance(kw.value.value, str)
                ):
                    flags.add(kw.value.value)
    return frozenset(flags)


def _toml_symbol_location(symbol: str, file_pairs: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
    if symbol.startswith("[") and "] " in symbol:
        section, _, key = symbol[1:].partition("] ")
        return {(section, key)}
    if "." in symbol:
        section, _, key = symbol.rpartition(".")
        return {(section, key)}
    location = _toml_location_by_field().get(symbol)
    if location is not None:
        return {location}
    # A bare key that names no Config field resolves only when exactly one
    # section of the edited file holds it; an ambiguous key stays unscored.
    found = {pair for pair in file_pairs if pair[1] == symbol}
    return found if len(found) == 1 else set()


def _py_field(path: str, symbol: str) -> str:
    """A dotted symbol on a ``.py`` surface (``Config.x``) names its last segment."""
    return symbol.rpartition(".")[2] if path.endswith(".py") else symbol


_SIGNATURE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _forced_signature(
    draft: ValidityDraft, reader: _TreeReader, fc: ForcedCallsite, path: str,
) -> tuple[str, str] | None:
    """The ``(home path, symbol)`` a declaration's ``forced_by`` names, or
    ``None`` when it is not a plan edit in another file whose mode fits the
    declared ``change`` (``delete`` needs a delete edit; ``rename`` and
    ``remove-parameter`` a modify of a def or class)."""
    home, sep, symbol = fc.forced_by.partition("::")
    home = _norm(home)
    if not sep or not symbol or not home or home == path:
        return None
    # Only a code file carries a signature: a TOML key or a doc heading
    # "deleted" changes no Python call site, and its module name would bind
    # any ``from maestro import ...`` spuriously.
    if not home.endswith(".py") or _is_test_path(home) or _is_doc_path(home):
        return None
    modes = {e.mode for e in draft.edits if _norm(e.path) == home and e.symbol == symbol}
    wanted = "delete" if fc.change == "delete" else "modify"
    if wanted not in modes:
        return None
    module = reader.py_module(home)
    nodes = () if module is None else tuple(_symbol_nodes(module, symbol))
    if fc.change == "delete":
        # A delete must name a symbol the home really defines.
        return (home, symbol) if nodes else None
    if not any(isinstance(n, _SIGNATURE_NODES) for n in nodes):
        return None
    return home, symbol


def _undeclared_homes(
    draft: ValidityDraft, reader: _TreeReader, declared: Iterable[str],
) -> set[str]:
    """Each declared forced file whose modified symbol another edited code
    file (a tracked, parseable, non-test, non-doc ``.py``) really references:
    its edit is itself a signature change for that file, whether or not the
    plan declares it. An unparseable or untracked file proves nothing here;
    it is refused on its own declaration, if any."""
    others = sorted({
        p for p in (_norm(e.path) for e in draft.edits)
        if p.endswith(".py") and not (_is_test_path(p) or _is_doc_path(p))
        and reader.tracked(p) and reader.py_module(p) is not None
    })
    found: set[str] = set()
    for path in declared:
        module = reader.py_module(path)
        for edit in draft.edits:
            if _norm(edit.path) != path or edit.mode != "modify" or not edit.symbol:
                continue
            home = symbol_home(path, edit.symbol, module)
            word = edit.symbol.rpartition(".")[2]
            if any(
                _real_reference(reader, other, word, (home,))
                for other in others if other != path
            ):
                found.add(path)
                break
    return found


def _forced_callsite_check(
    draft: ValidityDraft, reader: _TreeReader,
) -> tuple[frozenset[str], tuple[Defect, ...]]:
    """V5: the forced call-site files the draft proves, and each false declaration.

    A declared path must be a tracked, edited, non-test, non-doc ``.py`` file
    (else ``forced-callsite-unknown``); its ``forced_by`` must name a fitting
    signature edit elsewhere in the plan (else ``forced-callsite-signature``)
    that the file really references; and every edit on the file must be a
    ``modify`` of an enclosing site of such a reference (else
    ``forced-callsite-site``). A declared file that carries a signature change
    of its own - the home of another declaration's ``forced_by``, or a file
    whose modified symbol another edited code file really references, declared
    or not - is refused ``forced-callsite-home`` (a chain or two files forcing
    each other never leaves the count). More proven files than
    :data:`MAX_FORCED_CALLSITE_FILES` is ``forced-callsites``. All or nothing:
    the exempt set is empty whenever any defect stands.
    """
    edited = {_norm(e.path) for e in draft.edits}
    sites: dict[str, set[str]] = {}
    homes: set[str] = set()
    defects: list[Defect] = []
    for fc in draft.forced:
        path = _norm(fc.path)
        if (
            path not in edited or not reader.tracked(path) or not path.endswith(".py")
            or _is_test_path(path) or _is_doc_path(path)
        ):
            defects.append(Defect("V5", "forced-callsite-unknown", path))
            continue
        signature = _forced_signature(draft, reader, fc, path)
        if signature is None:
            defects.append(Defect("V5", "forced-callsite-signature", path))
            continue
        home_path, symbol = signature
        homes.add(home_path)
        word = symbol.rpartition(".")[2]
        home = symbol_home(home_path, symbol, reader.py_module(home_path))
        if not _real_reference(reader, path, word, (home,)):
            defects.append(Defect("V5", "forced-callsite-signature", path))
            continue
        sites.setdefault(path, set()).update(_file_sites(reader, path, word, (home,)))
    homes |= _undeclared_homes(draft, reader, sites.keys())
    for path in sorted(homes & sites.keys()):
        defects.append(Defect("V5", "forced-callsite-home", path))
        del sites[path]
    for path, allowed in sites.items():
        for edit in draft.edits:
            if _norm(edit.path) == path and not (
                edit.mode == "modify" and edit.symbol and edit.symbol in allowed
            ):
                defects.append(Defect("V5", "forced-callsite-site", f"{path}::{edit.symbol}"))
    if len(sites) > MAX_FORCED_CALLSITE_FILES:
        defects.append(Defect("V5", "forced-callsites", str(len(sites))))
    if defects:
        return frozenset(), tuple(dict.fromkeys(defects))
    return frozenset(sites), ()


def check_shape(
    draft: ValidityDraft,
    tree: VirtualTree,
    *,
    admitted_flags: frozenset[str] = frozenset(),
    required_paths: frozenset[str] = frozenset(),
    overlay_env: str = "production",
    reader: _TreeReader | None = None,
    flag_index: dict[str, str] | None = None,
) -> tuple[Defect, ...]:
    """V5: code-file count, unadmitted manifested flag edits, and overlay pins.

    A draft declaring forced call sites (``draft.forced``) has them checked by
    :func:`_forced_callsite_check`: proven files leave the code-file count,
    and any forced defect follows the ``files`` defect (which then counts every
    file, exactly as without a declaration).

    *flag_index* defaults to the current tree's :func:`_flag_form_index`; replay
    injects one built from the pinned tree's registries.
    """
    reader = reader or _TreeReader(tree)
    defects: list[Defect] = []
    required_paths = frozenset(_norm(p) for p in required_paths)
    paths = {_norm(e.path) for e in draft.edits}
    code = {
        p for p in paths
        if not (_is_test_path(p) or _is_doc_path(p) or p in required_paths)
    }
    exempt, forced_defects = (
        _forced_callsite_check(draft, reader) if draft.forced else (frozenset(), ())
    )
    code -= exempt
    if len(code) > MAX_CODE_FILES:
        defects.append(Defect("V5", "files", str(len(code))))
    defects.extend(forced_defects)
    index = flag_index if flag_index is not None else _flag_form_index()
    flagged: list[str] = []
    for edit in draft.edits:
        path = _norm(edit.path)
        flag = index.get(_py_field(path, edit.symbol))
        if (
            flag is not None and _is_flag_surface(path)
            and flag not in admitted_flags and flag not in flagged
        ):
            flagged.append(flag)
            defects.append(Defect("V5", "flag", flag))
    overlay_path = f"maestro.{overlay_env}.toml"
    table = reader.toml_table(overlay_path)
    if table is not None:
        pinned = set(_toml_pairs(table))
        cleared: set[tuple[str, str]] = set()
        for edit in draft.edits:
            if _norm(edit.path) == overlay_path and edit.symbol:
                cleared |= _toml_symbol_location(edit.symbol, pinned)
        hits: list[tuple[str, str]] = []
        for edit in draft.edits:
            path = _norm(edit.path)
            if not edit.symbol:
                continue
            if path == _CONFIG_PATH:
                location = _toml_location_by_field().get(_py_field(path, edit.symbol))
                locations = set() if location is None else {location}
            elif path == _DEFAULTS_TOML:
                defaults = reader.toml_table(_DEFAULTS_TOML)
                default_pairs = () if defaults is None else _toml_pairs(defaults)
                locations = _toml_symbol_location(edit.symbol, default_pairs)
            else:
                continue
            for pair in sorted(locations):
                if pair in pinned and pair not in cleared and pair not in hits:
                    hits.append(pair)
                    defects.append(Defect("V5", "overlay", f"{pair[0]}.{pair[1]}"))
    return tuple(defects)


def _is_placeholder(text: str) -> bool:
    stripped = text.strip()
    return not stripped or _PLACEHOLDER_RE.fullmatch(stripped) is not None


def _pytest_target(ref: str) -> str | None:
    """The first positional path of a ``[python3[.N] -m] pytest ...`` ref,
    skipping options and the value of an option that takes one."""
    tokens = ref.split()
    if len(tokens) >= 3 and _PYTHON_RE.match(tokens[0]) and tokens[1:3] == ["-m", "pytest"]:
        tokens = tokens[2:]
    if not tokens or tokens[0] != "pytest":
        return None
    rest = iter(tokens[1:])
    for token in rest:
        if token in _PYTEST_VALUE_OPTS:
            next(rest, None)
        elif not token.startswith("-"):
            return token
    return None


def _ref_test_target(ref: str) -> tuple[str, str] | None:
    """``(test path, test name or "")`` a test ``verify_ref`` names, or ``None``."""
    target = _pytest_target(ref)
    if target is None:
        match = _TEST_REF_RE.match(ref)
        if match is None:
            return None
        target = match.group(1)
    path, _, test = _PARAM_ID_RE.sub("", target).partition("::")
    path = _norm(path)
    return (path, test) if _is_test_path(path) else None


def _undeclared_new_test(ref: str, draft: ValidityDraft, reader: _TreeReader) -> bool:
    """Whether *ref* — already refused by :func:`_verify_ref_resolves`, so no
    ``create`` edit declares its test — names a test missing from the tree in a
    tracked file the plan edits (a symbol-less ``modify``, or a ``create`` of a
    *different* test, declares no such test: the reviewer could not see it)."""
    parsed = _ref_test_target(ref.strip())
    if parsed is None or not parsed[1] or not reader.tracked(parsed[0]):
        return False
    path, test = parsed
    edits = [e for e in draft.edits if _norm(e.path) == path]
    if not edits:
        return False
    symbols = reader.py_symbols(path)
    return symbols is not None and test.replace("::", ".") not in symbols


def _verify_ref_resolves(ref: str, draft: ValidityDraft, reader: _TreeReader) -> bool:
    ref = ref.strip()
    cli = _CLI_REF_RE.match(ref)
    if cli is not None:
        if any(_norm(e.path) == _CLI_PATH for e in draft.edits):
            return True
        return cli.group(1) in reader.cli_subcommands()
    parsed = _ref_test_target(ref)
    if parsed is None:
        return False
    path, test = parsed
    edits = [e for e in draft.edits if _norm(e.path) == path]
    if not test:
        if any(e.mode == "create" for e in edits):
            return True
    else:
        dotted = test.replace("::", ".")
        owner = dotted.rpartition(".")[0]
        if any(
            (e.mode == "create" and not e.symbol)
            # A bare symbol names a module-level test only; a class-scoped
            # ref needs the dotted ``Class.name`` (or its class's create). A
            # ``modify`` never declares a new test: V4 refuses a missing symbol,
            # and an existing test resolves from the tree below.
            or (e.mode == "create" and e.symbol == dotted)
            or (owner and e.mode == "create" and e.symbol == owner)
            for e in edits
        ):
            return True
    pairs = reader.predecessor_pairs
    if test and ((path, test.replace("::", ".")) in pairs or (path, test.split("::")[-1]) in pairs):
        # A predecessor slice plans exactly this test.
        return True
    if not reader.tracked(path):
        # Like V4's ``_resolves``: a whole-file predecessor create is in the
        # virtual tree but has no readable symbols yet, so it is uncheckable.
        return (path, "") in pairs
    if not test:
        return True
    symbols = reader.py_symbols(path)
    return symbols is not None and test.replace("::", ".") in symbols


def check_criteria(
    draft: ValidityDraft,
    tree: VirtualTree | None,
    *,
    require_verify_ref: bool = True,
    scope_check: ScopeCheck | None = None,
    reader: _TreeReader | None = None,
) -> tuple[Defect, ...]:
    """V6: criteria count, placeholders, every ``verify_ref`` resolves (each failure
    named), no ``verify_ref`` shared by two criteria, the scope gate."""
    reader = reader or _TreeReader(tree)
    defects: list[Defect] = []
    texts = [c.text for c in draft.criteria]
    if not texts:
        defects.append(Defect("V6", "criteria-count", "0"))
    else:
        try:
            validate_acceptance_criteria_count(texts)
        except ValueError:
            defects.append(Defect("V6", "criteria-count", str(len(texts))))
    title = draft.title.strip()
    if _is_placeholder(title) or _DECLINE_RE.match(title):
        defects.append(Defect("V6", "placeholder", "title"))
    if any(_is_placeholder(t) for t in texts):
        defects.append(Defect("V6", "placeholder", "criteria"))
    if _UNPARSEABLE_PLAN_TEXT in draft.proposed_changes:
        defects.append(Defect("V6", "placeholder", "proposed_changes"))
    if require_verify_ref:
        refs = [r for c in draft.criteria if c.verify_ref and (r := c.verify_ref.strip())]
        if not refs:
            defects.append(Defect("V6", "verify-ref"))
        for ref in dict.fromkeys(refs):
            if not _verify_ref_resolves(ref, draft, reader):
                # One defect per ref so the fix turn sees which to repair.
                code = "verify-ref-undeclared" if _undeclared_new_test(ref, draft, reader) else "verify-ref"
                defects.append(Defect("V6", code, ref))
        # verify_refs stay parallel to the criteria, so a shared ref is refused,
        # never de-duplicated away.
        defects += [
            Defect("V6", "verify-ref-duplicate", ref)
            for ref, count in Counter(refs).items() if count > 1
        ]
    if scope_check is not None:
        paths = list(dict.fromkeys(_norm(e.path) for e in draft.edits))
        ok, detail = scope_check(draft.proposed_changes, paths)
        if not ok:
            # Name the uncovered files so the fix turn knows what to pair.
            subject = detail.rpartition("for: ")[2].strip()
            defects.append(Defect("V6", "scope", subject))
    return tuple(defects)


def validate(
    draft: ValidityDraft,
    tree: VirtualTree,
    *,
    admitted_flags: frozenset[str] = frozenset(),
    required_paths: frozenset[str] = frozenset(),
    overlay_env: str = "production",
    require_verify_ref: bool = True,
    scope_check: ScopeCheck | None = None,
) -> ValidityVerdict:
    """Run V4 (targets, then references), V5, then V6 over one shared reader.

    Defects keep that order; the V5 ``orphan-flag`` from
    :func:`check_references` precedes :func:`check_shape`'s V5 defects.
    """
    reader = _TreeReader(tree)
    return ValidityVerdict(defects=(
        *check_targets(draft, tree, reader=reader),
        *check_references(draft, tree, reader=reader),
        *check_shape(
            draft, tree, admitted_flags=admitted_flags, required_paths=required_paths,
            overlay_env=overlay_env, reader=reader,
        ),
        *check_criteria(
            draft, tree, require_verify_ref=require_verify_ref,
            scope_check=scope_check, reader=reader,
        ),
    ))


def record_invalid(
    memory: Memory,
    gate_activations: GateActivationBackend,
    plan: EvolutionPlan,
    verdict: ValidityVerdict,
    *,
    gate: str = PLAN_VALIDITY_GATE,
) -> None:
    """Persist the just-minted *plan* already retired ``obsolete``, and log it.

    The reason is the first defect's ``[invalid:V<n>:<code>:<subject>]``
    (:attr:`Defect.reason`). The write goes through
    ``Memory.save_refused_plan``, so the row is born terminal with
    ``refused_at_submission=True`` and is never approvable: a refused mint is
    not an owned prune, so ``remediation_tracker.is_owned_obsolete_row`` never
    credits it. One ``invalid`` gate row follows the write, logged under
    *gate* (``plan_lineage`` for a V3 defect). An ``ok`` verdict raises
    :class:`ValueError` before any write.
    """
    if verdict.ok:
        raise ValueError("record_invalid needs a verdict with at least one defect")
    reason = verdict.defects[0].reason
    memory.save_refused_plan(plan, reason)
    log_gate_activation(gate_activations, gate, INVALID_ACTION, reason)


# ── Replay adapters ──────────────────────────────────────────────────────────


def legacy_draft(
    draft: PlanDraft, tracked: frozenset[str] = frozenset(),
) -> ValidityDraft:
    """Project a stored :class:`PlanDraft` (no symbols, owner or ``verify_ref``).

    A path is a ``create`` only when it is untracked in *tracked* and some
    ``proposed_changes`` clause naming its basename (identifier-bounded) says
    new/create/add; otherwise ``modify``. *tracked* extends the AC's one-argument
    signature: it defaults to empty (every path untracked), which only the
    tree-free V6 replay uses, since V6 never reads edit modes.
    """
    edits: list[PlanEdit] = []
    for path in dict.fromkeys(_norm(raw) for raw in draft.files_affected):
        name = PurePosixPath(path).name
        name_re = re.compile(rf"(?<![\w.]){re.escape(name)}(?!\w)")
        creates = path not in tracked and any(
            name_re.search(clause) and _CREATE_WORD_RE.search(clause)
            for clause in draft.proposed_changes
        )
        edits.append(PlanEdit(path, "", "create" if creates else "modify"))
    return ValidityDraft(
        title=draft.title,
        edits=tuple(edits),
        existing_owner=None,
        criteria=tuple(Criterion(text) for text in draft.acceptance_criteria),
        proposed_changes=tuple(draft.proposed_changes),
    )


def _legacy_flag_edits(
    draft: PlanDraft, flag_index: dict[str, str] | None = None,
) -> tuple[PlanEdit, ...]:
    """Synthetic flag edits on a touched flag surface, for V5 only.

    *flag_index* defaults to the current tree's :func:`_flag_form_index`; replay
    injects one built from the pinned tree's registries.
    """
    surfaces = [p for p in (_norm(f) for f in draft.files_affected) if _is_flag_surface(p)]
    if not surfaces:
        return ()
    index = flag_index if flag_index is not None else _flag_form_index()
    prose = "\n".join((draft.title, *draft.proposed_changes))
    flags: list[str] = []
    for form, flag in index.items():
        if flag in flags:
            continue
        if re.search(rf"(?<!\w){re.escape(form)}(?!\w)", prose):
            flags.append(flag)
    return tuple(PlanEdit(surfaces[0], flag) for flag in flags)


def _verdict(defects: Sequence[Defect]) -> Verdict:
    return "refuse" if defects else "keep"


def v4_targets(draft: PlanDraft, ctx: ReplayContext) -> Verdict:
    """Replay V4 over the legacy projection; ``keep`` with no pinned tree."""
    if ctx.tree is None:
        return "keep"
    return _verdict(check_targets(legacy_draft(draft, ctx.tree.tracked), VirtualTree(ctx.tree)))


def v5_shape(draft: PlanDraft, ctx: ReplayContext) -> Verdict:
    """Replay V5 over the legacy projection plus synthetic flag edits."""
    if ctx.tree is None:
        return "keep"
    tree = VirtualTree(ctx.tree)
    reader = _TreeReader(tree)
    flag_index = _flag_form_index(_pinned_manifested_flags(reader))
    projected = legacy_draft(draft, ctx.tree.tracked)
    shaped = replace(projected, edits=projected.edits + _legacy_flag_edits(draft, flag_index))
    return _verdict(check_shape(shaped, tree, flag_index=flag_index, reader=reader))


def v6_criteria(draft: PlanDraft, ctx: ReplayContext) -> Verdict:
    """Replay V6 without ``verify_ref`` or the scope gate (no tree read)."""
    projected = legacy_draft(draft)
    return _verdict(check_criteria(projected, None, require_verify_ref=False))


def v4_v6(draft: PlanDraft, ctx: ReplayContext) -> Verdict:
    """Replay V4, V5 and V6 together over one reader."""
    if ctx.tree is None:
        return "keep"
    tree = VirtualTree(ctx.tree)
    reader = _TreeReader(tree)
    flag_index = _flag_form_index(_pinned_manifested_flags(reader))
    projected = legacy_draft(draft, ctx.tree.tracked)
    shaped = replace(projected, edits=projected.edits + _legacy_flag_edits(draft, flag_index))
    return _verdict((
        *check_targets(projected, tree, reader=reader),
        *check_shape(shaped, tree, flag_index=flag_index, reader=reader),
        *check_criteria(projected, tree, require_verify_ref=False, reader=reader),
    ))
