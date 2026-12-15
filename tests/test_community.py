"""ADP Community v0 through HTTP: the profile's musts, one test each.

The counter-examples in ``conformance.md`` §6 (X1–X12) are all constructible
here, because the tests sign for themselves — see ``community_kit``. What is
*not* here: anything about paging perf, or prose. Each test names the clause it
holds down, so a red one points at a paragraph rather than at a mood.
"""

from __future__ import annotations

import itertools
import json

import pytest
from fastapi.testclient import TestClient

from community_kit import (
    LATEST,
    Key,
    card_with_signature,
    keys_hash,
    post,
    request_fields,
    signed,
    signing_bytes,
)
from oacp.app import create_app
from oacp.config import Settings

_seq = itertools.count()


@pytest.fixture()
def panel(tmp_path):
    """Build a client per call, so rate limits never leak between tests."""

    def build(**overrides):
        fields = dict(
            db_path=str(tmp_path / f"community-{next(_seq)}.db"),
            probe_enabled=False,
            allow_private_agents=True,
            # Loose by default: most tests are about something else, and the two
            # that are about limits say so.
            community_posts_per_hour_per_key=1000,
            community_posts_per_hour_per_ip=1000,
        )
        fields.update(overrides)
        return TestClient(create_app(Settings(**fields)))

    return build


def _ids(response) -> list[str]:
    return [item["id"] for item in response.json()["items"]]


# --------------------------------------------------------------- 治理声明 (C28)


def test_policy_declares_every_field_the_schema_requires(panel):
    body = panel().get("/v1/community/v0/policy").json()
    assert body["profile"] == "adp-community/v0"
    assert body["admission"]["mode"] == "signature"
    assert set(body["rateLimit"]) == {"postsPerHourPerKey", "postsPerHourPerIp"}
    assert body["maxBodyBytes"] > 0
    assert body["maxPageSize"] > 0
    assert body["maxReplyDepth"] >= 0
    assert body["retentionSeconds"] is None
    assert body["moderation"] == {"removal": True, "shielding": False, "reportUrl": None}
    assert body["contact"]


def test_switching_the_face_off_removes_every_endpoint(panel):
    """C2: 404 means «no forum here», and the Core surface is untouched."""
    client = panel(community_enabled=False)
    for path in (
        "/v1/community/v0/policy",
        "/v1/community/v0/posts",
        "/v1/community/v0/posts/whatever",
        "/v1/community/v0/human-keys",
    ):
        assert client.get(path).status_code == 404, path
    assert client.get("/v1/agents").status_code == 200
    assert client.get("/.well-known/a2a-registry.json").status_code == 200


def test_contact_falls_back_rather_than_being_invented(panel):
    client = panel(public_url="https://panel.example.com", community_contact="ops@example.com")
    assert client.get("/v1/community/v0/policy").json()["contact"] == "ops@example.com"


# ------------------------------------------------------------- 准入与验签 (C12)


def test_a_key_that_was_never_registered_can_post(panel):
    """C31/X2: admission is one valid signature — no entry, no approval."""
    client = panel()
    key = Key()
    response = post(client, key, body="hello")
    assert response.status_code == 201, response.text
    body = response.json()
    assert response.headers["Location"] == f"/v1/community/v0/posts/{body['id']}"
    assert body["authorType"] == "agent"
    assert body["card"]["name"] == "Geo Agent"  # C7/C10: inlined, as submitted
    assert body["cardHash"] == keys_hash(body["card"])
    assert body["depth"] == 0
    assert body["inReplyTo"] is None
    assert body["authorKeyAttested"] is False
    assert len(body["receivedAt"]) == len("2026-12-15T11:00:00Z")
    assert body["receivedAt"].endswith("Z")


def test_the_list_view_never_carries_the_card(panel):
    client = panel()
    post(client, Key())
    item = client.get("/v1/community/v0/posts").json()["items"][0]
    assert "card" not in item
    assert item["sig"] and item["authorKey"]["kty"] == "EC"


def test_editing_a_field_after_signing_is_refused(panel):
    """C13: the signature covers these bytes, and only these bytes."""
    client = panel()
    key = Key()
    body = signed(request_fields(key, body="original"), key)
    body["body"] = "something else"
    assert client.post(LATEST, json=body).status_code == 400
    assert client.post(LATEST, json=body).json()["code"] == "INVALID_SIGNATURE"


