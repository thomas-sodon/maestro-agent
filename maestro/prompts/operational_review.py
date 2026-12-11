"""Prompt literals and output envelopes for the ``operational_review`` workflow.

Four lens templates (:data:`LENS_PROMPTS`) read the $0 evidence pack, one
:data:`SYNTH_PROMPT` folds the surviving lens findings, and the two
``json_schema`` envelopes (:data:`LENS_OUTPUT_FORMAT`,
:data:`SYNTH_OUTPUT_FORMAT`) constrain every node's reply to findings that cite
figure ids. Imports only :mod:`maestro.taint`.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from maestro.taint import UNTRUSTED_DATA_RULE

#: Load-bearing caps on what one node reply may carry into the synth prompt;
#: ``parse_findings`` enforces both and the schemas below mirror them.
MAX_FINDINGS_PER_NODE = 5
MAX_FINDING_CHARS = 300
#: Cap on ``figure_ids`` and on ``derived.operands`` per finding.
MAX_FIGURE_IDS_PER_FINDING = 8

_FINDING_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "text": {"type": "string", "maxLength": MAX_FINDING_CHARS},
        "figure_ids": {
            "type": "array", "items": {"type": "string"},
            "maxItems": MAX_FIGURE_IDS_PER_FINDING,
        },
        "derived": {
            "anyOf": [
                {"type": "null"},
                {
                    "type": "object",
                    "properties": {
                        "op": {
                            "type": "string",
                            "description": (
                                "One of ratio, sum, difference, percent. ratio and "
                                "percent over [a, ..., z] mean (a + ... + y) / z "
                                "(x100 for percent); difference means a - b; sum adds all."
                            ),
                        },
                        "operands": {
                            "type": "array", "items": {"type": "string"},
                            "description": (
                                "Cited figure ids; for ratio and percent the last "
                                "operand is the denominator, the rest sum to the numerator."
                            ),
                            "maxItems": MAX_FIGURE_IDS_PER_FINDING,
                        },
                        "value": {"type": "number"},
                    },
                    "required": ["op", "operands", "value"],
                },
            ],
        },
    },
    "required": ["text", "figure_ids", "derived"],
}

#: Envelope for every lens node: a list of findings.
LENS_OUTPUT_FORMAT: dict[str, object] = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {"findings": {
            "type": "array", "items": _FINDING_SCHEMA, "maxItems": MAX_FINDINGS_PER_NODE,
        }},
        "required": ["findings"],
    },
}

#: Envelope for the synth node: the same finding shape, folded.
SYNTH_OUTPUT_FORMAT: dict[str, object] = {
    "type": "json_schema",
    "schema": {
        "type": "object",
        "properties": {"findings": {
            "type": "array", "items": _FINDING_SCHEMA, "maxItems": MAX_FINDINGS_PER_NODE,
        }},
        "required": ["findings"],
    },
}

_FINDING_RULES = (
    "Rules:\n"
    "- Every number you write must be a figure value from the pack, cited by its "
    "id in figure_ids, or a derived value whose op is one of ratio, sum, "
    "difference, percent over cited figure ids.\n"
    "- Name a PR only as PR N; a branch head or date is allowed only quoted "
    "exactly as the pack shows it.\n"
    "- ratio and percent over operands [a, ..., z] mean (a + ... + y) / z; "
    "difference means a - b; sum adds all operands.\n"
    "- Cite the id of every figure whose number you write, including call "
    "counts and the window.* figures for the window: state it in iterations, "
    "priced calls and uptime hours, never in days, and say so when the pack "
    "says the window is mostly downtime.\n"
    "- A finding carries at most one derived value, so state at most one "
    "computed number (the numerator sum of a ratio or percent may also be stated).\n"
    "- Do not restate a USD amount or a count as a percentage unless that "
    "percentage is the derived value.\n"
    "- A number no figure shows (such as a count of pack lines) is uncited.\n"
    "- A finding with an uncited number is discarded.\n"
    f"- Return at most {MAX_FINDINGS_PER_NODE} findings, each one sentence of at "
    f"most {MAX_FINDING_CHARS} characters.\n"
)

_LENS_HEAD = (
    "You are reviewing how Maestro spends its effort, from the evidence pack "
    "below. Every figure carries an id in square brackets.\n\n"
)

#: Lens id -> template; ``{pack}`` is the rendered evidence pack.
LENS_PROMPTS: Mapping[str, str] = MappingProxyType({
    "spend_vs_outcome": (
        _LENS_HEAD
        + "Lens: spend versus outcome. Where is the money going, and what did "
        "each spend line buy in shipped versions and fired deeds?\n\n"
        + _FINDING_RULES + "\n{pack}\n"
    ),
    "impact": (
        _LENS_HEAD
        + "Lens: impact. Which shipped versions changed what "
        "the operator gets, and which measured problems remain?\n\n"
        + _FINDING_RULES + "\n{pack}\n"
    ),
    "stuck_work": (
        _LENS_HEAD
        + "Lens: stuck work. The owed acts are the pr-owed-act reading: the "
        "strict open-PR listing minus the settled-verdicts ledger. Which work "
        "is stuck, and on whom?\n\n"
        + _FINDING_RULES + "\n{pack}\n"
    ),
    "inward_drift": (
        _LENS_HEAD
        + "Lens: inward drift. Estimate the share of spend and shipped versions "
        "aimed at Maestro's own machinery rather than at the operator's work.\n\n"
        + _FINDING_RULES + "\n{pack}\n"
    ),
})

#: Synth template; ``{pack}`` is the evidence pack, ``{findings}`` the
#: re-fenced lens findings.
SYNTH_PROMPT = (
    "Fold the lens findings below into one short operational report for the "
    "operator: the few findings that matter most, deduplicated.\n\n"
    + _FINDING_RULES
    + UNTRUSTED_DATA_RULE + "\n\n"
    "Evidence pack:\n{pack}\n\nLens findings:\n{findings}\n"
)
