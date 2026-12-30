"""Normalize LinkML YAML, OWL Turtle and JSON-LD instances into one small model.

The model is deliberately small — classes, slots, enums, the individuals that
instantiate them, and (for OWL) the axioms: restrictions, equivalences,
disjointness, property and individual axioms. Everything a document states is
either carried or reported as a warning; nothing is dropped in silence.

Every parser returns ``(model, warnings)`` and raises :class:`OntologyParseError`
when the document cannot be read at all — the one case a viewer cannot work
around. Warnings never fail a document: a half-readable ontology still shows.
"""

from __future__ import annotations

import json
from typing import Any, NamedTuple

from .rdf import RdfError, parse_rdf
from .turtle import OWL, RDF, RDFS, XSD, Term, TurtleError

_LABEL = RDFS + "label"
_COMMENT = RDFS + "comment"
_SUBCLASS = RDFS + "subClassOf"
_DOMAIN = RDFS + "domain"
_RANGE = RDFS + "range"
_IMPORTS = OWL + "imports"
_ONEOF = OWL + "oneOf"
_ONTOLOGY = OWL + "Ontology"
_CLASS_TYPES = {OWL + "Class", RDFS + "Class"}
#: Types that mark a declaration as vocabulary rather than an individual of a class.
_BUILTIN_NAMESPACES = (OWL, RDFS, RDF, XSD)
_SLOT_TYPES = {
    OWL + "ObjectProperty",
    OWL + "DatatypeProperty",
    OWL + "AnnotationProperty",
    RDF + "Property",
}


class OntologyParseError(ValueError):
    """The document is not an ontology this reader can read (says where)."""


def _empty_axioms() -> dict[str, Any]:
    """The axiom section every model carries (empty until a format fills it)."""
    return {
        "restrictions": [],
        "equivalences": [],
        "disjoints": [],
        "classExpressions": [],
        "propertyAxioms": {
            "subPropertyOf": [],
            "inverseOf": [],
            "characteristics": [],
            "chains": [],
        },
        "individualAxioms": {"sameAs": [], "differentFrom": []},
        "imports": [],
    }


def empty_model() -> dict[str, Any]:
    """A model with nothing in it — the shape every parser and merge returns."""
    return {
        "title": "",
        "description": "",
        "classes": [],
        "slots": [],
        "enums": [],
        "individuals": [],
        "axioms": _empty_axioms(),
        "counts": {"classes": 0, "slots": 0, "enums": 0, "individuals": 0},
    }


def _recount(model: dict[str, Any]) -> dict[str, Any]:
    model["counts"] = {
        "classes": len(model["classes"]),
        "slots": len(model["slots"]),
        "enums": len(model["enums"]),
        "individuals": len(model["individuals"]),
    }
    return model


# ----------------------------------------------------------------------- LinkML

class LinkmlModule(NamedTuple):
    """One parsed LinkML document: its model, warnings, imports and prefixes."""

    model: dict[str, Any]
    warnings: list[str]
    imports: list[str]
    prefixes: dict[str, str]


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


