"""The site-level reference sweep a mint author sees (proposal 163).

:func:`~maestro.tree_retrieval.reference_closure` names the *files* that
reference a word; this module narrows each hit to the *site* inside it — the
top-level def or class (``Class.method`` inside a class) whose lines name the
word — so a plan that lists a test file but misses one test in it is caught.

- :func:`closure_word` is the word the closure seeks for one edit (shared with
  the V4 reference checks in :mod:`maestro.planning.plan_validity`).
- :func:`enclosing_sites` maps each matching line of a parsed ``.py`` text to
  its enclosing name (decorators belong to their def, a nested helper to its
  outer def; a module-level line has no name).
- :func:`site_covered` decides whether the plan's edits already declare a site.
- :func:`sweep_references` (filtered like V4 by
  :mod:`maestro.planning.reference_precision`, minus disclaimed sites) runs one closure over a draft's delete and modify
  edits and returns the undeclared sites, ordered and capped
  (:data:`SWEEP_MAX_SITES_PER_FILE`, :data:`SWEEP_MAX_SITES`), counting what it
  drops and naming each file the caps cut; :func:`render_sweep` renders whole
  lines within :data:`SWEEP_MAX_CHARS`.

Pure and read-only: no SDK import, no ``subprocess``, no write. The mint
workflow runs :func:`sweep_references` through ``asyncio.to_thread``.
"""

from __future__ import annotations

import ast
import logging
import re
from collections.abc import Iterable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import PurePosixPath

from maestro.planning.plan_edits import EditMode, PlanEdit, UnaffectedSite
from maestro.planning.reference_precision import (
    SymbolHome,
    module_definition,
    module_name,
    reference_lines,
    symbol_home,
)
from maestro.tree_retrieval import (
    TreeView,
    is_closure_doc,
    read_door_text,
    reference_closure,
    resolve_tool_path,
)

logger = logging.getLogger(__name__)

#: The most sites one file contributes to a sweep (the rest are counted as dropped).
SWEEP_MAX_SITES_PER_FILE = 8
#: The most sites one sweep lists (the rest are counted as dropped).
SWEEP_MAX_SITES = 40
#: The most characters :func:`render_sweep` emits; lines are never cut.
SWEEP_MAX_CHARS = 3200

#: Site order within a mode: tests first, then code, scripts, then docs evidence.
_ROOT_RANK: tuple[str, ...] = ("tests/", "maestro/", "scripts/")


def _norm(path: str) -> str:
    return PurePosixPath(path).as_posix() if path else path


def closure_word(edit: PlanEdit) -> str | None:
    """The word the reference closure seeks for *edit*.

    A named symbol maps to its last dotted segment; a whole-file delete of a
    ``.py`` file maps to its dotted module name; anything else is ``None``.
    """
    if edit.symbol:
        return edit.symbol.rpartition(".")[2]
    path = _norm(edit.path)
    if edit.mode == "delete" and path.endswith(".py"):
        return module_name(path) or None
    return None


@dataclass(frozen=True)
class ReferenceSite:
    """One place that names *word*: a *path* and, in ``.py``, its *enclosing* name.

    *mode* is the mode of the edit the word came from; *enclosing* is ``""`` for
    a module-level line, an unparseable file, or a non-``.py`` file.
    """

    word: str
    mode: EditMode
    path: str
    enclosing: str = ""

    @property
    def locator(self) -> str:
        """``path::enclosing``, or the bare path when there is no enclosing name."""
        return f"{self.path}::{self.enclosing}" if self.enclosing else self.path


@dataclass(frozen=True)
class ReferenceSweep:
    """The undeclared sites of one draft, what the caps dropped, the
    ``(word, total files)`` pairs too common to list, and the
    ``(path, unlisted sites)`` pairs of each file the site caps cut (counted
    within *dropped*), so a cut file is still named."""

    sites: tuple[ReferenceSite, ...] = ()
    dropped: int = 0
    too_common: tuple[tuple[str, int], ...] = ()
    overflow: tuple[tuple[str, int], ...] = ()


def _word_re(word: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])")


def _span_start(node: ast.stmt) -> int:
    decorators: list[ast.expr] = getattr(node, "decorator_list", [])
    return min([node.lineno, *(d.lineno for d in decorators)])


def _member_name(stmt: ast.stmt) -> str | None:
    """The name a class-body statement defines, or ``None`` for any other line."""
    if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return stmt.name
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        target = stmt.targets[0]
        return target.id if isinstance(target, ast.Name) else None
    if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
        return stmt.target.id
    return None


