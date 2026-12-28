"""Normalize LinkML YAML and OWL Turtle into one small model the panel can show.

The model is deliberately tiny — classes, slots, enums — because that is what a
person reads off an ontology: what kinds of things exist, what fields they have,
what values a field may take. Everything the two formats disagree about (labels
in three languages, cardinality axioms, imports) either lands in a warning or is
not carried at all.

Both parsers return ``(model, warnings)`` and raise :class:`OntologyParseError`
when the document cannot be read at all — the one case a viewer cannot work
around. Warnings never fail a document: a half-readable ontology still shows.
"""

from __future__ import annotations

from typing import Any

from .turtle import OWL, RDF, RDFS, Term, TurtleError, parse_turtle

_LABEL = RDFS + "label"
_COMMENT = RDFS + "comment"
_SUBCLASS = RDFS + "subClassOf"
_DOMAIN = RDFS + "domain"
_RANGE = RDFS + "range"
_IMPORTS = OWL + "imports"
_ONEOF = OWL + "oneOf"
_ONTOLOGY = OWL + "Ontology"
_CLASS_TYPES = {OWL + "Class", RDFS + "Class"}
_SLOT_TYPES = {
    OWL + "ObjectProperty",
    OWL + "DatatypeProperty",
    OWL + "AnnotationProperty",
    RDF + "Property",
}


class OntologyParseError(ValueError):
    """The document is not an ontology this reader can read (says where)."""


def empty_model() -> dict[str, Any]:
    """A model with nothing in it — the shape every parser and merge returns."""
    return {
        "title": "",
        "description": "",
        "classes": [],
        "slots": [],
        "enums": [],
        "counts": {"classes": 0, "slots": 0, "enums": 0},
    }


def _recount(model: dict[str, Any]) -> dict[str, Any]:
    model["counts"] = {
        "classes": len(model["classes"]),
        "slots": len(model["slots"]),
        "enums": len(model["enums"]),
    }
    return model


# ----------------------------------------------------------------------- LinkML


def _text(value: Any) -> str:
    """A trimmed string, or ``""`` for anything that is not a string."""
    return value.strip() if isinstance(value, str) else ""


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _flag(value: Any) -> bool | None:
    """Tri-state: True / False when stated as a boolean, None when unstated."""
    return value if isinstance(value, bool) else None


def _linkml_slot(name: str, body: Any) -> dict[str, Any]:
    entry = _mapping(body)
    return {
        "id": name,
        "label": _text(entry.get("title")) or name,
        "description": _text(entry.get("description")),
        "range": _text(entry.get("range")),
        "required": _flag(entry.get("required")),
        "multivalued": _flag(entry.get("multivalued")),
    }


def parse_linkml(text: str) -> tuple[dict[str, Any], list[str]]:
    """Read a LinkML schema (YAML) into the normalized model.

    Raises:
        OntologyParseError: the YAML does not parse or is not a mapping.
    """
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - pyyaml is a declared dependency
        raise OntologyParseError("PyYAML is not installed") from exc
    try:
        document = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}" if mark is not None else ""
        problem = getattr(exc, "problem", None) or str(exc)
        raise OntologyParseError(f"{problem}{where}") from exc
    if not isinstance(document, dict):
        raise OntologyParseError("the YAML document is not a mapping")
    if "classes" not in document and "slots" not in document and "enums" not in document:
        raise OntologyParseError("no classes, slots or enums — this is not a LinkML schema")

    warnings: list[str] = []
    model = empty_model()
    model["title"] = _text(document.get("title")) or _text(document.get("name")) or _text(document.get("id"))
    model["description"] = _text(document.get("description"))

    slots: dict[str, dict[str, Any]] = {}
    for name, body in _mapping(document.get("slots")).items():
        key = str(name)
        slots[key] = _linkml_slot(key, body)

    enums: list[dict[str, Any]] = []
    for name, body in _mapping(document.get("enums")).items():
        entry = _mapping(body)
        permissible = entry.get("permissible_values")
        values: list[str] = []
        if isinstance(permissible, dict):
            values = [str(key) for key in permissible]
        elif isinstance(permissible, list):
            values = [str(item) for item in permissible if isinstance(item, (str, int, float))]
        enums.append(
            {
                "id": str(name),
                "label": _text(entry.get("title")) or str(name),
                "description": _text(entry.get("description")),
                "values": values,
            }
        )

    classes: list[dict[str, Any]] = []
    for name, body in _mapping(document.get("classes")).items():
        entry = _mapping(body)
        class_id = str(name)
        parents: list[str] = []
        is_a = entry.get("is_a")
        if isinstance(is_a, str) and is_a.strip():
            parents.append(is_a.strip())
        mixins = entry.get("mixins")
        if isinstance(mixins, list):
            for item in mixins:
                if isinstance(item, str) and item.strip() and item.strip() not in parents:
                    parents.append(item.strip())
        class_slots: list[str] = []
        raw_slots = entry.get("slots")
        if isinstance(raw_slots, list):
            for item in raw_slots:
                if isinstance(item, str) and item.strip():
                    slot_id = item.strip()
                    if slot_id not in class_slots:
                        class_slots.append(slot_id)
                    # A slot named by a class and never declared is still a slot:
                    # the UI must not silently drop the field from the class.
                    slots.setdefault(slot_id, _linkml_slot(slot_id, {}))
        for attr_name, attr_body in _mapping(entry.get("attributes")).items():
            slot_id = str(attr_name)
            if slot_id not in slots:
                slots[slot_id] = _linkml_slot(slot_id, attr_body)
            if slot_id not in class_slots:
                class_slots.append(slot_id)
        classes.append(
            {
                "id": class_id,
                "label": _text(entry.get("title")) or class_id,
                "description": _text(entry.get("description")),
                "parents": parents,
                "slots": class_slots,
            }
        )

    model["classes"] = classes
    model["slots"] = list(slots.values())
    model["enums"] = enums
    if not (classes or slots or enums):
        warnings.append("no classes, slots or enums were declared")
    return _recount(model), warnings