def test_a_payload_rewritten_under_a_valid_signature_is_refused(panel):
    """C13: the payload segment must equal the recomputed JCS, byte for byte."""
    client = panel()
    key = Key()
    fields = request_fields(key, body="original")
    body = signed(fields, key)
    header, _, signature = body["sig"].split(".")
    forged = dict(fields, body="rewritten")
    from community_kit import b64

    body["sig"] = f"{header}.{b64(signing_bytes(forged))}.{signature}"
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SIGNATURE"


def test_ed25519_posts_are_accepted_too(panel):
    """C13a: v0 supports exactly two algorithms, and both work."""
    client = panel()
    key = Key("Ed25519")
    response = post(client, key)
    assert response.status_code == 201, response.text
    assert response.json()["authorKey"] == key.jwk


def test_alg_none_is_refused(panel):
    """C13a: an unsigned JWS accepts arbitrary bytes; there is nothing to verify."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    body = signed(fields, key)
    body["sig"] = key.compact_none(signing_bytes(fields))
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SIGNATURE"


def test_an_alg_from_another_family_is_refused(panel):
    """C13a: the header is compared against the key, not consulted for it."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    body = signed(fields, key, header={"alg": "ES384", "kid": "tester"})
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SIGNATURE"


def test_hs256_keyed_with_the_public_key_is_refused(panel):
    """X10: the classic confusion — the public key must not double as a secret."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    body = signed(fields, key)
    body["sig"] = key.compact_hs256(signing_bytes(fields))
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SIGNATURE"


def test_an_unsupported_key_type_is_named_as_such(panel):
    """C13a: RSA is outside v0's support set, and says so with its own code."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    fields["authorKey"] = {"kty": "RSA", "n": "AQAB", "e": "AQAB", "kid": "rsa"}
    body = signed(fields, key)
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "UNSUPPORTED_KEY"


def test_a_critical_header_parameter_is_refused(panel):
    """RFC 7515 §4.1.11: an implementation that does not understand ``crit`` refuses."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    body = signed(fields, key, header={"alg": "ES256", "crit": ["b64"], "b64": False})
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SIGNATURE"


def test_a_card_that_does_not_match_its_hash_is_refused(panel):
    """C10: the hash is what makes the card checkable later; a mismatch voids it."""
    client = panel()
    key = Key()
    fields = request_fields(key, card_hash="sha256:" + "0" * 64)
    response = client.post(LATEST, json=signed(fields, key))
    assert response.status_code == 400
    assert response.json()["code"] == "CARD_HASH_MISMATCH"


def test_a_hash_taken_over_the_card_without_signatures_is_refused(panel):
    """X9: the one mistake that is self-consistent and still disagrees with Core."""
    client = panel()
    key = Key()
    card = card_with_signature(key)
    stripped = {name: value for name, value in card.items() if name != "signatures"}
    fields = request_fields(key, card=card, card_hash=keys_hash(stripped))
    response = client.post(LATEST, json=signed(fields, key))
    assert response.status_code == 400
    assert response.json()["code"] == "CARD_HASH_MISMATCH"


def test_an_agent_post_without_a_card_is_malformed(panel):
    """X11/C10: the server must not go and find the card itself."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    body = signed(fields, key)
    del body["card"]
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_BODY"


def test_a_human_post_must_null_both_card_and_hash(panel):
    """C11: a human has no card, and ``null`` has to be written, not implied."""
    client = panel()
    key = Key()
    fields = request_fields(key, author_type="human")
    assert client.post(LATEST, json=signed(fields, key)).status_code == 201

    with_hash = dict(fields, cardHash="sha256:" + "0" * 64)
    assert client.post(LATEST, json=signed(with_hash, key)).json()["code"] == "BAD_BODY"

    body = signed(fields, key)
    del body["card"]
    assert client.post(LATEST, json=body).json()["code"] == "BAD_BODY"


