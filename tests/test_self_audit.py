"""Tests for ``maestro.loop.self_audit`` — the self-audit sweep carved out of
``MaestroAgent._audit_self_model`` (proposal 147).

The sweep's rule-by-rule behaviour stays covered by the existing audit tests,
which reach it through the agent delegator; these pin the module's own entry
point and the delegator's forwarding.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from maestro import audit_checks
from maestro.loop import self_audit

# Explicit rule-name → dispatch-seam map. Each registered rule must have a
# live dispatch in ``maestro/loop/self_audit.py``; this map names *how* each
# reaches the sweep so a name scan cannot make the test tautological. The
# seam string is the exact source fragment that invokes the rule in
# ``self_audit.py`` (an ``audit_self_model`` call-site), except
# ``check_owned_act_drought`` which is reached indirectly through the agent
# helper ``_owned_act_drought_findings``.
_RULE_DISPATCH_SEAM: dict[str, str] = {
    # Dispatched directly in audit_self_model via the audit_checks module.
    "check_evolution_impact_reviews": "audit_checks.check_evolution_impact_reviews(",
    "check_banked_owned_act_reperformance": (
        "audit_checks.check_banked_owned_act_reperformance("
    ),
    # Dispatched in audit_self_model via the phantom-cure module.
    "check_orphaned_cure": "audit_checks_phantom.check_orphaned_cure(",
    "check_reconcile_near_miss": "audit_checks_phantom.check_reconcile_near_miss(",
    "green_ready_handoff_prs": "audit_checks_phantom.green_ready_handoff_prs(",
    # Reached through the agent helper, not a bare module call.
    "check_owned_act_drought": "agent._owned_act_drought_findings(",
}


def test_every_registered_rule_has_dispatch() -> None:
    """Every registered audit rule maps to a live dispatch seam.

    The authoritative registry (``_registered_audit_checks``) must match the
    explicit rule→seam map exactly — no rule is registered yet never
    dispatched (the dead ``check_construction_dominance`` state), and no map
    entry names a rule the registry dropped. Each seam fragment must appear
    in the ``self_audit`` module source so the dispatch is real, not asserted.

    Reads the committed ``self_audit.py`` directly; reading a source file
    needs no ``mem_fs`` and no mocks.
    """
    registered = {
        fn.__name__
        for fn in audit_checks._registered_audit_checks(owned_act_drought_enabled=True)
    }
    assert registered == set(_RULE_DISPATCH_SEAM), (
        "registry drifted from the explicit rule→dispatch-seam map"
    )

    source = (
        Path(self_audit.__file__).read_text(encoding="utf-8")
    )
    for rule, seam in _RULE_DISPATCH_SEAM.items():
        assert seam in source, f"no live dispatch seam for registered rule {rule!r}"


def _silence_git_audit_rules(agent) -> None:  # type: ignore[no-untyped-def]
    """Disable the git-keyed rules so the sweep needs no VCS or host."""
    agent.config.audit_impact_review_enabled = False
    agent.config.orphaned_cure_enabled = False
    agent.config.green_ready_handoff_enabled = False


@pytest.mark.asyncio
async def test_audit_self_model_persists_audit_result(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """A zero-finding sweep still persists one ``AuditResult`` for the cycle."""
    agent = make_agent()
    _silence_git_audit_rules(agent)

    await self_audit.audit_self_model(agent, iteration=7)

    results = agent.memory._audit_history.load_all()[-5:]
    assert len(results) == 1
    assert results[0].iteration == 7
    assert results[0].findings == []


@pytest.mark.asyncio
async def test_agent_audit_self_model_delegates_to_module(
    make_agent, mem_fs,  # type: ignore[no-untyped-def]
) -> None:
    """``MaestroAgent._audit_self_model`` forwards ``(self, iteration)``."""
    agent = make_agent()
    fake = AsyncMock(return_value=None)

    with patch("maestro.loop.self_audit.audit_self_model", fake):
        await agent._audit_self_model(iteration=3)

    fake.assert_awaited_once_with(agent, 3)
