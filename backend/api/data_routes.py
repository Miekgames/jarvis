"""Memory, notifications, calendar, contacts, projects, files and search."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from .device_guard import device_may
from ..container import container
from ..core.util import new_id, now_iso, truncate
from ..db.database import dumps, loads
from ..services.files import PathNotAllowed
from .deps import current_user

router = APIRouter()


# ===========================================================================
# memory
# ===========================================================================
class MemoryRequest(BaseModel):
    value: str
    category: str = "general"
    key: str = ""
    importance: int = 3
    pinned: bool = False
    lasts: str = ""          # "this week", "until 2026-12-10": only true for a while


class MemoryAnswer(BaseModel):
    right: bool = True       # false: "this is wrong" -- out of use, and not picked up again


@router.get("/memory", tags=["memory"])
async def list_memory(
    category: Optional[str] = None,
    search: Optional[str] = None,
    status: str = Query("current", pattern="^(current|assumed|history|all)$"),
    user: Dict[str, Any] = Depends(current_user),
):
    """`status`: current (what JARVIS uses), assumed (picked up, not confirmed),
    history (replaced, expired or said to be wrong), or all."""
    store = container.get("memory")
    return {"memories": await store.list(category, 500, search, status=None if status == "all" else status),
            "stats": await store.stats()}


@router.post("/memory", tags=["memory"])
async def create_memory(payload: MemoryRequest, user: Dict[str, Any] = Depends(current_user)):
    from ..ai.memory_care import until_from

    try:
        return await container.get("memory").remember(
            payload.value, payload.category, payload.key, payload.importance,
            source="user", pinned=payload.pinned, expires_at=until_from(payload.lasts) if payload.lasts else None,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@router.post("/memory/{memory_id}/restore", tags=["memory"])
async def restore_memory(memory_id: str, user: Dict[str, Any] = Depends(current_user)):
    """Back from history; whatever had replaced it goes to history in turn."""
    restored, demoted = await container.get("memory").restore(memory_id)
    if restored is None:
        raise HTTPException(status_code=404, detail="No such memory.")
    await container.get("audit").record("memory.restored", subject=memory_id,
                                        detail={"demoted": (demoted or {}).get("id", "")})
    return {"restored": restored, "demoted": demoted}


@router.post("/memory/{memory_id}/answer", tags=["memory"])
async def answer_memory(memory_id: str, payload: MemoryAnswer, user: Dict[str, Any] = Depends(current_user)):
    """The owner says an assumption is right (confirmed) or wrong (rejected)."""
    store = container.get("memory")
    changed = await (store.confirm([memory_id]) if payload.right else store.reject([memory_id]))
    if not changed:
        raise HTTPException(status_code=404, detail="No such current memory.")
    await container.get("audit").record("memory.confirmed" if payload.right else "memory.rejected",
                                        subject=memory_id)
    return await store.get(memory_id)


@router.patch("/memory/{memory_id}", tags=["memory"])
async def update_memory(
    memory_id: str, payload: Dict[str, Any], user: Dict[str, Any] = Depends(current_user)
):
    record = await container.get("memory").update(memory_id, **payload)
    if not record:
        raise HTTPException(status_code=404, detail="No such memory.")
    return record


@router.delete("/memory/{memory_id}", tags=["memory"])
async def delete_memory(memory_id: str, user: Dict[str, Any] = Depends(current_user)):
    return {"deleted": await container.get("memory").forget(memory_id)}


@router.delete("/memory", tags=["memory"])
async def clear_memory(
    category: Optional[str] = None, user: Dict[str, Any] = Depends(current_user)
):
    removed = await container.get("memory").clear(category)
    await container.get("audit").record(
        "data.deleted", subject="memory", detail={"category": category, "rows": removed}
    )
    return {"removed": removed}


# ===========================================================================
# earlier days (3.0)
# ===========================================================================
@router.get("/days", tags=["memory"])
async def earlier_days(user: Dict[str, Any] = Depends(current_user)):
    days = container.get("days")
    if days is None:
        return {"on": False, "days": [], "today": None}
    return {"on": await days.on(), "days": await days.listed(), "today": await days.today()}


@router.delete("/days/{day}", tags=["memory"])
async def forget_day(day: str, user: Dict[str, Any] = Depends(current_user)):
    import re as _re

    days = container.get("days")
    if days is None or not _re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise HTTPException(status_code=404, detail="No such day.")
    await days.forget(day, day)
    await container.get("audit").record("days.forget", subject=day, detail={"days": 1})
    return {"forgotten": day}


# ===========================================================================
# timeline
# ===========================================================================
class TimelineRequest(BaseModel):
    title: str
    when: str = ""           # "yesterday", "March 4", "2026-03-04"; today when empty
    detail: str = ""


@router.get("/timeline", tags=["memory"])
async def list_timeline(
    period: str = "",
    about: str = "",
    kinds: str = "",
    user: Dict[str, Any] = Depends(current_user),
):
    """Newest first. `period`: "March", "last month", "2025"...; `kinds`: comma-separated
    life, journal, goal, project, task, calendar."""
    from ..ai.memory_care import period_range
    from ..intelligence.timeline import KINDS

    start, end = period_range(period) if period else (None, None)
    wanted = [k for k in kinds.split(",") if k in KINDS] or None
    events = await container.get("timeline").events(start, end, wanted, about, limit=300)
    return {"events": events, "from": start, "to": end, "kinds": list(KINDS)}


@router.post("/timeline", tags=["memory"])
async def add_timeline(payload: TimelineRequest, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("timeline").add(payload.title, payload.when, payload.detail,
                                                   kind="life", source="said")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/timeline/{event_id}", tags=["memory"])
async def delete_timeline(event_id: str, user: Dict[str, Any] = Depends(current_user)):
    """Only events kept on the timeline itself; goals, projects and calendar events
    are removed where they live."""
    removed = await container.get("timeline").remove(event_id)
    if not removed:
        raise HTTPException(status_code=404, detail="No such timeline entry.")
    await container.get("audit").record("data.deleted", subject="timeline", detail={"id": event_id})
    return {"deleted": True}


# ===========================================================================
# notifications
# ===========================================================================
@router.get("/notifications", tags=["notifications"])
async def list_notifications(
    include_dismissed: bool = False,
    limit: int = Query(100, le=500),
    user: Dict[str, Any] = Depends(current_user),
):
    service = container.get("notifications")
    return {
        "notifications": await service.list(include_dismissed, limit),
        "unread": await service.unread_count(),
    }


@router.get("/notifications/summary", tags=["notifications"])
async def notification_summary(user: Dict[str, Any] = Depends(current_user)):
    return await container.get("notifications").summarise(container.get("orchestrator"))


class NotificationRequest(BaseModel):
    title: str
    body: str = ""
    priority: str = "normal"


@router.post("/notifications", tags=["notifications"])
async def create_notification(
    payload: NotificationRequest, user: Dict[str, Any] = Depends(current_user)
):
    return await container.get("notifications").create(
        payload.title, payload.body, payload.priority, source="user"
    )


@router.get("/notifications/learned", tags=["notifications"])
async def notifications_learned(user: Dict[str, Any] = Depends(current_user)):
    """Kinds of notification that now come in quieter (or at normal) because of how you
    dealt with the last few, and why."""
    service = container.get("notifications")
    rules = await container.get("settings_store").get("notifications", {}) or {}
    return {"learning": bool(rules.get("learn", True)), "learned": await service.learned_all()}


class ForgetLearnedRequest(BaseModel):
    kind: str


@router.post("/notifications/learned/forget", tags=["notifications"])
async def notifications_forget_learned(payload: ForgetLearnedRequest,
                                       user: Dict[str, Any] = Depends(current_user)):
    return await container.get("notifications").forget_learned(payload.kind)


@router.post("/notifications/{notification_id}/{action}", tags=["notifications"])
async def notification_action(
    notification_id: str,
    action: str,
    minutes: int = Query(15),
    user: Dict[str, Any] = Depends(current_user),
):
    service = container.get("notifications")
    if action == "read":
        return await service.mark_read(notification_id)
    if action == "dismiss":
        return await service.dismiss(notification_id)
    if action == "snooze":
        return await service.snooze(notification_id, minutes)
    raise HTTPException(status_code=400, detail=f"Unknown action '{action}'.")


@router.post("/notifications/read-all", tags=["notifications"])
async def read_all(user: Dict[str, Any] = Depends(current_user)):
    return {"updated": await container.get("notifications").mark_all_read()}


@router.delete("/notifications", tags=["notifications"])
async def clear_notifications(user: Dict[str, Any] = Depends(current_user)):
    return {"removed": await container.get("notifications").clear()}


# ===========================================================================
# calendar
# ===========================================================================
class EventRequest(BaseModel):
    title: str
    start_at: str
    end_at: Optional[str] = None
    location: str = ""
    link: str = ""
    description: str = ""
    attendees: List[str] = []
    all_day: bool = False
    repeat: Optional[Any] = None          # a rule (services/calendar_repeat.py) or words: "every Tuesday"
    alert: Optional[int] = None           # minutes before; None = the usual 15 and 5, 0 = none


def _rule(value: Any, start_at: str) -> Optional[Dict[str, Any]]:
    from ..core.util import parse_iso
    from ..services import calendar_repeat

    if not value:
        return None
    if isinstance(value, dict):
        return calendar_repeat.clean(value)
    moment = parse_iso(start_at)
    first = moment.astimezone().date() if moment and "T" in str(start_at) else (moment.date() if moment else None)
    rule = calendar_repeat.from_words(str(value), first) if first else None
    if rule is None and str(value).strip().lower() not in ("none", "no", "once", ""):
        raise HTTPException(status_code=400, detail=f"I couldn't follow “{value}” as a repeat.")
    return rule


async def _birthdays_between(first, last) -> List[Dict[str, Any]]:
    """Birthdays from "get to know you", as all-day entries (read only; changed there)."""
    from datetime import date as _date, timedelta as _td

    about = container.get("about_you")
    if about is None:
        return []
    try:
        people = await about.birthday_list()
    except Exception:
        return []
    out = []
    for item in people:
        for year in range(first.year, last.year + 1):
            try:
                day = _date(year, item["month"], item["day"])
            except ValueError:
                day = _date(year, 2, 28)
            if first <= day <= last:
                who = "Your" if item["who"] == "you" else (item["who"][:1].upper() + item["who"][1:] + "'s")
                out.append({"id": f"birthday:{item['who']}:{day.isoformat()}", "kind": "birthday", "all_day": True,
                            "title": f"{who} birthday", "day": day.isoformat(),
                            "end_day": (day + _td(days=1)).isoformat(), "readonly": True})
    return out


@router.get("/calendar", tags=["calendar"])
async def calendar(
    range: str = Query("upcoming"),
    limit: int = Query(50, le=200),
    start: Optional[str] = Query(None, alias="from", description="first day, YYYY-MM-DD"),
    end: Optional[str] = Query(None, alias="to", description="last day, YYYY-MM-DD"),
    user: Dict[str, Any] = Depends(current_user),
):
    from datetime import date as _date, time as _time, timedelta as _td

    from ..services.calendar import wall

    service = container.get("calendar")
    if start:
        try:
            first = _date.fromisoformat(start[:10])
            last = _date.fromisoformat((end or start)[:10])
        except ValueError:
            raise HTTPException(status_code=400, detail="Days are written YYYY-MM-DD.")
        if (last - first).days > 62 or last < first:
            raise HTTPException(status_code=400, detail="At most two months at a time.")
        events = await service.occurrences(wall(first, _time(0)), wall(last + _td(days=1), _time(0)))
        return {"events": events, "birthdays": await _birthdays_between(first, last), "stats": await service.stats()}
    if range == "today":
        events = await service.today()
    elif range == "week":
        events = await service.upcoming(limit, hours=24 * 7)
    else:
        events = await service.upcoming(limit)
    return {"events": events, "stats": await service.stats()}


class EventWords(BaseModel):
    words: str


@router.post("/calendar/understand", tags=["calendar"])
async def understand_event(payload: EventWords, user: Dict[str, Any] = Depends(current_user)):
    """What "dentist on Friday at 3pm" would add, for the screen to show before it's added."""
    from ..ai.tools.calendar_tools import describe_new
    from ..services.calendar_words import new_event

    made = new_event(payload.words[:300])
    if made is None:
        raise HTTPException(status_code=400, detail="I couldn't tell the name and the day from that. Try “the "
                                                    "dentist on Friday at 3pm”.")
    return {"event": made.args(), "says": describe_new(made), "assumed": made.assumed}


