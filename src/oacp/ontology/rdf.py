"""The RDF graph under an OWL document: read any serialization, keep the triples.

Turtle goes to the panel's own reader first — it reports the line it stopped
on, which rdflib does not. Every other serialization (RDF/XML, JSON-LD,
N-Triples) goes through rdflib, and the result is the same ``(subject,
predicate, object)`` triples the OWL reader normalizes. The reasoners take an
rdflib ``Graph`` built from the same text.

Why rdflib now and not the tiny reader alone: OWL 2 is an RDF graph, not a
class-property table. Axioms live in blank nodes and lists, and the reasoners
pose the graph's own questions back to us.
"""

from __future__ import annotations

from typing import Any

from .turtle import OWL, RDF, RDFS, XSD, Term, TurtleError, parse_turtle

#: The serializations rdflib is asked to read, after our own Turtle reader.
SERIALIZATIONS = ("turtle", "xml", "json-ld", "nt")


class RdfError(ValueError):
    """The document is not RDF this reader can read."""


def sniff_format(text: str) -> str:
    """Guess the serialization from the document's first visible characters."""
    head = text.lstrip()[:800]
    if not head:
        return "turtle"
    if head[0] in "{[":
        return "json-ld"
    lowered = head.lower()
    if lowered.startswith("<?xml") or "<rdf:rdf" in lowered or lowered.startswith("<rdf:"):
        return "xml"
    return "turtle"


def _rdflib() -> Any:
    try:
        import rdflib
    except ImportError as exc:  # pragma: no cover - rdflib is a declared dependency
        raise RdfError("rdflib is not installed") from exc
    return rdflib


def load_graph(text: str, fmt: str = "") -> Any:
    """Parse RDF text (any serialization) into an rdflib ``Graph``.

    With ``fmt`` given, only that serialization is tried. Without it the
    document is sniffed first and the rest are fallbacks, so a document that
    arrives mislabelled still reads.
    """
    rdflib = _rdflib()
    if fmt:
        order = [fmt]
    else:
        guess = sniff_format(text)
        order = [guess] + [other for other in SERIALIZATIONS if other != guess]
    last: Exception | None = None
    for candidate in order:
        graph = rdflib.Graph()
        try:
            graph.parse(data=text, format=candidate)
        except Exception as exc:  # rdflib raises parser-specific exception types
            last = exc
            continue
        return graph
    raise RdfError(str(last) if last is not None else "no RDF serialization matched")


def graph_triples(graph: Any) -> list[tuple[Term, Term, Term]]:
    """An rdflib graph as the panel's own ``Term`` triples."""
    triples: list[tuple[Term, Term, Term]] = []
    for subject, predicate, obj in graph:
        triples.append((_term(subject), _term(predicate), _term(obj)))
    return triples


def _term(node: Any) -> Term:
    from rdflib import BNode, Literal, URIRef

    if isinstance(node, URIRef):
        return Term("iri", str(node))
    if isinstance(node, BNode):
        # Prefix so a graph's blank nodes can never collide with the fresh ones
        # the Turtle reader makes (``b1``, ``b2`` …).
        return Term("bnode", f"rdf{node}")
    if isinstance(node, Literal):
        return Term(
            "literal",
            str(node),
            datatype=str(node.datatype) if node.datatype else "",
            lang=str(node.language) if node.language else "",
        )
    return Term("literal", str(node))


def parse_rdf(text: str) -> list[tuple[Term, Term, Term]]:
    """Read RDF text in any serialization into triples.

    Turtle goes to the panel's own reader first so a broken document reports
    the line it broke on; anything else — and Turtle our reader refuses but a
    full parser accepts — goes through rdflib.
    """
    try:
        return parse_turtle(text)
    except TurtleError as turtle_error:
        try:
            return graph_triples(load_graph(text))
        except Exception as exc:  # noqa: BLE001
            # For a document that is not Turtle, rdflib's diagnostic names its
            # own format's problem; the Turtle reader's "line 1: unexpected
            # character '<'" would point at the wrong thing.
            if sniff_format(text) != "turtle":
                raise RdfError(str(exc)) from exc
            raise turtle_error from None


def imports_of(triples: list[tuple[Term, Term, Term]]) -> list[str]:
    """The ``owl:imports`` IRIs a document names, in document order."""
    found: list[str] = []
    predicate = OWL + "imports"
    for _subject, verb, obj in triples:
        if verb.value == predicate and obj.kind == "iri" and obj.value not in found:
            found.append(obj.value)
    return found


def _node(term: Term) -> Any:
    """One panel ``Term`` as the rdflib node of the same meaning."""
    from rdflib import BNode, Literal, URIRef

    if term.kind == "iri":
        return URIRef(term.value)
    if term.kind == "bnode":
        return BNode(term.value)
    datatype = URIRef(term.datatype) if term.datatype else None
    return Literal(term.value, datatype=datatype, lang=term.lang or None)


def to_graph(triples: list[tuple[Term, Term, Term]]) -> Any:
    """An rdflib ``Graph`` built from the panel's own Term triples.

    The service keeps one graph per OWL source (it is what ``owl:imports``
    resolution and the reasoners both operate on) while the normalizer still
    speaks ``Term`` triples — this is the single conversion point.
    """
    rdflib = _rdflib()
    graph = rdflib.Graph()
    for subject, predicate, obj in triples:
        graph.add((_node(subject), _node(predicate), _node(obj)))
    return graph


def imports_of_graph(graph: Any) -> list[str]:
    """The ``owl:imports`` IRIs an rdflib graph names, in triple order."""
    from rdflib import URIRef

    predicate = URIRef(OWL + "imports")
    found: list[str] = []
    for _subject, _verb, obj in graph.triples((None, predicate, None)):
        if isinstance(obj, URIRef) and str(obj) not in found:
            found.append(str(obj))
    return found


__all__ = [
    "OWL",
    "RDF",
    "RDFS",
    "XSD",
    "RdfError",
    "SERIALIZATIONS",
    "graph_triples",
    "imports_of",
    "imports_of_graph",
    "load_graph",
    "parse_rdf",
    "sniff_format",
    "to_graph",
]
