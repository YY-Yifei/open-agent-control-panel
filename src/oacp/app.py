"""Application factory: wiring, static UI, error mapping and the probe loop."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, api, adp
from .adp.fetcher import GuardedFetcher
from .adp.probe import ProbeLoop
from .adp.routes import router as adp_router
from .adp.service import RegistryError, RegistryService
from .a2a.client import A2AClient
from . import assistant
from .channels.dingtalk import DingTalkChannel
from .channels.router import router as dingtalk_router
from .channels.store import DingTalkStore, path_for
from .community.panel_routes import router as community_panel_router
from .community.routes import router as community_router
from .community.service import CommunityError, CommunityService
from .config import Settings
from .db import Database
from .errors import PanelError, normalize_lang
from .ontology.service import OntologyService
from .push import router as push_router
from .sessions import SessionService
from .tasks import TaskService

log = logging.getLogger(__name__)

WEB_DIR = Path(__file__).parent / "web"
PAGES_DIR = Path(__file__).parent / "pages"

#: Cap on a panel JSON request body. Generous for the supported shape (four 5 MB
#: images are ~27 MB once base64-encoded) and small enough that parsing it is not
#: a hazard. The panel token protects the endpoint, and it is unset by default.
PANEL_BODY_LIMIT = 64 * 1024 * 1024

#: Cap on an ADP request body, which is always a few hundred bytes
#: (`{"url": ...}` on an unauthenticated route). Sharing the panel's
#: image-derived cap would let anybody make the registry parse tens of MB.
ADP_BODY_LIMIT = 1024 * 1024


class _BodyTooLarge(BaseException):
    """Raised from the wrapped receive once the body passes the cap.

    Deliberately a ``BaseException``: FastAPI wraps body parsing in
    ``except Exception`` and re-raises a generic 400 ("There was an error parsing
    the body"), which would hide the panel's own 413 from the client entirely —
    the cap would still work, but a caller could never tell why.
    """


def _body_limit(settings: Settings) -> int:
    """The request cap, never tighter than the deployment's own image budget.

    A deployment that raises ``max_image_bytes`` / ``max_images_per_message`` must
    not end up with a cap that rejects a message the service would accept.
    """
    wanted = int(settings.max_image_bytes * 4 / 3) * max(1, settings.max_images_per_message)
    return max(PANEL_BODY_LIMIT, wanted + (1 << 20))


async def _too_large(scope: Any, receive: Any, send: Any, limit: int) -> None:
    """Answer an oversized body in the contract of the surface it arrived on.

    `/api/panel` gets the panel's error shape and the caller's language, like
    every other panel error (`detail` + `code`), so the UI can show it instead
    of falling back to its generic message. `/v1` gets the ADP shape in English
    (`code` + `message`, exactly what `RegistryError.body()` renders): a
    localized panel body on the published contract is the kind of leak the
    "ADP keeps its own shape" comment above is there to prevent.
    """
    path = str(scope.get("path", ""))
    if path.startswith("/v1/community/"):
        # The community profile names this one itself (`profile.md` §2), so the
        # middleware answers with its code rather than the Core surface's.
        response = JSONResponse(
            {"code": "BODY_TOO_LARGE", "message": f"request body exceeds {limit} bytes"},
            status_code=413,
        )
        await response(scope, receive, send)
        return
    if path.startswith("/v1/"):
        # The spec names no code for an oversized body, so this follows the
        # upper-snake spelling of the ones it does name (BAD_URL, URL_TAKEN).
        response = JSONResponse(
            {"code": "PAYLOAD_TOO_LARGE", "message": f"request body exceeds {limit} bytes"},
            status_code=413,
        )
        await response(scope, receive, send)
        return
    headers = {key.lower(): value for key, value in scope.get("headers") or []}
    lang = normalize_lang(headers.get(b"accept-language", b"").decode("latin-1"))
    error = PanelError("payload_too_large", status=413, max=f"{limit / (1024 * 1024):.0f}")
    response = JSONResponse(error.payload(lang), status_code=error.status)
    await response(scope, receive, send)


class _BodyLimit:
    """Refuse an oversized panel body *before* FastAPI parses it.

    Without this, per-image limits do not bound memory: the body is parsed into
    Python strings first and only then checked, so `max_images_per_message *
    max_image_bytes` worth of base64 (or any lie about it) is materialized. The
    declared Content-Length is checked first, and the running total is counted as
    well, because the header is optional and a sender may understate it.
    """

    def __init__(self, app: Any, limit: int, community_limit: int | None = None) -> None:
        # ``community_limit`` defaults to the panel's own cap: the class is called
        # positionally in place, and a third required argument would be a change
        # nobody asked for. A deployment that has the community face passes it.
        self.app = app
        self.limit = int(limit)
        self.community_limit = int(limit if community_limit is None else community_limit)

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        # The panel API and the public ADP registration route both take a JSON
        # body. Push keeps its own, tighter cap inside its handler.
        path = str(scope.get("path", ""))
        if scope.get("type") != "http" or not path.startswith(("/api/panel", "/v1/")):
            await self.app(scope, receive, send)
            return

        if path.startswith("/v1/community/"):
            # A community post may inline a whole card (C10), so its cap is the
            # body budget plus a card's worth — not the few hundred bytes a Core
            # request needs.
            limit = self.community_limit
        elif path.startswith("/v1/"):
            limit = ADP_BODY_LIMIT
        else:
            limit = self.limit

        headers = {key.lower(): value for key, value in scope.get("headers") or []}
        declared = headers.get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await _too_large(scope, receive, send, limit)
            return

        seen = 0

        async def _limited() -> Any:
            nonlocal seen
            message = await receive()
            if message.get("type") == "http.request":
                seen += len(message.get("body") or b"")
                if seen > limit:
                    raise _BodyTooLarge
            return message

        try:
            await self.app(scope, _limited, send)
        except _BodyTooLarge:
            await _too_large(scope, receive, send, limit)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI application.

    The panel owns five stateful things: the database, the registry service, the
    A2A client, the task ledger and the conversations built on top of it. They are
    constructed here and hung off ``app.state`` so tests (and embedders) can reach
    them without globals.
    """
    settings = settings or Settings.from_env()

    database = Database(settings.db_path)
    database.init()
    registry = RegistryService(database, settings)
    a2a_client = A2AClient(
        allow_private=settings.allow_private_agents,
        timeout=settings.a2a_timeout,
        user_agent=settings.user_agent,
    )
    tasks = TaskService(database, registry, a2a_client, settings)
    # A separate fetcher from the registry's, with two differences that matter:
    # it fetches bytes rather than JSON, and it is capped by the *inbound image*
    # limit. It keeps every guard the card fetcher has — public addresses only,
    # DNS pinned after validation, redirects re-checked hop by hop, body capped
    # while streaming — because a URL named by an agent is a URL named by a
    # stranger, registration or not.
    media_fetcher: GuardedFetcher | None = None
    if settings.fetch_inbound_files:
        media_fetcher = GuardedFetcher(
            max_bytes=settings.max_inbound_image_bytes,
            connect_timeout=min(5.0, settings.a2a_timeout),
            total_timeout=min(10.0, settings.a2a_timeout),
            user_agent=settings.user_agent,
            allow_private=settings.allow_private_agents,
            # Bytes, not JSON: a server that content-negotiates must not answer 406.
            accept="*/*",
        )
    sessions = SessionService(database, registry, tasks, settings, fetcher=media_fetcher)
    # Ontology sources come from the stored card and are fetched on demand, so
    # this service holds no background work: the first reader triggers the fetch.
    ontology = OntologyService(database, registry, settings)
    # The community face owns its own tables and touches nothing the registry
    # owns (C35–C37). It is built whether or not it is switched on: the tables are
    # idempotent, and the switch is a single HTTP status code, not a schema.
    community = CommunityService(settings, database)
    # The DingTalk channel is one long-lived connection, not a request handler:
    # it is built here and started in the lifespan below, and its settings live
    # in a file beside the database (see ``oacp.channels.store``).
    dingtalk_store = DingTalkStore(path_for(settings.db_path))
    dingtalk = DingTalkChannel(
        dingtalk_store,
        registry,
        sessions,
        user_agent=settings.user_agent,
        # The address the drawer already uses: one assistant, two callers. A
        # deployment that switched the assistant off (``--no-agent``) has no link,
        # and then the channel offers no entry for it at all.
        assistant_link=(
            assistant.Link(url=settings.aaas_url, token=settings.aaas_token)
            if settings.agent_enabled
            else None
        ),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        loop: ProbeLoop | None = None
        if settings.probe_enabled:
            loop = ProbeLoop(
                registry,
                concurrency=settings.probe_concurrency,
            )
            loop.start()
        app.state.probe_loop = loop
        # A channel that was left enabled starts with the panel: nobody wants to
        # remember to switch it on again the next morning.
        # A channel that cannot start must not stop the panel from booting: by
        # this line the probe loop is already running, and letting this raise would
        # skip the teardown in `finally`.
        try:
            dingtalk.apply(dingtalk_store.get())
        except Exception:  # noqa: BLE001 - a channel is not worth the whole panel
            log.exception("the DingTalk channel could not start; the panel continues without it")
        try:
            yield
        finally:
            # stop() joins threads (up to a few seconds); keep that wait off the
            # event loop, which is still finishing other work at shutdown.
            await asyncio.to_thread(dingtalk.stop)
            if loop is not None:
                loop.stop()

    app = FastAPI(
        title=settings.display_name,
        version=__version__,
        description=(
            "A registry and control plane for A2A agents. "
            "Implements the A2A Discover Protocol (ADP) Core operations."
        ),
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    app.state.settings = settings
    app.state.db = database
    app.state.registry = registry
    app.state.tasks = tasks
    app.state.sessions = sessions
    app.state.dingtalk_store = dingtalk_store
    app.state.dingtalk = dingtalk
    app.state.a2a = a2a_client
    app.state.media_fetcher = media_fetcher
    app.state.ontology = ontology
    app.state.community = community
    app.add_middleware(
        _BodyLimit,
        limit=_body_limit(settings),
        community_limit=settings.community_request_limit,
    )

    app.include_router(adp_router)
    # The community profile is reached by outside agents holding nothing but a
    # key, so it must be mounted *before* the panel-token gate below: behind it,
    # every stranger would get 401 and the profile would look present but be
    # unusable. Its own gate is the signature the service verifies (C31).
    app.include_router(community_router)
    app.include_router(community_panel_router, dependencies=[Depends(api.require_panel_token)])
    # Agents call this one, so it carries its own per-task token instead of the
    # panel token, and it is mounted before the protected surface on purpose.
    app.include_router(push_router)
    app.include_router(api.router, dependencies=[Depends(api.require_panel_token)])
    # Settings for the inbound IM channels. Same panel-token gate: these hold a
    # credential, and the browser already carries the token.
    app.include_router(dingtalk_router, dependencies=[Depends(api.require_panel_token)])
    # The assistant's socket carries its own gate (same-origin, plus the panel
    # token in the query when one is set): a browser cannot send headers on a
    # WebSocket handshake, and the Request-based dependency above cannot run
    # on a socket route at all.
    app.include_router(api.agent_ws_router)

    @app.exception_handler(RegistryError)
    async def _registry_error(_request: Request, exc: RegistryError) -> JSONResponse:
        return JSONResponse(exc.body(), status_code=exc.status, headers=exc.headers)

    @app.exception_handler(CommunityError)
    async def _community_error(_request: Request, exc: CommunityError) -> JSONResponse:
        """One shape for the whole community surface: ``{code, message}`` in English."""
        return JSONResponse(exc.body(), status_code=exc.status)

    @app.exception_handler(PanelError)
    async def _panel_error(request: Request, exc: PanelError) -> JSONResponse:
        """Render a panel error in the caller's language (Chinese by default).

        The ADP surface above keeps its contract shape and English messages; the
        panel's own endpoints answer in the language the UI is showing, which is
        what ``Accept-Language`` carries. The stable ``code`` rides along so
        nothing has to match on prose.
        """
        lang = normalize_lang(request.headers.get("accept-language"))
        return JSONResponse(exc.payload(lang), status_code=exc.status, headers=exc.headers)

    @app.get("/healthz", tags=["ops"])
    def healthz() -> dict[str, str]:
        """Liveness probe."""
        return {"status": "ok", "version": __version__}

    if WEB_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(WEB_DIR / "index.html")

        @app.get("/favicon.svg", include_in_schema=False)
        def favicon() -> FileResponse:
            return FileResponse(WEB_DIR / "favicon.svg", media_type="image/svg+xml")

        # The page is the door to the profile, so it follows the profile itself:
        # where there is no community there is no page either (C2 — a deployment
        # that answers 404 "has no community and is not lying about it"). Serving
        # the page while the API answers 404 would be the worst of both: a person
        # meets an editor, writes a post, and only at send time learns the room
        # does not exist.
        #
        # The document lives in `pages/`, *outside* the static root, because the
        # mount above hands out everything under `web/` — including
        # `/static//community.html`, which `StaticFiles` normalises and serves no
        # matter what an exact-path guard in front of it says. Keeping the file
        # out of reach is the only spelling-proof way to withhold it; the page's
        # own assets are absolute `/static/…` URLs, so it works from anywhere.
        # The route is registered unconditionally so that *both* answers can carry
        # `no-store`. This URL's meaning flips with the flag, so a 404 cached while
        # the profile was off would keep the page shut after it was switched on —
        # exactly as a 200 cached before it was turned off would keep a dead page
        # alive. FastAPI's default 404 carries no cache headers, so "register the
        # route only when enabled" would leave that whole direction unmitigated.
        _no_store = {"cache-control": "no-store"}

        @app.get("/community", include_in_schema=False)
        # `Response` 而不是两个具体类的联合：FastAPI 会把返回注解当
        # response_model 解析，而 `JSONResponse | FileResponse` 不是合法
        # Pydantic 字段 —— 构造 app 时就抛 FastAPIError。
        def community_page() -> Response:
            """The community page: a document of its own, next to the chat.

            A page rather than a route inside ``app.js`` because it shares nothing
            with the chat but a stylesheet — no agent, no session, no polling. The
            point of a separate door is that this public, unauthenticated surface
            cannot break the one that holds the operator's conversations.
            """
            if not community.enabled:
                return JSONResponse({"detail": "Not Found"}, status_code=404, headers=_no_store)
            return FileResponse(PAGES_DIR / "community.html", headers=_no_store)

        @app.get("/ontology", include_in_schema=False)
        def ontology_page() -> FileResponse:
            """The ontology map: a document of its own, opened in a new tab.

            The text viewer stays where it is (the modal in ``app.js``); this page
            draws the same model as a graph. It holds no data of its own: the agent
            id rides in the query string and the model comes from the panel API,
            which keeps its own token gate.
            """
            return FileResponse(PAGES_DIR / "ontology.html")

    log.info("panel ready: %s (api base %s)", settings.display_name, settings.api_base)
    return app
