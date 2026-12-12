"""'When you leave' in the While away panel (2.0.2): what JARVIS does when the owner says "I'm leaving",
the leaving list, and the last trip.

Leaving and coming back go through the tool runner, as saying them does (permissions, the
device's switches, the Security Guardian, the audit log). Changing the parts or the list is
the owner's own setting, like any other.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..container import container
from ..services.leaving import LeavingError
from .deps import current_user

router = APIRouter()


def _service():
    service = container.get("leaving")
    if service is None:
        raise HTTPException(503, "Leaving isn't available here.")
    return service


async def _tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    result = await orchestrator.registry.dispatch(name, arguments)
    if not result.ok:
        raise HTTPException(400, result.message or "That couldn't be done.")
    return {"said": result.message}


class Options(BaseModel):
    secure: Optional[bool] = None
    upkeep: Optional[bool] = None
    todo: Optional[bool] = None
    watch: Optional[bool] = None


class Todo(BaseModel):
    task: str = Field(..., min_length=3, max_length=400)


class Reminder(BaseModel):
    text: str = Field(..., min_length=2, max_length=400)


class Leave(BaseModel):
    task: str = Field("", max_length=400)
    minutes: int = Field(0, ge=0, le=24 * 60)


@router.get("/leaving", tags=["leaving"])
async def overview(user: Dict[str, Any] = Depends(current_user)):
    return await _service().overview()


@router.put("/leaving/options", tags=["leaving"])
async def set_options(payload: Options, user: Dict[str, Any] = Depends(current_user)):
    changes = {k: v for k, v in payload.dict().items() if v is not None}
    try:
        return {"options": await _service().set_options(changes)}
    except LeavingError as exc:
        raise HTTPException(400, str(exc))


@router.post("/leaving/todo", tags=["leaving"])
async def add(payload: Todo, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _service().add(payload.task)
    except LeavingError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/leaving/todo/{item_id}", tags=["leaving"])
async def remove(item_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _service().remove(item_id)
    except LeavingError as exc:
        raise HTTPException(404, str(exc))


@router.post("/leaving/reminders", tags=["leaving"])
async def remind(payload: Reminder, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _service().remind(payload.text)
    except LeavingError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/leaving/reminders/{item_id}", tags=["leaving"])
async def forget(item_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _service().forget_reminder(item_id)
    except LeavingError as exc:
        raise HTTPException(404, str(exc))


@router.post("/leaving", tags=["leaving"])
async def leave(payload: Leave, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("im_leaving", {"task": payload.task.strip(), "minutes": payload.minutes})


@router.post("/leaving/back", tags=["leaving"])
async def back(user: Dict[str, Any] = Depends(current_user)):
    return await _tool("welcome_back", {})


@router.post("/leaving/call-off", tags=["leaving"])
async def call_off(user: Dict[str, Any] = Depends(current_user)):
    """"Never mind, I'm staying"."""
    return await _tool("leaving_call_off", {})
