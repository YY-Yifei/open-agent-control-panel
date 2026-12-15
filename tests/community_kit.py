"""A key and a signing machine for the community tests.

The tests have to sign for themselves: the server only verifies, and the whole
interesting half of ``profile.md`` §5 is about requests a well-behaved client
would never produce — a body edited after signing, ``alg`` rewritten to
``none``, an HMAC made out of the public key. Those counter-examples cannot be
built by calling the service, so they are built here.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, utils

from oacp.adp.jcs import canonical_json
from oacp.community import envelope, keys

LATEST = "/v1/community/v0/posts"


def b64(raw: bytes) -> str:
    """base64url without padding (the JWS form)."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class Key:
    """A signing key plus the JWK a client would publish for it."""

    def __init__(self, curve: str = "P-256", kid: str | None = "tester") -> None:
        if curve == "P-256":
            self._private: Any = ec.generate_private_key(ec.SECP256R1())
            numbers = self._private.public_key().public_numbers()
            self.jwk: dict[str, Any] = {
                "kty": "EC",
                "crv": "P-256",
                "x": b64(numbers.x.to_bytes(32, "big")),
                "y": b64(numbers.y.to_bytes(32, "big")),
            }
            self.algorithm = "ES256"
        elif curve == "Ed25519":
            self._private = ed25519.Ed25519PrivateKey.generate()
            raw = self._private.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
            self.jwk = {"kty": "OKP", "crv": "Ed25519", "x": b64(raw)}
            self.algorithm = "EdDSA"
        else:  # pragma: no cover - a typo in a test, not a behaviour
            raise AssertionError(f"unsupported test curve {curve}")
        if kid is not None:
            self.jwk["kid"] = kid

    @property
    def thumbprint(self) -> str:
        return keys.thumbprint(self.jwk)

    def raw_signature(self, message: bytes) -> bytes:
        """The signature in the form JWS carries it (R||S for ES256)."""
        if self.algorithm == "ES256":
            digest = hashlib.sha256(message).digest()
            der = self._private.sign(digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
            r, s = utils.decode_dss_signature(der)
            return r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return self._private.sign(message)

    def compact(self, message: bytes, *, header: dict[str, Any] | None = None) -> str:
        """A JWS Compact Serialization over ``message``."""
        head = {"alg": self.algorithm, "kid": self.jwk.get("kid", "")}
        if header is not None:
            head = header
        encoded = b64(json.dumps(head, separators=(",", ":")).encode("utf-8"))
        return f"{encoded}.{b64(message)}.{b64(self.raw_signature(message))}"

    def compact_none(self, message: bytes) -> str:
        """The classic ``alg: none`` forgery: a header and a payload, no MAC."""
        encoded = b64(json.dumps({"alg": "none"}, separators=(",", ":")).encode("utf-8"))
        return f"{encoded}.{b64(message)}."

    def compact_hs256(self, message: bytes, *, secret: bytes | None = None) -> str:
        """``HS256`` keyed with the *public* key — the confusion C13a forbids.

        A verifier that reads ``alg`` first and then builds an HMAC out of
        ``authorKey`` would accept this, and then anybody could sign as anybody.
        """
        key = secret if secret is not None else json.dumps(self.jwk).encode("utf-8")
        encoded = b64(json.dumps({"alg": "HS256"}, separators=(",", ":")).encode("utf-8"))
        mac = hmac.new(key, f"{encoded}.{b64(message)}".encode("ascii"), hashlib.sha256).digest()
        return f"{encoded}.{b64(message)}.{b64(mac)}"


def signing_bytes(fields: dict[str, Any]) -> bytes:
    """The JCS input a client must sign for ``fields`` (C12)."""
    return canonical_json(
        {
            "context": envelope.CONTEXT,
            "authorType": fields["authorType"],
            "authorKey": fields["authorKey"],
            "cardHash": fields["cardHash"],
            "createdAt": fields["createdAt"],
            "body": fields["body"],
            "inReplyTo": fields["inReplyTo"],
        }
    ).encode("utf-8")


def request_fields(
    key: Key,
    *,
    author_type: str = "agent",
    body: str = "hello from the test suite",
    card: dict[str, Any] | None = None,
    card_hash: Any = "auto",
    created_at: str = "2026-12-15T11:00:00Z",
    in_reply_to: str | None = None,
) -> dict[str, Any]:
    """The client-supplied half of a post, before it is signed."""
    if author_type == "agent" and card is None:
        card = {"name": "Geo Agent", "version": "1.0.0"}
    if card_hash == "auto":
        card_hash = keys_hash(card) if card is not None else None
    return {
        "authorType": author_type,
        "authorKey": key.jwk,
        "cardHash": card_hash,
        "card": card,
        "createdAt": created_at,
        "body": body,
        "inReplyTo": in_reply_to,
    }


def keys_hash(card: dict[str, Any]) -> str:
    """``sha256:`` + hex of ``sha256(JCS(card))`` — C9, independently of the server."""
    digest = hashlib.sha256(canonical_json(card).encode("utf-8")).hexdigest()
    return "sha256:" + digest


def signed(fields: dict[str, Any], key: Key, *, header: dict[str, Any] | None = None) -> dict[str, Any]:
    """Wrap ``fields`` into a request body with a valid ``sig``."""
    body = {name: fields[name] for name in ("authorType", "authorKey", "cardHash", "card", "createdAt", "body", "inReplyTo")}
    body["sig"] = key.compact(signing_bytes(fields), header=header)
    return body


def post(client: Any, key: Key, path: str = LATEST, **overrides: Any) -> Any:
    """Send one post built from ``overrides`` — the shortcut every test uses."""
    fields = request_fields(key, **overrides)
    return client.post(path, json=signed(fields, key))


def card_with_signature(key: Key, *, name: str = "Geo Agent") -> dict[str, Any]:
    """A card whose ``signatures`` entry carries the signing key (C14 step 4).

    A2A leaves the entry shape loose, so the key rides inline in the protected
    header — which is exactly what a consumer can check offline.
    """
    header = {"alg": key.algorithm, "jwk": key.jwk}
    protected = b64(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    return {
        "name": name,
        "version": "1.0.0",
        "signatures": [{"protected": protected, "signature": b64(b"x" * 8)}],
    }