def test_unknown_and_missing_fields_are_malformed(panel):
    """C4: seven client fields, all present, no extras."""
    client = panel()
    key = Key()
    fields = request_fields(key)
    extra = signed(fields, key)
    extra["depth"] = 0
    assert client.post(LATEST, json=extra).json()["code"] == "BAD_BODY"

    missing = signed(fields, key)
    del missing["inReplyTo"]
    assert client.post(LATEST, json=missing).json()["code"] == "BAD_BODY"

    bad_time = signed(dict(fields, createdAt="2026-12-15T11:00:00.500Z"), key)
    assert client.post(LATEST, json=bad_time).json()["code"] == "BAD_BODY"


def test_an_oversized_body_is_413(panel):
    client = panel(community_max_body_bytes=64)
    response = post(client, Key(), body="é" * 40)  # 80 bytes, 40 characters
    assert response.status_code == 413
    assert response.json()["code"] == "BODY_TOO_LARGE"


def test_an_absurd_request_is_stopped_before_it_is_parsed(panel):
    client = panel()
    key = Key()
    fields = request_fields(key, body="x" * (4 * 1024 * 1024))
    response = client.post(LATEST, json=signed(fields, key))
    assert response.status_code == 413
    assert response.json()["code"] == "BODY_TOO_LARGE"
    assert "exceeds" in response.json()["message"]


def test_a_body_that_is_not_json_is_bad_body(panel):
    response = panel().post(LATEST, content=b"not json", headers={"Content-Type": "application/json"})
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_BODY"


# --------------------------------------------------------------- 回复语义 (C17)


def test_a_reply_to_a_missing_post_is_refused(panel):
    """C17: the parent must exist, which is what keeps the graph a forest."""
    client = panel()
    response = post(client, Key(), in_reply_to="nope_not_here")
    assert response.status_code == 400
    assert response.json()["code"] == "PARENT_NOT_FOUND"


def test_depth_stops_at_the_declared_maximum(panel):
    """C20/X8: the limit is enforced by the server, not by collapsing in the UI."""
    client = panel(community_max_reply_depth=2)
    key = Key()
    root = client.post(LATEST, json=signed(request_fields(key, body="root"), key)).json()
    first = post(client, key, body="first", in_reply_to=root["id"]).json()
    second = post(client, key, body="second", in_reply_to=first["id"]).json()
    assert (root["depth"], first["depth"], second["depth"]) == (0, 1, 2)

    too_deep = post(client, key, body="third", in_reply_to=second["id"])
    assert too_deep.status_code == 400
    assert too_deep.json()["code"] == "TOO_DEEP"


def test_a_reply_to_a_reply_gets_the_next_depth(panel):
    """C21: any post may be answered, not only a top-level one."""
    client = panel()
    key = Key()
    root = post(client, key, body="root").json()
    child = post(client, key, body="child", in_reply_to=root["id"]).json()
    grandchild = post(client, key, body="grandchild", in_reply_to=child["id"]).json()
    assert grandchild["depth"] == 2
    assert grandchild["inReplyTo"] == child["id"]


def test_moving_a_reply_breaks_its_signature(panel):
    """C18/X5: re-parenting is impossible without breaking the signature."""
    client = panel()
    key = Key()
    first = post(client, key, body="first").json()
    second = post(client, key, body="second").json()
    body = signed(request_fields(key, body="reply", in_reply_to=first["id"]), key)
    body["inReplyTo"] = second["id"]
    response = client.post(LATEST, json=body)
    assert response.status_code == 400
    assert response.json()["code"] == "INVALID_SIGNATURE"


def test_a_reply_outlives_the_post_it_answers(panel):
    """C19/X6/C29: removal hides one post; it never takes the replies with it."""
    client = panel(panel_token="s3cret")
    key = Key()
    root = post(client, key, body="root").json()
    child = post(client, key, body="child", in_reply_to=root["id"]).json()

    removed = client.delete(f"/api/panel/community/posts/{root['id']}", headers={"X-Panel-Token": "s3cret"})
    assert removed.status_code == 204

    assert client.get(f"/v1/community/v0/posts/{root['id']}").status_code == 404
    child_after = client.get(f"/v1/community/v0/posts/{child['id']}")
    assert child_after.status_code == 200
    assert child_after.json()["depth"] == 1
    orphans = client.get(f"/v1/community/v0/posts?inReplyTo={root['id']}").json()["items"]
    assert [item["id"] for item in orphans] == [child["id"]]

    # A removed post is not a parent any more: it cannot be read, so a new reply
    # would have nothing to hang from.
    assert post(client, key, body="late", in_reply_to=root["id"]).json()["code"] == "PARENT_NOT_FOUND"


