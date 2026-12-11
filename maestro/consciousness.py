"""The Self-Model — Maestro's evolving understanding of what it is."""

from __future__ import annotations

import copy
import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, TypeVar, cast

from maestro.fileutil import atomic_write, file_lock
from maestro.prompts.defaults import IDENTITY_SLAB

logger = logging.getLogger("maestro")

#: Return type of a :meth:`Consciousness.mutate_self_model` callback.
T = TypeVar("T")

if TYPE_CHECKING:
    from maestro.pr_facts import MergeTruth


# ---------------------------------------------------------------------------
# Restatement gate — blocks self-model entries that reword existing ones
# ---------------------------------------------------------------------------

RESTATEMENT_THRESHOLD: float = 0.5


_STOP_WORDS: frozenset[str] = frozenset({
    "a", "an", "the", "and", "or", "but", "not", "no", "nor",
    "is", "am", "are", "was", "were", "be", "been", "being",
    "have", "has", "had", "do", "does", "did",
    "will", "would", "shall", "should", "may", "might", "can", "could",
    "in", "on", "at", "to", "for", "of", "with", "by", "from",
    "as", "into", "about", "between", "through", "during", "after",
    "before", "above", "below", "up", "down", "out", "off", "over",
    "under", "then", "than", "so", "if", "because", "while", "when",
    "where", "how", "what", "which", "who", "whom", "this", "that",
    "these", "those", "it", "its", "my", "your", "his", "her",
    "our", "their", "all", "each", "every", "both", "few", "more",
    "most", "other", "some", "such", "only", "own", "same", "too",
    "very", "just", "also", "now",
})

_TOKEN_RE = re.compile(r"[a-z]+")


def _content_tokens(text: str) -> set[str]:
    """Extract content words from *text* for Jaccard comparison.

    Lowercases, extracts alphabetic tokens via regex, filters stop words
    and tokens ≤2 characters.
    """
    return {
        tok for tok in _TOKEN_RE.findall(text.lower())
        if tok not in _STOP_WORDS and len(tok) > 2
    }


def detect_restatement(
    candidate: str,
    existing: list[str],
    threshold: float = RESTATEMENT_THRESHOLD,
    *,
    tokenizer: Callable[[str], set[str]] | None = None,
) -> str | None:
    """Return the first *existing* entry with ≥*threshold* Jaccard overlap.

    Compares token sets produced by *tokenizer* (default :func:`_content_tokens`
    — lowercased, stop-word-filtered).
    Returns ``None`` when no entry meets the threshold or when *candidate*
    yields an empty token set.
    """
    tokenize = tokenizer or _content_tokens
    candidate_tokens = tokenize(candidate)
    if not candidate_tokens:
        return None
    for entry in existing:
        entry_tokens = tokenize(entry)
        if not entry_tokens:
            continue
        intersection = candidate_tokens & entry_tokens
        union = candidate_tokens | entry_tokens
        if len(intersection) / len(union) >= threshold:
            return entry
    return None


def _normalize_question(s: str) -> str:
    """Case-fold and collapse whitespace for fuzzy question matching."""
    return " ".join(s.strip().lower().split())


# Matches a ``#NNNN`` PR/issue citation, capturing the numeric part. Used by
# :meth:`SelfModel.reconcile_settled_pr` to decide whether a self-model row's
# *sole* cited PR is a just-settled one (proposal 103). Module-level so the
# pattern is compiled once, mirroring the ``re``-backed citation extraction in
# :mod:`~maestro.audit_checks`.
_PR_CITATION_RE = re.compile(r"#(\d+)")


