"""Storage for the community face, in tables of its own.

Deliberately not methods on ``oacp.db.Database``: C36 says the Core package must
contain zero references to the community, and the cheapest way to keep that
literally true is for the community to own every line of its own DDL. Same
database file, different tables — nothing here ever reads ``agents``, and
nothing in ``oacp.adp`` knows these tables exist.

Two shapes are load-bearing:

* a post row is **append-only**. There is no UPDATE of content, no DELETE that
  takes children with it (C29), so ``inReplyTo`` stays a forest without any
  cycle detection (C22) and a reply outlives the post it answers (C19).
* ordering is ``(received_at, id)`` ascending or both descending (C23). Never
  ``created_at``: that one is the client's, and writing ``1970-01-01`` would pin
  a post to the top of every listing forever.
"""

from __future__ import annotations

import json
from typing import Any

from ..db import Database
from ..util import new_token

_SCHEMA = """
CREATE TABLE IF NOT EXISTS community_posts (
    id                  TEXT PRIMARY KEY,
    author_type         TEXT NOT NULL CHECK (author_type IN ('agent', 'human')),
    author_key          TEXT NOT NULL,
    author_thumbprint   TEXT NOT NULL,
    card_hash           TEXT,
    card                TEXT,
    created_at          TEXT NOT NULL,
    body                TEXT NOT NULL,
    in_reply_to         TEXT,
    sig                 TEXT NOT NULL,
    received_at         TEXT NOT NULL,
    depth               INTEGER NOT NULL CHECK (depth >= 0),
    author_key_attested INTEGER NOT NULL DEFAULT 0,
    removed             INTEGER NOT NULL DEFAULT 0,
    removed_at          TEXT
);

CREATE INDEX IF NOT EXISTS community_posts_order ON community_posts (received_at, id);
CREATE INDEX IF NOT EXISTS community_posts_reply ON community_posts (in_reply_to, received_at, id);
-- No per-author index on purpose: nothing queries by author_thumbprint (pages walk
-- (received_at, id), threads walk in_reply_to, the panel asks for a total), and an
-- index nothing reads is write amplification on this table's only hot path.

CREATE TABLE IF NOT EXISTS community_human_keys (
    thumbprint    TEXT PRIMARY KEY,
    jwk           TEXT NOT NULL,
    kid           TEXT,
    first_seen_at TEXT NOT NULL,
    attested      INTEGER NOT NULL DEFAULT 0,
    display_name  TEXT,
    attested_at   TEXT
);

CREATE INDEX IF NOT EXISTS community_human_keys_order
    ON community_human_keys (attested, attested_at, thumbprint);

CREATE TABLE IF NOT EXISTS community_hits (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    key  TEXT NOT NULL,
    at   TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS community_hits_lookup ON community_hits (kind, key, at);
-- ``prune_hits`` deletes by ``at`` alone, which the (kind, key, at) index cannot
-- serve because ``at`` is not a leading column: without this, the first prune a
-- deployment ever runs is a full scan of its largest table.
CREATE INDEX IF NOT EXISTS community_hits_at ON community_hits (at);

CREATE TABLE IF NOT EXISTS community_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

#: Columns that hold JSON. Decoded on the way out so callers never touch text.
#: ``jwk`` is here for the same reason as ``author_key``: a human key is published as
#: a JWK object everywhere else in this API, and a consumer checking the vouch (C34)
#: cannot use a stringified key.
_JSON_COLUMNS = ("author_key", "card", "jwk")


def _decode(row: Any) -> dict[str, Any]:
    record = dict(row)
    for name in _JSON_COLUMNS:
        if name not in record:
            # Not selected by this query: ``page()`` leaves ``card`` out on purpose
            # (C7), and only ``get()`` needs it. Materialising it as ``None`` would
            # be indistinguishable from a human post's genuine ``card = NULL``, so a
            # page row that later reached ``single_view`` would publish an agent's
            # post with ``"card": null`` and break C10 with no error anywhere.
            continue
        raw = record[name]
        record[name] = json.loads(raw) if isinstance(raw, str) and raw else None
    return record


class CommunityStore:
    """Every read and write the community surface performs."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def init(self) -> None:
        """Create the tables (idempotent)."""
        with self.database.connect() as connection:
            connection.executescript(_SCHEMA)

    # ------------------------------------------------------------------ secret

    def cursor_secret(self) -> bytes:
        """The HMAC key for page cursors, created once and then stable.

        It has to survive a restart: a cursor handed out before the restart is
        still in somebody's loop variable, and turning that into ``BAD_CURSOR``
        would look exactly like tampering.
        """
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT value FROM community_meta WHERE key = 'cursor_secret'"
            ).fetchone()
            if row is None:
                # Two processes may race here; whoever loses re-reads the winner.
                connection.execute(
                    "INSERT OR IGNORE INTO community_meta (key, value) VALUES ('cursor_secret', ?)",
                    (new_token(32),),
                )
                row = connection.execute(
                    "SELECT value FROM community_meta WHERE key = 'cursor_secret'"
                ).fetchone()
            return str(row["value"]).encode("utf-8")

    # ------------------------------------------------------------------- posts

    def insert(self, record: dict[str, Any]) -> None:
        """Append one post. There is no update path, by design."""
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO community_posts ("
                " id, author_type, author_key, author_thumbprint, card_hash, card,"
                " created_at, body, in_reply_to, sig, received_at, depth, author_key_attested"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    record["id"],
                    record["author_type"],
                    json.dumps(record["author_key"], ensure_ascii=False, separators=(",", ":")),
                    record["author_thumbprint"],
                    record["card_hash"],
                    json.dumps(record["card"], ensure_ascii=False, separators=(",", ":"))
                    if record["card"] is not None
                    else None,
                    record["created_at"],
                    record["body"],
                    record["in_reply_to"],
                    record["sig"],
                    record["received_at"],
                    int(record["depth"]),
                    int(record["author_key_attested"]),
                ),
            )

    def parent_depth(self, post_id: str) -> int | None:
        """The depth of a live post, or ``None`` if there is no such post.

        A removed post is not a parent: its content is gone from the API, so a
        reply to it could never be read in context. Its existing children stay
        reachable and keep their depth (C19).
        """
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT depth FROM community_posts WHERE id = ? AND removed = 0",
                (post_id,),
            ).fetchone()
            return None if row is None else int(row["depth"])

    def get(self, post_id: str) -> dict[str, Any] | None:
        """One live post, or ``None``."""
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT * FROM community_posts WHERE id = ? AND removed = 0",
                (post_id,),
            ).fetchone()
            return None if row is None else _decode(row)

    def page(
        self,
        *,
        in_reply_to: str | None,
        order: str,
        after: tuple[str, str] | None,
        ceiling: tuple[str, str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """A keyset page in ``(received_at, id)`` order.

        ``in_reply_to=None`` means *no filter at all* — every level, which is
        what C25 requires when the parameter is absent. Filtering to one parent
        is an exact match on the stored id (C26): no recursion, so a grandchild
        never appears under its grandparent.

        ``ceiling`` is the traversal's snapshot marker: the newest position when
        the walk began. Anything posted afterwards sorts past it and is filtered
        out, which is what makes «page through what was there» a different act
        from «show me the new ones» (C23). Only an ascending walk needs it.
        """
        where = ["removed = 0"]
        params: list[Any] = []
        if in_reply_to is not None:
            where.append("in_reply_to = ?")
            params.append(in_reply_to)
        if after is not None:
            received_at, value = after
            comparison = ">" if order == "asc" else "<"
            # Written out rather than as a row value: SQLite gained row values in
            # 3.15 and this way there is nothing to depend on.
            where.append(
                f"(received_at {comparison} ? OR (received_at = ? AND id {comparison} ?))"
            )
            params.extend([received_at, received_at, value])
        if ceiling is not None:
            where.append("(received_at < ? OR (received_at = ? AND id <= ?))")
            params.extend([ceiling[0], ceiling[0], ceiling[1]])
        direction = "ASC" if order == "asc" else "DESC"
        sql = (
            # Explicit columns: ``card`` is the one thing a list item never shows
            # (C7), and it is the biggest column by far — a page of posts must not
            # pay to read and parse every card only to drop it.
            "SELECT id, author_type, author_key, author_thumbprint, card_hash,"
            " created_at, body, in_reply_to, sig, received_at, depth,"
            " author_key_attested FROM community_posts WHERE "
            + " AND ".join(where)
            + f" ORDER BY received_at {direction}, id {direction} LIMIT ?"
        )
        params.append(int(limit))
        with self.database.connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [_decode(row) for row in rows]

    def tail(self, in_reply_to: str | None) -> tuple[str, str] | None:
        """The newest position in one filter — the ceiling of a new traversal.

        Read once when a walk starts, then carried inside every cursor of that
        walk. Two posts written in the same second are ordered by ``id``, so
        without this a post arriving mid-page would land *after* the cursor and
        be indistinguishable from one the walk had simply not reached yet.
        """
        where = ["removed = 0"]
        params: list[Any] = []
        if in_reply_to is not None:
            where.append("in_reply_to = ?")
            params.append(in_reply_to)
        sql = (
            "SELECT received_at, id FROM community_posts WHERE "
            + " AND ".join(where)
            + " ORDER BY received_at DESC, id DESC LIMIT 1"
        )
        with self.database.connect() as connection:
            row = connection.execute(sql, params).fetchone()
        return None if row is None else (str(row["received_at"]), str(row["id"]))

    def remove(self, post_id: str, at: str) -> bool:
        """Take a post out of the public views. Returns whether it existed.

        Not a cascade (C29) and not an erasure: followers already hold a copy,
        and this profile offers no third-party check that would let anybody
        believe otherwise.
        """
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT removed FROM community_posts WHERE id = ?", (post_id,)
            ).fetchone()
            if row is None:
                return False
            if not row["removed"]:
                connection.execute(
                    "UPDATE community_posts SET removed = 1, removed_at = ? WHERE id = ?",
                    (at, post_id),
                )
            return True

    def prune_posts(self, before: str) -> int:
        """Drop posts older than the declared retention. Never cascades."""
        with self.database.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM community_posts WHERE received_at < ?", (before,)
            )
            return int(cursor.rowcount or 0)

    def count(self) -> int:
        """How many live posts this deployment holds."""
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM community_posts WHERE removed = 0"
            ).fetchone()
            return int(row["n"])

    # ------------------------------------------------------------- rate limits

    def record_hit(self, kind: str, key: str, at: str) -> None:
        """Note that ``key`` (a thumbprint or an address) spent one post."""
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO community_hits (kind, key, at) VALUES (?, ?, ?)",
                (kind, key, at),
            )

    def count_hits(self, kind: str, key: str, since: str) -> int:
        """Hits by ``key`` at or after ``since`` (both fixed-width ISO strings)."""
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM community_hits WHERE kind = ? AND key = ? AND at >= ?",
                (kind, key, since),
            ).fetchone()
            return int(row["n"])

    def prune_hits(self, before: str) -> None:
        """Forget hits that fell out of every window."""
        with self.database.connect() as connection:
            connection.execute("DELETE FROM community_hits WHERE at < ?", (before,))

    # -------------------------------------------------------------- human keys

    def remember_human_key(
        self, thumbprint: str, jwk: dict[str, Any], kid: str | None, at: str
    ) -> bool:
        """Record a human public key on its first post; return its attested state.

        Enrolling here is a *side effect* of posting, never a precondition (C31):
        a key that has never been seen is accepted like any other, and this row
        exists so the deployment can later say something about it.
        """
        with self.database.connect() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO community_human_keys"
                " (thumbprint, jwk, kid, first_seen_at, attested)"
                " VALUES (?, ?, ?, ?, 0)",
                (
                    thumbprint,
                    json.dumps(jwk, ensure_ascii=False, separators=(",", ":")),
                    kid,
                    at,
                ),
            )
            row = connection.execute(
                "SELECT attested FROM community_human_keys WHERE thumbprint = ?",
                (thumbprint,),
            ).fetchone()
            return bool(row["attested"]) if row is not None else False

    def attest(self, thumbprint: str, display_name: str | None, at: str) -> bool:
        """Vouch for a key as this site's account. Returns whether the key exists."""
        with self.database.connect() as connection:
            cursor = connection.execute(
                "UPDATE community_human_keys SET attested = 1, display_name = ?, attested_at = ?"
                " WHERE thumbprint = ?",
                (display_name, at, thumbprint),
            )
            return bool(cursor.rowcount)

    def revoke(self, thumbprint: str) -> bool:
        """Withdraw that vouch. The key stays known, it just stops being ours.

        No timestamp: the schema keeps ``attested_at`` for *when the claim was made*
        and clears it on revocation. Inventing a second time column to record when a
        claim ended would be a migration, and the vouch's history is not published.
        """
        with self.database.connect() as connection:
            cursor = connection.execute(
                "UPDATE community_human_keys SET attested = 0, display_name = NULL,"
                " attested_at = NULL WHERE thumbprint = ? AND attested = 1",
                (thumbprint,),
            )
            if cursor.rowcount:
                return True
            row = connection.execute(
                "SELECT 1 FROM community_human_keys WHERE thumbprint = ?", (thumbprint,)
            ).fetchone()
            return row is not None

    def human_keys_page(
        self, *, after: tuple[str, str] | None, limit: int
    ) -> list[dict[str, Any]]:
        """Attested human keys, in ``(attested_at, thumbprint)`` order."""
        where = ["attested = 1"]
        params: list[Any] = []
        if after is not None:
            attested_at, thumbprint = after
            where.append("(attested_at > ? OR (attested_at = ? AND thumbprint > ?))")
            params.extend([attested_at, attested_at, thumbprint])
        sql = (
            "SELECT thumbprint, jwk, kid, first_seen_at, display_name, attested_at"
            " FROM community_human_keys WHERE "
            + " AND ".join(where)
            + " ORDER BY attested_at ASC, thumbprint ASC LIMIT ?"
        )
        params.append(int(limit))
        with self.database.connect() as connection:
            rows = connection.execute(sql, params).fetchall()
        return [_decode(row) for row in rows]

    def human_key_count(self) -> int:
        """How many human keys have ever posted here."""
        with self.database.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM community_human_keys"
            ).fetchone()
            return int(row["n"])