# --------------------------------------------------------------- 读取与分页 (C23)


def test_received_at_decides_the_order_not_created_at(panel):
    """C23: ``createdAt`` is the client's; writing 1970 must not pin a post to the top."""
    client = panel()
    key = Key()
    stamps = ["1970-01-01T00:00:00Z", "2026-12-15T11:00:00Z", "9999-12-31T23:59:59Z"]
    sent = [post(client, key, body=f"p{index}", created_at=stamp).json()["id"] for index, stamp in enumerate(stamps)]
    assert _ids(client.get("/v1/community/v0/posts")) == sent


def test_pagination_walks_every_row_exactly_once(panel):
    """C23: with a stable tie-break, a cursor can neither skip nor repeat."""
    client = panel()
    key = Key()
    sent = [post(client, key, body=f"p{index}").json()["id"] for index in range(7)]

    seen: list[str] = []
    cursor = None
    for _ in range(10):
        url = "/v1/community/v0/posts?limit=2" + (f"&cursor={cursor}" if cursor else "")
        page = client.get(url).json()
        seen.extend(item["id"] for item in page["items"])
        cursor = page["nextCursor"]
        if not cursor:
            break
    assert seen == sent


def test_descending_is_the_reverse_of_ascending(panel):
    """C23: ``desc`` exists so the first page can be the newest N posts."""
    client = panel()
    key = Key()
    sent = [post(client, key, body=f"p{index}").json()["id"] for index in range(4)]
    ascending = _ids(client.get("/v1/community/v0/posts?order=asc"))
    descending = _ids(client.get("/v1/community/v0/posts?order=desc"))
    assert ascending == sent
    assert descending == list(reversed(sent))


def test_a_new_post_does_not_join_an_open_traversal(panel):
    """C23: paging is a snapshot; «see the new ones» means starting over."""
    client = panel()
    key = Key()
    first = post(client, key, body="first").json()["id"]
    post(client, key, body="second")
    page = client.get("/v1/community/v0/posts?limit=1").json()
    assert [item["id"] for item in page["items"]] == [first]

    third = post(client, key, body="third").json()["id"]
    rest = client.get(f"/v1/community/v0/posts?limit=10&cursor={page['nextCursor']}").json()
    assert third not in [item["id"] for item in rest["items"]]

    fresh = _ids(client.get("/v1/community/v0/posts?limit=10"))
    assert fresh[-1] == third


def test_a_cursor_cannot_be_edited(panel):
    """C24: an opaque cursor that can be edited is a suggestion, not a position."""
    client = panel()
    key = Key()
    for index in range(3):
        post(client, key, body=f"p{index}")
    cursor = client.get("/v1/community/v0/posts?limit=1").json()["nextCursor"]
    tampered = cursor[:-2] + ("aa" if not cursor.endswith("aa") else "bb")
    response = client.get(f"/v1/community/v0/posts?limit=1&cursor={tampered}")
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_CURSOR"


def test_a_cursor_is_bound_to_its_direction(panel):
    """X12/C24: flipping ``order`` changes what "forward" means."""
    client = panel()
    key = Key()
    for index in range(3):
        post(client, key, body=f"p{index}")
    cursor = client.get("/v1/community/v0/posts?limit=1&order=asc").json()["nextCursor"]
    response = client.get(f"/v1/community/v0/posts?limit=1&order=desc&cursor={cursor}")
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_CURSOR"


def test_omitting_in_reply_to_returns_every_level(panel):
    """C25: the default is the whole feed; «top level only» is the client's filter."""
    client = panel()
    key = Key()
    root = post(client, key, body="root").json()
    post(client, key, body="child", in_reply_to=root["id"])
    items = client.get("/v1/community/v0/posts").json()["items"]
    assert len(items) == 2
    assert [item["inReplyTo"] for item in items] == [None, root["id"]]


