"""The mint schema's verify_ref cap keeps a ref whole in the review notice."""
from __future__ import annotations

from maestro.plan_review_message import REVIEW_MSG_ITEM_CHARS, VERIFY_REF_MAX_CHARS
from maestro.planning.plan_workflow import AUTHOR_OUTPUT_FORMAT


def test_schema_caps_verify_ref_at_notice_bound() -> None:
    criteria = AUTHOR_OUTPUT_FORMAT["schema"]["properties"]["acceptance_criteria"]
    ref = criteria["items"]["properties"]["verify_ref"]
    assert ref["maxLength"] == VERIFY_REF_MAX_CHARS


def test_max_ref_suffix_fits_item() -> None:
    suffix = f" (verify: {'x' * VERIFY_REF_MAX_CHARS})"
    assert len(suffix) < REVIEW_MSG_ITEM_CHARS
