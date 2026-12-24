"""Widgets on the main screen, and the timers that are running (2.4).

The page draws what these give it and sends back where a card was dragged. Adding, removing and presets go
through the same code as saying them. A widget taken off here can be taken back with "undo that" too.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..container import container
from ..services import custom_pages, last_action, timers
from ..services import widgets as w
from ..services.mood import MOODS
from .deps import current_user

router = APIRouter()

WEATHER_KEPT_S = 15 * 60
_weather: Dict[str, Any] = {}             # place -> (when, what it said)


def _shelf() -> Any:
    shelf = container.get("widgets")
    if shelf is None:
        raise HTTPException(503, "Widgets aren't available yet.")
    return shelf


def _context() -> Any:
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    return orchestrator.registry.context


def _missing(exc: KeyError) -> HTTPException:
    return HTTPException(404, str(exc).strip("'\""))


class Add(BaseModel):
    kind: str = ""
    what: str = ""                        # in words: "counts my pushups today"
    settings: Dict[str, Any] = {}
    title: str = ""


class Place(BaseModel):
    id: str
    x: int
    y: int
    w: int
    h: int


class Arrange(BaseModel):
    places: List[Place]
    small: bool = False


class Screen(BaseModel):
    rows: int


class Change(BaseModel):
    title: Optional[str] = None
    settings: Optional[Dict[str, Any]] = None


class Preset(BaseModel):
    name: str
    moods: Optional[List[str]] = None


async def _all() -> Dict[str, Any]:
    shelf = _shelf()
    presets = [{k: p[k] for k in ("name", "widgets", "moods")} for p in await shelf.presets()]
    shown = await shelf.all()
    # One each of a kind there's only ever one of ("Now playing"), and none while it's on the screen.
    seen, removed = {s["kind"] for s in shown}, []
    for r in (await shelf.all(hidden=True))[::-1]:
        if w.KINDS[r["kind"]].many or r["kind"] not in seen:
            removed.append({"id": r["id"], "title": r["title"], "kind": r["kind"]})
            seen.add(r["kind"])
    from ..services import show_mode

    kinds = w.offered()                                        # the Santa tracker only at Christmas
    if show_mode.is_on(container.get("settings_store")):       # the private ones aren't sent at all; their places are kept
        shown, removed = [s for s in shown if s["kind"] in show_mode.SAFE_WIDGETS], []
        kinds = {name: k for name, k in kinds.items() if name in show_mode.SAFE_WIDGETS}
    return {"widgets": shown, "removed": removed[:12],
            "kinds": [{"kind": name, "label": k.label, "about": k.about, "many": k.many, "w": k.w, "h": k.h,
                       "min_w": k.min_w, "min_h": k.min_h} for name, k in kinds.items()],
            "presets": presets}


@router.get("/widgets", tags=["widgets"])
async def widgets(user: Dict[str, Any] = Depends(current_user)):
    return await _all()


@router.post("/widgets", tags=["widgets"])
async def add(body: Add, user: Dict[str, Any] = Depends(current_user)):
    """One of the kinds there are, or `what` in words (a new one is designed from the page parts)."""
    from ..ai.tools.widget_tools import put_up, what_kind

    shelf, context = _shelf(), _context()
    made = None
    try:
        if body.what.strip():
            put = await put_up(context, body.what.strip(), title=body.title)
            widget, made = put["widget"], put["made"]
        elif body.kind in ("counter", "checklist") and not body.settings:
            found = await what_kind(context, body.kind)
            widget, made = await shelf.add(found["kind"], title=body.title or found["title"], settings=found["settings"]), found.get("made")
        else:
            widget = await shelf.add(body.kind, title=body.title, settings=body.settings)
    except (w.WidgetError, custom_pages.PageError) as exc:
        raise HTTPException(400, str(exc))

    async def undo() -> str:
        await shelf.remove(widget["id"])
        return ""
    last_action.note(last_action.Action("add_widget", f"Added the {widget['title']} widget", undo=undo, added=True))
    return {"widget": widget, "made": bool(made)}


@router.post("/widgets/layout", tags=["widgets"])
async def arrange(body: Arrange, user: Dict[str, Any] = Depends(current_user)):
    """Where the cards are after a drag or a resize."""
    await _shelf().arrange([p.dict() for p in body.places], small=body.small)
    return await _all()


@router.post("/widgets/reset", tags=["widgets"])
async def reset(user: Dict[str, Any] = Depends(current_user)):
    shelf = _shelf()
    gone = await shelf.reset()

    async def undo() -> str:
        for widget in gone:
            await shelf.bring_back(widget["id"])
        return ""
    if gone:
        last_action.note(last_action.Action("remove_widget", "Took every widget off the screen", undo=undo, removed=True))
    return {"removed": len(gone)}


@router.get("/widgets/weather", tags=["widgets"])
async def weather(place: str = Query("", max_length=60), user: Dict[str, Any] = Depends(current_user)):
    """The weather now, asked for at most every fifteen minutes however many screens show it."""
    if not container.get("permissions").allowed("web.fetch"):
        return {"ok": False, "message": "Reading web pages is off in Permissions, so I can't look up the weather."}
    service, key = container.get("weather"), place.strip().lower()
    if service is None:
        return {"ok": False, "message": "The weather isn't available."}
    if not key and hasattr(service, "place"):
        key = f"home: {await service.place()}"              # another city set as home is another answer
    store = container.get("settings_store")
    if store is not None:
        key += f" | {await store.get('weather_units', '') or 'by place'}"     # °F / °C chosen: another answer
    kept = _weather.get(key)
    if kept is not None and time.monotonic() - kept[0] < WEATHER_KEPT_S:
        return kept[1]
    found = await service.current(place.strip() or None)
    out = {"ok": False, "message": found.get("message", "The weather isn't available.")} if not found.get("ok") else {
        "ok": True, "place": found.get("location"), "conditions": found.get("conditions"), "temperature": found.get("temperature"),
        "feels_like": found.get("feels_like"), "unit": found.get("unit"), "forecast": (found.get("forecast") or [])[:5], "at": time.time()}
    if out["ok"]:
        _weather[key] = (time.monotonic(), out)
        while len(_weather) > 20:
            _weather.pop(next(iter(_weather)))
    return out


@router.get("/widgets/due", tags=["widgets"])
async def due_soon(user: Dict[str, Any] = Depends(current_user)):
    """School work that's due, out of the mail: read at most every half hour, or when new mail came in."""
    from ..services import school_due, show_mode

    if show_mode.is_on(container.get("settings_store")):
        return {"ok": False, "message": "Hidden while you're showing JARVIS."}
    if not container.get("permissions").allowed("email.read"):
        return {"ok": False, "message": "Reading email is off in Permissions, so I can't see what's due."}
    watch = container.get("mail_watch")
    found = await watch.due_soon() if watch is not None else {"connected": False}
    if not found["connected"]:
        return {"ok": False, "connect": True, "message": "Connect your email and school work that's due shows here."}
    if found.get("why"):
        return {"ok": False, "message": found["why"]}
    return {"ok": True, "due": [{k: i[k] for k in ("title", "course", "due", "time")} for i in found["due"][:12]], "days": school_due.DAYS}


