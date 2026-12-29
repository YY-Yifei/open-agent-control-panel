"""The ontology an agent declares: reading the declaration, parsing, caching, serving.

Three things are pinned here, and they are the three that would silently rot:

* the declaration is read from the card and nothing else (absent vs declared);
* the two formats normalize into the same model — a class is a class, whether it
  came from LinkML YAML or OWL Turtle;
* a source that cannot be fetched or parsed is a *row with an error*, never a
  failed page, and the raw document stays viewable.
"""

from __future__ import annotations

import json

import httpx
import pytest

from conftest import FakeFetcher, make_card
from oacp.adp import card as cardmod
from oacp.adp.fetcher import Document, FetchError, GuardedFetcher
from oacp.app import create_app
from oacp.config import Settings
from oacp.ontology import (
    OntologyParseError,
    merge_models,
    parse_instances,
    parse_linkml,
    parse_owl,
)
from oacp.ontology.parse import _instance_values
from oacp.ontology.turtle import TurtleError, parse_turtle

CARD_URL = "https://agent.example.com/.well-known/agent-card.json"
LINKML_URL = "https://agent.example.com/ontology/schema.yaml"
OWL_URL = "https://agent.example.com/ontology/ontology.ttl"
INSTANCES_URL = "https://agent.example.com/ontology/instances.jsonld"

LINKML = """
id: https://example.org/person
name: person
title: Person ontology
description: People and their status
prefixes:
  linkml: https://w3id.org/linkml/
default_range: string
classes:
  Agent:
    description: Anything that can act
    slots:
      - name
  Person:
    description: A human being
    is_a: Agent
    slots:
      - name
      - age
    attributes:
      email:
        range: string
        required: true
slots:
  name:
    description: Display name
    range: string
    required: true
  age:
    range: integer
enums:
  Status:
    permissible_values:
      active:
      retired:
"""

OWL = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <https://example.org/onto#> .

<https://example.org/onto> a owl:Ontology ;
    rdfs:label "Person ontology" ;
    rdfs:comment "People and their status" .

ex:Agent a owl:Class ;
    rdfs:label "Agent"@en .

ex:Person a owl:Class ;
    rdfs:label "Person" ;
    rdfs:comment "A human being" ;
    rdfs:subClassOf ex:Agent .

ex:name a owl:DatatypeProperty ;
    rdfs:label "Name" ;
    rdfs:domain ex:Person ;
    rdfs:range xsd:string .

ex:Status a owl:Class ;
    rdfs:label "Status" ;
    owl:oneOf ( ex:active ex:retired ) .
"""


INSTANCES = json.dumps(
    {
        "@context": {"@vocab": "https://example.org/onto#", "ex": "https://example.org/onto#"},
        "@graph": [
            {
                "@id": "ex:alice",
                "@type": "Person",
                "name": "Alice",
                "age": 42,
                "active": True,
                "tag": ["a", "b"],
                "friend": {"@id": "ex:bob"},
            },
            {"@id": "ex:bob", "@type": "Person", "name": "Bob"},
        ],
    }
)


def ontology_card(**params) -> dict:
    card = make_card()
    card["capabilities"] = {
        "streaming": False,
        "pushNotifications": False,
        "extensions": [
            {
                "uri": cardmod.ONTOLOGY_EXTENSION_URI,
                "description": "Agent ontology",
                "required": False,
                "params": params,
            }
        ],
    }
    return card


class FakeBytesFetcher:
    """Stands in for the ontology's GuardedFetcher (no network in tests)."""

    def __init__(self, bodies: dict[str, bytes] | None = None, failures: dict[str, str] | None = None) -> None:
        self.bodies = dict(bodies or {})
        self.failures = dict(failures or {})
        self.calls: list[str] = []

    def fetch(self, url: str, *, expect_json: bool = True) -> Document:
        assert expect_json is False, "an ontology source is not JSON"
        self.calls.append(url)
        if url in self.failures:
            raise FetchError("CARD_UNREACHABLE", self.failures[url])
        if url not in self.bodies:
            raise FetchError("CARD_UNREACHABLE", f"no document served at {url}")
        body = self.bodies[url]
        return Document(url=url, status=200, body=body, payload={}, latency_ms=1)


