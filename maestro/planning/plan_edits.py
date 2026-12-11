"""The plan edit vocabulary: one ``(path, symbol, mode)`` triple (proposal 163).

:class:`PlanEdit` is the one edit shape the plan author schema and the
``create:<path>`` lineage key reuse, and the shape
:mod:`maestro.planning.plan_validity` checks against the tree.
:func:`coerce_edits` reads a stored or authored edit list back into
:class:`PlanEdit` instances, and :func:`format_edit` is the one rendering the
review notice and a minted plan's ``proposed_changes`` share. It is a stdlib-only
leaf - no ``maestro`` import - so :mod:`maestro.memory` can import it later
without an import cycle.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, TypeGuard, get_args

#: What an edit does to its path: change it, create it, or delete it.
EditMode = Literal["modify", "create", "delete"]
#: The :data:`EditMode` members in declaration order.
EDIT_MODES: tuple[str, ...] = get_args(EditMode)


def is_edit_mode(value: object) -> TypeGuard[EditMode]:
    """Whether *value* is an :data:`EDIT_MODES` member (the one vocabulary owner)."""
    return value in EDIT_MODES


@dataclass(frozen=True)
class PlanEdit:
    """One planned edit: a repo-relative *path*, an optional *symbol*, a *mode*."""

    path: str
    symbol: str = ""
    mode: EditMode = "modify"


def coerce_edits(raw: object) -> list[PlanEdit] | None:
    """Read *raw* back into edits; ``None`` for ``None`` or a non-list.

    An item survives only as a dict whose ``path`` is a non-empty ``str``,
    whose ``symbol`` is a ``str`` (missing means ``""``) and whose ``mode`` is
    an :data:`EDIT_MODES` member (missing means ``"modify"``); every other item
    is dropped.
    """
    if not isinstance(raw, list):
        return None
    edits: list[PlanEdit] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        symbol = item.get("symbol", "")
        mode = item.get("mode", "modify")
        if not isinstance(path, str) or not path or not isinstance(symbol, str):
            continue
        if is_edit_mode(mode):
            edits.append(PlanEdit(path, symbol, mode))
    return edits


def format_edit(edit: PlanEdit) -> str:
    """``<mode> <path>::<symbol>``, or ``<mode> <path>`` when the symbol is empty."""
    if edit.symbol:
        return f"{edit.mode} {edit.path}::{edit.symbol}"
    return f"{edit.mode} {edit.path}"


@dataclass(frozen=True)
class UnaffectedSite:
    """An author disclaim: the site *site* of *path* names a deleted word only
    because a different symbol shares the name, for *reason*.

    An empty *site* disclaims every site of the file.
    """

    path: str
    site: str = ""
    reason: str = ""


#: At most this many disclaims per plan — the review message's item cap
#: (``plan_review_message.REVIEW_MSG_MAX_ITEMS``), so the reviewer sees every
#: disclaim the content hash binds.
UNAFFECTED_SITES_MAX_ITEMS = 10
#: A disclaim reason is cut to this many characters, so it stays one short line.
UNAFFECTED_REASON_MAX_CHARS = 160


def coerce_unaffected_sites(raw: object) -> list[UnaffectedSite] | None:
    """Read *raw* back into disclaims; ``None`` for ``None`` or a non-list.

    An item survives only as a dict whose ``path`` is a non-empty ``str`` and
    whose ``site`` and ``reason`` are ``str`` (missing means ``""``); every
    other item is dropped, as :func:`coerce_edits` drops a malformed edit.
    Only the first :data:`UNAFFECTED_SITES_MAX_ITEMS` survivors are kept, each
    reason cut to :data:`UNAFFECTED_REASON_MAX_CHARS`, so nothing the hash
    binds is hidden from the reviewer.
    """
    if not isinstance(raw, list):
        return None
    sites: list[UnaffectedSite] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        site = item.get("site", "")
        reason = item.get("reason", "")
        if isinstance(path, str) and path and isinstance(site, str) and isinstance(reason, str):
            sites.append(UnaffectedSite(path, site, reason[:UNAFFECTED_REASON_MAX_CHARS]))
    return sites[:UNAFFECTED_SITES_MAX_ITEMS]


def format_unaffected_site(site: UnaffectedSite) -> str:
    """``<path>::<site> — <reason>``, or ``<path> (every site) — <reason>``."""
    where = f"{site.path}::{site.site}" if site.site else f"{site.path} (every site)"
    return f"{where} — {site.reason}"


#: How a plan changes the signature that forces a caller file: delete the
#: symbol, rename it, or remove a required parameter.
SignatureChange = Literal["delete", "rename", "remove-parameter"]
#: The :data:`SignatureChange` members in declaration order.
SIGNATURE_CHANGES: tuple[str, ...] = get_args(SignatureChange)


def is_signature_change(value: object) -> TypeGuard[SignatureChange]:
    """Whether *value* is a :data:`SIGNATURE_CHANGES` member."""
    return value in SIGNATURE_CHANGES


@dataclass(frozen=True)
class ForcedCallsite:
    """An author declaration: *path* is edited only because the plan's
    *change* to *forced_by* (``"<path>::<symbol>"`` in another file) breaks
    its call sites (``[loop] plan_forced_callsites_enabled``)."""

    path: str
    forced_by: str
    change: SignatureChange


#: At most this many forced call-site declarations per plan — the review
#: message's item cap, so the reviewer sees every declaration the hash binds.
FORCED_CALLSITES_MAX_ITEMS = 10


def coerce_forced_callsites(raw: object) -> list[ForcedCallsite] | None:
    """Read *raw* back into declarations; ``None`` for ``None`` or a non-list.

    An item survives only as a dict whose ``path`` and ``forced_by`` are
    non-empty ``str`` and whose ``change`` is a :data:`SIGNATURE_CHANGES`
    member; every other item is dropped, as :func:`coerce_unaffected_sites`
    drops a malformed disclaim. A repeated declaration is kept once, in first
    order, so it neither renders twice nor spends the cap. Only the first
    :data:`FORCED_CALLSITES_MAX_ITEMS` survivors are kept.
    """
    if not isinstance(raw, list):
        return None
    forced: list[ForcedCallsite] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        path = item.get("path")
        forced_by = item.get("forced_by")
        change = item.get("change")
        if (
            isinstance(path, str) and path and isinstance(forced_by, str) and forced_by
            and is_signature_change(change)
        ):
            forced.append(ForcedCallsite(path, forced_by, change))
    return list(dict.fromkeys(forced))[:FORCED_CALLSITES_MAX_ITEMS]


def format_forced_callsite(fc: ForcedCallsite) -> str:
    """``<path> — call sites of <forced_by> (<change>)``."""
    return f"{fc.path} — call sites of {fc.forced_by} ({fc.change})"
