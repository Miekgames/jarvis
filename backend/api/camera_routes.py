"""Camera mode (2.2): on, off, a still from the screen, and how it's going (services/camera_mode.py)."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class FrameRequest(BaseModel):
    image: str                       # base64 JPEG (or PNG), about 640 px wide


class LearnRequest(BaseModel):
    thing: str = ""


class PointRequest(BaseModel):
    image: str                       # base64 JPEG: the part of the feed round the tap
    box: List[float] = []            # where that part is, in percent of the whole picture: left, top, right, bottom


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
    return await _camera().look(decode_frame(payload.image))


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


@router.post("/camera/learn", tags=["camera"])
async def learn(payload: LearnRequest, _user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    permissions = container.get("permissions")
    if permissions is not None and not permissions.allowed("web.search"):
        raise HTTPException(status_code=403, detail="Web search is off in Permissions.")
    return await _camera().learn_more(payload.thing)
