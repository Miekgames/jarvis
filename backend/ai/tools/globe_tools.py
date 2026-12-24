"""God's eye view by chat (3.0, idea 56): "god's eye view", "show me the globe", "where's the space station?"."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

CATEGORY = "globe god's eye view earth flights planes satellites ships space station iss tracking map 3d"


_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|now|for\s+me))+$", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").replace("\u2019", "'").split()).strip().rstrip("?!.").strip()
    return _TAIL.sub("", _LEAD.sub("", said)).strip(" ,")


# 3.0 (the owner, 2026-12-23: "activate the globe view" did nothing -- "activate" wasn't one of the words, so it went
# to the model, which only answered in words): the words camera mode knows, to open it and to close it.
# "activate God's view" (the owner, 2026-12-23) is the same view.
_NAME = (r"(?:the\s+|a\s+|my\s+)?(?:god'?s?\s+eye(?:\s+(?:view|mode|screen))?|god'?s\s+(?:view|screen)|"
         r"(?:3d\s+|live\s+)?globe(?:\s+(?:view|mode|screen))?)")
_GLOBE = re.compile(r"(?:(?:open(?:\s+up)?|show(?:\s+me)?|go\s+(?:in)?to|switch\s+to|activate|start|turn\s+on|"
                    r"switch\s+on|enable|launch|bring\s+up|pull\s+up|put\s+up|display|enter|load)\s+)?"
                    + _NAME + r"(?:\s+on)?", re.I)
_CLOSE = re.compile(r"(?:close|exit|leave|quit|stop|end|turn\s+off|switch\s+off|hide|deactivate|disable|"
                    r"get\s+out\s+of)\s+" + _NAME + r"|" + _NAME + r"\s+off", re.I)
_SHOW = re.compile(r"show\s+(?:me\s+)?(?:the\s+|all\s+the\s+)?(?P<what>flights|planes|aircraft|satellites|ships|boats)"
                   r"(?:\s+(?:on\s+the\s+globe|in\s+the\s+sky|right\s+now|around\s+me|overhead))?", re.I)
_WHERE = re.compile(r"where(?:'?s|\s+is)\s+(?:the\s+)?(?P<what>international\s+space\s+station|space\s+station|iss|tiangong|"
                    r"hubble(?:\s+space\s+telescope)?)(?:\s+(?:right\s+)?now)?", re.I)


def globe_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"god's eye view", "show me the planes", "where's the space station?" -- none of them need the model."""
    said = _said(message)
    if _CLOSE.fullmatch(said):
        return "close_gods_eye_view", {}             # needs no internet: closing works offline too
    if _GLOBE.fullmatch(said):
        return "gods_eye_view", {"show": "everything"}
    shown = _SHOW.fullmatch(said)
    if shown:
        what = shown.group("what").lower()
        return "gods_eye_view", {"show": "flights" if what in ("flights", "planes", "aircraft") else
                                 "ships" if what in ("ships", "boats") else "satellites"}
    where = _WHERE.fullmatch(said)
    if where:
        what = where.group("what").lower()
        return "where_is_satellite", {"name": "ISS" if "station" in what or what == "iss" else what.split()[0]}
    return None


def _screen(ctx) -> Dict[str, str]:
    """3.0 (the owner: "each [screen] that everyone has should always be separate"): the globe opens on the screen
    that asked -- said out loud, the newest one on this PC -- not on every JARVIS screen at once."""
    from ...security import context as security_context

    asked = security_context.screen()
    pick = getattr(ctx.get("hub"), "pick_screen", None)
    screen = (pick(asked) or "") if callable(pick) else asked
    return {"screen": screen} if screen else {}


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus

    @registry.add(
        "gods_eye_view",
        "Open God's eye view: a live 3D globe on the screen with flights, satellites and ships (public tracking "
        "data only, no military ones); click one for its details. 'god's eye view', 'show me the globe', 'show me "
        "the planes'. `show` picks what's on at first.",
        {"type": "object", "properties": {
            "show": {"type": "string", "enum": ["everything", "flights", "satellites", "ships"]},
            "on": {"type": "boolean", "description": "false closes it ('close the globe')"},
        }},
        permission="web.fetch",
        category=CATEGORY,
    )
    async def gods_eye_view(ctx, show: str = "everything", on: bool = True):
        if not on:
            bus.publish("globe.close", {}, source="gods_eye")
            return ok({"opened": False}, "God's eye view is closed.")
        if ctx.get("gods_eye") is None:
            return fail("God's eye view isn't available.")
        home: Dict[str, Any] = {}
        store = ctx.get("settings_store")
        try:
            place = await store.get("weather_location", None) if store is not None else None
            if isinstance(place, dict) and place.get("latitude") is not None:
                home = {"lat": round(float(place["latitude"]), 1), "lon": round(float(place["longitude"]), 1)}
        except Exception:
            home = {}
        bus.publish("globe.open", {"show": show, **home, **_screen(ctx)}, source="gods_eye")
        note = ""
        offline = ctx.get("offline")
        if offline is not None and not offline.online():         # opened anyway (services/offline.py OPENS_OFFLINE)
            note = (" The internet is down, so the map and the live flights and ships won't come until it's back; "
                    "the satellites are worked out from the last orbits saved on this PC, if there are any.")
        return ok({"opened": True, "show": show, "offline": bool(note)},
                  "God's eye view is on the screen: drag to turn the globe, scroll to zoom, click a plane, "
                  "satellite or ship for its details." + note)

    @registry.add(
        "close_gods_eye_view",
        "Close God's eye view (the globe) on the screen: 'close the globe', 'exit god's eye view'. Works offline.",
        {"type": "object", "properties": {}},
        category=CATEGORY,
    )
    async def close_gods_eye_view(ctx):
        bus.publish("globe.close", {}, source="gods_eye")
        return ok({"opened": False}, "God's eye view is closed.")

    @registry.add(
        "where_is_satellite",
        "Where a satellite is right now, from CelesTrak's published orbit (about right): 'where's the space "
        "station?', 'where is the ISS?', 'where's Tiangong?'.",
        {"type": "object", "properties": {"name": {"type": "string", "description": "e.g. ISS, Tiangong, Hubble"}},
         "required": ["name"]},
        permission="web.fetch",
        category=CATEGORY,
    )
    async def where_is_satellite(ctx, name: str):
        from ...services.gods_eye import GodsEyeError

        eye = ctx.get("gods_eye")
        if eye is None:
            return fail("God's eye view isn't available.")
        wanted = " ".join((name or "").lower().replace("the ", " ").split())
        if wanted in ("space station", "international space station", "iss"):
            wanted = "iss (zarya)"
        try:
            listed = (await eye.satellites())["satellites"]
        except GodsEyeError as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"CelesTrak didn't answer just now ({type(exc).__name__}).")
        found = next((s for s in listed if s["name"].lower() == wanted), None) or \
            next((s for s in listed if wanted and wanted in s["name"].lower()), None)
        if found is None:
            return fail(f"I don't have a satellite called {name} (I follow the space stations and the brightest "
                        "satellites, and no military ones).")
        ns = "N" if found["lat"] >= 0 else "S"
        ew = "E" if found["lon"] >= 0 else "W"
        return ok(found, f"{found['name']} is about over {abs(found['lat']):.1f}°{ns}, {abs(found['lon']):.1f}°{ew}, "
                         f"{found['alt_km']:.0f} km up, going {found['speed_kms']:.1f} km a second (worked out from "
                         "its published orbit, so about right).")


__all__ = ["register"]
