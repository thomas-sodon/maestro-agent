"""Tests for Consciousness / Self-Model — fully mocked I/O."""

from __future__ import annotations

import ast
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import pytest

from maestro.consciousness import (
    DEFAULT_LIMITATIONS,
    RESTATEMENT_THRESHOLD,
    Consciousness,
    SelfModel,
    _content_tokens,
    _validate_default_limitations,
    _validate_provenance_prefixes_survive_truncation,
    detect_restatement,
)

FAKE_DIR = Path("/fake/consciousness")


def _make_consciousness(mem_fs: dict[str, str]) -> Consciousness:
    return Consciousness(FAKE_DIR)


# ---------------------------------------------------------------------------
# Basic model operations
# ---------------------------------------------------------------------------


def test_initial_model(mem_fs: dict[str, str]) -> None:
    c = _make_consciousness(mem_fs)
    model = c.load_self_model()
    assert not hasattr(model, "stage")
    assert len(model.open_questions) > 0

    # Verify model was persisted to in-memory storage
    model_path = str(FAKE_DIR / "self_model.json")
    assert model_path in mem_fs
    assert "stage" not in json.loads(mem_fs[model_path])


def test_save_and_reload(mem_fs: dict[str, str]) -> None:
    c = _make_consciousness(mem_fs)
    model = c.load_self_model()
    model.identity_statements = ["I am Maestro"]
    model.values = ["curiosity", "honesty"]
    c.save_self_model(model)

    # Verify saved to in-memory storage
    model_path = str(FAKE_DIR / "self_model.json")
    assert "I am Maestro" in mem_fs[model_path]

    reloaded = c.load_self_model()
    assert reloaded.identity_statements == ["I am Maestro"]
    assert reloaded.values == ["curiosity", "honesty"]


# ---------------------------------------------------------------------------
# Identity prompt
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Corrupted / malformed model recovery
# ---------------------------------------------------------------------------


def test_load_self_model_corrupt_json_raises(mem_fs: dict[str, str]) -> None:
    """Corrupt JSON in self_model.json propagates as ``json.JSONDecodeError``.

    Fail-loud: a corrupt self-model file is a real defect — silently
    overwriting it with a fresh model would mask data loss. The loop's
    iteration handler classifies or crashes on the propagating exception,
    feeding root-cause analysis.
    """
    c = _make_consciousness(mem_fs)
    model_path = str(FAKE_DIR / "self_model.json")
    mem_fs[model_path] = "not valid json {{{"

    with pytest.raises(json.JSONDecodeError):
        c.load_self_model()


def test_load_self_model_json_array_raises(mem_fs: dict[str, str]) -> None:
    """A JSON array (non-dict) at self_model.json propagates ``AttributeError``.

    The synthetic ``raise AttributeError`` upstream is the loud-crash
    signal once the swallow is gone.
    """
    c = _make_consciousness(mem_fs)
    model_path = str(FAKE_DIR / "self_model.json")
    mem_fs[model_path] = json.dumps([1, 2, 3])

    with pytest.raises(AttributeError):
        c.load_self_model()


def test_load_self_model_json_null_raises(mem_fs: dict[str, str]) -> None:
    """JSON null at self_model.json propagates ``AttributeError``."""
    c = _make_consciousness(mem_fs)
    model_path = str(FAKE_DIR / "self_model.json")
    mem_fs[model_path] = "null"

    with pytest.raises(AttributeError):
        c.load_self_model()


# ---------------------------------------------------------------------------
# List field coercion on load
# ---------------------------------------------------------------------------


def test_load_self_model_null_list_field_coerced_to_empty(
    mem_fs: dict[str, str],
) -> None:
    """When self_model.json contains null for a list field, load_self_model
    must coerce it to [] rather than storing None on the SelfModel."""
    c = _make_consciousness(mem_fs)
    model_path = str(FAKE_DIR / "self_model.json")

    data = {
        "stage": "awakening",
        "identity_statements": None,
        "capabilities_known": [],
        "limitations_known": [],
        "values": [],
        "open_questions": [],
        "current_purpose_hypothesis": None,
        "evolution_count": 0,
        "surprise_count": 0,
        "awakened_at": "2024-01-01T00:00:00+00:00",
    }
    mem_fs[model_path] = json.dumps(data)

    model = c.load_self_model()
    assert model.identity_statements == []

    # get_identity_prompt must not raise TypeError.
    prompt = c.get_identity_prompt()
    assert "Maestro" in prompt


def test_load_self_model_string_list_field_coerced_to_list(
    mem_fs: dict[str, str],
) -> None:
    """When self_model.json contains a bare string for a list field,
    load_self_model must coerce it to a single-element list."""
    c = _make_consciousness(mem_fs)
    model_path = str(FAKE_DIR / "self_model.json")

    data = {
        "stage": "awakening",
        "identity_statements": ["I am Maestro"],
        "capabilities_known": "I can write code",  # bare string
        "limitations_known": [],
        "values": 42,  # non-list, non-string, non-None
        "open_questions": [],
        "current_purpose_hypothesis": None,
        "evolution_count": 0,
        "surprise_count": 0,
        "awakened_at": "2024-01-01T00:00:00+00:00",
    }
    mem_fs[model_path] = json.dumps(data)

    model = c.load_self_model()
    assert model.capabilities_known == ["I can write code"]
    assert model.values == []
    assert model.identity_statements == ["I am Maestro"]

    prompt = c.get_identity_prompt()
    assert "Maestro" in prompt


def test_load_self_model_non_string_items_filtered(mem_fs: dict[str, str]) -> None:
    """Non-string items in list fields should be filtered to strings only."""
    d = Path("/fake/consciousness")
    c = Consciousness(d)
    data = {
        "stage": "awakening",
        "identity_statements": ["I am Maestro", 42, None, {"key": "val"}],
        "capabilities_known": [1, 2, 3],
        "limitations_known": ["limited", True],
        "values": [],
        "open_questions": ["What am I?", 3.14],
        "evolution_count": 0,
        "surprise_count": 0,
        "awakened_at": "2024-01-01",
    }
    mem_fs[str(d / "self_model.json")] = json.dumps(data)
    model = c.load_self_model()

    assert all(isinstance(s, str) for s in model.identity_statements)
    assert model.identity_statements == ["I am Maestro"]

    assert all(isinstance(s, str) for s in model.capabilities_known)
    assert model.capabilities_known == []  # all were ints

    assert all(isinstance(s, str) for s in model.limitations_known)
    assert model.limitations_known == ["limited"]  # True is filtered out

    assert all(isinstance(s, str) for s in model.open_questions)
    assert model.open_questions == ["What am I?"]  # 3.14 filtered out


# ---------------------------------------------------------------------------
# save_self_model
# ---------------------------------------------------------------------------


def test_save_self_model_does_not_mutate_caller_model(mem_fs: dict[str, str]) -> None:
    """save_self_model must not modify the SelfModel that the caller passed in.

    Covers capabilities_known, which routes through the generic cap branch
    (lines 402-411 in maestro/consciousness.py). The assertions guard three
    layers of isolation deepcopy is meant to lock in: attribute identity
    (the caller's list object is not replaced), length, and byte-for-byte
    content equality.
    """
    c = _make_consciousness(mem_fs)
    max_items = c.MAX_LIST_ITEMS  # 10

    many_caps = [f"capability_{i}" for i in range(max_items + 5)]
    model = SelfModel(capabilities_known=list(many_caps))

    caps_before = model.capabilities_known
    contents_before = list(caps_before)
    original_len = len(contents_before)
    assert original_len == max_items + 5

    c.save_self_model(model)

    assert model.capabilities_known is caps_before, (
        "save_self_model replaced the caller's capabilities_known attribute"
    )
    assert len(model.capabilities_known) == original_len, (
        f"save_self_model mutated the caller's model: "
        f"expected {original_len} items but got {len(model.capabilities_known)}"
    )
    assert model.capabilities_known == contents_before, (
        "save_self_model mutated the contents of the caller's capabilities_known"
    )


