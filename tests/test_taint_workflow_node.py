"""``workflow_node`` is a registered taint source (proposal 161 step 1)."""

from __future__ import annotations

import pytest

from maestro.taint import FENCE_OPEN, UNTRUSTED_SOURCES, mark_untrusted


def test_workflow_node_source_registered() -> None:
    assert "workflow_node" in UNTRUSTED_SOURCES


def test_workflow_node_text_is_fenced() -> None:
    text = mark_untrusted("workflow_node", "node-1", "model output")
    rendered = str(text)
    assert rendered.startswith(f"{FENCE_OPEN} source=workflow_node ref=node-1>>>")
    assert "model output" in rendered


def test_unregistered_source_still_refused() -> None:
    with pytest.raises(ValueError, match="unregistered"):
        mark_untrusted("workflow_nodes", "node-1", "x")
