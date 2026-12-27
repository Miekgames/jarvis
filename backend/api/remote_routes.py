"""The Remote Control Engine's API: the phone's Remote screen, and the PC's own.

Who may do what:
  * at the PC itself (loopback, not through a proxy): everything
  * a paired device (its token in the `orion_device` cookie, or the
    X-ORION-Device header): what it was authorized for -- watch, control
  * any signed-in device: stop, pause, disconnect all. Stopping always works.

Taps, typing and jobs go through the same tools as everything else, so the
Security Guardian checks each one, and the control engine shows the banner,
answers to Ctrl+Alt+End and pauses when the owner moves the mouse.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..container import container
from .deps import current_user
from .security_routes import at_the_pc

router = APIRouter()


class PairStart(BaseModel):
    kind: str = "phone"
    control: bool = True


class Pair(BaseModel):
    code: str
    name: str = "My phone"


class Task(BaseModel):
    goal: str


class Tap(BaseModel):
    x: float                       # 0..1 across the screenshot
    y: float                       # 0..1 down it
    shot: str = ""
    double: bool = False
    button: str = "left"


class Text(BaseModel):
    text: str


class Keys(BaseModel):
    keys: str


def _engine():
    engine = container.get("remote")
    if engine is None:
        raise HTTPException(503, "Remote control isn't available.")
    return engine


async def _who(request: Request) -> Dict[str, Any]:
    from ..remote.devices import COOKIE
    from ..remote.devices import token_of as _devices_token_of

    devices = container.get("devices")
    token = _devices_token_of(request)
    device = await devices.by_token(token) if (devices is not None and token) else None
    return {"local": at_the_pc(request), "device": device}


def _need(who: Dict[str, Any], what: str) -> None:
    if who["local"] or (who["device"] or {}).get(f"can_{what}"):
        return
    raise HTTPException(403, "This device isn't authorized to " + ("see the PC's screen" if what == "view" else
                        "control the PC") + ". Authorize it at the PC: say “authorize my phone” there.")


async def _dispatch(who: Dict[str, Any], said: str, tool: str, arguments: Dict[str, Any]):
    """Through the tool runner, as this device: the Guardian sees who's asking."""
    from ..security.context import begin, set_origin

    set_origin(local=who["local"], device=(who["device"] or {}).get("id", ""), authorized=who["device"])
    begin(said, source="phone" if not who["local"] else "text")
    registry = container.get("orchestrator").registry
    return await registry.dispatch(tool, arguments)


