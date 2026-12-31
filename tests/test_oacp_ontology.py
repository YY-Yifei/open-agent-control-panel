"""OACP's own ontology (oacp.ttl): read by its own pipeline, reconciled with its code.

What is pinned here is what "the panel verifies itself" has to mean:

* ``oacp.ttl`` parses through ``parse_rdf`` / ``normalize_owl`` with no warnings —
  the reader that reads an agent's ontology reads the panel's own one cleanly;
* every code fact it claims (tiers, the 45 declarations and their tiers, the
  policy → tier map, the source formats, the two engines) is compared against
  the constant the code actually runs on, and a mismatch is **reported**;
* on a host whose DL resolves, the classification check runs too, and on one
  where it does not the report says which check was skipped and why.
"""

from __future__ import annotations

import json

import pytest

from oacp import cli
from oacp.ontology import selfcheck as selfcheck_mod


def _no_dl(engine: str) -> dict:
    """engine_available() for a host without a JVM."""
    if engine in ("rl", "owlrl"):
        return {"ok": True, "engine": "owlrl", "version": "test"}
    return {"ok": False, "engine": "hermit", "version": "", "reason": "no java (test)"}


def _dl_ok(engine: str) -> dict:
    """engine_available() for a host that can run DL."""
    if engine in ("rl", "owlrl"):
        return {"ok": True, "engine": "owlrl", "version": "test"}
    return {"ok": True, "engine": "hermit", "version": "test"}


def _dl_result(types: list[list[str]]) -> dict:
    """A DL result in the shape reason_dl() returns, with the given inferred types."""
    return {
        "engine": "hermit",
        "engineVersion": "test",
        "consistent": True,
        "unsatisfiable": [],
        "conflicts": [],
        "counts": {
            "triples": 1,
            "inferredTriples": len(types),
            "inferredTypes": len(types),
            "inferredHierarchy": 0,
            "inferredSameAs": None,
        },
        "inferred": {"hierarchy": [], "types": types, "sameAs": None},
        "durationMs": 1,
        "skipped": "",
        "truncated": False,
    }


def _dl_types_for(facts: dict) -> list[list[str]]:
    """The inferred types a correct DL run yields: every declaration in its tier class."""
    return [
        [name, selfcheck_mod._TIER_CLASS[tier]]
        for name, tier in facts["declarations"].items()
    ]


def _catalog_text() -> str:
    return selfcheck_mod.CATALOG_PATH.read_text(encoding="utf-8")


def test_the_panel_reads_its_own_ontology_with_no_warnings(monkeypatch) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    report = selfcheck_mod.self_check(engine="rl")

    assert report["parse"]["warnings"] == []
    assert report["ok"] is True
    assert report["reasoning"]["resolved"] == "rl"
    assert report["reasoning"]["consistent"] is True
    assert report["reasoning"]["skipped"] == ""

    # 11 classes, 3 slots, 45 declarations (panel 37 + ontology page 8)
    # + 4 tiers + 4 policies + 2 reasoners + 3 formats.
    assert report["ontology"]["classes"] == 11
    assert report["ontology"]["slots"] == 3
    assert report["ontology"]["individuals"] == 58

    ids = [check["id"] for check in report["checks"]]
    assert ids == ["parse", "reason", "tiers", "declarations", "policies", "formats", "engines"]
    assert all(check["ok"] for check in report["checks"])
    assert any("DL classification check skipped" in note for note in report["notes"])


def test_the_declarations_check_names_the_tier_split(monkeypatch) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    report = selfcheck_mod.self_check(engine="rl")
    check = next(item for item in report["checks"] if item["id"] == "declarations")
    assert "45 declarations match catalog.js" in check["detail"]
    assert "read 37" in check["detail"] and "delegate 1" in check["detail"]


def test_dl_classification_passes_when_every_declaration_is_classified(monkeypatch) -> None:
    facts = selfcheck_mod.catalog_facts()
    monkeypatch.setattr(selfcheck_mod, "engine_available", _dl_ok)
    monkeypatch.setattr(
        selfcheck_mod, "reason_dl", lambda *a, **k: _dl_result(_dl_types_for(facts))
    )

    report = selfcheck_mod.self_check(engine="dl")

    assert report["ok"] is True
    assert report["reasoning"]["resolved"] == "dl"
    check = next(item for item in report["checks"] if item["id"] == "classification")
    assert check["ok"] is True
    assert check["detail"] == "DL classified all 45 declarations into their tier class"
    assert report["notes"] == []