@router.post("/calendar", tags=["calendar"])
async def create_event(payload: EventRequest, user: Dict[str, Any] = Depends(current_user)):
    fields = payload.dict()
    fields["repeat"] = _rule(fields.get("repeat"), payload.start_at)
    try:
        return await container.get("calendar").create(**fields)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def _editable(record: Dict[str, Any]) -> None:
    if not record:
        raise HTTPException(status_code=404, detail="No such event.")
    if str(record.get("source") or "").startswith("feed:"):
        raise HTTPException(status_code=409, detail="That event comes from a calendar you linked; change it there.")


@router.patch("/calendar/{event_id}", tags=["calendar"])
async def update_event(
    event_id: str, payload: Dict[str, Any], which: str = Query("this"),
    user: Dict[str, Any] = Depends(current_user),
):
    """An id with "@day" is one time a repeating event happens: which=this changes that time only, all changes
    every time (the series)."""
    from ..services.calendar import split_id

    service = container.get("calendar")
    _editable(await service.get(event_id))
    if "repeat" in payload:
        payload["repeat"] = _rule(payload["repeat"], payload.get("start_at") or (await service.get(event_id)).get("start_at", ""))
    series, day = split_id(event_id)
    try:
        if day is not None and which == "all":
            return await service.update_every_time(event_id, **payload)
        return await service.update(event_id, **payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/calendar/{event_id}", tags=["calendar"])
async def delete_event(event_id: str, which: str = Query("this"), user: Dict[str, Any] = Depends(current_user)):
    """which: this (that time only, for one of a repeating event's), following (that one and after), all."""
    from ..services.calendar import split_id

    service = container.get("calendar")
    _editable(await service.get(event_id))
    series, day = split_id(event_id)
    if day is not None and which == "all":
        return {"deleted": await service.delete(series)}
    if day is not None and which == "following":
        return {"deleted": bool(await service.end_series(series, day))}
    return {"deleted": await service.delete(event_id)}


@router.get("/calendar/file.ics", tags=["calendar"])
async def export_calendar(user: Dict[str, Any] = Depends(current_user)):
    """Everything on JARVIS's own calendar as one .ics file (linked calendars aren't included: they're theirs)."""
    from fastapi.responses import Response

    from ..services.calendar_files import write_ics

    service = container.get("calendar")
    rows = await service.db.fetch_all("SELECT id FROM calendar_events WHERE source NOT LIKE 'feed:%' ORDER BY start_at")
    events = [await service.get(row["id"]) for row in rows]
    return Response(write_ics(events), media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="JARVIS calendar.ics"'})


class CalendarFile(BaseModel):
    text: str


@router.post("/calendar/import", tags=["calendar"])
async def import_calendar(payload: CalendarFile, user: Dict[str, Any] = Depends(current_user)):
    """An .ics file's events onto the calendar (the same file again brings them up to date, by UID)."""
    from ..services.calendar_files import read_ics

    if len(payload.text) > 5 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="That file is bigger than 5 MB.")
    found = read_ics(payload.text)
    if not found["events"]:
        raise HTTPException(status_code=400, detail="There are no events in that file (is it an .ics calendar file?).")
    result = await container.get("calendar").sync_external(found["events"], "ics")
    said = f"{result['created']} added, {result['updated']} brought up to date."
    if found["once_only"]:
        said += (f" {len(found['once_only'])} repeat{'s' if len(found['once_only']) != 1 else ''} I can't follow exactly "
                 f"came in as the first time only ({', '.join(found['once_only'][:3])}).")
    return {**result, "once_only": found["once_only"], "message": said}


class FeedRequest(BaseModel):
    url: str
    name: str = ""


@router.get("/calendar/feeds", tags=["calendar"])
async def calendar_feeds(request: Request, user: Dict[str, Any] = Depends(current_user)):
    from .security_routes import at_the_pc

    feeds = container.get("calendar_feeds")
    return {"feeds": await feeds.list() if feeds is not None else [], "at_pc": at_the_pc(request),
            "running": feeds is not None}


@router.post("/calendar/feeds", tags=["calendar"])
async def add_calendar_feed(payload: FeedRequest, request: Request, user: Dict[str, Any] = Depends(current_user)):
    """Linking a calendar by its private address: at the PC itself only (the address is a key to that calendar)."""
    from .security_routes import at_the_pc
    from ..services.calendar_files import FeedError

    if not at_the_pc(request):
        raise HTTPException(status_code=403, detail="Link a calendar at the PC itself: its private address is a key "
                                                    "to that calendar. You can unlink one from anywhere.")
    feeds = container.get("calendar_feeds")
    if feeds is None:
        raise HTTPException(status_code=503, detail="Linked calendars aren't running.")
    try:
        return await feeds.add(payload.url, payload.name)
    except FeedError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/calendar/feeds/refresh", tags=["calendar"])
async def refresh_calendar_feeds(user: Dict[str, Any] = Depends(current_user)):
    feeds = container.get("calendar_feeds")
    return {"feeds": await feeds.refresh() if feeds is not None else []}


@router.delete("/calendar/feeds/{feed_id}", tags=["calendar"])
async def remove_calendar_feed(feed_id: str, user: Dict[str, Any] = Depends(current_user)):
    feeds = container.get("calendar_feeds")
    if feeds is None or not await feeds.remove(feed_id):
        raise HTTPException(status_code=404, detail="No such linked calendar.")
    return {"removed": True}


# ===========================================================================
# contacts
# ===========================================================================
class ContactRequest(BaseModel):
    name: str
    phone: str = ""
    email: str = ""
    organization: str = ""
    notes: str = ""
    tags: List[str] = []


@router.get("/contacts", tags=["contacts"])
async def contacts(search: Optional[str] = None, user: Dict[str, Any] = Depends(current_user)):
    sql = "SELECT * FROM contacts"
    params: List[Any] = []
    if search:
        sql += " WHERE name LIKE ? OR email LIKE ? OR organization LIKE ?"
        params.extend([f"%{search}%"] * 3)
    sql += " ORDER BY name LIMIT 500"
    rows = await container.get("db").fetch_all(sql, params)
    for row in rows:
        row["tags"] = loads(row.get("tags"), [])
    return {"contacts": rows}


@router.post("/contacts", tags=["contacts"])
async def create_contact(payload: ContactRequest, user: Dict[str, Any] = Depends(current_user)):
    contact_id = new_id("con")
    await container.get("db").execute(
        "INSERT INTO contacts (id, name, phone, email, organization, notes, tags, created_at,"
        " updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (contact_id, payload.name, payload.phone, payload.email, payload.organization,
         payload.notes, dumps(payload.tags), now_iso(), now_iso()),
    )
    return {"id": contact_id, **payload.dict()}


