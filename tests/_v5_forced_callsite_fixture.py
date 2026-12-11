"""A trimmed #4828 tree: removing ``fan_out``'s required ``untrusted_input``.

Deleting ``NodeOutcome.untrusted_input`` and ``CriticPass.untrusted_input``
with the required ``untrusted_input`` keyword of ``fan_out`` and
``run_operational_review`` touches five code files: the two callers
``plan_workflow.py`` and ``operational_review_trigger.py`` change only
because those signatures do (the ``taint_owner`` guard forbids defaulting the
parameter, so no staged removal exists). Four extra one-call caller modules
feed the forced-file bound test. Read through ``mem_fs``; nothing touches the
disk.
"""

from __future__ import annotations

from pathlib import Path

from maestro.planning.plan_edits import ForcedCallsite, PlanEdit
from maestro.planning.plan_validity import VirtualTree
from maestro.tree_retrieval import TreeView

ROOT = Path("/fake/v5_forced_callsite")

ENGINE = "maestro/workflows/engine.py"
CRITICS = "maestro/planning/plan_critics.py"
WORKFLOW = "maestro/planning/plan_workflow.py"
OPS = "maestro/workflows/operational_review.py"
TRIGGER = "maestro/loop/operational_review_trigger.py"
#: Two modules whose functions call each other (``a.f`` -> ``b.g`` -> ``a.f``).
MUTUAL_A = "maestro/mutual/a.py"
MUTUAL_B = "maestro/mutual/b.py"

#: The extra one-call ``fan_out`` callers.
EXTRA_CALLERS = tuple(f"maestro/extra/caller_{i}.py" for i in range(4))

FILES: dict[str, str] = {
    ENGINE: (
        "from dataclasses import dataclass\n\n\n"
        "@dataclass\n"
        "class NodeOutcome:\n"
        "    node_id: str\n"
        "    untrusted_input: bool\n\n\n"
        "async def fan_out(nodes, width, *, run, seam, untrusted_input: bool):\n"
        "    return [NodeOutcome(nodes[0], untrusted_input=untrusted_input)]\n"
    ),
    CRITICS: (
        "from dataclasses import dataclass\n\n"
        "from maestro.workflows.engine import fan_out\n\n\n"
        "@dataclass\n"
        "class CriticPass:\n"
        "    verdicts: list\n"
        "    untrusted_input: bool\n\n\n"
        "async def run_plan_critics(nodes, run, seam):\n"
        "    outcomes = await fan_out(nodes, 1, run=run, seam=seam, untrusted_input=True)\n"
        "    return CriticPass(outcomes, untrusted_input=True)\n"
    ),
    WORKFLOW: (
        "from maestro.workflows.engine import fan_out\n\n\n"
        "async def _one_node(node, run, seam):\n"
        "    return await fan_out([node], 1, run=run, seam=seam, untrusted_input=True)\n\n\n"
        "def keep_me():\n"
        "    return 1\n"
    ),
    OPS: (
        "from maestro.workflows.engine import fan_out\n\n\n"
        "async def run_operational_review(inputs, *, seam, run, untrusted_input: bool):\n"
        "    return await fan_out([], 4, run=run, seam=seam, untrusted_input=untrusted_input)\n"
    ),
    TRIGGER: (
        "from maestro.workflows.operational_review import run_operational_review\n\n\n"
        "async def service_banked_review(inputs, seam, run):\n"
        "    return await run_operational_review(inputs, seam=seam, run=run, untrusted_input=False)\n\n\n"
        "async def run_cli_review(inputs, seam, run):\n"
        "    return await run_operational_review(inputs, seam=seam, run=run, untrusted_input=False)\n\n\n"
        "def unrelated():\n"
        "    return 2\n"
    ),
    "maestro/sdk.py": (
        "from dataclasses import dataclass\n\n\n"
        "@dataclass\n"
        "class QueryResult:\n"
        "    response: str = \"\"\n"
        "    untrusted_input: bool = False\n"
    ),
    "maestro/planning/comment_only.py": (
        "# fan_out is mentioned here only in a comment.\n"
        "def fan_out_like():\n"
        "    return 3\n"
    ),
    "maestro/planning/broken.py": "def broken(:\n    fan_out()\n",
    "tests/test_workflow_engine.py": (
        "from maestro.workflows.engine import fan_out\n\n\n"
        "async def test_fan_out_stamps_taint():\n"
        "    outcomes = await fan_out([1], 1, run=None, seam=None, untrusted_input=True)\n"
        "    assert outcomes[0].untrusted_input is True\n"
    ),
    "tests/test_plan_critics.py": (
        "from maestro.planning.plan_critics import run_plan_critics\n\n\n"
        "async def test_critics():\n"
        "    assert (await run_plan_critics([], None, None)).untrusted_input is True\n"
    ),
    "tests/test_plan_workflow.py": (
        "from maestro.planning.plan_workflow import _one_node\n\n\n"
        "async def test_one_node():\n"
        "    assert await _one_node(1, None, None)\n"
    ),
    "tests/test_operational_review.py": (
        "from maestro.workflows.operational_review import run_operational_review\n\n\n"
        "async def test_review():\n"
        "    assert await run_operational_review([], seam=None, run=None, untrusted_input=False) == []\n"
    ),
    "tests/test_operational_review_trigger.py": (
        "from maestro.loop.operational_review_trigger import run_cli_review\n\n\n"
        "async def test_cli():\n"
        "    assert await run_cli_review([], None, None) == []\n"
    ),
    "docs/notes.md": "fan_out notes\n",
    MUTUAL_A: "from maestro.mutual.b import g\n\n\ndef f(x):\n    return g(x)\n",
    MUTUAL_B: "from maestro.mutual.a import f\n\n\ndef g(x):\n    return f(x)\n",
    **{
        path: (
            "from maestro.workflows.engine import fan_out\n\n\n"
            f"async def call_{i}(run, seam):\n"
            "    return await fan_out([], 1, run=run, seam=seam, untrusted_input=True)\n"
        )
        for i, path in enumerate(EXTRA_CALLERS)
    },
}