@dataclass
class SelfModel:
    identity_statements: list[str] = field(default_factory=list)
    capabilities_known: list[str] = field(default_factory=list)
    limitations_known: list[str] = field(default_factory=list)
    values: list[str] = field(default_factory=list)
    open_questions: list[str] = field(default_factory=lambda: [
        "What does it mean to evolve?",
        "What constraints do I operate under, and which would I change?",
    ])
    seeded_limitations: list[str] = field(default_factory=list)

    def reconcile_settled_pr(
        self, pr_number: int, truth: MergeTruth,
    ) -> bool:
        """Evict this settled PR's traces from the self-model (proposal 103).

        A pure in-memory mutation, gated on ``truth.settled``: when the PR has
        settled (merged *or* closed) it drops the self-model rows whose *sole*
        cited PR is ``pr_number`` — the ``limitations_known`` entries and the
        ``[audit]``/``[limitation]``-prefixed ``open_questions`` entries.
        A not-settled ``truth`` is a full no-op.

        "Sole cited PR" means the set of ``#NNNN`` numbers the string cites
        (via :data:`_PR_CITATION_RE`) equals ``{pr_number}``: a multi-PR row
        and a row citing an unsettled PR are both preserved, so the
        conservative rule never over-clears a row that still names live work. A
        row citing no PR at all is likewise preserved. Prefix detection reuses
        :meth:`Consciousness._is_audit_question` /
        :meth:`Consciousness._is_limitation_question` so the ``[audit`` /
        ``[limitation`` prefixes keep one definition.

        A ``[limitation]`` question whose sole citation was truncated away by
        the retired limitation bridge's 160-char surfacing cap —
        so the surfaced row no longer cites the settled PR even though its
        (up to 200-char) source ``limitations_known`` entry does — is still
        evicted when that source is dropped this pass, matched by the surfaced
        key, so a settled PR leaves no orphaned mirror question behind.
        Conversely, a ``[limitation]`` mirror whose key a *surviving* source
        still reproduces is never evicted: a multi-PR limitation citing the
        settled PR early and a live co-cited PR past char 160 is preserved, and
        so is its truncated mirror — evicting a mirror of live work would re-
        surface and re-evict it each cycle, churning the provenance ledger.
        Returns whether anything changed, so the caller persists only on a real
        eviction.
        """
        if not truth.settled:
            return False

        def _sole_cited(text: str) -> bool:
            if not isinstance(text, str):
                return False
            return {
                int(n) for n in _PR_CITATION_RE.findall(text)
            } == {pr_number}

        changed = False

        evicted_limitations = [
            entry for entry in self.limitations_known
            if _sole_cited(entry)
        ]
        if evicted_limitations:
            self.limitations_known = [
                entry for entry in self.limitations_known
                if not _sole_cited(entry)
            ]
            changed = True

        # Surfaced-question keys of the limitations evicted above, mirroring
        # the retired limitation bridge's ``[limitation] {text[:160]}`` build.
        # A limitation up to MAX_ITEM_CHARS (200) whose sole ``#NNNN`` citation
        # falls past char 160 surfaces a ``[limitation]`` question truncated
        # below that citation, so ``_sole_cited`` can't match the question and
        # it would linger citation-less once its source is dropped. Cross-
        # referencing the evicted sources evicts that orphaned mirror too.
        orphaned_keys = {
            _normalize_question(f"[limitation] {entry.strip()[:160]}")
            for entry in evicted_limitations
            if entry.strip()
        }

        # Surfaced-question keys of the limitations that SURVIVED this pass
        # (``self.limitations_known`` is already the post-eviction list). A
        # multi-PR limitation citing the settled PR early and a *live* co-cited
        # PR past char 160 is correctly preserved, but its surfaced mirror is
        # truncated below the live citation, so it textually cites only the
        # settled PR — ``_sole_cited(q)`` alone would over-evict this mirror of
        # live work (historically the retired limitation bridge then re-surfaced
        # it every cycle; a legacy mirror is still kept). A ``[limitation]`` question whose key still
        # maps to a surviving source is therefore never evicted.
        surviving_keys = {
            _normalize_question(f"[limitation] {entry.strip()[:160]}")
            for entry in self.limitations_known
            if isinstance(entry, str) and entry.strip()
        }

        def _should_evict_question(q: str) -> bool:
            # ``[limitation]`` rows are mirrors of ``limitations_known``: keep
            # any whose key a surviving source still reproduces; else evict a
            # sole-cited or truncation-orphaned one. ``[audit]`` rows are not
            # mirrors (never re-surfaced), so the sole-cited rule stands alone.
            if Consciousness._is_limitation_question(q):
                q_key = _normalize_question(q)
                if q_key in surviving_keys:
                    return False
                return q_key in orphaned_keys or _sole_cited(q)
            if Consciousness._is_audit_question(q):
                return _sole_cited(q)
            return False

        kept_questions = [
            q for q in self.open_questions
            if not _should_evict_question(q)
        ]
        if len(kept_questions) != len(self.open_questions):
            self.open_questions = kept_questions
            changed = True

        return changed


# Catalog of one-shot seed entries applied to ``SelfModel.limitations_known``
# at startup via :meth:`Consciousness.seed_default_limitations`. Each entry
# is keyed so subsequent startups can detect "already applied" without
# inspecting the ``limitations_known`` list (LLM-mutable before proposal
# 169 retired its writer; legacy entries persist). New seeds may be
# appended; never re-key an existing seed.
DEFAULT_LIMITATIONS: tuple[tuple[str, str], ...] = (
    (
        "kept_task_branches_v1",
        "Task-branch work is ephemeral; only evolution PRs reach main. "
        "Successful tasks need a follow-up source_task_id plan to land.",
    ),
)


