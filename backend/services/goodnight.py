"""The goodnight routine (3.0, the owner's list 75): "goodnight" saves open work, sets the alarm, dims the screen,
and -- only when asked ("goodnight, shut down") -- shuts the PC down.

  * Saving: editors that mark unsaved work in their title (Notepad and Notepad++ "*", VS Code "●", Sublime "•",
    Visual Studio, JetBrains IDEs, Paint.NET) get Ctrl+S, then their title is read again to check it worked.
    A file with no name yet would open a Save As box, so it's left alone and named. Office apps don't show
    unsaved work in their title, so they're named as "check yourself" rather than guessed at.
  * The alarm: "goodnight, wake me at 7" sets it (services/wake_routine.py); otherwise the one set is said.
  * Dimming: JARVIS goes to sleep -- the screen goes dark, the PC stays on, so the alarm can still ring.
  * Shutting down: only when said. Windows waits 60 seconds ("cancel shutdown" stops it), and with the PC off the
    alarm can't ring, which is said before it happens.

Saving work presses keys in the owner's apps and shutting down ends everything, so the plan is shown and the owner
says yes first (the tool asks). "Wrap up my day" is still the day's recap.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger("jarvis.goodnight")

SHUTDOWN_DELAY_S = 60
_EDITORS = {"notepad", "notepad++", "code", "code - insiders", "sublime_text", "devenv", "pycharm64", "idea64",
            "webstorm64", "rider64", "clion64", "paintdotnet", "wordpad", "write"}
_OFFICE = {"winword": "Word", "excel": "Excel", "powerpnt": "PowerPoint"}
_DIRTY = re.compile(r"^\s*(?:\*|●|•)\s*|\s(?:•|●)\s|\s\*\s-\s|\*$")
_UNTITLED = re.compile(r"^\s*(?:\*|●|•)?\s*(?:untitled(?:-\d+)?|new\s+\d+|document\d*)\b", re.I)


def _name(title: str) -> str:
    """The file's name from a window title: "*notes.txt - Notepad" -> "notes.txt"."""
    title = _DIRTY.sub(" ", title or "").strip()
    return re.split(r"\s+[-—–]\s+", title, maxsplit=1)[0].strip() or title


def unsaved(windows: List[Any]) -> Dict[str, List[Any]]:
    """{"save": windows to press Ctrl+S in, "unnamed": ones with no file name yet, "office": Office windows open}."""
    save, unnamed, office = [], [], []
    for window in windows:
        app = (window.process or "").lower()
        if app in _OFFICE:
            office.append(window)
            continue
        if app not in _EDITORS or not _DIRTY.search(window.title or ""):
            continue
        (unnamed if _UNTITLED.match(window.title or "") else save).append(window)
    return {"save": save, "unnamed": unnamed, "office": office}


