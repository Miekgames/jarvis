"""Auth, status, activity, audit and websocket routes."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, WebSocket
from pydantic import BaseModel

from ..container import container
from ..core.events import bus
from ..core.security import AuthError
from ..core.ws import hub
from .deps import SESSION_COOKIE, client_ip, current_user, service

router = APIRouter()


# ---------------------------------------------------------------------------
# auth
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    password: str = ""


@router.post("/auth/login", tags=["auth"])
async def login(payload: LoginRequest, request: Request, response: Response):
    auth = container.get("auth")
    try:
        token = await auth.login(
            payload.password, ip=client_ip(request), client=request.headers.get("user-agent", "")
        )
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    response.set_cookie(
        SESSION_COOKIE, token, httponly=True, samesite="lax",
        max_age=container.settings.SESSION_HOURS * 3600,
    )
    return {"token": token, "mode": container.settings.AUTH_MODE}


@router.post("/auth/logout", tags=["auth"])
async def logout(request: Request, response: Response, user: Dict[str, Any] = Depends(current_user)):
    await container.get("auth").logout(user["token"], ip=client_ip(request))
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@router.post("/auth/logout-all", tags=["auth"])
async def logout_all(request: Request, user: Dict[str, Any] = Depends(current_user)):
    count = await container.get("auth").logout_all(user["id"], ip=client_ip(request))
    return {"revoked": count}


@router.get("/auth/me", tags=["auth"])
async def me(user: Dict[str, Any] = Depends(current_user)):
    return {
        "user": {k: v for k, v in user.items() if k != "token"},
        "config": container.settings.public_settings(),
    }


@router.get("/auth/sessions", tags=["auth"])
async def sessions(user: Dict[str, Any] = Depends(current_user)):
    records = await container.get("auth").sessions(user["id"])
    return {"sessions": [
        {k: v for k, v in dict(s).items() if k != "token_hash"} for s in records
    ]}


# ---------------------------------------------------------------------------
# status
# ---------------------------------------------------------------------------
@router.get("/status", tags=["system"])
async def status(user: Dict[str, Any] = Depends(current_user)):
    return await container.status()


class ClientError(BaseModel):
    where: str = ""
    message: str = ""
    stack: str = ""
    page: str = ""


_client_errors: Dict[str, float] = {}


@router.post("/client-error", tags=["system"])
async def client_error(payload: ClientError, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A screen that broke on a phone or in the browser (ErrorBoundary.tsx), written to the log so it can be found
    afterwards. The same error is logged at most once a minute."""
    import logging
    import time

    key = f"{payload.where}|{payload.message}"[:300]
    now = time.monotonic()
    if now - _client_errors.get(key, -1e9) < 60:
        return {"ok": True}
    if len(_client_errors) > 200:
        _client_errors.clear()
    _client_errors[key] = now
    stack = " | ".join(line.strip() for line in payload.stack.splitlines()[:8] if line.strip())
    logging.getLogger("orion.client").warning(
        "a screen broke: %s: %s (page %s, from %s) %s", " ".join(payload.where.split())[:60] or "?",
        " ".join(payload.message.split())[:300], " ".join(payload.page.split())[:60] or "?", client_ip(request),
        stack[:900])
    return {"ok": True}


@router.get("/health", tags=["system"])
async def health_public():
    """Unauthenticated liveness probe -- deliberately reveals nothing beyond
    whether the process is up."""
    return {"ok": container.started, "service": "orion"}


@router.get("/health/full", tags=["system"])
async def health_full(user: Dict[str, Any] = Depends(current_user)):
    return await container.get("health").full_check()


@router.get("/boot", tags=["system"])
async def boot_sequence():
    return {"steps": container.boot_log, "online": container.started}


# ---------------------------------------------------------------------------
# activity & audit
# ---------------------------------------------------------------------------
@router.get("/activity", tags=["system"])
async def activity(
    limit: int = Query(100, le=1000),
    level: Optional[str] = None,
    source: Optional[str] = None,
    search: Optional[str] = None,
    user: Dict[str, Any] = Depends(current_user),
):
    entries = await container.get("activity").recent(limit, level, source, search)
    return {"activity": entries}


@router.delete("/activity", tags=["system"])
async def clear_activity(user: Dict[str, Any] = Depends(current_user)):
    removed = await container.get("activity").purge()
    await container.get("audit").record("data.deleted", subject="activity_log", detail={"rows": removed})
    return {"removed": removed}


@router.get("/audit", tags=["security"])
async def audit_log(
    limit: int = Query(200, le=2000),
    event: Optional[str] = None,
    user: Dict[str, Any] = Depends(current_user),
):
    return {"audit": await container.get("audit").recent(limit, event)}


