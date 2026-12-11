"""PR #4784 review pins: the author prompt carries the mined nouns, fenced; a mint has an impact."""

from __future__ import annotations

from maestro.evolution import EvolutionEngine
from maestro.evolution_fuel import GapContextInputs
from maestro.planning.plan_workflow import ConcernFrame, _author_prompt, build_concern_frame
from maestro.taint import FENCE_OPEN
from tests import test_plan_workflow_wiring as wiring
from tests.test_plan_workflow import LONG_BODY
from tests.test_plan_workflow_wiring import GOOD, _fuel

engine = wiring.engine


def test_author_prompt_renders_mined_nouns_inside_a_fence() -> None:
    frame = build_concern_frame(_fuel(body=LONG_BODY), GapContextInputs())
    assert isinstance(frame, ConcernFrame)
    assert frame.symbols
    prompt = _author_prompt(frame)
    tail = prompt.split("Named in the gap", 1)[1]
    assert FENCE_OPEN in tail
    assert f"symbols: {', '.join(frame.symbols)}" in tail


def test_author_prompt_omits_nouns_section_when_none_mined() -> None:
    frame = ConcernFrame(
        issue_number=1, block="B", symbols=(), cli_tokens=(),
        config_keys=(), flags=(), paths=(),
    )
    assert "Named in the gap" not in _author_prompt(frame)


def test_minted_plan_has_expected_impact(engine: EvolutionEngine) -> None:
    fuel = _fuel()
    plan = engine._mint_plan_from_draft(GOOD, fuel)
    assert plan.expected_impact == f"Closes gap issue #{fuel.issue.number}"
