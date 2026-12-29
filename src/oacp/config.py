"""Runtime configuration, assembled from defaults, environment and CLI flags.

Environment variables use the ``OACP_`` prefix; every one of them is optional.
The CLI (``oacp serve``) turns its flags into a partial mapping that overrides
the environment, so precedence is simply: default < environment < flag.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, fields
from typing import Any, Mapping
from urllib.parse import urlsplit

from . import __version__

ENV_PREFIX = "OACP_"

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off", ""}

CARD_MODES = {"strict", "relaxed"}

#: How much of the panel the built-in assistant may touch. Applied where the
#: declarations are built (``web/agent/catalog.js``) — the browser holds the panel
#: token already, so this is a product decision about how much surface to hand a
#: model, not a security boundary we could enforce from here.
AGENT_POLICIES = {"read", "act", "all", "delegate"}


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUTHY:
        return True
    if text in _FALSY:
        return False
    raise ValueError(f"not a boolean: {value!r}")


@dataclass(slots=True)
class Settings:
    """Everything the panel needs to know about its deployment."""

    # Storage
    db_path: str = "oacp.db"

    # Identity of this registry
    display_name: str = "Open Agent Control Panel"
    public_url: str = "http://127.0.0.1:8000"
    spec_url: str = "https://github.com/YY-Yifei/a2a-discover/blob/main/spec/adp-core.md"
    contact: str = ""

    # Panel API protection: when set, /api/panel/* requires the X-Panel-Token
    # header (or an equivalent bearer token).
    panel_token: str = ""

    # AgentCard validation: "strict" follows ADP Core §6.3 exactly, "relaxed"
    # also accepts A2A 0.3 cards that carry a plain ``url``.
    card_validation: str = "relaxed"

    # Probing
    probe_interval: int = 300
    down_probe_interval: int = 60
    probe_concurrency: int = 4
    probe_enabled: bool = True

    # Registration limits (ADP Core §5.6)
    max_card_bytes: int = 1_048_576
    max_agents_per_domain: int = 100
    # Per-IP registration attempts per hour. This is the limit a *shared*
    # address hits (one NAT, one CI runner, one agent that re-registers on
    # every start), not a spam brake with a human behind every request, so
    # the default is deliberately loose: an agent restarting in a loop
    # must not be locked out of its own registry for an hour. Tighten it
    # (``OACP_REGISTER_PER_HOUR``) on a public deployment where
    # registrations come from strangers.
    register_per_hour: int = 1000

    # Local development only: accept http:// (and private addresses) for card
    # URLs. The registry is no longer ADP-compliant with this switched on.
    allow_insecure_cards: bool = False

    # Outbound A2A calls
    allow_private_agents: bool = False
    a2a_timeout: float = 60.0

    # Images a user may send. The bytes travel inline in the A2A message (see
    # ``a2a.client``), so this is a *wire* limit as much as a storage one: it is
    # what keeps one JSON-RPC body inside what an agent will accept. Counted per
    # message, not per conversation.
    max_image_bytes: int = 5 * 1024 * 1024
    max_images_per_message: int = 4

    # Images an *agent* sends back. Separate knobs on purpose: what the panel
    # accepts from a person it vouches for and what it accepts from a remote
    # service are two different trust decisions, and only one of them is a
    # person watching their own file be rejected.
    max_inbound_image_bytes: int = 5 * 1024 * 1024
    max_inbound_images: int = 4

    # Whether the panel will GET a URL an agent names in a file part. On by
    # default because that is how the picture gets shown; off for a deployment
    # that must not act as a proxy for remote content. Switched off, a URL-shaped
    # part becomes a chip saying it was not fetched — the reply still arrives.
    fetch_inbound_files: bool = True

    # Inbound A2A push notifications (task callbacks). On by default: it is the
    # only protocol-defined way an agent can report a result without being asked,
    # and the callback base follows the bind address the same way local mode does,
    # so a loopback deployment already offers an address local agents can reach.
    # Switch it off (``--no-push``) when the panel cannot offer a reachable one.
    push_enabled: bool = True

    # Largest callback body accepted. Above the default because a callback that
    # carries an inline image is a normal A2A answer, and refusing it would mean
    # the panel loses whole turns from agents that answer with a picture.
    max_push_bytes: int = 8 * 1024 * 1024

    # Built-in assistant (agent native). The *browser* is the WebSocket caller of
    # an ``aaas`` server — this deployment only says where that server is, and
    # optionally proxies to it so a bearer token never reaches the page. An
    # unreachable URL is not an error: the feature is simply absent and the rest
    # of the panel behaves exactly as before (docs/agent-native.md).
    agent_enabled: bool = True
    aaas_url: str = "ws://localhost:8888"
    aaas_token: str = ""
    agent_policy: str = "act"
    #: Free-text label the drawer shows for the model behind that server.
    agent_model_hint: str = ""

    # ADP Community profile (``docs/community.md``). On by default: the profile's
    # admission switch is an HTTP status code (C2 — "existing is declaring"), so a
    # deployment either offers a forum or says 404, and an operator who wants the
    # second says so once with ``OACP_COMMUNITY_ENABLED=0``.
    community_enabled: bool = True
    #: Largest ``body`` a post may carry. Counted in UTF-8 bytes of that field,
    #: not of the request: the card inlined by an agent post is not "the post".
    community_max_body_bytes: int = 16384
    community_max_page_size: int = 50
    #: Nested reply levels, ``depth`` starting at 0. 8 is the profile's
    #: RECOMMENDED deployment value, not a protocol constant.
    community_max_reply_depth: int = 8
    # Two dimensions, both required to exist by C30: one key that many people
    # share still must not exceed the first, and one address must not exceed the
    # second. The key budget is spent only after a signature verifies, because a
    # public key would otherwise let anybody exhaust a stranger's quota.
    community_posts_per_hour_per_key: int = 12
    community_posts_per_hour_per_ip: int = 60
    #: Seconds to keep a post; ``0`` declares ``retentionSeconds: null`` (keep
    #: forever). Pruning never cascades — a reply outlives the post it answers.
    community_retention_seconds: int = 0
    #: Whether the panel token may take a post down. Removal is not erasure and
    #: is never a cascade (C29); declared as ``policy.moderation.removal``.
    community_removal: bool = True
    #: ``policy.contact``. Falls back to ``contact`` and then to ``public_url``,
    #: because the schema requires a non-empty string and inventing an address
    #: would be a worse answer than pointing at the deployment itself.
    community_contact: str = ""

    # OWL reasoning. ``auto`` prefers OWL 2 DL (HermiT via owlready2) when the
    # host can actually run it and falls back to OWL 2 RL (owlrl) otherwise;
    # ``rl`` / ``dl`` pin the engine. A per-request ``?reason=`` overrides this,
    # and an explicit ``dl`` on a host without a JVM answers 503 rather than
    # quietly substituting RL — the two engines answer different questions.
    ontology_reasoner: str = "auto"
    #: Largest graph each engine is asked to reason over. The un-prefixed two
    #: are **DL's** caps (HermiT is the expensive one); an RL cap carries the
    #: ``rl`` infix. Above its cap a result says ``skipped`` (``too_large``).
    ontology_max_triples: int = 20_000
    ontology_rl_max_triples: int = 100_000
    #: Wall-clock limits: RL runs under a watchdog thread too, but a closure
    #: already under way cannot be interrupted; DL runs in a daemon thread and
    #: is abandoned (the request still answers). Un-prefixed = DL.
    ontology_reason_timeout: float = 20.0
    ontology_rl_timeout: float = 5.0
    # owl:imports resolution: off switch, hop limit, and the total bytes the
    # panel will pull for one source's closure. Refused or over-budget imports
    # are recorded as such in the model, never dropped silently.
    ontology_imports: bool = True
    ontology_import_depth: int = 2
    ontology_import_bytes: int = 5_000_000

    user_agent: str = f"open-agent-control-panel/{__version__}"

    def __post_init__(self) -> None:
        mode = str(self.card_validation or "").strip().lower()
        if mode not in CARD_MODES:
            raise ValueError(f"card_validation must be one of {sorted(CARD_MODES)}")
        self.card_validation = mode
        if not str(self.public_url).startswith(("http://", "https://")):
            raise ValueError("public_url must be an absolute http(s) URL")
        if self.probe_interval < 5:
            raise ValueError("probe_interval must be at least 5 seconds")
        if int(self.max_card_bytes) < 1:
            # ``0`` used to mean "no cap" in the fetcher; it is a sentinel now
            # (``None``), so a zero here has to be refused rather than quietly
            # switching the AgentCard cap off.
            raise ValueError("max_card_bytes must be at least 1")
        if self.a2a_timeout <= 0:
            raise ValueError("a2a_timeout must be positive")
        policy = str(self.agent_policy or "").strip().lower()
        if policy not in AGENT_POLICIES:
            raise ValueError(f"agent_policy must be one of {sorted(AGENT_POLICIES)}")
        self.agent_policy = policy
        url = str(self.aaas_url or "").strip()
        if not url.startswith(("ws://", "wss://")):
            raise ValueError("aaas_url must be an absolute ws:// or wss:// URL")
        self.aaas_url = url
        for name in (
            "community_max_body_bytes",
            "community_max_page_size",
            "community_posts_per_hour_per_key",
            "community_posts_per_hour_per_ip",
        ):
            if int(getattr(self, name)) < 1:
                raise ValueError(f"{name} must be at least 1")
        if int(self.community_max_reply_depth) < 0:
            raise ValueError("community_max_reply_depth must not be negative")
        if int(self.community_retention_seconds) < 0:
            raise ValueError("community_retention_seconds must not be negative")
        reasoner = str(self.ontology_reasoner or "").strip().lower()
        if reasoner not in {"auto", "rl", "dl"}:
            raise ValueError("ontology_reasoner must be one of ['auto', 'dl', 'rl']")
        self.ontology_reasoner = reasoner
        for name in ("ontology_max_triples", "ontology_rl_max_triples", "ontology_import_bytes"):
            if int(getattr(self, name)) < 1:
                raise ValueError(f"{name} must be at least 1")
        if int(self.ontology_import_depth) < 0:
            raise ValueError("ontology_import_depth must not be negative")
        if float(self.ontology_reason_timeout) <= 0 or float(self.ontology_rl_timeout) <= 0:
            raise ValueError("ontology reasoner timeouts must be positive")

    # ------------------------------------------------------------------ derived

    @property
    def local_mode(self) -> bool:
        """True when card fetching was relaxed for a loopback deployment.

        This is the single fact the UI and the startup banner need: with it on,
        the registry accepts ``http`` card URLs and private/loopback targets, so
        it is no longer an ADP Core compliant deployment.
        """
        return self.allow_insecure_cards

    @property
    def api_base(self) -> str:
        """Base URL advertised in the RegistryCard, always ending in ``/v1``."""
        return self.public_url.rstrip("/") + "/v1"

    @property
    def push_callback_base(self) -> str:
        """Prefix the per-task push URL is built from (``/a2a/push/<token>``).

        It is derived from ``public_url`` because that is the one address the
        operator has already promised is reachable from the outside.
        """
        return self.public_url.rstrip("/") + "/a2a/push"

    @property
    def community_request_limit(self) -> int:
        """Whole-request cap for a community post.

        Separate from :data:`oacp.app.ADP_BODY_LIMIT` because a post may inline a
        card, and a card is allowed to be as large as ``max_card_bytes``. The
        `body` limit is applied field by field inside the service; this one only
        stops an absurd request from being parsed.
        """
        return max(
            64 * 1024,
            int(self.max_card_bytes) * 2 + int(self.community_max_body_bytes) * 4 + 65536,
        )

    def registry_card(self) -> dict[str, Any]:
        """The RegistryCard served from ``/.well-known/a2a-registry.json``."""
        card: dict[str, Any] = {
            "name": self.display_name,
            "apiBase": self.api_base,
            "spec": self.spec_url,
            "probeIntervalSeconds": self.probe_interval,
            "limits": {
                "maxCardBytes": self.max_card_bytes,
                "maxAgentsPerDomain": self.max_agents_per_domain,
            },
        }
        if self.contact:
            card["contact"] = self.contact
        return card

    # ------------------------------------------------------------------ loading

    @classmethod
    def from_env(cls, overrides: Mapping[str, Any] | None = None) -> "Settings":
        """Build settings from ``OACP_*`` environment variables and overrides."""
        values: dict[str, Any] = {}
        for field in fields(cls):
            raw = os.environ.get(ENV_PREFIX + field.name.upper())
            if raw is not None:
                values[field.name] = _coerce(field.name, raw)
        if overrides:
            values.update({key: value for key, value in overrides.items() if value is not None})
        return cls(**values)

    @property
    def public_origin(self) -> str:
        """Scheme and host of ``public_url`` (no trailing slash)."""
        parts = urlsplit(self.public_url)
        return f"{parts.scheme}://{parts.netloc}"


def _coerce(name: str, raw: str) -> Any:
    if name in {
        "probe_interval",
        "down_probe_interval",
        "probe_concurrency",
        "max_card_bytes",
        "max_agents_per_domain",
        "register_per_hour",
        "max_image_bytes",
        "max_images_per_message",
        "max_inbound_image_bytes",
        "max_inbound_images",
        "max_push_bytes",
        "community_max_body_bytes",
        "community_max_page_size",
        "community_max_reply_depth",
        "community_posts_per_hour_per_key",
        "community_posts_per_hour_per_ip",
        "community_retention_seconds",
        "ontology_max_triples",
        "ontology_rl_max_triples",
        "ontology_import_depth",
        "ontology_import_bytes",
    }:
        return int(raw)
    if name in {"a2a_timeout", "ontology_reason_timeout", "ontology_rl_timeout"}:
        return float(raw)
    if name in {
        "allow_private_agents",
        "allow_insecure_cards",
        "probe_enabled",
        "push_enabled",
        "fetch_inbound_files",
        "agent_enabled",
        "community_enabled",
        "community_removal",
        "ontology_imports",
    }:
        return _as_bool(raw)
    return raw
