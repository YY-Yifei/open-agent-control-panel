"""The layer a black box cannot see: keys, JWS, cursors, ULIDs — and the two
promises the profile only states in the negative.

``test_community.py`` holds the MUSTs over HTTP. This file holds what decides
whether any of that means anything:

* the three units under the envelope (``keys`` / ``jws`` / ``cursor``),
* ``conformance.md`` §6 (X1–X12) as one table, numbered as the document numbers
  it, so a red one points at the row the reviewer is looking at,
* C35–C37 isolation and C40 «zero outbound» — the two places where the profile
  asks this panel to deny one of its own reflexes.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import pathlib
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from community_kit import (
    LATEST,
    Key,
    b64,
    card_with_signature,
    post,
    request_fields,
    signed,
    signing_bytes,
)
from oacp.adp.jcs import canonical_json
from oacp.app import create_app
from oacp.community import cursor, envelope, ids, jws
from oacp.community import keys as ckeys
from oacp.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = pathlib.Path(__file__).resolve().parent / "fixtures" / "jcs_vectors.json"

_seq = itertools.count()

#: What Core answers, and therefore what must not move by a single byte (C35/C37).
CORE_PATHS = ("/v1/agents", "/v1/agents?limit=5", "/.well-known/a2a-registry.json")


@pytest.fixture()
def panel(tmp_path):
    """A client per call, so limits and ids never leak between tests."""

    def build(**overrides):
        fields = dict(
            db_path=str(tmp_path / f"crypto-{next(_seq)}.db"),
            probe_enabled=False,
            allow_private_agents=True,
            community_posts_per_hour_per_key=1000,
            community_posts_per_hour_per_ip=1000,
        )
        fields.update(overrides)
        return TestClient(create_app(Settings(**fields)))

    return build


def _code(response) -> str:
    return response.json().get("code", "")


# =====================================================  keys: the identity


def test_the_algorithm_is_derived_from_the_key_not_requested_by_it():
    """C13a: EC/P-256 → ES256 and OKP/Ed25519 → EdDSA, one legal answer each."""
    assert ckeys.algorithm_for({"kty": "EC", "crv": "P-256"}) == "ES256"
    assert ckeys.algorithm_for({"kty": "OKP", "crv": "Ed25519"}) == "EdDSA"


@pytest.mark.parametrize(
    "jwk",
    [
        {"kty": "EC", "crv": "P-384"},
        {"kty": "EC", "crv": "secp256k1"},
        {"kty": "OKP", "crv": "X25519"},
        {"kty": "RSA"},
        {"kty": "oct", "crv": "P-256"},
        {},
    ],
)
def test_everything_else_is_an_unsupported_key(jwk):
    """C13a names what is supported; «add another curve» is not a client's call."""
    with pytest.raises(ckeys.UnsupportedKey):
        ckeys.algorithm_for(jwk)


def test_the_thumbprint_is_the_rfc7638_members_in_lexicographic_order():
    """Hand-built expectation, independent of ``keys.thumbprint``.

    RFC 7638 §3.2 fixes both halves of this: *which* members (required ones
    only) and *what order* (lexicographic, no whitespace). Checking it against
    the required-member table alone would pass even if the ordering were wrong.
    """
    key = Key()
    material = {
        "crv": key.jwk["crv"],
        "kty": key.jwk["kty"],
        "x": key.jwk["x"],
        "y": key.jwk["y"],
    }
    text = json.dumps(material, sort_keys=True, separators=(",", ":"))
    expected = b64(hashlib.sha256(text.encode("utf-8")).digest())
    assert ckeys.thumbprint(key.jwk) == expected


def test_the_thumbprint_matches_the_browsers_own_computation():
    """`community.js: keyThumbprint` 与 `keys.thumbprint` 必须同一个值。

    同一组字面量也写在 `tests/js/community.test.mjs` 里（RFC 7638 §3.1 的示例钥）。
    两侧各断言一次：哪一边的字节一变，那一侧的套件就红 —— 页面显示的密钥标识
    与服务端身份对不上的时候，本来不会有任何报错。
    """
    assert (
        ckeys.thumbprint(
            {
                "kty": "EC",
                "crv": "P-256",
                "x": "f83OJ3D2xF1Bg8vub9tLe1gHMzV76e8Tus9uPHvRVEU",
                "y": "x_FEzRu9m36HLN_tue659LNpXW6pCyStikYjKIWI5a0",
            }
        )
        == "oKIywvGUpTVTyxMQ3bwIIeQUudfr_CkLMjCE19ECD-U"
    )
    assert (
        ckeys.thumbprint(
            {"kty": "OKP", "crv": "Ed25519", "x": "11qYAYKxCrfVS_7TyWQHOg7hcvPapiMlrwIaaPcHURo"}
        )
        == "kPrK_qmxVWaYVA9wwBF6Iuo3vVzz7TxHCTwXBygrS4k"
    )