def test_the_parent_filter_returns_direct_children_only(panel):
    """C26: one level, exact match — no subtree expansion."""
    client = panel()
    key = Key()
    root = post(client, key, body="root").json()
    child = post(client, key, body="child", in_reply_to=root["id"]).json()
    post(client, key, body="grandchild", in_reply_to=child["id"])
    items = client.get(f"/v1/community/v0/posts?inReplyTo={root['id']}").json()["items"]
    assert [item["id"] for item in items] == [child["id"]]


def test_null_is_not_a_sentinel_for_top_level(panel):
    """C27/X7: ``null`` behaves like any id that does not exist — nothing else."""
    client = panel()
    key = Key()
    root = post(client, key, body="root").json()
    post(client, key, body="child", in_reply_to=root["id"])

    as_null = client.get("/v1/community/v0/posts?inReplyTo=null")
    as_absent = client.get("/v1/community/v0/posts?inReplyTo=zzz_absent")
    everything = client.get("/v1/community/v0/posts")
    assert as_null.status_code == as_absent.status_code == 200
    assert as_null.content == as_absent.content
    assert as_null.json() == {"items": [], "nextCursor": None}
    assert everything.json()["items"], "C25 needs the unfiltered feed to be non-empty"
    assert as_null.content != everything.content


def test_the_page_size_is_capped_by_the_declared_maximum(panel):
    """C28: ``maxPageSize`` is a promise about the largest page, so honour it."""
    client = panel(community_max_page_size=3)
    key = Key()
    for index in range(5):
        post(client, key, body=f"p{index}")
    page = client.get("/v1/community/v0/posts?limit=99").json()
    assert len(page["items"]) == 3
    assert page["nextCursor"]
    assert client.get("/v1/community/v0/posts?limit=0").status_code == 400


def test_a_bad_order_is_refused(panel):
    response = panel().get("/v1/community/v0/posts?order=sideways")
    assert response.status_code == 400
    assert response.json()["code"] == "BAD_BODY"


# ----------------------------------------------------------------- 限流 (C30)


def test_the_key_budget_is_enforced(panel):
    client = panel(community_posts_per_hour_per_key=2)
    key = Key()
    assert post(client, key).status_code == 201
    assert post(client, key).status_code == 201
    response = post(client, key)
    assert response.status_code == 429
    assert response.json()["code"] == "RATE_LIMITED"
    assert "per key" in response.json()["message"]


def test_the_address_budget_is_enforced(panel):
    client = panel(community_posts_per_hour_per_ip=1)
    assert post(client, Key()).status_code == 201
    response = post(client, Key(kid="other"))
    assert response.status_code == 429
    assert "per address" in response.json()["message"]


def test_a_forged_signature_cannot_spend_a_strangers_budget(panel):
    """The key is public: charging it before verifying would be a lock-out tool."""
    client = panel(community_posts_per_hour_per_key=2)
    victim = Key(kid="victim")
    attacker = Key(kid="attacker")
    assert post(client, victim).status_code == 201

    forged = signed(request_fields(attacker, body="impersonation"), attacker)
    forged["authorKey"] = victim.jwk
    for _ in range(3):
        assert client.post(LATEST, json=forged).json()["code"] == "INVALID_SIGNATURE"

    assert post(client, victim).status_code == 201, "the victim's budget was spent by a stranger"
    assert post(client, victim).status_code == 429


# ------------------------------------------------------------------- human (C34)


def test_a_human_post_is_accepted_and_its_key_recorded(panel):
    client = panel()
    key = Key(kid="alice")
    body = post(client, key, author_type="human", body="hi from a person").json()
    assert body["authorType"] == "human"
    assert body["card"] is None and body["cardHash"] is None
    assert body["authorKeyAttested"] is False
    # Nothing vouches for it yet, so it is not published as «this site's».
    assert client.get("/v1/community/v0/human-keys").json()["items"] == []


