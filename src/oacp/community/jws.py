"""JWS Compact parsing and the byte-level payload assertion (C13).

The one rule that has to be enforced here rather than trusted: the payload
segment MUST decode to *exactly* the bytes this server recomputes from the
fields it received. A verifier that checks the signature over whatever the
payload says has verified "some bytes" — and the attacker gets to choose which
fields those bytes spell.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from . import keys


def split_compact(sig: str) -> tuple[dict[str, Any], bytes, bytes]:
    """Split ``header.payload.signature`` into a header, the signed bytes, the MAC."""
    if not isinstance(sig, str):
        raise keys.BadSignature("sig: must be a string")
    if sig != sig.strip():
        # Whitespace is not part of a JWS Compact Serialization, and this value is
        # stored verbatim: stripping it here would accept a ``sig`` that a stricter
        # consumer verifier then refuses — which is the C14 promise broken by us.
        raise keys.BadSignature("sig: surrounding whitespace is not canonical JWS text")
    parts = sig.split(".")
    if len(parts) != 3:
        raise keys.BadSignature("sig: not a JWS Compact Serialization (3 segments)")
    header_raw = keys.b64url_decode(parts[0])
    try:
        header = json.loads(header_raw)
    except (ValueError, RecursionError) as exc:
        # Attacker-controlled and parsed nowhere else: deep nesting must be a refusal,
        # not a stack overflow escaping as a 500.
        raise keys.BadSignature(f"sig: the JWS header is not JSON ({exc})") from exc
    if not isinstance(header, dict):
        raise keys.BadSignature("sig: the JWS header must be a JSON object")
    payload = keys.b64url_decode(parts[1])
    if not parts[2].strip():
        # Said before the decoder gets a turn: an empty third segment *is* the
        # classic ``alg: none`` forgery, and «base64url: empty» would answer a
        # question nobody asked.
        raise keys.BadSignature("sig: empty signature segment (alg 'none' has no place here)")
    signature = keys.b64url_decode(parts[2])
    # Canonical spelling of every segment. ``b64url_decode`` already refuses illegal
    # characters and padding, but not spare trailing bits: for a 64-byte signature the
    # last character has four unused ones, and setting them yields different text for
    # the same bytes. That text would be stored verbatim and refused by a stricter
    # consumer verifier — the same C14 hazard as padding, one layer down.
    for segment, raw_segment in ((parts[0], header_raw), (parts[1], payload), (parts[2], signature)):
        if keys.b64url_encode(raw_segment) != segment:
            raise keys.BadSignature("sig: a JWS segment is not canonical base64url")
    return header, payload, signature


def verify_compact(sig: str, payload: bytes, jwk: Mapping[str, Any]) -> str:
    """Verify ``sig`` over ``payload``. Returns the algorithm that was used.

    Order matters and is the point of C13a: the algorithm is derived from the
    key *first*, so header checks are comparisons against an answer this side
    already decided. ``crit`` is refused outright — RFC 7515 §4.1.11 says an
    implementation that does not understand a critical extension must reject,
    and v0 understands none.
    """
    algorithm = keys.algorithm_for(jwk)
    header, signed, signature = split_compact(sig)
    if header.get("alg") != algorithm:
        raise keys.BadSignature(
            f"sig: alg must be {algorithm} for this authorKey, got {header.get('alg')!r}"
        )
    if "crit" in header:
        raise keys.BadSignature("sig: unknown critical header parameter, refusing the post")
    if signed != payload:
        raise keys.BadSignature(
            "sig: the JWS payload is not the canonical signing input for these fields"
        )
    keys.verify(jwk, payload, signature, algorithm)
    return algorithm