def _line_names(module: ast.Module) -> dict[int, str]:
    """``{line: enclosing name}`` for every line inside a top-level def or class."""
    names: dict[int, str] = {}
    for stmt in module.body:
        if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        end = stmt.end_lineno or stmt.lineno
        for line in range(_span_start(stmt), end + 1):
            names[line] = stmt.name
        if not isinstance(stmt, ast.ClassDef):
            continue
        for member in stmt.body:
            name = _member_name(member)
            if name is None:
                continue
            member_end = member.end_lineno or member.lineno
            for line in range(_span_start(member), member_end + 1):
                names[line] = f"{stmt.name}.{name}"
    return names


def enclosing_sites(
    text: str, module: ast.Module, word: str, *, lines: AbstractSet[int] | None = None,
) -> tuple[str, ...]:
    """The distinct enclosing names of *text*'s lines naming *word*, in line order.

    With *lines*, only those line numbers are considered (the reference lines
    :func:`~maestro.planning.reference_precision.reference_lines` keeps).

    A line inside a top-level def or class maps to its name (decorators
    included); inside a class, a member def or assignment maps to
    ``Class.member``. A nested helper maps to its outer def, and a
    module-level line to ``""``.
    """
    pattern = _word_re(word)
    names = _line_names(module)
    found: dict[str, None] = {}
    # ``split("\n")``, not ``splitlines()``: the latter also breaks on \x0b,
    # \x0c, \x1c-\x1e, \x85 and U+2028/9, which the tokenizer does not, so the
    # numbering would drift from ``ast`` ``lineno``.
    for number, line in enumerate(text.split("\n"), start=1):
        if lines is not None and number not in lines:
            continue
        if pattern.search(line) is not None:
            found.setdefault(names.get(number, ""), None)
    return tuple(found)


def site_covered(path: str, enclosing: str, edits: Iterable[PlanEdit]) -> bool:
    """Whether an edit on *path* already declares the site *enclosing*.

    Any edit on the path covers a module-level site and any site in a
    non-``.py`` file. Otherwise the edit must have no symbol (the whole file),
    name *enclosing* exactly (a ``Class.member`` names its own definition),
    name the class owning the enclosing member, or name that member bare. A
    bare class site — a class-body line that is no recognised member (its
    docstring, a comment between members, a multi-target assignment) — is
    covered by an edit naming any member of that class.
    """
    for edit in edits:
        if _norm(edit.path) != path:
            continue
        if not edit.symbol or not enclosing or not path.endswith(".py"):
            return True
        owner, _, member = enclosing.rpartition(".")
        if edit.symbol in (enclosing, owner) or (owner and edit.symbol == member):
            return True
        if not owner and edit.symbol.startswith(f"{enclosing}."):
            return True
    return False


def sweep_words(edits: Iterable[PlanEdit]) -> dict[str, EditMode]:
    """``{word: mode}`` for the delete and modify edits (a delete wins a shared word).

    A whole-module delete adds its stem, so the ``from <parent> import <stem>``
    importers are swept too. A delete of a symbol in a non-``.py`` file (a TOML
    key, a doc heading) names no Python identifier, so — as in the V4 check —
    it is swept as a modify, never ranked or rendered as a delete.
    """
    words: dict[str, EditMode] = {}
    for edit in edits:
        if edit.mode == "create" or (word := closure_word(edit)) is None:
            continue
        mode: EditMode = edit.mode
        if edit.symbol and not _norm(edit.path).endswith(".py"):
            mode = "modify"
        found = [word]
        if not edit.symbol and "." in word:
            found.append(word.rpartition(".")[2])
        for item in found:
            if words.get(item) != "delete":
                words[item] = mode
    return words