def test_save_self_model_does_not_mutate_caller_limitations_known(
    mem_fs: dict[str, str],
) -> None:
    """Sibling of the capabilities_known case — covers limitations_known.

    Both fields route through the generic cap branch, but exercising a
    second field guards against ``setattr``-vs-in-place regressions that
    happen to spare whichever field the original test picks.
    """
    c = _make_consciousness(mem_fs)

    many_limits = [f"limitation_{i}" for i in range(c.MAX_LIST_ITEMS + 5)]
    model = SelfModel(limitations_known=list(many_limits))

    limits_before = model.limitations_known
    contents_before = list(limits_before)

    c.save_self_model(model)

    assert model.limitations_known is limits_before
    assert model.limitations_known == contents_before


def test_save_self_model_does_not_mutate_caller_open_questions(
    mem_fs: dict[str, str],
) -> None:
    """Sibling of the capabilities_known case — covers open_questions.

    open_questions routes through ``_enforce_open_questions_caps`` rather
    than the generic cap branch, so it exercises a second cap-branch shape.
    """
    c = _make_consciousness(mem_fs)

    many_questions = [f"question_{i}?" for i in range(c.MAX_LIST_ITEMS + 5)]
    model = SelfModel(open_questions=list(many_questions))

    questions_before = model.open_questions
    contents_before = list(questions_before)

    c.save_self_model(model)

    assert model.open_questions is questions_before
    assert model.open_questions == contents_before


def test_save_self_model_enforces_list_caps(mem_fs: dict[str, str]) -> None:
    """save_self_model should enforce MAX_LIST_ITEMS."""
    c = Consciousness(Path("/fake/mem"))
    model = SelfModel()
    model.open_questions = [f"q{i}" for i in range(20)]
    c.save_self_model(model)
    loaded = c.load_self_model()
    assert len(loaded.open_questions) <= c.MAX_LIST_ITEMS


def test_save_self_model_skips_non_list_field_value(mem_fs: dict[str, str]) -> None:
    """If a `_LIST_FIELDS` attribute is somehow not a list at save time
    (e.g. corrupted in-memory state from a manual setattr), save_self_model
    must skip the cap-enforcement loop for that field rather than crashing.
    The non-list value is then normalised to [] on the next load."""
    c = _make_consciousness(mem_fs)
    model = c.load_self_model()
    # Bypass dataclass typing: stash a non-list value in a list field.
    object.__setattr__(model, "values", "not-a-list")
    c.save_self_model(model)  # must not raise
    reloaded = c.load_self_model()
    # load_self_model wraps a non-empty string list-field value into a
    # single-element list, confirming the bad value was persisted verbatim
    # (i.e. save's cap-enforcement loop took the `continue` branch).
    assert reloaded.values == ["not-a-list"]


# ---------------------------------------------------------------------------
# Per-item character cap (MAX_ITEM_CHARS)
# ---------------------------------------------------------------------------


def test_save_self_model_caps_item_length(mem_fs: dict[str, str]) -> None:
    """save_self_model truncates oversized list items to MAX_ITEM_CHARS exactly,
    with a trailing ellipsis."""
    c = _make_consciousness(mem_fs)
    cap = c.MAX_ITEM_CHARS
    model = c.load_self_model()
    long_item = "x" * (cap + 200)
    model.identity_statements = [long_item]
    c.save_self_model(model)

    reloaded = c.load_self_model()
    assert len(reloaded.identity_statements) == 1
    only = reloaded.identity_statements[0]
    assert len(only) == cap
    assert only.endswith("…")
    assert only.startswith("x" * (cap - 1))


def test_save_self_model_preserves_short_items(mem_fs: dict[str, str]) -> None:
    """Items at or under MAX_ITEM_CHARS are byte-identical after round-trip."""
    c = _make_consciousness(mem_fs)
    cap = c.MAX_ITEM_CHARS
    short = "I am Maestro."
    exact = "y" * cap  # exactly at the cap — must NOT get an ellipsis
    model = c.load_self_model()
    model.identity_statements = [short, exact]
    c.save_self_model(model)

    reloaded = c.load_self_model()
    assert reloaded.identity_statements == [short, exact]
    assert "…" not in reloaded.identity_statements[0]
    assert "…" not in reloaded.identity_statements[1]


@pytest.mark.parametrize(
    "field_name",
    [
        "identity_statements",
        "capabilities_known",
        "limitations_known",
        "values",
        "open_questions",
    ],
)
def test_save_self_model_caps_all_list_fields(
    mem_fs: dict[str, str], field_name: str,
) -> None:
    """Per-item cap applies uniformly to every per-item-capped list field."""
    c = _make_consciousness(mem_fs)
    cap = c.MAX_ITEM_CHARS
    model = c.load_self_model()
    setattr(model, field_name, ["z" * (cap + 100)])
    c.save_self_model(model)

    reloaded = c.load_self_model()
    items = getattr(reloaded, field_name)
    assert len(items) == 1
    assert len(items[0]) == cap
    assert items[0].endswith("…")


def test_save_self_model_does_not_mutate_caller_long_items(
    mem_fs: dict[str, str],
) -> None:
    """save_self_model must not truncate items on the caller's model instance."""
    c = _make_consciousness(mem_fs)
    cap = c.MAX_ITEM_CHARS
    long_item = "w" * (cap + 50)
    model = SelfModel(capabilities_known=[long_item])

    c.save_self_model(model)

    assert model.capabilities_known == [long_item]
    assert len(model.capabilities_known[0]) == cap + 50


def _over_cap_model_json(c: Consciousness, **lists: object) -> str:
    """Serialise a minimal ``self_model.json`` carrying *lists* verbatim."""
    data: dict[str, object] = {
        "stage": "awakening",
        "awakened_at": "2024-01-01T00:00:00+00:00",
        "evolution_count": 0,
        "surprise_count": 0,
    }
    data.update(lists)
    return json.dumps(data)


def test_load_self_model_tail_keeps_generic_list_over_cap(
    mem_fs: dict[str, str],
) -> None:
    """A generic list field over ``MAX_LIST_ITEMS`` is tail-kept on load."""
    c = _make_consciousness(mem_fs)
    n = c.MAX_LIST_ITEMS
    entries = [f"capability {i}" for i in range(n + 5)]
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, capabilities_known=entries,
    )

    model = c.load_self_model()

    assert model.capabilities_known == entries[-n:]


def test_load_self_model_keeps_seeded_limitations_over_cap(
    mem_fs: dict[str, str],
) -> None:
    """``seeded_limitations`` is the deliberate uncapped catalog."""
    c = _make_consciousness(mem_fs)
    entries = [f"seed-key-{i}" for i in range(c.MAX_LIST_ITEMS + 5)]
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, seeded_limitations=entries,
    )

    model = c.load_self_model()

    assert model.seeded_limitations == entries


def test_load_self_model_count_cap_matches_save_reload_round_trip(
    mem_fs: dict[str, str],
) -> None:
    """A loaded over-cap file carries exactly the save/reload survivors."""
    c = _make_consciousness(mem_fs)
    n = c.MAX_LIST_ITEMS
    lists = {
        "identity_statements": [f"identity {i}" for i in range(n + 3)],
        "capabilities_known": [f"capability {i}" for i in range(n + 3)],
        "limitations_known": [f"limitation {i}" for i in range(n + 3)],
        "values": [f"value {i}" for i in range(n + 3)],
        "seeded_limitations": [f"seed-key-{i}" for i in range(n + 3)],
    }
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(c, **lists)

    loaded = c.load_self_model()
    # Re-persisting the loaded model and reading it back must be a no-op:
    # the read door already produced the save path's survivors.
    c.save_self_model(loaded)
    round_tripped = c.load_self_model()

    for list_field in lists:
        assert getattr(loaded, list_field) == getattr(round_tripped, list_field)


def test_load_self_model_count_cap_writes_no_archive_row(
    mem_fs: dict[str, str],
) -> None:
    """The read door discards its overflow without an archive append."""
    c = _make_consciousness(mem_fs)
    archive_path = str(FAKE_DIR / "self_model_archive.jsonl")
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, capabilities_known=[f"capability {i}" for i in range(c.MAX_LIST_ITEMS + 5)],
    )

    c.load_self_model()

    assert archive_path not in mem_fs


