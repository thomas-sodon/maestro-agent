"""Shared narration-cue vocabulary — one definition site per prose cue.

Maestro's grounding pipeline reads its own task narration — resolution keywords
in a ``result_summary`` and cited commit SHAs — and
converts what it senses into record-time downgrades, directives, and handoffs.
The prose-matching primitives that drive this sensing are collected here so each
cue has exactly one definition site: a keyword change moves every sensor together
instead of forcing a parallel edit in :mod:`maestro.outcome_grounding` and
:mod:`maestro.audit_checks`, which previously each carried their own copy.

This is a leaf module: it imports only :mod:`re` and nothing from the ``maestro``
package, so any consumer can import it without risking an import cycle.

The committed-SHA regex :data:`SELF_COMMITTED_SHA_RE` lives here: it requires a
commit cue before the SHA and accepts a literal ``as`` connector and an optional
backtick (the ``committed as `<sha>``` evidence shape); ``tests/test_narration_cues.py``
pins the cue shapes it captures and the hex-word prose it must not.
"""

from __future__ import annotations

import re

#: Word-boundary resolution keywords whose presence in a ``success`` summary is a
#: landing claim. Matched case-insensitively via :data:`RESOLUTION_RE` against the
#: recorded ``result_summary``. Single source for the record-time prose scrub
#: (:func:`maestro.outcome_grounding.bind_ci_failing_verdict_to_red_read`) so it
#: keys on identical prose. The word boundary is what keeps ``fixed`` firing while
#: ``prefixed`` / ``unfixed`` do not, and ``done`` firing while ``abandoned`` /
#: ``condone`` do not — an honest "not yet fixed" is never mis-read (the negation
#: lives in adjacent words, not inside the keyword token).
RESOLUTION_KEYWORDS = ("resolved", "landed", "merged", "fixed", "done")

