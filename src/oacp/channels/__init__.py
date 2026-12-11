"""Inbound IM channels: a chat app on the outside, an A2A agent on the inside.

Today there is one — DingTalk — and the contract it keeps is the one the others
will have to keep too:

* the channel is **outbound only** where the platform allows it (Stream mode), so
  the panel never needs a public address;
* the conversation lives in ``oacp.sessions``, so anything said in DingTalk shows
  up in the panel next to what was typed in the browser;
* the settings live beside the database and are edited in the panel's settings
  dialog, because a credential typed into a webpage is easier to get right than
  one exported into a shell before starting the server.
"""

from __future__ import annotations

from .dingtalk import DingTalkChannel, available
from .store import DingTalkConfig, DingTalkStore, path_for

__all__ = ["DingTalkChannel", "DingTalkConfig", "DingTalkStore", "available", "path_for"]
