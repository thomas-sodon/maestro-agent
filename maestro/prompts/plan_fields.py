"""Plan-field prompt fragments and their ``output_format`` schema properties.

Appended by :class:`maestro.evolution.EvolutionEngine` only on the branch whose
flag or input asks for the field, so every other prompt and schema stays
byte-identical; kept here so ``evolution.py`` stays under its shrink-only size
pin.
"""

from __future__ import annotations

from typing import Any, get_args

from maestro import plan_grounding

#: Prompt fragment appended to :meth:`EvolutionEngine.propose_plan` when
#: ``[loop] plan_grounding_enabled`` is on (proposal 114). Instructs the model to
#: attach a closed ``grounding`` probe for a plan premised on a concrete defect
#: (``DEFECT_PRESENT``) or a behavior that does not yet exist at a named site
#: (``BEHAVIOR_ABSENT``) so
#: :meth:`EvolutionEngine.submit_for_review` can confirm the premise against a
#: fresh reading of the tree before a human approval is spent. *Appended* (not
#: interpolated) so the flag-off prompt stays byte-identical to today; begins
#: with a blank-line gap of its own.
_PLAN_GROUNDING_PROMPT = """

PLAN-PREMISE GROUNDING: If this plan's premise is a checkable fact about the
tree, attach a "grounding" probe so it can be confirmed against a fresh reading
of the code before it reaches review. Use it in exactly four cases:
- The plan proposes to BUILD a named new mechanism (a gate, sensor, actuator,
  function, or class) — set {"kind": "BEHAVIOR_ABSENT", "locator": "<the path,
  relative to the repo root, of an EXISTING file the behavior would live in>",
  "expectation": "<a short literal substring that would already be present in that
  file if the behavior were implemented>"}. The premise is that nothing at this
  site already does this; if the witness is already there, the mechanism already
  ships (under whatever name) and the plan is a duplicate. Both fields are
  required, and the locator must be a file that exists today — a probe naming a
  file that cannot be read is discarded unevaluated, not treated as a pass.
  Use this for every BUILD plan: the name you intend to create is absent by
  construction, so checking the name proves nothing.
- Use SYMBOL_ABSENT only when the plan names an EXISTING symbol it intends to
  create-or-redefine (you believe it is gone, or you want it to fail if it is
  not) — set {"kind": "SYMBOL_ABSENT", "locator": "<the exact symbol name>",
  "expectation": ""}. The premise is that the symbol does not yet exist; if it is
  already defined, the plan is a duplicate.
- The plan proposes to FIX a concrete defect in one named file — set {"kind":
  "DEFECT_PRESENT", "locator": "<the file path>", "expectation": "<a short
  literal substring that must be present in that file for the defect to exist>"}.
- The plan proposes to FIX a ruff lint error in one named file — set {"kind":
  "LINT_PRESENT", "locator": "<the file path>", "expectation": "<the ruff rule
  code, e.g. RUF036>"}. The premise is that ruff reports that rule on that file;
  if ruff runs clean, the lint error is hallucinated.
Omit "grounding" (or set it null) for open-ended feature work whose premise is
not a single checkable symbol/needle/rule. Add it as a top-level "grounding" key
in the JSON reply."""

#: The optional ``grounding`` JSON-schema property added to
#: :meth:`EvolutionEngine.propose_plan`'s ``output_format`` only when grounding
#: is active (proposal 114), so the flag-off schema is byte-identical. A closed
#: ``kind`` enum plus a required ``locator``; ``expectation`` is optional (unused
#: by ``SYMBOL_ABSENT``). Nullable so the model can decline a probe for
#: open-ended work.
_GROUNDING_SCHEMA_PROPERTY: dict[str, Any] = {
    "type": ["object", "null"],
    "properties": {
        "kind": {
            "type": "string",
            "enum": list(get_args(plan_grounding.GroundingKind)),
        },
        "locator": {"type": "string"},
        "expectation": {"type": "string"},
    },
    "required": ["kind", "locator"],
}
