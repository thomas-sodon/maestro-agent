"""Fence: the checked-in tree names none of the operator's private identifiers.

The repository is exported as a public snapshot, and earlier exports had to
hand-scrub the same few identifiers more than once: the operator's personal
email address, the private hosting domain, a business domain, the former
organization namespace, and the real Telegram chat ID. Each scrub held only
until the next fixture or doc copied the literal back in.

The fence cannot spell what it bans without re-leaking it, so it carries
SHA-256 digests of the lowercased identifiers and hashes every candidate token
the tree offers (email addresses, ``.com``/``.xyz`` host names, four-part
hyphenated names). A chat ID is a short digit string whose digest a laptop can
invert, so it is fenced by shape instead: every chat-id literal must be a
known placeholder.

Infrastructure files the live host loads straight from the checkout (the
nginx site config) must keep the real host name; they are listed in
``_LIVE_INFRA_ALLOWLIST`` and the public export drops them.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent

#: SHA-256 hex digests of the lowercased banned identifiers. The plaintext is
#: deliberately absent from the tree; recompute a digest with
#: ``hashlib.sha256(value.lower().encode()).hexdigest()`` to add one.
_BANNED_DIGESTS = frozenset(
    {
        # The operator's personal email address.
        "9b8d6fd7e1e4fc00746f18e25ac71741e70115928c23cd684709adc8d26d4160",
        # The private hosting domain (and every address under it).
        "75f71f43afadcaf32987f45886457fdcea129a56a6bc2ffa7a5cb9aa133923d2",
        # A business domain that appears only in commit metadata.
        "aaa088c65002200c82f9fffa6a4ebe3a10ac684a330b94c96a2d1fb54dfbe6bb",
        # The former organization namespace.
        "ddc6f5df83c0807373f5676070a57c571c993127939ab868700a4802f2a09a7c",
    }
)

#: Chat-id literals a fixture or example may use. A real Telegram user ID is
#: nine or ten digits, so a long chat-id literal outside this set is a leak.
_PLACEHOLDER_CHAT_IDS = frozenset({"123456789"})

#: Files the live host reads from the checkout itself, where the real host name
#: is load-bearing. The public export drops each of them.
_LIVE_INFRA_ALLOWLIST: frozenset[str] = frozenset()

# Every pattern opens on a literal (``@``, ``.com``/``.xyz``, ``-``,
# ``chat_id``) so the regex engine can skip ahead to it instead of trying a
# match at every offset: the tree is ~25 MB and the unit budget is 5s. Each
# hit is then widened to the whole token with ``_widen``.
_AT_RE = re.compile(r"@((?:[a-z0-9-]+\.)+[a-z]{2,})")
_TLD_RE = re.compile(r"\.(?:com|xyz)(?![a-z0-9-])")
_HYPHEN_RE = re.compile(r"-[a-z0-9]+-[a-z0-9]+-[a-z0-9]+")
_CHAT_ID_RE = re.compile(r"chat_id[\"']?\s*[,=:]\s*[\"']?(-?\d{6,})")

_LOCAL_PART_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789._%+-")
_HOST_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789.-")
_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789-")


def _widen(text: str, start: int, end: int, chars: frozenset[str]) -> tuple[int, int]:
    """Extend ``text[start:end]`` left and right while characters are in ``chars``."""
    while start > 0 and text[start - 1] in chars:
        start -= 1
    while end < len(text) and text[end] in chars:
        end += 1
    return start, end


#: Text extensions the identifiers can hide in.
_TEXT_SUFFIXES = frozenset(
    {
        ".py", ".md", ".toml", ".yml", ".yaml", ".sh", ".json", ".js", ".html",
        ".css", ".conf", ".service", ".timer", ".txt", ".cfg", ".ini", ".example",
    }
)

#: Extension-less text files that still carry deploy-time references.
_TEXT_FILENAMES = frozenset({"Dockerfile", "LICENSE"})

#: Directories pruned from the walk: VCS and tool caches, gitignored runtime
#: state (``data``, ``artifacts``, ``logs``), nested worktrees, and dependency
#: or build trees. The walk reads the working tree because enumerating the
#: index would need a subprocess, which unit tests may not run.
_SKIP_DIRS = frozenset(
    {
        ".git", "__pycache__", "artifacts", "data", "logs", "worktrees",
        ".mypy_cache", ".pytest_cache", ".ruff_cache", ".venv", "venv", "env",
        "node_modules", "dist", "build", ".eggs", "htmlcov",
    }
)

#: Gitignored files that sit beside tracked ones: the coverage report and the
#: operator's local Claude Code settings.
_SKIP_FILENAMES = frozenset({"coverage.json", "settings.local.json"})


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _domain_suffixes(host: str) -> list[str]:
    """Return ``host`` and every parent domain with at least two labels."""
    labels = host.split(".")
    return [".".join(labels[i:]) for i in range(len(labels) - 1)]


def _candidate_tokens(text: str) -> set[str]:
    """Return every token of ``text`` that could be a banned identifier.

    Backslashes are dropped first so a regex-escaped literal (``foo\\.com``)
    is read as the identifier it matches.
    """
    lowered = text.lower().replace("\\", "")
    tokens: set[str] = set()
    for match in _AT_RE.finditer(lowered):
        start, _ = _widen(lowered, match.start(), match.start(), _LOCAL_PART_CHARS)
        tokens.add(lowered[start:match.end()])
        tokens.update(_domain_suffixes(match.group(1)))
    for match in _TLD_RE.finditer(lowered):
        start, end = _widen(lowered, match.start(), match.end(), _HOST_CHARS)
        tokens.update(_domain_suffixes(lowered[start:end].strip(".-")))
    for match in _HYPHEN_RE.finditer(lowered):
        start, end = _widen(lowered, match.start(), match.end(), _NAME_CHARS)
        tokens.add(lowered[start:end].strip("-"))
    return tokens


def _banned_hits(text: str, digests: frozenset[str] = _BANNED_DIGESTS) -> int:
    """Return how many distinct identifiers hashed in ``digests`` ``text`` names."""
    return sum(1 for token in _candidate_tokens(text) if _digest(token) in digests)


def _real_chat_ids(text: str) -> list[str]:
    """Return every chat-id literal in ``text`` that is not a placeholder."""
    return [v for v in _CHAT_ID_RE.findall(text.lower()) if v not in _PLACEHOLDER_CHAT_IDS]


def _scanned_files() -> list[Path]:
    """Return every scannable text file under the repo root."""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(_REPO_ROOT):
        dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS and not d.endswith(".egg-info")]
        for filename in filenames:
            if filename in _SKIP_FILENAMES:
                continue
            path = Path(dirpath) / filename
            if path.suffix in _TEXT_SUFFIXES or filename in _TEXT_FILENAMES:
                found.append(path)
    return sorted(found)


def test_tree_names_no_banned_identifier() -> None:
    """No checked-in text file may name a banned identifier or a real chat ID."""
    scanned = {path.relative_to(_REPO_ROOT).as_posix(): path for path in _scanned_files()}
    # Vacuous-pass guard: a broken walk would read nothing and pass.
    assert "maestro/secret_scan.py" in scanned
    assert "tests/test_config.py" in scanned
    assert "docs/vps-setup.md" in scanned

    offenders: list[str] = []
    for rel, path in scanned.items():
        text = path.read_text(encoding="utf-8", errors="replace")
        if rel not in _LIVE_INFRA_ALLOWLIST and _banned_hits(text):
            offenders.append(f"{rel} (private identifier)")
        if _real_chat_ids(text):
            offenders.append(f"{rel} (non-placeholder chat ID)")
    assert offenders == [], (
        "These files name an operator identifier the public export must not "
        "carry: " + ", ".join(offenders) + ". Use example.com / example.invalid "
        "fixtures and the 123456789 chat-id placeholder."
    )


def test_live_infra_allowlist_names_existing_files() -> None:
    """A stale allowlist entry would hide nothing but silently widen the fence."""
    for rel in _LIVE_INFRA_ALLOWLIST:
        assert (_REPO_ROOT / rel).is_file(), rel


#: Made-up identifiers, one per candidate shape, hashed the way the banned set
#: is. The controls never use the real values: spelling them here, even split
#: into pieces, would ship them in every snapshot.
_SEEDED_DIGESTS = frozenset(
    _digest(value)
    for value in ("leakyhost.xyz", "leaky-org-name-here", "someone.private@gmail.com", "leakycorp.com")
)


def test_banned_digests_are_well_formed() -> None:
    """Every entry is a lowercase SHA-256 hex digest, so none can match by accident."""
    assert len(_BANNED_DIGESTS) == 4
    assert all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in _BANNED_DIGESTS)


def test_detector_fires_on_seeded_identifiers() -> None:
    """Negative control: each candidate shape reaches the digest check."""
    assert _banned_hits("server_name maestro.leakyhost.xyz;", _SEEDED_DIGESTS) == 1
    assert _banned_hits("Bot: agent@leakyhost.xyz", _SEEDED_DIGESTS) == 1
    assert _banned_hits("owner = Leaky-Org-Name-Here", _SEEDED_DIGESTS) == 1
    assert _banned_hits("Owner: someone.private@gmail.com", _SEEDED_DIGESTS) == 1
    assert _banned_hits("see https://leakycorp.com/", _SEEDED_DIGESTS) == 1
    assert _banned_hits('re.compile(r"[a-z]+@leakyhost\\.xyz")', _SEEDED_DIGESTS) == 1


def test_detector_ignores_placeholders() -> None:
    """Positive control: the example fixtures the scrub uses pass."""
    text = (
        "Owner: operator@example.com\nhost maestro.example.com\n"
        "agent+loop@mail.example.org\nthe four-part-hyphen-name\n"
    )
    assert _banned_hits(text) == 0


def test_chat_id_shape_fence() -> None:
    """A long chat-id literal must be the placeholder; short fixtures pass."""
    real = "1000000001"
    assert _real_chat_ids(f'monkeypatch.setenv("TELEGRAM_CHAT_ID", "{real}")') == [real]
    assert _real_chat_ids(f'chat_id = "{real}"') == [real]
    assert _real_chat_ids('monkeypatch.setenv("TELEGRAM_CHAT_ID", "123456789")') == []
    assert _real_chat_ids('chat_id = "12345"') == []


def test_domain_suffixes_cover_subdomains() -> None:
    assert _domain_suffixes("a.b.example.com") == ["a.b.example.com", "b.example.com", "example.com"]
