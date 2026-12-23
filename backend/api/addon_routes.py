"""Self-upgrade (3.0, idea 67): the progress window and the "Built and tested. Not installed yet." card.

The Install button is the owner's own yes, pressed on their screen; it installs only the add-on that was checked
(its fingerprint must match). Building is started by asking JARVIS, which asks first (ai/tools/addon_tools.py)."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class Seen(BaseModel):
    fingerprint: str = ""


def _builder():
    builder = container.get("addon_builder")
    if builder is None:
        raise HTTPException(503, "Building add-ons isn't available.")
    return builder


@router.get("/addons/build", tags=["addons"])
async def build_view(user: Dict[str, Any] = Depends(current_user)):
    return _builder().view()


@router.post("/addons/build/stop", tags=["addons"])
async def build_stop(user: Dict[str, Any] = Depends(current_user)):
    return _builder().stop()


@router.post("/addons/build/install", tags=["addons"])
async def build_install(body: Seen, user: Dict[str, Any] = Depends(current_user)):
    builder = _builder()
    try:
        if (builder.job or {}).get("status") == "kept":
            builder.job["status"] = "ready"
        return await builder.install(body.fingerprint)
    except (ValueError, KeyError) as exc:
        raise HTTPException(409, str(exc))


@router.post("/addons/build/not-now", tags=["addons"])
async def build_not_now(user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _builder().not_now()
    except ValueError as exc:
        raise HTTPException(409, str(exc))


@router.post("/addons/{name}/remove", tags=["addons"])
async def remove(name: str, user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    try:
        return await _builder().remove(name)
    except KeyError:
        raise HTTPException(404, f"There's no add-on called {name}.")
