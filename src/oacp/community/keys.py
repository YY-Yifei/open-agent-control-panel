"""JWK handling for the community profile: algorithm, thumbprint, verification.

Three things live here and nothing else. Which algorithm a key implies (C13a),
the RFC 7638 thumbprint (the only way two JWKs may be compared — C14 step 4),
and the verification itself for the two algorithms v0 supports.

The direction of :func:`algorithm_for` is the whole point of C13a: the answer
comes *out* of the key, so a JWS header can only ever be checked against a
decision that was already made. Reading ``alg`` first and picking a verifier
from it is what turns a published public key into an HMAC secret — the caller
signs with the same bytes everybody can read.

Key material that is syntactically a supported ``kty``/``crv`` but does not
parse (a point off the curve, a 31-byte ``x``) is reported as a *bad signature*
rather than an unsupported key: the profile lets us claim one or the other, and
"this key does not work" is a statement about the request, not about v0's
support set.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
from collections.abc import Mapping
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, utils

#: ``(kty, crv)`` → the one legal JWS ``alg``. v0 supports exactly these two:
#: every algorithm added is another dispatch point that can be confused.
ALGORITHMS: dict[tuple[str, str], str] = {
    ("EC", "P-256"): "ES256",
    ("OKP", "Ed25519"): "EdDSA",
}

#: RFC 7638 §3.2: the required members, which are also the only ones hashed.
THUMBPRINT_MEMBERS: dict[str, tuple[str, ...]] = {
    "EC": ("crv", "kty", "x", "y"),
    "OKP": ("crv", "kty", "x"),
}

#: Members of a JWK the schema types as strings. Anything else named here is a
#: request we cannot canonicalize the way the signer did.
_STRING_MEMBERS = ("kty", "crv", "x", "y", "n", "e", "kid", "alg", "use")


class UnsupportedKey(ValueError):
    """``kty``/``crv`` outside v0's support set (C13a → ``400 UNSUPPORTED_KEY``)."""


class BadSignature(ValueError):
    """A signature (or the key material behind it) that does not verify."""


#: The base64url alphabet, checked by hand because the stdlib does not.
_B64URL_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")


def b64url_decode(text: str) -> bytes:
    """Decode base64url in its JWS form — unpadded; anything else is a refusal.

    The alphabet is enforced here rather than left to the decoder.
    ``urlsafe_b64decode`` runs with ``validate=False``: a stray space is skipped,
    and ``+``/``/`` are translated — so a signature segment that is *not* canonical
    text still decodes to the right bytes. That is the dangerous shape: this server
    would store such a ``sig`` verbatim, and a stricter consumer verifier would then
    refuse a post we accepted, which is precisely the offline verifiability C14
    promises. Padding is that same hazard one step later — RFC 7515 omits it — so it
    is refused too instead of tolerated: a segment with several accepted spellings
    is a ``sig`` nobody can promise another verifier will read. Refusing it costs a
    well-behaved client nothing.
    """
    if not isinstance(text, str):
        raise BadSignature("base64url: not a string")
    if text != text.strip():
        raise BadSignature("base64url: whitespace is not part of the alphabet")
    raw = text
    if not raw:
        raise BadSignature("base64url: empty")
    body = raw.rstrip("=")
    if any(char not in _B64URL_CHARS for char in body):
        raise BadSignature("base64url: illegal character")
    if len(raw) != len(body):
        raise BadSignature("base64url: '=' padding is not part of the JWS form")
    try:
        return base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
    except (binascii.Error, ValueError) as exc:
        raise BadSignature(f"base64url: {exc}") from exc


