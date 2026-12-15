"""Panel-side controls for the community: removal and the human-key vouch.

These are **not** part of the profile. ``profile.md`` §2 says the community
offers no edit, delete, search or subscribe endpoint, and it means it: an
outside agent has no way to change or unmake what it posted, and that is what
makes ``inReplyTo`` a signed, unfalsifiable fact (C18).

What a deployment still needs is one human hand on the wheel — spam has to be
removable, and "this key belongs to an account here" has to be something the
operator can say (C34). Both live behind the panel token, on ``/api/panel``,
with the panel's own error shape. Removal is not an erasure and never cascades
(C29): replies stay, with their depth unchanged.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Request, Response

from ..errors import PanelError
from .errors import CommunityError
from .service import CommunityService

router = APIRouter(tags=["community"])


def _service(request: Request) -> CommunityService:
    return request.app.state.community


@router.get("/api/panel/community")
def community_state(request: Request) -> dict[str, Any]:
    """What this deployment holds, for the panel's own community view."""
    return _service(request).stats()


@router.delete("/api/panel/community/posts/{post_id}", status_code=204)
def remove_post(request: Request, post_id: str) -> Response:
    """Take a post out of the public views. Replies to it stay reachable."""
    try:
        removed = _service(request).remove_post(post_id)
    except CommunityError as exc:
        if exc.code != "FORBIDDEN":
            # Only "removal is off" is a panel-shaped answer. Anything else (a future
            # 404 from ``require_enabled``, a bad id) keeps its own code and status
            # instead of telling the operator to check a setting that is already on.
            raise
        # ``community_removal = false`` is a *panel* answer to a *panel* caller, so
        # it has to arrive in the panel's shape ({detail, code}); the community
        # handler would answer {code, message} and a client reading ``detail`` would
        # show nothing at all — the same 403, silently unexplained.
        raise PanelError("community_removal_disabled", status=exc.status) from exc
    if not removed:
        raise PanelError("community_post_not_found", status=404, post_id=post_id)
    return Response(status_code=204)


@router.post("/api/panel/community/keys/{thumbprint}", status_code=204)
def attest_key(
    request: Request,
    thumbprint: str,
    payload: dict[str, Any] = Body(default={}),
) -> Response:
    """Vouch that this human key is an account on this site.

    The browser generates the key pair and never lets the private half go, so
    this is the only place the site can say "that key is ours" — with the panel
    token in hand, by a human. Anything the server signed itself would let the
    site forge any human's words, which would make the badge a decoration.
    """
    name = payload.get("displayName")
    if name is not None and not isinstance(name, str):
        raise PanelError("community_display_name_invalid", status=400, max=64)
    if isinstance(name, str):
        try:
            name.encode("utf-8")
        except UnicodeEncodeError as exc:
            # A lone surrogate (``"\ud83d"``) cannot be bound into SQLite nor serialized
            # back out, so it used to surface as a 500 from the store. The post envelope
            # refuses this class of string already; the vouch does now too.
            raise PanelError("community_display_name_invalid", status=400, max=64) from exc
    if isinstance(name, str) and len(name.strip()) > 64:
        raise PanelError("community_display_name_invalid", status=400, max=64)
    clean = name.strip() if isinstance(name, str) and name.strip() else None
    if not _service(request).attest_key(thumbprint, clean):
        raise PanelError("community_key_not_found", status=404, thumbprint=thumbprint)
    return Response(status_code=204)


@router.delete("/api/panel/community/keys/{thumbprint}", status_code=204)
def revoke_key(request: Request, thumbprint: str) -> Response:
    """Withdraw the vouch. Posts already published keep the badge they earned."""
    if not _service(request).revoke_key(thumbprint):
        raise PanelError("community_key_not_found", status=404, thumbprint=thumbprint)
    return Response(status_code=204)
