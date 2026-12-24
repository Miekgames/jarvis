"""Integrations → Smart plugs: the Smart Life / Tuya plugs (Aoycocr and others). Connecting (the keys) works only
at the PC itself; switching a plug works from any signed-in screen, behind the "Control smart home" permission."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..container import container
from .deps import current_user

router = APIRouter()


class Keys(BaseModel):
    access_id: str = Field("", max_length=80)
    secret: str = Field("", max_length=160)
    region: str = Field("us", max_length=10)


class Switch(BaseModel):
    on: bool


class Settings(BaseModel):
    hot_hours: int = Field(..., ge=0, le=12)


class Routine(BaseModel):
    routine: str = Field(..., max_length=20)
    plug_id: str = Field(..., max_length=80)
    on: Optional[bool] = None                     # None takes the plug out of the routine


def _plugs() -> Any:
    service = container.get("smart_plugs")
    if service is None:
        raise HTTPException(503, "Smart plugs aren't available here.")
    return service


def _allowed() -> None:
    permissions = container.get("permissions")
    if permissions is not None and not permissions.allowed("smarthome.control"):
        raise HTTPException(403, "“Control smart home” is off in Settings → Permissions.")


@router.get("/smart-plugs", tags=["smart plugs"])
async def overview(fresh: bool = False, user: Dict[str, Any] = Depends(current_user)):
    return await _plugs().overview(fresh=fresh)


@router.post("/smart-plugs/keys", tags=["smart plugs"])
async def connect(payload: Keys, request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..services.smart_plugs import PlugError
    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(403, "Smart plug keys can only be added at the PC itself.")
    try:
        done = await _plugs().connect(payload.access_id, payload.secret, payload.region)
    except PlugError as exc:
        raise HTTPException(400, str(exc))
    return {"message": f"Connected: {len(done['plugs'])} device{'s' * (len(done['plugs']) != 1)} found. The keys are "
                       "saved encrypted on this PC.", **(await _plugs().overview())}


@router.delete("/smart-plugs/keys", tags=["smart plugs"])
async def disconnect(user: Dict[str, Any] = Depends(current_user)):
    await _plugs().disconnect()
    return {"message": "Disconnected: the keys are gone from this PC."}


@router.delete("/smart-plugs/timers/{timer_id}", tags=["smart plugs"])
async def cancel_timer(timer_id: str, user: Dict[str, Any] = Depends(current_user)):
    gone = await _plugs().cancel_timers(timer_id)
    if not gone:
        raise HTTPException(404, "That timer has already gone.")
    return {"message": "Timer cancelled."}


@router.put("/smart-plugs/settings", tags=["smart plugs"])
async def settings(payload: Settings, user: Dict[str, Any] = Depends(current_user)):
    hours = await _plugs().set_hot_hours(payload.hot_hours)
    return {"message": f"I'll say when something that heats has been on for {hours} hour{'s' * (hours != 1)}."
            if hours else "I won't say when something that heats is left on."}


@router.post("/smart-plugs/routines", tags=["smart plugs"])
async def set_routine(payload: Routine, user: Dict[str, Any] = Depends(current_user)):
    from ..services.smart_plugs import PlugError

    _allowed()
    try:
        said = await _plugs().set_routine(payload.routine, payload.plug_id, payload.on)
    except PlugError as exc:
        raise HTTPException(400, str(exc))
    return {"message": said}


@router.post("/smart-plugs/scenes/{key}/run", tags=["smart plugs"])
async def run_scene(key: str, user: Dict[str, Any] = Depends(current_user)):
    from ..services.smart_plugs import PlugError

    _allowed()
    service = _plugs()
    scene = next((s for s in await service.scenes() if s["key"] == key), None)
    if scene is None:
        raise HTTPException(404, "That scene has gone.")
    try:
        done = await service.run_scene(scene["name"])
    except PlugError as exc:
        raise HTTPException(400, str(exc))
    return {"message": f"{scene['name']}: " + "; ".join(done["done"]) + "."}


@router.delete("/smart-plugs/scenes/{key}", tags=["smart plugs"])
async def delete_scene(key: str, user: Dict[str, Any] = Depends(current_user)):
    from ..services.smart_plugs import PlugError

    service = _plugs()
    scene = next((s for s in await service.scenes() if s["key"] == key), None)
    if scene is None:
        raise HTTPException(404, "That scene has gone.")
    try:
        await service.delete_scene(scene["name"])
    except PlugError as exc:
        raise HTTPException(400, str(exc))
    return {"message": f"Deleted “{scene['name']}”."}


@router.post("/smart-plugs/{plug_id}", tags=["smart plugs"])
async def switch(plug_id: str, payload: Switch, user: Dict[str, Any] = Depends(current_user)):
    from ..services.smart_plugs import PlugError

    _allowed()
    service = _plugs()
    plug = next((p for p in await service.known() if p["id"] == plug_id), None)
    if plug is None:
        raise HTTPException(404, "That plug isn't in your Smart Life account any more.")
    try:
        done = await service.switch(plug, payload.on)
    except PlugError as exc:
        raise HTTPException(400, str(exc))
    if not (done["changed"] or done["already"]):
        raise HTTPException(502, f"I told {plug['name']} to turn {'on' if payload.on else 'off'}, but it still doesn't "
                                 "say so: it may be slow to answer, or offline.")
    return done
