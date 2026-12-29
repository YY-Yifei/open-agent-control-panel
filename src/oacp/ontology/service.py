"""Fetch, parse, cache and merge the ontology sources an agent declares.

The declaration itself is read from the stored AgentCard
(``adp.card.ontology_sources``); this module only turns a declaration into
something a person can read: it fetches each source through the same
:class:`GuardedFetcher` that fetches cards (https only, public addresses only,
DNS pinned, redirects re-checked hop by hop), parses it, and keeps one
normalized model per agent.

Two decisions worth naming:

* **No byte cap.** A fetched ontology is stored and shown whole. The operator
  asked for it explicitly, so ``max_bytes=0`` — the total timeout, the redirect
  limit and the address guards still bound the request.
* **Fetched on demand, not on probe.** Registering an agent must not make the
  registry pull more documents from a stranger's server. The first viewer (or
  the assistant) triggers the fetch; the row then serves the next reader until
  it is stale.
"""

from __future__ import annotations

import hashlib
import threading
import time
from typing import Any

from ..adp import card as cardmod
from ..adp.fetcher import FetchError, GuardedFetcher
from ..config import Settings
from ..db import Database
from ..util import iso, json_dumps, json_loads, parse_instant, utcnow
from .parse import (
    OntologyParseError,
    merge_models,
    normalize_owl,
    parse_instances,
    parse_linkml,
)
from .rdf import (
    RdfError,
    graph_triples,
    imports_of_graph,
    load_graph,
    parse_rdf,
    to_graph,
)
from .reason import (
    DL_ENGINE,
    RL_ENGINE,
    engine_available,
    probe_dl,
    reason_dl,
    reason_rl,
    resolve_engine,
    skipped_result,
)
from .turtle import TurtleError

#: How long a successfully fetched source is trusted before it is fetched again.
CACHE_TTL_SECONDS = 600
#: A failed fetch is retried sooner than a good one — the server may be back.
FAILURE_TTL_SECONDS = 60
#: How many documents one closure may pull through ``owl:imports``. A document
#: can name thousands of IRIs and a failed fetch costs no byte budget, so the
#: count is capped as well as the depth and the bytes.
IMPORT_LIMIT = 20
#: Wall-clock limit for the whole ``owl:imports`` closure. Each fetch has its
#: own timeout, but a document may name up to ``IMPORT_LIMIT`` imports and one
#: slow origin per import would hold the read open for minutes.
IMPORT_DEADLINE_SECONDS = 30.0

#: FetchError codes onto the panel's own, smaller vocabulary.
_FETCH_CODES = {
    "BAD_URL": "bad_url",
    "CARD_TIMEOUT": "timeout",
    "TLS_INVALID": "tls_invalid",
}