@router.patch("/contacts/{contact_id}", tags=["contacts"])
async def update_contact(
    contact_id: str, payload: Dict[str, Any], user: Dict[str, Any] = Depends(current_user)
):
    allowed = {"name", "phone", "email", "organization", "notes", "tags"}
    updates = {k: v for k, v in payload.items() if k in allowed}
    if "tags" in updates:
        updates["tags"] = dumps(updates["tags"])
    if not updates:
        return {"ok": True}
    assignments = ", ".join(f"{key} = ?" for key in updates)
    await container.get("db").execute(
        f"UPDATE contacts SET {assignments}, updated_at = ? WHERE id = ?",
        (*updates.values(), now_iso(), contact_id),
    )
    return {"ok": True}


@router.delete("/contacts/{contact_id}", tags=["contacts"])
async def delete_contact(contact_id: str, user: Dict[str, Any] = Depends(current_user)):
    deleted = await container.get("db").execute("DELETE FROM contacts WHERE id = ?", (contact_id,))
    return {"deleted": bool(deleted)}


@router.get("/communications", tags=["contacts"])
async def communications(limit: int = Query(100, le=500), user: Dict[str, Any] = Depends(current_user)):
    rows = await container.get("db").fetch_all(
        "SELECT * FROM communications ORDER BY ts DESC LIMIT ?", (limit,)
    )
    for row in rows:
        row["meta"] = loads(row.get("meta"), {})
    return {"communications": rows}


