"""Declarative per-caller SDK call policy (proposal 139).

``CALL_POLICIES`` maps every live ``caller`` tag that reaches
``QueryOptions`` / ``query`` / ``query_on_session`` to the policy that call
declares for itself: effort, named tool surface (a
:class:`~maestro.tool_surface.ToolSurface` — required, no "default toolbelt"),
provider phase and session scope.
Effort is the caller's declared tier (``EFFORT_TIERS``), never whatever a
persistent session's opener chose. ``SINGLE_USE`` callers declare their
own tool surface and provider phase, which :func:`single_use_call`
applies to the session it opens for each call.

:func:`single_use_call` runs one ``SINGLE_USE`` caller on a session opened
for that call alone; the evolution-lineage callers always route through it
(proposal 139), so slot B is no longer opened for evolve or curate.
``tests/test_call_policy.py`` keeps the registry complete against the tree.
It refuses an action-gated phase (``tool_surface.action_gated_phases()``) unless the caller
supplies per-call ``options`` carrying the plan's #2280 action-gate hooks, so a
hook-less session there can never bypass the Bash gate.

Two declarations sit beside the registry (proposal 140): ``EFFORT_TIERS`` —
the named effort tiers (review ``high``, planning and refinement ``medium``,
everything else ``low``) the SDK seam resolves every call's effort to,
unconditionally — and ``SESSION_LINEAGES`` — each shared-session opener and the callers whose turns
run on it, so the tests can assert every lineage agrees on one tier effort
and one :func:`~maestro.tool_surface.effective_surface` (proposal 142).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from maestro.prompts.defaults import select_objective_prompt
from maestro.sdk import (
    QueryOptions,
    QueryResult,
    create_session,
    disconnect_session,
    query_on_session,
)
from maestro.tool_surface import (
    PLANNING_READ_ONLY,
    REPO_MUTATING,
    TOOL_FREE,
    TREE_READ_ONLY,
    ToolSurface,
    action_gated_phases,
    effective_surface,
)


class SessionScope(StrEnum):
    """Whether a caller owns a fresh session or rides a shared one."""

    SINGLE_USE = "single_use"
    SHARED = "shared"


@dataclass(frozen=True)
class CallPolicy:
    """One caller's declared execution policy.

    ``effort=None`` means "provider default" (the call passes no effort), not
    "unknown". ``surface`` is the caller's declared named tool surface;
    :func:`single_use_call` enforces a tool-free one, and the SDK seam derives
    every call's ``tools`` from it (proposal 142). Each caller's filesystem
    setting sources are declared in
    ``maestro/setting_sources.py::CALLER_SETTING_SOURCES``, completeness pinned
    by ``tests/test_setting_sources.py``.
    """

    effort: str | None
    surface: ToolSurface
    phase: str | None
    scope: SessionScope


_SINGLE = SessionScope.SINGLE_USE
_SHARED = SessionScope.SHARED

CALL_POLICIES: Mapping[str, CallPolicy] = MappingProxyType({
    # Evolution lineage — single-use scope.
    "propose_plan": CallPolicy("medium", TREE_READ_ONLY, "evolution", _SINGLE),
    "propose_plan_chain": CallPolicy("medium", TREE_READ_ONLY, "evolution", _SINGLE),
    "plan_author": CallPolicy("medium", TREE_READ_ONLY, "evolution", _SINGLE),
    "curate_pending_plans": CallPolicy("medium", TREE_READ_ONLY, "evolution", _SINGLE),
    # Plan critics K1-K3 (proposal 166) — single-use workflow nodes.
    "plan_critic_needed": CallPolicy("medium", PLANNING_READ_ONLY, "evolution", _SINGLE),
    "plan_critic_premise": CallPolicy("high", PLANNING_READ_ONLY, "evolution", _SINGLE),
    "plan_critic_mechanism": CallPolicy("high", PLANNING_READ_ONLY, "evolution", _SINGLE),
    # Workflow nodes — single-use scope.
    "ops_review_lens": CallPolicy("low", TOOL_FREE, None, _SINGLE),
    "ops_review_synth": CallPolicy("low", TOOL_FREE, None, _SINGLE),
    # Shared-session calls.
    "respond_to_messages": CallPolicy("low", TOOL_FREE, "messages", _SHARED),
    "planner": CallPolicy("medium", TOOL_FREE, None, _SHARED),
    "replan": CallPolicy("medium", TOOL_FREE, None, _SHARED),
    "replan_for_scope": CallPolicy("low", TOOL_FREE, None, _SHARED),
    "execute_step": CallPolicy(None, REPO_MUTATING, "run_task", _SHARED),
    "implement_plan": CallPolicy(None, REPO_MUTATING, "implementation", _SHARED),
    "self_review": CallPolicy("high", REPO_MUTATING, "implementation", _SINGLE),
    "auto_fix": CallPolicy("high", REPO_MUTATING, "implementation", _SHARED),
    "rejection_classifier": CallPolicy("low", TOOL_FREE, None, _SHARED),
    "startup_probe": CallPolicy("low", TOOL_FREE, "startup_probe", _SHARED),
    "rate_limit_idle_probe": CallPolicy("low", TOOL_FREE, None, _SHARED),
    "warning_hold_probe": CallPolicy("low", TOOL_FREE, None, _SHARED),
    "smoke_probe": CallPolicy("low", TOOL_FREE, None, _SHARED),
    # Session openers.
    "evolution_session": CallPolicy("low", TOOL_FREE, "evolution", _SHARED),
    "curate_session": CallPolicy("low", TOOL_FREE, "evolution", _SHARED),
    "implementation_session": CallPolicy(
        "high", REPO_MUTATING, "implementation", _SHARED,
    ),
    "run_session": CallPolicy("medium", TOOL_FREE, "run_task", _SHARED),
    "rejection_session": CallPolicy("low", TOOL_FREE, "rejection", _SHARED),
    "respond_session": CallPolicy("low", TOOL_FREE, "messages", _SHARED),
})


class EffortTier(StrEnum):
    """A named effort tier; :data:`TIER_EFFORT` maps each to its effort."""

    REVIEW = "review"
    PLANNING = "planning"
    REFINEMENT = "refinement"
    DEFAULT = "default"


TIER_EFFORT: Mapping[EffortTier, str] = MappingProxyType({
    EffortTier.REVIEW: "high",
    EffortTier.PLANNING: "medium",
    EffortTier.REFINEMENT: "medium",
    EffortTier.DEFAULT: "low",
})

#: Members of the non-default tiers; every other registered caller is DEFAULT.
EFFORT_TIERS: Mapping[EffortTier, frozenset[str]] = MappingProxyType({
    EffortTier.REVIEW: frozenset({
        "self_review", "plan_critic_premise", "plan_critic_mechanism",
    }),
    EffortTier.PLANNING: frozenset({
        "propose_plan", "propose_plan_chain", "plan_author", "plan_critic_needed",
    }),
    EffortTier.REFINEMENT: frozenset({
        "curate_pending_plans", "replan_for_scope",
    }),
})

#: Shared-session opener tag → callers whose ``query_on_session`` turns run on
#: that session in production. Invariant: every member runs at its opener's
#: effort (a turn cannot change the effort its session was opened with), so
#: each member's tier effort must equal the opener's. ``evolution_session`` and
#: ``curate_session`` carry no lineage — every caller riding them is
#: ``SINGLE_USE``.
SESSION_LINEAGES: Mapping[str, frozenset[str]] = MappingProxyType({
    "implementation_session": frozenset({"implement_plan", "auto_fix"}),
    "run_session": frozenset({"planner", "replan"}),
    "rejection_session": frozenset({"rejection_classifier"}),
    "execute_step": frozenset({"execute_step"}),
    "respond_session": frozenset({"respond_to_messages"}),
    "smoke_probe": frozenset({"smoke_probe"}),
})


def tier_of(caller: str) -> EffortTier:
    """Return *caller*'s effort tier; ``KeyError`` for an unregistered tag."""
    if caller not in CALL_POLICIES:
        raise KeyError(caller)
    for tier, members in EFFORT_TIERS.items():
        if caller in members:
            return tier
    return EffortTier.DEFAULT