@router.get("/events/recent", tags=["system"])
async def recent_events(limit: int = Query(100, le=500), user: Dict[str, Any] = Depends(current_user)):
    return {"events": bus.recent(limit)}


# ---------------------------------------------------------------------------
# confirmations
# ---------------------------------------------------------------------------
class ConfirmRequest(BaseModel):
    approved: bool


@router.get("/confirmations", tags=["security"])
async def pending_confirmations(user: Dict[str, Any] = Depends(current_user)):
    return {"pending": await container.get("confirmations").pending()}


@router.get("/confirmations/history", tags=["security"])
async def confirmation_history(limit: int = 50, user: Dict[str, Any] = Depends(current_user)):
    return {"history": await container.get("confirmations").history(limit)}


@router.post("/confirmations/{confirmation_id}", tags=["security"])
async def resolve_confirmation(
    confirmation_id: str, payload: ConfirmRequest, user: Dict[str, Any] = Depends(current_user)
):
    try:
        record = await container.get("confirmations").resolve(confirmation_id, payload.approved)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown confirmation.")
    return record


# ---------------------------------------------------------------------------
# presence / sleep
# ---------------------------------------------------------------------------
class PresenceRequest(BaseModel):
    reason: str = "user"


@router.get("/presence", tags=["presence"])
async def presence_status(user: Dict[str, Any] = Depends(current_user)):
    return await container.get("presence").status()


@router.post("/presence/sleep", tags=["presence"])
async def sleep(payload: PresenceRequest, user: Dict[str, Any] = Depends(current_user)):
    return await container.get("presence").sleep(payload.reason)


@router.post("/presence/wake", tags=["presence"])
async def wake(payload: PresenceRequest, user: Dict[str, Any] = Depends(current_user)):
    return await container.get("presence").wake(payload.reason)


@router.post("/presence/toggle", tags=["presence"])
async def toggle(payload: PresenceRequest, user: Dict[str, Any] = Depends(current_user)):
    return await container.get("presence").toggle(payload.reason)


# ---------------------------------------------------------------------------
# the nightly restart (services/night_restart.py)
# ---------------------------------------------------------------------------
class NightRestartChange(BaseModel):
    on: Optional[bool] = None
    at: Optional[str] = None


@router.get("/night-restart", tags=["presence"])
async def night_restart_status(user: Dict[str, Any] = Depends(current_user)):
    service = container.get("night_restart")
    if service is None:
        raise HTTPException(503, "The nightly restart isn't running.")
    return {**await service.status(), "line": await service.describe()}


@router.put("/night-restart", tags=["presence"])
async def night_restart_change(payload: NightRestartChange, user: Dict[str, Any] = Depends(current_user)):
    service = container.get("night_restart")
    if service is None:
        raise HTTPException(503, "The nightly restart isn't running.")
    permissions = container.get("permissions")
    if payload.on and permissions is not None and not permissions.allowed("system.power"):
        raise HTTPException(403, "Power control is off in Security, so ORION can't restart the PC.")
    try:
        await service.change(on=payload.on, at=payload.at)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {**await service.status(), "line": await service.describe()}


# ---------------------------------------------------------------------------
# websocket
# ---------------------------------------------------------------------------
@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    """Real-time event stream.

    Auth follows the same rules as HTTP: in local mode a loopback connection is
    accepted, otherwise the session is read from the cookie the browser sends
    with the handshake, falling back to ?token=... for non-browser clients.

    The cookie is the important half, and it was missing. Reading only the
    query parameter worked everywhere it was tested -- on this machine, local
    mode accepts loopback before the token is even looked at. The moment the
    same page is opened from a phone, with a password, the handshake carries
    no `token`, this closes with 4401, and the interface loads fully and then
    sits at OFFLINE forever: no streaming replies, no task updates, nothing
    live. A browser cannot attach the query parameter itself, because the
    session cookie is httpOnly and deliberately unreadable from script.

    The query parameter stays for clients that have a token and no cookie jar,
    but it is the fallback: a token in a URL ends up in server logs, proxy
    logs and browser history, and a session token is a password equivalent.
    """
    auth = container.get("auth")
    if auth is None:
        await websocket.close(code=1011)
        return

    token = (websocket.cookies.get(SESSION_COOKIE) or websocket.cookies.get("jarvis_session")
             or websocket.query_params.get("token"))
    ip = websocket.client.host if websocket.client else ""
    user = await auth.resolve(token, ip=ip, client="websocket")
    if user is None:
        await websocket.close(code=4401)
        return

    from ..security.context import clean_screen
    from .security_routes import at_the_pc

    await hub.serve(websocket, user_id=user["id"], here=at_the_pc(websocket),
                    screen=clean_screen(websocket.query_params.get("screen")))
