"""DingTalk channel settings — one JSON file beside the panel's database.

Why a file and not a table: these are three fields an operator types once, and
the file is the thing they can read, back up and delete. Conversations and tasks
belong in the database; a credential does not, because every ``db_inspect`` query
would then be one join away from printing a secret.

The file is written atomically (a temp file in the same directory, then
``os.replace``): a half-written settings file would leave the panel booting with
a channel that silently has no credentials.

The secret is **write-only** as far as the API is concerned: :meth:`view` reports
``hasSecret`` and never the value. Keeping the stored secret when the caller sends
an empty one is the **API layer's** rule (``channels/router.py``): it passes
``client_secret`` only when a new one arrived, because a form showing ``••••``
hands back an empty string. :meth:`update` stores exactly what it is given — an
empty string handed to it *is* a wiped credential.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

#: Where the settings live, relative to the panel's database file. Keeping it
#: beside the database means a deployment that moves its ``oacp.db`` takes the
#: channel with it, and a test that uses a temp directory gets its own channel.
FILENAME = "dingtalk.json"

#: How many conversation → session mappings are worth remembering. One entry is
#: a few dozen bytes; the cap exists so a bot in a busy group cannot grow the
#: file without bound. Oldest entries go first (dicts keep insertion order).
MAX_PEERS = 500

#: The fields an operator may change. ``peers`` is not one of them:
#: it belongs to the channel, and a wholesale write is what loses it.
_MUTABLE = frozenset(
    {"client_id", "client_secret", "agent_id", "enabled", "card_mode", "card_template_id"}
)


@dataclass(slots=True)
class DingTalkConfig:
    """Everything the channel needs to run, and nothing else."""

    client_id: str = ""
    # `repr=False`: the API keeps the secret write-only on purpose, so the
    # auto-generated `__repr__` must not be the one place it still leaks (a log
    # line or an f-string of a config is all it would take).
    client_secret: str = field(default="", repr=False)
    #: The agent messages are handed to. One binding for the whole channel:
    #: a panel is one operator's cockpit, not a multi-tenant router.
    agent_id: str = ""
    enabled: bool = False
    #: Reply with an AI card instead of a plain text message. Off by default: a
    #: card is built from a template the operator makes on DingTalk's card
    #: platform, and nobody should have to own one before their first message.
    card_mode: bool = False
    #: The template a card is built from (``cardTemplateId``). Required as soon as
    #: ``card_mode`` is on: the card API refuses an empty one, and quietly falling
    #: back to text would make "卡片回复" a lie the operator cannot see.
    card_template_id: str = ""
    #: ``agent id | peer id`` → session id, so a DingTalk conversation keeps its
    #: place across restarts. The agent id is part of the key on purpose: after
    #: ``/use`` the same person talks to a different agent, and a session belongs
    #: to exactly one agent (``SessionService`` refuses to cross them).
    peers: dict[str, str] = field(default_factory=dict)

    @property
    def ready(self) -> bool:
        """Whether a connection has everything it takes to start.

        All three: the Stream handshake needs the two credentials, and a message
        that arrives before an agent is bound could only be answered with "not
        configured" — so that is not a running channel, it is an unfinished one.
        """
        return bool(self.client_id and self.client_secret and self.agent_id)

    def view(self) -> dict[str, Any]:
        """The shape the settings API returns; the secret is not in it."""
        return {
            "clientId": self.client_id,
            "agentId": self.agent_id,
            "enabled": self.enabled,
            "cardMode": bool(self.card_mode),
            "cardTemplateId": self.card_template_id,
            "hasSecret": bool(self.client_secret),
        }


def path_for(db_path: str) -> Path:
    """The settings file that belongs to a panel database."""
    return Path(os.path.expanduser(str(db_path))).absolute().parent / FILENAME


class DingTalkStore:
    """The settings file, read once and kept in step with every write."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._config = _read(self.path)

    def get(self) -> DingTalkConfig:
        """A copy: callers mutate their own snapshot, never the stored one."""
        with self._lock:
            return _copy(self._config)

    def update(self, **fields: Any) -> DingTalkConfig:
        """Change the named fields and nothing else.

        Narrow on purpose. ``peers`` is written by the channel's worker thread at
        the end of every turn, while the settings page and ``/use`` write the
        operator's fields. A read-modify-write of the whole snapshot would drop a
        mapping that landed in between, and that peer's next message would open a
        brand-new conversation instead of continuing the one it was in.
        """
        with self._lock:
            config = _copy(self._config)
            for name, value in fields.items():
                if name not in _MUTABLE:
                    raise AttributeError(f"unknown setting: {name}")
                setattr(config, name, value)
            self._config = _write(self.path, config)
            return _copy(self._config)

    def set_peer(self, key: str, session_id: str) -> None:
        """Remember which conversation a DingTalk peer is now in."""
        with self._lock:
            peers = dict(self._config.peers)
            # Re-inserting moves the key to the end, so the cap evicts the
            # conversations nobody has touched for the longest time.
            peers.pop(key, None)
            peers[key] = session_id
            while len(peers) > MAX_PEERS:
                peers.pop(next(iter(peers)))
            config = _copy(self._config)
            config.peers = peers
            self._config = _write(self.path, config)


