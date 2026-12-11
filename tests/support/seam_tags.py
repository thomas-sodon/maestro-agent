"""Registered caller tags for tests that drive the public SDK seam directly.

The seam resolves every call's effort and tool surface from its caller's
``CALL_POLICIES`` entry unconditionally (proposal 161 step 4), so a test that
calls ``maestro.sdk.query`` / ``create_session`` / ``query_on_session`` must
carry a registered caller. ``SEAM_CALLER`` is a registered tool-free caller in
the default effort tier; ``tag_session`` stamps a hand-built session double the
way ``create_session`` stamps a session it opens, so a ``query_on_session``
turn on that double passes the seam's effort and surface checks.
"""

from __future__ import annotations

from maestro.call_policy import tier_effort
from maestro.sdk import _SESSION_EFFORT_ATTR, _SESSION_SURFACE_ATTR, QueryOptions
from maestro.tool_surface import call_effective_surface

#: A registered, tool-free, default-tier caller the seam tests run as.
SEAM_CALLER = "rejection_classifier"


def tag_session[T](client: T, caller: str = SEAM_CALLER) -> T:
    """Stamp *client* with *caller*'s tier effort and surface; return it."""
    setattr(client, _SESSION_EFFORT_ATTR, tier_effort(caller))
    setattr(
        client,
        _SESSION_SURFACE_ATTR,
        call_effective_surface(caller, QueryOptions(caller=caller)),
    )
    return client
