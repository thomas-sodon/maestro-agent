"""The yielded-slot owned prune records one deed per firing prune event."""

from __future__ import annotations

from unittest.mock import patch


def test_preempt_owned_prune_records_deed(make_agent):  # type: ignore[no-untyped-def]
    """A firing owned prune records exactly one OWNED_PRUNE deed.

    The prune swept redundant ``pending_review`` plans (each a
    ``mark_plan_obsolete`` that recorded a re-read ``obsolete`` status), so the
    fire site records one deed for the prune event — ``pr_number`` None, since a
    prune ends no single PR.
    """
    from maestro import deed_ledger

    agent = make_agent()
    with patch.object(agent.memory, "sweep_clustered_pending_plans",
                      return_value=["p1"]) as clustered, \
         patch.object(agent.memory, "sweep_restatement_pending_plans",
                      return_value=["p2"]) as restated:
        agent._preempt_yielded_slot_with_owned_prune()

    assert clustered.call_args.kwargs["lever_attempts"] is agent.lever_attempts
    assert restated.call_args.kwargs["lever_attempts"] is agent.lever_attempts
    deeds = deed_ledger.recent_deeds(agent.config.memory_dir, n=10)
    assert len(deeds) == 1
    assert deeds[0].deed_type == deed_ledger.DeedType.OWNED_PRUNE.value
    assert deeds[0].pr_number is None


def test_preempt_empty_prune_records_no_deed(make_agent):  # type: ignore[no-untyped-def]
    """An empty sweep is the no-op branch — the yielded slot was spent on an
    owned attempt but nothing was pruned, so no deed is recorded."""
    from maestro import deed_ledger

    agent = make_agent()
    with patch.object(agent.memory, "sweep_clustered_pending_plans",
                      return_value=[]), \
         patch.object(agent.memory, "sweep_restatement_pending_plans",
                      return_value=[]):
        agent._preempt_yielded_slot_with_owned_prune()

    assert deed_ledger.count_deeds(agent.config.memory_dir) == 0
