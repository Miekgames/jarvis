"""God's eye view's data (3.0, idea 56): services/gods_eye.py. Each needs the "open web pages" permission."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class ShipKey(BaseModel):
    key: str = ""


def _eye() -> Any:
    eye = container.get("gods_eye")
    if eye is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    permissions = container.get("permissions")
    if permissions is not None and not permissions.allowed("web.fetch"):
        raise HTTPException(403, "Opening web pages is off in Permissions, so the globe can't fetch anything.")
    return eye


async def _do(work):
    from ..services.gods_eye import GodsEyeError

    try:
        return await work
    except GodsEyeError as exc:
        raise HTTPException(400, str(exc))
    except HTTPException:
        raise
    except Exception as exc:                       # a source down or the internet out: said plainly
        raise HTTPException(502, f"The tracking source didn't answer ({type(exc).__name__}).")


@router.get("/globe", tags=["globe"])
async def globe_status(_user: Dict[str, Any] = Depends(current_user)):
    from ..services.directions import ATTRIBUTION, TILE_URL

    eye = container.get("gods_eye")
    if eye is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    return {**await eye.status(), "tiles": TILE_URL, "map_credit": ATTRIBUTION}


@router.get("/globe/flights", tags=["globe"])
async def globe_flights(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180),
                        radius: int = Query(250, ge=10, le=250), _user: Dict[str, Any] = Depends(current_user)):
    return await _do(_eye().flights(lat, lon, radius))


@router.get("/globe/satellites", tags=["globe"])
async def globe_satellites(_user: Dict[str, Any] = Depends(current_user)):
    return await _do(_eye().satellites())


@router.get("/globe/satellites/{norad}/path", tags=["globe"])
async def globe_path(norad: str, _user: Dict[str, Any] = Depends(current_user)):
    return {"path": await _do(_eye().path(norad))}


@router.get("/globe/ships", tags=["globe"])
async def globe_ships(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180),
                      _user: Dict[str, Any] = Depends(current_user)):
    return await _do(_eye().ships(lat, lon))


@router.post("/globe/ship-key", tags=["globe"])
async def globe_ship_key(payload: ShipKey, _user: Dict[str, Any] = Depends(current_user)):
    eye = container.get("gods_eye")
    if eye is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    await _do(eye.set_ship_key(payload.key))
    return {"has_ship_key": bool(payload.key.strip())}