# ===========================================================================
# projects
# ===========================================================================
class ProjectRequest(BaseModel):
    name: str
    description: str = ""
    deadline: Optional[str] = None
    color: str = "#4dd8ff"


@router.get("/projects", tags=["projects"])
async def projects(user: Dict[str, Any] = Depends(current_user)):
    db = container.get("db")
    rows = await db.fetch_all("SELECT * FROM projects ORDER BY updated_at DESC")
    for row in rows:
        row["task_count"] = int(await db.fetch_value(
            "SELECT COUNT(*) FROM tasks WHERE project_id = ?", (row["id"],), default=0))
        row["item_count"] = int(await db.fetch_value(
            "SELECT COUNT(*) FROM project_items WHERE project_id = ?", (row["id"],), default=0))
    return {"projects": rows}


@router.post("/projects", tags=["projects"])
async def create_project(payload: ProjectRequest, user: Dict[str, Any] = Depends(current_user)):
    project_id = new_id("prj")
    await container.get("db").execute(
        "INSERT INTO projects (id, name, description, status, deadline, color, created_at, updated_at)"
        " VALUES (?,?,?,'active',?,?,?,?)",
        (project_id, payload.name, payload.description, payload.deadline, payload.color,
         now_iso(), now_iso()),
    )
    return {"id": project_id, **payload.dict()}


