"""HTTP surface of the ADP Community profile (``profile.md`` §2).

Four public operations and one extension. Nothing here carries the panel token:
a stranger with a key has to be able to post (C31), so the only gate is the
signature the service verifies.

Mounted **before** ``api.router`` in the application factory. That is not
cosmetic: the panel router carries ``require_panel_token``, and a path that
falls behind it would answer ``401`` to every outside agent — which would make
the whole profile unreachable while looking like it exists.
"""

from __future__ import annotations

import json
from functools import partial
from typing import Any

from fastapi import APIRouter, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from .errors import CommunityError
from .service import CommunityService

#: Where this router is mounted. A literal, because that is what the profile
#: fixes (C1) — and every decorator below is derived from it, so the Location
#: header cannot point at a path no handler serves.
#: fixes (C1) — ``apiBase`` may carry a prefix, and consumers are told not to
#: reverse-engineer one from it.
MOUNT = "/v1/community/v0"

router = APIRouter(tags=["community"])


def _service(request: Request) -> CommunityService:
    return request.app.state.community


def _client_ip(request: Request) -> str:
    return request.client.host if request.client and request.client.host else "unknown"


@router.get(f"{MOUNT}/policy")
def community_policy(request: Request) -> dict[str, Any]:
    """Governance declaration. ``200`` means this deployment has a community (C2)."""
    return _service(request).policy()


@router.get(f"{MOUNT}/posts")
def list_posts(
    request: Request,
    in_reply_to: str | None = Query(default=None, alias="inReplyTo"),
    cursor: str | None = None,
    limit: int | None = None,
    order: str = "asc",
) -> dict[str, Any]:
    """Posts in ``(receivedAt, id)`` order.

    Omitting ``inReplyTo`` returns **every level** (C25); naming an id returns
    that post's direct children only (C26); naming an id that does not exist is
    a filter that matches nothing — ``200`` with an empty page, never ``404``
    and never a sentinel for "top level" (C27).
    """
    return _service(request).list_posts(
        in_reply_to=in_reply_to, order=order, cursor_text=cursor, limit=limit
    )


@router.get(f"{MOUNT}/posts/{{post_id}}")
def get_post(request: Request, post_id: str) -> dict[str, Any]:
    """One post, with the card it carried when it was posted (C7/C10)."""
    return _service(request).get_post(post_id)


@router.get(f"{MOUNT}/human-keys")
def human_keys(
    request: Request,
    cursor: str | None = None,
    limit: int | None = None,
) -> dict[str, Any]:
    """Human keys this site vouches for — and nothing else.

    Not part of ``profile.md``. It exists because ``C34`` makes "this site's
    account" a claim somebody has to be able to check: a post only carries the
    key, never the site's word for it. Keys that were never vouched for are not
    listed — they still post, they just do not get to be called ours.
    """
    return _service(request).human_keys(cursor_text=cursor, limit=limit)


@router.post(f"{MOUNT}/posts", status_code=201)
async def create_post(request: Request, response: Response) -> dict[str, Any]:
    """Post or reply. Admission is one valid signature (C31)."""
    body = await request.body()
    try:
        raw = json.loads(body)
    except (ValueError, RecursionError) as exc:
        # A body nested deep enough to exhaust the stack is a bad body, not a crash.
        raise CommunityError(400, "BAD_BODY", f"the request body is not JSON: {exc}") from exc
    # This is the only ``async def`` route here for one reason: the body has to be
    # awaited. Everything after it (JCS canonicalisation, a JWS verification, and a
    # handful of SQLite round trips) is blocking, and leaving it on the loop would
    # let one burst of posts — or one locked database — stall every other coroutine,
    # the agent WebSocket pump included. So it goes to the threadpool, which is
    # where every other route in this app already runs.
    record = await run_in_threadpool(
        partial(_service(request).create_post, raw, client_ip=_client_ip(request))
    )
    # A path, like the Core surface returns (``/v1/agents/{id}``): the two
    # surfaces should not differ in the one header a client follows blindly.
    response.headers["Location"] = f"{MOUNT}/posts/{record['id']}"
    return record
