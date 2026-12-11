"""`/review-plan --base <url>` must not treat the URL as a plan id."""

from pathlib import Path

_DOC = Path(__file__).resolve().parent.parent / ".claude" / "commands" / "review-plan.md"


def test_base_consumes_its_url_token() -> None:
    text = _DOC.read_text(encoding="utf-8")
    assert "`--base` consumes the following token as its URL" in text


def test_argument_rule_excludes_base_value_from_plan_ids() -> None:
    text = _DOC.read_text(encoding="utf-8")
    assert "every other non-flag token is a plan id" in text
    assert "(every non-flag token is a plan id" not in text
