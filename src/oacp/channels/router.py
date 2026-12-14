"""The DingTalk settings API: read it, save it, see whether it connected.

Three things the UI cannot answer for itself, and all three are here: what is
stored (minus the secret), what the channel is doing right now, and whether the
WebSocket client this feature runs on is installed at all.

**Saving is applying.** The panel is the only place these settings change, so
there is no separate "restart the channel" button to forget to press: a save
that changed the credentials takes effect immediately, and the status the form
shows afterwards is the status of the connection that save produced.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from .. import assistant
from ..errors import PanelError
from .dingtalk import DingTalkChannel, available, missing_fields
from .store import DingTalkStore

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/panel/dingtalk", tags=["panel"])


class DingTalkSettings(BaseModel):
    """What the settings form sends.

    ``clientSecret`` may be empty, and that means "keep the one you have": a form
    that shows ``••••••`` hands back nothing, and overwriting the stored secret
    with that empty string would silently break a working channel.
    """

    # Required on purpose. Every field used to have a default, so a body that
    # forgot one (`PUT {}`) was accepted as a full replace and silently wiped the
    # stored channel. The form always sends all of them; a partial save is a bug
    # worth refusing (422) rather than obeying.
    clientId: str = Field(max_length=200)
    # Empty is still meaningful here: the form shows "saved" instead of the
    # secret, and handing back nothing must mean "keep the stored one".
    clientSecret: str = Field(default="", max_length=400)
    agentId: str = Field(max_length=200)
    enabled: bool
    # Also required, for the same reason as the three above: a body that forgot
    # one of them is a bug, and obeying it would switch cards off (or on, with no
    # template) behind the operator's back.
    cardMode: bool
    cardTemplateId: str = Field(max_length=200)


def _store(request: Request) -> DingTalkStore:
    return request.app.state.dingtalk_store


def _channel(request: Request) -> DingTalkChannel:
    return request.app.state.dingtalk


def _state(request: Request) -> dict[str, Any]:
    """One shape for GET and PUT: the form's values, the live status, one flag."""
    return {
        "settings": _store(request).get().view(),
        "status": _channel(request).status(),
        "available": available(),
        # The panel's own assistant is a legitimate binding that is not a registry
        # row: the form needs its friendly name (it may *be* the stored value, and
        # an id alone would show as a raw `panel:assistant`), and the page needs to
        # know whether this deployment can reach it at all. The channel answers the
        # second question — it is the one that would have to serve the messages, so
        # `available()` alone ("aaas is importable") is not the same fact.
        "assistant": {
            "id": assistant.ID,
            "name": assistant.NAME,
            "available": _channel(request).assistant_here(),
        },
    }


@router.get("")
def read_dingtalk(request: Request) -> dict[str, Any]:
    """What is stored, what the channel is doing, and whether it can run."""
    return _state(request)


@router.put("")
def write_dingtalk(request: Request, payload: DingTalkSettings) -> dict[str, Any]:
    """Save the settings and apply them right away.

    Every refusal here is something a person can fix, and each one names it: an
    agent id that is not in this panel, an "enabled" channel missing one of the
    three fields it needs, and card mode with no template to build a card from.
    """
    config = _store(request).get()
    agent_id = payload.agentId.strip()
    # The assistant is not in the registry, so the check below would refuse the
    # very binding `/use 智能体面板助手` just wrote — saving the form would then
    # fail with "no such agent" about an entry the page itself offered.
    if agent_id and not assistant.is_ours(agent_id):
        registry = request.app.state.registry
        if registry.get(agent_id) is None:
            # A retired row is not a missing one: its address now belongs to
            # somebody else, and "重新注册即可恢复" is the sentence that tells the
            # operator what to do. Collapsing both onto `agent_not_found` sends
            # them looking for a registration that was never lost.
            if registry.get(agent_id, include_retired=True) is not None:
                raise PanelError("agent_retired", status=409, agent_id=agent_id)
            raise PanelError("agent_not_found", status=404, agent_id=agent_id)

    config.client_id = payload.clientId.strip()
    secret = payload.clientSecret.strip()
    if secret:
        config.client_secret = secret
    config.agent_id = agent_id
    config.enabled = bool(payload.enabled)
    config.card_mode = bool(payload.cardMode)
    config.card_template_id = payload.cardTemplateId.strip()

    # Card mode without a template is not a setting, it is a reply that can never
    # be delivered: the platform rejects an empty `cardTemplateId`. Refusing the
    # save is the only honest answer — storing it would make "用卡片回复" a
    # promise the channel silently breaks on the next message.
    if config.card_mode and not config.card_template_id:
        raise PanelError("dingtalk_card_no_template", status=400)

    if config.enabled:
        missing = missing_fields(config)
        if missing:
            raise PanelError("dingtalk_incomplete", status=400, fields=missing)

    channel = _channel(request)
    # Only a secret the operator actually typed goes into the write. Re-sending the
    # snapshot's copy would let two interleaved saves (two tabs, a double submit)
    # put back a secret the other one has just replaced — the very way a working
    # channel gets broken by a form that shows "saved" instead of the value.
    fields: dict[str, Any] = {
        "client_id": config.client_id,
        "agent_id": config.agent_id,
        "enabled": config.enabled,
        "card_mode": config.card_mode,
        "card_template_id": config.card_template_id,
    }
    if secret:
        fields["client_secret"] = secret
    stored = _store(request).update(**fields)
    try:
        channel.apply(stored)
    except Exception:  # noqa: BLE001 - the settings are already on disk
        # The file is written before the channel is restarted, so a failure here
        # means the settings *were* saved and only the restart did not happen.
        # Reporting a 500 would send the operator to retype what is already stored;
        # the channel's own status line is where a connection problem belongs.
        log.exception("the DingTalk channel could not be applied after a save")
    return _state(request)
