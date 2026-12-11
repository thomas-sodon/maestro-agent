"""Tests proving the identity prompt is the static ``IDENTITY_SLAB``.

- TestStaticIdentitySlab: the identity prompt is the static ``IDENTITY_SLAB``
"""

from __future__ import annotations

from pathlib import Path

from maestro.consciousness import Consciousness
from maestro.journal import Journal
from maestro.prompts.defaults import IDENTITY_SLAB

FAKE_DIR = Path("/fake/template_emergence")


def _make_consciousness() -> Consciousness:
    return Consciousness(FAKE_DIR)


def _make_journal() -> Journal:
    return Journal(FAKE_DIR)


# ---------------------------------------------------------------------------
# TestStaticIdentitySlab — the identity prompt is static operator text
# ---------------------------------------------------------------------------


class TestStaticIdentitySlab:
    """Since proposal 170 the identity prompt is the static ``IDENTITY_SLAB``:
    no self-model list is formatted into it, so no template can emerge there."""

    def test_header_is_identity_slab_and_no_stage(
        self, mem_fs: dict[str, str],
    ) -> None:
        c = _make_consciousness()
        prompt = c.get_identity_prompt()
        assert prompt.splitlines()[0] == IDENTITY_SLAB.splitlines()[0]
        assert "stage=" not in prompt
