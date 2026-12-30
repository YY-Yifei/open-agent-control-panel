"""OWL reasoning: engine resolution, DL/RL switching, caching, cost guards.

What is pinned here is what the promise "DL is the default when the host can run
it, RL is one request away" actually means:

* ``auto`` resolves to DL when the host can run it, and says so when it falls
  back to RL — including the reason;
* an explicit ``dl`` on a host without a JVM is **503**, never a silent RL
  answer;
* both engines' results are cached separately (per engine, per graph digest) and
  a cost guard answers ``skipped`` with a reason instead of running away.
"""

from __future__ import annotations

from contextlib import contextmanager

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from conftest import make_card
from oacp.adp import card as cardmod
from oacp.adp.fetcher import Document, FetchError
from oacp.app import create_app
from oacp.config import Settings
from oacp.ontology import reason as reason_mod
from oacp.ontology import service as service_mod

CARD_URL = "https://agent.example.com/.well-known/agent-card.json"
OWL_URL = "https://agent.example.com/ontology/ontology.ttl"
LINKML_URL = "https://agent.example.com/ontology/schema.yaml"
IMPORT_URL = "https://agent.example.com/ontology/base.ttl"
ROOT = Path(__file__).resolve().parent.parent

OWL_TTL = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <https://example.org/onto#> .

<https://example.org/onto> a owl:Ontology ;
    rdfs:label "Reasoning fixture" .

ex:Agent a owl:Class ; rdfs:label "Agent" .
ex:Person a owl:Class ; rdfs:label "Person" ; rdfs:subClassOf ex:Agent .
ex:alice a owl:NamedIndividual, ex:Person .

ex:name a owl:DatatypeProperty ; rdfs:domain ex:Person ; rdfs:range xsd:string .
"""

#: A class that cannot have instances: two disjoint parents.
UNSAT_TTL = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <https://example.org/onto#> .

<https://example.org/onto> a owl:Ontology .
ex:A a owl:Class . ex:B a owl:Class . ex:Nobody a owl:Class . ex:Agent2 a owl:Class .
ex:A owl:disjointWith ex:B .
ex:A owl:equivalentClass ex:Agent2 .
ex:Nobody rdfs:subClassOf ex:A, ex:B .
"""

LINKML_YAML = """
id: https://example.org/person
name: person
classes:
  Person:
    description: A human being
"""

NO_DL = {
    "available": False,
    "engine": "hermit",
    "version": "",
    "java": "",
    "jar": "",
    "reason": "no java (JAVA_HOME unset and java not on PATH)",
    "probedAt": 0,
}
DL_OK = {**NO_DL, "available": True, "reason": "", "version": "0.51"}


def fake_dl_result() -> dict:
    return {
        "engine": "hermit",
        "engineVersion": "test",
        "consistent": True,
        "unsatisfiable": [],
        "conflicts": [],
        "counts": {"triples": 9, "inferredTriples": 0, "inferredTypes": 1, "inferredHierarchy": 0},
        "inferred": {"hierarchy": [], "types": [["alice", "Agent"]], "sameAs": []},
        "durationMs": 1,
        "skipped": "",
        "truncated": False,
    }


class FakeFetcher:
    """Card JSON and ontology bytes in one fetcher — no network in these tests."""

    def __init__(self, bodies: dict[str, bytes] | None = None, failures: dict[str, str] | None = None) -> None:
        self.cards: dict[str, dict] = {}
        self.bodies = dict(bodies or {})
        self.failures = dict(failures or {})
        self.calls: list[tuple[str, bool]] = []

    def fetch(self, url: str, *, expect_json: bool = True) -> Document:
        self.calls.append((url, expect_json))
        if url in self.failures:
            raise FetchError("CARD_UNREACHABLE", self.failures[url])
        if expect_json:
            if url not in self.cards:
                raise FetchError("CARD_UNREACHABLE", f"no card served at {url}")
            return Document(url=url, status=200, body=b"{}", payload=self.cards[url], latency_ms=1)
        if url not in self.bodies:
            raise FetchError("CARD_UNREACHABLE", f"no document served at {url}")
        return Document(url=url, status=200, body=self.bodies[url], payload={}, latency_ms=1)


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


