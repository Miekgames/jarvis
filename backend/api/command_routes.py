"""The Command Center (2.0, spec section 18): the overview tiles, and the Models screen."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class ModelPick(BaseModel):
    purpose: str
    model: str = ""


@router.get("/command-center", tags=["command center"])
async def overview(user: Dict[str, Any] = Depends(current_user)):
    from ..services.command_center import CommandCenter

    return await CommandCenter(container.services).overview()


@router.get("/models", tags=["command center"])
async def models(user: Dict[str, Any] = Depends(current_user)):
    from ..services.command_center import models_view

    return await models_view(container.services)


@router.put("/models", tags=["command center"])
async def pick_model(payload: ModelPick, user: Dict[str, Any] = Depends(current_user)):
    """The owner's pick: only installed models; empty goes back to automatic / built in."""
    from ..services.command_center import choose, models_view

    try:
        result = await choose(container.services, payload.purpose, payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**result, "models": await models_view(container.services)}


class SwitchPick(BaseModel):
    role: str                     # "talking" or "coding"
    model: str = ""               # "" = back to automatic


class TryPick(BaseModel):
    model: str


@router.get("/models/switcher", tags=["command center"])
async def switcher(user: Dict[str, Any] = Depends(current_user)):
    """The model switcher: which model talks, which writes code, and every installed model."""
    from ..services.model_switcher import switcher_view

    return await switcher_view(container.services)


@router.put("/models/switch", tags=["command center"])
async def switch_model(payload: SwitchPick, user: Dict[str, Any] = Depends(current_user)):
    from ..services.model_switcher import switch, switcher_view

    try:
        result = await switch(container.services, payload.role, payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**result, "switcher": await switcher_view(container.services)}


@router.post("/models/ollama/start", tags=["command center"])
async def start_ollama(user: Dict[str, Any] = Depends(current_user)):
    """The "Start Ollama" button: the same command as saying it."""
    registry = container.services["orchestrator"].registry
    result = await registry.dispatch("start_ollama", {})
    return {"ok": result.ok, "message": result.message}


@router.post("/models/coding/get", tags=["command center"])
async def get_coding_model(stop: bool = False, user: Dict[str, Any] = Depends(current_user)):
    """Download the coding model. The yes-or-no card comes first, whatever the settings."""
    registry = container.services["orchestrator"].registry
    result = await registry.dispatch("get_coding_model", {"stop": True} if stop else {})
    return {"ok": result.ok, "message": result.message}


@router.post("/models/try", tags=["command center"])
async def try_model(payload: TryPick, user: Dict[str, Any] = Depends(current_user)):
    """Ask a model one short question and time it on this PC."""
    from ..services.model_switcher import switcher_view, try_model as run_try

    try:
        result = await run_try(container.services, payload.model)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**result, "switcher": await switcher_view(container.services)}
