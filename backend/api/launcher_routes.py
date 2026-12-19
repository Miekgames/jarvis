"""JARVIS.exe and "wake up, Jarvis" (2.4): services/launcher.py."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user
from .security_routes import at_the_pc

router = APIRouter()


class LauncherChange(BaseModel):
    wake_launch: Optional[bool] = None
    window: Optional[str] = None


class ShowRequest(BaseModel):
    source: str = "exe"


def _launcher() -> Any:
    launcher = container.get("launcher")
    if launcher is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    return launcher


@router.get("/launcher", tags=["system"])
async def launcher_status(user: Dict[str, Any] = Depends(current_user)):
    return await _launcher().status()


@router.post("/launcher", tags=["system"])
async def launcher_change(payload: LauncherChange, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _launcher().change(wake_launch=payload.wake_launch, window=payload.window)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/launcher/show", tags=["system"])
async def launcher_show(payload: ShowRequest, request: Request):
    """Wake JARVIS and put it on this PC's screen. JARVIS.exe has no session, so instead of one it has to be a
    program on this PC: not a proxy, and not a web page (a page can't send this header without being allowed to)."""
    if not at_the_pc(request) or request.headers.get("x-jarvis-launcher") != "1":
        raise HTTPException(403, "Only JARVIS.exe on this PC can do this.")
    return await _launcher().show("voice" if payload.source == "voice" else "exe")
