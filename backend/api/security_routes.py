"""The Security Guardian's API: status, what it did, lockdown, unlock (at the PC only)."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()

_PROXY_HEADERS = ("x-forwarded-for", "forwarded", "tailscale-user-login", "x-forwarded-host", "x-real-ip")


class LockdownRequest(BaseModel):
    reason: str = ""


def _guardian():
    guardian = container.get("guardian")
    if guardian is None:
        raise HTTPException(503, "The Security Guardian isn't running.")
    return guardian


def at_the_pc(request: Request) -> bool:
    """Loopback, and not through a proxy (Tailscale's https arrives from 127.0.0.1 too)."""
    from ..core.security import is_loopback

    host = request.client.host if request.client else ""
    return is_loopback(host) and not any(h in request.headers for h in _PROXY_HEADERS)


# ======================================================================
# The recovery code (security/vault.py, 2.1): made and used at the PC itself, shown once, never kept
# ======================================================================
class RecoveryCode(BaseModel):
    code: str = ""


def _at_pc_only(request: Request, what: str) -> None:
    if not at_the_pc(request):
        raise HTTPException(403, f"{what} only works at the PC itself.")


@router.get("/security/recovery", tags=["security"])
async def recovery_status(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..security import vault

    return {**await vault.recovery_status(_service("settings_store", "Settings")), "at_pc": at_the_pc(request)}


@router.post("/security/recovery/make", tags=["security"])
async def recovery_make(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..security import vault

    _at_pc_only(request, "Making a recovery code")
    store = _service("settings_store", "Settings")
    try:
        code = await vault.make_recovery(store)
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    audit = container.get("audit")
    if audit is not None:
        await audit.record("security.recovery_code", "made a new recovery code (not kept)", {}, result="ok")
    return {"code": code, **await vault.recovery_status(store)}


@router.post("/security/recovery/saved", tags=["security"])
async def recovery_saved(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..security import vault

    store = _service("settings_store", "Settings")
    await vault.recovery_saved(store)
    return await vault.recovery_status(store)


@router.post("/security/recovery/use", tags=["security"])
async def recovery_use(payload: RecoveryCode, request: Request, user: Dict[str, Any] = Depends(current_user)):
    from ..security import vault

    _at_pc_only(request, "Using the recovery code")
    store = _service("settings_store", "Settings")
    try:
        done = await vault.recover(store, container.get("db"), payload.code)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    audit = container.get("audit")
    if audit is not None:
        await audit.record("security.recovery_used", "opened the data key with the recovery code",
                           {"swept": sum((done.get("swept") or {}).values())}, result="ok")
    return {**done, **await vault.recovery_status(store)}


@router.get("/security/status", tags=["security"])
async def status(user: Dict[str, Any] = Depends(current_user)):
    guardian = _guardian()
    return {**await guardian.status(), "events": await guardian.events(20)}


@router.get("/security/events", tags=["security"])
async def events(limit: int = 50, user: Dict[str, Any] = Depends(current_user)):
    return {"events": await _guardian().events(max(1, min(limit, 500)))}


@router.post("/security/lockdown", tags=["security"])
async def lockdown(payload: LockdownRequest, user: Dict[str, Any] = Depends(current_user)):
    """Always allowed, from any signed-in device."""
    return await _guardian().lockdown(payload.reason or "locked down from the screen", by="owner")


@router.post("/security/unlock", tags=["security"])
async def unlock(request: Request, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _guardian().unlock(by="owner", local=at_the_pc(request))
    except PermissionError as exc:
        raise HTTPException(403, str(exc))


# ======================================================================
# The check-up, the permission report and what JARVIS keeps (security follow-up)
# ======================================================================
def _service(name: str, what: str):
    service = container.get(name)
    if service is None:
        raise HTTPException(503, f"{what} isn't running.")
    return service


async def _may_delete() -> None:
    """Removing records is deleting: from a device, only with its "delete files" switch on."""
    from .device_guard import device_may

    await device_may("delete").dependency()


@router.get("/security/checkup", tags=["security"])
async def checkup_last(user: Dict[str, Any] = Depends(current_user)):
    return {"last": await _service("checkup", "The check-up").last()}


@router.post("/security/checkup", tags=["security"])
async def checkup_run(user: Dict[str, Any] = Depends(current_user)):
    return await _service("checkup", "The check-up").run()


class SealRequest(BaseModel):
    names: List[str] = []
    copies: List[str] = []


@router.post("/security/checkup/seal-env", tags=["security"])
async def seal_env(payload: SealRequest, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """Move plain-text keys out of .env into sealed storage. At the PC only: it changes a file there."""
    import asyncio

    from ..security import sealed_env

    if not at_the_pc(request):
        raise HTTPException(403, "Sealing keys changes .env on the PC, so it's only done at the PC itself.")
    root = Path(container.settings.ROOT)
    env = root / ".env"
    wanted = [n for n in payload.names if n in sealed_env.plain_secrets(env)]
    copies = [c for c in payload.copies if c in sealed_env.env_copies(root)]
    if not wanted and not copies:
        raise HTTPException(400, "Nothing in .env or its old copies needs sealing.")
    loop = asyncio.get_event_loop()
    cleaned: Dict[str, Dict[str, List[str]]] = {}
    try:
        moved = await loop.run_in_executor(None, sealed_env.seal, env, wanted) if wanted else []
        for name in copies:
            cleaned[name] = await loop.run_in_executor(None, sealed_env.seal_copy, root / name, env)
    except RuntimeError as exc:
        raise HTTPException(400, str(exc))
    audit = container.get("audit")
    if audit is not None:
        await audit.record("secrets.sealed", subject=".env", detail={"names": moved, "copies": cleaned})
    return {"sealed": moved, "copies": cleaned, "said": sealed_env.copies_said(cleaned),
            "checkup": await _service("checkup", "The check-up").run()}


@router.post("/security/checkup/clear-chat-secrets", tags=["security"])
async def clear_chat_secrets(user: Dict[str, Any] = Depends(current_user), _: None = Depends(_may_delete)):
    from ..security.checkup import clear_secrets_in_chats

    changed = await clear_secrets_in_chats(container.get("db"), container.get("audit"))
    return {"changed": changed, "checkup": await _service("checkup", "The check-up").run()}


class SiteRequest(BaseModel):
    site: str


async def _save_sites(sites: List[str]) -> List[str]:
    from ..services import web_safety

    now = web_safety.set_own_sites(sites)
    store = container.get("settings_store")
    if store is not None:
        await store.set(web_safety.SITES_SETTING, {"sites": now})
    return now


@router.get("/security/sites", tags=["security"])
async def blocked_sites(user: Dict[str, Any] = Depends(current_user)):
    """Sites JARVIS may not contact (network access permissions)."""
    from ..services import web_safety

    return {"sites": web_safety.own_sites()}


@router.post("/security/sites", tags=["security"])
async def block_site(payload: SiteRequest, user: Dict[str, Any] = Depends(current_user)):
    from ..services import web_safety

    name = web_safety.site_of(payload.site)
    if not name:
        raise HTTPException(400, f"“{payload.site}” isn't a site's name. Type it like example.com.")
    if name not in web_safety.own_sites():
        if len(web_safety.own_sites()) >= web_safety.MOST_SITES:
            raise HTTPException(400, f"That's {web_safety.MOST_SITES} blocked sites already; unblock one first.")
        await _save_sites(web_safety.own_sites() + [name])
        audit = container.get("audit")
        if audit is not None:
            await audit.record("network.site_blocked", subject=name, detail={"site": name})
    return {"site": name, "sites": web_safety.own_sites()}


@router.post("/security/sites/unblock", tags=["security"])
async def unblock_site(payload: SiteRequest, user: Dict[str, Any] = Depends(current_user)):
    """Takes a protection away; the page asks first."""
    from ..services import web_safety

    name = web_safety.site_of(payload.site)
    if not name or name not in web_safety.own_sites():
        raise HTTPException(404, f"{name or payload.site} isn't on the blocked list.")
    await _save_sites([s for s in web_safety.own_sites() if s != name])
    audit = container.get("audit")
    if audit is not None:
        await audit.record("network.site_unblocked", subject=name, detail={"site": name})
    return {"site": name, "sites": web_safety.own_sites(), "still_filtered": web_safety.blocked_host(name)}


@router.get("/security/downloads", tags=["security"])
async def download_checks(user: Dict[str, Any] = Depends(current_user)):
    """New downloads checked as they land (Defender, name tricks, source site, signature, macros)."""
    watch = _service("download_watch", "Download checks")
    return {"on": await watch.is_on(), **watch.status()}


class SwitchRequest(BaseModel):
    on: bool


@router.post("/security/downloads/switch", tags=["security"])
async def download_checks_switch(payload: SwitchRequest, request: Request,
                                 user: Dict[str, Any] = Depends(current_user)):
    """Turning the checks off weakens a protection, so that's only done at the PC."""
    watch = _service("download_watch", "Download checks")
    if not payload.on and not at_the_pc(request):
        raise HTTPException(403, "Download checks can only be switched off at the PC itself.")
    await watch.switch(payload.on)
    audit = container.get("audit")
    if audit is not None:
        await audit.record("download_check.switched", subject="on" if payload.on else "off")
    return {"on": payload.on, **watch.status()}


@router.get("/security/permission-report", tags=["security"])
async def permission_report(days: int = 30, user: Dict[str, Any] = Depends(current_user)):
    from ..security.permission_report import text

    report = await _service("permission_report", "The permission report").build(max(1, min(days, 365)))
    return {"report": report, "text": text(report)}


@router.post("/security/permission-report/save", tags=["security"])
async def permission_report_save(request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A copy in Documents\\JARVIS Reports on the PC."""
    import asyncio

    from ..security.permission_report import save

    report = await _service("permission_report", "The permission report").build()
    path = await asyncio.get_event_loop().run_in_executor(None, save, report)
    return {"path": str(path)}


@router.get("/privacy/retention", tags=["security"])
async def retention_view(user: Dict[str, Any] = Depends(current_user)):
    return await _service("retention", "Record keeping").view()


@router.get("/privacy/retention/preview", tags=["security"])
async def retention_preview(key: str = "", days: int = -1, user: Dict[str, Any] = Depends(current_user)):
    """How many records would go: with one limit changed, or with the limits as they are."""
    retention = _service("retention", "Record keeping")
    changes = {}
    if key:
        try:
            retention.check_limit(key, days)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        changes = {key: days}
    kinds = await retention.preview(changes)
    return {"would_remove": sum(kinds.values()), "kinds": kinds}


class LimitRequest(BaseModel):
    key: str
    days: int
    confirm: bool = False


@router.put("/privacy/retention", tags=["security"])
async def retention_set(payload: LimitRequest, user: Dict[str, Any] = Depends(current_user)):
    """A limit for one kind of record. While tidying is on, one that removes records now needs confirm."""
    retention = _service("retention", "Record keeping")
    try:
        retention.check_limit(payload.key, payload.days)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    on = await retention.is_on()
    removes = (await retention.preview({payload.key: payload.days})).get(payload.key, 0) if on else 0
    if removes:
        await _may_delete()
        if not payload.confirm:
            raise HTTPException(409, detail={"needs_confirm": True, "would_remove": removes})
    changed = await retention.set_limit(payload.key, payload.days)
    removed = await retention.run(only=payload.key) if removes else {}
    return {"changed": changed, "removed": removed, "view": await retention.view()}


class TidyRequest(BaseModel):
    on: bool
    confirm: bool = False


@router.post("/privacy/retention/switch", tags=["security"])
async def retention_switch(payload: TidyRequest, user: Dict[str, Any] = Depends(current_user)):
    """Turn tidying on (removing what is already past its limit, so it asks) or off."""
    retention = _service("retention", "Record keeping")
    removed: Dict[str, int] = {}
    if payload.on:
        waiting = await retention.preview()
        if waiting:
            await _may_delete()
            if not payload.confirm:
                raise HTTPException(409, detail={"needs_confirm": True, "would_remove": sum(waiting.values()),
                                                 "kinds": waiting})
        await retention.switch(True)
        removed = await retention.run()
    else:
        await retention.switch(False)
    return {"removed": removed, "view": await retention.view()}
