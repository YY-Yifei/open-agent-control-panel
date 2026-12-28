"""A small Turtle reader: enough to read an OWL ontology's class/property table.

Not an RDF engine. No reasoning, no datatype coercion, no ``owl:imports``
following (following an import would let one document make the panel fetch any
address it names). What it does read is the grammar ontologies are written in —
``@prefix``/``PREFIX``, IRIs, prefixed names, ``a``, ``;``/``,`` lists, literals
with language tags and datatypes, blank-node property lists and collections —
into ``(subject, predicate, object)`` triples.

Anything it cannot read raises :class:`TurtleError` with the line it stopped
at, so the panel can say *where* the document stopped making sense instead of
showing an empty table.

The reader is stdlib only on purpose: pulling in rdflib (several MB) to draw a
five-row table would make "view the ontology" cost more than the whole panel.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
OWL = "http://www.w3.org/2002/07/owl#"
XSD = "http://www.w3.org/2001/XMLSchema#"

RDF_TYPE = RDF + "type"
RDF_FIRST = RDF + "first"
RDF_REST = RDF + "rest"
RDF_NIL = RDF + "nil"


class TurtleError(ValueError):
    """The text is not Turtle we can read; ``line`` says where it stopped."""

    def __init__(self, message: str, line: int = 0) -> None:
        self.line = line
        super().__init__(f"line {line}: {message}" if line else message)


@dataclass(frozen=True)
class Term:
    """An RDF term: an IRI, a blank node, or a literal."""

    kind: str  # "iri" | "bnode" | "literal"
    value: str
    datatype: str = ""
    lang: str = ""


# One token per match. Order matters: directives beat ``@lang`` (``@prefix`` would
# otherwise scan as a language tag), IRIs beat punctuation, and a prefixed name
# may not end with a dot — that dot belongs to the statement.
_TOKEN = re.compile(
    r"""
      (?P<space>\s+)
    | (?P<comment>\#[^\n]*)
    | (?P<iri><[^<>"{}|^`\\\x00-\x20]*>)
    | (?P<longdouble>\"\"\"(?:[^"\\]|\\.|\"(?!\"\"))*\"\"\")
    | (?P<longsingle>'''(?:[^'\\]|\\.|'(?!''))*''')
    | (?P<string>\"(?:[^"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*')
    | (?P<directive>@prefix|@base)
    | (?P<lang>@[A-Za-z]+(?:-[A-Za-z0-9]+)*)
    | (?P<bnode>_:[A-Za-z0-9_][\w.-]*)
    | (?P<datatype>\^\^)
    | (?P<number>[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?)
    | (?P<pname>(?:[A-Za-z_][\w-]*)?:(?:[\w%-]+(?:\.[\w%-]+)*)?)
    | (?P<word>[A-Za-z_][\w-]*)
    | (?P<punct>[.;,\[\]()])
    """,
    re.VERBOSE | re.UNICODE,
)

_ESCAPE = re.compile(r"\\(u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)", re.DOTALL)

_SIMPLE_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    '"': '"',
    "'": "'",
    "\\": "\\",
}


def _tokenize(text: str) -> list[tuple[str, str, int]]:
    tokens: list[tuple[str, str, int]] = []
    pos = 0
    line = 1
    while pos < len(text):
        match = _TOKEN.match(text, pos)
        if match is None:
            raise TurtleError(f"unexpected character {text[pos]!r}", line)
        kind = match.lastgroup or ""
        value = match.group()
        if kind not in ("space", "comment"):
            tokens.append((kind, value, line))
        line += value.count("\n")
        pos = match.end()
    return tokens


def _unescape(text: str) -> str:
    """Strip the quotes and decode the escapes inside a literal."""

    def replace(match: re.Match[str]) -> str:
        body = match.group(1)
        if body[0] in ("u", "U"):
            try:
                return chr(int(body[1:], 16))
            except ValueError:
                return match.group(0)
        return _SIMPLE_ESCAPES.get(body, match.group(0))

    decoded = _ESCAPE.sub(replace, text)
    # ``\uD83D\uDE00`` is how many serializers spell one (non-BMP) character, and a
    # lone surrogate cannot be encoded as UTF-8 at all: it would come back as a
    # 500 from the JSON/SQLite write further down. Round-tripping through UTF-16
    # combines the pairs and turns anything left into the replacement character.
    return decoded.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


class _Parser:
    """Recursive-descent over the token stream, emitting triples as it goes."""

    def __init__(self, tokens: list[tuple[str, str, int]]) -> None:
        self.tokens = tokens
        self.pos = 0
        self.prefixes: dict[str, str] = {}
        self.base = ""
        self.triples: list[tuple[Term, Term, Term]] = []
        self._blanks = 0

    # ------------------------------------------------------------------ tokens

    def _peek(self, offset: int = 0) -> tuple[str, str, int]:
        index = self.pos + offset
        if index < len(self.tokens):
            return self.tokens[index]
        line = self.tokens[-1][2] if self.tokens else 1
        return ("eof", "", line)

    def _take(self) -> tuple[str, str, int]:
        token = self._peek()
        self.pos += 1
        return token

    def _expect_punct(self, value: str) -> None:
        kind, text, line = self._take()
        if kind != "punct" or text != value:
            raise TurtleError(f"expected {value!r}, found {text or 'end of input'!r}", line)

    def _fresh(self) -> str:
        self._blanks += 1
        return f"b{self._blanks}"

    # ----------------------------------------------------------------- grammar

    def parse(self) -> list[tuple[Term, Term, Term]]:
        while self._peek()[0] != "eof":
            self._directive_or_statement()
        return self.triples

    def _directive_or_statement(self) -> None:
        kind, text, line = self._peek()
        lower = text.lower()
        if kind == "directive" and lower == "@prefix":
            self._take()
            self._prefix_body(line)
            self._expect_punct(".")
            return
        if kind == "directive" and lower == "@base":
            self._take()
            self.base = self._take_iri(line)
            self._expect_punct(".")
            return
        if kind == "word" and lower == "prefix":
            self._take()
            self._prefix_body(line)
            return
        if kind == "word" and lower == "base":
            self._take()
            self.base = self._take_iri(line)
            return
        self._statement()

    def _prefix_body(self, line: int) -> None:
        kind, text, _ = self._take()
        if kind != "pname" or not text.endswith(":"):
            raise TurtleError("a prefix declaration needs a name ending in ':'", line)
        prefix = text[:-1]
        kind, text, iri_line = self._take()
        if kind != "iri":
            raise TurtleError("a prefix declaration needs an <IRI>", iri_line)
        self.prefixes[prefix] = text[1:-1]

    def _take_iri(self, line: int) -> str:
        kind, text, iri_line = self._take()
        if kind != "iri":
            raise TurtleError("expected an <IRI>", line or iri_line)
        return self._absolute(text[1:-1])

    def _absolute(self, value: str) -> str:
        if self.base and "://" not in value and not value.startswith("urn:"):
            from urllib.parse import urljoin

            return urljoin(self.base, value)
        return value

    def _statement(self) -> None:
        subject = self._subject()
        self._predicate_object_list(subject)
        self._expect_punct(".")

    def _subject(self) -> Term:
        kind, text, line = self._take()
        if kind == "punct" and text == "[":
            return self._blank_node_property_list(line)
        if kind == "punct" and text == "(":
            return self._collection(line)
        return self._iri_or_bnode(kind, text, line)

    def _iri_or_bnode(self, kind: str, text: str, line: int) -> Term:
        if kind == "iri":
            return Term("iri", self._absolute(text[1:-1]))
        if kind == "pname":
            return Term("iri", self._expand(text, line))
        if kind == "bnode":
            return Term("bnode", text[2:])
        raise TurtleError(f"expected an IRI, a prefixed name or a blank node, found {text!r}", line)

    def _expand(self, text: str, line: int) -> str:
        prefix, _, local = text.partition(":")
        if prefix not in self.prefixes:
            raise TurtleError(f"unknown prefix {prefix!r} — declare it with @prefix", line)
        return self.prefixes[prefix] + local

    def _predicate_object_list(self, subject: Term) -> None:
        while True:
            verb = self._verb()
            self._object_list(subject, verb)
            while self._peek()[0] == "punct" and self._peek()[1] == ";":
                self._take()
            nxt = self._peek()
            if nxt[0] == "punct" and nxt[1] in (".", "]"):
                return
            if nxt[0] == "eof":
                return

    def _verb(self) -> Term:
        kind, text, line = self._take()
        if kind == "word" and text == "a":
            return Term("iri", RDF_TYPE)
        if kind in ("iri", "pname"):
            return self._iri_or_bnode(kind, text, line)
        raise TurtleError(f"expected a predicate, found {text or 'end of input'!r}", line)

    def _object_list(self, subject: Term, verb: Term) -> None:
        self.triples.append((subject, verb, self._object()))
        while self._peek()[0] == "punct" and self._peek()[1] == ",":
            self._take()
            self.triples.append((subject, verb, self._object()))

    def _object(self) -> Term:
        kind, text, line = self._take()
        if kind == "punct" and text == "[":
            return self._blank_node_property_list(line)
        if kind == "punct" and text == "(":
            return self._collection(line)
        if kind in ("string", "longdouble", "longsingle"):
            return self._literal(kind, text, line)
        if kind == "number":
            datatype = XSD + ("double" if ("e" in text or "E" in text) else "decimal" if "." in text else "integer")
            return Term("literal", text, datatype=datatype)
        if kind == "word" and text.lower() in ("true", "false"):
            return Term("literal", text.lower(), datatype=XSD + "boolean")
        if kind in ("iri", "pname", "bnode"):
            return self._iri_or_bnode(kind, text, line)
        raise TurtleError(f"expected an object, found {text or 'end of input'!r}", line)

    def _literal(self, kind: str, text: str, line: int) -> Term:
        if kind == "longdouble":
            body = text[3:-3]
        elif kind == "longsingle":
            body = text[3:-3]
        else:
            body = text[1:-1]
        value = _unescape(body)
        nxt = self._peek()
        if nxt[0] == "lang":
            self._take()
            return Term("literal", value, lang=nxt[1][1:])
        if nxt[0] == "datatype":
            self._take()
            dkind, dtext, dline = self._take()
            if dkind not in ("iri", "pname"):
                raise TurtleError("^^ must be followed by a datatype IRI", dline)
            return Term("literal", value, datatype=self._iri_or_bnode(dkind, dtext, dline).value)
        return Term("literal", value)

    def _blank_node_property_list(self, line: int) -> Term:
        node = Term("bnode", self._fresh())
        nxt = self._peek()
        if nxt[0] == "punct" and nxt[1] == "]":
            self._take()
            return node
        self._predicate_object_list(node)
        self._expect_punct("]")
        return node

    def _collection(self, line: int) -> Term:
        items: list[Term] = []
        while True:
            nxt = self._peek()
            if nxt[0] == "eof":
                raise TurtleError("unterminated collection", line)
            if nxt[0] == "punct" and nxt[1] == ")":
                self._take()
                break
            items.append(self._object())
        if not items:
            return Term("iri", RDF_NIL)
        head = Term("bnode", self._fresh())
        current = head
        for index, item in enumerate(items):
            self.triples.append((current, Term("iri", RDF_FIRST), item))
            if index == len(items) - 1:
                self.triples.append((current, Term("iri", RDF_REST), Term("iri", RDF_NIL)))
            else:
                nxt_node = Term("bnode", self._fresh())
                self.triples.append((current, Term("iri", RDF_REST), nxt_node))
                current = nxt_node
        return head


def parse_turtle(text: str) -> list[tuple[Term, Term, Term]]:
    """Read Turtle text into triples; raises :class:`TurtleError` on bad input."""
    return _Parser(_tokenize(text)).parse()
