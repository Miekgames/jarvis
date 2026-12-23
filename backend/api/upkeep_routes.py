"""The screen's side of 71-80 (3.0): the alarm card's Snooze and "I'm up", dictation's Stop, and System → Upkeep
(nightly backups, the GitHub watcher, holiday themes, the weekly report). Adding a folder, a backup place or a
GitHub token works only at the PC itself; stopping and removing work from anywhere."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


def _need(name: str) -> Any:
    service = container.get(name)
    if service is None:
        raise HTTPException(503, "That isn't available here.")
    return service


def _at_the_pc(request: Request, what: str) -> None:
    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(403, f"{what} can only be changed at the PC itself.")


async def _audit(event: str, detail: Dict[str, Any], request: Request) -> None:
    audit = container.get("audit")
    if audit is not None:
        await audit.record(event, detail=detail, ip=request.client.host if request.client else "")


# -- the alarm (74) and dictation (71) -------------------------------------------------------------------------
@router.get("/alarm", tags=["upkeep"])
async def alarm_status(user: Dict[str, Any] = Depends(current_user)):
    wake = _need("wake_routine")
    return {"alarm": await wake.alarm(), "say": await wake.status(), "ringing": wake.ringing is not None,
            "snoozed_until": wake.snoozed_until.isoformat() if wake.snoozed_until else None}


@router.post("/alarm/snooze", tags=["upkeep"])
async def alarm_snooze(user: Dict[str, Any] = Depends(current_user)):
    until = await _need("wake_routine").snooze()
    return {"snoozed": until is not None, "until": until.isoformat() if until else None}


@router.post("/alarm/stop", tags=["upkeep"])
async def alarm_stop(user: Dict[str, Any] = Depends(current_user)):
    return {"stopped": await _need("wake_routine").stop()}


@router.post("/dictation/stop", tags=["upkeep"])
async def dictation_stop(user: Dict[str, Any] = Depends(current_user)):
    from ..core.events import bus

    dictation = _need("dictation")
    dictation.stop()
    bus.publish("dictation.state", dictation.view(), source="dictation")
    return dictation.view()


# -- System → Upkeep ------------------------------------------------------------------------------------------
@router.get("/upkeep", tags=["upkeep"])
async def upkeep(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from .security_routes import at_the_pc

    backups = await _need("folder_backups").config()
    holidays = _need("holidays")
    weekly = await _need("weekly_report").config()
    return {"backups": {**backups, "running": container.get("folder_backups").running},
            "github": await _need("github_watch").view(),
            "holidays": {**await holidays.config(), "now": await holidays.now(), "say": await holidays.say()},
            "weekly": {"on": weekly["on"]},
            "at_the_pc": at_the_pc(request)}


class BackupChange(BaseModel):
    add: Optional[str] = None
    remove: Optional[str] = None
    to: Optional[str] = None
    on: Optional[bool] = None
    time: Optional[str] = None
    keep: Optional[int] = None


@router.post("/upkeep/backups", tags=["upkeep"])
async def backups_change(body: BackupChange, request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..services.folder_backups import BackupError

    backups = _need("folder_backups")
    if body.add or body.to:
        _at_the_pc(request, "What's backed up, and where to,")
    try:
        if body.to:
            await backups.set_destination(body.to)
        if body.add:
            await backups.add(body.add)
        if body.remove:
            await backups.remove(body.remove)
        if body.on is not None or body.time or body.keep is not None:
            await backups.set_options(body.time, body.keep, body.on)
    except BackupError as exc:
        raise HTTPException(400, str(exc))
    await _audit("backups.changed", body.dict(exclude_none=True), request)
    return await backups.config()


@router.post("/upkeep/backups/now", tags=["upkeep"])
async def backups_now(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..services.folder_backups import BackupError, FolderBackups

    try:
        last = await _need("folder_backups").run_now(why="asked")
    except BackupError as exc:
        raise HTTPException(409, str(exc))
    return {**last, "say": FolderBackups.say(last)}


class RepoChange(BaseModel):
    add: Optional[str] = None
    remove: Optional[str] = None


@router.post("/upkeep/github", tags=["upkeep"])
async def github_change(body: RepoChange, request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..services.github_watch import GitHubError

    watch = _need("github_watch")
    try:
        if body.add:
            await watch.add(body.add)
        if body.remove:
            await watch.remove(body.remove)
    except GitHubError as exc:
        raise HTTPException(400, str(exc))
    return await watch.view()


class Token(BaseModel):
    token: str


@router.post("/upkeep/github/token", tags=["upkeep"])
async def github_token(body: Token, request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..services.github_watch import GitHubError

    _at_the_pc(request, "A GitHub token")
    try:
        await _need("github_watch").set_token(body.token)
    except GitHubError as exc:
        raise HTTPException(400, str(exc))
    await _audit("github_watch.token_saved", {}, request)
    return await container.get("github_watch").view()


@router.delete("/upkeep/github/token", tags=["upkeep"])
async def github_token_remove(request: Request, user: Dict[str, Any] = Depends(current_user)):
    await _need("github_watch").set_token("")
    await _audit("github_watch.token_removed", {}, request)
    return await container.get("github_watch").view()


class HolidayChange(BaseModel):
    on: Optional[bool] = None
    birthday: Optional[str] = None
    preview: Optional[str] = None


@router.post("/upkeep/holidays", tags=["upkeep"])
async def holidays_change(body: HolidayChange, user: Dict[str, Any] = Depends(current_user)):
    from ..services.holidays import NAMES

    holidays = _need("holidays")
    if body.on is not None:
        await holidays.set_on(body.on)
    if body.birthday is not None:
        try:
            await holidays.set_birthday(body.birthday)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
    if body.preview is not None:
        if body.preview and body.preview not in NAMES:
            raise HTTPException(400, "There's no theme by that name.")
        await holidays.preview(body.preview or None)
    return {**await holidays.config(), "now": await holidays.now(), "say": await holidays.say()}


class WeeklyChange(BaseModel):
    on: bool


@router.get("/upkeep/weekly", tags=["upkeep"])
async def weekly_show(user: Dict[str, Any] = Depends(current_user)):
    from ..services.weekly_report import say

    report = await _need("weekly_report").report()
    return {**report, "say": say(report)}


@router.post("/upkeep/weekly", tags=["upkeep"])
async def weekly_change(body: WeeklyChange, user: Dict[str, Any] = Depends(current_user)):
    return await _need("weekly_report").set_on(body.on)


__all__: List[str] = ["router"]