# --------------------------------------------------------------------------- OWL


def _local(iri: str) -> str:
    """The local name of an IRI (what a person reads: ``Person``, not the URL)."""
    for separator in ("#", "/"):
        if separator in iri:
            tail = iri.rsplit(separator, 1)[1]
            if tail:
                return tail
    return iri


def _key(term: Term) -> tuple[str, str]:
    return (term.kind, term.value)


def _objects(index: dict[tuple[str, str], list[tuple[str, Term]]], term: Term, predicate: str) -> list[Term]:
    return [obj for word, obj in index.get(_key(term), []) if word == predicate]


def _first_object(
    index: dict[tuple[str, str], list[tuple[str, Term]]], term: Term, predicate: str
) -> Term | None:
    found = _objects(index, term, predicate)
    return found[0] if found else None


def _first_literal(
    index: dict[tuple[str, str], list[tuple[str, Term]]], term: Term, predicate: str
) -> str:
    for obj in _objects(index, term, predicate):
        if obj.kind == "literal" and obj.value:
            return obj.value
    return ""


def _first_iri(index: dict[tuple[str, str], list[tuple[str, Term]]], term: Term, predicate: str) -> str:
    for obj in _objects(index, term, predicate):
        if obj.kind == "iri":
            return obj.value
    return ""


def _list_items(index: dict[tuple[str, str], list[tuple[str, Term]]], head: Term) -> list[str]:
    """Walk an ``rdf:first``/``rdf:rest`` list; stops on cycles and bad data."""
    items: list[str] = []
    seen: set[tuple[str, str]] = set()
    node: Term | None = head
    while node is not None and node.kind in ("iri", "bnode"):
        if node.value == RDF + "nil":
            break
        marker = _key(node)
        if marker in seen:
            break
        seen.add(marker)
        first = _first_object(index, node, RDF + "first")
        if first is None:
            break
        items.append(_local(first.value) if first.kind == "iri" else first.value)
        node = _first_object(index, node, RDF + "rest")
    return items