def _register(client, fetcher: FakeFetcher, card: dict) -> str:
    fetcher.cards[CARD_URL] = card
    created = client.post("/v1/agents", json={"url": CARD_URL})
    assert created.status_code == 201, created.text
    return created.json()["id"]


def _settings(tmp_path) -> Settings:
    return Settings(
        db_path=str(tmp_path / "ontology.db"),
        probe_enabled=False,
        allow_private_agents=True,
        register_per_hour=1000,
        a2a_timeout=5.0,
    )


# ------------------------------------------------------------------- declaration


def test_a_card_without_the_extension_declares_nothing() -> None:
    assert cardmod.ontology_sources(make_card()) == {"state": "absent"}


def test_a_card_declares_both_sources() -> None:
    declaration = cardmod.ontology_sources(ontology_card(linkml=LINKML_URL, owl=OWL_URL))
    assert declaration["state"] == "declared"
    assert declaration["sources"] == [
        {"format": "linkml", "url": LINKML_URL, "problem": ""},
        {"format": "owl", "url": OWL_URL, "problem": ""},
    ]


def test_a_card_declares_the_instances_source_too() -> None:
    declaration = cardmod.ontology_sources(
        ontology_card(instances="ontology/instances.jsonld"), base_url=CARD_URL
    )
    assert declaration["sources"] == [
        {
            "format": "instances",
            "url": "https://agent.example.com/.well-known/ontology/instances.jsonld",
            "problem": "",
        }
    ]


def test_relative_urls_resolve_against_the_card_address() -> None:
    declaration = cardmod.ontology_sources(
        ontology_card(linkml="ontology/schema.yaml"), base_url=CARD_URL
    )
    assert declaration["sources"][0]["url"] == "https://agent.example.com/.well-known/ontology/schema.yaml"


def test_a_non_http_url_is_kept_as_a_problem_not_dropped() -> None:
    declaration = cardmod.ontology_sources(ontology_card(owl="javascript:alert(1)"))
    assert declaration["state"] == "declared"
    assert declaration["sources"][0]["problem"] == "bad_url"


def test_an_extension_without_usable_params_declares_nothing() -> None:
    card = ontology_card()
    card["capabilities"]["extensions"][0]["params"] = {"other": "x"}
    assert cardmod.ontology_sources(card) == {"state": "absent"}


# ----------------------------------------------------------------------- LinkML


def test_linkml_normalizes_classes_slots_and_enums() -> None:
    model, warnings = parse_linkml(LINKML)
    assert model["title"] == "Person ontology"
    assert model["description"] == "People and their status"
    classes = {item["id"]: item for item in model["classes"]}
    assert classes["Person"]["parents"] == ["Agent"]
    assert classes["Person"]["slots"] == ["name", "age", "email"]
    assert classes["Agent"]["slots"] == ["name"]
    slots = {item["id"]: item for item in model["slots"]}
    assert slots["name"]["required"] is True
    assert slots["age"]["range"] == "integer"
    # An attribute is a slot too — otherwise the class shows a field with no row.
    assert slots["email"]["range"] == "string"
    assert slots["email"]["required"] is True
    assert model["enums"] == [
        {"id": "Status", "label": "Status", "description": "", "values": ["active", "retired"]}
    ]
    assert model["counts"] == {"classes": 2, "slots": 3, "enums": 1, "individuals": 0}
    assert warnings == []


def test_linkml_reports_where_the_yaml_broke() -> None:
    with pytest.raises(OntologyParseError) as caught:
        parse_linkml("classes:\n  Person:\n    is_a: [unterminated\n")
    assert "line" in str(caught.value)


def test_linkml_refuses_a_document_that_is_not_a_schema() -> None:
    with pytest.raises(OntologyParseError):
        parse_linkml("just: a mapping\n")


# --------------------------------------------------------------------------- OWL


def test_owl_normalizes_classes_properties_and_enums() -> None:
    model, warnings = parse_owl(OWL)
    assert model["title"] == "Person ontology"
    classes = {item["id"]: item for item in model["classes"]}
    assert classes["Person"]["parents"] == ["Agent"]
    assert classes["Person"]["description"] == "A human being"
    assert classes["Person"]["slots"] == ["name"]  # from rdfs:domain
    assert classes["Agent"]["label"] == "Agent"
    slots = {item["id"]: item for item in model["slots"]}
    assert slots["name"]["range"] == "string"
    assert slots["name"]["required"] is None  # OWL states no cardinality here
    assert model["enums"][0]["id"] == "Status"
    assert model["enums"][0]["values"] == ["active", "retired"]
    assert warnings == []