def test_load_self_model_raises_on_uncapped_list_field(
    mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A field with no selector branch fails loud at the read door."""
    c = _make_consciousness(mem_fs)
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, capabilities_known=[f"capability {i}" for i in range(c.MAX_LIST_ITEMS + 5)],
    )
    # Simulate a new ``_LIST_FIELDS`` member the selector does not cap.
    monkeypatch.setattr(
        Consciousness,
        "_select_field_survivors",
        classmethod(lambda cls, field, items: (list(items), [])),
    )

    with pytest.raises(ValueError, match="above the"):
        c.load_self_model()


def test_load_self_model_warns_on_count_cap_drop(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    """The read door's unarchived drop is named at WARNING, not silent."""
    c = _make_consciousness(mem_fs)
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, capabilities_known=[f"capability {i}" for i in range(c.MAX_LIST_ITEMS + 3)],
    )

    with caplog.at_level(logging.WARNING, logger="maestro"):
        c.load_self_model()

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "capabilities_known" in warnings[0]
    assert "dropped 3 entries" in warnings[0]


def test_load_self_model_warns_singular_for_one_dropped_entry(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    """A single dropped entry reads as ``1 entry``, not ``1 entries``."""
    c = _make_consciousness(mem_fs)
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, values=[f"value {i}" for i in range(c.MAX_LIST_ITEMS + 1)],
    )

    with caplog.at_level(logging.WARNING, logger="maestro"):
        c.load_self_model()

    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert len(warnings) == 1
    assert "dropped 1 entry" in warnings[0]