def parse_owl(text: str) -> tuple[dict[str, Any], list[str]]:
    """Read an OWL ontology (Turtle) into the normalized model.

    Raises:
        OntologyParseError: the Turtle does not parse.
    """
    try:
        triples = parse_turtle(text)
    except TurtleError as exc:
        raise OntologyParseError(str(exc)) from exc

    warnings: list[str] = []
    model = empty_model()

    index: dict[tuple[str, str], list[tuple[str, Term]]] = {}
    types: dict[tuple[str, str], set[str]] = {}
    for subject, predicate, obj in triples:
        index.setdefault(_key(subject), []).append((predicate.value, obj))
        if predicate.value == RDF + "type" and obj.kind == "iri":
            types.setdefault(_key(subject), set()).add(obj.value)

    for key, pairs in index.items():
        for predicate, term in pairs:
            # Imports are named, never followed: one document naming an import
            # would otherwise make the panel fetch an address of its choosing.
            if predicate == _IMPORTS and term.kind == "iri":
                warnings.append(f"owl:imports not followed: {term.value}")

    for key, kinds in types.items():
        if _ONTOLOGY in kinds and key[0] == "iri":
            model["title"] = _first_literal(index, Term(*key), _LABEL) or _local(key[1])
            model["description"] = _first_literal(index, Term(*key), _COMMENT)
            break

    classes: dict[str, dict[str, Any]] = {}
    enums: dict[str, dict[str, Any]] = {}
    for key, kinds in types.items():
        if key[0] != "iri" or not (kinds & _CLASS_TYPES):
            continue
        term = Term(*key)
        class_id = _local(key[1])
        label = _first_literal(index, term, _LABEL) or class_id
        description = _first_literal(index, term, _COMMENT)
        one_of = _first_object(index, term, _ONEOF)
        if one_of is not None:
            enums[class_id] = {
                "id": class_id,
                "label": label,
                "description": description,
                "values": _list_items(index, one_of),
            }
            continue
        parents: list[str] = []
        for obj in _objects(index, term, _SUBCLASS):
            if obj.kind == "iri":
                parent = _local(obj.value)
                if parent not in parents:
                    parents.append(parent)
        classes[class_id] = {
            "id": class_id,
            "label": label,
            "description": description,
            "parents": parents,
            "slots": [],
        }

    slots: dict[str, dict[str, Any]] = {}
    for key, kinds in types.items():
        if key[0] != "iri" or not (kinds & _SLOT_TYPES):
            continue
        term = Term(*key)
        slot_id = _local(key[1])
        entry: dict[str, Any] = {
            "id": slot_id,
            "label": _first_literal(index, term, _LABEL) or slot_id,
            "description": _first_literal(index, term, _COMMENT),
            "range": "",
            "required": None,
            "multivalued": None,
        }
        domain = _first_iri(index, term, _DOMAIN)
        range_iri = _first_iri(index, term, _RANGE)
        if range_iri:
            entry["range"] = _local(range_iri)
        slots[slot_id] = entry
        if domain:
            owner = classes.get(_local(domain))
            if owner is not None and slot_id not in owner["slots"]:
                owner["slots"].append(slot_id)

    model["classes"] = list(classes.values())
    model["slots"] = list(slots.values())
    model["enums"] = list(enums.values())
    if not (classes or slots or enums):
        warnings.append("no owl:Class or property declarations were found")
    return _recount(model), warnings


# ------------------------------------------------------------------------- merge


def merge_models(models: list[tuple[str, dict[str, Any]]]) -> tuple[dict[str, Any], list[str]]:
    """Merge per-format models into one: first source wins, the rest add to it.

    Two sources describing the same class are the same class, not two rows. The
    first source (declaration order) decides labels and descriptions; a later
    source only widens a class's parent and slot lists. Warnings are carried
    with the format that raised them so the reader knows which document spoke.
    """
    merged = empty_model()
    warnings: list[str] = []
    classes: dict[str, dict[str, Any]] = {}
    slots: dict[str, dict[str, Any]] = {}
    enums: dict[str, dict[str, Any]] = {}

    for fmt, model in models:
        if not isinstance(model, dict):
            continue
        if not merged["title"] and isinstance(model.get("title"), str):
            merged["title"] = model["title"]
        if not merged["description"] and isinstance(model.get("description"), str):
            merged["description"] = model["description"]
        for item in model.get("classes") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            entry_id = str(item["id"])
            existing = classes.get(entry_id)
            if existing is None:
                existing = {
                    "id": entry_id,
                    "label": str(item.get("label") or entry_id),
                    "description": str(item.get("description") or ""),
                    "parents": [str(parent) for parent in item.get("parents") or []],
                    "slots": [str(slot) for slot in item.get("slots") or []],
                }
                classes[entry_id] = existing
                merged["classes"].append(existing)
            else:
                for parent in item.get("parents") or []:
                    if str(parent) not in existing["parents"]:
                        existing["parents"].append(str(parent))
                for slot in item.get("slots") or []:
                    if str(slot) not in existing["slots"]:
                        existing["slots"].append(str(slot))
        for item in model.get("slots") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            slot_id = str(item["id"])
            if slot_id in slots:
                continue
            existing = {
                "id": slot_id,
                "label": str(item.get("label") or slot_id),
                "description": str(item.get("description") or ""),
                "range": str(item.get("range") or ""),
                "required": item.get("required") if isinstance(item.get("required"), bool) else None,
                "multivalued": item.get("multivalued") if isinstance(item.get("multivalued"), bool) else None,
            }
            slots[slot_id] = existing
            merged["slots"].append(existing)
        for item in model.get("enums") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            enum_id = str(item["id"])
            if enum_id in enums:
                continue
            existing = {
                "id": enum_id,
                "label": str(item.get("label") or enum_id),
                "description": str(item.get("description") or ""),
                "values": [str(value) for value in item.get("values") or []],
            }
            enums[enum_id] = existing
            merged["enums"].append(existing)
        for warning in model.get("warnings") or []:
            warnings.append(f"{fmt}: {warning}")

    return _recount(merged), warnings
