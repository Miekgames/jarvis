""""Wake up, Jarvis" while JARVIS is closed (2.4): services/wake_up.py."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class WakeUpChange(BaseModel):
    wake_launch: bool


def _wake_up() -> Any:
    service = container.get("wake_up")
    if service is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    return service


@router.get("/wake-up", tags=["voice"])
async def wake_up_status(user: Dict[str, Any] = Depends(current_user)):
    return await _wake_up().status()


@router.post("/wake-up", tags=["voice"])
async def wake_up_change(payload: WakeUpChange, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _wake_up().change(payload.wake_launch)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
