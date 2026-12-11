"""Flag-act keys of an M3 draft are mined beyond its title (proposal 164)."""

from __future__ import annotations

from maestro.planning import plan_lineage as pl

FLAG = "refutable_standdown_enabled"


def test_paraphrased_title_still_keys_flag_from_criteria() -> None:
    draft = {
        "title": "Graduate the refutation release",
        "edits": [{"path": "maestro.toml", "symbol": FLAG, "mode": "modify"}],
        "acceptance_criteria": [{"text": f"Promote `{FLAG}` to true", "verify_ref": "t"}],
    }
    keys = pl.keys_of_draft(draft, issue_number=None)
    assert f"flag:{FLAG}:flip" in keys


def test_out_of_scope_and_malformed_entries() -> None:
    draft = {
        "title": 7,
        "acceptance_criteria": ["not a mapping", {"text": 3}, f"Disable {FLAG}"],
        "out_of_scope": [f"Delete the {FLAG} flag", None],
    }
    keys = pl.keys_of_draft(draft, issue_number=None)
    assert keys == {f"flag:{FLAG}:rollback"}


def test_non_list_criteria_and_scope_yield_nothing() -> None:
    draft = {"acceptance_criteria": "x", "out_of_scope": "y"}
    assert pl.keys_of_draft(draft, issue_number=None) == frozenset()


def test_out_of_scope_flag_act_is_not_keyed() -> None:
    draft = {"title": "Harden the release", "out_of_scope": [f"Enabling {FLAG} (a later step)"]}
    assert pl.keys_of_draft(draft, issue_number=None) == frozenset()


def test_negated_criteria_key_nothing() -> None:
    for text in (f"Does not enable {FLAG}", f"{FLAG} stays disabled in production"):
        draft = {"acceptance_criteria": [{"text": text}]}
        assert pl.keys_of_draft(draft, issue_number=None) == frozenset()


def test_negation_in_a_sibling_subclause_keeps_the_flip() -> None:
    for text in (
        f"Enable {FLAG}, which keeps stale stand-downs from latching",
        f"Graduate {FLAG} so the remediation lane no longer stalls",
        f"Flip {FLAG} on so the loop doesn't re-lap",
    ):
        assert pl._flag_keys([text]) == {f"flag:{FLAG}:flip"}


def test_negation_bound_to_the_flag_subclause_still_disclaims() -> None:
    for text in (
        f"Does not enable {FLAG}, which a later step owns",
        f"{FLAG} stays disabled, so nothing flips",
        f"Never flip {FLAG}",
    ):
        assert pl._flag_keys([text]) == set()