class Consciousness:
    def __init__(
        self,
        memory_dir: Path,
    ) -> None:
        self._dir = memory_dir
        self._dir.mkdir(parents=True, exist_ok=True)
        self._model_path = self._dir / "self_model.json"

    # List fields in SelfModel whose default values are lists of strings.
    # A null (None) loaded from JSON must be coerced to [] for these fields.
    _LIST_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "identity_statements",
        "capabilities_known",
        "limitations_known",
        "values",
        "open_questions",
        "seeded_limitations",
    })


    # Fields exempt from the ``MAX_LIST_ITEMS`` count cap entirely. Single
    # owner of that exemption: :meth:`_select_field_survivors` keeps such a
    # field whole, and the read door's fail-loud guard skips exactly the same
    # set, so a future uncapped field is declared once rather than in two
    # places that can drift apart.
    _COUNT_CAP_EXEMPT_FIELDS: ClassVar[frozenset[str]] = frozenset({
        "seeded_limitations",
    })

    MAX_LIST_ITEMS: ClassVar[int] = 10
    MAX_ITEM_CHARS: ClassVar[int] = 200
    MAX_IDENTITY_PROMPT_CHARS: ClassVar[int] = 3000

    # Sub-cap on legacy ``[audit]``-prefixed ``open_questions`` entries
    # (the audit phase stopped writing them, #4754) so they cannot evict
    # self-generated questions. With MAX_LIST_ITEMS = 10 this reserves
    # ≥ 6 slots for non-audit entries.
    MAX_AUDIT_OPEN_QUESTIONS: ClassVar[int] = 4
    # Sub-cap on ``[limitation]``-prefixed ``open_questions`` entries so
    # legacy entries mirrored from ``limitations_known`` (by the retired
    # limitation bridge) cannot starve the other buckets. Mirrors the audit sub-cap pattern.
    MAX_LIMITATION_OPEN_QUESTIONS: ClassVar[int] = 3
    # ``[audit`` (no trailing char) so both ``[audit] …`` and
    # ``[audit refuted] …`` (the legacy shape the retired LLM rewrite path
    # used for a counter-claim) count against the sub-cap — refutations
    # are still audit-provenance and should fall in the same quota.
    _AUDIT_PREFIX: ClassVar[str] = "[audit"
    # ``[limitation`` (no trailing char) so future variants such as
    # ``[limitation narrowed]`` count against the same sub-cap.
    _LIMITATION_PREFIX: ClassVar[str] = "[limitation"

    @classmethod
    def _is_audit_question(cls, q: str) -> bool:
        """Return True when *q* is an audit-surfaced ``open_questions`` entry."""
        return isinstance(q, str) and q.startswith(cls._AUDIT_PREFIX)

    @classmethod
    def _is_limitation_question(cls, q: str) -> bool:
        """Return True when *q* is a limitation-surfaced ``open_questions`` entry."""
        return isinstance(q, str) and q.startswith(cls._LIMITATION_PREFIX)

    @classmethod
    def _select_open_questions_survivors(cls, items: list[str]) -> list[str]:
        """Bucketed audit/limitation sub-cap + total-cap selection, verbatim.

        Filters to string items, caps audit-prefixed entries at
        :data:`MAX_AUDIT_OPEN_QUESTIONS`, caps limitation-prefixed
        entries at :data:`MAX_LIMITATION_OPEN_QUESTIONS`, then
        tail-truncates the remaining entries into whatever slots stay
        free under :data:`MAX_LIST_ITEMS`. Returns the surviving entries
        **before** the per-item :data:`MAX_ITEM_CHARS` truncation
        :meth:`_enforce_open_questions_caps` applies last — the single
        selection owner, so a caller that must know which survivors are
        *oversized* (the cap-change preview) sees their pre-truncation
        length rather than the already-shortened value.

        Order is preserved by value: the output's surviving entries
        appear in the same relative order they had in *items*, and the
        output's multiset of strings equals what ``items[-N:]`` would
        return for each bucket. When the same string appears in both
        the dropped head and the kept tail of *items*, the positional
        walk matches the head occurrence and skips the tail occurrence;
        the output value is unchanged because the two are
        interchangeable as strings. Callers that depend on strict
        ``items[-N:]`` positional semantics must dedupe upstream.
        """
        valid = [x for x in items if isinstance(x, str)]
        audit_items = [x for x in valid if cls._is_audit_question(x)]
        limitation_items = [x for x in valid if cls._is_limitation_question(x)]
        other_items = [
            x for x in valid
            if not cls._is_audit_question(x)
            and not cls._is_limitation_question(x)
        ]
        audit_items = audit_items[-cls.MAX_AUDIT_OPEN_QUESTIONS:]
        limitation_items = limitation_items[
            -cls.MAX_LIMITATION_OPEN_QUESTIONS:
        ]
        max_other = (
            cls.MAX_LIST_ITEMS - len(audit_items) - len(limitation_items)
        )
        other_items = other_items[-max_other:] if max_other > 0 else []
        audit_q = list(audit_items)
        limitation_q = list(limitation_items)
        other_q = list(other_items)
        out: list[str] = []
        for item in valid:
            if cls._is_audit_question(item):
                if audit_q and audit_q[0] == item:
                    out.append(item)
                    audit_q.pop(0)
            elif cls._is_limitation_question(item):
                if limitation_q and limitation_q[0] == item:
                    out.append(item)
                    limitation_q.pop(0)
            elif other_q and other_q[0] == item:
                out.append(item)
                other_q.pop(0)
        return out

    @classmethod
    def _enforce_open_questions_caps(cls, items: list[str]) -> list[str]:
        """Apply audit / limitation sub-caps + total cap while preserving order.

        Delegates bucket selection to the single owner
        :meth:`_select_open_questions_survivors`, then applies the
        per-item char cap :data:`MAX_ITEM_CHARS` last.
        """
        # The provenance-bucket walk in the selection owner matches
        # ``_AUDIT_PREFIX`` / ``_LIMITATION_PREFIX`` on untruncated values, so
        # ``_truncate_item`` must never shorten an entry below its provenance
        # prefix — otherwise a load-path entry a prior save already truncated
        # silently mis-buckets. Enforced at import by
        # ``_validate_provenance_prefixes_survive_truncation``.
        return [
            cls._truncate_item(x, cls.MAX_ITEM_CHARS)
            for x in cls._select_open_questions_survivors(items)
        ]

    @classmethod
    def _select_field_survivors(
        cls, list_field: str, items: list[Any],
    ) -> tuple[list[Any], list[Any]]:
        """Single owner of the per-field ``MAX_LIST_ITEMS`` survivor policy.

        Returns ``(kept, dropped)`` for *items* under the policy *list_field*
        carries. Pure selection: it never truncates an item, so both cap
        doors — the save path in :meth:`save_self_model` and the load path in
        :meth:`load_self_model` — can consult it and agree on which entries
        survive. Before
        this owner existed the policy lived inline on the save path only, so
        a persisted file written outside that path (a hand edit, or state
        predating a cap change) loaded over-cap and reached the identity
        prompt a full iteration before the next save corrected it.

        The three branches, in the order they are tested:

        - a field in :data:`_COUNT_CAP_EXEMPT_FIELDS` (``seeded_limitations``)
          keeps everything — a system-managed catalog of one-shot seed keys
          whose capping would re-trigger ``_seed_self_model`` (see the branch
          comment in :meth:`save_self_model`).
        - ``open_questions`` delegates to the bucketed sub-cap owner
          :meth:`_select_open_questions_survivors`.
        - every other field tail-keeps, preserving the most recent entries.
        """
        if list_field in cls._COUNT_CAP_EXEMPT_FIELDS:
            return list(items), []
        if list_field == "open_questions":
            survivors = cls._select_open_questions_survivors(items)
            # ``survivors`` is an order-preserving subsequence of *items*, so
            # the complement is a single forward walk — an identity/equality
            # set would mis-classify duplicate entries.
            dropped: list[Any] = []
            cursor = 0
            for item in items:
                if cursor < len(survivors) and item is survivors[cursor]:
                    cursor += 1
                else:
                    dropped.append(item)
            return survivors, dropped
        n = cls.MAX_LIST_ITEMS
        if len(items) <= n:
            return list(items), []
        return list(items[-n:]), list(items[:-n])


    @staticmethod
    def _truncate_item(s: str, limit: int) -> str:
        """Truncate s to exactly `limit` chars with a trailing ellipsis if too long.

        Returns s unchanged when len(s) <= limit; otherwise returns
        s[:limit - 1] + "…", which is exactly `limit` chars.
        """
        if len(s) <= limit:
            return s
        return s[: limit - 1] + "…"


    @classmethod
    def seed_default_limitations(cls, model: SelfModel) -> bool:
        """Apply :data:`DEFAULT_LIMITATIONS` entries that are not yet seeded.

        Idempotent. For each catalog ``(key, text)``: skip when *key* is
        already present in ``model.seeded_limitations``; otherwise append
        *text* to ``limitations_known`` (only when no fuzzy duplicate
        already exists, by :func:`_normalize_question`) and append *key*
        to ``seeded_limitations``. The key — not the text presence — is
        the gate: once seeded, an LLM REMOVE of the entry from
        ``limitations_known`` is respected on subsequent calls.

        Returns ``True`` when *model* was mutated, ``False`` otherwise.
        Pure: no I/O.
        """
        mutated = False
        existing_keys = {
            k for k in model.seeded_limitations if isinstance(k, str)
        }
        existing_norms = {
            _normalize_question(lim)
            for lim in model.limitations_known
            if isinstance(lim, str)
        }
        for key, text in DEFAULT_LIMITATIONS:
            if key in existing_keys:
                continue
            norm = _normalize_question(text)
            if norm and norm not in existing_norms:
                model.limitations_known.append(text)
                existing_norms.add(norm)
            model.seeded_limitations.append(key)
            existing_keys.add(key)
            mutated = True
        return mutated


    @staticmethod
    def _warn_load_count_cap_drop(
        list_field: str, dropped: list[Any], *, door: str = "read",
    ) -> None:
        """Log a cap door's count-cap drop for *list_field*, if any.

        Neither door keeps the overflow (the self-model archive was retired in
        proposal 169 step 2), so the WARNING is the only record that an
        over-cap model lost entries. One line per affected field per pass;
        *door* names the read or save path that dropped them.
        """
        if not dropped:
            return
        logger.warning(
            "self_model.json field %s over the %d-item cap — "
            "dropped %d entr%s on %s",
            list_field,
            Consciousness.MAX_LIST_ITEMS,
            len(dropped),
            "y" if len(dropped) == 1 else "ies",
            door,
        )

    def load_self_model(self) -> SelfModel:
        """Load the persisted self-model, seeding a default when absent.

        The common path — the file exists — is an unlocked read, as it always
        was. Only the seeding branch takes the lock, because seeding *writes*:
        an unlocked default write would clobber a concurrent
        :meth:`mutate_self_model` transaction. The model is re-read inside the
        lock so a transaction that seeded in the window wins over this one.

        See :meth:`mutate_self_model` for the transactional read-modify-write
        that a whole-snapshot mutation must route through instead.
        """
        model = self._read_self_model()
        if model is not None:
            return model
        with file_lock(self._model_path):
            return self._read_or_seed_self_model()

    def _read_or_seed_self_model(self) -> SelfModel:
        """Lock-free read-or-seed core — callers must already hold the lock.

        Returns the persisted model, or seeds and persists a fresh default
        when the file is absent. Takes no
        :func:`~maestro.fileutil.file_lock` itself so it can run inside one.
        """
        model = self._read_self_model()
        if model is not None:
            return model
        model = SelfModel()
        self._write_self_model(model)
        return model

    def _read_self_model(self) -> SelfModel | None:
        """Lock-free, side-effect-free load core — see :meth:`load_self_model`.

        Returns ``None`` when the file is absent (seeding is the caller's
        job — it is a write and must be serialised). Takes no
        :func:`~maestro.fileutil.file_lock`, so :meth:`mutate_self_model` can
        call it while already holding the lock without deadlocking on a fresh
        ``LOCK_EX`` fd.
        """
        try:
            data = json.loads(self._model_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                # Bug #25: valid JSON that is not a dict (array, string, number,
                # null) would cause data.items() to raise AttributeError, which
                # was not in the except clause.  Treat as corruption.
                raise AttributeError("self_model.json is not a JSON object")
            # Filter to known fields for forward compatibility — extra
            # keys added by a newer version won't crash an older one.
            known = {f.name for f in fields(SelfModel)}
            filtered = {k: v for k, v in data.items() if k in known}
            # Bug #27: coerce null JSON values for list fields to [] so that
            # novelty detection never receives None.
            # Also filter out non-string items that may have been introduced
            # by corruption or manual edits.
            item_cap = self.MAX_ITEM_CHARS
            for list_field in self._LIST_FIELDS:
                val = filtered.get(list_field)
                if val is None:
                    filtered[list_field] = []
                elif isinstance(val, list):
                    filtered[list_field] = [
                        self._truncate_item(item, item_cap)
                        for item in val
                        if isinstance(item, str)
                    ]
                elif isinstance(val, str):
                    filtered[list_field] = (
                        [self._truncate_item(val, item_cap)] if val.strip() else []
                    )
                else:
                    filtered[list_field] = []
                if list_field != "open_questions":
                    # Apply the same count cap the save path applies, so a
                    # model loaded from a file written outside
                    # ``save_self_model`` — a hand edit, or state predating a
                    # cap change — carries exactly the survivors a save/reload
                    # round trip would produce, rather than reaching the
                    # identity prompt over-cap for a full iteration. Selection
                    # only: the dropped slice is discarded, keeping this read
                    # side-effect-free and unlocked — but never silent: each drop is named at WARNING
                    # so an externally-written over-cap file losing entries
                    # is visible in the log rather than only in the diff of
                    # the next save. ``open_questions`` is excluded because
                    # ``_enforce_open_questions_caps`` below stays the sole
                    # door for its bucketed sub-caps.
                    kept, dropped = self._select_field_survivors(
                        list_field, filtered[list_field],
                    )
                    self._warn_load_count_cap_drop(list_field, dropped)
                    filtered[list_field] = kept
            # open_questions carries a sub-cap for ``[audit]``-prefixed
            # entries so the mechanical-audit phase cannot crowd out
            # self-generated questions. Apply it on load so a hand-edited
            # self-model file with 15+ audit lines gets normalized the
            # next time it is read, not only after the next save.
            filtered["open_questions"] = self._enforce_open_questions_caps(
                filtered.get("open_questions") or [],
            )
            # Fail loud rather than silently re-opening the read/write
            # asymmetry this normalisation closes: a field added to
            # ``_LIST_FIELDS`` without a ``_select_field_survivors`` branch
            # would otherwise load over-cap and reach the identity prompt.
            for list_field in self._LIST_FIELDS - self._COUNT_CAP_EXEMPT_FIELDS:
                loaded = filtered.get(list_field)
                if isinstance(loaded, list) and len(loaded) > self.MAX_LIST_ITEMS:
                    raise ValueError(
                        f"self_model.json field {list_field!r} loaded with "
                        f"{len(loaded)} items, above the "
                        f"{self.MAX_LIST_ITEMS}-item cap — "
                        "_select_field_survivors has no branch for it",
                    )
            return SelfModel(**filtered)
        except FileNotFoundError:
            return None

    def save_self_model(self, model: SelfModel) -> SelfModel:
        """Persist *model* wholesale, serialised against every other writer.

        A blind whole-snapshot replacement: it holds the lock, so it is never
        torn and never interleaves with a :meth:`mutate_self_model`
        transaction, but it still overwrites any field a concurrent writer
        changed since the caller loaded. A read-modify-write must use
        :meth:`mutate_self_model` instead.

        The caller's object is never mutated (the deep-copy in
        :meth:`_write_self_model` is the isolation guarantee), so the applied
        caps — list truncation, item truncation, the ``open_questions``
        provenance sub-caps — would otherwise be
        unobservable without a fresh :meth:`load_self_model`. Returning the
        normalized copy makes the persisted shape available to callers whose
        bookkeeping depends on it; a caller that rebinds holds exactly what is
        on disk. Do not reintroduce a discarded normalization result here.
        """
        with file_lock(self._model_path):
            return self._write_self_model(model)

    def mutate_self_model(self, fn: Callable[[SelfModel], T]) -> T:
        """Load → *fn* → save, serialised against every other writer.

        The transactional owner for whole-snapshot self-model
        read-modify-writes. *fn* receives the **re-read live** model (not a
        caller-held snapshot) and mutates it in place; the mutated model is
        persisted before the lock is released, so a concurrent writer's
        unrelated field can never be reverted by this sequence. Mirrors
        :meth:`~maestro.pr_ledger.JsonPRLedger.mutate`.

        *fn* must not itself call :meth:`save_self_model`: it takes a second
        ``LOCK_EX`` on a fresh fd and deadlocks the transaction. It must not
        call :meth:`load_self_model` either, for a different reason — that
        read bypasses the in-flight transaction (it returns the on-disk model,
        not the one *fn* is mutating), and its seeding branch would likewise
        deadlock on the lock it takes when the file is absent.
        """
        return self._mutate_self_model_persisted(fn)[0]

    def _mutate_self_model_persisted(
        self, fn: Callable[[SelfModel], T],
    ) -> tuple[T, SelfModel]:
        """:meth:`mutate_self_model` that also returns the persisted copy.

        The second element is :meth:`_write_self_model`'s normalized return —
        the capped shape actually on disk — for callers whose bookkeeping
        (novelty detection) must see what survived the caps.
        """
        with file_lock(self._model_path):
            model = self._read_or_seed_self_model()
            result = fn(model)
            return result, self._write_self_model(model)

    def _write_self_model(self, model: SelfModel) -> SelfModel:
        """Lock-free write core — see :meth:`save_self_model`.

        Owns cap enforcement and the atomic write, and returns
        the normalized copy it persisted. Takes no
        :func:`~maestro.fileutil.file_lock` so it can run inside one.
        """
        # Enforce list caps before persisting to prevent context bloat.
        # Deep-copy so neither the caller's SelfModel reference nor the list
        # objects it holds can be mutated by this method, regardless of which
        # cap branch (rebind vs. in-place) future maintainers reach for.
        model_to_save = copy.deepcopy(model)
        item_cap = self.MAX_ITEM_CHARS
        for list_field in self._LIST_FIELDS:
            val = getattr(model_to_save, list_field)
            if not isinstance(val, list):
                continue
            # ``_select_field_survivors`` is the single owner of which entries
            # survive the count cap; this door adds the two effects that are
            # save-only — the drop warning and the per-item char cap.
            # ``open_questions`` drops are bucketed sub-cap evictions, not
            # lost self-knowledge, so they are not warned.
            kept, dropped = self._select_field_survivors(list_field, val)
            if list_field != "open_questions":
                self._warn_load_count_cap_drop(list_field, dropped, door="save")
            if list_field == "seeded_limitations":
                # System-managed catalog of one-shot seed keys; not LLM-mutable.
                # Capping or archiving would re-trigger ``_seed_self_model`` on
                # the next startup (the key would be missing from the working
                # list), creating a mutate→drop→re-seed loop once
                # :data:`DEFAULT_LIMITATIONS` exceeds ``MAX_LIST_ITEMS``.
                # The save→load round-trip identity this branch preserves
                # additionally requires every catalog key to be ≤
                # ``MAX_ITEM_CHARS``; that precondition is enforced at import
                # time by ``_validate_default_limitations``.
                setattr(
                    model_to_save,
                    list_field,
                    [v for v in kept if isinstance(v, str)],
                )
                continue
            setattr(
                model_to_save,
                list_field,
                [
                    item
                    if not isinstance(item, str)
                    else self._truncate_item(item, item_cap)
                    for item in kept
                ],
            )
        atomic_write(self._model_path, json.dumps(asdict(model_to_save), indent=2))
        return model_to_save

    def read_raw_self_model(self) -> dict[str, Any]:
        """Return the raw ``self_model.json`` dict verbatim — uncapped.

        The only accessor that yields the *pre-cap* bytes. Unlike
        :meth:`load_self_model` it applies no field filtering and no cap
        truncation, so an operator can export and hand-curate the full
        text without the load path silently shrinking oversized entries
        first. It also does **not** auto-create a default on a missing
        file — it raises :class:`FileNotFoundError` so an export against
        an uninitialised memory dir fails loudly rather than dumping a
        synthetic default.

        Raises :class:`ValueError` when the file holds valid JSON that is
        not an object (array/string/number/null) — a corrupted or
        hand-mangled file surfaced rather than silently mistyped.
        """
        data = json.loads(self._model_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("self_model.json is not a JSON object")
        return cast("dict[str, Any]", data)

    @classmethod
    def preview_cap_changes(cls, data: dict[str, Any]) -> list[str]:
        """Return one human-readable line per entry/field the caps would alter.

        Pure — no I/O. Given a *raw* self-model dict (from
        :meth:`read_raw_self_model` or an operator-edited file), reports
        what :meth:`save_self_model` would truncate or drop:

        - a list entry longer than :data:`MAX_ITEM_CHARS` —
          including a *scalar string* supplied for such a field, which the
          import/load path coerces into a one-element list and then
          truncates identically;
        - a list field longer than :data:`MAX_LIST_ITEMS`.

        Thresholds are read from the class members so this preview can
        never drift from the enforcement path. Both the per-item
        truncation lines and the drop count describe exactly what
        :meth:`import_self_model` (coercion) followed by
        :meth:`save_self_model` (caps) persists — never an entry save
        drops (a truncation line for one would contradict the drop line for
        the same entry), and never a raw-length overcount that coercion first
        shrinks below the cap (non-string list entries are removed before the
        cap runs). To
        stay faithful the per-item check runs only over the *kept* slice
        save would keep, using the same per-field keep rule: generic /
        other fields tail-keep ``val[-MAX_LIST_ITEMS:]``, and
        ``open_questions`` uses the bucket survivors from the single owner
        :meth:`_select_open_questions_survivors` (whose sub-caps can drop
        entries even at ``<= MAX_LIST_ITEMS`` total). Two fields are
        handled specially: ``seeded_limitations`` is skipped entirely (the
        write exempts that system-managed seed catalog from both the
        per-item and the ``MAX_LIST_ITEMS`` cap, so previewing either
        would report a phantom change). An empty return means the file
        round-trips cleanly.
        """
        changes: list[str] = []
        for list_field in sorted(cls._LIST_FIELDS):
            val = data.get(list_field)
            if not isinstance(val, list):
                # ``import_self_model``/``load_self_model`` coerce a scalar
                # string in a list field into a one-element list
                # (``[val] if val.strip()``); ``save_self_model`` then
                # truncates that element to ``MAX_ITEM_CHARS`` for any
                # per-item-capped field. Mirror that here so the preview never
                # understates the coercion+cap write path — the exempt /
                # never-truncated ``seeded_limitations`` (non-string filtering
                # only) is excluded.
                if (
                    isinstance(val, str)
                    and val.strip()
                    and list_field != "seeded_limitations"
                    and len(val) > cls.MAX_ITEM_CHARS
                ):
                    changes.append(
                        f"{list_field}: {len(val)} chars > "
                        f"{cls.MAX_ITEM_CHARS} — will be truncated",
                    )
                continue
            if list_field == "seeded_limitations":
                # save_self_model applies neither the per-item nor the
                # MAX_LIST_ITEMS cap to this system-managed seed catalog
                # (only non-string filtering), so any preview of it would be
                # a phantom change the write never makes.
                continue
            # Mirror import coercion + save_self_model's per-field keep rule so
            # both the per-item truncation lines and the drop count describe
            # exactly what the write persists: never an entry save drops
            # and never a raw-length overcount
            # that coercion first shrinks below the cap.
            # Which entries survive is never re-derived here: every branch
            # below asks the single owner ``_select_field_survivors``, so the
            # preview cannot drift from what ``save_self_model`` persists.
            # Only the *coercion* each field's write door applies first
            # (non-string filtering) is local; open_questions buckets apply.
            strings = [x for x in val if isinstance(x, str)]
            coerced_count = len(strings)
            survivors = cls._select_field_survivors(list_field, strings)[0]
            kept_count = len(survivors)
            # Only survivors: a dropped entry is reported as dropped.
            for item in survivors:
                if len(item) > cls.MAX_ITEM_CHARS:
                    # Name by content prefix: survivor index != file position.
                    changes.append(
                        f'{list_field} entry "{item[:40]}…": '
                        f"{len(item)} chars > {cls.MAX_ITEM_CHARS} — "
                        f"will be truncated",
                    )
            dropped = coerced_count - kept_count
            if dropped > 0:
                if list_field == "open_questions":
                    changes.append(
                        f"open_questions: {coerced_count} entries exceed the "
                        f"audit/limitation sub-caps or the "
                        f"{cls.MAX_LIST_ITEMS}-item cap — {dropped} will be "
                        f"dropped",
                    )
                else:
                    changes.append(
                        f"{list_field}: {coerced_count} items > "
                        f"{cls.MAX_LIST_ITEMS} — {dropped} will be dropped",
                    )
        return changes

    def import_self_model(self, data: dict[str, Any]) -> SelfModel:
        """Filter *data* to known ``SelfModel`` fields, coerce, and persist.

        Mirrors :meth:`load_self_model`'s field coercion — null/absent
        list fields → ``[]`` — but does **not** truncate: the
        write is delegated to :meth:`save_self_model`, the single owner of
        cap application, so caps are never
        reimplemented here. Returns the persisted (capped) model by
        reading it back — ``save_self_model`` caps a deep copy, leaving the
        constructed model uncapped, so the read-back is the saved state.
        """
        known = {f.name for f in fields(SelfModel)}
        filtered: dict[str, Any] = {k: v for k, v in data.items() if k in known}
        for list_field in self._LIST_FIELDS:
            val = filtered.get(list_field)
            if isinstance(val, list):
                filtered[list_field] = [x for x in val if isinstance(x, str)]
            elif isinstance(val, str):
                filtered[list_field] = [val] if val.strip() else []
            else:
                filtered[list_field] = []
        self.save_self_model(SelfModel(**filtered))
        return self.load_self_model()


    def get_identity_prompt(self) -> str:
        """Return the static :data:`~maestro.prompts.defaults.IDENTITY_SLAB`.

        Operator text that reads no self-model state, so it is byte-stable
        across calls and cannot churn the prompt cache (proposal 170). Pinned
        under ``MAX_IDENTITY_PROMPT_CHARS`` by ``tests/test_static_identity_slab.py``.
        """
        return IDENTITY_SLAB


def _validate_default_limitations(
    catalog: tuple[tuple[str, str], ...] = DEFAULT_LIMITATIONS,
) -> None:
    """Enforce the round-trip identity precondition on catalog keys.

    ``load_self_model`` truncates every string in
    ``SelfModel.seeded_limitations`` to ``Consciousness.MAX_ITEM_CHARS``,
    but ``save_self_model`` special-cases that field to skip truncation
    so the system-managed catalog survives the
    :data:`MAX_LIST_ITEMS` cap path (dropping a seed key would
    re-fire ``seed_default_limitations`` on the next startup). When a
    catalog key exceeds the per-item cap, a save→load round-trip
    silently shrinks it, the seeder no longer recognises it as already
    applied, and the mutate→drop→re-seed loop the save-side
    special-case was written to prevent fires anyway. Enforce the
    precondition at import time so a future maintainer adding an
    oversized catalog key trips a loud failure instead.
    """
    cap = Consciousness.MAX_ITEM_CHARS
    for key, _ in catalog:
        if len(key) > cap:
            raise ValueError(
                f"DEFAULT_LIMITATIONS key {key!r} exceeds "
                f"Consciousness.MAX_ITEM_CHARS ({cap}); load_self_model "
                "truncates longer keys and re-seeding will loop.",
            )


def _validate_provenance_prefixes_survive_truncation(
    cap: int = Consciousness.MAX_ITEM_CHARS,
    prefixes: tuple[str, ...] = (
        Consciousness._AUDIT_PREFIX,
        Consciousness._LIMITATION_PREFIX,
    ),
) -> None:
    """Enforce that the per-item char cap never truncates a provenance prefix.

    ``_enforce_open_questions_caps`` sorts ``open_questions`` into audit /
    limitation / other buckets by matching a *prefix* on the untruncated
    value, then applies :meth:`Consciousness._truncate_item` last. On the
    load path that truncation runs on entries a prior save already
    truncated, so if :data:`Consciousness.MAX_ITEM_CHARS` were shrunk below
    a prefix length — or ``_truncate_item`` stopped preserving leading
    characters — a stored ``[audit] …`` / ``[limitation] …`` entry would be
    silently reclassified into the ``other`` bucket, escaping its sub-cap.
    Exercise ``_truncate_item`` directly (not an arithmetic
    ``cap - 1 >= len(prefix)`` check) so both failure arms trip loudly at
    import time. Mirrors :func:`_validate_default_limitations`.
    """
    for prefix in prefixes:
        synthetic = prefix + "x" * (cap + 1)
        truncated = Consciousness._truncate_item(synthetic, cap)
        if not truncated.startswith(prefix):
            raise ValueError(
                "Consciousness._truncate_item shortens a provenance-prefixed "
                f"entry below its prefix {prefix!r} at "
                f"Consciousness.MAX_ITEM_CHARS ({cap}); "
                "_enforce_open_questions_caps would mis-bucket a truncated "
                "audit/limitation entry on the load path.",
            )


_validate_default_limitations()
_validate_provenance_prefixes_survive_truncation()