def parse_linkml_module(text: str) -> LinkmlModule:
    """Read one LinkML module (YAML) — its ``imports:`` are named, not followed.

    A document may be nothing *but* ``imports:``: an umbrella schema is a schema.
    The ``imports:`` and the ``prefixes:`` a reference may expand through come
    back on the module so the caller can resolve them against the address this
    document came from — one document is not assumed to be the whole schema.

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
    if not any(key in document for key in ("classes", "slots", "enums", "imports")):
        raise OntologyParseError("no classes, slots, enums or imports — this is not a LinkML schema")

    warnings: list[str] = []
    model = empty_model()
    model["title"] = _text(document.get("title")) or _text(document.get("name")) or _text(document.get("id"))
    model["description"] = _text(document.get("description"))

    imports: list[str] = []
    raw_imports = document.get("imports")
    if isinstance(raw_imports, str):
        # LinkML states a list; a single string is read as the one import it
        # names, and the warning says the document did not follow its own shape.
        warnings.append(f'imports: expected a list, reading "{raw_imports}" as one import')
        raw_imports = [raw_imports]
    if isinstance(raw_imports, list):
        for item in raw_imports:
            if isinstance(item, str) and item.strip():
                ref = item.strip()
                if ref not in imports:
                    imports.append(ref)
            elif item is not None:
                warnings.append(f"imports: ignoring non-string entry {item!r}")
    elif raw_imports is not None:
        warnings.append("imports: expected a list of references, ignoring it")

    prefixes: dict[str, str] = {}
    for name, value in _mapping(document.get("prefixes")).items():
        if isinstance(value, str) and value.strip():
            prefixes[str(name)] = value.strip()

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
                    # It is a placeholder though — marked, so a real declaration
                    # (possibly in an imported module) replaces it when merged.
                    slots.setdefault(slot_id, {**_linkml_slot(slot_id, {}), "implicit": True})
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
    if not (classes or slots or enums or imports):
        warnings.append("no classes, slots or enums were declared")
    return LinkmlModule(model=_recount(model), warnings=warnings, imports=imports, prefixes=prefixes)


def linkml_import_records(
    imports: list[str], followed: dict[str, dict[str, str]]
) -> tuple[list[dict[str, str]], list[str]]:
    """The ``axioms.imports`` records and warnings for one document's ``imports:``.

    ``followed`` maps a reference to the record the caller resolved it to
    (``{"iri": …, "status": …, "detail": …}``). A reference with no entry is
    reported as not followed — the same treatment an ``owl:imports`` statement
    gets when nothing resolved it. Nothing is dropped in silence: every import
    lands in ``records``, and every one that did not resolve ok also warns.
    """
    records: list[dict[str, str]] = []
    warnings: list[str] = []
    for ref in imports:
        record = followed.get(ref)
        if record is None:
            records.append({"iri": ref, "status": "unfollowed", "detail": ""})
            warnings.append(f"linkml:imports not followed: {ref}")
            continue
        iri = str(record.get("iri") or ref)
        status = str(record.get("status") or "error")
        detail = str(record.get("detail") or "")
        records.append({"iri": iri, "status": status, "detail": detail})
        if status == "error":
            warnings.append(f"linkml:imports {iri}: {detail}")
    return records, warnings


def parse_linkml(text: str) -> tuple[dict[str, Any], list[str]]:
    """Read one LinkML schema (YAML) into the normalized model.

    ``imports:`` are recorded in ``axioms.imports`` as not followed and warned
    about: this reader sees one document. Following them is the service's job —
    :func:`parse_linkml_module` names the imports, the service resolves them.

    Raises:
        OntologyParseError: the YAML does not parse or is not a mapping.
    """
    module = parse_linkml_module(text)
    records, import_warnings = linkml_import_records(module.imports, {})
    model = {**module.model, "axioms": {**module.model["axioms"], "imports": records}}
    return model, list(module.warnings) + import_warnings


# --------------------------------------------------------------------------- OWL

#: OWL/RDF vocabulary the axiom reader names explicitly.
_OWL_RESTRICTION = OWL + "Restriction"
_ON_PROPERTY = OWL + "onProperty"
_ON_CLASS = OWL + "onClass"
_ON_DATA_RANGE = OWL + "onDataRange"
_MIN_CARD = OWL + "minCardinality"
_MAX_CARD = OWL + "maxCardinality"
_CARD = OWL + "cardinality"
_MIN_QCARD = OWL + "minQualifiedCardinality"
_MAX_QCARD = OWL + "maxQualifiedCardinality"
_QCARD = OWL + "qualifiedCardinality"
_SOME_VALUES = OWL + "someValuesFrom"
_ALL_VALUES = OWL + "allValuesFrom"
_HAS_VALUE = OWL + "hasValue"
_EQUIV_CLASS = OWL + "equivalentClass"
_DISJOINT_WITH = OWL + "disjointWith"
_DISJOINT_UNION = OWL + "disjointUnionOf"
_ALL_DISJOINT = OWL + "AllDisjointClasses"
_MEMBERS = OWL + "members"
_UNION = OWL + "unionOf"
_INTERSECTION = OWL + "intersectionOf"
_COMPLEMENT = OWL + "complementOf"
_SUB_PROPERTY = RDFS + "subPropertyOf"
_INVERSE_OF = OWL + "inverseOf"
_PROPERTY_CHAIN = OWL + "propertyChainAxiom"
_SAME_AS = OWL + "sameAs"
_DIFFERENT_FROM = OWL + "differentFrom"

#: owl:…Property types that state a characteristic of the property itself.
_PROPERTY_CHARACTERISTICS = {
    OWL + "TransitiveProperty": "transitive",
    OWL + "FunctionalProperty": "functional",
    OWL + "InverseFunctionalProperty": "inverseFunctional",
    OWL + "SymmetricProperty": "symmetric",
    OWL + "AsymmetricProperty": "asymmetric",
    OWL + "IrreflexiveProperty": "irreflexive",
    OWL + "ReflexiveProperty": "reflexive",
}

#: A blank node typed by one of these is an axiom, not a field value.
_AXIOM_TYPES = {
    _OWL_RESTRICTION,
    OWL + "Class",
    RDFS + "Class",
    OWL + "AllDisjointClasses",
    OWL + "AllDisjointProperties",
    OWL + "NegativePropertyAssertion",
}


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


def _literal_entries(
    index: dict[tuple[str, str], list[tuple[str, Term]]], term: Term, predicate: str
) -> list[dict[str, str]]:
    """Every literal a term carries for a predicate, with its language tag."""
    entries: list[dict[str, str]] = []
    for obj in _objects(index, term, predicate):
        if obj.kind == "literal" and obj.value:
            entries.append({"lang": obj.lang or "", "value": obj.value})
    return entries


def _pick_label(entries: list[dict[str, str]], prefer: str = "") -> str:
    """The one label a term shows: the wanted language, then zh, untagged, en, first.

    Every language stays in ``labels`` — a single ``label`` has to pick one, and
    picking the first literal in file order would show ``"人"@zh`` or
    ``"Person"@en`` depending only on which statement happened to come first.
    """
    if not entries:
        return ""
    if prefer:
        for entry in entries:
            if entry["lang"].lower().startswith(prefer.lower()):
                return entry["value"]
    for wanted in ("zh", "", "en"):
        for entry in entries:
            lang = entry["lang"].lower()
            if (wanted == "" and not lang) or (wanted and lang.startswith(wanted)):
                return entry["value"]
    return entries[0]["value"]


def _assign_ids(iris: list[str], warnings: list[str], kind: str) -> dict[str, str]:
    """The id each IRI is shown under: its local name, or the whole IRI on a clash.

    Two terms from different namespaces can share a local name (``foaf:Person``
    and ``ex:Person``). Keying on the local name alone would merge them into one
    row; when that would happen they are shown by IRI instead, and the warning
    says so.
    """
    by_local: dict[str, list[str]] = {}
    for iri in iris:
        by_local.setdefault(_local(iri), []).append(iri)
    assigned: dict[str, str] = {}
    for local, group in by_local.items():
        if len(group) == 1:
            assigned[group[0]] = local
            continue
        warnings.append(f"{len(group)} {kind} declarations share the local name {local!r}; shown by IRI")
        for iri in group:
            assigned[iri] = iri
    return assigned


def _list_nodes(index: dict[tuple[str, str], list[tuple[str, Term]]], head: Term) -> list[Term]:
    """Walk an ``rdf:first``/``rdf:rest`` list; stops on cycles and bad data."""
    items: list[Term] = []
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
        items.append(first)
        node = _first_object(index, node, RDF + "rest")
    return items


def _list_items(index: dict[tuple[str, str], list[tuple[str, Term]]], head: Term) -> list[str]:
    """The names an RDF list holds (local name for IRIs, the value for literals)."""
    return [
        _local(item.value) if item.kind == "iri" else item.value
        for item in _list_nodes(index, head)
    ]


def _restriction_entry(
    index: dict[tuple[str, str], list[tuple[str, Term]]],
    node: Term,
    on_class: str = "",
    class_ids: dict[str, str] | None = None,
    depth: int = 0,
    budget: list[int] | None = None,
) -> dict[str, Any] | None:
    """One ``owl:Restriction`` node as a record, or None when it names no property."""
    if node.kind not in ("iri", "bnode"):
        return None

    def _filler_name(term: Term) -> Any:
        if term.kind == "bnode":
            # A blank node filler is a nested class expression (a unionOf, say):
            # record the expression instead of an internal node id nobody reads.
            # The depth guard stops a self-referencing blank node from recursing;
            # the shared budget bounds the fan-out (see _expression_of).
            if depth >= 4:
                return {"op": "tooDeep", "of": []}
            return _expression_of(index, term, depth + 1, class_ids, budget)
        if term.kind != "iri":
            return term.value
        ids = class_ids or {}
        return ids.get(term.value) or _local(term.value)
    prop_iri = _first_iri(index, node, _ON_PROPERTY)
    if not prop_iri:
        return None
    entry: dict[str, Any] = {
        "onClass": on_class,
        "onProperty": _local(prop_iri),
        "onPropertyIri": prop_iri,
        "kind": "",
        "value": None,
        "filler": None,
    }
    for predicate, kind, qualified in (
        (_MIN_CARD, "minCardinality", False),
        (_MAX_CARD, "maxCardinality", False),
        (_CARD, "cardinality", False),
        (_MIN_QCARD, "minCardinality", True),
        (_MAX_QCARD, "maxCardinality", True),
        (_QCARD, "cardinality", True),
    ):
        text = _first_literal(index, node, predicate)
        if text:
            try:
                entry["value"] = int(text)
            except ValueError:
                entry["value"] = None
            entry["kind"] = kind
            if qualified:
                # A qualified cardinality names the class it counts
                # (``owl:onClass`` / ``owl:onDataRange``). Folding it into the
                # unqualified kind without reading the filler would drop that
                # qualification in silence — record both.
                entry["qualified"] = True
                filler = _first_object(index, node, _ON_CLASS)
                if filler is None:
                    filler = _first_object(index, node, _ON_DATA_RANGE)
                if filler is not None:
                    entry["filler"] = _filler_name(filler)
            break
    if not entry["kind"]:
        for predicate, kind in (
            (_SOME_VALUES, "someValuesFrom"),
            (_ALL_VALUES, "allValuesFrom"),
            (_HAS_VALUE, "hasValue"),
        ):
            found = _first_object(index, node, predicate)
            if found is not None:
                entry["kind"] = kind
                entry["filler"] = _filler_name(found)
                break
    if not entry["kind"]:
        return None
    return entry


def _expression_of(
    index: dict[tuple[str, str], list[tuple[str, Term]]],
    node: Term,
    depth: int = 0,
    class_ids: dict[str, str] | None = None,
    budget: list[int] | None = None,
) -> dict[str, Any]:
    """A class expression as a small dict; a named class is ``{op: "class", of: [...]}``.

    The reader does not evaluate expressions — it records that ``Human ≡ Person ⊓
    Agent`` exists at all, so the viewer can show the line instead of dropping it.

    Named classes are resolved through ``class_ids`` like every other class
    reference: when two IRIs share a local name, the id is the full IRI, and an
    operand left as the bare local name would point at a class that is not there.

    Depth alone does not bound the work: an expression whose blank nodes fan out
    k ways at each of 4 levels expands to k^4 entries. ``budget`` is a one-element
    counter shared by the whole walk (same convention as ``_bnode_value``).
    """
    if node.kind == "iri":
        ids = class_ids or {}
        return {"op": "class", "of": [ids.get(node.value) or _local(node.value)]}
    if budget is None:
        budget = [200]
    if depth > 4 or budget[0] <= 0:
        return {"op": "tooDeep", "of": []}
    budget[0] -= 1
    for predicate, op in ((_UNION, "unionOf"), (_INTERSECTION, "intersectionOf"), (_ONEOF, "oneOf")):
        head = _first_object(index, node, predicate)
        if head is not None:
            return {
                "op": op,
                "of": [
                    _expression_of(index, item, depth + 1, class_ids, budget)
                    for item in _list_nodes(index, head)
                ],
            }
    complement = _first_object(index, node, _COMPLEMENT)
    if complement is not None:
        return {
            "op": "complementOf",
            "of": [_expression_of(index, complement, depth + 1, class_ids, budget)],
        }
    restriction = _restriction_entry(index, node, class_ids=class_ids, depth=depth, budget=budget)
    if restriction is not None:
        return {
            "op": "restriction",
            "of": [],
            "onProperty": restriction["onProperty"],
            "onPropertyIri": restriction["onPropertyIri"],
            "kind": restriction["kind"],
            "value": restriction["value"],
            "filler": restriction["filler"],
            "qualified": bool(restriction.get("qualified")),
        }
    return {"op": "unknown", "of": []}


def _bnode_value(
    index: dict[tuple[str, str], list[tuple[str, Term]]],
    node: Term,
    depth: int = 0,
    budget: list[int] | None = None,
) -> Any:
    """A blank-node value as a JSON-able dict (recursive, depth- and work-bounded).

    Depth alone does not bound the work: a small document whose blank nodes fan
    out k ways at each of 4 levels expands to k^4 entries. ``budget`` is a
    one-element counter shared by the whole walk and stops it when exhausted.
    """
    if budget is None:
        budget = [200]
    if depth > 3 or budget[0] <= 0:
        return "[nested too deeply to show]"
    out: dict[str, list[Any]] = {}
    for predicate, obj in index.get(_key(node), []):
        if predicate == RDF + "type":
            continue
        name = _local(predicate)
        if obj.kind == "literal":
            value: Any = obj.value
        elif obj.kind == "iri":
            value = _local(obj.value)
        else:
            budget[0] -= 1
            value = _bnode_value(index, obj, depth + 1, budget)
        out.setdefault(name, []).append(value)
    return out


def parse_owl(text: str) -> tuple[dict[str, Any], list[str]]:
    """Read an OWL ontology (any RDF serialization) into the normalized model.

    The model carries the declarations (classes, slots, enums, individuals) and
    the axioms those used to drop: restrictions, equivalences, disjointness,
    property and individual axioms. Nothing a document states is silently
    discarded — what the reader cannot place becomes a warning.

    Raises:
        OntologyParseError: the document is not RDF we can read.
    """
    try:
        triples = parse_rdf(text)
    except (TurtleError, RdfError) as exc:
        raise OntologyParseError(str(exc)) from exc
    return normalize_owl(triples)


def normalize_owl(
    triples: list[tuple[Term, Term, Term]],
    *,
    followed: dict[str, str] | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Normalize an OWL graph's triples into the shared model.

    Separate from :func:`parse_owl` because the service may resolve
    ``owl:imports`` first and hand the *merged* triples in. ``followed`` maps
    an import IRI to how it went (``"ok"`` or the failure text), so an import
    the service did fetch is recorded as such instead of reading "not
    followed" — and one it refused still warns.
    """
    warnings: list[str] = []
    model = empty_model()
    axioms = model["axioms"]

    index: dict[tuple[str, str], list[tuple[str, Term]]] = {}
    types: dict[tuple[str, str], set[str]] = {}
    for subject, predicate, obj in triples:
        index.setdefault(_key(subject), []).append((predicate.value, obj))
        if predicate.value == RDF + "type" and obj.kind == "iri":
            types.setdefault(_key(subject), set()).add(obj.value)

    # Imports are named, never followed by the parser: following one would let a
    # document choose an address for the panel to fetch. The service decides —
    # with bounds — whether to resolve them.
    resolved = followed or {}
    seen_imports: set[str] = set()
    for key, pairs in index.items():
        for predicate, term in pairs:
            if predicate != _IMPORTS or term.kind != "iri":
                continue
            if term.value in seen_imports:
                continue
            seen_imports.add(term.value)
            status = resolved.get(term.value, "")
            if status == "ok":
                axioms["imports"].append({"iri": term.value, "status": "ok", "detail": ""})
            elif status:
                axioms["imports"].append({"iri": term.value, "status": "error", "detail": status})
                warnings.append(f"owl:imports {term.value}: {status}")
            else:
                warnings.append(f"owl:imports not followed: {term.value}")
                axioms["imports"].append({"iri": term.value, "status": "unfollowed", "detail": ""})

    for key, kinds in types.items():
        if _ONTOLOGY in kinds and key[0] == "iri":
            term = Term(*key)
            model["title"] = _pick_label(_literal_entries(index, term, _LABEL)) or _local(key[1])
            model["description"] = _pick_label(_literal_entries(index, term, _COMMENT))
            break

    # ------------------------------------------------------------- class names
    # Property types include the characteristics (a `a owl:SymmetricProperty`
    # declaration is a property, not a stray individual): one set used by every
    # filter below so none of them disagrees with the slot list.
    slot_types = _SLOT_TYPES | set(_PROPERTY_CHARACTERISTICS)
    class_iris = [key[1] for key, kinds in types.items() if key[0] == "iri" and (kinds & _CLASS_TYPES)]
    class_iris_set = set(class_iris)
    referenced: list[str] = []
    referenced_set: set[str] = set()
    class_subject_predicates = (
        _SUBCLASS,
        _EQUIV_CLASS,
        _DISJOINT_WITH,
        _DISJOINT_UNION,
        _COMPLEMENT,
    )
    for key, pairs in index.items():
        for predicate, obj in pairs:
            # A class named only as the *subject* of a class-level axiom (a
            # hand-written ontology often skips `a owl:Class`) is a class too —
            # otherwise its triple is never read by the loops below.
            if key[0] == "iri" and predicate in class_subject_predicates:
                subject_iri = key[1]
                if (
                    not subject_iri.startswith(_BUILTIN_NAMESPACES)
                    and subject_iri not in class_iris_set
                    and subject_iri not in referenced_set
                ):
                    referenced.append(subject_iri)
                    referenced_set.add(subject_iri)
            if obj.kind != "iri" or obj.value.startswith(_BUILTIN_NAMESPACES):
                continue
            wanted = predicate in (
                _SUBCLASS,
                _DOMAIN,
                _RANGE,
                _EQUIV_CLASS,
                _DISJOINT_WITH,
                _ON_CLASS,
                _SOME_VALUES,
                _ALL_VALUES,
                _COMPLEMENT,
            )
            if predicate == RDF + "type" and key[0] == "iri":
                kinds = types.get(key, set())
                phase = not (kinds & _CLASS_TYPES) and not (kinds & slot_types)
                wanted = phase
            if wanted and obj.value not in class_iris_set and obj.value not in referenced_set:
                referenced.append(obj.value)
                referenced_set.add(obj.value)
    for pairs in index.values():
        for predicate, obj in pairs:
            if predicate not in (_UNION, _INTERSECTION, _DISJOINT_UNION):
                continue
            for item in _list_nodes(index, obj):
                if (
                    item.kind == "iri"
                    and not item.value.startswith(_BUILTIN_NAMESPACES)
                    and item.value not in class_iris_set
                    and item.value not in referenced_set
                ):
                    referenced.append(item.value)
                    referenced_set.add(item.value)
    for key, kinds in types.items():
        # Members of an owl:AllDisjointClasses are classes. owl:AllDifferent's
        # owl:members are individuals, so those are deliberately not read here.
        if _ALL_DISJOINT not in kinds:
            continue
        head = _first_object(index, Term(*key), _MEMBERS)
        if head is None:
            continue
        for item in _list_nodes(index, head):
            if (
                item.kind == "iri"
                and not item.value.startswith(_BUILTIN_NAMESPACES)
                and item.value not in class_iris_set
                and item.value not in referenced_set
            ):
                referenced.append(item.value)
                referenced_set.add(item.value)
    all_class_iris = class_iris + referenced
    class_ids = _assign_ids(all_class_iris, warnings, "class")

    classes: dict[str, dict[str, Any]] = {}
    enums: list[dict[str, Any]] = []
    enum_iris: set[str] = set()
    for iri in class_iris:
        term = Term("iri", iri)
        cid = class_ids[iri]
        labels = _literal_entries(index, term, _LABEL)
        label = _pick_label(labels) or cid
        description = _pick_label(_literal_entries(index, term, _COMMENT))
        one_of = _first_object(index, term, _ONEOF)
        if one_of is not None:
            enum_iris.add(iri)
            enums.append(
                {
                    "id": cid,
                    "label": label,
                    "description": description,
                    "values": _list_items(index, one_of),
                }
            )
            continue
        classes[iri] = {
            "id": cid,
            "iri": iri,
            "label": label,
            "labels": labels,
            "description": description,
            "parents": [],
            "slots": [],
        }
    for iri in all_class_iris:
        if iri in classes or iri in enum_iris:
            continue
        # A class a document only refers to (a parent, a range, a type) is still
        # a class of this ontology: leaving it out would point the hierarchy at a
        # name the viewer never shows.
        term = Term("iri", iri)
        labels = _literal_entries(index, term, _LABEL)
        classes[iri] = {
            "id": class_ids[iri],
            "iri": iri,
            "label": _pick_label(labels) or class_ids[iri],
            "labels": labels,
            "description": _pick_label(_literal_entries(index, term, _COMMENT)),
            "parents": [],
            "slots": [],
            "implicit": True,
        }

    for iri, entry in classes.items():
        term = Term("iri", iri)
        for obj in _objects(index, term, _SUBCLASS):
            if obj.kind == "iri":
                if obj.value.startswith(_BUILTIN_NAMESPACES):
                    continue
                parent_id = class_ids.get(obj.value) or _local(obj.value)
                if parent_id not in entry["parents"]:
                    entry["parents"].append(parent_id)
            else:
                # A blank node under rdfs:subClassOf is a restriction or a class
                # expression: read it into the axiom section instead of dropping it.
                restriction = _restriction_entry(index, obj, entry["id"], class_ids)
                if restriction is not None:
                    axioms["restrictions"].append(restriction)
                    continue
                expression = _expression_of(index, obj, class_ids=class_ids)
                if expression["op"] in ("unionOf", "intersectionOf", "complementOf", "oneOf"):
                    axioms["classExpressions"].append(
                        {"id": entry["id"], "op": expression["op"], "of": expression["of"]}
                    )
                else:
                    warnings.append(
                        f"{entry['id']}: rdfs:subClassOf has a blank node the reader does not understand"
                    )

    # -------------------------------------------------------------------- slots
    slot_iris = [key[1] for key, kinds in types.items() if key[0] == "iri" and (kinds & slot_types)]
    slot_ids = _assign_ids(slot_iris, warnings, "property")
    slots: dict[str, dict[str, Any]] = {}
    for iri in slot_iris:
        term = Term("iri", iri)
        sid = slot_ids[iri]
        labels = _literal_entries(index, term, _LABEL)
        domains = [obj.value for obj in _objects(index, term, _DOMAIN) if obj.kind == "iri"]
        ranges = [obj.value for obj in _objects(index, term, _RANGE) if obj.kind == "iri"]
        entry: dict[str, Any] = {
            "id": sid,
            "iri": iri,
            "label": _pick_label(labels) or sid,
            "labels": labels,
            "description": _pick_label(_literal_entries(index, term, _COMMENT)),
            "range": (class_ids.get(ranges[0]) or _local(ranges[0])) if ranges else "",
            "ranges": [class_ids.get(value) or _local(value) for value in ranges],
            "domains": [class_ids.get(value) or _local(value) for value in domains],
            "required": None,
            "multivalued": None,
        }
        slots[iri] = entry
        for value in domains:
            owner = classes.get(value)
            if owner is not None and sid not in owner["slots"]:
                owner["slots"].append(sid)

    # A slot's id is its local name unless two IRIs share one — on that clash
    # `_assign_ids` keeps the whole IRI, so a restriction recorded by local name
    # has to be resolved through the IRI it came from, or it matches no slot.

    def _remap_property(entry: Any) -> None:
        if isinstance(entry, dict):
            iri = entry.get("onPropertyIri")
            if isinstance(iri, str) and iri in slot_ids:
                entry["onProperty"] = slot_ids[iri]
            for value in entry.values():
                if isinstance(value, (dict, list)):
                    _remap_property(value)
        elif isinstance(entry, list):
            for item in entry:
                _remap_property(item)

    for section in ("restrictions", "classExpressions"):
        _remap_property(axioms.get(section))

    slot_by_id = {entry["id"]: entry for entry in slots.values()}
    for restriction in axioms["restrictions"]:
        slot = slot_by_id.get(restriction["onProperty"])
        if slot is None:
            continue
        if restriction.get("qualified"):
            # Qualified cardinality is conditional on its filler class, so it
            # must not claim the slot-wide required/multivalued flags. The
            # restriction itself stays in axioms.restrictions with its filler.
            continue
        # A restriction is class-scoped. Letting it set the slot-wide flags only
        # when its class is the slot's domain (or the slot names no domain)
        # keeps one class's minCardinality from claiming "required" for every
        # other class using the property. The per-class fact stays in
        # axioms.restrictions either way.
        on_class = str(restriction.get("onClass") or "")
        domains = [str(domain) for domain in (slot.get("domains") or [])]
        if on_class and domains and on_class not in domains:
            continue
        value = restriction["value"] if isinstance(restriction["value"], int) else 0
        if restriction["kind"] == "minCardinality" and value >= 1:
            slot["required"] = True
        elif restriction["kind"] == "cardinality":
            if value >= 1:
                slot["required"] = True
            slot["multivalued"] = value > 1
        elif restriction["kind"] == "maxCardinality":
            slot["multivalued"] = value > 1

    # ------------------------------------------------------- class-level axioms
    for iri in classes:
        term = Term("iri", iri)
        cid = class_ids[iri]
        for obj in _objects(index, term, _EQUIV_CLASS):
            if obj.kind == "iri" and obj.value.startswith(_BUILTIN_NAMESPACES):
                continue
            expression = _expression_of(index, obj, class_ids=class_ids)
            if expression["op"] == "unknown":
                warnings.append(
                    f"{cid}: owl:equivalentClass has a blank node the reader does not understand"
                )
                continue
            axioms["equivalences"].append({"left": cid, "right": expression})
        for obj in _objects(index, term, _DISJOINT_WITH):
            if obj.kind != "iri" or obj.value.startswith(_BUILTIN_NAMESPACES):
                continue
            pair = [cid, class_ids.get(obj.value) or _local(obj.value)]
            if pair not in axioms["disjoints"] and [pair[1], pair[0]] not in axioms["disjoints"]:
                axioms["disjoints"].append(pair)
        union_head = _first_object(index, term, _DISJOINT_UNION)
        if union_head is not None:
            members = [
                class_ids.get(item.value) or _local(item.value)
                if item.kind == "iri"
                else item.value
                for item in _list_nodes(index, union_head)
            ]
            axioms["classExpressions"].append({"id": cid, "op": "disjointUnionOf", "of": members})
            for position, left in enumerate(members):
                for right in members[position + 1 :]:
                    pair = [left, right]
                    if pair not in axioms["disjoints"] and [right, left] not in axioms["disjoints"]:
                        axioms["disjoints"].append(pair)

    # Equivalences are collected by the class-level loop above, so their
    # onPropertyIri can only be remapped *after* it runs — doing it earlier was
    # a no-op and left a clashing property name pointing at no slot.
    _remap_property(axioms.get("equivalences"))

    for key, kinds in types.items():
        if _ALL_DISJOINT not in kinds:
            continue
        node = Term(*key)
        head = _first_object(index, node, _MEMBERS)
        if head is None:
            continue
        members = [
            class_ids.get(item.value) or _local(item.value) if item.kind == "iri" else item.value
            for item in _list_nodes(index, head)
        ]
        for position, left in enumerate(members):
            for right in members[position + 1 :]:
                pair = [left, right]
                if pair not in axioms["disjoints"] and [right, left] not in axioms["disjoints"]:
                    axioms["disjoints"].append(pair)

    # ---------------------------------------------------- property-level axioms
    for iri in slot_iris:
        term = Term("iri", iri)
        sid = slot_ids[iri]
        for obj in _objects(index, term, _SUB_PROPERTY):
            if obj.kind == "iri":
                pair = [sid, slot_ids.get(obj.value) or _local(obj.value)]
                if pair not in axioms["propertyAxioms"]["subPropertyOf"]:
                    axioms["propertyAxioms"]["subPropertyOf"].append(pair)
        for obj in _objects(index, term, _INVERSE_OF):
            if obj.kind == "iri":
                pair = [sid, slot_ids.get(obj.value) or _local(obj.value)]
                if pair not in axioms["propertyAxioms"]["inverseOf"]:
                    axioms["propertyAxioms"]["inverseOf"].append(pair)
        head = _first_object(index, term, _PROPERTY_CHAIN)
        if head is not None:
            chain = [
                slot_ids.get(item.value) or _local(item.value)
                if item.kind == "iri"
                else item.value
                for item in _list_nodes(index, head)
            ]
            entry_chain = {"property": sid, "chain": chain}
            if entry_chain not in axioms["propertyAxioms"]["chains"]:
                axioms["propertyAxioms"]["chains"].append(entry_chain)
        kinds = types.get(_key(term), set())
        for kind_iri, name in _PROPERTY_CHARACTERISTICS.items():
            if kind_iri in kinds:
                axioms["propertyAxioms"]["characteristics"].append({"property": sid, "kind": name})

    # ---------------------------------------------------- individual-level axioms
    for key, pairs in index.items():
        if key[0] != "iri":
            continue
        for predicate, obj in pairs:
            if obj.kind != "iri":
                continue
            if predicate == _SAME_AS:
                pair = [_local(key[1]), _local(obj.value)]
                if pair not in axioms["individualAxioms"]["sameAs"]:
                    axioms["individualAxioms"]["sameAs"].append(pair)
            elif predicate == _DIFFERENT_FROM:
                pair = [_local(key[1]), _local(obj.value)]
                if pair not in axioms["individualAxioms"]["differentFrom"]:
                    axioms["individualAxioms"]["differentFrom"].append(pair)

    # Individuals (the ABox): a subject typed by something that is not itself
    # vocabulary. owl:NamedIndividual alone says "this is an individual" without
    # saying of what — there is no class to show, so it is not one we list.
    for key, kinds in types.items():
        if key[0] != "iri":
            continue
        # A declaration that is itself vocabulary is not an instance of anything —
        # even when it also carries a non-builtin type (``ex:Person a owl:Class,
        # skos:Concept``): that type says what kind of term it is, not what it
        # instantiates. Without this, a declared class/property would be listed as
        # an individual of ``Concept``/``MetaProperty``.
        if kinds & _CLASS_TYPES or kinds & slot_types:
            continue
        if not any(not kind.startswith(_BUILTIN_NAMESPACES) for kind in kinds):
            continue
        term = Term(*key)
        class_iris_here = [
            obj.value
            for obj in _objects(index, term, RDF + "type")
            if obj.kind == "iri" and not obj.value.startswith(_BUILTIN_NAMESPACES)
        ]
        if not class_iris_here:
            continue
        individual_classes: list[str] = []
        for iri in class_iris_here:
            name = class_ids.get(iri) or _local(iri)
            if name not in individual_classes:
                individual_classes.append(name)
        by_predicate: dict[str, list[str]] = {}
        order: list[str] = []
        for predicate, obj in index.get(key, []):
            if predicate in (RDF + "type", _LABEL, _SAME_AS, _DIFFERENT_FROM, _IMPORTS):
                continue
            if obj.kind == "literal":
                value = obj.value
            elif obj.kind == "iri":
                value = _local(obj.value)
            else:
                # A blank node on an individual is either an OWL axiom (a
                # restriction …) or a structured value. An axiom is not a field;
                # a structured value is expanded rather than dropped.
                if types.get(_key(obj), set()) & _AXIOM_TYPES or _objects(index, obj, _ON_PROPERTY):
                    continue
                value = json.dumps(_bnode_value(index, obj), ensure_ascii=False)
            slot = _local(predicate)
            if slot not in by_predicate:
                by_predicate[slot] = []
                order.append(slot)
            by_predicate[slot].append(value)
        model["individuals"].append(
            {
                "id": _local(key[1]),
                "iri": key[1],
                "label": _pick_label(_literal_entries(index, term, _LABEL)),
                "classes": individual_classes,
                "fields": [{"slot": slot, "values": by_predicate[slot]} for slot in order],
            }
        )

    model["classes"] = list(classes.values())
    model["slots"] = list(slots.values())
    model["enums"] = enums
    if not (classes or slots or enums or model["individuals"]):
        warnings.append("no owl:Class or property declarations were found")
    return _recount(model), warnings