def _copy(config: DingTalkConfig) -> DingTalkConfig:
    return DingTalkConfig(
        client_id=config.client_id,
        client_secret=config.client_secret,
        agent_id=config.agent_id,
        enabled=config.enabled,
        card_mode=config.card_mode,
        card_template_id=config.card_template_id,
        peers=dict(config.peers),
    )


def _read(path: Path) -> DingTalkConfig:
    """Load the file; a missing, unreadable or corrupt one is simply unset.

    A broken settings file must not stop the panel from booting: the channel then
    reports "not configured" and the operator retypes two fields, instead of the
    whole cockpit refusing to start over a file they cannot read.
    """
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return DingTalkConfig()
    # `UnicodeDecodeError` is a `ValueError`, not an `OSError`: a file with invalid
    # bytes is a corrupt settings file, and it must not take the whole panel down
    # at boot (this store is built outside the lifespan's try block).
    except (OSError, UnicodeError) as exc:
        log.warning("dingtalk settings could not be read: %s", exc)
        return DingTalkConfig()
    try:
        data = json.loads(raw)
    except ValueError as exc:
        log.warning("dingtalk settings are not valid JSON (%s); starting unset", exc)
        return DingTalkConfig()
    if not isinstance(data, dict):
        log.warning("dingtalk settings are not a JSON object; starting unset")
        return DingTalkConfig()
    peers = data.get("peers")
    return DingTalkConfig(
        client_id=_text(data.get("clientId")),
        client_secret=_text(data.get("clientSecret")),
        agent_id=_text(data.get("agentId")),
        enabled=data.get("enabled") is True,
        # `is True` like `enabled`: a file hand-edited to "yes" is not an answer
        # this channel should act on.
        card_mode=data.get("cardMode") is True,
        card_template_id=_text(data.get("cardTemplateId")),
        peers={
            str(key): str(value)
            for key, value in (peers or {}).items()
            if isinstance(key, str) and isinstance(value, str)
        }
        if isinstance(peers, dict)
        else {},
    )


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _write(path: Path, config: DingTalkConfig) -> DingTalkConfig:
    """Write the file atomically and hand back the normalized snapshot."""
    payload = {
        "clientId": _text(config.client_id),
        "clientSecret": _text(config.client_secret),
        "agentId": _text(config.agent_id),
        "enabled": bool(config.enabled),
        "cardMode": bool(config.card_mode),
        "cardTemplateId": _text(config.card_template_id),
        "peers": dict(config.peers),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".dingtalk-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        # Owner-only before it has a name anybody else could open: the file holds
        # a secret, and Windows ignores the mode — which is why the API still
        # never echoes the value back.
        try:
            os.chmod(temporary, 0o600)
        except OSError:
            pass
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return DingTalkConfig(
        client_id=payload["clientId"],
        client_secret=payload["clientSecret"],
        agent_id=payload["agentId"],
        enabled=payload["enabled"],
        card_mode=payload["cardMode"],
        card_template_id=payload["cardTemplateId"],
        peers=payload["peers"],
    )
