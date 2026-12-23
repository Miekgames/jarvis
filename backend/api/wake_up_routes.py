""""Wake up, Jarvis" while JARVIS is closed (2.4): services/wake_up.py."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


class WakeUpChange(BaseModel):
    wake_launch: Optional[bool] = None
    clap_only: Optional[bool] = None             # 3.0 (82): only after two claps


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
        if payload.clap_only is not None:
            state = await _wake_up().set_clap_only(payload.clap_only)
            if payload.wake_launch is None:
                return state
        if payload.wake_launch is None:
            raise ValueError("Nothing to change.")
        return await _wake_up().change(payload.wake_launch)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
