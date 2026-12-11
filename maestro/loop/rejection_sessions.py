"""Session the rejection phase runs on.

Rejection learning makes one SDK call per plan — the cheap rejection
classifier — so every plan in a batch shares one ``effort="low"`` session; no
self-model update follows it (proposal 169 Step 8).

Both rejection arms in :mod:`maestro.agent` (the merged-check block and the
``process_rejected_plans`` phase) open the same session with the same
teardown, so the open/disconnect shape lives here rather than being
duplicated at each call site.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from maestro.sdk import QueryOptions, create_session, disconnect_session

if TYPE_CHECKING:  # pragma: no cover - typing only
    from maestro.providers.base import Session

logger = logging.getLogger(__name__)

CLASSIFIER_CALLER = "rejection_session"


@asynccontextmanager
async def rejection_sessions(
    *,
    enabled: bool,
    identity: Callable[[], str],
) -> AsyncIterator[Session | None]:
    """Yield the classifier session for the phase.

    When *enabled* is ``False`` it is ``None`` — the documented
    ``enable_session_reuse=False`` path, where the classifier takes its
    one-shot ``query()`` arm — and no connect cost is paid: *identity* is a
    callable so the system prompt is not even built in that case.

    Teardown is best-effort and debug-logged: the phase's own result is
    already recorded by the time the session is closed, so a disconnect
    failure must not mask it.
    """
    classifier: Session | None = None
    try:
        if enabled:
            classifier = await create_session(
                system=identity(),
                options=QueryOptions(
                    effort="low",
                    tools=[],
                    caller=CLASSIFIER_CALLER,
                ),
                phase="rejection",
            )
        yield classifier
    finally:
        if classifier is not None:
            try:
                await disconnect_session(classifier)
            except Exception:
                logger.debug(
                    "%s disconnect failed", CLASSIFIER_CALLER, exc_info=True,
                )
