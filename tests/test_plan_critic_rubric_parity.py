"""Byte-parity and ownership pins for the plan-critic rubric (proposal 166).

``maestro/prompts/plan_critic.py`` is the single owner of the K1-K3 rubric;
``.claude/commands/review-plan.md`` embeds its ``render_block()`` between
sentinels. These tests fail the moment the doc and the owner disagree, and pin
that the plural ``/review-plans`` command stays retired. Static text and pure
function calls only.
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import pytest

from maestro.prompts import plan_critic
from maestro.prompts.plan_critic import (
    CRITIC_LENSES,
    REJECTION_CLASSES,
    VALIDITY_ANCHOR,
    VERDICTS,
    render_block,
    render_markdown,
    rubric_digest,
)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_COMMANDS = _REPO_ROOT / ".claude" / "commands"
_REVIEW_PLAN = _COMMANDS / "review-plan.md"
_OPEN = re.compile(r"^<!-- plan_critic:rubric v=\S+ sha=\S+ -->\n", re.MULTILINE)
_CLOSE = "<!-- /plan_critic:rubric -->"


def _doc() -> str:
    return _REVIEW_PLAN.read_text(encoding="utf-8")


def test_review_plan_block_matches_render_markdown() -> None:
    doc = _doc()
    opening = _OPEN.search(doc)
    assert opening is not None
    body = doc[opening.end() : doc.index(_CLOSE, opening.end())]
    assert body == render_markdown(), f"Regenerate the block:\n{render_block()}"


def test_sentinel_carries_current_version_and_digest() -> None:
    doc = _doc()
    openings = _OPEN.findall(doc)
    assert len(openings) == 1
    assert openings[0] == render_block().splitlines(keepends=True)[0]
    assert doc.count(_CLOSE) == 1


def test_render_markdown_is_deterministic() -> None:
    first = render_markdown()
    assert first == render_markdown()
    assert first.endswith("\n")


def test_critic_lenses_are_k1_to_k3() -> None:
    assert tuple(lens.key for lens in CRITIC_LENSES) == ("K1", "K2", "K3")
    assert tuple(lens.caller for lens in CRITIC_LENSES) == (
        "plan_critic_needed",
        "plan_critic_premise",
        "plan_critic_mechanism",
    )
    codes = [code for lens in CRITIC_LENSES for code in lens.classes]
    assert sorted(codes) == sorted(c.code for c in REJECTION_CLASSES)
    assert all(lens.criterion == "V8" for lens in CRITIC_LENSES)


def test_rendering_names_every_lens_class_and_verdict() -> None:
    text = render_markdown()
    tokens = [lens.key for lens in CRITIC_LENSES]
    tokens += [lens.caller for lens in CRITIC_LENSES]
    tokens += [f"**{c.code} — " for c in REJECTION_CLASSES]
    tokens += [f"**{v.name}**" for v in VERDICTS]
    missing = [token for token in tokens if token not in text]
    assert missing == []


def test_digest_changes_with_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    before = rubric_digest()
    altered = (replace(CRITIC_LENSES[0], trigger="sometimes"), *CRITIC_LENSES[1:])
    monkeypatch.setattr(plan_critic, "CRITIC_LENSES", altered)
    assert rubric_digest() != before


def test_validity_anchor_resolves() -> None:
    doc = (_REPO_ROOT / VALIDITY_ANCHOR[0]).read_text(encoding="utf-8")
    assert VALIDITY_ANCHOR[1] in doc.splitlines()


def test_plan_command_cites_validity_anchor() -> None:
    doc = (_COMMANDS / "plan.md").read_text(encoding="utf-8")
    assert VALIDITY_ANCHOR[0] in doc
    assert "V1\u2013V9" in doc


def test_review_plans_command_retired() -> None:
    assert not (_COMMANDS / "review-plans.md").exists()
    offenders = [
        doc.name
        for doc in sorted(_COMMANDS.glob("*.md"))
        if "/review-plans" in doc.read_text(encoding="utf-8")
    ]
    assert offenders == []


@pytest.mark.parametrize(
    "symbol", ["detect_restatement", "reflect()", "expected_stage_impact", "p.stage"]
)
def test_review_plan_cites_no_retired_symbols(symbol: str) -> None:
    assert symbol not in _doc()