def test_owl_does_not_follow_imports_and_says_so() -> None:
    text = OWL + "\n<https://example.org/onto> owl:imports <https://elsewhere.example/other.ttl> .\n"
    model, warnings = parse_owl(text)
    assert any("imports not followed" in warning for warning in warnings)
    assert model["counts"]["classes"] == 2


def test_owl_reports_the_line_the_turtle_broke_on() -> None:
    with pytest.raises(OntologyParseError) as caught:
        parse_owl("@prefix ex: <https://example.org/> .\nex:Person a owl:Class .\n")
    assert "line" in str(caught.value)


def test_turtle_reads_lists_literals_and_blank_nodes() -> None:
    triples = parse_turtle(
        "@prefix ex: <https://example.org/> .\n"
        "ex:a ex:p \"text\"@en, 42, true ; ex:q [ ex:r ex:s ] .\n"
    )
    assert len(triples) == 5
    assert any(term.kind == "literal" and term.lang == "en" for _, _, term in triples)
    assert any(term.kind == "bnode" for _, _, term in triples)


def test_owl_lists_the_individuals_typed_by_a_class() -> None:
    text = OWL + """
ex:alice a ex:Person ;
    rdfs:label "Alice" ;
    ex:name "Alice" ;
    ex:knows ex:bob ;
    ex:hasAddress [ ex:street "Main" ] .
ex:bob a ex:Person .
"""
    model, warnings = parse_owl(text)
    people = {item["id"]: item for item in model["individuals"]}
    assert set(people) == {"alice", "bob"}
    assert people["alice"]["classes"] == ["Person"]
    assert people["alice"]["label"] == "Alice"
    # A blank node is an OWL structure, not a field value: no empty `hasAddress` row.
    assert people["alice"]["fields"] == [
        {"slot": "name", "values": ["Alice"]},
        {"slot": "knows", "values": ["bob"]},
    ]
    assert model["counts"]["classes"] == 2  # a class declaration is not an individual
    assert warnings == []


def test_owl_does_not_list_a_vocabulary_declaration_as_an_individual() -> None:
    # A term that is itself vocabulary is not an instance of anything — even when
    # it carries a non-builtin type as well (`skos:Concept` says what kind of
    # term it is, not what it instantiates).
    text = (
        OWL
        + '@prefix skos: <http://www.w3.org/2004/02/skos/core#> .\n'
        'ex:Person a owl:Class, skos:Concept .\n'
        'ex:name a owl:DatatypeProperty, skos:Concept .\n'
        'ex:alice a ex:Person ;\n'
        '    ex:name "Alice" .\n'
    )
    model, warnings = parse_owl(text)
    assert [item["id"] for item in model["individuals"]] == ["alice"]
    assert model["counts"] == {"classes": 2, "slots": 1, "enums": 1, "individuals": 1}
    assert warnings == []


def test_turtle_rejects_an_undeclared_prefix() -> None:
    with pytest.raises(TurtleError) as caught:
        parse_turtle("ex:Person a <http://www.w3.org/2002/07/owl#Class> .\n")
    assert "unknown prefix" in str(caught.value)


# -------------------------------------------------------------------- JSON-LD


def test_instances_normalize_individuals_and_their_fields() -> None:
    # A CURIE id keeps its slash: `o3:memory/1` must not collapse to `1`.
    model, warnings = parse_instances(INSTANCES)
    assert warnings == []
    people = {item["id"]: item for item in model["individuals"]}
    assert people["ex:alice"]["classes"] == ["Person"]
    assert people["ex:alice"]["fields"] == [
        {"slot": "name", "values": ["Alice"]},
        {"slot": "age", "values": ["42"]},
        {"slot": "active", "values": ["true"]},
        {"slot": "tag", "values": ["a", "b"]},
        {"slot": "friend", "values": ["ex:bob"]},
    ]
    assert model["counts"] == {"classes": 0, "slots": 0, "enums": 0, "individuals": 2}