#: Whole-word, case-insensitive alternation over :data:`RESOLUTION_KEYWORDS`.
RESOLUTION_RE = re.compile(
    r"\b(?:" + "|".join(RESOLUTION_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

# ── Protected admission phrases ──────────────────────────────────────────
# Several downstream sensors admit a task record on a case-insensitive prose
# *substring* that itself contains a :data:`RESOLUTION_KEYWORDS` word — e.g.
# the repetition gate's no-op match ("already resolved"). Those sensors read the *scrubbed*
# summary that :func:`maestro.outcome_grounding._scrub_resolution_keywords`
# persisted, and the scrub rewrites every bare resolution keyword to a neutral
# token — so a phrase like "already resolved" becomes "already seen" and the
# sensor goes blind (#2970). The phrases live here, at the one leaf definition
# site both the scrub and its consumers can import without a cycle, so the scrub
# placeholder-protects exactly what the sensors admit on. Each group below is the
# keyword-bearing subset of one consumer vocabulary; the consumer composes its
# tuple from the group (keeping its keyword-free entries and Marker members
# local), and :data:`PROTECTED_ADMISSION_PHRASES` is the deduplicated union the
# scrub and the ``tests/test_narration_cues.py`` structural guard key on. One
# group — :data:`CAUSED_LANDING_PHRASES` — is deliberately left OUT of that union:
# for its sole consumer, keeping the phrase readable through the scrub would be an
# over-claim, not a rescue (see its note below). The structural guard exempts that
# group so the invariant "every keyword-bearing sensor phrase is registered" holds
# for exactly the phrases whose survival keeps a sensor honest.

#: The "already resolved" no-op admission, shared by the no-op and settled
#: sensors — defined once so both compose from the same literal.
_ALREADY_RESOLVED = "already resolved"

#: The "already merged" landing admission, shared by the settled-verdict and
#: confirmed-landing sensors — defined once so both compose from the same literal.
_ALREADY_MERGED = "already merged"

#: The keyword-bearing on-branch handoff phrases: an own commit narrated as
#: resolved on its branch, not yet confirmed on ``origin/main``. Kept readable
#: through the scrub (via :data:`PROTECTED_ADMISSION_PHRASES`) so the handoff
#: narration stays legible; its rule-14 consumer was retired in proposal 169
#: step 7.
ON_BRANCH_RESOLVED_PHRASES: tuple[str, ...] = (
    "resolved on branch",
    "resolved on this branch",
)

#: Keyword-bearing subset of the no-op vocabularies
#: (:data:`maestro.audit_checks._NOOP_TASK_PATTERNS`,
#: :data:`maestro.remediation_tracker.NOOP_INDICATORS`).
NOOP_ADMISSION_PHRASES: tuple[str, ...] = (_ALREADY_RESOLVED,)

#: Keyword-bearing subset of
#: :data:`maestro.audit_checks._SETTLED_VERDICT_PATTERNS`.
SETTLED_VERDICT_LANDING_PHRASES: tuple[str, ...] = (
    _ALREADY_MERGED,
    "merged into main",
    "merged to main",
    "pr merged",
    _ALREADY_RESOLVED,
)

#: Keyword-bearing subset of
#: :data:`maestro.remediation_tracker._CONFIRMED_LANDING_MARKERS` (another party
#: already landed the cure).
CONFIRMED_LANDING_PHRASES: tuple[str, ...] = (
    _ALREADY_MERGED,
    "already landed",
    "was already merged",
    "merged before i",
    "merged by thomas",
    "merged by someone",
    "confirmed merged",
    "verified merged",
    "git shows merged",
    "git-merge-truth shows merged",
)

#: Keyword-bearing subset of
#: :data:`maestro.remediation_tracker._CAUSED_LANDING_MARKERS` (this lap moved
#: the cure). **Deliberately excluded from** :data:`PROTECTED_ADMISSION_PHRASES`
#: (#2970 review): its sole consumer,
#: :func:`~maestro.remediation_tracker.classify_landing_attribution`, is only ever
#: read on *scrubbed* text in the one place the scrub runs — the red-read-bind
#: costume slice, where the lap committed-and-pushed nothing
#: (:func:`~maestro.outcome_grounding.bind_ci_failing_verdict_to_red_read` fires
#: with ``addressed_red`` ``False``). Were these phrases protected, that costume
#: would read ``CAUSED`` the moment §5d's landing authority
#: (:func:`~maestro.outcome_authority.decide_outcome`) flips it ``partial`` →
#: ``success`` on a raced merge — inflating the very confirmed-isn't-caused
#: over-claim :func:`~maestro.remediation_tracker.measure_confirmed_landing_rate`
#: exists to expose. Left scrubbed, the costume reads ``NA`` — the honest,
#: pre-#2970 reading. A *legitimate* CAUSED record is never scrubbed (the bind
#: does not fire when the lap addressed the red), so its phrase survives on the
#: un-scrubbed path untouched. Kept here (not inlined) so
#: ``_CAUSED_LANDING_MARKERS`` still composes from one definition site and the
#: guard's exemption names the group.
CAUSED_LANDING_PHRASES: tuple[str, ...] = (
    "merged origin/main",
    "merged main into",
    "merged origin/main into",
    "resolved the conflict",
    "resolved conflicts",
    "resolved merge conflict",
    "resolved the merge conflict",
    "fixed the failing gate",
    "fixed the red gate",
)

#: Deduplicated union of every keyword-bearing admission phrase a downstream
#: sensor matches on **whose survival keeps that sensor honest**.
#: :func:`maestro.outcome_grounding._scrub_resolution_keywords` placeholder-protects
#: each entry present in the text (case-insensitively) so the scrub can neutralise a
#: free-floating resolution keyword without stripping the multi-word phrase the
#: sensors read. ``dict.fromkeys`` dedups (``already merged`` / ``already resolved``
#: each appear in two groups) while preserving first-seen order.
#: :data:`CAUSED_LANDING_PHRASES` is intentionally NOT unioned in — protecting it
#: would let a red-read-bind costume read ``CAUSED`` (see that group's note), so
#: leaving it scrubbed is the correct, conservative reading rather than a blinded
#: sensor.
PROTECTED_ADMISSION_PHRASES: tuple[str, ...] = tuple(
    dict.fromkeys(
        (
            *ON_BRANCH_RESOLVED_PHRASES,
            *NOOP_ADMISSION_PHRASES,
            *SETTLED_VERDICT_LANDING_PHRASES,
            *CONFIRMED_LANDING_PHRASES,
        ),
    ),
)

#: Captures an *own* committed git SHA only when it sits in an explicit commit
#: context (FM4, #2848). The capture group is a 7-40 hex run with at least one
#: hex *letter* (the lookahead ``(?=[0-9a-f]*[a-f])``) so a pure-decimal run (a
#: 7+ digit issue number or timestamp) is never read as a SHA, and the trailing
#: ``\b`` stops it slicing a longer alphanumeric token. The SHA must be preceded
#: by a commit cue (``commit``/``committed``/``commits``/``sha`` then whitespace,
#: or ``@`` with optional whitespace): without that anchor a whole-summary scan
#: mis-binds any stray hex-only word in free-form prose (``defaced``,
#: ``feedface``, ``deadbeef``) as a committed SHA, and a phantom SHA can never
#: become an ancestor of ``origin/main``, so it would re-fire every cycle — a
#: self-perpetuating false alarm. Between cue and SHA it admits an optional
#: literal ``as`` connector (the canonical ``committed as `5971202d` `` evidence),
#: one bounded on-branch interjection (``on (this|the) branch``, so "committed on
#: this branch ac48a769" captures), and an optional backtick. All three are
#: fixed-vocabulary, so they widen the cue without re-admitting arbitrary hex
#: words. The SHA is the only capture group, so ``findall`` returns the SHAs.
SELF_COMMITTED_SHA_RE = re.compile(
    r"(?:(?:\bcommit(?:ted|s)?\b|\bsha\b)"
    r"\s+(?:as\s+)?(?:on\s+(?:this\s+|the\s+)?branch\s+)?|@\s*)"
    r"`?((?=[0-9a-f]*[a-f])[0-9a-f]{7,40})\b"
)
