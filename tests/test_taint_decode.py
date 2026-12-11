"""``taint.decode_untrusted_json`` — the one door reading a fenced value back."""

from __future__ import annotations

import pytest

from maestro.taint import decode_untrusted_json, mark_untrusted


def test_round_trips_a_fenced_workflow_node_json_value() -> None:
    fenced = mark_untrusted("workflow_node", "lens.impact", '{"findings": [1, 2]}')
    assert decode_untrusted_json(fenced) == {"findings": [1, 2]}


def test_malformed_json_raises_value_error() -> None:
    fenced = mark_untrusted("workflow_node", "lens.impact", "not json {")
    with pytest.raises(ValueError, match="is not JSON"):
        decode_untrusted_json(fenced)


def test_non_untrusted_argument_raises_value_error() -> None:
    with pytest.raises(ValueError, match="expected UntrustedText"):
        decode_untrusted_json('{"a": 1}')  # type: ignore[arg-type]
