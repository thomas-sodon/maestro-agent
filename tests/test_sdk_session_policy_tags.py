"""The seam reads a session's policy tags from its slots when it has no ``__dict__``.

``create_session`` stamps the tier effort and tool surface a session was opened
with; ``query_on_session`` refuses a turn whose caller disagrees. Since the
checks became unconditional (proposal 161 step 4), a slotted session that
carries the tags must pass and one that lacks them must be refused, while an
auto-vivifying ``MagicMock`` double still reads as untagged.
"""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from maestro import sdk
from maestro.sdk import QueryResult
from tests.support.seam_tags import SEAM_CALLER, tag_session


class _SlottedTagged:
    __slots__ = (
        "_maestro_policy_effort", "_maestro_policy_surface",
        "_maestro_provider", "_maestro_untrusted_input",
    )


class _SlottedBare:
    __slots__ = ("_maestro_provider", "_maestro_untrusted_input")


@pytest.fixture
def provider() -> Iterator[MagicMock]:
    mock = MagicMock()
    mock.query_on_session = AsyncMock(return_value=QueryResult(response="turn"))
    with patch("maestro.providers.registry.get_active_provider", return_value=mock):
        yield mock


@pytest.mark.asyncio
async def test_slotted_session_with_tags_passes(provider: MagicMock) -> None:
    session = tag_session(_SlottedTagged())
    result = await sdk.query_on_session(session, "p", caller=SEAM_CALLER)  # type: ignore[arg-type]
    assert result.response == "turn"
    provider.query_on_session.assert_awaited_once()


@pytest.mark.asyncio
async def test_slotted_session_without_tags_is_refused(provider: MagicMock) -> None:
    with pytest.raises(ValueError, match="no surface tag"):
        await sdk.query_on_session(_SlottedBare(), "p", caller=SEAM_CALLER)  # type: ignore[arg-type]
    provider.query_on_session.assert_not_called()


@pytest.mark.asyncio
async def test_untagged_mock_session_is_refused(provider: MagicMock) -> None:
    with pytest.raises(ValueError, match="no surface tag"):
        await sdk.query_on_session(MagicMock(), "p", caller=SEAM_CALLER)
    provider.query_on_session.assert_not_called()


@pytest.mark.asyncio
async def test_slotted_session_at_another_tier_is_refused(provider: MagicMock) -> None:
    session = tag_session(_SlottedTagged(), caller="propose_plan")
    with pytest.raises(ValueError, match="call_policy"):
        await sdk.query_on_session(session, "p", caller=SEAM_CALLER)  # type: ignore[arg-type]
    provider.query_on_session.assert_not_called()