def tier_effort(caller: str) -> str:
    """Return the effort *caller*'s tier stands for."""
    return TIER_EFFORT[tier_of(caller)]


def evolution_slot_system(system: str) -> str:
    """Prefix *system* with the objective framing an evolution call carries.

    Every evolution-lineage caller *outside the planner and critics* runs on
    its own single-use session, and that session's system carries the
    objective prompt (``select_objective_prompt``) ahead of the identity slab,
    the same framing every other loop session carries. The planner and critics
    use ``planning.framing.planner_system`` instead: ``OBJECTIVE_PROMPT`` with
    no slab.
    """
    return f"{select_objective_prompt()}\n\n{system}"


async def single_use_call(
    caller: str,
    prompt: str,
    *,
    system: str | None,
    output_format: dict[str, Any] | None = None,
    complete_on: Callable[[Any, str], bool] | None = None,
    stream_idle_timeout_seconds: float | None = None,
    options: QueryOptions | None = None,
) -> QueryResult:
    """Run *caller* on a session opened for this one call, then tear it down.

    The session is created with *caller*'s registered policy (effort, tools,
    phase), receives exactly one ``query_on_session`` turn, and
    is disconnected in ``finally``. The planner callers pass
    ``planner_system(caller)`` as *system*. ``output_format`` is per call because it is
    fixed at session creation and some callers vary it. *options* carries the
    per-call fields a static registry cannot declare (tools, MCP servers,
    ``cwd``, model, betas, hooks); effort, caller and phase stay the
    registry's, and a tool-free policy surface (``tools=[]``) and the
    *output_format* argument silently replace ``options.tools`` /
    ``options.output_format``. Raises ``KeyError`` for an unregistered caller and
    ``ValueError`` for a ``SHARED`` one, for *options* whose ``effort`` or
    ``caller`` disagrees with the policy, or for an action-gated phase without
    ``options.hooks`` — all before any session opens. A disconnect failure
    propagates (fail loud).
    """
    policy = CALL_POLICIES[caller]
    if policy.scope is not SessionScope.SINGLE_USE:
        raise ValueError(f"caller {caller!r} is not single-use")
    if options is not None:
        if options.effort is not None and options.effort != policy.effort:
            raise ValueError(
                f"caller {caller!r} options effort {options.effort!r} "
                f"disagrees with policy effort {policy.effort!r}"
            )
        if options.caller is not None and options.caller != caller:
            raise ValueError(
                f"options caller {options.caller!r} disagrees with {caller!r}"
            )
    if policy.phase in action_gated_phases() and (
        options is None or options.hooks is None
    ):
        raise ValueError(
            f"caller {caller!r} runs in action-gated phase {policy.phase!r} "
            "without action-gate hooks"
        )
    # Only a tool-free surface is enforced here; a built-in-bearing one (the
    # REPO_MUTATING ``self_review``) keeps its caller's ``options.tools``, which
    # the seam derives from the surface (proposal 142).
    surface = effective_surface(caller, grounded=False)
    tools: list[str] | None = None if surface.builtins else []
    if options is None:
        session_options = QueryOptions(
            effort=policy.effort,
            tools=tools,
            output_format=output_format,
            caller=caller,
        )
    else:
        session_options = dataclasses.replace(
            options,
            effort=policy.effort,
            output_format=output_format,
            caller=caller,
        )
        if tools is not None:
            session_options.tools = tools
    session = await create_session(
        system=system, options=session_options, phase=policy.phase,
    )
    try:
        return await query_on_session(
            session,
            prompt,
            caller=caller,
            complete_on=complete_on,
            stream_idle_timeout_seconds=stream_idle_timeout_seconds,
        )
    finally:
        await disconnect_session(session)