class _SweepReader:
    """One sweep's reads: each hit file is resolved, read and parsed at most once."""

    def __init__(self, view: TreeView) -> None:
        self._view = view
        self._texts: dict[str, str | None] = {}
        self._modules: dict[str, ast.Module | None] = {}

    def text(self, path: str) -> str | None:
        """*path*'s text through the tool reader, or ``None`` when unreadable."""
        if path not in self._texts:
            self._texts[path] = (
                read_door_text(self._view.root, path)
                if resolve_tool_path(self._view, path) is not None else None
            )
        return self._texts[path]

    def module(self, path: str, text: str) -> ast.Module | None:
        """*text* (read from *path*) parsed, or ``None`` when it does not parse."""
        if path not in self._modules:
            try:
                self._modules[path] = ast.parse(text)
            except SyntaxError:
                # An unparseable file cannot be mapped to sites: one bare-path site.
                self._modules[path] = None
        return self._modules[path]

    def defines(self, dotted: str, name: str) -> ast.stmt | None:
        """The top-level binding of *name* in module *dotted* (``.py`` or ``__init__.py``)."""
        return module_definition(dotted, name, self._parsed)

    def _parsed(self, path: str) -> ast.Module | None:
        text = self.text(path)
        return None if text is None else self.module(path, text)

    def homes(self, edits: Iterable[PlanEdit]) -> dict[str, list[SymbolHome]]:
        """``{word: homes}`` for each deleted ``.py`` symbol of *edits*."""
        homes: dict[str, list[SymbolHome]] = {}
        for edit in edits:
            path = _norm(edit.path)
            if edit.mode != "delete" or not edit.symbol or not path.endswith(".py"):
                continue
            text = self.text(path)
            module = None if text is None else self.module(path, text)
            homes.setdefault(edit.symbol.rpartition(".")[2], []).append(
                symbol_home(path, edit.symbol, module),
            )
        return homes


def _hit_sites(
    reader: _SweepReader, path: str, word: str, mode: EditMode,
    homes: Sequence[SymbolHome] = (),
) -> list[ReferenceSite]:
    text = reader.text(path)
    if text is None:
        return []
    if not path.endswith(".py"):
        return [ReferenceSite(word, mode, path)]
    module = reader.module(path, text)
    if module is None:
        return [ReferenceSite(word, mode, path)]
    lines = None if not homes else reference_lines(
        module, text, word, homes, path=path,
        strings=not path.startswith(("maestro/", "scripts/")), defines=reader.defines,
    )
    names = enclosing_sites(text, module, word, lines=lines)
    if not homes and any(names):
        # Without a known home the file's def sites already point the author
        # there; a module-level line (usually the import) adds no site of its
        # own. With the home known, a surviving module-level line is one V4
        # still counts (only a whole-file disclaim clears it), so its bare-path
        # site is kept for the author to answer.
        names = tuple(name for name in names if name)
    return [ReferenceSite(word, mode, path, name) for name in names]


def _rank(site: ReferenceSite) -> tuple[int, int, str]:
    root = next(
        (i for i, prefix in enumerate(_ROOT_RANK) if site.path.startswith(prefix)),
        len(_ROOT_RANK) + int(is_closure_doc(site.path)),
    )
    return (0 if site.mode == "delete" else 1, root, site.path)


def _capped(
    sites: Sequence[ReferenceSite],
) -> tuple[tuple[ReferenceSite, ...], tuple[tuple[str, int], ...]]:
    """The sites within the caps, and ``(path, cut sites)`` per cut file in rank order."""
    kept: list[ReferenceSite] = []
    per_file: dict[str, int] = {}
    cut: dict[str, int] = {}
    seen: set[str] = set()
    for site in sites:
        if site.locator in seen:
            continue
        seen.add(site.locator)
        if per_file.get(site.path, 0) >= SWEEP_MAX_SITES_PER_FILE or len(kept) >= SWEEP_MAX_SITES:
            cut[site.path] = cut.get(site.path, 0) + 1
            continue
        per_file[site.path] = per_file.get(site.path, 0) + 1
        kept.append(site)
    return tuple(kept), tuple(cut.items())


def _disclaimed(site: ReferenceSite, unaffected: Sequence[UnaffectedSite]) -> bool:
    """Whether a disclaim covers *site*; only a deleted word's site may be
    disclaimed, matching V4, which accepts a disclaim only there."""
    return site.mode == "delete" and any(
        _norm(u.path) == site.path
        # Only a whole-file disclaim covers the module-level site.
        and (not u.site or u.site == site.enclosing)
        for u in unaffected
    )


