"""The planner and critic system framing owner (proposal 162 step 2).

Loop and evolution-lineage calls carry the static identity slab after
``OBJECTIVE_PROMPT``. The planner and critic callers named in
:data:`PLANNER_FRAMED_CALLERS` carry ``OBJECTIVE_PROMPT`` alone, with no identity slab, so the plan they mint is
framed by the objective rather than by who is minting it.

Pure: imports only prompt constants, so it stays inside the workflow import
purity fence.
"""

from maestro.prompts import plan_critic
from maestro.prompts.defaults import OBJECTIVE_PROMPT

PLANNER_FRAMED_CALLERS: frozenset[str] = frozenset(
    {"propose_plan", "propose_plan_chain", "plan_author"}
) | frozenset(lens.caller for lens in plan_critic.CRITIC_LENSES)


def planner_system(caller: str) -> str:
    """Return the system prompt for a planner-framed *caller*.

    Raises ``ValueError`` for any caller outside :data:`PLANNER_FRAMED_CALLERS`,
    so a caller that keeps its identity context cannot borrow this framing.
    """
    if caller not in PLANNER_FRAMED_CALLERS:
        raise ValueError(f"caller {caller!r} is not planner-framed")
    return OBJECTIVE_PROMPT
