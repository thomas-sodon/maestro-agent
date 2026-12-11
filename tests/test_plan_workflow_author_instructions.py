"""AUTHOR_INSTRUCTIONS states the shapes the mint validators enforce (PR #4784 review)."""

import re
from typing import Any

import jsonschema
import pytest

from maestro.planning.plan_workflow import (
    _DISCLAIM_BULLET,
    AUTHOR_INSTRUCTIONS,
    AUTHOR_OUTPUT_FORMAT,
    AUTHOR_PROPOSAL_OUTPUT_FORMAT,
    MINT_DRAFT_STR_MAX_CHARS,
    NO_PLAN_REASON_MAX_CHARS,
    SWEEP_HEADING,
    UNAFFECTED_REASON_MAX_CHARS,
    UNAFFECTED_SITES_MAX_ITEMS,
    author_instructions,
    author_output_format,
)
from maestro.types import ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS


def test_existing_owner_asks_for_path_symbol_form() -> None:
    assert '"<path>::<symbol>"' in AUTHOR_INSTRUCTIONS


def test_scope_pairing_rule_is_stated() -> None:
    assert "tests/test_<stem>.py" in AUTHOR_INSTRUCTIONS


def test_instructions_state_criterion_limit() -> None:
    assert f"at most\n  {ACCEPTANCE_CRITERIA_ITEM_MAX_CHARS} characters" in AUTHOR_INSTRUCTIONS
    assert "{" + "ACCEPTANCE" not in AUTHOR_INSTRUCTIONS


def test_delete_mode_rule_is_stated() -> None:
    assert 'removing a symbol is its own "delete" edit naming that symbol' in AUTHOR_INSTRUCTIONS
    assert "every file that references a deleted symbol" in AUTHOR_INSTRUCTIONS


def test_uncreated_verify_ref_needs_create_edit_is_stated() -> None:
    assert "needs a \"create\" edit naming that test" in AUTHOR_INSTRUCTIONS


def test_modify_pins_tests_rule_is_stated() -> None:
    assert "changing a symbol's behaviour or signature also edits each test and doc" in AUTHOR_INSTRUCTIONS
    assert "name each such test as its own edit" in AUTHOR_INSTRUCTIONS


def test_verify_ref_listed_once_rule_is_stated() -> None:
    assert "List each verify_ref once" in AUTHOR_INSTRUCTIONS


def test_whole_file_edit_covers_every_test_is_stated() -> None:
    assert "edit the whole file with no symbol, which covers\n  every test in it" in AUTHOR_INSTRUCTIONS


def test_sweep_heading_states_whole_file_edit_covers_sites() -> None:
    assert "an edit naming a file with no symbol covers every site in that file" in SWEEP_HEADING


LONG_REASON = "r" * 459


def _schemas() -> list[dict[str, Any]]:
    return [
        AUTHOR_OUTPUT_FORMAT["schema"],
        AUTHOR_PROPOSAL_OUTPUT_FORMAT["schema"],
        author_output_format(proposal=True, disclaim=True)["schema"],
    ]


def test_long_no_plan_reason_validates_against_author_schemas() -> None:
    for schema in _schemas():
        jsonschema.validate({"decision": "no_plan", "no_plan_reason": LONG_REASON}, schema)


def test_no_plan_reason_over_its_bound_is_refused() -> None:
    reply = {"decision": "no_plan", "no_plan_reason": "r" * (NO_PLAN_REASON_MAX_CHARS + 1)}
    for schema in _schemas():
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(reply, schema)


def test_instructions_state_no_plan_reason_limit() -> None:
    assert f"no_plan_reason is at most {NO_PLAN_REASON_MAX_CHARS} characters" in AUTHOR_INSTRUCTIONS


def _bounds(node: object) -> set[int]:
    found: set[int] = set()
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("maxLength", "maxItems"):
                found.add(value)
            else:
                found |= _bounds(value)
    elif isinstance(node, list):
        for item in node:
            found |= _bounds(item)
    return found


@pytest.mark.parametrize(("proposal", "disclaim"), [
    (False, False), (False, True), (True, False), (True, True),
])
def test_every_schema_bound_is_stated(proposal: bool, disclaim: bool) -> None:
    text = author_instructions(proposal=proposal, disclaim=disclaim)
    bounds = _bounds(author_output_format(proposal=proposal, disclaim=disclaim))
    missing = sorted(n for n in bounds if re.search(rf"(?<!\d){n}(?!\d)", text) is None)
    assert missing == []
    assert re.search(r"\{[A-Z]", text) is None


def test_disclaim_bullet_states_its_own_bounds() -> None:
    text = " ".join(_DISCLAIM_BULLET.split())
    assert f"At most {UNAFFECTED_SITES_MAX_ITEMS} sites" in text
    assert f"each path and site at most {MINT_DRAFT_STR_MAX_CHARS} characters" in text
    assert f"each reason at most {UNAFFECTED_REASON_MAX_CHARS} characters" in text
