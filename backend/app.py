"""
FastAPI application factory.

Serves the JSON API and the WebSocket stream. If the frontend has been built
(`frontend/dist`), it is served from the same origin too, so a production run
is a single process on a single port.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api import (
    ai_routes, autonomy_routes, business_routes, camera_routes, config_routes, core_routes, skills_routes, mcp_routes, document_routes,
    email_routes, setup_routes, countdown_routes, everyday_routes, reminder_routes, discord_routes, checklist_routes, custom_page_routes, self_routes, leaving_routes, models3d_routes, assist_routes,
    data_routes, security_routes, remote_routes, directions_routes, device_routes,
    dev_routes, intelligence_routes, os_routes, personal_routes, twin_routes, reliability_routes, command_routes,
    work_routes, assistant_routes, about_routes, stage_routes, widget_routes, wake_up_routes, tv_routes, globe_routes, taskboard_routes, addon_routes, song_routes, video_routes,
    upkeep_routes, smart_plug_routes,
)
from . import __version__
from .api.deps import SESSION_COOKIE
from .config import settings
from .container import container
from .core.logs import setup_logging

logger = logging.getLogger("orion.app")

FRONTEND_DIST = settings.ROOT / "frontend" / "dist"


def quiet_dropped_connections(loop) -> None:
    """A phone or browser that drops its connection part-way is normal (a phone on the move does it
    all day), but on Windows asyncio reports each one as an error -- "Exception in callback
    _ProactorBasePipeTransport._call_connection_lost" with WinError 10054 -- which filled the log and
    showed up in "check yourself" as errors. Those go to the debug log; anything else is untouched."""
    before = loop.get_exception_handler()

    def handle(loop, context):
        exc = context.get("exception")
        where = f"{context.get('message', '')} {context.get('handle', '')!r}"
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError)) and "_call_connection_lost" in where:
            logger.debug("a client dropped its connection: %s", exc)
            return
        if before is not None:
            before(loop, context)
        else:
            loop.default_exception_handler(context)

    loop.set_exception_handler(handle)


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging(settings.LOG_LEVEL, settings.DATA_DIR / "logs")
    import asyncio

    quiet_dropped_connections(asyncio.get_running_loop())
    # Plain ASCII: the Windows console is cp1252 by default and mangles the rest.
    logger.info("=" * 62)
    logger.info("  O R I O N   -   personal AI command centre")
    logger.info("=" * 62)
    try:
        await container.start()
    except Exception:
        logger.exception("startup failed")
        raise
    try:
        yield
    finally:
        await container.stop()


def create_app() -> FastAPI:
    app = FastAPI(
        title="ORION",
        description="Local-first personal AI command centre.",
        version=__version__,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Orion-Token"],
    )

    # ------------------------------------------------------------------
    @app.middleware("http")
    async def note_origin(request: Request, call_next):
        """Where every API request comes from (2.0 stage 8): the PC itself, a paired device (its
        token), or some other device. Anything it leads to -- a tool, a task, a schedule -- is
        judged against that device's switches (security/device_permissions.py)."""
        if request.url.path.startswith("/api/"):
            from .security.context import set_origin

            local = security_routes.at_the_pc(request)
            device = None
            if not local:
                devices = container.get("devices")
                if devices is not None and hasattr(devices, "lookup"):
                    from .remote.devices import COOKIE
                    from .remote.devices import token_of as _devices_token_of

                    token = _devices_token_of(request)
                    try:
                        device = await devices.lookup(token) if token else None
                    except Exception:
                        logger.debug("device lookup failed", exc_info=True)
            client = request.client.host if request.client else "unknown"
            set_origin(local=local, device=(device or {}).get("id") or ("" if local else f"ip:{client}"),
                       authorized=device, screen=(request.headers.get("x-orion-screen") or request.headers.get("x-jarvis-screen", "")))
        return await call_next(request)

    # ------------------------------------------------------------------
    @app.middleware("http")
    async def attach_auto_session(request: Request, call_next):
        """In local auth mode a loopback request without a token is issued one.
        Hand it back so the browser can reuse it instead of minting a new
        session on every single request."""
        response = await call_next(request)
        token = getattr(request.state, "issued_token", None)
        if token:
            response.set_cookie(
                SESSION_COOKIE, token, httponly=True, samesite="lax",
                max_age=settings.SESSION_HOURS * 3600,
            )
            response.headers["X-Orion-Token"] = token
        return response

    # ------------------------------------------------------------------
    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        logger.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content={"detail": f"{type(exc).__name__}: {exc}", "path": request.url.path},
        )

    # ------------------------------------------------------------------
    for module in (core_routes, ai_routes, work_routes, data_routes, config_routes,
                   intelligence_routes, os_routes, dev_routes,
                   personal_routes, business_routes, autonomy_routes, skills_routes, mcp_routes, document_routes,
                   email_routes, setup_routes, countdown_routes, everyday_routes, reminder_routes, discord_routes, checklist_routes, custom_page_routes, self_routes, leaving_routes, models3d_routes, assist_routes,
                   security_routes, remote_routes, directions_routes, device_routes, twin_routes,
                   reliability_routes, command_routes, assistant_routes, about_routes, camera_routes, stage_routes, widget_routes, wake_up_routes, tv_routes, globe_routes, taskboard_routes, addon_routes, song_routes, video_routes,
                   upkeep_routes, smart_plug_routes):
        app.include_router(module.router, prefix="/api")

    # ------------------------------------------------------------------
    if FRONTEND_DIST.exists():
        # Page never cached, hashed assets cached for good, nothing served
        # from outside the built interface: see api/frontend_files.py.
        from .api.frontend_files import mount_interface

        mount_interface(app, FRONTEND_DIST)

        logger.info("serving the built frontend from %s", FRONTEND_DIST)
    else:
        @app.get("/", include_in_schema=False)
        async def root():
            return {
                "service": "ORION backend",
                "status": "online" if container.started else "starting",
                "ui": f"http://localhost:{settings.FRONTEND_PORT}",
                "docs": "/api/docs",
                "note": "The frontend dev server runs separately on port "
                        f"{settings.FRONTEND_PORT}. Run `npm run dev` in frontend/, "
                        "or `npm run build` to have this server host it.",
            }

    return app


app = create_app()
