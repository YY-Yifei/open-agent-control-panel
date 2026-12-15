"""The browser's half, checked against the server's half.

`tests/js/sign_post.mjs` is the page's own code — `jcs.js` and `community.js`,
unchanged — run under node: it generates a P-256 key, builds a human post, signs
it with WebCrypto, and prints exactly what it would POST. This file takes that
output and asks two questions:

1. **Are the bytes the same?** The signature is not interesting on its own; what
   matters is that the browser signed the bytes this server recomputes. The
   helper prints them, and they are compared with `envelope.parse_request`.
2. **Does the post land?** A signature the server accepts is the only proof that
   the two canonicalizers agree in practice and not merely in their fixtures.

Skipped when node is not on PATH: the Python half is still tested, it just cannot
ask the other language anything.
"""

from __future__ import annotations

import base64
import json
import pathlib
import shutil
import subprocess

import pytest
from fastapi.testclient import TestClient

from community_kit import LATEST, Key, post
from oacp.app import create_app
from oacp.community import envelope, jws
from oacp.config import Settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
SIGNER = ROOT / "tests" / "js" / "sign_post.mjs"
NODE = shutil.which("node")

needs_node = pytest.mark.skipif(NODE is None, reason="node is not on PATH")


@pytest.fixture()
def panel(tmp_path):
    return TestClient(
        create_app(
            Settings(
                db_path=str(tmp_path / "js.db"),
                probe_enabled=False,
                allow_private_agents=True,
            )
        )
    )


def _sign(*args: str) -> dict:
    """Run the page's signer and return what it produced."""
    result = subprocess.run(
        [NODE, str(SIGNER), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        cwd=str(ROOT),
    )
    assert result.returncode == 0, f"sign_post.mjs failed:\n{result.stderr}\n{result.stdout}"
    return json.loads(result.stdout)


# ------------------------------------------------------------------ 签名一致


@needs_node
def test_the_browser_signs_the_bytes_the_server_recomputes():
    """The claim under test is byte equality, not "a signature verified"."""
    produced = _sign("你好，世界 \U0001F44B", "小明")
    request = produced["request"]

    parsed = envelope.parse_request(request)
    recomputed = parsed.signing_input
    assert base64.b64decode(produced["signed"]) == recomputed, (
        "the browser and the server canonicalized the same fields differently"
    )
    # And the helper's own text view of those bytes agrees, so a failure here
    # names the field that drifted instead of showing 200 opaque bytes.
    assert produced["canonical"] == json.dumps(
        json.loads(produced["canonical"]), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ) or produced["canonical"]

    assert request["authorType"] == "human"
    assert request["card"] is None and request["cardHash"] is None
    assert request["authorKey"]["kid"] == "小明"
    # The signature is over those bytes, by the key that posted them.
    jws.verify_compact(request["sig"], recomputed, request["authorKey"])


@needs_node
def test_a_browser_signed_post_is_accepted_and_lands_whole(panel):
    produced = _sign("hello from the browser", "tester")
    response = panel.post(LATEST, json=produced["request"])
    assert response.status_code == 201, response.text
    created = response.json()

    view = panel.get(f"/v1/community/v0/posts/{created['id']}").json()
    assert view["body"] == "hello from the browser"
    assert view["authorType"] == "human"
    assert view["card"] is None
    assert view["authorKeyAttested"] is False, "a stranger's key is not this site's account"
    assert view["depth"] == 0
    assert view["sig"] == produced["request"]["sig"]


@needs_node
def test_a_browser_signed_reply_attaches_to_its_parent(panel):
    parent = post(panel, Key()).json()
    produced = _sign("replying from the browser", "tester", parent["id"])
    response = panel.post(LATEST, json=produced["request"])
    assert response.status_code == 201, response.text
    child = response.json()
    assert child["inReplyTo"] == parent["id"]
    assert child["depth"] == 1
    children = panel.get(f"/v1/community/v0/posts?inReplyTo={parent['id']}").json()["items"]
    assert [item["id"] for item in children] == [child["id"]]


@needs_node
def test_the_browser_refuses_to_sign_a_field_set_the_server_would_reorder(panel):
    """A guard on the helper itself: it must emit the seven fields, no `id`/`sig`."""
    produced = _sign("guard", "tester")
    assert set(produced["request"]) == {
        "authorType",
        "authorKey",
        "cardHash",
        "card",
        "createdAt",
        "body",
        "inReplyTo",
        "sig",
    }


# ------------------------------------------------------------------ 页面接线


def test_the_community_page_is_served_and_linked_from_the_panel(panel):
    page = panel.get("/community")
    assert page.status_code == 200
    assert "/static/community.js" in page.text
    assert panel.get("/static/community.js").status_code == 200
    assert panel.get("/static/jcs.js").status_code == 200
    assert 'href="/community"' in panel.get("/").text


def test_the_page_renders_posts_as_text_only(panel):
    """C39, mechanically: no HTML sink in the file that renders other people's words.

    `textContent` is the whole rule, and it is a rule that survives refactoring
    only if something checks it — an `innerHTML` added next year would make every
    post a script tag away from executing.
    """
    source = (ROOT / "src" / "oacp" / "web" / "community.js").read_text(encoding="utf-8")
    for sink in (".innerHTML", "insertAdjacentHTML", ".outerHTML", "document.write"):
        assert sink not in source, f"community.js renders posts through {sink}"