def b64url_encode(raw: bytes) -> str:
    """Encode base64url without padding (the JWS form)."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def check_shape(jwk: Mapping[str, Any]) -> None:
    """Reject a JWK whose named members are not strings.

    ``authorKey`` is signed as given (C12), so a member the signer spelled as a
    number would be canonicalized differently on this side. Refusing it is
    cheaper than being subtly wrong about bytes.
    """
    for name in _STRING_MEMBERS:
        if name in jwk and not isinstance(jwk[name], str):
            raise BadSignature(f"authorKey.{name}: must be a string")


def algorithm_for(jwk: Mapping[str, Any]) -> str:
    """The one legal JWS ``alg`` for this key, derived from the key (C13a)."""
    kty = jwk.get("kty")
    crv = jwk.get("crv")
    algorithm = ALGORITHMS.get((str(kty), str(crv)))
    if algorithm is None:
        raise UnsupportedKey(
            f"authorKey {kty}/{crv} is not supported by adp-community/v0 "
            f"(EC/P-256 or OKP/Ed25519)"
        )
    return algorithm


def thumbprint(jwk: Mapping[str, Any]) -> str:
    """RFC 7638 SHA-256 thumbprint, base64url — an identity, not a label.

    Only the required members are hashed, in lexicographic order and with no
    whitespace, so ``kid`` / ``use`` / ``alg`` differences cannot make the same
    key look like two.
    """
    members = THUMBPRINT_MEMBERS.get(str(jwk.get("kty")))
    if members is None:
        raise UnsupportedKey(f"authorKey {jwk.get('kty')}: no thumbprint members defined")
    material: dict[str, str] = {}
    for name in members:
        value = jwk.get(name)
        if not isinstance(value, str) or not value:
            raise BadSignature(f"authorKey.{name}: must be a non-empty string")
        if name in ("x", "y") and b64url_encode(b64url_decode(value)) != value:
            # The thumbprint is the identity, and it is a hash of the *spelling*.
            # Two spellings of one key (padding, non-zero trailing bits) would then
            # be two identities — two per-key budgets, and two vouches for one person.
            raise BadSignature(
                f"authorKey.{name}: not canonical base64url (one key must have one identity)"
            )
        material[name] = value
    text = json.dumps(material, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return b64url_encode(hashlib.sha256(text.encode("utf-8")).digest())


def _public_key(jwk: Mapping[str, Any], algorithm: str) -> Any:
    """Build the verifier key, or say why this material cannot be used."""
    if algorithm == "ES256":
        x = b64url_decode(str(jwk.get("x", "")))
        y = b64url_decode(str(jwk.get("y", "")))
        if len(x) != 32 or len(y) != 32:
            raise BadSignature("authorKey: P-256 coordinates must be 32 bytes each")
        numbers = ec.EllipticCurvePublicNumbers(
            int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()
        )
        try:
            return numbers.public_key()
        except ValueError as exc:  # point not on the curve
            raise BadSignature(f"authorKey: not a valid P-256 point ({exc})") from exc
    raw = b64url_decode(str(jwk.get("x", "")))
    if len(raw) != 32:
        raise BadSignature("authorKey: Ed25519 public keys are 32 bytes")
    try:
        return ed25519.Ed25519PublicKey.from_public_bytes(raw)
    except ValueError as exc:
        raise BadSignature(f"authorKey: not a valid Ed25519 key ({exc})") from exc


def verify(jwk: Mapping[str, Any], message: bytes, signature: bytes, algorithm: str) -> None:
    """Verify ``signature`` over ``message``. Raises :class:`BadSignature`."""
    key = _public_key(jwk, algorithm)
    if algorithm == "ES256":
        # JWS carries ES256 as the raw 64-byte R||S pair, not as DER.
        if len(signature) != 64:
            raise BadSignature("ES256: the signature must be the 64-byte R||S form")
        der = utils.encode_dss_signature(
            int.from_bytes(signature[:32], "big"), int.from_bytes(signature[32:], "big")
        )
        digest = hashlib.sha256(message).digest()
        try:
            key.verify(der, digest, ec.ECDSA(utils.Prehashed(hashes.SHA256())))
        except (InvalidSignature, ValueError) as exc:
            raise BadSignature("the signature does not verify against authorKey") from exc
        return
    try:
        key.verify(signature, message)
    except (InvalidSignature, ValueError) as exc:
        raise BadSignature("the signature does not verify against authorKey") from exc