def test_instances_flatten_typed_values_and_keep_nested_objects() -> None:
    text = json.dumps(
        {
            "@graph": [
                {
                    "@id": "ex:1",
                    "@type": ["Person", "Agent"],
                    "name": {"@value": "Alice"},
                    "tags": {"@list": ["a", "b"]},
                    "stats": {"events": 3},
                }
            ]
        }
    )
    model, _ = parse_instances(text)
    person = model["individuals"][0]
    assert person["classes"] == ["Person", "Agent"]
    fields = {field["slot"]: field["values"] for field in person["fields"]}
    assert fields["name"] == ["Alice"]
    assert fields["tags"] == ["a", "b"]
    assert fields["stats"] == ['{"events": 3}']


def test_instances_skip_nodes_without_id_or_type_and_say_how_many() -> None:
    text = json.dumps({"@graph": [{"@id": "ex:1"}, {"@type": "A"}, "not a node"]})
    model, warnings = parse_instances(text)
    assert model["individuals"] == []
    assert any("3 node(s) without a usable @id/@type" in warning for warning in warnings)


def test_instances_read_a_graph_that_holds_one_node_object() -> None:
    text = json.dumps({"@graph": {"@id": "ex:1", "@type": "Person", "name": "Alice"}})
    model, warnings = parse_instances(text)
    assert warnings == []
    assert [item["id"] for item in model["individuals"]] == ["ex:1"]
    assert model["individuals"][0]["fields"] == [{"slot": "name", "values": ["Alice"]}]


def test_instances_skip_builtin_types_like_parse_owl() -> None:
    # owl:NamedIndividual says 'this is an individual' without saying of what:
    # it is neither a class to show nor enough to list the node at all.
    text = json.dumps(
        {
            "@graph": [
                {"@id": "ex:bare", "@type": "owl:NamedIndividual"},
                {
                    "@id": "ex:alice",
                    "@type": ["Person", "http://www.w3.org/2002/07/owl#NamedIndividual"],
                },
            ]
        }
    )
    model, warnings = parse_instances(text)
    assert [item["id"] for item in model["individuals"]] == ["ex:alice"]
    assert model["individuals"][0]["classes"] == ["Person"]
    assert any("1 node(s) without a usable @id/@type" in warning for warning in warnings)


def test_instances_refuse_a_document_that_is_not_a_node_graph() -> None:
    with pytest.raises(OntologyParseError):
        parse_instances('{"hello": "world"}')


def test_an_empty_instance_graph_is_readable_with_a_warning_not_a_parse_error() -> None:
    for text in ('{"@graph": []}', "[]"):
        model, warnings = parse_instances(text)
        assert model["individuals"] == []
        assert any("no typed individual nodes" in warning for warning in warnings)


def test_a_deeply_nested_object_becomes_a_placeholder_instead_of_a_500() -> None:
    deep: dict = {"leaf": 1}
    for _ in range(5000):
        deep = {"a": deep}
    out: list[str] = []
    _instance_values(deep, out)
    assert out == ["[object nested too deeply to show]"]


def test_instances_report_where_the_json_broke() -> None:
    with pytest.raises(OntologyParseError) as caught:
        parse_instances('{"@graph": [')
    assert "line" in str(caught.value)


def test_instances_refuse_json_nested_too_deep_to_read() -> None:
    # A RecursionError is not a JSONDecodeError; it must still be a parse error,
    # or the route answers 500 instead of storing an error row.
    with pytest.raises(OntologyParseError):
        parse_instances("[" * 5000 + "]" * 5000)


def test_instances_refuse_a_bare_value_error_from_the_json_reader() -> None:
    # A >4300-digit integer literal trips the int string-conversion limit: the
    # decoder raises a bare ValueError, which must not escape as a 500 either.
    with pytest.raises(OntologyParseError):
        parse_instances('{"@graph": [{"@id": "ex:1", "@type": "A", "n": ' + "9" * 5000 + "}]}")


def test_a_full_iri_id_is_localized_so_owl_and_instances_merge() -> None:
    instances, _ = parse_instances(
        json.dumps({"@graph": [{"@id": "https://example.org/onto#alice", "@type": "Person"}]})
    )
    owl, _ = parse_owl(OWL + "\nex:alice a ex:Person .\n")
    merged, _ = merge_models([("owl", owl), ("instances", instances)])
    assert [item["id"] for item in merged["individuals"]] == ["alice"]