# ----------------------------------------------------------------------- JSON-LD


def _clean(value: str) -> str:
    """A string that can be stored and re-encoded (lone surrogates cannot be)."""
    try:
        value.encode("utf-8")
        return value
    except UnicodeEncodeError:
        return value.encode("utf-8", "replace").decode("utf-8")


def _iri_name(value: str) -> str:
    """A name as a person reads it: a full IRI loses its prefix, a CURIE stays.

    ``_local`` alone would cut a CURIE at its first ``/`` — ``o3:memory/1`` would
    become ``1`` and every memory entry would collapse onto one id.
    """
    return _local(value) if "://" in value else value


#: The same three namespaces in CURIE form: JSON-LD types are not prefix-expanded.
_BUILTIN_CURIES = ("owl:", "rdfs:", "rdf:")


def _is_builtin_type(value: str) -> bool:
    """A builtin type names a kind of term, not a class an individual instantiates."""
    return value.startswith(_BUILTIN_NAMESPACES) or value.startswith(_BUILTIN_CURIES)


def _instance_values(value: Any, out: list[str], depth: int = 0) -> None:
    """Flatten one JSON-LD value into the strings a person reads."""
    if depth > 4 or value is None:
        return
    if isinstance(value, bool):
        out.append("true" if value else "false")
    elif isinstance(value, (int, float)):
        out.append(str(value))
    elif isinstance(value, str):
        out.append(_clean(value))
    elif isinstance(value, list):
        for item in value:
            _instance_values(item, out, depth + 1)
    elif isinstance(value, dict):
        if "@value" in value:
            _instance_values(value.get("@value"), out, depth + 1)
        elif "@list" in value:
            _instance_values(value.get("@list"), out, depth + 1)
        elif "@id" in value and set(value) <= {"@id", "@type"}:
            out.append(_clean(str(value["@id"])))
        else:
            # An embedded object: keep it whole rather than inventing fields. The
            # dump recurses too — a subtree nested near the interpreter's limit
            # must not turn the whole document into a 500.
            try:
                out.append(_clean(json.dumps(value, ensure_ascii=False)))
            except (RecursionError, ValueError):
                out.append("[object nested too deeply to show]")
    else:
        out.append(_clean(str(value)))


