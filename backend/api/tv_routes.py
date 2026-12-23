"""Live TV's card (3.0, idea 51): services/live_tv.py. Each open is the owner pressing a button on the card, and
still needs the "open apps and sites" permission."""
from __future__ import annotations

from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from ..core.events import bus
from .deps import current_user

router = APIRouter()


class ChannelOpen(BaseModel):
    channel: str


class SearchOpen(BaseModel):
    service: str
    title: str = ""


class ServicesChange(BaseModel):
    services: List[str]


class KeyChange(BaseModel):
    key: str = ""


class ChannelAdd(BaseModel):
    name: str
    url: str


def _tv() -> Any:
    tv = container.get("live_tv")
    if tv is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    return tv


def _may_open() -> None:
    permissions = container.get("permissions")
    if permissions is not None and not permissions.allowed("apps.launch"):
        raise HTTPException(403, "Opening apps and sites is off in Permissions.")


async def _do(work):
    from ..services.live_tv import LiveTvError

    try:
        return await work
    except LiveTvError as exc:
        raise HTTPException(400, str(exc))


@router.get("/tv", tags=["tv"])
async def tv_status(_user: Dict[str, Any] = Depends(current_user)):
    return await _tv().status()


@router.post("/tv/open", tags=["tv"])
async def tv_open(payload: ChannelOpen, _user: Dict[str, Any] = Depends(current_user)):
    _may_open()
    return {"message": await _do(_tv().watch_channel(payload.channel))}


@router.post("/tv/search", tags=["tv"])
async def tv_search(payload: SearchOpen, _user: Dict[str, Any] = Depends(current_user)):
    _may_open()
    return {"message": await _do(_tv().search_on(payload.service, payload.title.strip()[:120]))}


@router.post("/tv/services", tags=["tv"])
async def tv_services(payload: ServicesChange, _user: Dict[str, Any] = Depends(current_user)):
    keys = await _do(_tv().set_services(payload.services))
    bus.publish("tv.changed", {}, source="live_tv")
    return {"services": keys}


@router.post("/tv/key", tags=["tv"])
async def tv_key(payload: KeyChange, _user: Dict[str, Any] = Depends(current_user)):
    await _do(_tv().set_key(payload.key))
    return {"has_key": bool(payload.key.strip())}


@router.post("/tv/channels", tags=["tv"])
async def tv_add(payload: ChannelAdd, _user: Dict[str, Any] = Depends(current_user)):
    row = await _do(_tv().add_channel(payload.name, payload.url))
    bus.publish("tv.changed", {}, source="live_tv")
    return row


@router.delete("/tv/channels/{channel_id}", tags=["tv"])
async def tv_remove(channel_id: str, _user: Dict[str, Any] = Depends(current_user)):
    row = await _do(_tv().remove_channel(channel_id))
    bus.publish("tv.changed", {}, source="live_tv")
    return row