def test_instances_clean_a_lone_surrogate_so_it_can_be_stored() -> None:
    text = '{"@graph": [{"@id": "ex:1", "@type": "A", "note": "\\ud83d"}]}'
    model, _ = parse_instances(text)
    value = model["individuals"][0]["fields"][0]["values"][0]
    value.encode("utf-8")  # a lone surrogate would raise UnicodeEncodeError here


def test_merge_keeps_one_individual_and_adds_the_fields_it_lacked() -> None:
    left, _ = parse_instances('{"@graph": [{"@id": "ex:1", "@type": "Person", "name": "Alice"}]}')
    right, _ = parse_instances(
        '{"@graph": [{"@id": "ex:1", "@type": "Agent", "name": "Other", "age": 42}]}'
    )
    merged, _ = merge_models([("instances", left), ("owl", right)])
    assert merged["counts"]["individuals"] == 1
    person = merged["individuals"][0]
    assert person["classes"] == ["Person", "Agent"]
    assert person["fields"] == [
        {"slot": "name", "values": ["Alice"]},  # the first source wins
        {"slot": "age", "values": ["42"]},
    ]


# ----------------------------------------------------------------------- service


def test_describe_is_absent_for_a_card_without_a_declaration(client, fetcher) -> None:
    agent_id = _register(client, fetcher, make_card())
    payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    assert payload == {"state": "absent", "sources": [], "model": None, "warnings": []}


def test_describe_fetches_parses_and_caches(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL, owl=OWL_URL))
    bytes_fetcher = FakeBytesFetcher(
        {LINKML_URL: LINKML.encode("utf-8"), OWL_URL: OWL.encode("utf-8")}
    )
    client.app.state.ontology._fetcher = bytes_fetcher

    payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    assert payload["state"] == "declared"
    assert [source["format"] for source in payload["sources"]] == ["linkml", "owl"]
    assert all(source["status"] == "ok" for source in payload["sources"])
    # Both sources describe the same ontology: one class list, not two.
    assert payload["model"]["counts"]["classes"] == 2
    assert len(bytes_fetcher.calls) == 2

    # A second read is served from the cache — no second fetch.
    again = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    assert again["model"]["counts"]["classes"] == 2
    assert len(bytes_fetcher.calls) == 2

    # refresh=1 goes back to the origin.
    client.get(f"/api/panel/agents/{agent_id}/ontology?refresh=1")
    assert len(bytes_fetcher.calls) == 4


def test_an_unknown_format_is_an_error_row_and_never_parsed_as_json_ld(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL))
    service = client.app.state.ontology
    service._fetcher = FakeBytesFetcher({LINKML_URL: LINKML.encode("utf-8")})
    row = service._fetch_source(agent_id, "turtle", LINKML_URL, "")
    assert row["status"] == "error"
    assert row["error"].startswith("unknown_format")
    assert row["model"] is None


def test_the_instances_source_is_fetched_parsed_and_served_as_raw(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL, instances=INSTANCES_URL))
    bytes_fetcher = FakeBytesFetcher(
        {LINKML_URL: LINKML.encode("utf-8"), INSTANCES_URL: INSTANCES.encode("utf-8")}
    )
    client.app.state.ontology._fetcher = bytes_fetcher

    payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    assert [source["format"] for source in payload["sources"]] == ["linkml", "instances"]
    assert all(source["status"] == "ok" for source in payload["sources"])
    model = payload["model"]
    # One model: the shape from LinkML, the individuals from JSON-LD.
    assert model["counts"] == {"classes": 2, "slots": 3, "enums": 1, "individuals": 2}
    alice = next(item for item in model["individuals"] if item["id"] == "ex:alice")
    assert alice["classes"] == ["Person"]
    assert {"slot": "name", "values": ["Alice"]} in alice["fields"]

    raw = client.get(f"/api/panel/agents/{agent_id}/ontology/raw?format=instances")
    assert raw.status_code == 200
    assert raw.text == INSTANCES


