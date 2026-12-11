"""The review notice renders a minted plan's edits and verify refs (proposal 163)."""

from __future__ import annotations

from dataclasses import replace

from maestro.memory import EvolutionPlan, compute_plan_content_hash
from maestro.plan_feedback import truncate_hash_prefix
from maestro.plan_review_message import (
    REVIEW_MSG_ITEM_CHARS,
    REVIEW_MSG_MAX_ITEMS,
    compose_review_message,
    mimics_plan_review_message,
)
from maestro.planning.plan_edits import (
    FORCED_CALLSITES_MAX_ITEMS,
    UNAFFECTED_SITES_MAX_ITEMS,
    ForcedCallsite,
    PlanEdit,
    UnaffectedSite,
    coerce_unaffected_sites,
    format_forced_callsite,
    format_unaffected_site,
)

_BASE = EvolutionPlan(
    plan_id="p1", title="T", category="maintenance", rationale="r",
    proposed_changes=["c"], files_affected=["maestro/a.py"], expected_impact="e",
    acceptance_criteria=["a holds", "b holds"], plan_content_hash="0123456789abcdef",
    issue_number=7,
)


def test_legacy_body_byte_identical() -> None:
    prefix = truncate_hash_prefix(compute_plan_content_hash(_BASE))
    expected = (
        f"New Evolution Plan [plan p1@{prefix}]: T\n"
        "Category: maintenance | Priority: capability\n"
        "Rationale: r\n"
        "Impact: e\n\n"
        "Changes:\n  - c"
        "\n\nFiles:\n  - maestro/a.py"
        "\n\nAcceptance criteria:\n  - a holds\n  - b holds"
        "\n\nAddresses issue #7"
        "\n\nReview on dashboard or use the buttons below."
    )
    assert compose_review_message(_BASE) == expected


def test_edits_section_capped() -> None:
    edits = [PlanEdit(f"maestro/m{i}.py", "f" * 300) for i in range(REVIEW_MSG_MAX_ITEMS + 2)]
    body = compose_review_message(replace(_BASE, edits=edits))
    assert "\n\nEdits:\n  - modify maestro/m0.py::" in body
    assert "  (+2 more)" in body
    first = next(line for line in body.splitlines() if "maestro/m0.py::" in line)
    assert len(first) == len("  - ") + REVIEW_MSG_ITEM_CHARS
    assert body.index("Files:") < body.index("Edits:") < body.index("Acceptance criteria:")


def test_empty_edits_render_no_section() -> None:
    assert "Edits:" not in compose_review_message(replace(_BASE, edits=[]))


def test_verify_refs_rendered_per_criterion() -> None:
    body = compose_review_message(replace(_BASE, verify_refs=["tests/test_a.py::test_x", None]))
    assert "  - a holds (verify: tests/test_a.py::test_x)" in body
    assert "  - b holds\n" in body


def test_short_refs_never_drop_a_criterion() -> None:
    body = compose_review_message(replace(_BASE, verify_refs=["maestro plan-eval"]))
    assert "  - a holds (verify: maestro plan-eval)" in body
    assert "  - b holds" in body
    long_refs = compose_review_message(replace(_BASE, verify_refs=["x", "y", "z"]))
    assert "(verify: z)" not in long_refs


def test_new_body_still_detected_as_review_framing() -> None:
    body = compose_review_message(replace(
        _BASE, edits=[PlanEdit("maestro/a.py", "f")], verify_refs=["tests/test_a.py::test_x"],
    ))
    assert mimics_plan_review_message(body) is True


def test_unaffected_sites_rendered_after_edits_only_when_non_null() -> None:
    assert "Unaffected sites" not in compose_review_message(_BASE)
    site = UnaffectedSite("tests/a.py", "test_x", "different symbol: Q.x")
    body = compose_review_message(replace(_BASE, edits=[PlanEdit("maestro/a.py", "f")], unaffected_sites=[site]))
    assert "\n\nUnaffected sites (author-disclaimed):\n  - tests/a.py::test_x \u2014 different symbol: Q.x" in body
    assert body.index("Edits:") < body.index("Unaffected sites") < body.index("Acceptance criteria:")
    assert "Unaffected sites" not in compose_review_message(replace(_BASE, unaffected_sites=[]))


def test_every_disclaim_the_hash_binds_is_shown_whole() -> None:
    """Coercion caps disclaims at the review item cap and the section never cuts
    one, so each disclaim (and its whole reason) the hash binds is visible."""
    assert UNAFFECTED_SITES_MAX_ITEMS == REVIEW_MSG_MAX_ITEMS
    long_path = "tests/" + "d" * 150 + "/test_a.py"
    raw = [
        {"path": long_path, "site": f"test_{i}", "reason": "r" * 300} for i in range(20)
    ]
    sites = coerce_unaffected_sites(raw)
    assert sites is not None
    assert len(sites) == REVIEW_MSG_MAX_ITEMS
    body = compose_review_message(replace(_BASE, unaffected_sites=sites))
    for site in sites:
        assert f"  - {format_unaffected_site(site)}\n" in f"{body}\n"
    assert "more)" not in body


def test_forced_callsites_rendered_after_disclaims_only_when_non_null() -> None:
    assert "Forced call sites" not in compose_review_message(_BASE)
    fc = ForcedCallsite("maestro/c.py", "maestro/a.py::f", "remove-parameter")
    site = UnaffectedSite("tests/a.py", "test_x", "different symbol: Q.x")
    body = compose_review_message(replace(
        _BASE, edits=[PlanEdit("maestro/a.py", "f")], unaffected_sites=[site], forced_callsites=[fc],
    ))
    assert (
        "\n\nForced call sites (signature change in this plan):\n"
        "  - maestro/c.py \u2014 call sites of maestro/a.py::f (remove-parameter)"
    ) in body
    assert body.index("Unaffected sites") < body.index("Forced call sites") < body.index("Acceptance criteria:")
    assert "Forced call sites" not in compose_review_message(replace(_BASE, forced_callsites=[]))


def test_every_forced_callsite_the_hash_binds_is_shown_whole() -> None:
    assert FORCED_CALLSITES_MAX_ITEMS == REVIEW_MSG_MAX_ITEMS
    long_path = "maestro/" + "d" * 150 + ".py"
    forced = [ForcedCallsite(f"{long_path}{i}", "maestro/a.py::f", "rename") for i in range(REVIEW_MSG_MAX_ITEMS)]
    body = compose_review_message(replace(_BASE, forced_callsites=forced))
    for fc in forced:
        assert f"  - {format_forced_callsite(fc)}\n" in f"{body}\n"