# -- status and pairing ------------------------------------------------------------------------
@router.get("/remote/status", tags=["remote"])
async def status(request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    engine = _engine()
    you = {"local": who["local"], "device": who["device"]}
    if not (who["local"] or (who["device"] or {}).get("can_view")):
        return {"enabled": engine.enabled, "available": engine.available, "you": you, "state": engine.state,
                "authorized": False}
    return {**engine.status(), "you": you, "authorized": True}


@router.post("/remote/pair/start", tags=["remote"])
async def pair_start(payload: PairStart, request: Request, user: Dict[str, Any] = Depends(current_user)):
    if not at_the_pc(request):
        raise HTTPException(403, "Devices are authorized at the PC itself.")
    devices = container.get("devices")
    if payload.kind == "discord":
        raise HTTPException(400, "Say “let Discord control my PC” at the PC for Discord.")
    return devices.start_pairing("phone", can_control=payload.control, can_approve=payload.control)


@router.post("/remote/pair", tags=["remote"])
async def pair(payload: Pair, response: Response, user: Dict[str, Any] = Depends(current_user)):
    from ..remote.devices import COOKIE, DEVICE_DAYS

    try:
        device, token = await container.get("devices").pair(payload.code, payload.name)
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
    response.set_cookie(COOKIE, token, max_age=DEVICE_DAYS * 86400, httponly=True, samesite="strict", path="/api")
    return {"device": device}


@router.get("/remote/devices", tags=["remote"])
async def devices(request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    _need(who, "view")
    return {"devices": await container.get("devices").list()}


@router.post("/remote/devices/{device_id}/revoke", tags=["remote"])
async def revoke(device_id: str, request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    if not (who["local"] or (who["device"] or {}).get("id") == device_id):
        raise HTTPException(403, "A device can disconnect itself; others are disconnected at the PC.")
    return {"revoked": await container.get("devices").revoke(device_id)}


@router.post("/remote/disconnect", tags=["remote"])
async def disconnect_all(user: Dict[str, Any] = Depends(current_user)):
    """Always allowed, from any signed-in device."""
    count = await container.get("devices").revoke_all()
    engine = _engine()
    if engine.session is not None:
        await engine.stop("every device was disconnected", by="owner")
    return {"disconnected": count}


# -- watching ---------------------------------------------------------------------------------------
@router.post("/remote/live", tags=["remote"])
async def live(request: Request, monitor: Optional[int] = None, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    _need(who, "view")
    engine = _engine()
    if not engine.enabled:
        raise HTTPException(409, "Remote control is off. Switch it on at the PC: “turn on remote control”.")
    shot = await engine.shot(monitor, max_edge=1280)
    return {"id": shot["id"], "width": shot["width"], "height": shot["height"], "bounds": shot["bounds"],
            "state": engine.state, "goal": (engine.session or {}).get("goal", "")}


@router.get("/remote/shot/{shot_id}", tags=["remote"])
async def shot(shot_id: str, request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    _need(who, "view")
    path = _engine().shot_path(shot_id)
    if path is None:
        raise HTTPException(404, "No such screenshot (they're kept briefly).")
    return FileResponse(str(path), media_type="image/jpeg", headers={"Cache-Control": "no-store"})


# -- controlling --------------------------------------------------------------------------------------
@router.post("/remote/task", tags=["remote"])
async def task(payload: Task, request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    _need(who, "control")
    engine = _engine()
    if engine.session is not None:
        raise HTTPException(409, f"ORION is already working on “{engine.session['goal']}”.")

    async def run() -> None:
        try:
            await _dispatch(who, payload.goal, "do_on_pc", {"goal": payload.goal})
        except Exception:
            pass

    asyncio.ensure_future(run())
    return {"started": True}


@router.post("/remote/tap", tags=["remote"])
async def tap(payload: Tap, request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..remote import desktop

    who = await _who(request)
    _need(who, "control")
    left, top, right, bottom = desktop.screen_bounds()
    x = int(left + max(0.0, min(payload.x, 1.0)) * (right - left - 1))
    y = int(top + max(0.0, min(payload.y, 1.0)) * (bottom - top - 1))
    result = await _dispatch(who, "a tap from the phone", "pc_click",
                             {"x": x, "y": y, "double": payload.double, "button": payload.button})
    return {"ok": result.ok, "message": result.message, "x": x, "y": y}


@router.post("/remote/type", tags=["remote"])
async def type_text(payload: Text, request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    _need(who, "control")
    result = await _dispatch(who, "typing from the phone", "pc_type", {"text": payload.text})
    return {"ok": result.ok, "message": result.message}


@router.post("/remote/keys", tags=["remote"])
async def keys(payload: Keys, request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    _need(who, "control")
    result = await _dispatch(who, f"{payload.keys} from the phone", "pc_keys", {"keys": payload.keys})
    return {"ok": result.ok, "message": result.message}


@router.post("/remote/stop", tags=["remote"])
async def stop(user: Dict[str, Any] = Depends(current_user)):
    """Always allowed."""
    return await _engine().stop("stopped from another device", by="owner")


@router.post("/remote/pause", tags=["remote"])
async def pause(user: Dict[str, Any] = Depends(current_user)):
    return await _engine().pause("paused from another device", by="owner")


@router.post("/remote/resume", tags=["remote"])
async def resume(request: Request, user: Dict[str, Any] = Depends(current_user)):
    who = await _who(request)
    _need(who, "control")
    try:
        return await _engine().resume(by="owner")
    except PermissionError as exc:
        raise HTTPException(403, str(exc))
