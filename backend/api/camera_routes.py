"""Camera mode (2.2): on, off, a still from the screen, and how it's going (services/camera_mode.py)."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class FrameRequest(BaseModel):
    image: str                       # base64 JPEG (or PNG), about 640 px wide
    snap: bool = False               # 3.0: the sharper still sent for a question just asked


class WatchSeenRequest(BaseModel):
    id: str
    what: str                        # stopped | moved | still | lost | timeout
    sure: bool = False               # the screen saw it sharp again, not only quiet (3.0)


class LearnRequest(BaseModel):
    thing: str = ""


class PointRequest(BaseModel):
    image: str                       # base64 JPEG: the part of the feed round the tap
    box: List[float] = []            # where that part is, in percent of the whole picture: left, top, right, bottom


class DeskMenuRequest(BaseModel):
    menu: List[Dict[str, Any]] = []  # [{"label": "Time", "say": "what time is it"}, ...]


class DeskPointerRequest(BaseModel):
    x: float = 0.5                   # 0..1 of all the PC's screens together
    y: float = 0.5
    click: bool = False
    engage: bool = False             # the hand has just started (an open hand held up)


class DeskEverywhereRequest(BaseModel):
    on: bool = True


class HighlightRequest(BaseModel):
    thing: str = ""                  # "keyboard", or empty for what was just talked about


def _camera():
    camera = container.get("camera")
    if camera is None:
        raise HTTPException(status_code=503, detail="Camera mode isn't available.")
    return camera


@router.get("/camera/status", tags=["camera"])
async def status(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    return await _camera().status()


@router.post("/camera/start", tags=["camera"])
async def start(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    result = await _camera().start()
    if not result.get("ok"):
        raise HTTPException(status_code=403, detail=result.get("message", "Camera mode can't start."))
    return result


@router.post("/camera/stop", tags=["camera"])
async def stop(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    return await _camera().stop()


@router.post("/camera/frame", tags=["camera"])
async def frame(payload: FrameRequest, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    from ..services.camera_mode import MAX_FRAME_BYTES, decode_frame

    if len(payload.image) > MAX_FRAME_BYTES * 4 // 3 + 64:
        raise HTTPException(status_code=413, detail="That still is too big.")
    return await _camera().look(decode_frame(payload.image), snap=payload.snap)


@router.post("/camera/watch/seen", tags=["camera"])
async def watch_seen(payload: WatchSeenRequest, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    """3.0: the screen saw what it was watching for ("the fidget spinner stopped"), or gave up."""
    return await _camera().watch_seen(payload.id[:60], payload.what[:20], sure=payload.sure)


@router.post("/camera/point", tags=["camera"])
async def point(payload: PointRequest, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    """A tap on the feed: what's there, outlined and said."""
    from ..services.camera_mode import MAX_FRAME_BYTES, decode_frame

    if len(payload.image) > MAX_FRAME_BYTES * 4 // 3 + 64:
        raise HTTPException(status_code=413, detail="That picture is too big.")
    return await _camera().point(decode_frame(payload.image), payload.box)