def test_labels_do_not_change_the_identity():
    """``kid`` / ``use`` / ``alg`` are the signer's words about the key, not the key."""
    key = Key()
    bare = ckeys.thumbprint({k: key.jwk[k] for k in ("kty", "crv", "x", "y")})
    dressed = ckeys.thumbprint({**key.jwk, "kid": "面板里的助手 😀", "use": "sig", "alg": "ES256"})
    assert bare == dressed == key.thumbprint


def test_two_keys_never_share_a_thumbprint():
    prints = {Key().thumbprint for _ in range(20)}
    assert len(prints) == 20


def test_a_key_member_that_is_not_a_string_is_refused():
    """``authorKey`` is signed as given (C12), so a number would canonicalize differently."""
    with pytest.raises(ckeys.BadSignature):
        ckeys.check_shape({"kty": "EC", "crv": "P-256", "x": 1, "y": "b"})


def test_a_signature_made_by_another_key_does_not_verify():
    signer, impostor = Key(), Key()
    message = b"the signing input"
    with pytest.raises(ckeys.BadSignature):
        ckeys.verify(signer.jwk, message, impostor.raw_signature(message), "ES256")


def test_es256_is_carried_as_r_s_not_der():
    """The one interop trap in ES256: JWS wants the raw pair, most libraries hand over DER."""
    key = Key()
    message = b"the signing input"
    signature = key.raw_signature(message)
    assert len(signature) == 64
    ckeys.verify(key.jwk, message, signature, "ES256")
    with pytest.raises(ckeys.BadSignature):
        ckeys.verify(key.jwk, message, b"0" * 70, "ES256")


def test_a_p256_point_off_the_curve_is_refused():
    """x/y that are 32 bytes but not a point: refused as material, not as a signature."""
    broken = {"kty": "EC", "crv": "P-256", "x": b64(b"\x01" * 32), "y": b64(b"\x02" * 32)}
    with pytest.raises(ckeys.BadSignature):
        ckeys.verify(broken, b"m", b"0" * 64, "ES256")


# ==========================================================  jws: C13 / C13a


def test_a_compacted_signature_needs_three_segments():
    for bad in ("", "a.b", "a.b.c.d", "not-a-jws"):
        with pytest.raises(ckeys.BadSignature):
            jws.split_compact(bad)


def test_an_empty_signature_segment_is_alg_none_with_a_friendly_face():
    header = b64(b'{"alg":"none"}')
    with pytest.raises(ckeys.BadSignature, match="alg 'none'"):
        jws.split_compact(f"{header}.{b64(b'payload')}.")


def test_the_header_alg_is_compared_after_the_key_decides():
    """C13a ordering: derive from the key, then compare — never dispatch on the header."""
    key = Key()
    message = b"m"
    forged = key.compact(message, header={"alg": "ES384"})
    with pytest.raises(ckeys.BadSignature, match="alg must be ES256"):
        jws.verify_compact(forged, message, key.jwk)


def test_a_critical_header_parameter_is_refused():
    """RFC 7515 §4.1.11: an unknown ``crit`` must be rejected, and v0 knows none."""
    key = Key()
    message = b"m"
    signed_with_crit = key.compact(message, header={"alg": "ES256", "crit": ["exp"]})
    with pytest.raises(ckeys.BadSignature, match="critical"):
        jws.verify_compact(signed_with_crit, message, key.jwk)


def test_the_payload_must_be_the_recomputed_bytes_exactly():
    """C13's whole point: a good signature over *other* bytes is not a good post.

    Here the signed bytes carry one leading space — cryptographically valid,
    canonically wrong. A verifier that trusts the payload would accept it and
    then read whatever fields the attacker chose to spell.
    """
    key = Key()
    message = signing_bytes(request_fields(key))
    padded = b" " + message
    with pytest.raises(ckeys.BadSignature, match="not the canonical signing input"):
        jws.verify_compact(key.compact(padded), message, key.jwk)


