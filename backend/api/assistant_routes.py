"""The personal assistant (2.0, spec 9): reaching the owner, important mail,
packages and calendar clashes, for the Assist panel. Everything here is read
live from the services; nothing is made up when a part isn't connected."""
from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, Request

from ..container import container
from .deps import current_user

router = APIRouter()


def _get(name: str, what: str):
    service = container.get(name)
    if service is None:
        raise HTTPException(status_code=503, detail=f"{what} isn't running.")
    return service


@router.get("/assistant", tags=["assistant"])
async def overview(user: Dict[str, Any] = Depends(current_user)):
    """What the panel shows at once: no IMAP read here (that's /assistant/mail and /packages)."""
    reach_out = _get("reach_out", "Reaching you")
    mail = container.get("mail_watch")
    clashes = container.get("clash_watch")
    out: Dict[str, Any] = {"reach_out": await reach_out.status()}
    if mail is not None:
        out["mail"] = {"connected": mail.connected(), "watching": await mail.enabled(),
                       "checked_at": mail.checked_at, "problem": mail.problem, "emails": list(mail.flagged)}
    else:
        out["mail"] = {"connected": False, "watching": False, "checked_at": "", "problem": "", "emails": []}
    try:
        out["clashes"] = await clashes.upcoming(days=7) if clashes is not None else []
    except Exception as exc:
        out["clashes"], out["clashes_problem"] = [], f"Couldn't read the calendar: {exc}"
    return out


@router.post("/assistant/mail/check", tags=["assistant"])
async def check_mail(user: Dict[str, Any] = Depends(current_user)):
    """Look at the newest mail now (read-only); what's new is told about as usual."""
    mail = _get("mail_watch", "Mail watching")
    result = await mail.check(tell=True)
    return {**result, "emails": list(mail.flagged), "checked_at": mail.checked_at, "problem": mail.problem}


@router.get("/assistant/packages", tags=["assistant"])
async def packages(refresh: bool = False, user: Dict[str, Any] = Depends(current_user)):
    found = await _get("mail_watch", "Mail watching").packages(refresh=refresh)
    tracker = container.get("package_tracker")
    if tracker is None:
        return found
    # 3.0: the tracking numbers the owner gave, and each carrier's tracking page (services/package_tracker.py).
    return {**found, "packages": await tracker.together(found.get("packages") or [])}


@router.delete("/assistant/packages/{number}", tags=["assistant"])
async def untrack_package(number: str, user: Dict[str, Any] = Depends(current_user)):
    tracker = container.get("package_tracker")
    gone = await tracker.remove(number) if tracker is not None else None
    if gone is None:
        raise HTTPException(status_code=404, detail="That package isn't one you added.")
    return {"removed": gone["tracking"]}


@router.put("/assistant/reach-out", tags=["assistant"])
async def change_reach_out(body: Dict[str, Any] = Body(...), user: Dict[str, Any] = Depends(current_user)):
    enabled: Optional[bool] = body.get("enabled") if isinstance(body.get("enabled"), bool) else None
    calls: Optional[bool] = body.get("calls") if isinstance(body.get("calls"), bool) else None
    if enabled is None and calls is None:
        raise HTTPException(status_code=400, detail="Say what to change: enabled and/or calls (true or false).")
    return await _get("reach_out", "Reaching you").change(enabled=enabled, calls=calls)


@router.put("/assistant/mail-watch", tags=["assistant"])
async def change_mail_watch(body: Dict[str, Any] = Body(...), user: Dict[str, Any] = Depends(current_user)):
    if not isinstance(body.get("watching"), bool):
        raise HTTPException(status_code=400, detail="watching must be true or false.")
    mail = _get("mail_watch", "Mail watching")
    await mail.set_enabled(body["watching"])
    return {"watching": await mail.enabled()}


# ---------------------------------------------------------------------------
# overnight work (2.0): project jobs that carry on while the PC is off
# ---------------------------------------------------------------------------
@router.get("/assistant/overnight", tags=["assistant"])
async def overnight_status(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from .security_routes import at_the_pc

    overnight = _get("overnight", "Overnight work")
    watch = container.get("shutdown_watch")
    return {**await overnight.status(), "hears_shutdown": bool(watch is not None and watch.running),
            "at_the_pc": at_the_pc(request)}


@router.put("/assistant/overnight", tags=["assistant"])
async def overnight_change(body: Dict[str, Any] = Body(...), user: Dict[str, Any] = Depends(current_user)):
    enabled = body.get("enabled") if isinstance(body.get("enabled"), bool) else None
    minutes = body.get("minutes")
    if minutes is not None and (isinstance(minutes, bool) or not isinstance(minutes, int)):
        raise HTTPException(status_code=400, detail="minutes must be a whole number.")
    if enabled is None and minutes is None:
        raise HTTPException(status_code=400, detail="Say what to change: enabled (true/false) and/or minutes.")
    return await _get("overnight", "Overnight work").change(enabled=enabled, minutes=minutes)


@router.post("/assistant/overnight/claude-token", tags=["assistant"])
async def overnight_token_save(request: Request, body: Dict[str, Any] = Body(...),
                               user: Dict[str, Any] = Depends(current_user)):
    """Added at the PC only, like the GitHub token; sealed here, and a secret of the private repository."""
    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(status_code=403, detail="The Claude Code token can only be added at the PC itself.")
    try:
        return await _get("overnight", "Overnight work").save_claude_token(str(body.get("token") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/assistant/overnight/claude-token", tags=["assistant"])
async def overnight_token_remove(user: Dict[str, Any] = Depends(current_user)):
    """Taking it away works from anywhere, at once (here and the repository's copy)."""
    return await _get("overnight", "Overnight work").forget_claude_token()


@router.post("/assistant/overnight/hand-off", tags=["assistant"])
async def overnight_hand_off(user: Dict[str, Any] = Depends(current_user)):
    """The running project job stops here and carries on in the cloud (asked by pressing the button)."""
    from ..services.overnight import OvernightError

    try:
        job = await _get("overnight", "Overnight work").hand_off_now()
    except OvernightError as exc:
        raise HTTPException(status_code=409, detail=f"It can't go to the cloud: {exc}.")
    return {k: v for k, v in job.items() if k not in ("result", "base")}


@router.post("/assistant/overnight/check", tags=["assistant"])
async def overnight_check(user: Dict[str, Any] = Depends(current_user)):
    """Look at the cloud runs now; finished work comes home."""
    overnight = _get("overnight", "Overnight work")
    await overnight.check()
    return await overnight.status()
