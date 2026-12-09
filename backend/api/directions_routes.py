"""Directions for the phone's navigation view (services/directions.py).

Positions and place names travel in POST bodies, never in the address, so
they can't end up in a log of requested URLs.
"""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Body, Depends, HTTPException

from ..container import container
from ..services import directions as dirs
from .deps import current_user

router = APIRouter()


def _service() -> dirs.DirectionsService:
    return container.get("directions") or dirs.shared()


def _allowed() -> None:
    permissions = container.get("permissions")
    if permissions is not None and not permissions.allowed("web.fetch"):
        raise HTTPException(status_code=403, detail="Directions use OpenStreetMap's servers, and “Open web pages” "
                                                    "is switched off in Settings › Permissions.")


@router.get("/directions/config")
async def config(_user=Depends(current_user)) -> Dict[str, Any]:
    return dirs.DirectionsService.config()


@router.get("/directions/places")
async def places(_user=Depends(current_user)) -> Dict[str, Any]:
    """Saved places (home, work, …) for the Directions form's quick buttons."""
    saved = getattr(_service(), "saved", None)
    return {"places": await saved.listed() if saved is not None else []}


@router.post("/directions/search")
async def search(body: Dict[str, Any] = Body(...), _user=Depends(current_user)) -> Dict[str, Any]:
    _allowed()
    near = dirs.point_of(body.get("near"))
    try:
        places = await _service().search(str(body.get("query") or ""), near=near, limit=int(body.get("limit") or 5))
    except (dirs.DirectionsError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"places": places}


@router.post("/directions/route")
async def route(body: Dict[str, Any] = Body(...), _user=Depends(current_user)) -> Dict[str, Any]:
    """{"start": {"lat", "lon"} or {"query"}, "end": the same} -> the route and every turn."""
    _allowed()
    try:
        return await _service().directions(body.get("start"), body.get("end"))
    except dirs.DirectionsError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