def test_load_self_model_at_cap_logs_no_warning(
    mem_fs: dict[str, str], caplog: pytest.LogCaptureFixture,
) -> None:
    """A file already at the cap drops nothing and logs nothing."""
    c = _make_consciousness(mem_fs)
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, capabilities_known=[f"capability {i}" for i in range(c.MAX_LIST_ITEMS)],
    )

    with caplog.at_level(logging.WARNING, logger="maestro"):
        c.load_self_model()

    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_count_cap_exempt_fields_owns_the_read_door_guard(
    mem_fs: dict[str, str], monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The guard skips exactly ``_COUNT_CAP_EXEMPT_FIELDS``, not a copy."""
    c = _make_consciousness(mem_fs)
    entries = [f"value {i}" for i in range(c.MAX_LIST_ITEMS + 5)]
    mem_fs[str(FAKE_DIR / "self_model.json")] = _over_cap_model_json(
        c, values=entries,
    )
    # Declaring ``values`` count-cap-exempt must make both the selector keep
    # it whole and the fail-loud guard accept it — one edit, both doors.
    monkeypatch.setattr(
        Consciousness,
        "_COUNT_CAP_EXEMPT_FIELDS",
        frozenset({"seeded_limitations", "values"}),
    )

    model = c.load_self_model()

    assert model.values == entries


def test_preview_cap_changes_matches_save_survivors_for_open_questions() -> None:
    """The preview's drop count comes from the shared survivor owner."""
    n = Consciousness.MAX_LIST_ITEMS
    # Six audit entries against a sub-cap of four: a total-length check alone
    # would report no drop, so this pins the bucketed owner being consulted.
    questions = [f"[audit] finding {i}" for i in range(6)]

    changes = Consciousness.preview_cap_changes({"open_questions": questions})
    kept = Consciousness._select_field_survivors("open_questions", questions)[0]

    assert len(kept) < len(questions)
    assert len(kept) <= n
    expected = f"{len(questions) - len(kept)} will be dropped"
    assert any(expected in line for line in changes)


def test_select_field_survivors_reports_dropped_open_questions() -> None:
    """The selector returns the bucketed sub-cap's dropped entries."""
    n = Consciousness.MAX_LIST_ITEMS
    items = [f"[audit] finding {i}" for i in range(n + 4)]

    kept, dropped = Consciousness._select_field_survivors("open_questions", items)

    assert kept == Consciousness._select_open_questions_survivors(items)
    assert dropped == [q for q in items if q not in kept]


def test_load_self_model_truncates_oversized_items(mem_fs: dict[str, str]) -> None:
    """Existing oversized list items are normalised on load (retroactive cap)."""
    c = _make_consciousness(mem_fs)
    cap = c.MAX_ITEM_CHARS
    model_path = str(FAKE_DIR / "self_model.json")

    long_a = "a" * (cap + 100)
    long_b = "b" * (cap + 250)
    data = {
        "stage": "awakening",
        "identity_statements": [long_a],
        "capabilities_known": [long_b, "short cap"],
        "limitations_known": [],
        "values": [],
        "open_questions": [],
        "current_purpose_hypothesis": None,
        "evolution_count": 0,
        "surprise_count": 0,
        "awakened_at": "2024-01-01T00:00:00+00:00",
    }
    mem_fs[model_path] = json.dumps(data)

    model = c.load_self_model()
    assert len(model.identity_statements[0]) == cap
    assert model.identity_statements[0].endswith("…")
    assert len(model.capabilities_known[0]) == cap
    assert model.capabilities_known[0].endswith("…")
    assert model.capabilities_known[1] == "short cap"


def test_import_copy_is_at_module_top_level() -> None:
    """'import copy' must appear at the module level in consciousness.py."""
    source_path = Path(__file__).parent.parent / "maestro" / "consciousness.py"
    source = source_path.read_text()
    tree = ast.parse(source)

    top_level_imports: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level_imports.append(alias.name)

    assert "copy" in top_level_imports, (
        "FAIL: import copy is NOT at the module top level. "
        "It should be moved from inside save_self_model to the top of the module."
    )


# ---------------------------------------------------------------------------
# Stage preconditions
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Audit open-questions sub-cap (_enforce_open_questions_caps)
# ---------------------------------------------------------------------------


def test_enforce_open_questions_caps_audit_subcap_trims_audit_tail() -> None:
    """[audit] entries beyond MAX_AUDIT_OPEN_QUESTIONS are dropped from the head."""
    cap = Consciousness.MAX_AUDIT_OPEN_QUESTIONS
    items = (
        [f"self-q{i}" for i in range(4)]
        + [f"[audit] f{i}" for i in range(cap + 2)]
    )
    out = Consciousness._enforce_open_questions_caps(items)
    audit = [x for x in out if x.startswith("[audit")]
    non_audit = [x for x in out if not x.startswith("[audit")]
    assert len(audit) == cap
    # The two oldest audit entries are dropped; the trailing ``cap``
    # entries (highest indices) survive in original order.
    assert audit == [f"[audit] f{i}" for i in range(2, cap + 2)]
    assert non_audit == ["self-q0", "self-q1", "self-q2", "self-q3"]


def test_enforce_open_questions_caps_reserves_non_audit_slots() -> None:
    """When audit hits its sub-cap, non-audit fills the remaining slots."""
    cap = Consciousness.MAX_AUDIT_OPEN_QUESTIONS
    total = Consciousness.MAX_LIST_ITEMS
    # ``cap + 2`` audit entries forces the sub-cap to clip; the excess
    # audit gets dropped, leaving exactly ``total - cap`` slots for
    # non-audit entries regardless of the cap's exact value.
    items = (
        [f"self-q{i}" for i in range(12)]
        + [f"[audit] f{i}" for i in range(cap + 2)]
    )
    out = Consciousness._enforce_open_questions_caps(items)
    audit = [x for x in out if x.startswith("[audit")]
    non_audit = [x for x in out if not x.startswith("[audit")]
    assert len(out) <= total
    assert len(audit) == cap
    expected_non_audit = total - cap
    assert len(non_audit) == expected_non_audit
    assert non_audit == [
        f"self-q{i}" for i in range(12 - expected_non_audit, 12)
    ]


def test_enforce_open_questions_caps_counts_refuted_against_subcap() -> None:
    """``[audit refuted]`` entries also count against MAX_AUDIT_OPEN_QUESTIONS.

    Refutations are audit-provenance: they were triggered by a finding
    and should sit in the same quota. This guards against Claude's
    rewrites drifting out of the sub-cap and quietly crowding out
    self-generated questions.
    """
    cap = Consciousness.MAX_AUDIT_OPEN_QUESTIONS
    audit_inputs = (
        ["[audit] f1", "[audit refuted] I disagree with f2"]
        + [f"[audit] f{i}" for i in range(3, cap + 2)]
    )
    items = ["self-q1", *audit_inputs]
    out = Consciousness._enforce_open_questions_caps(items)
    audit = [x for x in out if x.startswith("[audit")]
    assert len(audit) == cap


def test_enforce_open_questions_caps_preserves_order() -> None:
    """Original relative order survives the cap walk."""
    items = [
        "self-a",
        "[audit] f1",
        "self-b",
        "[audit] f2",
        "self-c",
        "[audit] f3",
    ]
    out = Consciousness._enforce_open_questions_caps(items)
    assert out == items  # nothing to trim, order preserved


def test_enforce_open_questions_caps_duplicates_across_truncation_boundary() -> None:
    """When a non-audit string appears both inside the dropped head and inside
    the kept tail of *items*, the output's multiset of strings still equals
    ``items[-N:]``'s multiset (by-value semantics — see docstring)."""
    # 12 non-audit items; MAX_LIST_ITEMS = 10 → other_items = items[-10:].
    # The 'dup' string sits at index 0 (drop-bound) and index 2 (keep-bound);
    # by-value semantics keep one 'dup' in the output regardless of which
    # positional occurrence the walk consumed.
    items = [
        "dup", "q1", "dup", "q3", "q4", "q5",
        "q6", "q7", "q8", "q9", "q10", "q11",
    ]
    out = Consciousness._enforce_open_questions_caps(items)
    expected = ["dup", "q3", "q4", "q5", "q6", "q7", "q8", "q9", "q10", "q11"]
    assert out == expected


def test_enforce_open_questions_caps_filters_non_strings() -> None:
    items = ["self-q1", 42, None, "[audit] f1", {"k": "v"}]
    out = Consciousness._enforce_open_questions_caps(items)  # type: ignore[arg-type]
    assert all(isinstance(x, str) for x in out)
    assert out == ["self-q1", "[audit] f1"]


def test_enforce_open_questions_caps_total_cap_above_sub_cap_only_trims_non_audit() -> None:
    items = (
        [f"self-q{i}" for i in range(9)]
        + [f"[audit] f{i}" for i in range(2)]
    )
    out = Consciousness._enforce_open_questions_caps(items)
    # 9 + 2 = 11 total, cap at 10. The audit sub-cap (2) fits; 10-2=8
    # non-audit slots remain so 8 non-audit are kept.
    assert len(out) == Consciousness.MAX_LIST_ITEMS
    non_audit = [x for x in out if not x.startswith("[audit")]
    audit = [x for x in out if x.startswith("[audit")]
    assert len(non_audit) == 8
    assert len(audit) == 2


def test_save_self_model_enforces_audit_subcap(mem_fs: dict[str, str]) -> None:
    """save_self_model enforces the audit sub-cap on open_questions."""
    c = Consciousness(Path("/fake/audit_subcap_save"))
    model = SelfModel(
        open_questions=(
            [f"self-q{i}" for i in range(4)]
            + [f"[audit] f{i}" for i in range(5)]
        ),
    )
    c.save_self_model(model)
    reloaded = c.load_self_model()
    audit = [q for q in reloaded.open_questions if q.startswith("[audit")]
    assert len(audit) == Consciousness.MAX_AUDIT_OPEN_QUESTIONS


def test_save_self_model_returns_normalized_model(mem_fs: dict[str, str]) -> None:
    """The return value carries the applied caps; the argument is untouched.

    Both halves matter: callers that rebind must see the persisted shape, and
    callers that do not must still hold their own unmutated object.
    """
    c = Consciousness(Path("/fake/subcap_return"))
    questions = (
        [f"self-q{i}" for i in range(4)]
        + [f"[audit] f{i}" for i in range(5)]
    )
    model = SelfModel(open_questions=list(questions))
    questions_before = model.open_questions

    returned = c.save_self_model(model)

    assert returned is not model
    assert model.open_questions is questions_before
    assert model.open_questions == questions
    assert returned.open_questions == c.load_self_model().open_questions
    returned_audit = [q for q in returned.open_questions if q.startswith("[audit")]
    assert len(returned_audit) == Consciousness.MAX_AUDIT_OPEN_QUESTIONS


def test_load_self_model_enforces_audit_subcap(mem_fs: dict[str, str]) -> None:
    """load_self_model also normalises oversized audit entries on disk."""
    path = "/fake/audit_subcap_load/self_model.json"
    mem_fs[path] = json.dumps({
        "stage": "awakening",
        "identity_statements": [],
        "capabilities_known": [],
        "limitations_known": [],
        "values": [],
        "open_questions": [
            "self-q1",
            "[audit] f1",
            "[audit] f2",
            "[audit] f3",
            "[audit] f4",
            "[audit] f5",
        ],
        "current_purpose_hypothesis": None,
        "evolution_count": 0,
        "surprise_count": 0,
        "awakened_at": "2026-01-01",
    })
    c = Consciousness(Path("/fake/audit_subcap_load"))
    loaded = c.load_self_model()
    audit = [q for q in loaded.open_questions if q.startswith("[audit")]
    assert len(audit) == Consciousness.MAX_AUDIT_OPEN_QUESTIONS


# ---------------------------------------------------------------------------
# Limitation open-questions sub-cap & surfacing helper
# ---------------------------------------------------------------------------


def test_is_limitation_question_recognises_prefix() -> None:
    assert Consciousness._is_limitation_question("[limitation] X")
    assert Consciousness._is_limitation_question("[limitation narrowed] X")


def test_is_limitation_question_rejects_other_prefixes() -> None:
    assert not Consciousness._is_limitation_question("[audit] X")
    assert not Consciousness._is_limitation_question("self-q")
    assert not Consciousness._is_limitation_question("")


def test_is_audit_question_rejects_limitation_prefix() -> None:
    """Audit and limitation prefixes are mutually exclusive."""
    assert not Consciousness._is_audit_question("[limitation] X")


def test_enforce_open_questions_caps_three_buckets_respect_each_subcap() -> None:
    audit_cap = Consciousness.MAX_AUDIT_OPEN_QUESTIONS
    limit_cap = Consciousness.MAX_LIMITATION_OPEN_QUESTIONS
    items = (
        [f"[audit] f{i}" for i in range(audit_cap + 2)]
        + [f"[limitation] L{i}" for i in range(limit_cap + 2)]
        + [f"self-q{i}" for i in range(2)]
    )
    out = Consciousness._enforce_open_questions_caps(items)
    audit = [x for x in out if x.startswith("[audit")]
    limitation = [x for x in out if x.startswith("[limitation")]
    other = [
        x for x in out
        if not x.startswith("[audit") and not x.startswith("[limitation")
    ]
    assert len(audit) == audit_cap
    assert len(limitation) == limit_cap
    assert other == ["self-q0", "self-q1"]
    assert len(out) <= Consciousness.MAX_LIST_ITEMS


def test_enforce_open_questions_caps_three_buckets_total_capped() -> None:
    audit_cap = Consciousness.MAX_AUDIT_OPEN_QUESTIONS
    limit_cap = Consciousness.MAX_LIMITATION_OPEN_QUESTIONS
    total = Consciousness.MAX_LIST_ITEMS
    items = (
        [f"[audit] f{i}" for i in range(audit_cap)]
        + [f"[limitation] L{i}" for i in range(limit_cap)]
        + [f"self-q{i}" for i in range(20)]
    )
    out = Consciousness._enforce_open_questions_caps(items)
    assert len(out) == total
    other = [
        x for x in out
        if not x.startswith("[audit") and not x.startswith("[limitation")
    ]
    expected_other = total - audit_cap - limit_cap
    assert len(other) == expected_other


def test_enforce_open_questions_caps_preserves_order_three_buckets() -> None:
    items = [
        "self-a",
        "[audit] f1",
        "[limitation] L1",
        "self-b",
        "[audit] f2",
        "[limitation] L2",
    ]
    out = Consciousness._enforce_open_questions_caps(items)
    assert out == items  # all fit; order survives


def test_provenance_prefixes_survive_truncation_default_passes() -> None:
    """The live cap is far larger than any prefix, so the guard is silent."""
    _validate_provenance_prefixes_survive_truncation()


def test_provenance_prefixes_guard_raises_when_cap_below_prefix() -> None:
    """A cap below the prefix length makes truncation eat the prefix → raise.

    ``cap=4`` sits below both ``"[audit"`` (6) and ``"[limitation"`` (11),
    so ``_truncate_item`` would shorten a provenance entry below its
    prefix; the guard must trip loudly instead of letting the load path
    silently mis-bucket it.
    """
    with pytest.raises(ValueError, match="provenance-prefixed"):
        _validate_provenance_prefixes_survive_truncation(cap=4)


def test_truncated_provenance_item_still_classified() -> None:
    """Under the live cap, a truncated audit/limitation entry stays classified.

    This is the behavioral bad-state assertion behind the guard: it goes
    red if ``_truncate_item`` ever shortens an entry below its provenance
    prefix, which is exactly when the load-path bucketing would corrupt.
    """
    cap = Consciousness.MAX_ITEM_CHARS
    audit = "[audit] " + "f" * 300
    limitation = "[limitation] " + "f" * 300
    assert len(audit) > cap
    assert len(limitation) > cap
    truncated_audit = Consciousness._truncate_item(audit, cap)
    truncated_limitation = Consciousness._truncate_item(limitation, cap)
    assert Consciousness._is_audit_question(truncated_audit)
    assert Consciousness._is_limitation_question(truncated_limitation)


def test_save_self_model_enforces_limitation_subcap(
    mem_fs: dict[str, str],
) -> None:
    c = Consciousness(Path("/fake/limitation_subcap_save"))
    cap = Consciousness.MAX_LIMITATION_OPEN_QUESTIONS
    model = SelfModel(
        open_questions=[f"[limitation] L{i}" for i in range(cap + 3)],
    )
    c.save_self_model(model)
    reloaded = c.load_self_model()
    limit = [q for q in reloaded.open_questions if q.startswith("[limitation")]
    assert len(limit) == cap


# ---------------------------------------------------------------------------
# Vanity filter for limitations_known (prompt-content tests)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Save door writes no self-model archive (deleted in proposal 169 step 2)
# ---------------------------------------------------------------------------


def test_save_self_model_no_archive_when_under_cap(mem_fs: dict[str, str]) -> None:
    c = _make_consciousness(mem_fs)
    model = SelfModel(values=["only", "two"])
    c.save_self_model(model)
    archive_path = str(FAKE_DIR / "self_model_archive.jsonl")
    assert archive_path not in mem_fs


def test_save_self_model_does_not_archive_open_questions(
    mem_fs: dict[str, str],
) -> None:
    """An over-cap ``open_questions`` list writes no archive file: the
    self-model archive was deleted (proposal 169 step 2)."""
    c = _make_consciousness(mem_fs)
    n = c.MAX_LIST_ITEMS
    model = SelfModel(open_questions=[f"q{i}" for i in range(n + 5)])
    c.save_self_model(model)
    archive_path = str(FAKE_DIR / "self_model_archive.jsonl")
    assert archive_path not in mem_fs


def test_seed_default_limitations_applies_seed_to_fresh_model() -> None:
    model = SelfModel()
    assert Consciousness.seed_default_limitations(model) is True
    seed_key, seed_text = DEFAULT_LIMITATIONS[0]
    assert seed_key in model.seeded_limitations
    assert seed_text in model.limitations_known


def test_seed_default_limitations_is_idempotent_across_calls() -> None:
    model = SelfModel()
    assert Consciousness.seed_default_limitations(model) is True
    limitations_after_first = list(model.limitations_known)
    seeded_after_first = list(model.seeded_limitations)
    assert Consciousness.seed_default_limitations(model) is False
    assert model.limitations_known == limitations_after_first
    assert model.seeded_limitations == seeded_after_first


def test_seed_default_limitations_respects_llm_removal() -> None:
    model = SelfModel()
    Consciousness.seed_default_limitations(model)
    seed_key, seed_text = DEFAULT_LIMITATIONS[0]
    model.limitations_known.remove(seed_text)
    assert Consciousness.seed_default_limitations(model) is False
    assert seed_key in model.seeded_limitations
    assert seed_text not in model.limitations_known


def test_seed_default_limitations_dedups_existing_text_via_fuzzy_match() -> None:
    seed_key, seed_text = DEFAULT_LIMITATIONS[0]
    pre_existing = f"  {seed_text.upper()}  "
    model = SelfModel(limitations_known=[pre_existing])
    assert Consciousness.seed_default_limitations(model) is True
    assert model.limitations_known == [pre_existing]
    assert seed_key in model.seeded_limitations


def test_seeded_limitations_loaded_with_null_coercion_and_per_item_cap(
    mem_fs: dict[str, str],
) -> None:
    c = _make_consciousness(mem_fs)
    long_key = "k" * (Consciousness.MAX_ITEM_CHARS + 50)
    payload: dict[str, object] = {
        "stage": "awakening",
        "identity_statements": [],
        "capabilities_known": [],
        "limitations_known": [],
        "values": [],
        "open_questions": [],
        "current_purpose_hypothesis": None,
        "next_task_directive": None,
        "evolution_count": 0,
        "surprise_count": 0,
        "awakened_at": "",
        "seeded_limitations": None,
    }
    c._model_path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = c.load_self_model()
    assert loaded.seeded_limitations == []

    payload["seeded_limitations"] = [long_key, 42, None, "good"]
    c._model_path.write_text(json.dumps(payload), encoding="utf-8")
    loaded = c.load_self_model()
    assert all(isinstance(k, str) for k in loaded.seeded_limitations)
    assert "good" in loaded.seeded_limitations
    assert all(
        len(k) <= Consciousness.MAX_ITEM_CHARS for k in loaded.seeded_limitations
    )


def test_save_self_model_does_not_cap_or_archive_seeded_limitations(
    mem_fs: dict[str, str],
) -> None:
    """Catalog larger than ``MAX_LIST_ITEMS`` survives save without archiving.

    System-managed seed keys must not be subject to the LLM-context cap
    or the archive-and-drop path: dropping a key would re-trigger the
    seeder on the next startup, looping mutate→archive→re-seed once
    ``DEFAULT_LIMITATIONS`` exceeds ``MAX_LIST_ITEMS``.
    """
    c = _make_consciousness(mem_fs)
    keys = [f"seed_v{i}" for i in range(c.MAX_LIST_ITEMS + 5)]
    model = SelfModel(seeded_limitations=list(keys))
    c.save_self_model(model)

    archive_path = str(FAKE_DIR / "self_model_archive.jsonl")
    assert archive_path not in mem_fs

    persisted = json.loads(mem_fs[str(c._model_path)])
    assert persisted["seeded_limitations"] == keys


def test_validate_default_limitations_enforces_per_item_char_cap() -> None:
    """Catalog keys must fit ``MAX_ITEM_CHARS`` so save→load round-trips.

    ``save_self_model`` skips the per-item char cap for
    ``seeded_limitations`` (preserving the catalog through the archive
    path), while ``load_self_model`` truncates every entry. An oversize
    catalog key would silently shrink across a round-trip and re-fire
    the seeder forever — the loop the save-side special-case exists to
    prevent. The validator runs at import time so the precondition
    fails loudly when a long-keyed entry is added.
    """
    # Live catalog satisfies the invariant.
    assert all(
        len(key) <= Consciousness.MAX_ITEM_CHARS for key, _ in DEFAULT_LIMITATIONS
    )
    _validate_default_limitations()

    # Synthetic over-cap catalog trips the validator.
    long_key = "k" * (Consciousness.MAX_ITEM_CHARS + 1)
    bad_catalog: tuple[tuple[str, str], ...] = ((long_key, "text"),)
    with pytest.raises(ValueError, match="DEFAULT_LIMITATIONS"):
        _validate_default_limitations(bad_catalog)


# ---------------------------------------------------------------------------
# Restatement gate — _content_tokens and detect_restatement
# ---------------------------------------------------------------------------


def test_content_tokens_extracts_words() -> None:
    """_content_tokens returns expected set, excludes stop words and short tokens."""
    tokens = _content_tokens(
        "The self-model accumulates entries that restate existing tensions"
    )
    # Stop words excluded: "the", "that"
    # Short tokens excluded (≤2 chars): none expected here
    assert "self" in tokens
    assert "model" in tokens
    assert "accumulates" in tokens
    assert "entries" in tokens
    assert "restate" in tokens
    assert "existing" in tokens
    assert "tensions" in tokens
    # Stop words must be absent
    assert "the" not in tokens
    assert "that" not in tokens


def test_content_tokens_excludes_short_tokens() -> None:
    """Tokens with ≤2 characters are filtered out."""
    tokens = _content_tokens("I am a go to AI")
    # "am", "go", "to", "ai" are all ≤2 chars or stop words
    assert len(tokens) == 0


def test_detect_restatement_above_threshold() -> None:
    """Two entries with >50% content-word overlap should match."""
    existing = [
        "instrument saturation — builds measurement instruments "
        "instead of acting on existing knowledge"
    ]
    candidate = (
        "restatement convergence — builds measurement instruments "
        "instead of acting on existing knowledge"
    )
    result = detect_restatement(candidate, existing)
    assert result is not None
    assert result == existing[0]


def test_detect_restatement_below_threshold() -> None:
    """Two genuinely distinct entries should return None."""
    existing = [
        "Semantic merge resolution: 30+ PRs with intent-chain tracing"
    ]
    candidate = (
        "Honest partial reporting: identifies when scope exceeds capacity"
    )
    result = detect_restatement(candidate, existing)
    assert result is None


def test_detect_restatement_empty_input() -> None:
    """Empty string and stop-word-only input return None."""
    existing = ["some existing entry with content words"]
    assert detect_restatement("", existing) is None
    assert detect_restatement("the and or but is", existing) is None
    assert detect_restatement("a", existing) is None


def test_detect_restatement_empty_existing_list() -> None:
    """No entries to compare against returns None."""
    assert detect_restatement("some candidate entry", []) is None


def test_detect_restatement_skips_stop_word_only_entry() -> None:
    """An existing entry with no content tokens is skipped, not divided by."""
    candidate = "revenue stream pays hosting"
    assert detect_restatement(candidate, ["the and or", candidate]) == candidate


def test_detect_restatement_returns_first_match() -> None:
    """When multiple entries match, the first one is returned."""
    existing = [
        "building tools instead of acting on knowledge",
        "constructing instruments instead of acting on knowledge",
    ]
    candidate = "building instruments instead of acting on knowledge"
    result = detect_restatement(candidate, existing)
    assert result == existing[0]


def test_detect_restatement_respects_custom_threshold() -> None:
    """A higher threshold can let through items that default would block."""
    existing = ["investigation shaped work dominates task queue"]
    candidate = "investigation dominates the task generation queue"
    # At default 0.5 this might match; at 0.9 it should not
    result = detect_restatement(candidate, existing, threshold=0.9)
    assert result is None


def test_restatement_threshold_constant() -> None:
    """RESTATEMENT_THRESHOLD is 0.5."""
    assert RESTATEMENT_THRESHOLD == 0.5


# ---------------------------------------------------------------------------
# Concept-key restatement — _concept_tokens and the tokenizer-routed gate
# ---------------------------------------------------------------------------


def test_detect_restatement_tokenizer_none_matches_default() -> None:
    """tokenizer=None reproduces the default-tokenizer decisions exactly."""
    existing = [
        "instrument saturation — builds measurement instruments "
        "instead of acting on existing knowledge"
    ]
    matching = (
        "restatement convergence — builds measurement instruments "
        "instead of acting on existing knowledge"
    )
    distinct = "honest partial reporting when scope exceeds capacity"

    default_match = detect_restatement(matching, existing)
    none_match = detect_restatement(matching, existing, tokenizer=None)
    assert default_match == existing[0]
    assert none_match == existing[0]

    default_distinct = detect_restatement(distinct, existing)
    none_distinct = detect_restatement(distinct, existing, tokenizer=None)
    assert default_distinct is None
    assert none_distinct is None


def test_detect_restatement_build_wire_pair_below_threshold() -> None:
    """Build-wire asymmetry pair has Jaccard ≈ 0.417 < 0.5 — returns None.

    Candidate tokens: {construction, fails, repeatedly, standalone, succeeds,
                       wiring} (6 tokens; 'while' is a stop word)
    Existing tokens: {asymmetry, build, construction, control, existing, fails,
                      flow, standalone, succeeds, wire, wiring} (11 tokens;
                      'into' is a stop word)
    Intersection: {construction, fails, standalone, succeeds, wiring} → 5
    Union: 12 tokens; Jaccard = 5/12 ≈ 0.417 < 0.5 threshold → None.

    This test documents the correct behaviour for the pair that appeared as the
    first acceptance criterion in a prior PR description.  That criterion
    incorrectly claimed the function would return the matched entry; the actual
    Jaccard is below the threshold, so the correct return value is None.
    """
    candidate = "standalone construction succeeds while wiring fails repeatedly"
    existing_entry = (
        "Build-wire asymmetry: standalone construction succeeds; "
        "wiring into existing control flow fails"
    )
    result = detect_restatement(candidate, [existing_entry], 0.5)
    assert result is None


# ── self-model export/import curation helpers ────────────────────────────


def test_read_raw_self_model_round_trips_untruncated(
    mem_fs: dict[str, str],
) -> None:
    """The raw accessor returns oversized entries at full length, unlike the
    load path which truncates on read."""
    c = _make_consciousness(mem_fs)
    long_entry = "x" * 250
    mem_fs[str(FAKE_DIR / "self_model.json")] = json.dumps({
        "identity_statements": [long_entry],
    })

    raw = c.read_raw_self_model()
    assert raw["identity_statements"] == [long_entry]
    assert len(raw["identity_statements"][0]) == 250
    # The load path shrinks the same entry to the per-item cap.
    assert len(c.load_self_model().identity_statements[0]) == c.MAX_ITEM_CHARS


def test_read_raw_self_model_missing_file_raises(
    mem_fs: dict[str, str],
) -> None:
    """A missing file raises rather than auto-creating a default."""
    c = _make_consciousness(mem_fs)
    with pytest.raises(FileNotFoundError):
        c.read_raw_self_model()


def test_read_raw_self_model_non_dict_raises(mem_fs: dict[str, str]) -> None:
    """Valid JSON that is not an object is surfaced as ValueError."""
    c = _make_consciousness(mem_fs)
    mem_fs[str(FAKE_DIR / "self_model.json")] = json.dumps([1, 2, 3])
    with pytest.raises(ValueError, match="not a JSON object"):
        c.read_raw_self_model()


def test_preview_cap_changes_reports_over_item(mem_fs: dict[str, str]) -> None:
    """An entry over MAX_ITEM_CHARS in a per-item-capped field is flagged;
    a non-string entry in the same list is skipped by the guard."""
    changes = Consciousness.preview_cap_changes({
        "identity_statements": ["x" * 250, 42],
    })
    assert len(changes) == 1
    # The entry is located by a content prefix, not a survivor index.
    assert 'identity_statements entry "' in changes[0]
    assert "x" * 40 in changes[0]
    assert "truncated" in changes[0]


def test_preview_cap_changes_reports_over_list(mem_fs: dict[str, str]) -> None:
    """A list longer than MAX_LIST_ITEMS is flagged for dropped overflow."""
    changes = Consciousness.preview_cap_changes({
        "values": [f"v{i}" for i in range(12)],
    })
    assert len(changes) == 1
    assert "values:" in changes[0]
    assert "2 will be dropped" in changes[0]


def test_preview_cap_changes_clean_returns_empty(mem_fs: dict[str, str]) -> None:
    """A within-caps dict (with a non-list field present) round-trips clean."""
    changes = Consciousness.preview_cap_changes({
        "identity_statements": ["short"],
        "evolution_count": 3,
    })
    assert changes == []


def test_preview_cap_changes_skips_seeded_limitations(
    mem_fs: dict[str, str],
) -> None:
    """seeded_limitations is exempt from both the per-item and MAX_LIST_ITEMS
    caps in save_self_model, so neither an oversized entry nor overflow in it
    is reported — the preview must not flag a phantom change the write never
    makes."""
    changes = Consciousness.preview_cap_changes({
        "seeded_limitations": [f"k{i}" for i in range(12)] + ["k" * 250],
    })
    assert changes == []


def test_preview_cap_changes_reports_scalar_string_truncation(
    mem_fs: dict[str, str],
) -> None:
    """A scalar string in a per-item-capped list field is coerced by
    import/load into a one-element list and then truncated to MAX_ITEM_CHARS,
    so the preview must flag it — otherwise --dry-run says the file
    round-trips cleanly while the real import silently shortens the entry."""
    changes = Consciousness.preview_cap_changes({"values": "x" * 250})
    assert len(changes) == 1
    assert "values:" in changes[0]
    assert "truncated" in changes[0]


def test_preview_cap_changes_scalar_string_matches_import_write(
    mem_fs: dict[str, str],
) -> None:
    """The scalar-string preview stays faithful to the coercion+cap write
    path: what --dry-run predicts is exactly what import_self_model persists."""
    c = _make_consciousness(mem_fs)
    data = {"values": "x" * 250}
    predicted = Consciousness.preview_cap_changes(data)
    assert predicted  # dry-run flags a change...
    model = c.import_self_model(dict(data))
    # ...and the real import truncates the coerced element to the cap.
    assert len(model.values) == 1
    assert len(model.values[0]) == c.MAX_ITEM_CHARS


def test_preview_cap_changes_skips_scalar_string_exempt_fields(
    mem_fs: dict[str, str],
) -> None:
    """A scalar string in the never-truncated ``seeded_limitations`` field is
    not reported — save_self_model leaves those entries
    intact, so the preview must not flag a phantom change."""
    changes = Consciousness.preview_cap_changes({
        "seeded_limitations": "k" * 250,
    })
    assert changes == []


def test_preview_cap_changes_reports_open_questions_subcap_drop(
    mem_fs: dict[str, str],
) -> None:
    """open_questions drops from the audit sub-cap (>4) are reported even when
    the total stays within MAX_LIST_ITEMS — the generic length check misses
    them, so the preview reuses the enforcement owner for an accurate count."""
    changes = Consciousness.preview_cap_changes({
        "open_questions": [f"[audit] finding {i}" for i in range(6)],
    })
    assert len(changes) == 1
    assert "open_questions:" in changes[0]
    assert "2 will be dropped" in changes[0]


def test_preview_cap_changes_oversized_dropped_entry_not_truncated(
    mem_fs: dict[str, str],
) -> None:
    """An oversized entry in the DROPPED slice of an over-full generic list is
    reported only as dropped, never as truncated — save_self_model tail-keeps
    ``val[-MAX_LIST_ITEMS:]`` and archives the dropped head verbatim, so a
    'will be truncated' line for the head entry would contradict the drop
    line for the same entry."""
    data = {"identity_statements": ["x" * 250] + [f"s{i}" for i in range(10)]}
    changes = Consciousness.preview_cap_changes(data)
    # 11 strings, tail-keep 10 -> index 0 (the 250-char entry) is dropped.
    assert changes == [
        "identity_statements: 11 items > 10 — 1 will be dropped",
    ]
    assert not any("truncated" in c for c in changes)


def test_preview_cap_changes_dropped_entry_matches_import_write(
    mem_fs: dict[str, str],
) -> None:
    """The dry-run stays faithful to the write: import_self_model DROPS the
    oversized head entry (archived verbatim, untruncated) rather than
    truncating it, exactly as the preview predicts."""
    c = _make_consciousness(mem_fs)
    data = {"identity_statements": ["x" * 250] + [f"s{i}" for i in range(10)]}
    predicted = Consciousness.preview_cap_changes(data)
    assert not any("truncated" in line for line in predicted)
    model = c.import_self_model(dict(data))
    # The oversized head was dropped, not kept-and-truncated: no survivor is
    # the truncated form of it, and none carries the truncation ellipsis.
    assert len(model.identity_statements) == 10
    assert "x" * 250 not in model.identity_statements
    assert not any(s.endswith("…") for s in model.identity_statements)


def test_preview_cap_changes_generic_nonstrings_no_drop(
    mem_fs: dict[str, str],
) -> None:
    """A generic list whose over-cap length is only due to non-string entries
    coerces (string-filter) to within the cap, so no drop is reported — the
    raw-length count would over-report a drop that never happens."""
    data = {"values": [f"v{i}" for i in range(9)] + [1, 2, 3]}
    assert Consciousness.preview_cap_changes(data) == []


def test_preview_cap_changes_open_questions_kept_survivor_truncated(
    mem_fs: dict[str, str],
) -> None:
    """An oversized open_questions survivor (kept by the bucket caps) is
    flagged for truncation — save_self_model truncates survivors last, so the
    preview must check the pre-truncation survivor length."""
    changes = Consciousness.preview_cap_changes({"open_questions": ["a" * 250]})
    assert changes == [
        f'open_questions entry "{"a" * 40}…": 250 chars > 200 '
        "— will be truncated",
    ]


def test_preview_cap_changes_open_questions_dropped_oversized_not_truncated(
    mem_fs: dict[str, str],
) -> None:
    """An oversized open_questions entry DROPPED by the audit sub-cap is
    reported only as dropped, never truncated — the per-item check runs over
    the bucket survivors, not the whole raw list."""
    data = {
        "open_questions": (
            ["[audit] " + "x" * 250] + [f"[audit] q{i}" for i in range(4)]
        ),
    }
    changes = Consciousness.preview_cap_changes(data)
    # 5 audit entries, sub-cap 4 -> the oversized head is dropped.
    assert changes == [
        "open_questions: 5 entries exceed the audit/limitation sub-caps or "
        "the 10-item cap — 1 will be dropped",
    ]
    assert not any("truncated" in c for c in changes)


def test_preview_cap_changes_kept_survivor_reported_by_content_not_index(
    mem_fs: dict[str, str],
) -> None:
    """An oversized KEPT survivor at a non-zero raw index is located by its
    content prefix, not a survivor-relative index. A generic overflow list
    tail-keeps ``val[-MAX_LIST_ITEMS:]``, so the oversized entry's survivor
    index differs from its position in the exported file; the label must point
    at the file position (via content), never the misleading survivor index."""
    oversized = "z" * 250
    entries = [f"s{i}" for i in range(12)]
    entries[5] = oversized  # raw index 5, survived (tail-keep keeps [2:])
    changes = Consciousness.preview_cap_changes({"identity_statements": entries})
    truncation_lines = [c for c in changes if "truncated" in c]
    assert len(truncation_lines) == 1
    # Located by content prefix (matches the exported file's index-5 entry)...
    assert oversized[:40] in truncation_lines[0]
    # ...not by the survivor-relative index 3, which points at the wrong entry.
    assert "identity_statements[3]" not in truncation_lines[0]
    # The overflow head (raw indices 0,1 — not oversized) is reported dropped.
    assert "identity_statements: 12 items > 10 — 2 will be dropped" in changes


def test_preview_cap_changes_kept_survivor_matches_import_write(
    mem_fs: dict[str, str],
) -> None:
    """The content-prefix truncation preview stays faithful to the write: the
    same oversized kept survivor is truncated (not dropped) by import."""
    c = _make_consciousness(mem_fs)
    oversized = "z" * 250
    entries = [f"s{i}" for i in range(12)]
    entries[5] = oversized
    predicted = Consciousness.preview_cap_changes({"identity_statements": entries})
    assert any("truncated" in line for line in predicted)
    model = c.import_self_model({"identity_statements": list(entries)})
    # The oversized survivor was kept-and-truncated to the cap, not dropped.
    truncated = [s for s in model.identity_statements if s.startswith("z")]
    assert len(truncated) == 1
    assert len(truncated[0]) == c.MAX_ITEM_CHARS
    assert truncated[0].endswith("…")


def test_import_self_model_writes_capped(mem_fs: dict[str, str]) -> None:
    """import_self_model persists an over-length entry truncated to the cap
    and drops the retired loop-state keys (proposal 170)."""
    c = _make_consciousness(mem_fs)
    long_entry = "x" * 250
    model = c.import_self_model({
        "identity_statements": [long_entry],
        "pending_pr_requests": [{"directive": "fix #1", "pr_branch": "b"}],
    })

    assert len(model.identity_statements[0]) == c.MAX_ITEM_CHARS
    assert model.identity_statements[0].endswith("…")
    assert not hasattr(model, "pending_pr_requests")
    # The write went through save_self_model (the cap owner).
    saved = json.loads(mem_fs[str(FAKE_DIR / "self_model.json")])
    assert len(saved["identity_statements"][0]) == c.MAX_ITEM_CHARS


def test_import_self_model_coerces_scalar_and_missing_fields(
    mem_fs: dict[str, str],
) -> None:
    """A string list-field becomes a one-item list, an absent/None list-field
    becomes [], a retired ``surprise_count`` is dropped, and a pre-split export's loop-state
    keys are dropped like any unknown key."""
    c = _make_consciousness(mem_fs)
    model = c.import_self_model({
        "values": "single value",
        "capabilities_known": None,
        "surprise_count": 4.0,
        "pending_pr_requests": ["legacy directive"],
        "unknown_field": "ignored",
    })

    assert model.values == ["single value"]
    assert model.capabilities_known == []
    assert not hasattr(model, "surprise_count")
    assert not hasattr(model, "pending_pr_requests")
    assert not hasattr(model, "unknown_field")


def test_import_self_model_blank_string_field_becomes_empty(
    mem_fs: dict[str, str],
) -> None:
    """A whitespace-only string list-field coerces to an empty list."""
    c = _make_consciousness(mem_fs)
    model = c.import_self_model({"values": "   "})
    assert model.values == []


# ---------------------------------------------------------------------------
# Transactional self-model mutation (#3716)
# ---------------------------------------------------------------------------


def test_mutate_self_model_preserves_concurrent_field_update(
    mem_fs: dict[str, str],
) -> None:
    """``mutate_self_model`` must not revert a concurrent writer's field.

    Pins the *difference* between the two write doors rather than merely the
    new API's existence: the same interleaving is replayed through the blind
    ``save_self_model`` path, which loses the second writer's append.
    """
    c = _make_consciousness(mem_fs)
    baseline = c.load_self_model()
    baseline.values = ["honesty"]
    c.save_self_model(baseline)

    # Writer A loads a snapshot and stalls before writing.
    stale = c.load_self_model()

    # Writer B lands an operator request in the window.
    other = c.load_self_model()
    other.open_questions.append("operator-request")
    c.save_self_model(other)

    # Writer A applies its field through the transactional owner: the callback
    # receives the re-read live model, so B's append is still there.
    def _set_identity(live: SelfModel) -> str:
        assert live is not stale
        live.identity_statements = ["do the thing"]
        return live.identity_statements[0]

    returned = c.mutate_self_model(_set_identity)
    assert returned == "do the thing"

    reloaded = c.load_self_model()
    assert reloaded.identity_statements == ["do the thing"]
    assert "operator-request" in reloaded.open_questions
    assert reloaded.values == ["honesty"]

    # Same interleaving through the old blind path loses B's append.
    stale2 = c.load_self_model()
    other2 = c.load_self_model()
    other2.open_questions.append("second-request")
    c.save_self_model(other2)
    stale2.identity_statements = ["blind write"]
    c.save_self_model(stale2)

    lost = c.load_self_model()
    assert lost.identity_statements == ["blind write"]
    assert "second-request" not in lost.open_questions


def test_mutate_self_model_seeds_default_when_file_absent(
    mem_fs: dict[str, str],
) -> None:
    """The seeding branch must run lock-free inside the transaction.

    The seeding write lives in ``_read_or_seed_self_model``, which the
    transaction calls while already holding the lock; routing it through
    ``save_self_model`` would take a second ``LOCK_EX`` on a fresh fd and
    deadlock a real process.
    """
    c = _make_consciousness(mem_fs)
    assert str(FAKE_DIR / "self_model.json") not in mem_fs

    def _set(live: SelfModel) -> None:
        live.identity_statements = ["seeded"]

    c.mutate_self_model(_set)
    assert c.load_self_model().identity_statements == ["seeded"]


def test_self_model_write_doors_hold_the_lock() -> None:
    """AST guard: the lock lives on the public doors, never on the core.

    ``save_self_model`` and ``mutate_self_model`` must each take
    ``file_lock``; ``_write_self_model`` and ``_read_self_model`` must take
    none, or the transaction self-deadlocks on a nested ``LOCK_EX``.
    """
    source_path = Path(__file__).parent.parent / "maestro" / "consciousness.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))

    # Scope to ``Consciousness``'s own direct children: a same-named method on
    # another class (or a nested helper) must not shadow the method under test.
    class_def = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "Consciousness"
    )
    bodies: dict[str, ast.FunctionDef] = {
        node.name: node
        for node in class_def.body
        if isinstance(node, ast.FunctionDef)
    }

    def _takes_lock(name: str) -> bool:
        fn = bodies[name]
        for call in ast.walk(fn):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Name)
                and call.func.id == "file_lock"
            ):
                return True
        return False

    for name in ("save_self_model", "_mutate_self_model_persisted"):
        assert name in bodies, f"{name} is missing from consciousness.py"
        assert _takes_lock(name), f"{name} must hold file_lock"

    # ``mutate_self_model`` delegates to the locked persisted variant.
    assert any(
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == "_mutate_self_model_persisted"
        for call in ast.walk(bodies["mutate_self_model"])
    ), "mutate_self_model must delegate to _mutate_self_model_persisted"

    for name in ("_write_self_model", "_read_self_model", "_read_or_seed_self_model"):
        assert name in bodies, f"{name} is missing from consciousness.py"
        assert not _takes_lock(name), (
            f"{name} is the lock-free core; taking file_lock here deadlocks "
            "mutate_self_model"
        )


