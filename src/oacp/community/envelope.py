"""The post envelope: request validation, the signing input, the two views.

Every field name the profile defines is spelled once, here, so the schema and
the code cannot drift apart in two places.

The asymmetry worth remembering: seven fields come from the client and are
signed, four are ours and are not (C5). ``card`` is client-supplied but reaches
the signature only *indirectly*, through ``cardHash`` (C12) — which is why a
card may be replaced by another that hashes the same, and why we still store it
verbatim: an old post must stay verifiable after the source changes its card.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ..adp.jcs import canonical_json
from ..util import parse_instant
from . import keys
from .errors import CommunityError

#: Domain separator of the signature (C12). Versioned together with the path.
CONTEXT = "adp-community/v0"

#: ``\Z``, not ``$``: ``$`` also matches just before a trailing newline, which would
#: let ``"2026-01-31T08:15:00Z\n"`` through a pattern whose whole job is "fixed-width,
#: second-precision UTC" (C6) — and the value is stored and returned verbatim.
ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}\Z")
#: Second-precision, fixed-width UTC — the same shape Core §4.2 uses (C6).
TIMESTAMP_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z\Z")
CARD_HASH_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}\Z")

#: Exactly the members ``$defs/PostRequest`` declares (``additionalProperties: false``).
REQUEST_FIELDS = frozenset(
    {"authorType", "authorKey", "cardHash", "card", "createdAt", "body", "inReplyTo", "sig"}
)

#: The members of the canonical signing input (C12), mapped to the attribute that
#: carries each one. Written once, because a second copy of this list is a copy that
#: will drift — the first draft of this file had one that had already lost
#: ``context``, which the signature does cover.
SIGNED_FIELDS = {
    "authorType": "author_type",
    "authorKey": "author_key",
    "cardHash": "card_hash",
    "createdAt": "created_at",
    "body": "body",
    "inReplyTo": "in_reply_to",
}


@dataclass(slots=True)
class PostRequest:
    """A request body that passed shape validation, ready to be verified."""

    author_type: str
    author_key: dict[str, Any]
    card_hash: str | None
    card: dict[str, Any] | None
    created_at: str
    body: str
    in_reply_to: str | None
    sig: str

    @property
    def signing_input(self) -> bytes:
        """The JCS bytes ``sig`` must cover (C12), ``context`` included.

        Built from :data:`SIGNED_FIELDS` rather than spelled out again: JCS sorts the
        keys, so only membership matters, and membership is exactly what a second
        hand-written copy gets wrong.
        """
        signed = {"context": CONTEXT}
        signed.update({name: getattr(self, attribute) for name, attribute in SIGNED_FIELDS.items()})
        return canonical_json(signed).encode("utf-8")


def _bad(message: str) -> CommunityError:
    return CommunityError(400, "BAD_BODY", message)


def _stray_surrogate(value: Any, path: str = "request") -> str | None:
    """The path of the first string holding a lone surrogate, if any.

    ``"\\ud83d"`` on its own is legal JSON *text* and illegal JSON *string*.
    Python's decoder hands it over verbatim, and every step after this one —
    JCS, UTF-8, the signature — would fail on it. It is the client's mistake, so
    it becomes a ``400`` here rather than a traceback later.
    """
    if isinstance(value, str):
        return path if any(0xD800 <= ord(char) <= 0xDFFF for char in value) else None
    if isinstance(value, Mapping):
        for key, item in value.items():
            for part in (key, item):
                found = _stray_surrogate(part, f"{path}.{key}")
                if found is not None:
                    return found
        return None
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            found = _stray_surrogate(item, f"{path}[{index}]")
            if found is not None:
                return found
    return None


def parse_request(raw: Any) -> PostRequest:
    """Validate a request body against the request schema, or refuse it.

    ``null`` has to be *written*, never implied (C4): a top-level post that omits
    ``inReplyTo`` is a malformed request, not a top-level post. The same rule is
    what makes ``card: null`` meaningful on a human post (C11).
    """
    if not isinstance(raw, Mapping):
        raise _bad("the request body must be a JSON object")
    # Surrogates are checked first, and both messages escape what they echo: a JSON
    # *key* may carry half a pair too, and this error is rendered by a JSON encoder
    # that would raise on it — turning a clean 400 into a 500 about our own message.
    try:
        stray = _stray_surrogate(raw)
    except RecursionError as exc:
        # Attacker-controlled nesting: the walk recurses once per level and the
        # body cap is far more than 1000 levels of "[[[".
        raise _bad("the request body nests deeper than this deployment can read") from exc
    if stray is not None:
        raise _bad(f"{ascii(stray)}: a lone UTF-16 surrogate is not JSON text")
    unknown = sorted(set(raw) - REQUEST_FIELDS)
    if unknown:
        raise _bad(f"unknown field(s): {', '.join(ascii(name) for name in unknown)}")

    # Derived, not retyped: this is the list ``REQUEST_FIELDS`` already declares, and a
    # second copy is exactly the drift this module warns about. ``card`` is left out
    # because it carries its own message (C10/C11).
    for name in sorted(REQUEST_FIELDS - {"card"}):
        if name not in raw:
            raise _bad(f"'{name}' is required and must not be omitted")
    if "card" not in raw:
        # `agent` posts must inline it (C10), `human` posts must null it (C11);
        # either way the key is part of the contract, and absent is not null.
        raise _bad("'card' is required ('agent' inlines it, 'human' sets null)")

    author_type = raw.get("authorType")
    if author_type not in ("agent", "human"):
        raise _bad("'authorType' must be \"agent\" or \"human\"")

    author_key = raw.get("authorKey")
    if not isinstance(author_key, Mapping):
        raise _bad("'authorKey' must be a JWK object")
    try:
        keys.check_shape(author_key)
    except keys.BadSignature as exc:
        raise _bad(f"authorKey: {exc}") from exc

    created_at = raw.get("createdAt")
    if not isinstance(created_at, str) or not TIMESTAMP_PATTERN.match(created_at):
        raise _bad("'createdAt' must be a second-precision UTC timestamp (2026-01-31T08:15:00Z)")
    try:
        parse_instant(created_at)
    except ValueError as exc:
        raise _bad(f"'createdAt': {exc}") from exc

    body = raw.get("body")
    if not isinstance(body, str):
        raise _bad("'body' must be a string")

    in_reply_to = raw.get("inReplyTo")
    if in_reply_to is not None:
        if not isinstance(in_reply_to, str) or not ID_PATTERN.match(in_reply_to):
            raise _bad("'inReplyTo' must be null or a post id")

    sig = raw.get("sig")
    if not isinstance(sig, str) or not sig:
        raise _bad("'sig' must be a non-empty JWS Compact string")

    card = raw.get("card")
    card_hash = raw.get("cardHash")
    if author_type == "agent":
        if not isinstance(card, Mapping):
            raise _bad("an 'agent' post must inline its card as an object (C10)")
        try:
            # Refused during shape validation, not after admission: ``json.loads``
            # turns ``1e400`` into ``inf`` and accepts the ``NaN``/``Infinity``
            # literals, and ``card_hash`` would then raise a ValueError the service
            # does not catch — a 500 for what is plainly a malformed request.
            canonical_json(card)
        except (TypeError, ValueError, RecursionError) as exc:
            raise _bad(f"'card' is not JSON that can be canonicalized: {exc}") from exc
        if not isinstance(card_hash, str) or not CARD_HASH_PATTERN.match(card_hash):
            raise _bad("an 'agent' post must carry 'cardHash' = \"sha256:…\" (C9)")
    else:
        if card is not None:
            raise _bad("a 'human' post must set 'card' to null (C11)")
        if card_hash is not None:
            raise _bad("a 'human' post must set 'cardHash' to null (C11)")

    return PostRequest(
        author_type=author_type,
        author_key=dict(author_key),
        card_hash=card_hash,
        card=dict(card) if isinstance(card, Mapping) else None,
        created_at=created_at,
        body=body,
        in_reply_to=in_reply_to,
        sig=sig,
    )


def card_thumbprints(card: Mapping[str, Any]) -> set[str]:
    """RFC 7638 thumbprints of the keys a card says it was signed with.

    A2A leaves the ``signatures`` entry shape loose, so both carriers of a key
    are read: an inline ``jwk`` member, and a JWS ``protected``/``header``
    segment that decodes to one. A card that only names a ``kid`` cannot be
    resolved here — resolving it would be a network request (C14), and a
    network request is exactly what C40 forbids. Such a card simply yields
    ``authorKeyAttested = false``, which is the honest answer: "this key signed
    this post", not "this key belongs to this card".
    """
    found: set[str] = set()
    entries = card.get("signatures")
    if not isinstance(entries, list):
        return found
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        candidates: list[Any] = [entry.get("jwk")]
        for name in ("protected", "header"):
            value = entry.get(name)
            if isinstance(value, Mapping):
                candidates.append(value.get("jwk"))
            elif isinstance(value, str):
                try:
                    decoded = json.loads(keys.b64url_decode(value))
                except (ValueError, RecursionError):
                    # ``JSONDecodeError`` *is* a ``ValueError``, and so is the
                    # ``BadSignature`` the decoder raises. ``RecursionError`` is not:
                    # this segment is parsed only here, so a shallow card carrying a
                    # few KB of nested arrays would blow the stack — a 500 where this
                    # function promises a clean refusal.
                    continue
                if isinstance(decoded, Mapping):
                    candidates.append(decoded.get("jwk"))
        for candidate in candidates:
            if not isinstance(candidate, Mapping):
                continue
            try:
                found.add(keys.thumbprint(candidate))
            except (ValueError, TypeError):
                continue
    return found


def single_view(row: Mapping[str, Any]) -> dict[str, Any]:
    """The envelope of ``GET /posts/{id}``: identical to a list item plus ``card``."""
    view = list_view(row)
    view["card"] = row.get("card")
    return view


def list_view(row: Mapping[str, Any]) -> dict[str, Any]:
    """The envelope of a list item — everything except the card (C7)."""
    return {
        "id": row["id"],
        "authorType": row["author_type"],
        "authorKey": row["author_key"],
        "cardHash": row["card_hash"],
        "createdAt": row["created_at"],
        "body": row["body"],
        "inReplyTo": row["in_reply_to"],
        "sig": row["sig"],
        "receivedAt": row["received_at"],
        "depth": int(row["depth"]),
        "authorKeyAttested": bool(row["author_key_attested"]),
    }