def sweep_references(
    view: TreeView, edits: Sequence[PlanEdit], *, unaffected: Sequence[UnaffectedSite] = (),
) -> ReferenceSweep:
    """The sites the delete and modify *edits* reference that no edit declares.

    One :func:`~maestro.tree_retrieval.reference_closure` call covers every
    word; each hit file is read again through the tool reader (once per
    sweep, however many words hit it) and mapped to sites; a module-level line
    is a site only in a file with no def site for that word. A word whose hits overflow the closure's path cap is listed as too
    common, never swept. Sites are ordered delete-first, then ``tests/``,
    ``maestro/``, ``scripts/``, docs, and capped; the drops (including docs
    paths past the closure's docs cap) are counted and logged at INFO. Pure
    and blocking.

    A deleted ``.py`` symbol's sites keep only the lines
    :func:`~maestro.planning.reference_precision.reference_lines` keeps (the
    V4 filter), and a deleted word's site *unaffected* disclaims is left out; modify-edit
    words and whole-module deletes are swept as before.
    """
    words = sweep_words(edits)
    if not words:
        return ReferenceSweep()
    sites: list[ReferenceSite] = []
    too_common: list[tuple[str, int]] = []
    unseen_docs = 0
    reader = _SweepReader(view)
    homes = reader.homes(edits)
    for hit in reference_closure(view, list(words)):
        mode = words[hit.word]
        if hit.total > len(hit.paths):
            too_common.append((hit.word, hit.total))
            continue
        unseen_docs += hit.docs_total - len(hit.docs)
        for path in (*hit.paths, *hit.docs):
            sites.extend(
                site for site in _hit_sites(reader, path, hit.word, mode, homes.get(hit.word, ()))
                if not site_covered(path, site.enclosing, edits)
                and not _disclaimed(site, unaffected)
            )
    sites.sort(key=_rank)
    kept, overflow = _capped(sites)
    dropped = sum(n for _, n in overflow) + unseen_docs
    if dropped:
        logger.info(
            "Reference sweep: %d site(s) over the caps not shown (%d kept)", dropped, len(kept),
        )
    return ReferenceSweep(kept, dropped, tuple(too_common), overflow)


def _site_line(site: ReferenceSite) -> str:
    return f"- {site.locator} (names {site.word}; you {site.mode} it)"


def _file_line(path: str, count: int, *, after_sites: bool) -> str:
    """The line naming *path*'s *count* sites not shown as their own lines."""
    if after_sites:
        return f"- {path}: +{count} more"
    return f"- {path}: {count} site(s) not listed"


def _cost(lines: Iterable[str]) -> int:
    """The characters *lines* add to a newline-joined render (one ``\\n`` each)."""
    return sum(len(line) + 1 for line in lines)


def render_sweep(sweep: ReferenceSweep) -> str:
    """Render *sweep* as whole lines within :data:`SWEEP_MAX_CHARS`, or ``""``.

    The too-common words come first, then each file in rank order: its kept
    site lines, closed by ``- <path>: +N more`` counting every site of the
    file not shown as its own line (the caps' cuts and the sites the character
    cap crowds out alike). Room for one ``- <path>: N site(s) not listed``
    line per later file is held back while site lines are placed, so every
    file the sweep reached is named before any one file's sites fill the
    budget. Whatever still does not fit — and the docs paths the closure
    never listed — is counted as ``(+N more sites not shown)``; a shortfall of
    rendered site lines is logged at INFO.
    """
    groups: dict[str, list[str]] = {}
    for site in sweep.sites:
        groups.setdefault(site.path, []).append(_site_line(site))
    cut = dict(sweep.overflow)
    for path in cut:
        groups.setdefault(path, [])
    head = [f"{word} ({total} files): too common to list" for word, total in sweep.too_common]
    if not head and not groups:
        return ""
    sizes = {path: len(lines) + cut.get(path, 0) for path, lines in groups.items()}
    total = len(head) + sweep.dropped - sum(cut.values()) + sum(sizes.values())
    # The budget for the joined lines plus their tail; ``-1``: the first line has no ``\n``.
    budget = SWEEP_MAX_CHARS - len(f"\n(+{total} more sites not shown)") + 1
    summaries = {path: _file_line(path, n, after_sites=False) for path, n in sizes.items()}
    reserve = _cost(summaries.values())
    out: list[str] = []
    shown = 0
    for line in head:
        if _cost([*out, line]) + reserve <= budget:
            out.append(line)
            shown += 1
    site_lines = 0
    for path, lines in groups.items():
        reserve -= len(summaries[path]) + 1
        placed: list[str] = []
        for line in lines:
            rest = sizes[path] - len(placed) - 1
            closing = [_file_line(path, rest, after_sites=True)] if rest else []
            if _cost([*out, *placed, line, *closing]) + reserve > budget:
                break
            placed.append(line)
        rest = sizes[path] - len(placed)
        if placed:
            out += [*placed, *([_file_line(path, rest, after_sites=True)] if rest else [])]
        elif _cost([*out, summaries[path]]) <= budget:
            out.append(summaries[path])
        else:
            continue
        shown += sizes[path]
        site_lines += len(placed)
    if site_lines < len(sweep.sites):
        logger.info(
            "Reference sweep render: %d of %d kept site(s) shown as their own line "
            "within %d chars", site_lines, len(sweep.sites), SWEEP_MAX_CHARS,
        )
    if total > shown:
        out.append(f"(+{total - shown} more sites not shown)")
    return "\n".join(out)
