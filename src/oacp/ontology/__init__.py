"""The ontology a card declares: reading the declaration, fetching and parsing the sources.

Everything expensive happens here and nowhere else. The panel route, the
assistant tool and the viewer all read one normalized model:

    {"title", "description",
     "classes":     [{"id", "label", "description", "parents": [id], "slots": [id]}],
     "slots":       [{"id", "label", "description", "range", "required", "multivalued"}],
     "enums":       [{"id", "label", "description", "values": [str]}],
     "individuals": [{"id", "label", "classes": [id], "fields": [{"slot", "values": [str]}]}],
     "counts":      {"classes", "slots", "enums", "individuals"}}

Three formats feed it — LinkML YAML (the shape), OWL Turtle (the axioms) and
JSON-LD (the individuals) — and a source that cannot be read never takes the
page down with it: its row carries an error code, the raw text stays viewable,
and the other sources still show.
"""

from .service import OntologyService
from .parse import (
    OntologyParseError,
    empty_model,
    merge_models,
    parse_instances,
    parse_linkml,
    parse_linkml_module,
    parse_owl,
)

__all__ = [
    "OntologyParseError",
    "OntologyService",
    "empty_model",
    "merge_models",
    "parse_instances",
    "parse_linkml",
    "parse_linkml_module",
    "parse_owl",
]