@router.get("/projects/{project_id}", tags=["projects"])
async def project_detail(project_id: str, user: Dict[str, Any] = Depends(current_user)):
    db = container.get("db")
    project = await db.fetch_one("SELECT * FROM projects WHERE id = ?", (project_id,))
    if not project:
        raise HTTPException(status_code=404, detail="No such project.")
    return {
        "project": project,
        "items": await db.fetch_all(
            "SELECT * FROM project_items WHERE project_id = ? ORDER BY created_at DESC", (project_id,)),
        "tasks": await container.get("tasks").list(project_id=project_id),
        "conversations": await db.fetch_all(
            "SELECT id, title, updated_at FROM conversations WHERE project_id = ?"
            " ORDER BY updated_at DESC LIMIT 20", (project_id,)),
        "events": await db.fetch_all(
            "SELECT * FROM calendar_events WHERE description LIKE ? ORDER BY start_at LIMIT 10",
            (f"%{project['name']}%",)),
    }


@router.delete("/projects/{project_id}", tags=["projects"])
async def delete_project(project_id: str, user: Dict[str, Any] = Depends(current_user)):
    deleted = await container.get("db").execute("DELETE FROM projects WHERE id = ?", (project_id,))
    return {"deleted": bool(deleted)}


class ProjectItemRequest(BaseModel):
    kind: str = "note"
    title: str = ""
    body: str = ""
    ref_id: str = ""