class OntologyService:
    """The ontology view of the registry: declarations, sources and one model."""

    def __init__(
        self,
        database: Database,
        registry: Any,
        settings: Settings,
        fetcher: GuardedFetcher | None = None,
    ) -> None:
        self.database = database
        self.registry = registry
        self.settings = settings
        self._fetcher = fetcher
        #: The fetcher this service built itself (None until it does, and never
        #: set when the caller injected one). Compared against ``_fetcher`` so a
        #: lazily built source fetcher is never used for imports: those are URLs
        #: an *agent* named and go through the byte-bounded one.
        self._source_fetcher: GuardedFetcher | None = None
        #: One lock per agent: two viewers opening the same ontology at once
        #: must not both run HermiT over the same graph.
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _lock_for(self, agent_id: str) -> threading.Lock:
        """One lock per viewed agent, kept for the life of the service.

        A deleted agent leaves one Lock object (~100 bytes) behind and nothing
        else: the locks are bounded by the number of agents ever *viewed* here,
        which a panel's registry already bounds. Dropping them on delete would
        need a hook into the registry and could hand two concurrent callers two
        different locks — the opposite of what this exists for.
        """
        with self._locks_guard:
            return self._locks.setdefault(agent_id, threading.Lock())

    @property
    def fetcher(self) -> GuardedFetcher:
        """A fetcher built on first use — tests can inject their own."""
        if self._fetcher is None:
            with self._locks_guard:
                if self._fetcher is None:
                    built = GuardedFetcher(
                        # ``None`` = no size cap: the ontology is shown whole (see module docstring).
                        max_bytes=None,
                        connect_timeout=min(5.0, self.settings.a2a_timeout),
                        total_timeout=min(60.0, self.settings.a2a_timeout),
                        user_agent=self.settings.user_agent,
                        allow_private=self.settings.allow_private_agents,
                        # A document, not JSON: an origin that content-negotiates must not 406.
                        accept="*/*",
                    )
                    # Mark it as ours *before* publishing it: a thread that sees
                    # `_fetcher` set must also see that it is not an injected one,
                    # or `_fetch_import` would use this uncapped fetcher for an
                    # import. The lock keeps the two attributes published together.
                    self._source_fetcher = built
                    self._fetcher = built
        return self._fetcher

    def _fetch_import(self, iri: str, max_bytes: int | None = None) -> Any:
        """Fetch an imported document through a byte-bounded fetcher.

        The source fetcher is uncapped on purpose (the declared ontology is shown
        whole); an import is a URL an *agent* named, so the byte budget is applied
        at the fetch itself instead of after the body is already in memory. The
        remaining budget is passed per call: a document that would exceed it fails
        with ``CARD_TOO_LARGE`` before the body is read. An injected fetcher
        (tests) stands in for every fetch.
        """
        if self._fetcher is not None and self._fetcher is not self._source_fetcher:
            return self._fetcher.fetch(iri, expect_json=False)
        limit = int(self.settings.ontology_import_bytes) if max_bytes is None else int(max_bytes)
        # Built per call: the cap is the *remaining* budget, which changes from
        # one import to the next — a shared fetcher would be raced by two
        # concurrent reads, each replacing the other's cap mid-flight.
        fetcher = GuardedFetcher(
            max_bytes=limit,
            connect_timeout=min(5.0, self.settings.a2a_timeout),
            total_timeout=min(30.0, self.settings.a2a_timeout),
            user_agent=self.settings.user_agent,
            allow_private=self.settings.allow_private_agents,
            accept="*/*",
        )
        return fetcher.fetch(iri, expect_json=False)

    # ------------------------------------------------------------- declaration

    def declaration(self, agent_id: str) -> dict[str, Any] | None:
        """What the stored card declares, or None when the agent is not here."""
        record = self.registry.get(agent_id, include_retired=True)
        if record is None:
            return None
        return self._declaration_of(record)

    @staticmethod
    def _declaration_of(record: dict[str, Any]) -> dict[str, Any]:
        card = record.get("card") if isinstance(record.get("card"), dict) else {}
        return cardmod.ontology_sources(card, base_url=str(record.get("url") or ""))

    # ----------------------------------------------------------------- describe

    def describe(
        self,
        agent_id: str,
        *,
        refresh: bool = False,
        reason: str = "auto",
        reason_dl: bool = False,
    ) -> dict[str, Any] | None:
        """The whole view: declaration state, each source's status and the model.

        Returns None when no such agent exists (the route answers 404). When the
        card declares nothing the answer is ``state: "absent"`` and the caller
        shows no entry at all.

        ``reason`` picks the engine (``auto`` / ``rl`` / ``dl``; an explicit
        ``dl`` on a host without a JVM raises :class:`LookupError` — the route
        turns that into 503). OWL 2 RL is cheap enough to run here; DL is only
        computed when ``reason_dl`` is true (:meth:`reason_block`), so opening
        the viewer does not wait for HermiT. ``reasoning.pending`` says which
        engine can run but has not yet.
        """
        record = self.registry.get(agent_id, include_retired=True)
        if record is None:
            return None
        declaration = self._declaration_of(record)
        if declaration["state"] != "declared":
            return {"state": "absent", "sources": [], "model": None, "warnings": []}

        card_hash = str(record.get("cardHash") or "")
        # A retired entry no longer owns its address; fetching from it would read the
        # agent that took the address over. Only what was cached before is shown.
        retired = str(record.get("status") or "") == "retired"
        cached = self._cached(agent_id)
        sources: list[dict[str, Any]] = []
        models: list[tuple[str, dict[str, Any]]] = []
        warnings: list[str] = []
        owl_rows: list[dict[str, Any]] = []

        for source in declaration["sources"]:
            fmt = source["format"]
            row = cached.get(fmt)
            if source.get("problem"):
                # Declared with a URL we will not fetch: say so once, and stop. Writing
                # the row on every read would reset ``fetched_at`` (reporting a fetch
                # that never happened) and wipe a body an earlier URL had cached.
                if (
                    row is None
                    or row["url"] != source["url"]
                    or row["status"] != "error"
                    or row.get("error") != source["problem"]
                ):
                    row = self._store(
                        agent_id, fmt, source["url"], card_hash, None, "error", source["problem"], None, None
                    )
            elif retired:
                if row is None:
                    row = {
                        "agent_id": agent_id,
                        "format": fmt,
                        "url": source["url"],
                        "card_hash": card_hash,
                        "sha256": "",
                        "fetched_at": "",
                        "status": "error",
                        "error": "agent_retired",
                        "body": None,
                        "model": None,
                    }
            elif not (row and self._fresh(row, source["url"], card_hash, refresh)):
                row = self._fetch_source(agent_id, fmt, source["url"], card_hash)
            sources.append(self._entry(row))
            if row["status"] == "ok" and fmt == "owl" and row.get("graph"):
                owl_rows.append(row)
            if row["status"] == "ok":
                model = json_loads(row.get("model"), None)
                if isinstance(model, dict):
                    models.append((fmt, model))
            elif row.get("error"):
                warnings.append(f"{fmt}: {row['error']}")

        merged = None
        if models:
            merged, merge_warnings = merge_models(models)
            warnings.extend(merge_warnings)
        if merged is not None and owl_rows:
            # Reasoning is a property of the merged graph, not of one source.
            block = self._reasoning(
                agent_id, owl_rows, request=reason, compute=True, compute_dl=reason_dl
            )
            if block is not None:
                merged = {**merged, "reasoning": block}
        return {"state": "declared", "sources": sources, "model": merged, "warnings": warnings}

    def raw(self, agent_id: str, fmt: str) -> dict[str, Any] | None:
        """The document as received, fetching it first when nothing is cached."""
        if self.describe(agent_id) is None:
            return None
        row = self._cached(agent_id).get(fmt)
        if row is None:
            return None
        return {
            "format": fmt,
            "url": row["url"],
            "status": row["status"],
            "body": row.get("body") or "",
            "fetchedAt": row["fetched_at"],
            "sha256": row.get("sha256") or "",
        }

    # ---------------------------------------------------------------- reasoning

    def reason_block(
        self,
        agent_id: str,
        *,
        engine: str = "auto",
        refresh: bool = False,
        reprobe: bool = False,
    ) -> dict[str, Any] | None:
        """Compute (if needed) and return the reasoning block for one agent.

        Returns None when the agent is unknown or declares no ontology. Raises
        ``LookupError`` when an explicit ``dl`` is asked for on a host that
        cannot run it — the route answers 503 with the probe's own reason.
        Raises ``ValueError`` for an engine name that is not auto/rl/dl.
        """
        record = self.registry.get(agent_id, include_retired=True)
        if record is None:
            return None
        declaration = self._declaration_of(record)
        if declaration["state"] != "declared":
            return None
        # Make sure the sources are fetched and cached, exactly as a reader would.
        self.describe(agent_id, refresh=refresh)
        rows = self._owl_rows(agent_id)
        if not rows:
            return None
        return self._reasoning(
            agent_id, rows, request=engine, compute=True, compute_dl=True, reprobe=reprobe
        )

    def axioms(
        self,
        agent_id: str,
        *,
        kind: str = "",
        query: str = "",
        limit: int = 40,
    ) -> dict[str, Any] | None:
        """The axiom layer of the model, flattened and filterable.

        ``kind`` narrows to one category (restriction / equivalence / disjoint /
        classExpression / property / individual / import); ``query`` is a
        case-insensitive substring over the axiom's own JSON. The answer always
        carries ``counts`` (per category) and ``total`` — a truncated list says
        how much it left out instead of looking complete.
        """
        described = self.describe(agent_id)
        if described is None:
            return None
        model = described.get("model") or {}
        axiom = model.get("axioms") if isinstance(model, dict) else None
        items = self._flatten_axioms(axiom if isinstance(axiom, dict) else {})
        counts: dict[str, int] = {}
        for item in items:
            category = str(item.get("category") or "")
            counts[category] = counts.get(category, 0) + 1
        kind = (kind or "").strip()
        needle = (query or "").strip().lower()
        selected = [
            item
            for item in items
            if (not kind or item.get("category") == kind)
            and (not needle or needle in json_dumps(item).lower())
        ]
        limit = max(1, int(limit))
        return {
            "kind": kind or "all",
            "q": query or "",
            "counts": counts,
            "total": len(selected),
            "items": selected[:limit],
            "truncated": len(selected) > limit,
            "reasoning": model.get("reasoning") if isinstance(model, dict) else None,
        }

    # ---------------------------------------------------------- reasoning core

    def _owl_rows(self, agent_id: str) -> list[dict[str, Any]]:
        """The cached OWL rows that carry a graph — the reasoners' input."""
        rows = [
            row
            for row in self._cached(agent_id).values()
            if row["format"] == "owl" and row["status"] == "ok" and row.get("graph")
        ]
        return sorted(rows, key=lambda row: str(row.get("url") or ""))

    @staticmethod
    def _graph_digest(rows: list[dict[str, Any]]) -> str:
        """The merged graph's digest, over the merged N-Triples each row stores.

        The row's ``sha256`` is the *base document's* bytes; the graph also holds
        the documents resolved through ``owl:imports``. Hashing the stored graph
        text (still no rdflib parse) makes an import change invalidate the
        reasoning cache, which a source-only digest would miss.
        """
        graphs = [str(row.get("graph") or "") for row in rows if row.get("graph")]
        if not graphs:
            return ""
        return hashlib.sha256("\n".join(graphs).encode("utf-8")).hexdigest()

    @staticmethod
    def _graph_of(rows: list[dict[str, Any]]) -> tuple[Any, str] | None:
        """The merged rdflib graph of the OWL rows and its ontology IRI, or None.

        A row whose stored N-Triples will not parse is skipped — the first row
        included: one damaged cache entry must not fail the whole view.
        """
        from rdflib import URIRef

        graph = None
        for row in rows:
            text = row.get("graph") or ""
            if not text:
                continue
            try:
                part = load_graph(text, fmt="nt")
            except Exception:  # noqa: BLE001 - a damaged row is skipped, not fatal
                continue
            graph = part if graph is None else graph + part
        if graph is None:
            return None
        ontology = ""
        for subject in graph.subjects(
            URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
            URIRef("http://www.w3.org/2002/07/owl#Ontology"),
        ):
            if isinstance(subject, URIRef):
                ontology = str(subject)
                break
        return graph, ontology

    @staticmethod
    def _read_reasoning(rows: list[dict[str, Any]], graph_sha: str) -> dict[str, Any]:
        """The reasoning already computed for this exact graph, per engine.

        The cache key is the graph's own digest (which folds in every source's
        sha256), so RL and DL never leak into each other and a source change
        invalidates both at once.
        """
        for row in rows:
            model = json_loads(row.get("model"), None)
            if not isinstance(model, dict):
                continue
            block = model.get("reasoning")
            if isinstance(block, dict) and block.get("graphSha") == graph_sha:
                by_engine = block.get("byEngine")
                return {
                    "graphSha": graph_sha,
                    "byEngine": dict(by_engine) if isinstance(by_engine, dict) else {},
                    "triples": int(block.get("triples") or 0),
                }
        return {"graphSha": graph_sha, "byEngine": {}, "triples": 0}

    def _write_reasoning(self, agent_id: str, rows: list[dict[str, Any]], cache: dict[str, Any]) -> None:
        """Persist the reasoning cache on the first OWL row's model."""
        row = rows[0]
        model = json_loads(row.get("model"), None)
        if not isinstance(model, dict):
            model = {}
        updated = {**model, "reasoning": cache}
        text = json_dumps(updated)
        with self.database.connect() as connection:
            cursor = connection.execute(
                "UPDATE agent_ontologies SET model = ? WHERE agent_id = ? AND format = ? AND sha256 = ?",
                (text, agent_id, row["format"], str(row.get("sha256") or "")),
            )
            if cursor.rowcount == 0:
                # The row was re-fetched while this reasoning ran: the newer
                # model wins and this result is simply not cached.
                return
        row["model"] = text

    def _dl_availability(self, *, reprobe: bool = False) -> dict[str, Any]:
        probe = probe_dl(refresh=reprobe)
        return {
            "ok": bool(probe.get("available")),
            "engine": probe.get("engine") or "hermit",
            "version": probe.get("version") or "",
            "reason": probe.get("reason") or "",
        }

    def _run_engine(self, engine: str, graph: Any, ontology_iri: str) -> dict[str, Any]:
        if engine == "dl":
            return reason_dl(
                graph,
                ontology_iri=ontology_iri,
                max_triples=int(self.settings.ontology_max_triples),
                timeout_s=float(self.settings.ontology_reason_timeout),
            )
        return reason_rl(
            graph,
            max_triples=int(self.settings.ontology_rl_max_triples),
            timeout_s=float(self.settings.ontology_rl_timeout),
        )

    @staticmethod
    def _disagreement(by_engine: dict[str, Any]) -> dict[str, Any]:
        """Where RL and DL answer differently — DL wins, and the difference is kept."""
        rl = by_engine.get("rl")
        dl = by_engine.get("dl")
        if not isinstance(rl, dict) or not isinstance(dl, dict):
            return {}
        if rl.get("skipped") or dl.get("skipped"):
            return {}
        if rl.get("consistent") == dl.get("consistent"):
            return {}
        return {
            "field": "consistent",
            "rl": rl.get("consistent"),
            "dl": dl.get("consistent"),
            "preferred": "dl",
        }

    def _reasoning(
        self,
        agent_id: str,
        rows: list[dict[str, Any]],
        *,
        request: str = "auto",
        compute: bool = True,
        compute_dl: bool = False,
        reprobe: bool = False,
    ) -> dict[str, Any] | None:
        graph_sha = self._graph_digest(rows)
        if not graph_sha:
            return None
        availability = {"rl": engine_available("rl"), "dl": self._dl_availability(reprobe=reprobe)}
        resolution = resolve_engine(request, self.settings.ontology_reasoner, availability)
        resolved = resolution["resolved"]

        with self._lock_for(agent_id):
            # Another thread may have written the block while we waited for the
            # lock: re-read the rows so the cache lookup sees it, or the lock
            # would serialise the work without preventing the duplicate.
            fresh = self._owl_rows(agent_id)
            if fresh:
                rows = fresh
                graph_sha = self._graph_digest(rows)
            cache = self._read_reasoning(rows, graph_sha)
            by_engine = cache["byEngine"]
            triples = int(cache.get("triples") or 0)
            changed = False
            need_rl = compute and "rl" not in by_engine and bool(availability["rl"].get("ok"))
            # DL is its own engine, not "whichever engine resolved": an explicit
            # `engine=rl`, or an `auto` on a host without DL, resolves to "rl"
            # while compute_dl stays True — treating that as DL would store DL's
            # result (and DL's cap) under "rl".
            need_dl = (
                compute
                and compute_dl
                and resolved == "dl"
                and "dl" not in by_engine
                and bool(availability.get("dl", {}).get("ok"))
            )
            # The graph is parsed only when an engine actually has to run: a view
            # served from cache answers without touching rdflib at all.
            if need_rl or need_dl:
                # Each engine has its own cap and is reported against that one:
                # an ontology between the RL cap and the DL cap is skipped for RL
                # but still reasoned about by DL. Estimate the triple count from
                # the stored N-Triples (one per line) first so an ontology above
                # a cap is reported ``too_large`` without paying for the parse.
                estimate = sum(str(row.get("graph") or "").count("\n") for row in rows)
                rl_cap = int(self.settings.ontology_rl_max_triples)
                dl_cap = int(self.settings.ontology_max_triples)
                if need_rl and estimate > rl_cap:
                    triples = estimate
                    cache["triples"] = triples
                    by_engine["rl"] = skipped_result(
                        RL_ENGINE, f"too_large: {estimate} triples > {rl_cap}", estimate
                    )
                    changed = True
                if need_dl and "dl" not in by_engine and estimate > dl_cap:
                    triples = estimate
                    cache["triples"] = triples
                    by_engine["dl"] = skipped_result(
                        DL_ENGINE, f"too_large: {estimate} triples > {dl_cap}", estimate
                    )
                    changed = True
                still_wanted = (need_rl and "rl" not in by_engine) or (
                    need_dl and "dl" not in by_engine
                )
                if still_wanted:
                    graph_info = self._graph_of(rows)
                    if graph_info is not None:
                        graph, ontology_iri = graph_info
                        triples = len(graph)
                        cache["triples"] = triples
                        if need_rl and "rl" not in by_engine:
                            by_engine["rl"] = self._run_engine("rl", graph, ontology_iri)
                            changed = True
                        if need_dl and "dl" not in by_engine:
                            by_engine["dl"] = self._run_engine("dl", graph, ontology_iri)
                            changed = True
            if changed:
                self._write_reasoning(agent_id, rows, cache)

        default_engine = resolve_engine("auto", self.settings.ontology_reasoner, availability)["resolved"]
        pending = [
            engine
            for engine in ("rl", "dl")
            if engine not in by_engine and availability.get(engine, {}).get("ok")
        ]
        view: dict[str, Any] = {
            "available": availability,
            "requested": resolution["requested"],
            "default": default_engine,
            "resolved": resolved,
            "engineSource": resolution["engineSource"],
            "fallbackReason": resolution["fallbackReason"],
            "byEngine": by_engine,
            "triples": triples,
            "graphSha": graph_sha,
            "pending": pending,
            "scope": "merged_owl_graph",
        }
        disagreement = self._disagreement(by_engine)
        if disagreement:
            view["disagreement"] = disagreement
        return view

    @staticmethod
    def _flatten_axioms(axiom: dict[str, Any]) -> list[dict[str, Any]]:
        """Every axiom in the model as one flat, filterable list."""
        items: list[dict[str, Any]] = []

        def add(category: str, entry: Any) -> None:
            if isinstance(entry, dict):
                items.append({"category": category, **entry})
            else:
                items.append({"category": category, "value": entry})

        for entry in axiom.get("restrictions") or []:
            add("restriction", entry)
        for entry in axiom.get("equivalences") or []:
            add("equivalence", entry)
        for entry in axiom.get("disjoints") or []:
            add("disjoint", entry)
        for entry in axiom.get("classExpressions") or []:
            add("classExpression", entry)
        property_axioms = axiom.get("propertyAxioms")
        if isinstance(property_axioms, dict):
            for name in ("subPropertyOf", "inverseOf", "chains", "characteristics"):
                for entry in property_axioms.get(name) or []:
                    add("property", {"axiom": name, "value": entry})
        individual_axioms = axiom.get("individualAxioms")
        if isinstance(individual_axioms, dict):
            for name in ("sameAs", "differentFrom"):
                for entry in individual_axioms.get(name) or []:
                    add("individual", {"axiom": name, "value": entry})
        for entry in axiom.get("imports") or []:
            add("import", entry)
        return items

    # ------------------------------------------------------------------ imports

    def _read_owl(self, base_url: str, text: str) -> tuple[dict[str, Any], list[str], str]:
        """Read an OWL document: parse, follow its imports within bounds, normalize.

        Returns ``(model, warnings, graphText)``. The graph text is the merged
        N-Triples kept in the row, so both the reasoners and any later import
        question see the same graph the model was built from.
        """
        try:
            triples = parse_rdf(text)
        except (TurtleError, RdfError) as exc:
            raise OntologyParseError(str(exc)) from exc
        graph = to_graph(triples)
        followed: dict[str, str] = {}
        if self.settings.ontology_imports:
            self._follow_imports(graph, base_url, followed)
        model, warnings = normalize_owl(graph_triples(graph), followed=followed)
        return model, warnings, graph.serialize(format="nt")

    def _follow_imports(self, graph: Any, base_url: str, followed: dict[str, str]) -> None:
        """Resolve ``owl:imports`` breadth-first: hop limit, byte budget, no cycles.

        Every import IRI gets an entry in ``followed`` — ``"ok"`` or the reason
        it was not followed — so the normalizer can report "not followed: …"
        instead of dropping the statement. The fetch goes through the same
        :class:`GuardedFetcher` as the source itself (https only, public
        addresses only, DNS pinned).
        """
        max_depth = int(self.settings.ontology_import_depth)
        budget = int(self.settings.ontology_import_bytes)
        deadline = time.monotonic() + IMPORT_DEADLINE_SECONDS
        visited: set[str] = {base_url}
        spent = 0
        attempts = 0
        frontier = imports_of_graph(graph)
        depth = 1
        while frontier and depth <= max_depth:
            next_frontier: list[str] = []
            for iri in frontier:
                if iri in visited:
                    followed.setdefault(iri, "ok")
                    continue
                if not iri.startswith(("http://", "https://")):
                    followed[iri] = f"not an http(s) IRI: {iri}"
                    continue
                if attempts >= IMPORT_LIMIT:
                    followed[iri] = f"import limit reached ({IMPORT_LIMIT} documents)"
                    continue
                # The budget is checked *before* the fetch and handed to it: once
                # it is spent nothing more is downloaded, and a document that
                # would exceed what is left fails at the fetch instead of after
                # the body is already in memory.
                remaining_bytes = budget - spent
                if remaining_bytes <= 0:
                    followed[iri] = f"byte budget exceeded ({budget} bytes)"
                    continue
                if time.monotonic() >= deadline:
                    followed[iri] = f"import deadline reached ({IMPORT_DEADLINE_SECONDS:g}s)"
                    continue
                attempts += 1
                visited.add(iri)
                try:
                    document = self._fetch_import(iri, remaining_bytes)
                except FetchError as exc:
                    if exc.code == "CARD_TOO_LARGE":
                        # Stopped at the remaining budget before the body was
                        # read: the budget is gone for every later import too.
                        spent = budget
                        followed[iri] = f"byte budget exceeded ({budget} bytes)"
                        continue
                    followed[iri] = f"fetch failed: {exc.code}: {exc.message}"
                    continue
                body = document.body or b""
                if spent + len(body) > budget:
                    spent = budget
                    followed[iri] = f"byte budget exceeded ({budget} bytes)"
                    continue
                spent += len(body)
                try:
                    imported = load_graph(body.decode("utf-8", errors="replace"))
                except Exception as exc:  # noqa: BLE001 - an import that will not parse says so
                    followed[iri] = f"parse failed: {exc}"
                    continue
                for triple in imported:
                    graph.add(triple)
                followed[iri] = "ok"
                next_frontier.extend(imports_of_graph(imported))
            # An import that points back at something already loaded (the base
            # document, or an earlier import) is a cycle: record it as ok so
            # normalize_owl does not report it as "not followed".
            for iri in next_frontier:
                if iri in visited:
                    followed.setdefault(iri, "ok")
            frontier = [iri for iri in next_frontier if iri not in visited]
            depth += 1
        for iri in frontier:
            followed.setdefault(iri, f"depth limit reached ({max_depth} hops)")

    # ---------------------------------------------------------------- internals

    def _fresh(self, row: dict[str, Any], url: str, card_hash: str, refresh: bool) -> bool:
        if refresh:
            return False
        if row["url"] != url or str(row.get("card_hash") or "") != card_hash:
            return False
        try:
            fetched = parse_instant(str(row.get("fetched_at") or ""))
        except ValueError:
            return False
        ttl = CACHE_TTL_SECONDS if row["status"] == "ok" else FAILURE_TTL_SECONDS
        return (utcnow() - fetched).total_seconds() < ttl

    def _fetch_source(self, agent_id: str, fmt: str, url: str, card_hash: str) -> dict[str, Any]:
        try:
            document = self.fetcher.fetch(url, expect_json=False)
        except FetchError as exc:
            code = _FETCH_CODES.get(exc.code, "unreachable")
            return self._store(
                agent_id, fmt, url, card_hash, None, "error", f"{code}: {exc.message}", None, None
            )

        body_bytes = document.body or b""
        text = body_bytes.decode("utf-8", errors="replace")
        if not text.strip():
            return self._store(agent_id, fmt, url, card_hash, body_bytes, "error", "empty", text, None)
        graph_text: str | None = None
        try:
            if fmt == "linkml":
                model, warnings = parse_linkml(text)
            elif fmt == "owl":
                model, warnings, graph_text = self._read_owl(url, text)
            elif fmt == "instances":
                model, warnings = parse_instances(text)
            else:
                # Nothing in a card can name another format, but a stale row or a
                # future one must fail as "unknown format", not as a confusing
                # "no @graph of typed nodes" from the JSON-LD reader.
                return self._store(
                    agent_id, fmt, url, card_hash, body_bytes, "error", f"unknown_format: {fmt}", text, None
                )
        except OntologyParseError as exc:
            return self._store(
                agent_id, fmt, url, card_hash, body_bytes, "error", f"parse_error: {exc}", text, None
            )
        if warnings:
            model = {**model, "warnings": warnings}
        return self._store(agent_id, fmt, url, card_hash, body_bytes, "ok", "", text, model, graph_text)

    def _cached(self, agent_id: str) -> dict[str, dict[str, Any]]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM agent_ontologies WHERE agent_id = ?", (agent_id,)
            ).fetchall()
        return {row["format"]: dict(row) for row in rows}

    def _store(
        self,
        agent_id: str,
        fmt: str,
        url: str,
        card_hash: str,
        body_bytes: bytes | None,
        status: str,
        error: str,
        body_text: str | None,
        model: dict[str, Any] | None,
        graph_text: str | None = None,
    ) -> dict[str, Any]:
        digest = hashlib.sha256(body_bytes).hexdigest() if body_bytes is not None else ""
        fetched_at = iso()
        model_text = json_dumps(model) if model is not None else None
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO agent_ontologies
                    (agent_id, format, url, card_hash, sha256, fetched_at, status, error, body, model, graph)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id, format) DO UPDATE SET
                    url = excluded.url,
                    card_hash = excluded.card_hash,
                    sha256 = excluded.sha256,
                    fetched_at = excluded.fetched_at,
                    status = excluded.status,
                    error = excluded.error,
                    body = excluded.body,
                    model = excluded.model,
                    graph = excluded.graph
                """,
                (
                    agent_id,
                    fmt,
                    url,
                    card_hash,
                    digest,
                    fetched_at,
                    status,
                    error,
                    body_text,
                    model_text,
                    graph_text,
                ),
            )
        return {
            "agent_id": agent_id,
            "format": fmt,
            "url": url,
            "card_hash": card_hash,
            "sha256": digest,
            "fetched_at": fetched_at,
            "status": status,
            "error": error,
            "body": body_text,
            "model": model_text,
            "graph": graph_text,
        }

    @staticmethod
    def _entry(row: dict[str, Any]) -> dict[str, Any]:
        code, detail = "", ""
        if row["status"] != "ok" and row.get("error"):
            code, _, detail = str(row["error"]).partition(": ")
        return {
            "format": row["format"],
            "url": row["url"],
            "status": row["status"],
            "errorCode": code,
            "errorDetail": detail,
            "fetchedAt": row["fetched_at"],
            "sha256": row.get("sha256") or "",
            "bytes": len((row.get("body") or "").encode("utf-8")),
        }
