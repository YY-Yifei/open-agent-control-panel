"""The one error type the community surface raises.

The body is the same ``{"code", "message"}`` object the ADP Core surface renders:
both live under ``/v1``, so a caller that can parse one error can parse the
other. The codes are the ones ``profile.md`` §2 names, spelled the way it spells
them, and nothing else is added to them.
"""

from __future__ import annotations

from typing import Any


class CommunityError(Exception):
    """A refusal, carrying the status and code the profile assigns to it."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message

    def body(self) -> dict[str, Any]:
        """The JSON body this refusal is rendered as."""
        return {"code": self.code, "message": self.message}