def _instance_nodes(document: Any) -> list[Any] | None:
    """The node list an instance document carries, or None when it carries none.

    An empty graph (``{"@graph": []}``) is a node list with nothing in it — that
    is a readable document with zero individuals, not a parse failure.
    """
    if isinstance(document, list):
        return document
    if isinstance(document, dict):
        graph = document.get("@graph")
        if isinstance(graph, list):
            return graph
        if isinstance(graph, dict):
            # JSON-LD lets @graph hold one node object where an array is expected.
            return [graph]
        if "@type" in document:
            return [document]
    return None


def parse_instances(text: str) -> tuple[dict[str, Any], list[str]]:
    """Read a JSON-LD instance graph (the ABox) into the normalized model.

    Each node names an individual with ``@id``, its class(es) with ``@type``, and
    every other key is a field. The document is an ``@graph`` array, an array of
    nodes, or one typed node. A node without ``@id`` or ``@type`` is not an
    individual: it is skipped, and the warning says how many were.

    Raises:
        OntologyParseError: the JSON does not parse or carries no typed node.
    """
    try:
        document = json.loads(text)
    except json.JSONDecodeError as exc:
        raise OntologyParseError(f"{exc.msg} at line {exc.lineno}") from exc
    except RecursionError as exc:
        # A few KB of "[[[[…" nests deeper than the interpreter can follow, and a
        # RecursionError is not a JSONDecodeError: it would escape as a 500.
        raise OntologyParseError("the JSON is nested too deeply to read") from exc
    except ValueError as exc:
        # So is a bare ValueError (a >4300-digit integer literal trips the int
        # string-conversion limit). Both must become a parse-error row, not a 500.
        raise OntologyParseError(str(exc)) from exc
    nodes = _instance_nodes(document)
    if nodes is None:
        raise OntologyParseError("no @graph of typed nodes — this is not a JSON-LD instance document")

    warnings: list[str] = []
    model = empty_model()
    skipped = 0
    for node in nodes:
        if not isinstance(node, dict):
            skipped += 1
            continue
        raw_id = node.get("@id")
        if not isinstance(raw_id, str) or not raw_id.strip():
            skipped += 1
            continue
        raw_types = node.get("@type")
        if isinstance(raw_types, str):
            raw_types = [raw_types]
        classes: list[str] = []
        if isinstance(raw_types, list):
            for item in raw_types:
                if isinstance(item, str) and item.strip():
                    raw = _clean(item.strip())
                    # Same rule as parse_owl: a builtin type (owl:NamedIndividual,
                    # rdfs:Resource …) says what kind of term it is, not a class to
                    # show — and a node typed by nothing else is skipped, not listed.
                    if _is_builtin_type(raw):
                        continue
                    name = _iri_name(raw)
                    if name not in classes:
                        classes.append(name)
        if not classes:
            skipped += 1
            continue
        by_slot: dict[str, list[str]] = {}
        for key, value in node.items():
            if key.startswith("@"):
                # JSON-LD keywords (@id, @type, @context …) are not fields.
                continue
            # Two keys that normalize to one slot (`name` and a full IRI) are one
            # field, as in parse_owl — otherwise merge_models drops the second one.
            values = by_slot.setdefault(_iri_name(_clean(str(key))), [])
            _instance_values(value, values)
        fields = [{"slot": slot, "values": values} for slot, values in by_slot.items()]
        model["individuals"].append(
            {
                # Same normalization as parse_owl (which stores local names): a full
                # IRI becomes its local name, so an ABox declared in both an OWL
                # document and this one merges onto one individual instead of two.
                "id": _iri_name(_clean(raw_id.strip())),
                "label": "",
                "classes": classes,
                "fields": fields,
            }
        )
    if skipped:
        warnings.append(f"{skipped} node(s) without a usable @id/@type were skipped")
    if not model["individuals"]:
        warnings.append("no typed individual nodes were found")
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
    individuals: dict[str, dict[str, Any]] = {}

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
                _carry_extra(existing, item, _CLASS_EXTRA)
                # A class only referenced (never declared) by every source that
                # mentions it stays marked implicit; one source declaring it
                # (no flag) clears that for the merged row below.
                if item.get("implicit"):
                    existing["implicit"] = True
                classes[entry_id] = existing
                merged["classes"].append(existing)
            else:
                for parent in item.get("parents") or []:
                    if str(parent) not in existing["parents"]:
                        existing["parents"].append(str(parent))
                for slot in item.get("slots") or []:
                    if str(slot) not in existing["slots"]:
                        existing["slots"].append(str(slot))
                _carry_extra(existing, item, _CLASS_EXTRA)
                if not item.get("implicit"):
                    existing.pop("implicit", None)
        for item in model.get("slots") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            slot_id = str(item["id"])
            incoming = _slot_row(slot_id, item)
            existing = slots.get(slot_id)
            if existing is None:
                slots[slot_id] = incoming
                merged["slots"].append(incoming)
                continue
            if existing.get("implicit") and not incoming.get("implicit"):
                # A slot some class named but no source declared is a placeholder:
                # a real declaration replaces it. Without this, merging LinkML
                # modules root-first would let a bare reference hide the slot the
                # imported module actually defines.
                existing.clear()
                existing.update(incoming)
                continue
            if incoming.get("implicit"):
                # …and a placeholder never overwrites a declaration either.
                continue
            _carry_extra(existing, incoming, _SLOT_EXTRA)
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
        for item in model.get("individuals") or []:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            individual_id = str(item["id"])
            entry = individuals.get(individual_id)
            if entry is None:
                entry = {
                    "id": individual_id,
                    "label": str(item.get("label") or ""),
                    "classes": [str(name) for name in item.get("classes") or []],
                    "fields": [],
                }
                _carry_extra(entry, item, ("iri",))
                individuals[individual_id] = entry
                merged["individuals"].append(entry)
            else:
                for name in item.get("classes") or []:
                    if str(name) not in entry["classes"]:
                        entry["classes"].append(str(name))
                _carry_extra(entry, item, ("iri",))
            known = {field["slot"] for field in entry["fields"]}
            for field in item.get("fields") or []:
                if not isinstance(field, dict) or not field.get("slot"):
                    continue
                slot = str(field["slot"])
                if slot in known:
                    continue
                known.add(slot)
                entry["fields"].append(
                    {"slot": slot, "values": [str(value) for value in field.get("values") or []]}
                )
        _merge_axioms(merged["axioms"], model.get("axioms"))
        for warning in model.get("warnings") or []:
            warnings.append(f"{fmt}: {warning}")

    return _recount(merged), warnings


