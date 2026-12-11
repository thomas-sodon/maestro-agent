"""The ``plan_ledger`` taint kind and the public ref predicate (proposal 164)."""

from __future__ import annotations

from pathlib import Path

from maestro import taint
from maestro.taint import UNTRUSTED_SOURCES, UntrustedText, is_untrusted_ref, mark_untrusted


def test_plan_ledger_registered() -> None:
    assert {"gap_issue", "workflow_node", "plan_ledger"} <= UNTRUSTED_SOURCES


def test_mark_plan_ledger() -> None:
    assert isinstance(mark_untrusted("plan_ledger", "3f2a9c1b7d4e", "x"), UntrustedText)


def test_is_untrusted_ref() -> None:
    assert is_untrusted_ref("3f2a9c1b7d4e") is True
    assert is_untrusted_ref("bad id!") is False
    assert is_untrusted_ref("") is False
    assert is_untrusted_ref("a" * 81) is False


def test_source_comment_names_owner() -> None:
    assert "plan_ledger_search" in Path(taint.__file__).read_text(encoding="utf-8")
