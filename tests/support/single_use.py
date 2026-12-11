"""Patch the evolution engine's SDK calls with one query-shaped mock.

The evolution-lineage planner callers (``propose_plan``, ``propose_plan_chain``,
``curate_pending_plans``) always run on their own ``single_use_call`` session
(proposal 161 step 4), while the engine's other callers still use the bare
``query``. :func:`patch_evolution_calls` routes both entry points of a module
to one ``AsyncMock`` that receives ``query``-shaped keyword arguments —
``prompt``, ``options`` (carrying the caller, its tier effort and the
per-call ``output_format``), ``system``, ``complete_on`` and the policy's
``phase`` — so a test reads
the call the same way whichever entry point the engine took.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from typing import Any
from unittest.mock import AsyncMock, patch

from maestro.call_policy import CALL_POLICIES, tier_effort
from maestro.sdk import QueryOptions, QueryResult


def single_use_adapter(
    mock_q: AsyncMock,
) -> Callable[..., Any]:
    """Return a ``single_use_call`` stand-in that forwards to *mock_q*."""

    async def _single_use(
        caller: str,
        prompt: str,
        *,
        system: str | None,
        output_format: dict[str, Any] | None = None,
        complete_on: Callable[[Any, str], bool] | None = None,
        stream_idle_timeout_seconds: float | None = None,
        options: QueryOptions | None = None,
    ) -> QueryResult:
        base = options if options is not None else QueryOptions(tools=[])
        call_options = dataclasses.replace(
            base,
            caller=caller,
            effort=tier_effort(caller),
            output_format=output_format,
        )
        kwargs: dict[str, Any] = {
            "prompt": prompt,
            "options": call_options,
            "system": system,
            "complete_on": complete_on,
            "phase": CALL_POLICIES[caller].phase,
        }
        if stream_idle_timeout_seconds is not None:
            kwargs["stream_idle_timeout_seconds"] = stream_idle_timeout_seconds
        result: QueryResult = await mock_q(**kwargs)
        return result

    return _single_use


@contextmanager
def patch_evolution_calls(
    mock_q: AsyncMock | None = None,
    *,
    module: str = "maestro.evolution",
) -> Iterator[AsyncMock]:
    """Route *module*'s ``query`` and ``single_use_call`` to one mock."""
    mock = mock_q if mock_q is not None else AsyncMock()
    with ExitStack() as stack:
        stack.enter_context(patch(f"{module}.query", mock))
        stack.enter_context(
            patch(f"{module}.single_use_call", side_effect=single_use_adapter(mock)),
        )
        yield mock


def single_use_extras(
    mock_q: AsyncMock,
    *modules: str,
) -> dict[str, Callable[..., Any]]:
    """``SDKMock.patch`` *extras* routing each module's ``single_use_call``.

    Defaults to the two evolution modules whose callers run single-use.
    """
    owners = modules or ("maestro.evolution", "maestro.evolution_quality")
    adapter = single_use_adapter(mock_q)
    return {f"{owner}.single_use_call": adapter for owner in owners}
