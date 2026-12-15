"""ADP Community profile v0 — an optional face on this registry.

Dependency direction is one-way (C36): this package may read nothing from the
Core registry, and ``oacp.adp`` must never mention this one. The face is present
or absent by a single fact — whether ``GET .../community/v0/policy`` answers
``200`` (C2) — and when it is absent every route here answers ``404``, so the
Core surface is exactly what it was before.

See ``docs/community.md`` for what a deployment publishes, and ``profile.md``
in the protocol repository for the profile itself.
"""

from __future__ import annotations

from .errors import CommunityError
from .service import CommunityService

__all__ = ["CommunityError", "CommunityService"]