@router.post("/camera/highlight", tags=["camera"])
async def highlight(payload: HighlightRequest, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    return await _camera().highlight(payload.thing)


# -- 3.0 the virtual desk (services/desk.py): the hand tracking is the screen's; here are its menu, on and off --
def _desk():
    desk = container.get("desk")
    if desk is None:
        raise HTTPException(status_code=503, detail="The virtual desk isn't available.")
    return desk


@router.get("/desk", tags=["camera"])
async def desk_status(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    from ..services import desk as desk_rules

    desk = _desk()
    return {"menu": desk.menu(), "usual": desk_rules.DEFAULT_MENU, "allowed": desk.allowed(),
            "everywhere": desk.everywhere, "everywhere_screen": desk.mouse_screen,
            "max": desk_rules.MAX_ITEMS, "label_max": desk_rules.LABEL_MAX, "say_max": desk_rules.SAY_MAX}


@router.put("/desk/menu", tags=["camera"])
async def desk_menu(payload: DeskMenuRequest, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    try:
        return {"menu": await _desk().set_menu(payload.menu)}
    except ValueError as error:
        raise HTTPException(status_code=400, detail=str(error))


@router.post("/desk/on", tags=["camera"])
async def desk_on(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    result = await _desk().turn(True, via="screen")
    if not result.get("ok"):
        raise HTTPException(status_code=403, detail=result["message"])
    return result


@router.post("/desk/off", tags=["camera"])
async def desk_off(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    return await _desk().turn(False, via="screen")


@router.post("/desk/everywhere", tags=["camera"])
async def desk_everywhere(payload: DeskEverywhereRequest, request: Request,
                          _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    from .security_routes import at_the_pc

    if payload.on and not at_the_pc(request):
        raise HTTPException(status_code=403, detail="Only the ORION screen on the PC itself can make your hand "
                                                    "its mouse.")
    result = await _desk().set_everywhere(payload.on, via="screen",
                                          screen=(request.headers.get("x-orion-screen") or request.headers.get("x-jarvis-screen", "")))
    if not result.get("ok"):
        raise HTTPException(status_code=403, detail=result["message"])
    return result


@router.post("/desk/pointer", tags=["camera"])
async def desk_pointer(payload: DeskPointerRequest, request: Request,
                      _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    """3.0 the hand as the mouse: only the PC's own ORION screen may move the PC's pointer -- never a phone or the
    tailnet -- and only with "Remote control" allowed."""
    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(status_code=403, detail="Only the ORION screen on the PC itself can move its mouse.")
    desk = _desk()
    if not desk.mouse_allowed():
        raise HTTPException(status_code=403, detail="“Remote control” is off in Permissions.")
    return await desk.pointer(payload.x, payload.y, click=payload.click, engage=payload.engage,
                              screen=(request.headers.get("x-orion-screen") or request.headers.get("x-jarvis-screen", "")))


@router.post("/camera/learn", tags=["camera"])
async def learn(payload: LearnRequest, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    permissions = container.get("permissions")
    if permissions is not None and not permissions.allowed("web.search"):
        raise HTTPException(status_code=403, detail="Web search is off in Permissions.")
    return await _camera().learn_more(payload.thing)


# -- 3.0 (the owner's list 81): room memory -- the switch, forgetting, and a kept picture (on the PC's screen only) --
class RoomChange(BaseModel):
    on: bool


def _room():
    room = container.get("room_memory")
    if room is None:
        raise HTTPException(status_code=503, detail="Room memory isn't running.")
    return room


@router.get("/room", tags=["camera"])
async def room_status(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    return _room().status()


@router.post("/room", tags=["camera"])
async def room_change(payload: RoomChange, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    permissions = container.get("permissions")
    if payload.on and permissions is not None and not permissions.allowed("camera.view"):
        raise HTTPException(status_code=403, detail="Camera mode is off in Permissions.")
    state = await _room().set_on(payload.on)
    audit = container.get("audit")
    if audit is not None:
        await audit.record("room.memory", "on" if payload.on else "off")
    return state


@router.delete("/room", tags=["camera"])
async def room_forget(_user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    gone = _room().forget()
    audit = container.get("audit")
    if audit is not None:
        await audit.record("room.forget", f"{gone} pictures")
    return {**_room().status(), "deleted": gone}


@router.get("/room/picture/{name}", tags=["camera"])
async def room_picture(name: str, request: Request, _user: Dict[str, Any] = Depends(current_user)):
    """A kept room picture: only to the PC's own screen, so the pictures stay on this PC."""
    from fastapi.responses import FileResponse

    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(status_code=403, detail="Room pictures are shown only on the PC itself.")
    path = _room().picture(name)
    if path is None:
        raise HTTPException(status_code=404, detail="No such room picture.")
    return FileResponse(str(path), headers={"Cache-Control": "no-store"})