@router.post("/projects/{project_id}/items", tags=["projects"])
async def add_project_item(
    project_id: str, payload: ProjectItemRequest, user: Dict[str, Any] = Depends(current_user)
):
    await container.get("db").execute(
        "INSERT INTO project_items (project_id, kind, ref_id, title, body, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (project_id, payload.kind, payload.ref_id, payload.title or truncate(payload.body, 60),
         payload.body, now_iso()),
    )
    return {"ok": True}


# ===========================================================================
# files
# ===========================================================================
@router.get("/files/roots", tags=["files"])
async def file_roots(user: Dict[str, Any] = Depends(current_user)):
    return {"roots": container.get("files").roots_info()}


@router.get("/files/list", tags=["files"])
async def list_files(path: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("files").list_dir(path)
    except (PathNotAllowed, NotADirectoryError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/files/search", tags=["files"])
async def search_files(
    pattern: str,
    root: Optional[str] = None,
    content: bool = False,
    limit: int = Query(40, le=100),
    user: Dict[str, Any] = Depends(current_user),
):
    try:
        return {"matches": await container.get("files").search(pattern, root, limit, content)}
    except PathNotAllowed as exc:
        raise HTTPException(status_code=403, detail=str(exc))


@router.get("/files/read", tags=["files"])
async def read_file(path: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("files").read(path)
    except (PathNotAllowed, FileNotFoundError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/files/trash", tags=["files"])
async def trash(user: Dict[str, Any] = Depends(current_user)):
    return {"items": await container.get("files").trash_contents()}


@router.delete("/files/trash", tags=["files"], dependencies=[device_may("delete")])
async def empty_trash(user: Dict[str, Any] = Depends(current_user)):
    removed = await container.get("files").empty_trash()
    await container.get("audit").record("data.deleted", subject="trash", detail={"items": removed})
    return {"removed": removed}


# ===========================================================================
# universal search
# ===========================================================================
@router.get("/search", tags=["search"])
async def universal_search(
    q: str = Query(..., min_length=1),
    sources: str = "",
    limit: int = Query(40, le=200),
    user: Dict[str, Any] = Depends(current_user),
):
    """Search everything JARVIS holds: conversations, notes, memory, research, checklists,
    reminders, calendar, contacts, tasks, files and more (services/search.py). A source that
    couldn't be searched is named, never silently empty."""
    service = container.get("search")
    if service is None:
        raise HTTPException(status_code=503, detail="Search isn't available.")
    from ..services import show_mode

    if show_mode.is_on(container.get("settings_store")):
        raise HTTPException(status_code=403, detail=show_mode.HIDDEN)
    wanted = [x.strip() for x in sources.split(",") if x.strip()] or None
    return await service.search(q, wanted, limit)
