"""Settings, permissions, integrations, modes, backup, export and deletion."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..container import container
from ..core.util import now_iso
from .deps import current_user

router = APIRouter()


# ===========================================================================
# settings
# ===========================================================================
@router.get("/settings", tags=["settings"])
async def get_settings(user: Dict[str, Any] = Depends(current_user)):
    return {
        "settings": await container.get("settings_store").all(),
        "config": container.settings.public_settings(),
    }


class SettingUpdate(BaseModel):
    value: Any


@router.put("/settings/{key}", tags=["settings"])
async def set_setting(
    key: str, payload: SettingUpdate, user: Dict[str, Any] = Depends(current_user)
):
    store = container.get("settings_store")
    value = await store.set(key, payload.value)
    await container.get("audit").record("settings.changed", subject=key, detail={"key": key})
    return {"key": key, "value": value}


@router.patch("/settings/{key}", tags=["settings"])
async def patch_setting(
    key: str, payload: Dict[str, Any], user: Dict[str, Any] = Depends(current_user)
):
    value = await container.get("settings_store").patch(key, payload)
    await container.get("audit").record("settings.changed", subject=key, detail={"key": key})
    return {"key": key, "value": value}


# -- 3.0 personality styles ---------------------------------------------------------------------
class StyleRequest(BaseModel):
    style: str


@router.get("/personality", tags=["settings"])
async def personality_styles(user: Dict[str, Any] = Depends(current_user)):
    """The styles, which one JARVIS is in ("" = the owner's own mix or description), and a sentence saying how."""
    from ..services import personality

    current = (await container.get("settings_store").get("personality", {})) or {}
    return {"styles": personality.listed(), "current": personality.style_of(current),
            "summary": personality.summary(current)}


@router.post("/personality/style", tags=["settings"])
async def personality_style(payload: StyleRequest, user: Dict[str, Any] = Depends(current_user)):
    from ..services import personality

    store = container.get("settings_store")
    done, said = await personality.apply_style(store, payload.style)
    if not done:
        raise HTTPException(status_code=400, detail=said)
    current = (await store.get("personality", {})) or {}
    await container.get("audit").record("personality.style", subject=personality.style_of(current) or payload.style,
                                        detail={"via": "screen"})
    return {"ok": True, "message": said, "current": personality.style_of(current),
            "summary": personality.summary(current)}


from ..services.shopping import UNDO_CHOICES  # noqa: E402


# -- 3.0 online: how JARVIS is reached, and the public link ---------------------------------------------
class LinkRequest(BaseModel):
    on: bool


def _online():
    online = container.get("online")
    if online is None:
        raise HTTPException(status_code=503, detail="The online settings aren't available.")
    return online


@router.get("/online", tags=["online"])
async def online_status(user: Dict[str, Any] = Depends(current_user)):
    return await _online().status()


@router.get("/online/brief", tags=["online"])
async def online_brief(user: Dict[str, Any] = Depends(current_user)):
    """No Tailscale call: what the screen's sign needs."""
    return await _online().brief()


@router.post("/online/link", tags=["online"])
async def online_link(payload: LinkRequest, user: Dict[str, Any] = Depends(current_user)):
    """The screen asks first (its own two-step button); turning it off always works."""
    online = _online()
    if payload.on:
        if not online.allowed():
            raise HTTPException(status_code=403, detail="A public link needs the “Public link” permission, and it's "
                                                        "off. Turn it on in Permissions if you want one.")
        done, said = await online.link_on("screen")
        if not done:
            raise HTTPException(status_code=409, detail=said)
    else:
        done, said = await online.link_off("screen")
    return {"ok": True, "message": said, **(await online.brief())}


# -- 3.0 ordering from trusted shops -------------------------------------------------------------------------
def _shopping():
    shopping = container.get("shopping")
    if shopping is None:
        raise HTTPException(status_code=503, detail="Ordering isn't available.")
    return shopping


@router.get("/shopping", tags=["shopping"])
async def shopping_status(user: Dict[str, Any] = Depends(current_user)):
    shopping = _shopping()
    config = await shopping.config()
    return {"config": config, "allowed": shopping.allowed(), "undo_choices": list(UNDO_CHOICES),
            "shops": [{"name": s.name, "title": s.title, "pretend": s.pretend, "can_cancel": s.can_cancel}
                      for s in shopping.shops()],
            "spent": shopping.spent_this_month(config["currency"]), "orders": shopping.log()[:30]}


@router.get("/shopping/held", tags=["shopping"])
async def shopping_held(user: Dict[str, Any] = Depends(current_user)):
    return {"held": _shopping().held()}


@router.post("/shopping/settings", tags=["shopping"])
async def shopping_settings(payload: Dict[str, Any], user: Dict[str, Any] = Depends(current_user)):
    allowed = {"alone", "per_order", "per_month", "currency", "trusted", "card", "undo_s"}
    done, said = await _shopping().configure({k: v for k, v in payload.items() if k in allowed}, via="screen")
    if not done:
        raise HTTPException(status_code=400, detail=said)
    return {"ok": True, "message": said}


class CancelOrder(BaseModel):
    id: str = ""


@router.post("/shopping/cancel", tags=["shopping"])
async def shopping_cancel(payload: CancelOrder, user: Dict[str, Any] = Depends(current_user)):
    done, said = await _shopping().cancel(payload.id, via="screen")
    if not done:
        raise HTTPException(status_code=409, detail=said)
    return {"ok": True, "message": said}


# -- 3.0 calls and texts (idea 18): the owner's own phone provider ------------------------------------------------
def _phone_line():
    line = container.get("phone_line")
    if line is None:
        raise HTTPException(status_code=503, detail="Calls and texts aren't available.")
    return line


@router.get("/phone/line", tags=["phone line"])
async def phone_line_status(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from .security_routes import at_the_pc

    return {**_phone_line().status(), "at_pc": at_the_pc(request)}


@router.post("/phone/line", tags=["phone line"])
async def phone_line_settings(payload: Dict[str, Any], request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A key, numbers, turning on, letting someone reply: at the PC only. Turning off and taking away: anywhere."""
    from ..services.phone_line import PhoneLineError
    from .security_routes import at_the_pc

    allowed = {"provider", "key", "agent_number", "owner_number", "on", "allow_reply", "stop_reply"}
    try:
        said = await _phone_line().configure({k: v for k, v in payload.items() if k in allowed},
                                             at_pc=at_the_pc(request), via="screen")
    except PhoneLineError as exc:
        raise HTTPException(status_code=403 if "at the PC" in str(exc) else 400, detail=str(exc))
    return {"ok": True, "message": said}


@router.post("/phone/line/hang-up", tags=["phone line"])
async def phone_line_hang_up(user: Dict[str, Any] = Depends(current_user)):
    ended = await _phone_line().end_calls("screen")
    return {"ok": True, "ended": ended, "message": f"Ended {ended} call(s)." if ended else "JARVIS isn't on a call."}


# -- 3.0 AI apps: the connector, and the cloud brain ---------------------------------------------------------------
def _apps():
    apps = container.get("ai_apps")
    if apps is None:
        raise HTTPException(status_code=503, detail="AI apps aren't available.")
    return apps


@router.get("/ai-apps", tags=["ai apps"])
async def ai_apps_status(user: Dict[str, Any] = Depends(current_user)):
    return await _apps().shown()


class DirectTools(BaseModel):
    on: bool


@router.post("/ai-apps/direct-tools", tags=["ai apps"])
async def ai_apps_direct_tools(payload: DirectTools, user: Dict[str, Any] = Depends(current_user)):
    await _apps().set_direct_tools(payload.on)
    return {"ok": True}


class Disconnect(BaseModel):
    id: str = ""


@router.post("/ai-apps/disconnect", tags=["ai apps"])
async def ai_apps_disconnect(payload: Disconnect, user: Dict[str, Any] = Depends(current_user)):
    gone = await _apps().disconnect(payload.id)
    return {"ok": True, "disconnected": gone}


class Brain(BaseModel):
    provider: str = ""
    model: str = ""
    key: Optional[str] = None


@router.post("/ai-apps/brain", tags=["ai apps"])
async def ai_apps_brain(payload: Brain, user: Dict[str, Any] = Depends(current_user)):
    """The key comes in once and is sealed at once; it is never sent back."""
    done, said = await _apps().set_brain(payload.provider, payload.model, payload.key)
    if not done:
        raise HTTPException(status_code=400, detail=said)
    return {"ok": True, "message": said}


@router.post("/settings/reset", tags=["settings"])
async def reset_settings(
    key: Optional[str] = None, user: Dict[str, Any] = Depends(current_user)
):
    return await container.get("settings_store").reset(key)


# ===========================================================================
# themes
# ===========================================================================
@router.get("/themes", tags=["settings"])
async def themes(user: Dict[str, Any] = Depends(current_user)):
    from ..services import themes as theme_presets

    current = await container.get("settings_store").get("theme", {})
    return {
        "themes": theme_presets.listing(),
        "active": current.get("preset", theme_presets.DEFAULT_THEME),
    }


@router.post("/themes/{key}/apply", tags=["settings"])
async def apply_theme(key: str, user: Dict[str, Any] = Depends(current_user)):
    """Apply a preset's palette while leaving the user's own display
    preferences (density, reduced motion, font scale) untouched."""
    from ..services import themes as theme_presets

    if key not in theme_presets.THEMES:
        raise HTTPException(
            status_code=404,
            detail=f"Unknown theme '{key}'. Available: {', '.join(theme_presets.THEMES)}.",
        )
    store = container.get("settings_store")
    updated = await store.patch("theme", {"preset": key, **theme_presets.palette(key)})
    await container.get("activity").record(
        f"Theme changed to {theme_presets.get(key)['name']}.", source="settings"
    )
    return {"key": key, "theme": updated}


# ===========================================================================
# permissions
# ===========================================================================
@router.get("/permissions", tags=["security"])
async def permissions(user: Dict[str, Any] = Depends(current_user)):
    return {"permissions": await container.get("permissions").list()}


class PermissionUpdate(BaseModel):
    enabled: bool
    minutes: Optional[int] = None          # a change for a while: it goes back by itself


@router.put("/permissions/{key}", tags=["security"])
async def set_permission(
    key: str, payload: PermissionUpdate, user: Dict[str, Any] = Depends(current_user)
):
    try:
        return await container.get("permissions").set(key, payload.enabled, minutes=payload.minutes)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.put("/permissions", tags=["security"])
async def set_permissions(
    payload: Dict[str, bool], user: Dict[str, Any] = Depends(current_user)
):
    return {"updated": await container.get("permissions").set_many(payload)}


@router.post("/permissions/revoke-all", tags=["security"])
async def revoke_all(user: Dict[str, Any] = Depends(current_user)):
    count = await container.get("permissions").revoke_all()
    return {"revoked": count, "message": "Every capability is now disabled."}


# ===========================================================================
# integrations
# ===========================================================================
@router.get("/integrations", tags=["integrations"])
async def integrations(user: Dict[str, Any] = Depends(current_user)):
    registry = container.get("integrations")
    return {"integrations": await registry.list(), "health": await registry.health()}


@router.post("/integrations/{key}/refresh", tags=["integrations"])
async def refresh_integration(key: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("integrations").refresh(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/integrations/refresh", tags=["integrations"])
async def refresh_all_integrations(user: Dict[str, Any] = Depends(current_user)):
    return {"status": await container.get("integrations").refresh_all()}


@router.post("/integrations/{key}/sync", tags=["integrations"])
async def sync_integration(key: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("integrations").sync(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/integrations/{key}/disconnect", tags=["integrations"])
async def disconnect_integration(key: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("integrations").disconnect(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ===========================================================================
# modes
# ===========================================================================
@router.get("/modes", tags=["modes"])
async def modes(user: Dict[str, Any] = Depends(current_user)):
    service = container.get("modes")
    return {"modes": await service.list(), "active": await service.active()}


@router.post("/modes/{key}/activate", tags=["modes"])
async def activate_mode(key: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("modes").activate(key)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


class ModeRequest(BaseModel):
    key: str
    name: str
    icon: str = ""
    config: Dict[str, Any] = {}


@router.post("/modes", tags=["modes"])
async def create_mode(payload: ModeRequest, user: Dict[str, Any] = Depends(current_user)):
    return await container.get("modes").create(payload.key, payload.name, payload.config, payload.icon)


@router.delete("/modes/{key}", tags=["modes"])
async def delete_mode(key: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return {"deleted": await container.get("modes").delete(key)}
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


# ===========================================================================
# backup / export / delete
# ===========================================================================
@router.get("/backups", tags=["data"])
async def backups(user: Dict[str, Any] = Depends(current_user)):
    rows = await container.get("db").fetch_all("SELECT * FROM backups ORDER BY ts DESC LIMIT 50")
    for row in rows:
        row["verified"] = bool(row["verified"])
        row["exists"] = Path(row["path"]).exists()
    return {"backups": rows}


@router.post("/backups", tags=["data"])
async def create_backup(user: Dict[str, Any] = Depends(current_user)):
    """Runs as a background task so a large database doesn't block the request."""
    record = await container.get("tasks").create(
        name="Manual backup", task_type="backup", params={"note": "manual"}, priority="high"
    )
    return {"task_id": record["id"], "message": "Backup started. Watch the task for progress."}


@router.get("/export", tags=["data"])
async def export_data(
    include: str = Query("all", description="Comma-separated: conversations,tasks,memory,settings,logs"),
    user: Dict[str, Any] = Depends(current_user),
):
    """Export local data as JSON. Nothing leaves the machine unless the user
    downloads the file themselves."""
    db = container.get("db")
    wanted = {p.strip() for p in include.split(",")} if include != "all" else {
        "conversations", "tasks", "memory", "settings", "logs", "projects", "contacts",
        "calendar", "automations", "schedules",
    }
    payload: Dict[str, Any] = {"exported_at": now_iso(), "version": "1.0.0"}

    if "conversations" in wanted:
        payload["conversations"] = await db.fetch_all("SELECT * FROM conversations")
        payload["messages"] = await db.fetch_all(
            "SELECT id, conversation_id, role, text, created_at, model FROM messages")
    if "tasks" in wanted:
        payload["tasks"] = await db.fetch_all("SELECT * FROM tasks")
    if "memory" in wanted:
        payload["memory"] = await db.fetch_all("SELECT * FROM memory")
    if "settings" in wanted:
        payload["settings"] = await container.get("settings_store").all()
        payload["permissions"] = await container.get("permissions").list()
    if "logs" in wanted:
        payload["activity"] = await db.fetch_all(
            "SELECT * FROM activity_log ORDER BY id DESC LIMIT 5000")
    if "projects" in wanted:
        payload["projects"] = await db.fetch_all("SELECT * FROM projects")
        payload["project_items"] = await db.fetch_all("SELECT * FROM project_items")
    if "contacts" in wanted:
        payload["contacts"] = await db.fetch_all("SELECT * FROM contacts")
    if "calendar" in wanted:
        payload["calendar_events"] = await db.fetch_all("SELECT * FROM calendar_events")
    if "automations" in wanted:
        payload["automations"] = await db.fetch_all("SELECT * FROM automations")
    if "schedules" in wanted:
        payload["schedules"] = await db.fetch_all("SELECT * FROM schedules")

    await container.get("audit").record("data.exported", detail={"include": sorted(wanted)})
    return JSONResponse(
        content=json.loads(json.dumps(payload, default=str)),
        headers={"Content-Disposition": f'attachment; filename="jarvis_export_{now_iso()[:10]}.json"'},
    )


DELETABLE = {
    "conversations": ["DELETE FROM messages", "DELETE FROM conversations", "DELETE FROM days"],
    "tasks": ["DELETE FROM task_logs", "DELETE FROM task_deps", "DELETE FROM tasks"],
    "memory": ["DELETE FROM memory"],
    "logs": ["DELETE FROM activity_log"],
    "metrics": ["DELETE FROM metrics"],
    "notifications": ["DELETE FROM notifications"],
    "commands": ["DELETE FROM commands"],
    "communications": ["DELETE FROM communications"],
    "audit": ["DELETE FROM audit_log"],
}


@router.get("/data/deletable", tags=["data"])
async def deletable(user: Dict[str, Any] = Depends(current_user)):
    db = container.get("db")
    counts = await db.table_counts()
    return {"categories": [
        {
            "key": key,
            "tables": [statement.split()[-1] for statement in statements],
            "rows": sum(counts.get(statement.split()[-1], 0) for statement in statements),
        }
        for key, statements in DELETABLE.items()
    ]}


@router.delete("/data/{category}", tags=["data"])
async def delete_data(category: str, request: Request, user: Dict[str, Any] = Depends(current_user)):
    statements = DELETABLE.get(category)
    if statements is None:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown category. Deletable: {', '.join(sorted(DELETABLE))}.",
        )
    # Erasing records is deleting: from a device only with its "delete files" switch on, and the
    # audit log -- the record of what happened, including this -- only at the PC itself.
    from .device_guard import device_may
    from .security_routes import at_the_pc

    if category == "audit" and not at_the_pc(request):
        raise HTTPException(403, "The audit log can only be erased at the PC itself.")
    await device_may("delete").dependency()
    db = container.get("db")
    removed = 0
    for statement in statements:
        removed += await db.execute(statement)
    await container.get("audit").record(
        "data.deleted", subject=category, detail={"rows": removed}, result="ok"
    )
    return {"category": category, "rows_deleted": removed}
