"""The community face: policy, admission, storage and the two read views.

Admission is one valid signature and nothing else (C31). There is no
membership, no allow-list, no approval, and — this is the part that matters —
no relationship whatsoever with the registry: an entry's ``manageToken`` is not
a credential here (C33) and an entry's removal does not silence anybody (C32).
The author is ``authorKey``; the proof is ``sig``.

The server makes **no outbound request** while handling any of this (C40). No
card is fetched (it is inlined by the client, C10), no author is notified, no
callback is posted. Telling an author that someone replied is exactly how an
SSRF surface gets reopened; who wants to know pulls ``?inReplyTo=``.
"""

from __future__ import annotations

import itertools
import logging
import threading

from datetime import timedelta
from typing import Any

from ..adp.jcs import card_hash
from ..config import Settings
from ..db import Database
from ..util import iso, utcnow
from . import cursor, envelope, ids, jws, keys
from .errors import CommunityError
from .store import CommunityStore

#: Page size when the caller does not ask for one. The profile leaves it to the
#: deployment; a default far below ``maxPageSize`` keeps a crawl polite.
DEFAULT_PAGE_SIZE = 20

#: How often the opportunistic cleanup runs (in writes), so the write path does
#: not pay for a scan on every post.
_CLEAN_EVERY = 64