@router.post("/widgets/presets", tags=["widgets"])
async def save_preset(body: Preset, user: Dict[str, Any] = Depends(current_user)):
    try:
        await _shelf().save_preset(body.name, body.moods)
    except w.WidgetError as exc:
        raise HTTPException(400, str(exc))
    return await _all()


@router.post("/widgets/presets/use", tags=["widgets"])
async def use_preset(body: Preset, user: Dict[str, Any] = Depends(current_user)):
    shelf = _shelf()
    before = await shelf.all()
    try:
        used = await shelf.use_preset(body.name)
    except KeyError as exc:
        raise _missing(exc)

    async def undo() -> str:
        await shelf.show_exactly(before)
        return ""
    last_action.note(last_action.Action("widget_preset", f"Switched to the {used['name']} widgets", undo=undo))
    return used


@router.post("/widgets/screen", tags=["widgets"])
async def screen(body: Screen, user: Dict[str, Any] = Depends(current_user)):
    """How many rows the computer's screen has room for, so a new widget can go anywhere that's free on it."""
    _shelf().screen(body.rows)
    return {"rows": _shelf().rows}


@router.post("/widgets/presets/when", tags=["widgets"])
async def preset_when(body: Preset, user: Dict[str, Any] = Depends(current_user)):
    """The times of day a set comes up by itself (none = only when asked for)."""
    if not set(body.moods or []) <= set(MOODS):
        raise HTTPException(400, "Morning, day, evening or night.")
    try:
        await _shelf().preset_moods(body.name, body.moods or [])
    except KeyError as exc:
        raise _missing(exc)
    return await _all()


@router.post("/widgets/presets/delete", tags=["widgets"])
async def delete_preset(body: Preset, user: Dict[str, Any] = Depends(current_user)):
    try:
        await _shelf().delete_preset(body.name)
    except KeyError as exc:
        raise _missing(exc)
    return await _all()


@router.patch("/widgets/{widget_id}", tags=["widgets"])
async def change(widget_id: str, body: Change, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().update(widget_id, title=body.title, settings=body.settings)
    except KeyError as exc:
        raise _missing(exc)
    except w.WidgetError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/widgets/{widget_id}", tags=["widgets"])
async def remove(widget_id: str, user: Dict[str, Any] = Depends(current_user)):
    """Off the screen, with everything in it kept."""
    shelf = _shelf()
    try:
        gone = await shelf.remove(widget_id)
    except KeyError as exc:
        raise _missing(exc)

    async def undo() -> str:
        await shelf.bring_back(widget_id)
        return ""
    last_action.note(last_action.Action("remove_widget", f"Removed the {gone['title']} widget", undo=undo, removed=True))
    return gone


@router.post("/widgets/{widget_id}/back", tags=["widgets"])
async def bring_back(widget_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _shelf().bring_back(widget_id)
    except KeyError as exc:
        raise _missing(exc)
    except w.WidgetError as exc:
        raise HTTPException(400, str(exc))


# -- the timers that are running, near the core or in their widget ------------------------------------------
@router.get("/timers", tags=["timers"])
async def running_timers(user: Dict[str, Any] = Depends(current_user)):
    return await _timers(container.get("db"))


async def _timers(db) -> Dict[str, Any]:
    return {"timers": await timers.running(db), "done": await timers.finished(db)}


@router.post("/timers/{timer_id}/{action}", tags=["timers"])
async def timer_action(timer_id: str, action: str, user: Dict[str, Any] = Depends(current_user)):
    do = {"pause": timers.pause, "resume": timers.carry_on, "cancel": timers.stop,
          "again": timers.again, "done": timers.put_away}.get(action)
    if do is None:
        raise HTTPException(404, "A timer can be paused, resumed or cancelled, and a finished one set again or put away.")
    db, context = container.get("db"), _context()
    held = await last_action.before("timer", {}, context)
    try:
        await do(db, container.get("scheduler"), timer_id)
    except KeyError as exc:
        raise _missing(exc)
    from ..ai.tools.registry import ok

    said = {"pause": "Paused the timer", "resume": "Carried on with the timer", "cancel": "Cancelled the timer",
            "again": "Set the timer again", "done": ""}[action]
    if said:
        await last_action.done("timer", {}, ok({}, said), held, context)
    return await _timers(db)