class Goodnight:
    def __init__(self, services: Any, power: Optional[Callable[[str, int], Dict[str, Any]]] = None,
                 settle_s: float = 0.8):
        self.services = services
        self.power = power
        self.settle_s = settle_s

    def _get(self, name: str) -> Any:
        getter = getattr(self.services, "get", None)
        return getter(name) if getter else None

    async def plan(self, shutdown: bool = False, alarm_time: str = "") -> Dict[str, Any]:
        apps = self._get("apps_ui")
        found = {"save": [], "unnamed": [], "office": []}
        if apps is not None and getattr(apps, "available", lambda: {"ok": False})().get("ok"):
            try:
                found = unsaved(await apps.windows())
            except Exception:
                logger.debug("couldn't list the windows", exc_info=True)
        wake = self._get("wake_routine")
        alarm_line = ""
        if wake is not None:
            alarm_line = f"Alarm: {alarm_time_words(alarm_time)}." if alarm_time else await wake.status()
        return {"save": found["save"], "unnamed": found["unnamed"], "office": found["office"],
                "alarm_time": alarm_time, "alarm_line": alarm_line, "shutdown": bool(shutdown)}

    @staticmethod
    def summary(plan: Dict[str, Any]) -> str:
        parts = []
        if plan["save"]:
            parts.append("save " + ", ".join(f"{_name(w.title)} ({w.process})" for w in plan["save"][:6]))
        if plan["alarm_time"]:
            parts.append(f"set your alarm for {alarm_time_words(plan['alarm_time'])}")
        parts.append(f"shut the PC down in {SHUTDOWN_DELAY_S} seconds" if plan["shutdown"]
                     else "dim the screen (the PC stays on)")
        line = "Goodnight: " + "; ".join(parts) + "."
        if plan["shutdown"] and (plan["alarm_time"] or "set for" in plan.get("alarm_line", "")):
            line += " With the PC off, the alarm can't ring."
        return line

    async def run(self, plan: Dict[str, Any]) -> Dict[str, Any]:
        apps = self._get("apps_ui")
        saved, not_saved = [], []
        for window in plan["save"]:
            try:
                await apps.keys(window, ["ctrl", "s"])
                await asyncio.sleep(self.settle_s)
                after = next((w for w in await apps.windows() if w.handle == window.handle), None)
                (saved if after is None or not _DIRTY.search(after.title or "") else not_saved).append(_name(window.title))
            except Exception:
                logger.debug("couldn't save %s", window.title, exc_info=True)
                not_saved.append(_name(window.title))
        plugs_said = ""
        plugs = self._get("smart_plugs")
        if plugs is not None:
            try:
                plugs_said = (await plugs.run_routine("goodnight")).get("said", "")
            except Exception as exc:
                plugs_said = f"I couldn't reach your smart plugs ({str(exc)[:80]})"
        alarm_said = plan.get("alarm_line", "")
        wake = self._get("wake_routine")
        if plan["alarm_time"] and wake is not None:
            from .wake_routine import describe

            alarm_said = describe(await wake.set(plan["alarm_time"]), wake.clock())
        result: Dict[str, Any] = {"saved": saved, "not_saved": not_saved,
                                  "unnamed": [_name(w.title) for w in plan["unnamed"]],
                                  "office": sorted({_OFFICE[w.process.lower()] for w in plan["office"]}),
                                  "alarm": alarm_said, "shutdown": False, "dimmed": False, "plugs": plugs_said}
        if plan["shutdown"]:
            if self.power is not None:
                done = self.power("shutdown", SHUTDOWN_DELAY_S)
                result["shutdown"] = bool(done.get("ok"))
                result["shutdown_message"] = done.get("message", "")
        else:
            presence = self._get("presence")
            if presence is not None:
                try:
                    await presence.sleep(reason="goodnight", greeting=False)
                    result["dimmed"] = True
                except Exception:
                    logger.debug("couldn't put JARVIS to sleep", exc_info=True)
        return result

    @staticmethod
    def say(result: Dict[str, Any]) -> str:
        lines = ["Goodnight."]
        if result["saved"]:
            lines.append("Saved " + ", ".join(result["saved"]) + ".")
        if result["not_saved"]:
            lines.append("I couldn't confirm " + ", ".join(result["not_saved"]) + " saved: check them.")
        if result["unnamed"]:
            lines.append(", ".join(result["unnamed"]) + (" has" if len(result["unnamed"]) == 1 else " have")
                         + " no file name yet, so I left " + ("it" if len(result["unnamed"]) == 1 else "them") + " open.")
        if result["office"]:
            lines.append(" and ".join(result["office"]) + " is open: save it yourself if it isn't on AutoSave.")
        if result.get("plugs"):
            lines.append(result["plugs"][0].upper() + result["plugs"][1:].rstrip(".") + ".")
        if result["alarm"]:
            lines.append(result["alarm"])
        if result["shutdown"]:
            lines.append(f"Shutting down in {SHUTDOWN_DELAY_S} seconds; say “cancel shutdown” to stop it.")
        elif result.get("shutdown_message"):
            lines.append(result["shutdown_message"])
        elif result["dimmed"]:
            lines.append("Screen's going dark; the PC stays on.")
        return " ".join(lines)


def alarm_time_words(hhmm: str) -> str:
    from datetime import datetime

    hour, minute = (int(x) for x in hhmm.split(":"))
    return datetime(2000, 1, 1, hour, minute).strftime("%I:%M %p").lstrip("0")


__all__ = ["Goodnight", "unsaved", "SHUTDOWN_DELAY_S", "alarm_time_words"]