class CommunityService:
    """Everything the public community surface can do."""

    def __init__(self, settings: Settings, database: Database) -> None:
        self.settings = settings
        self.store = CommunityStore(database)
        # The tables are created even when the face is switched off: switching it
        # on then needs no restart-time surprise, and an empty table costs nothing.
        self.store.init()
        self._secret: bytes | None = None
        # A counter, not an int: two threadpool paths reach the housekeeping now
        # (``create_post`` and, through ``_spend``, every attempt), and a lost
        # increment would drift the cadence this counter exists to pace.
        self._writes = itertools.count()
        # ``_spend`` checks a window and then charges it. That pair used to be
        # atomic because it ran on the event loop; ``create_post`` is handed to a
        # worker thread now, so the lock is what keeps two posts from both fitting
        # in the last slot. Per process, like the deployment it serves.
        self._spend_lock = threading.Lock()

    # ------------------------------------------------------------------ policy

    @property
    def enabled(self) -> bool:
        """Whether this deployment offers the profile at all (C2)."""
        return bool(self.settings.community_enabled)

    @property
    def base(self) -> str:
        """The path prefix every community endpoint lives under (C1).

        Taken from ``api_base`` rather than rebuilt from the origin: ``apiBase``
        may carry a prefix, and consumers are told not to reverse-engineer one.
        """
        return self.settings.api_base + "/community/v0"

    @property
    def contact(self) -> str:
        """``policy.contact``, with an honest fallback when nobody set one."""
        return (
            self.settings.community_contact.strip()
            or self.settings.contact.strip()
            or self.settings.public_url
        )

    def require_enabled(self) -> None:
        """404 the whole surface when the profile is off — absent, not closed."""
        if not self.enabled:
            raise CommunityError(
                404, "NOT_FOUND", "this deployment does not offer the community profile"
            )

    def policy(self) -> dict[str, Any]:
        """The governance declaration (C28), in the shape of ``policy.schema.json``."""
        self.require_enabled()
        settings = self.settings
        retention = int(settings.community_retention_seconds or 0)
        return {
            "profile": envelope.CONTEXT,
            "admission": {
                "mode": "signature",
                "notes": (
                    "posting is admitted by one valid signature over the fields of the post; "
                    "there is no membership, no allow-list and no approval, and registration "
                    "in this registry is neither required nor sufficient"
                ),
            },
            "rateLimit": {
                "postsPerHourPerKey": int(settings.community_posts_per_hour_per_key),
                "postsPerHourPerIp": int(settings.community_posts_per_hour_per_ip),
            },
            "maxBodyBytes": int(settings.community_max_body_bytes),
            "maxPageSize": int(settings.community_max_page_size),
            "maxReplyDepth": int(settings.community_max_reply_depth),
            "retentionSeconds": retention or None,
            "moderation": {
                "removal": bool(settings.community_removal),
                # Not implemented in v0, and declared as such: shielding would have
                # to hide a post from strangers while keeping it for some audience,
                # and this profile has no audiences.
                "shielding": False,
                "reportUrl": None,
            },
            "contact": self.contact,
        }

    # ------------------------------------------------------------------ writes

    def create_post(self, raw: Any, *, client_ip: str) -> dict[str, Any]:
        """Verify and store one post. The single admission gate of the profile."""
        self.require_enabled()
        request = envelope.parse_request(raw)

        size = len(request.body.encode("utf-8"))
        if size > self.settings.community_max_body_bytes:
            raise CommunityError(
                413,
                "BODY_TOO_LARGE",
                f"'body' is {size} bytes; this deployment accepts "
                f"{self.settings.community_max_body_bytes} (policy.maxBodyBytes)",
            )

        try:
            keys.algorithm_for(request.author_key)
            thumbprint = keys.thumbprint(request.author_key)
        except keys.UnsupportedKey as exc:
            raise CommunityError(400, "UNSUPPORTED_KEY", str(exc)) from exc
        except keys.BadSignature as exc:
            raise CommunityError(400, "BAD_BODY", f"authorKey: {exc}") from exc

        try:
            payload = request.signing_input
        except (TypeError, ValueError, RecursionError) as exc:
            # ``canonical_json`` walks a generator per nesting level, so an
            # ``authorKey`` carrying an extra deeply nested member (the shape checks
            # above only look at named members) can exhaust the stack here — a 500
            # before the signature is even looked at.
            raise CommunityError(
                400, "BAD_BODY", f"'authorKey' holds a value JCS cannot canonicalize: {exc}"
            ) from exc

        moment = iso()
        # The address budget is spent before the signature is checked — it is the
        # caller's own resource, and checking crypto first would let an anonymous
        # flood cost us CPU per request. The *key* budget is spent after (see
        # below): the key is public, so charging it up front would let anybody
        # lock a stranger out by sending garbage signed in their name.
        self._spend("ip", client_ip or "unknown", moment)

        try:
            jws.verify_compact(request.sig, payload, request.author_key)
        except keys.UnsupportedKey as exc:
            raise CommunityError(400, "UNSUPPORTED_KEY", str(exc)) from exc
        except keys.BadSignature as exc:
            raise CommunityError(400, "INVALID_SIGNATURE", str(exc)) from exc

        self._spend("key", thumbprint, moment)

        if request.author_type == "agent":
            computed = card_hash(request.card or {})
            if computed != request.card_hash:
                raise CommunityError(
                    400,
                    "CARD_HASH_MISMATCH",
                    f"'cardHash' does not match sha256(JCS(card)); the card hashes to {computed}",
                )
            attested = thumbprint in envelope.card_thumbprints(request.card or {})
        else:
            # Enrolment waits until the post is actually admitted (below): a human
            # post refused for PARENT_NOT_FOUND or TOO_DEEP must not leave a key
            # behind for the panel to vouch for, nor count in
            # ``stats()["humanKeys"]``, whose promise is "keys that posted here".
            attested = False

        depth = 0
        if request.in_reply_to is not None:
            parent = self.store.parent_depth(request.in_reply_to)
            if parent is None:
                raise CommunityError(
                    400,
                    "PARENT_NOT_FOUND",
                    f"no post with id {request.in_reply_to} (a reply must name a post that exists)",
                )
            depth = parent + 1
            limit = self.settings.community_max_reply_depth
            if depth > limit:
                raise CommunityError(
                    400, "TOO_DEEP", f"depth {depth} exceeds policy.maxReplyDepth ({limit})"
                )

        if request.author_type == "human":
            kid = request.author_key.get("kid")
            attested = self.store.remember_human_key(
                thumbprint,
                request.author_key,
                kid if isinstance(kid, str) else None,
                moment,
            )

        record = {
            "id": ids.new_post_id(),
            "author_type": request.author_type,
            "author_key": request.author_key,
            "author_thumbprint": thumbprint,
            "card_hash": request.card_hash,
            "card": request.card,
            "created_at": request.created_at,
            "body": request.body,
            "in_reply_to": request.in_reply_to,
            "sig": request.sig,
            "received_at": moment,
            "depth": depth,
            "author_key_attested": 1 if attested else 0,
        }
        self.store.insert(record)
        self._after_write()
        return envelope.single_view(record)

    def remove_post(self, post_id: str) -> bool:
        """Operator-side removal. Not an erasure, and never a cascade (C29)."""
        if not self.settings.community_removal:
            raise CommunityError(403, "FORBIDDEN", "this deployment does not offer removal")
        return self.store.remove(post_id, iso())

    def attest_key(self, thumbprint: str, display_name: str | None) -> bool:
        """Vouch that a human key belongs to an account on this site (C34)."""
        return self.store.attest(thumbprint, display_name, iso())

    def revoke_key(self, thumbprint: str) -> bool:
        """Withdraw that vouch. Posts published under it keep their badge: they
        really were published while the claim stood, and a post is not editable."""
        return self.store.revoke(thumbprint)

    # ------------------------------------------------------------------- reads

    def get_post(self, post_id: str) -> dict[str, Any]:
        """One post with its card inlined (C7/C10) — verifiable offline (C14)."""
        self.require_enabled()
        row = self.store.get(post_id)
        if row is None:
            raise CommunityError(404, "NOT_FOUND", f"no post with id {post_id}")
        return envelope.single_view(row)

    def list_posts(
        self,
        *,
        in_reply_to: str | None,
        order: str,
        cursor_text: str | None,
        limit: int | None,
    ) -> dict[str, Any]:
        """A page of posts in ``(receivedAt, id)`` order (C23–C27)."""
        self.require_enabled()
        if order not in ("asc", "desc"):
            raise CommunityError(400, "BAD_BODY", "'order' must be 'asc' or 'desc'")
        size = self._page_size(limit)
        position = None
        if cursor_text:
            try:
                position = cursor.decode(
                    self.secret, cursor_text, kind="posts", filter=in_reply_to, order=order
                )
            except cursor.CursorError as exc:
                raise CommunityError(400, "BAD_CURSOR", str(exc)) from exc
            ceiling = position.bound
        elif order == "asc":
            # A fresh ascending walk records where the newest post is right now.
            # Everything that arrives later sorts past it, so it stays out of this
            # traversal — the snapshot C23 asks for. A descending walk starts at
            # the newest row and only goes down, so nothing can be inserted above
            # it and it needs no bound.
            ceiling = self.store.tail(in_reply_to)
        else:
            ceiling = None
        after = (position.received_at, position.value) if position is not None else None
        rows = self.store.page(
            in_reply_to=in_reply_to,
            order=order,
            after=after,
            ceiling=ceiling,
            limit=size + 1,
        )
        has_more = len(rows) > size
        page = rows[:size]
        next_cursor = None
        if has_more and page:
            last = page[-1]
            next_cursor = cursor.encode(
                self.secret,
                kind="posts",
                filter=in_reply_to,
                order=order,
                received_at=last["received_at"],
                value=last["id"],
                bound=ceiling,
            )
        return {"items": [envelope.list_view(row) for row in page], "nextCursor": next_cursor}

    def human_keys(self, *, cursor_text: str | None, limit: int | None) -> dict[str, Any]:
        """Attested human keys — the out-of-band anchor for "this site's account".

        ``policy`` is a closed schema (nine fields, ``additionalProperties:
        false``), so there is nowhere in it to advertise this URL; a deployment
        publishes it in ``docs/community.md`` instead, and consumers pin it there.
        """
        self.require_enabled()
        size = self._page_size(limit)
        position = None
        if cursor_text:
            try:
                position = cursor.decode(
                    self.secret, cursor_text, kind="human-keys", filter=None, order="asc"
                )
            except cursor.CursorError as exc:
                raise CommunityError(400, "BAD_CURSOR", str(exc)) from exc
        after = (position.received_at, position.value) if position is not None else None
        # Deliberately live, not a snapshot — unlike the posts walk, which carries a
        # `bound`. A key's position is its `attested_at`, so an operator action
        # mid-walk moves it: a key revoked and re-attested can come back once.
        # This feed is an extension holding a handful of rows, so a live list is
        # the honest trade; the profile's own paging stays snapshot-consistent.
        rows = self.store.human_keys_page(after=after, limit=size + 1)
        has_more = len(rows) > size
        page = rows[:size]
        next_cursor = None
        if has_more and page:
            last = page[-1]
            next_cursor = cursor.encode(
                self.secret,
                kind="human-keys",
                filter=None,
                order="asc",
                received_at=str(last["attested_at"]),
                value=str(last["thumbprint"]),
            )
        return {
            "items": [
                {
                    "thumbprint": row["thumbprint"],
                    "jwk": row["jwk"],
                    "kid": row["kid"],
                    "displayName": row["display_name"],
                    "attestedAt": row["attested_at"],
                }
                for row in page
            ],
            "nextCursor": next_cursor,
        }

    def stats(self) -> dict[str, Any]:
        """Counts for the panel's own summary (not part of the profile)."""
        return {
            "enabled": self.enabled,
            "posts": self.store.count(),
            "humanKeys": self.store.human_key_count(),
            "base": self.base,
        }

    # ------------------------------------------------------------------ internals

    @property
    def secret(self) -> bytes:
        """The cursor HMAC key, read once per process and then cached."""
        if self._secret is None:
            self._secret = self.store.cursor_secret()
        return self._secret

    def _page_size(self, limit: int | None) -> int:
        ceiling = int(self.settings.community_max_page_size)
        if limit is None:
            return min(DEFAULT_PAGE_SIZE, ceiling)
        if limit < 1:
            raise CommunityError(400, "BAD_BODY", "'limit' must be at least 1")
        return min(int(limit), ceiling)

    def _spend(self, kind: str, key: str, moment: str) -> None:
        """Charge one post against a window, or refuse with ``429`` (C30)."""
        limit = (
            int(self.settings.community_posts_per_hour_per_key)
            if kind == "key"
            else int(self.settings.community_posts_per_hour_per_ip)
        )
        since = iso(utcnow() - timedelta(hours=1))
        with self._spend_lock:
            if self.store.count_hits(kind, key, since) >= limit:
                dimension = "key" if kind == "key" else "address"
                raise CommunityError(
                    429,
                    "RATE_LIMITED",
                    f"{limit} posts per hour per {dimension} (policy.rateLimit)",
                )
            self.store.record_hit(kind, key, moment)
        # Housekeeping counts *attempts*, not admissions: a hit row is written before
        # the signature is checked, so a feed of rejected posts grows
        # ``community_hits`` too — and that was the one table nothing ever pruned.
        self._after_write()

    def _after_write(self) -> None:
        """Run the cheap housekeeping every so often — on admissions and, via
        ``_spend``, on attempts: a rejected post still writes a hit row.

        Both cleanups are non-cascading by construction: a pruned post still
        leaves its replies, and a pruned hit only forgets an old charge.
        """
        # ``itertools.count()`` steps in C, so two threads cannot both read the old
        # value and write the same new one.
        if (next(self._writes) + 1) % _CLEAN_EVERY:
            return
        try:
            self.store.prune_hits(iso(utcnow() - timedelta(hours=2)))
            retention = int(self.settings.community_retention_seconds or 0)
            if retention > 0:
                self.store.prune_posts(iso(utcnow() - timedelta(seconds=retention)))
        except Exception:  # noqa: BLE001 - housekeeping must never fail a post
            # Best effort, not silent: a prune that keeps failing (a locked database,
            # a read-only file) is how a table grows without bound and nobody notices.
            logging.getLogger(__name__).warning("community housekeeping failed", exc_info=True)
