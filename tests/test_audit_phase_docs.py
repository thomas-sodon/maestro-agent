"""Guard: audit-phase prose matches its fail-loud behaviour (issue #4225).

``audit_self_model`` lets every exception propagate to ``run_loop``'s crash
boundary (pinned by ``test_audit_phase_exception_propagates``), yet two docs and
the method docstring once promised a WARNING-logging catch that kept ``dream``
running. These tests keep that swallow from being re-documented.
"""

from __future__ import annotations

import ast

from tests.test_module_doc_coverage import _MAESTRO_ROOT, _REPO_ROOT

_DOCS = ("docs/loop-lifecycle.md", "docs/self-evolution.md")
_STALE_DOC_PHRASES = ("caught locally", "`dream` still runs")


def _audit_docstring() -> str:
    source = (_MAESTRO_ROOT / "loop" / "self_audit.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "audit_self_model":
            return ast.get_docstring(node) or ""
    return ""


def test_audit_phase_docs_do_not_promise_a_swallow() -> None:
    for rel in _DOCS:
        text = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        for phrase in _STALE_DOC_PHRASES:
            assert phrase not in text, f"{rel}: {phrase!r}"
        assert "rule bug logs `WARNING`" not in text
        assert "propagates to `run_loop`'s crash boundary" in text


def test_audit_self_model_docstring_names_crash_boundary() -> None:
    doc = _audit_docstring()
    assert doc != ""
    assert "phase-level guard" not in doc
    assert "cannot strand the loop" not in doc
    assert "propagate" in doc
    assert "crash" in doc


