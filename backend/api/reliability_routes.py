"""Reliability (2.0 stage 11): the daily backups, the database check, and open problems."""
from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException

from ..container import container
from .deps import current_user

router = APIRouter()


def _reliability():
    reliability = container.get("reliability")
    if reliability is None:
        raise HTTPException(status_code=503, detail="Backups and problem alerts aren't running.")
    return reliability


@router.get("/reliability", tags=["reliability"])
async def status(user: Dict[str, Any] = Depends(current_user)):
    return await _reliability().status()


@router.post("/reliability/backup", tags=["reliability"])
async def backup_now(user: Dict[str, Any] = Depends(current_user)):
    """Back up now and wait for it: the database is small and the copy is checked
    before this answers, so "done" means a checked copy exists."""
    from ..systemmon.reliability import BackupError

    reliability = _reliability()
    try:
        result = await reliability.backup_now(note="manual")
    except BackupError as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"The backup failed: {exc}")
    return {**result, "status": await reliability.status()}