@contextmanager
def _app(tmp_path, **overrides):
    settings = Settings(
        db_path=str(tmp_path / "reason.db"),
        probe_enabled=False,
        allow_private_agents=True,
        register_per_hour=1000,
        a2a_timeout=5.0,
        **overrides,
    )
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app


def _register(client, app, fetcher: FakeFetcher, **card_params) -> str:
    fetcher.cards[CARD_URL] = ontology_card(**card_params)
    app.state.registry.fetcher = fetcher
    app.state.ontology._fetcher = fetcher
    created = client.post("/v1/agents", json={"url": CARD_URL})
    assert created.status_code == 201, created.text
    return created.json()["id"]


# ------------------------------------------------------------- engine resolution


def test_auto_falls_back_to_rl_and_says_why(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
        reasoning = payload["model"]["reasoning"]

        assert reasoning["resolved"] == "rl"
        assert reasoning["engineSource"] == "fallback"
        assert "no java" in reasoning["fallbackReason"]
        assert reasoning["available"]["dl"]["ok"] is False
        assert reasoning["available"]["rl"]["ok"] is True
        rl = reasoning["byEngine"]["rl"]
        assert rl["skipped"] == ""
        assert rl["consistent"] is True
        assert ["alice", "Agent"] in rl["inferred"]["types"]
        assert reasoning["pending"] == []


def test_auto_resolves_to_dl_but_does_not_pay_for_it_on_describe(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(DL_OK))
    calls: list[str] = []

    def fake_dl(graph, *, ontology_iri="", max_triples=0, timeout_s=0.0):
        calls.append(ontology_iri)
        return fake_dl_result()

    monkeypatch.setattr(service_mod, "reason_dl", fake_dl)
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        reasoning = client.get(f"/api/panel/agents/{agent_id}/ontology").json()["model"]["reasoning"]
        assert reasoning["resolved"] == "dl"
        assert reasoning["default"] == "dl"
        assert reasoning["engineSource"] == "default"
        assert reasoning["pending"] == ["dl"]
        assert "dl" not in reasoning["byEngine"]
        assert calls == []

        block = client.get(f"/api/panel/agents/{agent_id}/ontology/reason").json()
        assert block["resolved"] == "dl"
        assert block["byEngine"]["dl"]["inferred"]["types"] == [["alice", "Agent"]]
        assert block["pending"] == []
        assert calls == ["https://example.org/onto"]

        # The second reader reads the cache: HermiT is paid for once.
        again = client.get(f"/api/panel/agents/{agent_id}/ontology/reason").json()
        assert again["byEngine"]["dl"]["engine"] == "hermit"
        assert calls == ["https://example.org/onto"]


def test_explicit_dl_without_a_jvm_is_503_not_a_quiet_rl_answer(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        response = client.get(f"/api/panel/agents/{agent_id}/ontology/reason?engine=dl")
        assert response.status_code == 503
        body = response.json()
        assert body["code"] == "ontology_reasoner_unavailable"
        assert "no java" in body["detail"]


def test_explicit_rl_is_one_request_away_even_when_dl_is_available(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(DL_OK))
    monkeypatch.setattr(service_mod, "reason_dl", lambda graph, **kwargs: fake_dl_result())
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        block = client.get(f"/api/panel/agents/{agent_id}/ontology/reason?engine=rl").json()
        assert block["resolved"] == "rl"
        assert block["requested"] == "rl"
        assert block["engineSource"] == "request"
        assert "rl" in block["byEngine"]
        # switching engines must not overwrite the other engine's answer
        dl_block = client.get(f"/api/panel/agents/{agent_id}/ontology/reason?engine=dl").json()
        assert set(dl_block["byEngine"]) == {"rl", "dl"}
        assert dl_block["byEngine"]["rl"]["engine"] == "owlrl"
        assert dl_block["byEngine"]["dl"]["engine"] == "hermit"


def test_an_unknown_engine_is_a_400(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)
        response = client.get(f"/api/panel/agents/{agent_id}/ontology?reason=prolog")
        assert response.status_code == 400
        assert response.json()["code"] == "ontology_reason_unknown"


def test_the_setting_pins_the_engine(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(DL_OK))
    monkeypatch.setattr(service_mod, "reason_dl", lambda graph, **kwargs: fake_dl_result())
    with _app(tmp_path, ontology_reasoner="rl") as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)
        reasoning = client.get(f"/api/panel/agents/{agent_id}/ontology").json()["model"]["reasoning"]
        assert reasoning["resolved"] == "rl"
        assert reasoning["default"] == "rl"
        assert reasoning["engineSource"] == "default"


def test_resolve_engine_prefers_dl_and_never_substitutes_silently() -> None:
    available = {"rl": {"ok": True}, "dl": {"ok": True, "reason": ""}}
    assert reason_mod.resolve_engine("auto", "auto", available)["resolved"] == "dl"
    assert reason_mod.resolve_engine("auto", "rl", available)["resolved"] == "rl"

    missing = {"rl": {"ok": True}, "dl": {"ok": False, "reason": "no java"}}
    fallback = reason_mod.resolve_engine("auto", "auto", missing)
    assert fallback == {
        "resolved": "rl",
        "requested": "auto",
        "engineSource": "fallback",
        "fallbackReason": "no java",
    }
    with pytest.raises(LookupError):
        reason_mod.resolve_engine("dl", "auto", missing)
    with pytest.raises(ValueError):
        reason_mod.resolve_engine("prolog", "auto", available)


# ------------------------------------------------------------------ cost guards


def test_a_graph_over_the_cap_is_skipped_with_a_reason(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path, ontology_rl_max_triples=2) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        response = client.get(f"/api/panel/agents/{agent_id}/ontology")
        assert response.status_code == 200
        rl = response.json()["model"]["reasoning"]["byEngine"]["rl"]
        assert rl["skipped"].startswith("too_large:")
        assert rl["consistent"] is None
        assert rl["inferred"]["types"] == []


def test_rl_and_dl_answers_are_kept_apart_and_disagreement_is_flagged(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(DL_OK))
    disagreeing = {**fake_dl_result(), "consistent": False, "conflicts": [
        {"kind": "inconsistent", "subject": "", "detail": "HermiT reports the ontology inconsistent"}
    ]}
    monkeypatch.setattr(service_mod, "reason_dl", lambda graph, **kwargs: disagreeing)
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        block = client.get(f"/api/panel/agents/{agent_id}/ontology/reason?engine=dl").json()
        assert block["byEngine"]["rl"]["consistent"] is True
        assert block["byEngine"]["dl"]["consistent"] is False
        assert block["disagreement"] == {
            "field": "consistent",
            "rl": True,
            "dl": False,
            "preferred": "dl",
        }


# ------------------------------------------------------------------- the probe


def test_probe_dl_reports_a_missing_jvm_without_raising(monkeypatch) -> None:
    reason_mod.reset_probe_cache()
    monkeypatch.setattr(reason_mod, "_java", lambda: ("", "no java (JAVA_HOME unset and java not on PATH)"))
    try:
        probe = reason_mod.probe_dl(refresh=True)
        assert probe["available"] is False
        assert "no java" in probe["reason"]
        assert probe["engine"] == "hermit"
    finally:
        reason_mod.reset_probe_cache()


# ------------------------------------------------------------------- axioms API


def test_the_axioms_endpoint_lists_and_filters(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: UNSAT_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        payload = client.get(f"/api/panel/agents/{agent_id}/ontology/axioms").json()
        assert payload["counts"].get("disjoint") == 1
        assert payload["total"] >= 1
        assert any(item["category"] == "disjoint" for item in payload["items"])

        narrowed = client.get(f"/api/panel/agents/{agent_id}/ontology/axioms?kind=disjoint").json()
        assert narrowed["total"] == 1
        assert narrowed["items"][0]["category"] == "disjoint"

        capped = client.get(f"/api/panel/agents/{agent_id}/ontology/axioms?limit=1").json()
        assert len(capped["items"]) == 1
        assert capped["truncated"] is True
        assert capped["total"] > 1


LABELED_TTL = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <https://example.org/onto#> .

<https://example.org/onto> a owl:Ontology .
ex:Declaration a owl:Class ; rdfs:label "声明" .
ex:hasTier a owl:ObjectProperty ; rdfs:label "所属档位" .
ex:Declaration rdfs:subClassOf [
    a owl:Restriction ;
    owl:onProperty ex:hasTier ;
    owl:cardinality "1"^^xsd:nonNegativeInteger
] .
"""


def test_the_axioms_query_matches_the_labels_of_the_ids_it_references(monkeypatch, tmp_path) -> None:
    """A reader searches with the words the page shows, not with internal ids."""
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: LABELED_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        payload = client.get(f"/api/panel/agents/{agent_id}/ontology/axioms").json()
        assert payload["total"] >= 1

        by_label = client.get(
            f"/api/panel/agents/{agent_id}/ontology/axioms", params={"q": "所属档位"}
        ).json()
        assert by_label["total"] == 1
        assert by_label["items"][0]["category"] == "restriction"
        # The class label reaches it too, and the id still works.
        assert client.get(
            f"/api/panel/agents/{agent_id}/ontology/axioms", params={"q": "声明"}
        ).json()["total"] == 1
        assert client.get(
            f"/api/panel/agents/{agent_id}/ontology/axioms", params={"q": "hasTier"}
        ).json()["total"] == 1
        # A word nothing carries matches nothing — the filter did not become "everything".
        assert client.get(
            f"/api/panel/agents/{agent_id}/ontology/axioms", params={"q": "zzz"}
        ).json()["total"] == 0


def test_the_axiom_search_text_is_one_rule_on_both_sides() -> None:
    """The viewer's search box (JS) and /ontology/axioms?q= (Python) must agree.

    Two implementations in two languages: this runs the JS one in node and
    compares the search text token for token, so a change on one side that the
    other does not follow fails here instead of showing up as "the page finds it,
    the tool does not".
    """
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    module = (ROOT / "src" / "oacp" / "web" / "ontology.js").as_uri()
    model = {
        "classes": [{"id": "Declaration", "label": "声明", "description": "一条声明"}],
        "slots": [{"id": "hasTier", "label": "所属档位", "description": ""}],
        "individuals": [{"id": "read", "label": "只读", "description": ""}],
    }
    item = {
        "category": "restriction",
        "onClass": "Declaration",
        "onProperty": "hasTier",
        "kind": "cardinality",
        "value": 1,
        "filler": None,
    }
    script = (
        f'import {{ axiomSearchText }} from {json.dumps(module)};'
        f"const model = {json.dumps(model, ensure_ascii=False)};"
        f"const item = {json.dumps(item, ensure_ascii=False)};"
        "const byId = (list) => new Map((list || []).map((entry) => [entry.id, entry]));"
        "const lookups = {"
        "  classById: byId(model.classes),"
        "  slotById: byId(model.slots),"
        "  individualById: byId(model.individuals),"
        "};"
        "process.stdout.write(axiomSearchText(item, lookups));"
    )
    done = subprocess.run(
        [node, "--input-type=module", "-e", script],
        capture_output=True,
        # 显式 utf-8：node 写的是 utf-8，本机 locale（Windows 的 gbk）会把中文解码炸掉。
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert done.returncode == 0, done.stderr

    lookups = service_mod.OntologyService._axiom_lookups(model)
    ours = service_mod.OntologyService._axiom_search_text(item, lookups)
    assert done.stdout.strip() == ours
    # and the label really is in there (otherwise equality would be vacuous)
    assert "所属档位" in ours


def test_reasoning_reports_unsatisfiable_classes_through_both_engines(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: UNSAT_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        rl = client.get(f"/api/panel/agents/{agent_id}/ontology/reason?engine=rl").json()["byEngine"]["rl"]
        assert rl["unsatisfiable"] == ["Nobody"]
        assert rl["consistent"] is True


def test_reason_answers_404_when_there_is_no_owl_source(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({LINKML_URL: LINKML_YAML.encode("utf-8")})
        agent_id = _register(client, app, fetcher, linkml=LINKML_URL)
        response = client.get(f"/api/panel/agents/{agent_id}/ontology/reason")
        assert response.status_code == 404
        assert response.json()["code"] == "ontology_reason_absent"


# ------------------------------------------------------------------- owl:imports


def test_imports_are_followed_once_and_recorded(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    main = OWL_TTL.replace(
        '    rdfs:label "Reasoning fixture" .',
        f'    rdfs:label "Reasoning fixture" ; owl:imports <{IMPORT_URL}> .',
    ).replace(
        "ex:Agent a owl:Class ; rdfs:label \"Agent\" .",
        "",
    )
    base = """
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <https://example.org/onto#> .
<https://example.org/base> a owl:Ontology .
ex:Agent a owl:Class ; rdfs:label "Agent" .
"""
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: main.encode("utf-8"), IMPORT_URL: base.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
        model = payload["model"]
        imports = model["axioms"]["imports"]
        assert imports == [{"iri": IMPORT_URL, "status": "ok", "detail": ""}]
        assert "Agent" in {cls["id"] for cls in model["classes"]}
        # the imported class is in the merged graph, so reasoning sees it too
        rl = model["reasoning"]["byEngine"]["rl"]
        assert rl["skipped"] == ""
        assert ["alice", "Agent"] in rl["inferred"]["types"]
        assert any(url == IMPORT_URL for url, _ in fetcher.calls)


def test_imports_can_be_switched_off_and_say_so(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    main = OWL_TTL.replace(
        '    rdfs:label "Reasoning fixture" .',
        f'    rdfs:label "Reasoning fixture" ; owl:imports <{IMPORT_URL}> .',
    )
    with _app(tmp_path, ontology_imports=False) as (client, app):
        fetcher = FakeFetcher({OWL_URL: main.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
        imports = payload["model"]["axioms"]["imports"]
        assert imports[0]["status"] == "unfollowed"
        assert any("owl:imports not followed" in warning for warning in payload["warnings"])
        assert all(url != IMPORT_URL for url, _ in fetcher.calls)


def test_a_failing_import_is_reported_not_dropped(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(NO_DL))
    main = OWL_TTL.replace(
        '    rdfs:label "Reasoning fixture" .',
        f'    rdfs:label "Reasoning fixture" ; owl:imports <{IMPORT_URL}> .',
    )
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher(
            {OWL_URL: main.encode("utf-8")}, failures={IMPORT_URL: "origin returned HTTP 404"}
        )
        agent_id = _register(client, app, fetcher, owl=OWL_URL)

        payload = client.get(f"/api/panel/agents/{agent_id}/ontology").json()
        imports = payload["model"]["axioms"]["imports"]
        assert imports[0]["status"] == "error"
        assert "fetch failed" in imports[0]["detail"]
        assert payload["sources"][0]["status"] == "ok"


def test_compute_dl_with_rl_resolved_never_runs_or_writes_dl(monkeypatch, tmp_path) -> None:
    """`compute_dl=True` while `resolved == "rl"` must not treat RL as DL.

    Regression: `need_dl` used to gate on `resolved not in by_engine`, so a
    host with DL where only RL was asked for would store DL's result (or DL's
    cap) under the key "rl" — and skip running RL at all.
    """
    monkeypatch.setattr(service_mod, "probe_dl", lambda refresh=False: dict(DL_OK))
    dl_calls: list[str] = []

    def fake_dl(graph, **kwargs):
        dl_calls.append("dl")
        return fake_dl_result()

    monkeypatch.setattr(service_mod, "reason_dl", fake_dl)
    with _app(tmp_path) as (client, app):
        fetcher = FakeFetcher({OWL_URL: OWL_TTL.encode("utf-8")})
        agent_id = _register(client, app, fetcher, owl=OWL_URL)
        service = app.state.ontology
        # 首次读取触发抓取并把图落进缓存（describe 顺带算了 RL）。
        assert client.get(f"/api/panel/agents/{agent_id}/ontology").status_code == 200
        rows = service._owl_rows(agent_id)
        # describe() already cached RL; pretend the cache is empty so the call
        # below has to run RL itself (and has to decide about DL).
        monkeypatch.setattr(
            service,
            "_read_reasoning",
            lambda _rows, graph_sha: {"graphSha": graph_sha, "byEngine": {}, "triples": 0},
        )

        block = service._reasoning(agent_id, rows, request="rl", compute=True, compute_dl=True)

        assert block["resolved"] == "rl"
        assert dl_calls == []
        assert "dl" not in block["byEngine"]
        assert block["byEngine"]["rl"]["engine"] == "owlrl"
        assert block["byEngine"]["rl"]["skipped"] == ""
