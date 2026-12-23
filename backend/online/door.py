"""The connector door (3.0): the only part of JARVIS a public link reaches.

A public link (Tailscale Funnel) hands every request to a local address, so to JARVIS's main server it would
look like this PC itself -- which JARVIS trusts. So the link never points at the main server. It points here:
a separate, small server on its own port, in its own thread, that knows nothing of the main app's routes and
trusts nobody for where they come from. What's behind it is added on purpose (the AI-app connector, which asks
whoever knocks to sign in); with nothing added, all it says is that it's a door.

It counts what comes through (shown in Settings -> Online), refuses more than PER_MINUTE requests a minute and
anything bigger than MAX_BODY, and never caches.
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ..core.util import now_iso

logger = logging.getLogger("jarvis.online.door")

MAX_BODY = 1_000_000
PER_MINUTE = 120
START_WAIT_S = 5.0


class Door:
    def __init__(self, port: int, host: str = "127.0.0.1"):
        self.port = int(port)
        self.host = host
        self.requests = 0
        self.refused = 0
        self.last_at = ""
        self._window: List[float] = []
        self._behind: List[str] = []
        self._server: Any = None
        self._thread: Optional[threading.Thread] = None
        self.app = self._make()

    # -- what's behind it ---------------------------------------------------------------------
    def add(self, name: str, attach: Callable[[FastAPI], None]) -> None:
        """Put something behind the door (it attaches its own routes, which must ask for sign-in)."""
        attach(self.app)
        if name not in self._behind:
            self._behind.append(name)

    def behind(self) -> List[str]:
        return list(self._behind)

    def _make(self) -> FastAPI:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        door = self

        @app.middleware("http")
        async def guard(request: Request, call_next):
            door.requests += 1
            door.last_at = now_iso()
            now = time.monotonic()
            door._window = [t for t in door._window if now - t < 60.0]
            if len(door._window) >= PER_MINUTE:
                door.refused += 1
                return JSONResponse({"error": "Too many requests: try again in a minute."}, status_code=429)
            door._window.append(now)
            length = request.headers.get("content-length", "")
            if length.isdigit() and int(length) > MAX_BODY:
                door.refused += 1
                return JSONResponse({"error": "Too large."}, status_code=413)
            response = await call_next(request)
            response.headers["Cache-Control"] = "no-store"
            return response

        @app.get("/")
        async def hello() -> Dict[str, Any]:
            return {"service": "JARVIS connector door", "behind_it": door.behind()}

        return app

    # -- open and shut --------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return bool(self._thread is not None and self._thread.is_alive()
                    and self._server is not None and getattr(self._server, "started", False))

    def start(self) -> bool:
        """Blocking (up to START_WAIT_S): open the door on 127.0.0.1:port. False if it couldn't (port taken)."""
        if self.running:
            return True
        import uvicorn

        config = uvicorn.Config(self.app, host=self.host, port=self.port, log_level="warning", lifespan="off",
                                access_log=False, server_header=False, log_config=None)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, name="jarvis-connector-door", daemon=True)
        self._server, self._thread = server, thread
        thread.start()
        deadline = time.monotonic() + START_WAIT_S
        while time.monotonic() < deadline and thread.is_alive() and not server.started:
            time.sleep(0.05)
        if not self.running:
            logger.warning("the connector door couldn't open on port %s", self.port)
            self.stop()
            return False
        logger.info("the connector door is open on %s:%s", self.host, self.port)
        return True

    def stop(self) -> None:
        """Blocking: shut it (and wait for the thread)."""
        server, thread = self._server, self._thread
        if server is not None:
            server.should_exit = True
        if thread is not None and thread.is_alive():
            thread.join(timeout=START_WAIT_S)
        self._server, self._thread = None, None

    def counts(self) -> Dict[str, Any]:
        return {"open": self.running, "port": self.port, "requests": self.requests, "refused": self.refused,
                "last_at": self.last_at, "behind_it": self.behind()}


__all__ = ["Door", "MAX_BODY", "PER_MINUTE"]