def test_a_declaration_dl_does_not_classify_is_reported_as_drift(monkeypatch) -> None:
    facts = selfcheck_mod.catalog_facts()
    types = _dl_types_for(facts)
    dropped = types.pop(0)
    monkeypatch.setattr(selfcheck_mod, "engine_available", _dl_ok)
    monkeypatch.setattr(selfcheck_mod, "reason_dl", lambda *a, **k: _dl_result(types))

    report = selfcheck_mod.self_check(engine="dl")

    assert report["ok"] is False
    check = next(item for item in report["checks"] if item["id"] == "classification")
    assert check["ok"] is False
    assert dropped[0] in check["detail"]


def test_a_catalog_that_drifted_is_reported_not_repaired(monkeypatch) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    text = _catalog_text()
    mutated = text.replace('name: "ui_theme"', 'name: "ui_theme_v2"')
    assert mutated != text

    report = selfcheck_mod.self_check(engine="rl", catalog_text=mutated)

    assert report["ok"] is False
    check = next(item for item in report["checks"] if item["id"] == "declarations")
    assert check["ok"] is False
    assert "ui_theme" in check["detail"]
    assert "ui_theme_v2" in check["detail"]
    # Neither side was repaired: the shipped ontology still says ui_theme.
    assert "oacp:ui_theme " in selfcheck_mod.ontology_text()


def test_a_changed_tier_in_the_catalog_is_reported_as_a_tier_mismatch(monkeypatch) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    text = _catalog_text()
    anchor = text.index('name: "ui_theme"')
    start = text.rindex("tier: TIER_READ", 0, anchor)
    mutated = text[:start] + "tier: TIER_ACT" + text[start + len("tier: TIER_READ") :]

    report = selfcheck_mod.self_check(engine="rl", catalog_text=mutated)

    check = next(item for item in report["checks"] if item["id"] == "declarations")
    assert check["ok"] is False
    assert "tier mismatch" in check["detail"]
    assert "ui_theme" in check["detail"]


def test_an_unreadable_catalog_fails_its_check_instead_of_crashing(monkeypatch) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    report = selfcheck_mod.self_check(engine="rl", catalog_text="// nothing here")

    assert report["ok"] is False
    check = next(item for item in report["checks"] if item["id"] == "catalog")
    assert check["ok"] is False
    assert "catalog.js" in check["detail"]
    # The ontology's own checks still ran and still passed.
    assert any(item["id"] == "formats" and item["ok"] for item in report["checks"])


def test_the_checks_read_forms_of_the_ontology_not_the_source_text(monkeypatch) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    report = selfcheck_mod.self_check(engine="rl")
    checks = {item["id"]: item for item in report["checks"]}
    assert checks["formats"]["ok"] is True
    assert "linkml" in checks["formats"]["detail"]
    assert checks["engines"]["ok"] is True
    assert "owlrl" in checks["engines"]["detail"] and "hermit" in checks["engines"]["detail"]
    assert checks["policies"]["detail"].startswith("4 policies")


def test_an_unknown_engine_raises(monkeypatch) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    with pytest.raises(ValueError):
        selfcheck_mod.self_check(engine="bogus")


def test_the_cli_prints_json_and_exits_zero_when_everything_matches(monkeypatch, capsys) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)

    code = cli.main(["selfcheck", "--engine", "rl", "--json"])

    payload = json.loads(capsys.readouterr().out)
    assert code == 0
    assert payload["ok"] is True
    assert payload["reasoning"]["resolved"] == "rl"


def test_the_cli_exits_nonzero_and_marks_the_failed_check(monkeypatch, capsys) -> None:
    monkeypatch.setattr(selfcheck_mod, "engine_available", _no_dl)
    mutated = _catalog_text().replace('name: "ui_theme"', 'name: "ui_theme_v2"')
    report = selfcheck_mod.self_check(engine="rl", catalog_text=mutated)
    monkeypatch.setattr(selfcheck_mod, "self_check", lambda **kwargs: report)

    code = cli.main(["selfcheck", "--engine", "rl"])

    out = capsys.readouterr().out
    assert code == 1
    assert "[FAIL] declarations" in out
    assert "ui_theme" in out