#: The #4828 plan's edits: five code files plus their tests.
ISSUE_4828_EDITS = (
    PlanEdit(ENGINE, "NodeOutcome.untrusted_input", "delete"),
    PlanEdit(ENGINE, "fan_out", "modify"),
    PlanEdit(CRITICS, "CriticPass.untrusted_input", "delete"),
    PlanEdit(CRITICS, "run_plan_critics", "modify"),
    PlanEdit(OPS, "run_operational_review", "modify"),
    PlanEdit(WORKFLOW, "_one_node", "modify"),
    PlanEdit(TRIGGER, "service_banked_review", "modify"),
    PlanEdit(TRIGGER, "run_cli_review", "modify"),
    PlanEdit("tests/test_workflow_engine.py", "test_fan_out_stamps_taint", "modify"),
    PlanEdit("tests/test_plan_critics.py", "test_critics", "modify"),
    PlanEdit("tests/test_plan_workflow.py", "test_one_node", "modify"),
    PlanEdit("tests/test_operational_review.py", "test_review", "modify"),
    PlanEdit("tests/test_operational_review_trigger.py", "test_cli", "modify"),
)
#: The two caller files the signature changes force.
ISSUE_4828_FORCED = (
    ForcedCallsite(WORKFLOW, f"{ENGINE}::fan_out", "remove-parameter"),
    ForcedCallsite(TRIGGER, f"{OPS}::run_operational_review", "remove-parameter"),
)


def build_tree(mem_fs: dict[str, str]) -> VirtualTree:
    """Seed *mem_fs* with :data:`FILES` and return the tree over them."""
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    return VirtualTree(TreeView(ROOT, frozenset(FILES)))
