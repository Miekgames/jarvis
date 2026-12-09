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