#: Optional fields a later source may carry that the first source lacked.
_CLASS_EXTRA = ("iri", "labels")
_SLOT_EXTRA = ("iri", "labels", "domains", "ranges")


def _carry_extra(existing: dict[str, Any], item: dict[str, Any], keys: tuple[str, ...]) -> None:
    """Copy the optional fields a later source carries, when the first lacked them."""
    for key in keys:
        if key in item and existing.get(key) in (None, "", []):
            existing[key] = item[key]


def _slot_row(slot_id: str, item: dict[str, Any]) -> dict[str, Any]:
    """One slot row in the merged model's shape (placeholder flag included)."""
    entry: dict[str, Any] = {
        "id": slot_id,
        "label": str(item.get("label") or slot_id),
        "description": str(item.get("description") or ""),
        "range": str(item.get("range") or ""),
        "required": item.get("required") if isinstance(item.get("required"), bool) else None,
        "multivalued": item.get("multivalued") if isinstance(item.get("multivalued"), bool) else None,
    }
    if item.get("implicit"):
        entry["implicit"] = True
    _carry_extra(entry, item, _SLOT_EXTRA)
    return entry


def _merge_axioms(target: dict[str, Any], incoming: Any) -> None:
    """Union two axiom sections: the same axiom stated twice is still one axiom."""
    if not isinstance(incoming, dict):
        return
    for key in ("restrictions", "equivalences", "disjoints", "classExpressions"):
        for item in incoming.get(key) or []:
            if item not in target[key]:
                target[key].append(item)
    for section in ("propertyAxioms", "individualAxioms"):
        source = incoming.get(section)
        if not isinstance(source, dict):
            continue
        for key, items in source.items():
            bucket = target[section].get(key)
            if bucket is None or not isinstance(items, list):
                continue
            for item in items:
                if item not in bucket:
                    bucket.append(item)
    for item in incoming.get("imports") or []:
        if isinstance(item, dict) and item not in target["imports"]:
            target["imports"].append(item)