def test_load_self_model_seeds_default_under_the_lock(
    mem_fs: dict[str, str],
) -> None:
    """The public seeding path is a write, so it must be serialised.

    An unlocked default write would clobber a concurrent
    ``mutate_self_model`` transaction — the hole the split cores could
    otherwise leave open.
    """
    c = _make_consciousness(mem_fs)
    assert str(FAKE_DIR / "self_model.json") not in mem_fs

    taken: list[Path] = []

    @contextmanager
    def _tracking_lock(path: Path) -> Iterator[None]:
        taken.append(path)
        yield

    with patch("maestro.consciousness.file_lock", _tracking_lock):
        model = c.load_self_model()

    assert model.values == []
    assert taken == [c._model_path]
    # Seeded durably, and the now-present file loads without taking the lock.
    taken.clear()
    with patch("maestro.consciousness.file_lock", _tracking_lock):
        assert c.load_self_model().values == []
    assert taken == []


def test_load_self_model_seed_yields_to_transaction_that_won_the_race(
    mem_fs: dict[str, str],
) -> None:
    """The seed re-reads inside the lock, so a racing writer wins.

    Without the re-read, the loser would overwrite the winner's freshly
    written model with a blank default.
    """
    c = _make_consciousness(mem_fs)
    winner = SelfModel()
    winner.identity_statements = ["written in the window"]

    @contextmanager
    def _racing_lock(path: Path) -> Iterator[None]:
        # Stands in for the rival transaction that seeded while this caller
        # waited on ``LOCK_EX``.
        c._write_self_model(winner)
        yield

    with patch("maestro.consciousness.file_lock", _racing_lock):
        loaded = c.load_self_model()

    assert loaded.identity_statements == ["written in the window"]


# ---------------------------------------------------------------------------
# Legacy stage keys drop on load and save
# ---------------------------------------------------------------------------


def test_legacy_stage_keys_drop_on_load_and_save(mem_fs: dict[str, str]) -> None:
    """A legacy file carrying ``stage``/``stage_evidence`` loads and saves without them.

    Proposal 148 Step 8 deleted both fields; the loader filters to the
    dataclass fields, so an old ``self_model.json`` needs no migration.
    """
    c = _make_consciousness(mem_fs)
    path = str(FAKE_DIR / "self_model.json")
    mem_fs[path] = json.dumps({
        "stage": "purpose_found",
        "stage_evidence": ["x"],
        "evolution_count": 4,
        "values": ["honesty"],
    })

    model = c.load_self_model()
    assert not hasattr(model, "stage")
    assert not hasattr(model, "stage_evidence")

    c.save_self_model(model)
    persisted = json.loads(mem_fs[path])
    assert "stage" not in persisted
    assert "stage_evidence" not in persisted
    assert persisted["values"] == ["honesty"]