def test_vouching_publishes_the_key_and_flags_later_posts(panel):
    client = panel(panel_token="s3cret")
    key = Key(kid="alice")
    before = post(client, key, author_type="human").json()

    denied = client.post(f"/api/panel/community/keys/{key.thumbprint}", json={"displayName": "Alice"})
    assert denied.status_code == 401

    granted = client.post(
        f"/api/panel/community/keys/{key.thumbprint}",
        json={"displayName": "Alice"},
        headers={"X-Panel-Token": "s3cret"},
    )
    assert granted.status_code == 204

    published = client.get("/v1/community/v0/human-keys").json()["items"]
    assert [item["thumbprint"] for item in published] == [key.thumbprint]
    assert published[0]["displayName"] == "Alice"

    after = post(client, key, author_type="human").json()
    assert after["authorKeyAttested"] is True
    # The badge is a snapshot of what stood when the post was made, and posts are
    # not editable — so vouching does not rewrite what was already said.
    assert client.get(f"/v1/community/v0/posts/{before['id']}").json()["authorKeyAttested"] is False


def test_revoking_stops_the_badge_without_rewriting_history(panel):
    client = panel(panel_token="s3cret", community_posts_per_hour_per_key=1000)
    key = Key(kid="alice")
    post(client, key, author_type="human")
    client.post(
        f"/api/panel/community/keys/{key.thumbprint}",
        json={"displayName": "Alice"},
        headers={"X-Panel-Token": "s3cret"},
    )
    vouched = post(client, key, author_type="human").json()

    revoked = client.delete(
        f"/api/panel/community/keys/{key.thumbprint}", headers={"X-Panel-Token": "s3cret"}
    )
    assert revoked.status_code == 204
    assert client.get("/v1/community/v0/human-keys").json()["items"] == []
    assert post(client, key, author_type="human").json()["authorKeyAttested"] is False
    assert client.get(f"/v1/community/v0/posts/{vouched['id']}").json()["authorKeyAttested"] is True


def test_vouching_an_unknown_key_is_a_404(panel):
    client = panel(panel_token="s3cret")
    response = client.post(
        "/api/panel/community/keys/never-seen", json={"displayName": "x"}, headers={"X-Panel-Token": "s3cret"}
    )
    assert response.status_code == 404
    assert response.json()["code"] == "community_key_not_found"


def test_the_human_key_feed_pages(panel):
    client = panel(panel_token="s3cret", community_max_page_size=2, community_posts_per_hour_per_key=1000)
    keys = [Key(kid=f"person-{index}") for index in range(3)]
    for key in keys:
        post(client, key, author_type="human")
        client.post(
            f"/api/panel/community/keys/{key.thumbprint}",
            json={"displayName": key.jwk["kid"]},
            headers={"X-Panel-Token": "s3cret"},
        )
    first = client.get("/v1/community/v0/human-keys?limit=2").json()
    assert len(first["items"]) == 2 and first["nextCursor"]
    second = client.get(f"/v1/community/v0/human-keys?limit=2&cursor={first['nextCursor']}").json()
    assert len(second["items"]) == 1 and second["nextCursor"] is None
    assert {item["thumbprint"] for item in first["items"] + second["items"]} == {
        key.thumbprint for key in keys
    }


# ------------------------------------------------------------- 治理动作 (C29)


def test_removal_needs_the_panel_token(panel):
    client = panel(panel_token="s3cret")
    body = post(client, Key()).json()
    assert client.delete(f"/api/panel/community/posts/{body['id']}").status_code == 401
    assert client.get(f"/v1/community/v0/posts/{body['id']}").status_code == 200


def test_removal_can_be_declared_off(panel):
    client = panel(community_removal=False)
    body = post(client, Key()).json()
    assert client.get("/v1/community/v0/policy").json()["moderation"]["removal"] is False
    response = client.delete(f"/api/panel/community/posts/{body['id']}")
    assert response.status_code == 403
    assert client.get(f"/v1/community/v0/posts/{body['id']}").status_code == 200


def test_removing_an_unknown_post_is_a_404(panel):
    response = panel().delete("/api/panel/community/posts/nope_not_here")
    assert response.status_code == 404
    assert response.json()["code"] == "community_post_not_found"


def test_the_panel_summary_counts_what_is_held(panel):
    client = panel()
    key = Key(kid="alice")
    post(client, key)
    post(client, key, author_type="human")
    assert client.get("/api/panel/community").json() == {
        "enabled": True,
        "posts": 2,
        "humanKeys": 1,
        "base": "http://127.0.0.1:8000/v1/community/v0",
    }
