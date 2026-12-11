"""Per-caller filesystem setting sources, the sole owner (proposal 162 step 3).

``QueryOptions.setting_sources`` decides which filesystem settings the
``claude`` CLI loads for a call: ``None`` keeps the CLI default (user, project
and local), ``[]`` is isolation (no CLAUDE.md, no settings files), and
``"project"`` is the source that carries CLAUDE.md. Every registered caller
declares its sources here, and the SDK seam stamps them through
:func:`resolve_setting_sources`; no call site sets the field itself
(AST-enforced in ``tests/test_setting_sources.py``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from maestro.providers.base import Capabilities
    from maestro.sdk import QueryOptions

PROJECT_SOURCES: tuple[str, ...] = ("project",)
NO_SOURCES: tuple[str, ...] = ()

CALLER_SETTING_SOURCES: Mapping[str, tuple[str, ...]] = MappingProxyType({
    # Repo-mutating callers: their sessions edit the tree under CLAUDE.md.
    "implementation_session": PROJECT_SOURCES,
    "implement_plan": PROJECT_SOURCES,
    "auto_fix": PROJECT_SOURCES,
    "self_review": PROJECT_SOURCES,
    "execute_step": PROJECT_SOURCES,
    # Authors and critics/curators keep CLAUDE.md (umbrella D12).
    "propose_plan": PROJECT_SOURCES,
    "propose_plan_chain": PROJECT_SOURCES,
    "plan_author": PROJECT_SOURCES,
    "plan_critic_needed": PROJECT_SOURCES,
    "plan_critic_premise": PROJECT_SOURCES,
    "plan_critic_mechanism": PROJECT_SOURCES,
    "curate_pending_plans": PROJECT_SOURCES,
    # Repo-reasoning callers.
    "planner": PROJECT_SOURCES,
    "replan": PROJECT_SOURCES,
    "replan_for_scope": PROJECT_SOURCES,
    "run_session": PROJECT_SOURCES,
    "rejection_classifier": PROJECT_SOURCES,
    "rejection_session": PROJECT_SOURCES,
    "respond_to_messages": PROJECT_SOURCES,
    "respond_session": PROJECT_SOURCES,
    "evolution_session": PROJECT_SOURCES,
    "curate_session": PROJECT_SOURCES,
    "ops_review_lens": PROJECT_SOURCES,
    "ops_review_synth": PROJECT_SOURCES,
    # Probes: fixed prompt, no model content read (isolation proof).
    "startup_probe": NO_SOURCES,
    "rate_limit_idle_probe": NO_SOURCES,
    "warning_hold_probe": NO_SOURCES,
    "smoke_probe": NO_SOURCES,
})


def resolve_setting_sources(
    options: QueryOptions, capabilities: Capabilities,
) -> QueryOptions:
    """Return *options* with the caller's declared sources stamped.

    A provider whose ``capabilities.setting_sources`` is not exactly ``True``
    gets ``None`` (its default sources). A caller with no declaration raises
    ``ValueError`` naming it. Any caller-supplied value is overwritten.
    """
    caller = options.caller
    if caller is None or caller not in CALLER_SETTING_SOURCES:
        raise ValueError(
            f"setting_sources: caller {caller!r} declares no setting_sources "
            "in CALLER_SETTING_SOURCES"
        )
    declared = CALLER_SETTING_SOURCES[caller]
    honoured = capabilities.setting_sources is True
    return replace(
        options, setting_sources=list(declared) if honoured else None,
    )