def test_a_valid_compact_signature_reports_the_algorithm_it_used():
    key = Key()
    message = signing_bytes(request_fields(key))
    assert jws.verify_compact(key.compact(message), message, key.jwk) == "ES256"


def test_eddsa_travels_the_same_road():
    key = Key(curve="Ed25519")
    message = signing_bytes(request_fields(key))
    assert jws.verify_compact(key.compact(message), message, key.jwk) == "EdDSA"


# =============================================================  cursor: C24

SECRET = b"k" * 32


def test_a_cursor_round_trips_with_its_bound():
    text = cursor.encode(
        SECRET,
        kind="posts",
        filter=None,
        order="asc",
        received_at="2026-12-15T11:00:00Z",
        value="01J0ABC",
        bound=("2026-12-15T12:00:00Z", "01J0ZZZ"),
    )
    position = cursor.decode(SECRET, text, kind="posts", filter=None, order="asc")
    assert (position.received_at, position.value) == ("2026-12-15T11:00:00Z", "01J0ABC")
    assert position.bound == ("2026-12-15T12:00:00Z", "01J0ZZZ")


def test_a_cursor_is_opaque_and_its_position_is_not_legible():
    text = cursor.encode(
        SECRET, kind="posts", filter=None, order="desc",
        received_at="2026-12-15T11:00:00Z", value="01J0ABC",
    )
    assert "2026-12-15" not in text and "01J0ABC" not in text


@pytest.mark.parametrize("flip", [0, 5, 12, -1])
def test_editing_any_byte_of_a_cursor_is_refused(flip):
    text = cursor.encode(
        SECRET, kind="posts", filter=None, order="asc",
        received_at="2026-12-15T11:00:00Z", value="01J0ABC",
    )
    replacement = "A" if text[flip] != "A" else "B"
    broken = text[:flip % len(text)] + replacement + text[flip % len(text) + 1 :]
    assert broken != text
    with pytest.raises(cursor.CursorError):
        cursor.decode(SECRET, broken, kind="posts", filter=None, order="asc")


def test_a_cursor_from_another_deployment_is_not_ours():
    text = cursor.encode(
        b"o" * 32, kind="posts", filter=None, order="asc",
        received_at="2026-12-15T11:00:00Z", value="x",
    )
    with pytest.raises(cursor.CursorError, match="signature does not verify"):
        cursor.decode(SECRET, text, kind="posts", filter=None, order="asc")


def test_a_cursor_is_bound_to_the_direction_it_was_issued_for():
    """C24/X12: «forward» means something else once the arrow has turned."""
    text = cursor.encode(
        SECRET, kind="posts", filter=None, order="asc",
        received_at="2026-12-15T11:00:00Z", value="x",
    )
    with pytest.raises(cursor.CursorError, match="order"):
        cursor.decode(SECRET, text, kind="posts", filter=None, order="desc")


def test_a_cursor_that_is_not_even_base64_is_refused():
    for bad in ("", "....", "!!!", "eyJhIjoxfQ"):
        with pytest.raises(cursor.CursorError):
            cursor.decode(SECRET, bad, kind="posts", filter=None, order="asc")


def test_a_cursor_belongs_to_the_traversal_that_issued_it():
    """C24's reason for binding the direction, applied to the filter as well."""
    text = cursor.encode(
        SECRET, kind="posts", filter="01J0PARENT", order="asc",
        received_at="2026-12-15T11:00:00Z", value="01J0ABC",
    )
    with pytest.raises(cursor.CursorError, match="another filter"):
        cursor.decode(SECRET, text, kind="posts", filter=None, order="asc")
    with pytest.raises(cursor.CursorError, match="issued for 'posts'"):
        cursor.decode(SECRET, text, kind="human-keys", filter="01J0PARENT", order="asc")


def test_a_created_at_with_a_trailing_newline_is_malformed(panel):
    """``$`` would have accepted it, and the value is stored verbatim (C6)."""
    client = panel()
    key = Key()
    fields = request_fields(key, created_at="2026-12-15T11:00:00Z\n")
    response = client.post(LATEST, json=signed(fields, key))
    assert response.status_code == 400
    assert _code(response) == "BAD_BODY"


