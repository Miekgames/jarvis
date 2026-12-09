"""The Security Guardian's API: status, what it did, lockdown, unlock (at the PC only)."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()

_PROXY_HEADERS = ("x-forwarded-for", "forwarded", "tailscale-user-login", "x-forwarded-host", "x-real-ip")


class LockdownRequest(BaseModel):
    reason: str = ""


def _guardian():
    guardian = container.get("guardian")
    if guardian is None:
        raise HTTPException(503, "The Security Guardian isn't running.")
    return guardian


def at_the_pc(request: Request) -> bool:
    """Loopback, and not through a proxy (Tailscale's https arrives from 127.0.0.1 too)."""
    from ..core.security import is_loopback

    host = request.client.host if request.client else ""
    return is_loopback(host) and not any(h in request.headers for h in _PROXY_HEADERS)


@router.get("/security/status", tags=["security"])
async def status(user: Dict[str, Any] = Depends(current_user)):
    guardian = _guardian()
    return {**await guardian.status(), "events": await guardian.events(20)}


@router.get("/security/events", tags=["security"])
async def events(limit: int = 50, user: Dict[str, Any] = Depends(current_user)):
    return {"events": await _guardian().events(max(1, min(limit, 500)))}


@router.post("/security/lockdown", tags=["security"])
async def lockdown(payload: LockdownRequest, user: Dict[str, Any] = Depends(current_user)):
    """Always allowed, from any signed-in device."""
    return await _guardian().lockdown(payload.reason or "locked down from the screen", by="owner")


@router.post("/security/unlock", tags=["security"])
async def unlock(request: Request, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _guardian().unlock(by="owner", local=at_the_pc(request))
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