def test_a_failed_source_is_an_error_row_and_the_other_still_shows(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL, owl=OWL_URL))
    bytes_fetcher = FakeBytesFetcher(
        {LINKML_URL: LINKML.encode("utf-8")}, failures={OWL_URL: "origin returned HTTP 404"}
    )
    client.app.state.ontology._fetcher = bytes_fetcher

    payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    sources = {source["format"]: source for source in payload["sources"]}
    assert sources["linkml"]["status"] == "ok"
    assert sources["owl"]["status"] == "error"
    assert sources["owl"]["errorCode"] == "unreachable"
    assert "HTTP 404" in sources["owl"]["errorDetail"]
    assert payload["model"]["counts"]["classes"] == 2  # the good source still shows
    assert any("owl:" in warning for warning in payload["warnings"])


def test_a_parse_error_names_the_line_and_keeps_the_raw_document(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL))
    broken = "classes:\n  Person:\n    is_a: [unterminated\n"
    client.app.state.ontology._fetcher = FakeBytesFetcher({LINKML_URL: broken.encode("utf-8")})

    payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    source = payload["sources"][0]
    assert source["status"] == "error"
    assert source["errorCode"] == "parse_error"
    assert "line" in source["errorDetail"]
    assert payload["model"] is None

    raw = client.get(f"/api/panel/agents/{agent_id}/ontology/raw?format=linkml")
    assert raw.status_code == 200
    assert raw.text == broken


def test_the_raw_view_serves_the_document_as_served(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL))
    client.app.state.ontology._fetcher = FakeBytesFetcher({LINKML_URL: LINKML.encode("utf-8")})

    response = client.get(f"/api/panel/agents/{agent_id}/ontology/raw?format=linkml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.text == LINKML


def test_raw_asks_for_an_undeclared_format(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL))
    client.app.state.ontology._fetcher = FakeBytesFetcher({LINKML_URL: LINKML.encode("utf-8")})

    response = client.get(f"/api/panel/agents/{agent_id}/ontology/raw?format=owl")
    assert response.status_code == 400
    assert response.json()["code"] == "ontology_format_unknown"


def test_raw_on_an_agent_without_an_ontology_says_so(client, fetcher) -> None:
    agent_id = _register(client, fetcher, make_card())
    response = client.get(f"/api/panel/agents/{agent_id}/ontology/raw?format=linkml")
    assert response.status_code == 404
    assert response.json()["code"] == "ontology_not_declared"


def test_ontology_for_an_unknown_agent_is_404(client) -> None:
    response = client.get("/api/panel/agents/a_missing/ontology")
    assert response.status_code == 404
    assert response.json()["code"] == "agent_not_found"


def test_a_retired_entry_is_refused_and_never_fetches(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL))
    bytes_fetcher = FakeBytesFetcher({LINKML_URL: LINKML.encode("utf-8")})
    client.app.state.ontology._fetcher = bytes_fetcher
    # Another agent takes the address over; the first entry is retired, not deleted.
    replacement = make_card(name="Someone Else")
    fetcher.cards[CARD_URL] = replacement
    assert client.post("/v1/agents", json={"url": CARD_URL}).status_code == 201

    response = client.get(f"/api/panel/agents/{agent_id}/ontology")
    assert response.status_code == 409
    assert response.json()["code"] == "agent_retired"
    raw = client.get(f"/api/panel/agents/{agent_id}/ontology/raw?format=linkml")
    assert raw.status_code == 409
    assert bytes_fetcher.calls == []


def test_deleting_an_agent_drops_its_cached_ontology(client, fetcher) -> None:
    fetcher.cards[CARD_URL] = ontology_card(linkml=LINKML_URL)
    registered = client.post("/v1/agents", json={"url": CARD_URL}).json()
    agent_id = registered["id"]
    client.app.state.ontology._fetcher = FakeBytesFetcher(
        {LINKML_URL: LINKML.encode("utf-8")}
    )
    assert client.get(f"/api/panel/agents/{agent_id}/ontology").json()["state"] == "declared"
    with client.app.state.db.connect() as connection:
        before = connection.execute(
            "SELECT COUNT(*) AS n FROM agent_ontologies WHERE agent_id = ?", (agent_id,)
        ).fetchone()["n"]
    assert before == 1

    removed = client.request(
        "DELETE", f"/api/panel/agents/{agent_id}", json={"token": registered["manageToken"]}
    )
    assert removed.status_code == 204
    with client.app.state.db.connect() as connection:
        after = connection.execute(
            "SELECT COUNT(*) AS n FROM agent_ontologies WHERE agent_id = ?", (agent_id,)
        ).fetchone()["n"]
    assert after == 0