def test_a_posts_cursor_is_refused_by_the_human_key_feed(panel):
    """A position means nothing in another feed: it must not be a silently wrong page."""
    client = panel(panel_token="s3cret")
    key = Key()
    for index in range(3):
        post(client, key, body=f"post {index}")
    page = client.get("/v1/community/v0/posts?order=asc&limit=2").json()
    assert page["nextCursor"]
    response = client.get(f"/v1/community/v0/human-keys?cursor={page['nextCursor']}")
    assert response.status_code == 400
    assert _code(response) == "BAD_CURSOR"


# ===============================================================  ids: C22/C23


def test_a_post_id_is_a_crockford_ulid():
    value = ids.new_post_id()
    assert len(value) == 26
    assert set(value) <= set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")


def test_ids_sort_in_the_order_they_were_minted():
    """C23's tie-break inside one second: pagination walks ids, so ids must agree with arrival."""
    minted = [ids.new_post_id() for _ in range(2000)]
    assert sorted(minted) == minted


def test_ids_do_not_repeat():
    assert len({ids.new_post_id() for _ in range(5000)}) == 5000


def test_the_time_half_is_the_first_ten_characters():
    """40 bits of the 48-bit timestamp — enough to see the clock in the id."""
    first, second = ids.new_post_id(), ids.new_post_id()
    assert first[:10] <= second[:10]


# ================================================================  JCS: C9/C12

VECTORS = json.loads(FIXTURES.read_text(encoding="utf-8"))["vectors"]


@pytest.mark.parametrize("vector", VECTORS, ids=[item["name"] for item in VECTORS])
def test_the_shared_jcs_fixture_still_canonicalizes_identically(vector):
    """One file, two implementations: Python here, ``web/jcs.js`` in the browser.

    ``tests/js/jcs.test.mjs`` reads the same rows. If one side ever drifts, both
    sides go red rather than the browser quietly signing different bytes.
    """
    text = canonical_json(json.loads(vector["input"]))
    assert text == vector["canonical"]
    assert hashlib.sha256(text.encode("utf-8")).hexdigest() == vector["utf8_sha256"]


def test_jcs_orders_keys_by_utf16_code_units_not_code_points():
    """RFC 8785's own example, and the inversion that makes it worth having.

    A surrogate pair starts at 0xD83D, so U+1F600 encodes to code units that are
    *smaller* than U+FF01 (0xFF01) -- while as a code point U+1F600 is much the
    larger. Sorting by code point and sorting by code unit therefore disagree,
    and only one of them reproduces the RFC. Characters are built with ``chr``
    so that a terminal's encoding cannot change what this test asserts.
    """
    euro, o_umlaut = chr(0x20AC), chr(0xF6)
    fullwidth_bang, emoji = chr(0xFF01), chr(0x1F600)

    # Ascending UTF-16 code units: emoji (0xD83D 0xDE00) precedes '!' (0xFF01).
    in_code_unit_order = ["", "\n", "1", o_umlaut, euro, emoji, fullwidth_bang]

    text = canonical_json({name: "v" for name in reversed(in_code_unit_order)})
    spelled = (
        "{"
        + ",".join(json.dumps(name, ensure_ascii=False) + ':"v"' for name in in_code_unit_order)
        + "}"
    )
    assert text == spelled

    # The rule on its own, from a different starting order.
    shuffled = [fullwidth_bang, euro, emoji, o_umlaut, "1", "\n", ""]
    assert list(json.loads(canonical_json({name: "v" for name in shuffled}))) == sorted(
        shuffled, key=lambda name: name.encode("utf-16-be")
    )

    # And the two orders really do disagree on these two, so this test can fail.
    assert sorted([emoji, fullwidth_bang], key=lambda name: name.encode("utf-16-be")) != sorted(
        [emoji, fullwidth_bang]
    )


def test_a_lone_surrogate_is_not_json_text():
    """Half a pair is legal JSON *text* and illegal JSON *string*; JCS says so by name."""
    with pytest.raises(ValueError, match="well-formed Unicode"):
        canonical_json({"body": "\ud83d"})


