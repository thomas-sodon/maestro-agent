"""A trimmed copy of the #4828 tree: deleting ``NodeOutcome.untrusted_input``.

Each file keeps only the lines that name ``untrusted_input`` (and what they
need to parse), so the V4 reference check sees the same mix of the real field
and its same-named neighbours — ``QueryResult.untrusted_input``, the
``fan_out`` / ``run_operational_review`` keyword parameters, the
``mark_untrusted`` / ``derive_taint`` parameters, the guard text and the
live-test fixtures — that refused plan d80ed3a29da8 with 14 unlisted
references. Read through ``mem_fs``; nothing touches the disk.
"""

from __future__ import annotations

from pathlib import Path

from maestro.planning.plan_edits import PlanEdit
from maestro.planning.plan_validity import VirtualTree
from maestro.tree_retrieval import TreeView

ROOT = Path("/fake/v4_untrusted")
WORD = "untrusted_input"

FILES: dict[str, str] = {
    "maestro/workflows/engine.py": (
        "from dataclasses import dataclass\n\n"
        "from maestro.sdk import QueryResult\n"
        "from maestro.taint import derive_taint\n\n\n"
        "@dataclass\n"
        "class NodeOutcome:\n"
        "    node_id: str\n"
        "    untrusted_input: bool\n\n\n"
        "async def fan_out(nodes, width, *, run, seam, untrusted_input: bool):\n"
        "    result: QueryResult = await seam.call(nodes[0])\n"
        "    taint = derive_taint(result.untrusted_input, untrusted_input)\n"
        "    return [NodeOutcome(nodes[0], untrusted_input=taint)]\n"
    ),
    "maestro/sdk.py": (
        "from dataclasses import dataclass\n\n\n"
        "@dataclass\n"
        "class QueryResult:\n"
        "    response: str = \"\"\n"
        "    untrusted_input: bool = False\n"
    ),
    "maestro/taint.py": (
        "def mark_untrusted(source, provenance, text, *, untrusted_input=True):\n"
        "    return text\n\n\n"
        "def derive_taint(seam_flag, untrusted_input):\n"
        "    return seam_flag or untrusted_input\n"
    ),
    "maestro/planning/plan_critics.py": (
        "from maestro.workflows.engine import fan_out\n\n\n"
        "async def run_critics(nodes, run, seam):\n"
        "    outcomes = await fan_out(nodes, 1, run=run, seam=seam, untrusted_input=True)\n"
        "    return any(o.untrusted_input for o in outcomes)\n"
    ),
    "maestro/workflows/operational_review.py": (
        "from maestro.workflows.engine import fan_out\n\n\n"
        "async def run_operational_review(inputs, *, seam, run, post, untrusted_input=True):\n"
        "    return await fan_out([], 4, run=run, seam=seam, untrusted_input=untrusted_input)\n"
    ),
    "maestro/loop/operational_review_trigger.py": (
        "from maestro.workflows.operational_review import run_operational_review\n\n\n"
        "async def trigger(inputs, seam, run, post):\n"
        "    return await run_operational_review(\n"
        "        inputs, seam=seam, run=run, post=post, untrusted_input=True,\n"
        "    )\n"
    ),
    "tests/live/scenario_pack.py": (
        "from maestro.sdk import QueryResult\n\n"
        "FIXTURE = QueryResult(response=\"x\", untrusted_input=True)  # a seam stamp\n"
    ),
    "tests/structural_guards.py": (
        "#: The keyword every fan_out caller passes explicitly.\n"
        "_UNTRUSTED_FLAG = \"untrusted_input\"\n\n\n"
        "def _detect(node):\n"
        "    if getattr(node, \"arg\", None) == _UNTRUSTED_FLAG:\n"
        "        return \"untrusted_input parameter defaulted\"\n"
        "    return None\n"
    ),
    "tests/support/workflow_seam_fake.py": (
        "from maestro.sdk import QueryResult\n\n\n"
        "def seam_result(text, *, tainted=False):\n"
        "    \"\"\"Build a seam result; *tainted* sets the seam-stamped ``untrusted_input``.\"\"\"\n"
        "    out = QueryResult(response=text)\n"
        "    out.untrusted_input = tainted\n"
        "    return out\n"
    ),
    "tests/test_sdk_taint_seam.py": (
        "from maestro.sdk import QueryResult\n\n\n"
        "def test_default_is_clean():\n"
        "    assert QueryResult(response=\"x\").untrusted_input is False\n\n\n"
        "def test_unrelated():\n"
        "    assert QueryResult(response=\"x\").response == \"x\"\n"
    ),
    "tests/test_workflow_engine.py": (
        "from maestro.workflows.engine import fan_out\n\n\n"
        "async def test_fan_out_stamps_taint():\n"
        "    outcomes = await fan_out([1], 1, run=None, seam=None, untrusted_input=True)\n"
        "    # QueryResult.untrusted_input is the seam's stamp, not this field.\n"
        "    assert outcomes[0].untrusted_input is True\n"
    ),
}

DELETE_FIELD = PlanEdit("maestro/workflows/engine.py", "NodeOutcome.untrusted_input", "delete")
#: The real references the s1 slice must edit.
REAL_EDITS = (
    DELETE_FIELD,
    PlanEdit("maestro/workflows/engine.py", "fan_out", "modify"),
    PlanEdit("maestro/planning/plan_critics.py", "run_critics", "modify"),
    PlanEdit("tests/test_workflow_engine.py", "test_fan_out_stamps_taint", "modify"),
)


def build_tree(mem_fs: dict[str, str]) -> VirtualTree:
    """Seed *mem_fs* with :data:`FILES` and return the tree over them."""
    for rel, text in FILES.items():
        mem_fs[str(ROOT / rel)] = text
    return VirtualTree(TreeView(ROOT, frozenset(FILES)))