def test_a_bad_url_stays_one_error_row_across_reads(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(owl="javascript:alert(1)"))
    first = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    second = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    assert first["sources"][0]["errorCode"] == "bad_url"
    # The row is written once: a second read reports the same fetch time.
    assert first["sources"][0]["fetchedAt"] == second["sources"][0]["fetchedAt"]


def test_agent_payloads_carry_the_declaration_state(client, fetcher) -> None:
    declared_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL))
    plain_id = _register(
        client,
        fetcher,
        make_card(name="Plain Agent", url="https://plain.example.com/a2a"),
    )
    listed = {item["id"]: item for item in client.get("/api/panel/agents").json()["items"]}
    assert listed[declared_id]["ontology"]["state"] == "declared"
    assert listed[plain_id]["ontology"]["state"] == "absent"

    detail = client.get(f"/api/panel/agents/{declared_id}").json()
    assert detail["ontology"]["state"] == "declared"
    assert detail["ontology"]["sources"][0]["format"] == "linkml"


# ------------------------------------------------------------------ no size cap


def test_a_fetcher_with_no_cap_reads_a_body_larger_than_a_card() -> None:
    """``max_bytes=None`` means no cap: an ontology is shown whole."""
    big = b"x" * (GuardedFetcher().max_bytes + 1024)
    body = GuardedFetcher(max_bytes=None)._read_capped(httpx.Response(200, content=big))
    assert len(body) == len(big)
    with pytest.raises(FetchError) as caught:
        GuardedFetcher()._read_capped(httpx.Response(200, content=big))
    assert caught.value.code == "CARD_TOO_LARGE"


def test_the_body_read_honours_the_wall_clock_deadline() -> None:
    """A slow trickle must not outlive the total timeout (the httpx timeout is
    per read, not for the whole body)."""
    fetcher = GuardedFetcher(max_bytes=None)
    with pytest.raises(FetchError) as caught:
        fetcher._read_capped(httpx.Response(200, content=b"abc"), deadline=0.0)
    assert caught.value.code == "CARD_TIMEOUT"


def test_zero_is_not_a_sentinel_for_no_cap() -> None:
    # ``OACP_MAX_CARD_BYTES=0`` must not silently switch the AgentCard cap off.
    with pytest.raises(FetchError) as caught:
        GuardedFetcher(max_bytes=0)._read_capped(httpx.Response(200, content=b"x"))
    assert caught.value.code == "CARD_TOO_LARGE"


def test_a_non_bmp_escape_in_a_literal_survives() -> None:
    text = OWL + '\nex:Person rdfs:label "\\uD83D\\uDE00" .\n'
    model, _ = parse_owl(text)
    labels = {item["id"]: item["label"] for item in model["classes"]}
    assert labels["Person"] in ("\U0001F600", "Person")
    assert all(isinstance(value, str) for value in labels.values())
    # And it must be encodable, which is what the SQLite/JSON write downstream needs.
    for value in labels.values():
        value.encode("utf-8")


def test_a_large_ontology_is_accepted_whole(client, fetcher) -> None:
    agent_id = _register(client, fetcher, ontology_card(linkml=LINKML_URL))
    padded = LINKML + "\n# " + ("x" * 2_000_000) + "\n"
    client.app.state.ontology._fetcher = FakeBytesFetcher({LINKML_URL: padded.encode("utf-8")})

    payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
    assert payload["sources"][0]["status"] == "ok"
    assert payload["sources"][0]["bytes"] == len(padded.encode("utf-8"))
    assert payload["model"]["counts"]["classes"] == 2


# ------------------------------------------------------------------------- schema


def test_schema_twelve_creates_the_ontology_table(tmp_path) -> None:
    app = create_app(_settings(tmp_path))
    with app.state.db.connect() as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row["name"]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    assert version == 12
    assert "agent_ontologies" in tables