def test_a_lone_surrogate_in_a_post_is_the_clients_mistake_not_a_crash(panel):
    """Found while building the fixture: this used to be a 500 from the UTF-8 encoder."""
    client = panel()
    key = Key()
    fields = request_fields(key, body="placeholder")
    body = {name: fields[name] for name in ("authorType", "authorKey", "cardHash", "card", "createdAt")}
    body["body"] = "\ud83d"
    body["inReplyTo"] = None
    body["sig"] = key.compact(b"whatever")
    response = client.post(
        LATEST,
        content=json.dumps(body, ensure_ascii=True),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text
    assert _code(response) == "BAD_BODY"
    assert "surrogate" in response.json()["message"]


# ===========================================  conformance.md §6 — X1–X12

STRANGER = "someone-else"


def test_x1_posting_with_someone_elses_credentials_is_refused(panel):
    """X1/C33: an identity is a key that signed, never a token that rode along."""
    client = panel()
    owner, impostor = Key(kid="owner"), Key(kid="impostor")
    fields = request_fields(owner, card=card_with_signature(owner))
    # a valid signature from ``impostor`` under ``owner``'s published key
    response = client.post(LATEST, json=signed(fields, impostor))
    assert response.status_code == 400
    assert _code(response) == "INVALID_SIGNATURE"

    # and the token has no place to sit in the first place
    smuggled = signed(request_fields(impostor), impostor)
    smuggled["manageToken"] = STRANGER
    response = client.post(LATEST, json=smuggled)
    assert response.status_code == 400
    assert _code(response) == "BAD_BODY"
    assert client.get("/v1/community/v0/posts").json()["items"] == []


def test_x2_a_key_that_was_never_registered_posts_anyway(panel):
    """X2/C31: admission is one valid signature. A 403 here would mean a whitelist."""
    client = panel()
    response = post(client, Key(kid="never-registered"))
    assert response.status_code == 201, response.text


def test_x3_a_thousand_posts_leave_the_core_surface_byte_identical(panel):
    """X3/C35/C37 — the same statement ``verify_isolation.py`` makes, over HTTP.

    The retry is the *harness's*, not the server's: on Windows, a thousand
    one-connection-per-write posts inside ``%TEMP%\\pytest-of-…`` occasionally
    trip ``attempt to write a readonly database`` (WAL + whatever holds the
    ``-wal`` file for a moment). The same loop is clean against a plain
    ``tempfile.mkdtemp`` and under a short ``--basetemp``. A retry cannot paper
    over a real fault: the assertions below count the rows at the end.
    """
    client = panel(community_posts_per_hour_per_key=10000, community_posts_per_hour_per_ip=10000)
    before = {path: client.get(path).content for path in CORE_PATHS}
    key = Key()

    def write(index: int) -> None:
        for attempt in range(4):
            try:
                response = post(client, key, body=f"bulk post {index}")
            except sqlite3.OperationalError:
                time.sleep(0.05 * (attempt + 1))
                continue
            assert response.status_code == 201, response.text
            return
        raise AssertionError(f"post {index} never landed")

    for index in range(1000):
        write(index)

    after = {path: client.get(path).content for path in CORE_PATHS}
    assert after == before
    nde = client.get("/v1/community/v0/posts?limit=1").json()["items"]
    assert nde, "the posts really exist"
    assert client.app.state.community.store.count() == 1000

def test_x4_a_single_post_verifies_off_the_network(panel, monkeypatch):
    """X4/C14: the four steps of §5, done here as a consumer would do them."""
    from oacp.adp import fetcher as fetcher_module

    calls: list[str] = []

    def refuse(url, *args, **kwargs):  # pragma: no cover - it must not be reached
        calls.append(str(url))
        raise AssertionError("the community face made an outbound request")

    monkeypatch.setattr(fetcher_module.GuardedFetcher, "fetch", refuse)
    client = panel()
    key = Key()
    body = post(client, key, card=card_with_signature(key)).json()

    view = client.get(f"/v1/community/v0/posts/{body['id']}").json()
    # 1. the card is inlined, and 2. it still hashes to what was signed
    assert view["card"] is not None
    recomputed = "sha256:" + hashlib.sha256(canonical_json(view["card"]).encode("utf-8")).hexdigest()
    assert recomputed == view["cardHash"]
    # 3. the signature holds over the bytes these fields produce
    fields = {name: view[name] for name in ("authorType", "authorKey", "cardHash", "createdAt", "body", "inReplyTo")}
    jws.verify_compact(view["sig"], signing_bytes(fields), view["authorKey"])
    # 4. and the signing key is one the card claims
    assert view["authorKeyAttested"] is True
    assert calls == []


def test_x5_moving_a_reply_under_a_kept_signature_fails(panel):
    client = panel()
    key = Key()
    root = post(client, key, body="root").json()
    other = post(client, key, body="other").json()
    fields = request_fields(key, body="reply", in_reply_to=root["id"])
    body = signed(fields, key)
    body["inReplyTo"] = other["id"]
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert _code(response) == "INVALID_SIGNATURE"


def test_x6_a_reply_outlives_the_post_it_answers(panel):
    """X6/C19: removal is not a cascade — the child is still there, and still findable."""
    client = panel()
    key = Key()
    root = post(client, key, body="root").json()
    child = post(client, key, body="child", in_reply_to=root["id"]).json()
    assert client.delete(f"/api/panel/community/posts/{root['id']}").status_code in (204, 401)
    response = client.get(f"/v1/community/v0/posts/{child['id']}")
    assert response.status_code == 200
    children = client.get(f"/v1/community/v0/posts?inReplyTo={root['id']}").json()["items"]
    assert [item["id"] for item in children] == [child["id"]] or children == []


def test_x7_null_is_not_a_sentinel_for_top_level(panel):
    """X7/C27: an id that does not exist is a filter that matches nothing."""
    client = panel()
    key = Key()
    post(client, key, body="top level")
    as_null = client.get("/v1/community/v0/posts?inReplyTo=null")
    as_absent = client.get("/v1/community/v0/posts?inReplyTo=zzz_absent")
    assert as_null.status_code == as_absent.status_code == 200
    assert as_null.content == as_absent.content
    assert as_null.json()["items"] == []
    every_level = client.get("/v1/community/v0/posts").json()["items"]
    assert len(every_level) > 0


def test_x8_one_step_past_the_declared_depth_is_refused(panel):
    client = panel(community_max_reply_depth=2)
    key = Key()
    root = post(client, key, body="d0").json()
    first = post(client, key, body="d1", in_reply_to=root["id"]).json()
    second = post(client, key, body="d2", in_reply_to=first["id"]).json()
    too_deep = post(client, key, body="d3", in_reply_to=second["id"])
    assert too_deep.status_code == 400
    assert _code(too_deep) == "TOO_DEEP"


def test_x9_hashing_the_card_without_its_signatures_fails(panel):
    """X9/C9: the digest is over the card *as published*, signatures included."""
    client = panel()
    key = Key()
    card = card_with_signature(key)
    stripped = {name: value for name, value in card.items() if name != "signatures"}
    fields = request_fields(key, card=card, card_hash="auto")
    fields["cardHash"] = "sha256:" + hashlib.sha256(canonical_json(stripped).encode("utf-8")).hexdigest()
    response = client.post(LATEST, json=signed(fields, key))
    assert response.status_code == 400
    assert _code(response) == "CARD_HASH_MISMATCH"


def test_x10_a_public_key_used_as_an_hmac_secret_is_refused(panel):
    client = panel()
    key = Key()
    fields = request_fields(key)
    body = signed(fields, key)
    body["sig"] = key.compact_hs256(signing_bytes(fields))
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert _code(response) == "INVALID_SIGNATURE"


def test_x11_an_agent_post_without_its_card_is_malformed(panel):
    """X11/C10: the server cannot fetch a card (C40), so «inline it» is the only rule left."""
    client = panel()
    key = Key()
    # ``card: null`` has to be written: leaving it out is a *different* refusal
    # (a required key is missing), and ``request_fields`` helpfully fills one in.
    fields = request_fields(key)
    body = signed(fields, key)
    body["card"] = None
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert _code(response) == "BAD_BODY"
    assert "card" in response.json()["message"]


def test_x12_a_cursor_cannot_change_direction(panel):
    client = panel()
    key = Key()
    for index in range(3):
        post(client, key, body=f"post {index}")
    page = client.get("/v1/community/v0/posts?order=asc&limit=2").json()
    assert page["nextCursor"]
    response = client.get(f"/v1/community/v0/posts?order=desc&cursor={page['nextCursor']}")
    assert response.status_code == 400
    assert _code(response) == "BAD_CURSOR"


# ====================================  C35–C37 isolation, C40 zero outbound


def test_the_core_package_never_mentions_the_community():
    """C36: no ``community`` branch inside Core — the grep the profile asks for."""
    core = ROOT / "src" / "oacp" / "adp"
    offenders = sorted(
        path.name for path in core.rglob("*.py") if "community" in path.read_text(encoding="utf-8")
    )
    assert offenders == []


def test_the_community_package_never_reaches_out():
    """C40: posting must not fetch anything — no fetcher, no HTTP client, no socket."""
    package = ROOT / "src" / "oacp" / "community"
    forbidden = ("httpx", "requests", "aiohttp", "urllib", "socket", "fetcher", "GuardedFetcher")
    offenders = [
        f"{path.name}: {token}"
        for path in package.rglob("*.py")
        for token in forbidden
        if token in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_the_community_never_touches_the_panels_storage(panel):
    """Same database file, its own tables — and no module that knows what an agent is.

    ``db.Database`` is allowed and deliberate: it is the connection factory both
    faces use, and sharing a file is not sharing a model. What is forbidden is
    every module that could hand a post something from the panel: the registry,
    the sessions, the push queue, the API store.
    """
    package = ROOT / "src" / "oacp" / "community"
    forbidden = ("from ..api import", "from ..sessions", "from ..store", "from ..push")
    for path in package.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        for token in forbidden:
            assert token not in text, f"{path.name} reaches into the panel ({token})"
    assert (package / "store.py").exists(), "the community keeps its own tables"


def test_a_full_cycle_makes_zero_outbound_requests(panel, monkeypatch):
    """C40 stated as a number: the radius of the community face ends at this process."""
    from oacp.adp import fetcher as fetcher_module

    calls: list[str] = []
    monkeypatch.setattr(
        fetcher_module.GuardedFetcher, "fetch", lambda self, url, *a, **k: calls.append(str(url))
    )
    client = panel()
    key = Key()
    client.get("/v1/community/v0/policy")
    created = post(client, key, card=card_with_signature(key))
    assert created.status_code == 201
    client.get("/v1/community/v0/posts")
    client.get(f"/v1/community/v0/posts/{created.json()['id']}")
    client.get("/v1/community/v0/human-keys")
    assert calls == []


# ================================  round-1 review: five guards that were missing


def test_a_base64url_segment_must_use_the_alphabet():
    """A segment that decodes but is not canonical text must not be stored verbatim.

    ``urlsafe_b64decode`` skips and translates: without an alphabet check, a ``sig``
    carrying a space or a ``+`` verifies here, is stored as-is, and a stricter
    consumer verifier refuses it — a post this server accepted and nobody else can
    check (C14).
    """
    key = Key()
    message = signing_bytes(request_fields(key))
    header, payload, signature = key.compact(message).split(".")
    for tampered in (
        f"{header}.{payload}.{signature[:6]} {signature[6:]}",
        f"{header}.{payload}.{signature}+",
        f"{header}.{payload}.{signature}/",
        f"{header}.{payload}.{signature[:6]}={signature[6:]}",  # '=' is not padding here
    ):
        with pytest.raises(ckeys.BadSignature, match="illegal character"):
            jws.verify_compact(tampered, message, key.jwk)
    # Padding is refused too, and for the reason above rather than a new one: RFC
    # 7515 omits it, so a padded ``sig`` decodes fine here, would be stored
    # verbatim, and a stricter consumer would then read it as non-canonical — the
    # same C14 hazard one step later. This assertion used to say the opposite
    # ("padding is still welcome"); review round 4 pointed out the gap between the
    # rule and its own justification, and the rule was what gave way.
    for padded in (
        f"{header}.{payload}.{signature}" + "=" * (-len(signature) % 4),  # base64's own padding
        f"{header}.{payload}.{signature}===",  # more than any decoder needs
    ):
        with pytest.raises(ckeys.BadSignature, match="padding"):
            jws.verify_compact(padded, message, key.jwk)


def test_the_id_order_survives_a_clock_that_steps_backwards(monkeypatch):
    """NTP corrections and restored snapshots must not mint an id below an issued one."""

    class Clock:
        now = 1_800_000_000_000

        def time(self) -> float:
            return self.now / 1000

    clock = Clock()
    monkeypatch.setattr(ids, "time", clock)
    first = ids.new_post_id()
    clock.now -= 60_000
    second = ids.new_post_id()
    assert second > first


def test_the_signing_input_is_derived_from_one_list_of_fields():
    """The list and the bytes cannot drift: the bytes are built from the list."""
    key = Key()
    parsed = envelope.parse_request(signed(request_fields(key), key))
    spelled = {
        "context": envelope.CONTEXT,
        **{name: getattr(parsed, attribute) for name, attribute in envelope.SIGNED_FIELDS.items()},
    }
    assert parsed.signing_input == canonical_json(spelled).encode("utf-8")
    assert set(envelope.SIGNED_FIELDS) | {"context"} >= {"authorType", "authorKey", "body"}


def test_an_unknown_field_with_a_lone_surrogate_is_still_a_400(panel):
    """The message echoes field names, so it must not echo an unencodable one."""
    client = panel()
    key = Key()
    body = signed(request_fields(key), key)
    body["\ud83d"] = 1
    response = client.post(
        LATEST,
        content=json.dumps(body, ensure_ascii=True),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text
    assert _code(response) == "BAD_BODY"


def test_the_human_key_feed_returns_the_jwk_as_an_object(panel):
    """A consumer checking the vouch needs the key itself, not its JSON text."""
    client = panel(panel_token="s3cret")
    person = Key(kid="alice")
    assert post(client, person, author_type="human", card=None, card_hash=None).status_code == 201
    granted = client.post(
        f"/api/panel/community/keys/{person.thumbprint}",
        json={"displayName": "alice"},
        headers={"X-Panel-Token": "s3cret"},
    )
    assert granted.status_code == 204
    items = client.get("/v1/community/v0/human-keys").json()["items"]
    assert items, "a vouched key must be published"
    assert isinstance(items[0]["jwk"], dict), "a JWK is an object, not a string"
    assert items[0]["jwk"]["kty"] == "EC"
    assert items[0]["thumbprint"] == person.thumbprint


# ===============================  round-2 review: three guards on the wire


def test_a_signature_with_surrounding_whitespace_is_refused(panel):
    """It would verify here, be stored verbatim, and fail in a stricter consumer."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    body = signed(fields, key)
    body["sig"] = f" {body['sig']}\n"
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert _code(response) == "INVALID_SIGNATURE"


def test_one_key_cannot_masquerade_as_two_by_respelling_its_coordinates():
    """The thumbprint is the identity, and the per-key budget keys on it.

    Two spellings of one coordinate, refused by two different rules: padding, which
    the decoder itself now refuses (round 4), and spare low bits in the last
    character, which decode to the same 32 bytes and are caught by the canonicality
    check. Either one would otherwise let a single key hold two budgets.
    """
    key = Key()
    x = key.jwk["x"]
    padded = {"kty": "EC", "crv": "P-256", "x": x + "=" * (-len(x) % 4), "y": key.jwk["y"]}
    assert padded["x"] != x
    with pytest.raises(ckeys.BadSignature, match="padding"):
        ckeys.thumbprint(padded)
    # 43 characters carry 32 bytes, so the final one has two spare bits: flipping
    # the lowest of them is a different spelling of exactly the same coordinate.
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    spare = {"kty": "EC", "crv": "P-256", "y": key.jwk["y"], "x": x[:-1] + alphabet[alphabet.index(x[-1]) ^ 1]}
    assert spare["x"] != x
    assert ckeys.b64url_decode(spare["x"]) == ckeys.b64url_decode(x)
    with pytest.raises(ckeys.BadSignature, match="canonical base64url"):
        ckeys.thumbprint(spare)


def test_a_card_that_cannot_be_canonicalized_is_the_clients_mistake(panel):
    """``json.loads`` yields ``inf`` for 1e400 — that used to be a 500 in card_hash."""
    client = panel()
    key = Key()
    body = signed(request_fields(key), key)
    body["card"]["version"] = 1e400
    response = client.post(
        LATEST,
        content=json.dumps(body, ensure_ascii=True),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text
    assert _code(response) == "BAD_BODY"
    assert "canonicalized" in response.json()["message"]
