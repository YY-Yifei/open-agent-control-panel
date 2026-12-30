"""OACP's own ontology — read, reasoned, and reconciled against the code.

``oacp.ttl`` states what this control panel is, in the same vocabulary the panel
reads from an agent: the four tiers, the four deployment policies, the 37
declarations the assistant may call, the two reasoners and the three ontology
source formats.

:func:`self_check` reads that document through the panel's own pipeline
(``parse_rdf`` → ``normalize_owl`` → ``reason_dl`` / ``reason_rl``) and compares
what the ontology says against the constants the code actually runs on
(``catalog.js``, ``adp.card.ONTOLOGY_FORMATS``, ``reason.RL_ENGINE`` /
``DL_ENGINE``).

Nothing here writes: a disagreement is *reported* as a failed check with the
names of what drifted, never repaired on either side. Fixing the ontology or
fixing the code is a decision for a person; a check that quietly edited one of
them would hide exactly the drift it exists to show.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from ..adp.card import ONTOLOGY_FORMATS
from .parse import normalize_owl
from .rdf import parse_rdf, to_graph
from .reason import (
    DL_ENGINE,
    RL_ENGINE,
    engine_available,
    reason_dl,
    reason_rl,
    resolve_engine,
)

ONTOLOGY_IRI = "https://github.com/YY-Yifei/open-agent-control-panel/ontology/oacp.ttl"
ONTOLOGY_PATH = Path(__file__).with_name("oacp.ttl")
CATALOG_PATH = Path(__file__).resolve().parent.parent / "web" / "agent" / "catalog.js"

#: The DL-only class per tier: ``Declaration ⊓ hasTier.{tier}`` (see oacp.ttl).
_TIER_CLASS = {"read": "ReadDeclaration", "act": "ActDeclaration", "destroy": "DestroyDeclaration", "delegate": "DelegateDeclaration"}


def ontology_text() -> str:
    """The shipped ``oacp.ttl`` verbatim."""
    return ONTOLOGY_PATH.read_text(encoding="utf-8")


def catalog_facts(text: str | None = None) -> dict[str, Any]:
    """What catalog.js actually ships: declarations (name → tier) and policies.

    The tier sits on the *outer* object (``{ tier: TIER_READ, declaration: {
    name: "ui_theme" } }``), so the source is split on ``tier: TIER_`` and the
    name is read from inside its own block — splitting on ``name:`` instead
    would pair a declaration with the next one's tier.

    Raises:
        ValueError: the catalog no longer has the shape this reader knows.
    """
    source = text if text is not None else CATALOG_PATH.read_text(encoding="utf-8")
    declarations: dict[str, str] = {}
    for block in source.split("tier: TIER_")[1:]:
        # A trailing `tier: TIER_` leaves an empty block; it must read as "no
        # declaration here", not IndexError.
        token = block.split(None, 1)[0] if block.strip() else ""
        tier = token.split(",")[0].strip().lower()
        match = re.search(r'name:\s*"([^"]+)"', block)
        if match and tier:
            declarations[match.group(1)] = tier
    if not declarations:
        raise ValueError("catalog.js: no `tier: TIER_…` declarations found")

    match = re.search(r"POLICY_TIERS\s*=\s*Object\.freeze\(\s*\{(.*?)\}\s*\)", source, re.S)
    if not match:
        raise ValueError("catalog.js: POLICY_TIERS not found")
    policies: dict[str, list[str]] = {}
    for name, body in re.findall(r"(\w+)\s*:\s*\[([^\]]*)\]", match.group(1)):
        policies[name] = re.findall(r'"([^"]+)"', body)
    if not policies:
        raise ValueError("catalog.js: POLICY_TIERS has no entries")
    return {"declarations": declarations, "policies": policies}


def _individuals_of(model: dict[str, Any], class_name: str) -> list[dict[str, Any]]:
    """Every individual the document types with ``class_name`` (asserted only)."""
    return [
        item
        for item in model.get("individuals") or []
        if class_name in (item.get("classes") or [])
    ]


def _values(individual: dict[str, Any], slot: str) -> list[str]:
    """The values an individual states for one slot, in document order."""
    for field in individual.get("fields") or []:
        if field.get("slot") == slot:
            return [str(value) for value in field.get("values") or []]
    return []


def _names(items: Any, limit: int = 6) -> str:
    """A short, sorted listing — enough to see the drift, not the whole catalog."""
    ordered = sorted(str(item) for item in items)
    shown = ", ".join(ordered[:limit])
    rest = len(ordered) - limit
    return shown + (f" … +{rest} more" if rest > 0 else "")


def _detail_diff(expected: Any, actual: Any) -> str:
    """One readable line for a set comparison: what is missing, what is extra."""
    missing = sorted(set(actual) - set(expected))
    extra = sorted(set(expected) - set(actual))
    parts = []
    if missing:
        parts.append(f"missing: {_names(missing)}")
    if extra:
        parts.append(f"extra: {_names(extra)}")
    return "; ".join(parts)


def self_check(*, engine: str = "auto", catalog_text: str | None = None) -> dict[str, Any]:
    """Read oacp.ttl through the panel's own pipeline and reconcile it with the code.

    Args:
        engine: ``auto`` (DL when the host can run it, else RL — the panel's own
            default), ``rl`` or ``dl``. An explicit ``dl`` on a host without DL
            raises rather than substituting RL, exactly as the API does.
        catalog_text: catalog source to reconcile against; defaults to the
            shipped catalog.js (tests pass a mutated copy to see drift reported).

    Returns:
        ``{ok, ontology, parse, reasoning, checks, notes}`` — ``ok`` is True only
        when every check passed. Each check is ``{id, ok, detail}``.

    Raises:
        LookupError: an explicit engine that cannot run on this host.
        ValueError: an unknown engine name.

    An unreadable catalog is not raised: it is reported as a failed ``catalog``
    check, and the ontology's own checks still run beside it.
    """
    text = ontology_text()
    triples = parse_rdf(text)
    graph = to_graph(triples)
    model, warnings = normalize_owl(triples)

    # Only probe what this request can resolve to: the DL probe loads owlready2,
    # runs java and classifies a smoke ontology — and `--engine rl` is partly
    # chosen to avoid the JVM in the first place.
    requested = (engine or "").strip().lower() or "auto"
    availability: dict[str, Any] = {}
    if requested in ("auto", "dl"):
        availability["dl"] = engine_available("dl")
    if requested in ("auto", "rl"):
        availability["rl"] = engine_available("rl")
    resolution = resolve_engine(engine, "auto", availability)
    if resolution["resolved"] == "dl":
        result = reason_dl(graph, ontology_iri=ONTOLOGY_IRI)
    else:
        result = reason_rl(graph)

    checks: list[dict[str, Any]] = []
    notes: list[str] = []

    def add(check_id: str, ok: bool, detail: str) -> None:
        checks.append({"id": check_id, "ok": bool(ok), "detail": detail})

    # ------------------------------------------------------------ what it reads
    add(
        "parse",
        not warnings,
        "no warnings: every statement in oacp.ttl landed somewhere"
        if not warnings
        else f"{len(warnings)} warning(s): {'; '.join(warnings[:4])}",
    )

    # ---------------------------------------------------------- what it derives
    skipped = str(result.get("skipped") or "")
    consistent = result.get("consistent")
    unsatisfiable = list(result.get("unsatisfiable") or [])
    reason_ok = not skipped and consistent is True and not unsatisfiable
    if skipped:
        reason_detail = f"{resolution['resolved']} skipped: {skipped}"
    elif consistent is not True:
        reason_detail = f"{resolution['resolved']} reports the ontology inconsistent"
    elif unsatisfiable:
        reason_detail = f"unsatisfiable classes: {_names(unsatisfiable)}"
    else:
        counts = result.get("counts") or {}
        reason_detail = (
            f"{result.get('engine', '')} {result.get('engineVersion', '')} consistent · "
            f"{counts.get('inferredTypes', 0)} inferred types, "
            f"{counts.get('inferredHierarchy', 0)} inferred subsumptions "
            f"({result.get('durationMs', 0)} ms)"
        )
    add("reason", reason_ok, reason_detail)

    # -------------------------------------------------- what it says about tiers
    ont_tiers = {item["id"] for item in _individuals_of(model, "Tier")}
    ont_declarations = {
        item["id"]: (_values(item, "hasTier") or [""])[0]
        for item in _individuals_of(model, "Declaration")
    }
    ont_policies = {
        item["id"].removeprefix("policy_"): sorted(_values(item, "exposes"))
        for item in _individuals_of(model, "Policy")
    }
    ont_formats = {
        item["id"].removeprefix("format_") for item in _individuals_of(model, "SourceFormat")
    }
    ont_engines = {
        name for item in _individuals_of(model, "Reasoner") for name in _values(item, "engineName")
    }

    try:
        facts = catalog_facts(catalog_text)
    except (OSError, ValueError) as exc:
        add("catalog", False, f"cannot read catalog.js: {exc}")
        facts = None

    if facts is not None:
        code_declarations: dict[str, str] = facts["declarations"]
        code_policies: dict[str, list[str]] = facts["policies"]
        code_tiers = sorted(set(code_declarations.values()))

        add(
            "tiers",
            ont_tiers == set(code_tiers),
            f"{len(code_tiers)} tiers match catalog.js: {_names(code_tiers)}"
            if ont_tiers == set(code_tiers)
            else f"tiers differ — ontology says {_names(ont_tiers)}; catalog.js uses {_names(code_tiers)}"
            if ont_tiers
            else "ontology declares no Tier individual",
        )

        wrong_tier = {
            name: (ont_declarations[name], code_declarations[name])
            for name in set(ont_declarations) & set(code_declarations)
            if ont_declarations[name] != code_declarations[name]
        }
        decl_diff = _detail_diff(ont_declarations, code_declarations)
        tiers_text = ", ".join(
            f"{tier} {count}"
            for tier, count in sorted(
                ((t, sum(1 for v in code_declarations.values() if v == t)) for t in code_tiers),
                key=lambda kv: (-kv[1], kv[0]),
            )
        )
        add(
            "declarations",
            not decl_diff and not wrong_tier,
            f"{len(code_declarations)} declarations match catalog.js ({tiers_text})"
            if not decl_diff and not wrong_tier
            else "; ".join(
                part
                for part in (
                    f"vs catalog.js — {decl_diff}" if decl_diff else "",
                    f"tier mismatch: {_names(f'{n}: ontology {a} / catalog {b}' for n, (a, b) in wrong_tier.items())}"
                    if wrong_tier
                    else "",
                )
                if part
            ),
        )

        policy_diff = []
        for name in sorted(set(ont_policies) | set(code_policies)):
            ont_value = ont_policies.get(name)
            code_value = sorted(code_policies.get(name, []))
            if ont_value != code_value:
                policy_diff.append(f"{name}: ontology {ont_value} / catalog {code_value}")
        add(
            "policies",
            not policy_diff,
            f"{len(code_policies)} policies expose the tiers POLICY_TIERS names"
            if not policy_diff
            else f"policy diff — {_names(policy_diff, 4)}",
        )

    add(
        "formats",
        ont_formats == set(ONTOLOGY_FORMATS),
        f"source formats match ONTOLOGY_FORMATS: {_names(ONTOLOGY_FORMATS)}"
        if ont_formats == set(ONTOLOGY_FORMATS)
        else f"formats differ — ontology says {_names(ont_formats)}; "
        f"adp.card.ONTOLOGY_FORMATS says {_names(ONTOLOGY_FORMATS)}",
    )

    add(
        "engines",
        ont_engines == {RL_ENGINE, DL_ENGINE},
        f"reasoners match RL_ENGINE / DL_ENGINE: {_names({RL_ENGINE, DL_ENGINE})}"
        if ont_engines == {RL_ENGINE, DL_ENGINE}
        else f"engines differ — ontology says {_names(ont_engines)}; "
        f"reason.py runs {_names({RL_ENGINE, DL_ENGINE})}",
    )

    # ------------------------------- what DL derives that the document only implies
    if resolution["resolved"] != "dl":
        notes.append(
            f"DL classification check skipped: engine is {resolution['resolved']}"
            + (f" ({resolution['fallbackReason']})" if resolution.get("fallbackReason") else "")
        )
    elif not reason_ok:
        notes.append("DL classification check skipped: the reasoner did not return a classification")
    else:
        inferred_types = {
            (pair[0], pair[1])
            for pair in (result.get("inferred") or {}).get("types") or []
            if isinstance(pair, list) and len(pair) == 2
        }
        unclassified = []
        for name, tier in sorted(ont_declarations.items()):
            want = _TIER_CLASS.get(tier, "")
            if not want or (name, want) not in inferred_types:
                unclassified.append(f"{name}→{want or tier}")
        add(
            "classification",
            not unclassified,
            f"DL classified all {len(ont_declarations)} declarations into their tier class"
            if not unclassified
            else f"{len(unclassified)} declaration(s) not classified into their tier class: "
            f"{_names(unclassified)}",
        )

    return {
        "ok": all(check["ok"] for check in checks),
        "ontology": {
            "path": str(ONTOLOGY_PATH),
            "iri": ONTOLOGY_IRI,
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "triples": len(triples),
            "classes": model["counts"]["classes"],
            "slots": model["counts"]["slots"],
            "individuals": model["counts"]["individuals"],
        },
        "parse": {"warnings": warnings},
        "reasoning": {
            "resolved": resolution["resolved"],
            "requested": resolution["requested"],
            "engineSource": resolution["engineSource"],
            "fallbackReason": resolution["fallbackReason"],
            "engine": result.get("engine", ""),
            "engineVersion": result.get("engineVersion", ""),
            "consistent": consistent,
            "unsatisfiable": unsatisfiable,
            "skipped": skipped,
            "durationMs": result.get("durationMs", 0),
            "inferred": result.get("counts", {}),
        },
        "checks": checks,
        "notes": notes,
    }
