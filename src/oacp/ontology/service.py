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
from typing import Any

from ..adp import card as cardmod
from ..adp.fetcher import FetchError, GuardedFetcher
from ..config import Settings
from ..db import Database
from ..util import iso, json_dumps, json_loads, parse_instant, utcnow
from .parse import OntologyParseError, merge_models, parse_instances, parse_linkml, parse_owl

#: How long a successfully fetched source is trusted before it is fetched again.
CACHE_TTL_SECONDS = 600
#: A failed fetch is retried sooner than a good one — the server may be back.
FAILURE_TTL_SECONDS = 60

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

    @property
    def fetcher(self) -> GuardedFetcher:
        """A fetcher built on first use — tests can inject their own."""
        if self._fetcher is None:
            self._fetcher = GuardedFetcher(
                # ``None`` = no size cap: the ontology is shown whole (see module docstring).
                max_bytes=None,
                connect_timeout=min(5.0, self.settings.a2a_timeout),
                total_timeout=min(60.0, self.settings.a2a_timeout),
                user_agent=self.settings.user_agent,
                allow_private=self.settings.allow_private_agents,
                # A document, not JSON: an origin that content-negotiates must not 406.
                accept="*/*",
            )
        return self._fetcher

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

    def describe(self, agent_id: str, *, refresh: bool = False) -> dict[str, Any] | None:
        """The whole view: declaration state, each source's status and the model.

        Returns None when no such agent exists (the route answers 404). When the
        card declares nothing the answer is ``state: "absent"`` and the caller
        shows no entry at all.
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
        try:
            if fmt == "linkml":
                model, warnings = parse_linkml(text)
            elif fmt == "owl":
                model, warnings = parse_owl(text)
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
        return self._store(agent_id, fmt, url, card_hash, body_bytes, "ok", "", text, model)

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
    ) -> dict[str, Any]:
        digest = hashlib.sha256(body_bytes).hexdigest() if body_bytes is not None else ""
        fetched_at = iso()
        model_text = json_dumps(model) if model is not None else None
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO agent_ontologies
                    (agent_id, format, url, card_hash, sha256, fetched_at, status, error, body, model)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(agent_id, format) DO UPDATE SET
                    url = excluded.url,
                    card_hash = excluded.card_hash,
                    sha256 = excluded.sha256,
                    fetched_at = excluded.fetched_at,
                    status = excluded.status,
                    error = excluded.error,
                    body = excluded.body,
                    model = excluded.model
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
