"""Opaque cursors: signed, direction-bound, and carrying a traversal's snapshot.

Three things a base64 cursor does not give, and ``profile.md`` C23/C24 asks for
all three:

* it cannot be edited into a different position — that is the HMAC;
* it is refused when paired with the other ``order`` — that is the ``order``
  stored inside the payload, because flipping direction changes what "forward"
  means and a silent accept repeats or skips a row exactly at the boundary;
* a traversal is a *snapshot* — that is the ``bound``. ``receivedAt`` has second
  precision, so two posts written in the same second are ordered by ``id``, and
  a post that arrives mid-walk can land after the cursor's position without
  being "new" in any way a keyset comparison could see. Recording the newest
  position at the moment the walk began (an ascending walk's ceiling) is what
  keeps "see the newest" a separate act from "page through what was there".

``desc`` walks downward from the newest row, so nothing can be inserted above
the first page and no bound is needed.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass

from . import keys

VERSION = 1
_MAC_BYTES = 16


class CursorError(ValueError):
    """Not our cursor, edited, or issued for the other direction (→ ``BAD_CURSOR``)."""


@dataclass(slots=True)
class Position:
    """Where a page stopped, and the bound of the traversal it belongs to."""

    received_at: str
    value: str
    bound: tuple[str, str] | None = None


def encode(
    secret: bytes,
    *,
    kind: str,
    filter: str | None,
    order: str,
    received_at: str,
    value: str,
    bound: tuple[str, str] | None = None,
) -> str:
    """Build a cursor pointing just past ``(received_at, value)``.

    ``kind`` names the feed and ``filter`` the view inside it (the ``inReplyTo`` a
    walk was restricted to). Both ride in the signed payload, because a position
    means nothing outside the traversal that produced it: replaying a cursor from
    ``?inReplyTo=A`` on the unfiltered feed would carry A's ceiling into a walk it
    does not describe, and skip rows silently — the same failure the ``order``
    check below exists to prevent.
    """
    payload = {"v": VERSION, "k": kind, "f": filter, "o": order, "r": received_at, "i": value}
    if bound is not None:
        payload["b"] = [bound[0], bound[1]]
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    mac = hmac.new(secret, raw, hashlib.sha256).digest()[:_MAC_BYTES]
    return f"{keys.b64url_encode(raw)}.{keys.b64url_encode(mac)}"


def decode(
    secret: bytes, cursor: str, *, kind: str, filter: str | None, order: str
) -> Position:
    """Return the position a page stopped at; raise ``CursorError`` on any doubt."""
    if not isinstance(cursor, str):
        raise CursorError("cursor: must be a string")
    parts = cursor.strip().split(".")
    if len(parts) != 2:
        raise CursorError("cursor: not a page cursor of this deployment")
    try:
        raw = keys.b64url_decode(parts[0])
        mac = keys.b64url_decode(parts[1])
    except keys.BadSignature as exc:
        raise CursorError(f"cursor: {exc}") from exc
    expected = hmac.new(secret, raw, hashlib.sha256).digest()[:_MAC_BYTES]
    if not hmac.compare_digest(mac, expected):
        raise CursorError("cursor: the signature does not verify")
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise CursorError("cursor: the payload is not JSON") from exc
    if not isinstance(data, dict) or data.get("v") != VERSION:
        raise CursorError("cursor: unknown version")
    if data.get("k") != kind:
        raise CursorError(f"cursor: issued for {data.get('k')!r}, not {kind!r}")
    if data.get("f") != filter:
        raise CursorError("cursor: issued for another filter of this feed")
    if data.get("o") != order:
        raise CursorError(f"cursor: issued for order={data.get('o')!r}, not order={order!r}")
    received_at = data.get("r")
    value = data.get("i")
    if not isinstance(received_at, str) or not isinstance(value, str):
        raise CursorError("cursor: malformed position")
    bound = data.get("b")
    if bound is not None:
        if (
            not isinstance(bound, list)
            or len(bound) != 2
            or not all(isinstance(part, str) for part in bound)
        ):
            raise CursorError("cursor: malformed bound")
        bound = (bound[0], bound[1])
    return Position(received_at=received_at, value=value, bound=bound)
