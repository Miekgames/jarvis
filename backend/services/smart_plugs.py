"""Smart plugs: the owner's Smart Life / Tuya plugs (Aoycocr and other own-brand Wi-Fi plugs), on and off by asking.

Connected once in Integrations → Smart plugs with the Access ID and Access Secret of a free Tuya cloud project
the owner makes themselves (JARVIS never signs up or signs in anywhere). Both are checked with Tuya first, then
sealed on this PC (core/secrets.py); the screen only ever learns whether they're set.

The plug list (names as they are in the Smart Life app) is kept, so "turn off the desk lamp" is understood without
asking Tuya first. Every switch is in the audit log, and what a plug says afterwards is what JARVIS reports: a plug
that didn't change is said not to have.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from ..core.events import bus
from ..core.util import new_id
from ..integrations.tuya import REGIONS, TuyaCloud, TuyaError, switch_code

logger = logging.getLogger("jarvis.smart_plugs")

SETTING = "smart_plugs"
EVENT = "smartplugs.changed"


class PlugError(RuntimeError):
    pass


_FILLER = {"the", "my", "a", "an", "our", "that", "this"}


def _norm(text: str) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (text or "").lower().replace("’", "'").replace("'", "")).split()
    return " ".join(w for w in words if w not in _FILLER)


_PLUGWORD = re.compile(r"\b(?:smart\s+)?(?:plug|outlet|socket)s?\b", re.I)


def named(wanted: str, plugs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The plugs these words name. The exact name first ("Smart Plug 2"); then with "plug" left out of both sides,
    every plug whose name holds all the words said, or whose name is what was said less one word ("the desk lamp"
    for a plug called "Lamp"). Just "the plug" is the only one there is, or all of them for the caller to ask which.
    "lamp" with a "Desk lamp" and a "Bed lamp" is both -- the caller says which ones there are."""
    raw = _norm(wanted)
    if not raw:
        return []
    exact = [p for p in plugs if _norm(p["name"]) == raw]
    if exact:
        return exact
    w = _norm(_PLUGWORD.sub(" ", wanted or ""))
    if not w:
        return list(plugs)
    said = set(w.split())
    out = []
    for p in plugs:
        name = set(_norm(_PLUGWORD.sub(" ", p["name"])).split())
        if not name:
            continue
        if said <= name or (name <= said and len(said - name) <= 1):
            out.append(p)
    return out


REPEATS = {"": "", "daily": "every day", "weekdays": "every weekday", "weekends": "every Saturday and Sunday"}
ROUTINES = {"leaving": "when you leave", "goodnight": "when you say goodnight", "wake": "when your alarm goes off"}
TIMERS_MAX, SCENES_MAX = 30, 20
LATE_S = 30 * 60             # a timer this late (the PC was off or asleep) is missed, not run late
TICK_S = 15
HOT_CHECK_S = 15 * 60        # how often plugs that heat are looked at, while one exists
HOT_HOURS = 2                # "the heater has been on for 2 hours" (0 = don't say)
# Things that heat: turning one on from afar asks first, and one left on is mentioned.
HOT = re.compile(r"\b(?:heater|heat|radiator|iron|stove|oven|hob|kettle|hot\s*plate|toaster|fryer|grill|blanket|"
                 r"curl(?:er|ing)|straightener|space\s+heater|candle|warmer|soldering)\b", re.I)
VIEW_S = 60                  # plug states, kept for the card and the widget
LIST_S = 15 * 60             # the device list
_SCENEWORD = re.compile(r"\b(?:scene|mode)s?\b", re.I)
# Things JARVIS already does when they're said on their own: a scene can't take one of these names.
RESERVED = {"goodnight", "good night", "im leaving", "i am leaving", "im back", "i am back", "wake up", "wake up jarvis",
            "stop", "sleep", "cancel", "yes", "no", "help", "start my day", "ultron", "christmas", "camera", "globe",
            "night", "morning", "focus", "quiet", "music", "pause", "play"}


def _hhmm(value: str) -> str:
    found = re.fullmatch(r"(\d{1,2}):(\d{2})", (value or "").strip())
    if not found or int(found.group(1)) > 23 or int(found.group(2)) > 59:
        return ""
    return f"{int(found.group(1)):02d}:{found.group(2)}"


def clock_words(hhmm: str) -> str:
    hour, minute = int(hhmm[:2]), hhmm[3:]
    return f"{hour % 12 or 12}:{minute} {'AM' if hour < 12 else 'PM'}"


def when_words(at: datetime, now: datetime) -> str:
    said = clock_words(at.strftime("%H:%M"))
    if at.date() == now.date():
        return said
    if at.date() == (now + timedelta(days=1)).date():
        return f"{said} tomorrow"
    return f"{said} on {at.strftime('%A')}"


def next_run(now: datetime, hhmm: str, day: str = "", repeat: str = "") -> datetime:
    """The next time it's hhmm: today if that's still ahead, else tomorrow ("tomorrow" always tomorrow); weekdays
    and weekends move on to the next such day."""
    at = now.replace(hour=int(hhmm[:2]), minute=int(hhmm[3:]), second=0, microsecond=0)
    if day == "tomorrow":
        at += timedelta(days=1)
    elif at <= now:
        at += timedelta(days=1)
    while (repeat == "weekdays" and at.weekday() >= 5) or (repeat == "weekends" and at.weekday() < 5):
        at += timedelta(days=1)
    return at


def timer_says(job: Dict[str, Any], now: datetime) -> str:
    verb = "on" if job["on"] else "off"
    if job.get("repeat"):
        return f"{job['plug']} {verb} at {clock_words(job['hhmm'])} {REPEATS[job['repeat']]}"
    at = datetime.fromisoformat(job["at"])
    return f"{job['plug']} {verb} at {when_words(at, now)}"


def _scene_key(name: str) -> str:
    return _norm(_SCENEWORD.sub(" ", name or ""))


def _join(items: List[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


class SmartPlugs:
    def __init__(self, settings_store: Any, audit: Any = None,
                 cloud: Optional[Callable[[str, str, str], Any]] = None, wait: float = 1.2,
                 permissions: Any = None, notifications: Any = None,
                 clock: Optional[Callable[[], datetime]] = None) -> None:
        self.store = settings_store
        self.audit = audit
        self.permissions = permissions
        self.notifications = notifications
        self.clock = clock or datetime.now
        self._make = cloud or (lambda client_id, secret, region: TuyaCloud(client_id, secret, region))
        self._cloud: Any = None
        self.wait = wait
        self._made_lock: Optional[asyncio.Lock] = None    # made on first use, inside the running loop (Python 3.9)
        self._task: Optional[asyncio.Task] = None
        self._unsubscribe: List[Callable[[], None]] = []
        self._scales: Dict[str, Dict[str, int]] = {}
        self._view: Optional[tuple] = None            # (when, plugs with states): Tuya's free plan counts requests
        self._listed_at = 0.0
        self._hot_since: Dict[str, datetime] = {}     # plugs that heat: first seen on
        self._hot_told: set = set()
        self._hot_looked = 0.0

    def _changed(self) -> None:
        self._view = None
        bus.publish(EVENT, {}, source="smart_plugs")

    # -- the keys -------------------------------------------------------------------------------------------
    async def _config(self) -> Dict[str, Any]:
        kept = await self.store.get(SETTING, None) if self.store is not None else None
        return dict(kept) if isinstance(kept, dict) else {}

    async def _save(self, config: Dict[str, Any], actor: str = "user") -> None:
        await self.store.set(SETTING, config, actor=actor)

    async def connected(self) -> bool:
        config = await self._config()
        return bool(config.get("id") and config.get("secret"))

    @property
    def _lock(self) -> asyncio.Lock:
        if self._made_lock is None:
            self._made_lock = asyncio.Lock()
        return self._made_lock

    def allowed(self) -> bool:
        """The "Control smart home" permission: timers, routines and scenes switch nothing without it."""
        return self.permissions is None or bool(self.permissions.allowed("smarthome.control"))

    async def _client(self) -> Any:
        if self._cloud is not None:
            return self._cloud
        from ..core.secrets import unseal

        config = await self._config()
        if not (config.get("id") and config.get("secret")):
            raise PlugError("Your smart plugs aren't connected yet: open Integrations → Smart plugs to connect them.")
        try:
            client_id, secret = unseal(config["id"]), unseal(config["secret"])
        except ValueError:
            raise PlugError("The smart plug keys can't be opened on this PC: connect them again in Integrations.")
        self._cloud = self._make(client_id, secret, config.get("region") or "us")
        return self._cloud

    async def connect(self, client_id: str, secret: str, region: str = "us") -> Dict[str, Any]:
        """Checked with Tuya first (a sign-in and the device list), then sealed. Nothing is kept if it fails."""
        from ..core.secrets import seal

        client_id, secret, region = (client_id or "").strip(), (secret or "").strip(), (region or "us").strip()
        if not re.fullmatch(r"[A-Za-z0-9]{10,64}", client_id):
            raise PlugError("That doesn't look like an Access ID: it's one run of letters and numbers, from the "
                            "project's Overview on iot.tuya.com.")
        if not re.fullmatch(r"[A-Za-z0-9]{16,128}", secret):
            raise PlugError("That doesn't look like an Access Secret: it's the longer run of letters and numbers "
                            "next to the Access ID.")
        if region not in REGIONS:
            raise PlugError("Pick the data centre your cloud project was made in.")
        cloud = self._make(client_id, secret, region)
        try:
            plugs = await cloud.devices()
        except TuyaError as exc:
            raise PlugError(str(exc))
        async with self._lock:
            old = await self._config()
            config = {"id": seal(client_id), "secret": seal(secret), "region": region, "plugs": plugs,
                      "checked": datetime.now().astimezone().isoformat(timespec="seconds"),
                      **{k: old[k] for k in ("jobs", "routines", "scenes") if old.get(k)}}
            await self._save(config)
        self._cloud = cloud
        self._scales = {}
        await self._note("smartplugs.connected", f"{len(plugs)} devices")
        self._changed()
        return {"plugs": plugs}

    async def disconnect(self) -> None:
        async with self._lock:
            await self._save({})
        self._cloud = None
        await self._note("smartplugs.disconnected", "keys removed, with the plug timers, routines and scenes")
        self._changed()

    # -- the plugs ------------------------------------------------------------------------------------------
    async def known(self) -> List[Dict[str, Any]]:
        """The plug list as last seen: no asking Tuya."""
        return list((await self._config()).get("plugs") or [])

    async def refresh(self) -> List[Dict[str, Any]]:
        cloud = await self._client()
        try:
            plugs = await cloud.devices()
        except TuyaError as exc:
            raise PlugError(str(exc))
        self._listed_at = time.monotonic()
        async with self._lock:
            config = await self._config()
            if config.get("id"):
                config["plugs"] = plugs
                await self._save(config, actor="system")
        return plugs

    async def find(self, which: str) -> Dict[str, Any]:
        """Exactly one plug for these words, or a PlugError that says which ones there are."""
        plugs = await self.known()
        by_id = next((p for p in plugs if p["id"] == which), None)       # the card sends the plug's id
        if by_id is not None:
            return by_id
        found = named(which, plugs)
        if not found:
            plugs = await self.refresh()
            found = named(which, plugs)
        if not found:
            raise PlugError(f"I don't have a plug called “{which}”. Yours: "
                            + (", ".join(p["name"] for p in plugs) or "none yet") + ".")
        if len(found) > 1:
            raise PlugError("Which one? " + ", ".join(p["name"] for p in found) + ".")
        return found[0]

    async def _status(self, plug: Dict[str, Any]) -> List[Dict[str, Any]]:
        cloud = await self._client()
        try:
            return await cloud.status(plug["id"])
        except TuyaError as exc:
            raise PlugError(str(exc))

    async def state(self, plug: Dict[str, Any]) -> Optional[bool]:
        status = await self._status(plug)
        code = switch_code(status)
        if code is None:
            return None
        return bool(next(s["value"] for s in status if s.get("code") == code))

    async def _scale(self, plug: Dict[str, Any]) -> Dict[str, int]:
        """How many decimal places each reading has (Tuya says so in the device's specification)."""
        if plug["id"] in self._scales:
            return self._scales[plug["id"]]
        scales: Dict[str, int] = {}
        try:
            spec = await (await self._client()).specifications(plug["id"]) or {}
            for item in spec.get("status") or []:
                values = item.get("values")
                values = json.loads(values) if isinstance(values, str) else (values or {})
                if isinstance(values, dict) and "scale" in values:
                    scales[str(item.get("code"))] = int(values["scale"])
        except (TuyaError, ValueError, TypeError):
            return {}
        self._scales[plug["id"]] = scales
        return scales

    async def readings(self, plug: Dict[str, Any], status: Optional[List[Dict[str, Any]]] = None) -> Dict[str, float]:
        """Watts, volts and amps, for plugs that measure them: {} for ones that don't."""
        status = status if status is not None else await self._status(plug)
        codes = {str(s.get("code")): s.get("value") for s in status}
        if not any(c in codes for c in ("cur_power", "cur_voltage", "cur_current")):
            return {}
        scales = await self._scale(plug)
        out: Dict[str, float] = {}
        for code, key, default in (("cur_power", "watts", 1), ("cur_voltage", "volts", 1), ("cur_current", "milliamps", 0)):
            if isinstance(codes.get(code), (int, float)) and not isinstance(codes.get(code), bool):
                out[key] = round(float(codes[code]) / (10 ** scales.get(code, default)), 1)
        return out

    async def overview(self, fresh: bool = False) -> Dict[str, Any]:
        """For the Integrations card and the widget: connected or not, each plug with whether it's on (and its watts
        if it measures them), the timers, the routines and the scenes. Plug states are kept for a minute and the
        device list for a quarter of an hour (fresh=True asks again): however many screens look, Tuya is asked
        a few times, not hundreds."""
        regions = [{"key": k, "name": v[0]} for k, v in REGIONS.items()]
        config = await self._config()
        if not (config.get("id") and config.get("secret")):
            return {"connected": False, "regions": regions, "plugs": [], "timers": [], "routines": {}, "scenes": []}
        if fresh or self._view is None or time.monotonic() - self._view[0] > VIEW_S:
            problem = ""
            try:
                plugs = (await self.refresh() if fresh or time.monotonic() - self._listed_at > LIST_S
                         else await self.known())
            except PlugError as exc:
                plugs, problem = await self.known(), str(exc)
            looks = await asyncio.gather(*(self._quiet_look(p) for p in plugs))
            shown = [{**p, "on": on, **({"watts": r["watts"]} if "watts" in r else {})} for p, (on, r) in zip(plugs, looks)]
            self._view = (time.monotonic(), shown, problem)
        _, shown, problem = self._view
        return {"connected": True, "region": config.get("region"), "regions": regions, "problem": problem,
                "plugs": shown, "timers": await self.timers(), "routines": await self.routines(),
                "scenes": await self.scenes(), "routine_names": ROUTINES, "allowed": self.allowed(),
                "hot_hours": config.get("hot_hours", HOT_HOURS), "has_hot": any(HOT.search(p["name"]) for p in shown)}

    async def _quiet_look(self, plug: Dict[str, Any]):
        if not plug.get("online", True):
            return None, {}
        try:
            status = await self._status(plug)
            code = switch_code(status)
            on = None if code is None else bool(next(s["value"] for s in status if s.get("code") == code))
            return on, await self.readings(plug, status)
        except PlugError:
            return None, {}

    async def switch(self, plug: Dict[str, Any], on: Optional[bool], why: str = "") -> Dict[str, Any]:
        """on True/False, or None to flip it. Returns what the plug says afterwards."""
        status = await self._status(plug)
        code = switch_code(status)
        if code is None:
            raise PlugError(f"{plug['name']} doesn't have an on/off switch I can use.")
        before = bool(next(s["value"] for s in status if s.get("code") == code))
        wanted = (not before) if on is None else bool(on)
        if wanted == before:
            return {"plug": plug["name"], "on": before, "changed": False, "already": True}
        try:
            await (await self._client()).command(plug["id"], code, wanted)
        except TuyaError as exc:
            raise PlugError(str(exc))
        await asyncio.sleep(self.wait)
        try:
            after = await self.state(plug)
        except PlugError:
            after = None
        await self._note("smartplug.switched", f"{plug['name']} {'on' if wanted else 'off'}"
                         + (f" ({why})" if why else "") + ("" if after == wanted else " (the plug didn't confirm)"))
        self._changed()
        return {"plug": plug["name"], "on": after, "wanted": wanted, "changed": after == wanted, "already": False}

    @staticmethod
    def result_words(result: Dict[str, Any]) -> str:
        if result.get("already"):
            return f"{result['plug']} was already {'on' if result['on'] else 'off'}"
        if result.get("changed"):
            return f"{result['plug']} is {'on' if result['on'] else 'off'}"
        return (f"I told {result['plug']} to turn {'on' if result['wanted'] else 'off'}, but it still doesn't say so: "
                "it may be slow to answer, or offline")

    async def _switch_many(self, wanted: List[Dict[str, Any]], why: str) -> List[str]:
        """[{'id', 'name', 'on'}] -> what happened to each, in words. Offline plugs and errors are said, not hidden."""
        plugs = {p["id"]: p for p in await self.known()}
        said = []
        for item in wanted:
            plug = plugs.get(item["id"]) or {"id": item["id"], "name": item["name"], "online": True}
            if not plug.get("online", True):
                said.append(f"{plug['name']} is offline, so it wasn't switched")
                continue
            try:
                said.append(self.result_words(await self.switch(plug, item["on"], why)))
            except PlugError as exc:
                said.append(f"{plug['name']}: {str(exc).rstrip('.')}")
        return said

    # -- timers ---------------------------------------------------------------------------------------------
    async def add_timer(self, plug: str, on: bool, minutes: int = 0, at: str = "", day: str = "",
                        repeat: str = "") -> Dict[str, Any]:
        """Once in N minutes, once at a time of day (today, or tomorrow if that's passed), or every day/weekday/
        weekend at a time. Checked now, so a plug that isn't there is said now, not when the timer comes."""
        target = await self.find(plug)
        now = self.clock()
        repeat = (repeat or "").lower()
        if repeat not in REPEATS:
            raise PlugError("Timers repeat every day, every weekday or every weekend.")
        if minutes:
            if repeat:
                raise PlugError("A repeating timer needs a time of day, like “every night at 11”.")
            minutes = int(minutes)
            if not 1 <= minutes <= 7 * 24 * 60:
                raise PlugError("Timers go from a minute to a week ahead.")
            when, hhmm = now + timedelta(minutes=minutes), ""
        else:
            hhmm = _hhmm(at)
            if not hhmm:
                raise PlugError("Say when: “in 30 minutes”, or a time like “at 7 am”.")
            when = next_run(now, hhmm, day, repeat)
        job = {"id": new_id("pt"), "plug_id": target["id"], "plug": target["name"], "on": bool(on),
               "at": when.isoformat(timespec="seconds"), "hhmm": hhmm, "repeat": repeat,
               "made": now.isoformat(timespec="seconds")}
        async with self._lock:
            config = await self._config()
            jobs = list(config.get("jobs") or [])
            same = next((j for j in jobs if repeat and j["plug_id"] == job["plug_id"] and j["on"] == job["on"]
                         and j.get("repeat") == repeat and j.get("hhmm") == hhmm), None)
            if same:
                return {**same, "says": timer_says(same, now), "already": True}
            if len(jobs) >= TIMERS_MAX:
                raise PlugError(f"There are {TIMERS_MAX} plug timers already: cancel one first.")
            config["jobs"] = jobs + [job]
            await self._save(config)
        await self._note("smartplug.timer_set", timer_says(job, now))
        self._changed()
        return {**job, "says": timer_says(job, now), "already": False}

    async def timers(self) -> List[Dict[str, Any]]:
        now = self.clock()
        jobs = sorted((await self._config()).get("jobs") or [], key=lambda j: j["at"])
        return [{**j, "says": timer_says(j, now)} for j in jobs]

    async def cancel_timers(self, which: str = "all") -> List[Dict[str, Any]]:
        """By id, by plug name ("the lamp timer"), or all. Returns the ones taken off."""
        async with self._lock:
            config = await self._config()
            jobs = list(config.get("jobs") or [])
            which = (which or "all").strip()
            if which.lower() in ("all", "every", "everything", "all of them"):
                gone = jobs
            elif any(j["id"] == which for j in jobs):
                gone = [j for j in jobs if j["id"] == which]
            else:
                plugs = named(re.sub(r"\btimers?\b", " ", which, flags=re.I),
                              [{"id": j["plug_id"], "name": j["plug"]} for j in jobs])
                ids = {p["id"] for p in plugs}
                gone = [j for j in jobs if j["plug_id"] in ids]
            if gone:
                config["jobs"] = [j for j in jobs if j not in gone]
                await self._save(config)
        if gone:
            now = self.clock()
            await self._note("smartplug.timer_cancelled", "; ".join(timer_says(j, now) for j in gone)[:300])
            self._changed()
        return gone

    async def tick(self, now: Optional[datetime] = None) -> List[str]:
        """Runs the timers that are due. One that's over half an hour late (the PC was off) is missed and said
        so, not run late: a heater shouldn't come on hours after it was meant to."""
        now = now or self.clock()
        async with self._lock:
            config = await self._config()
            jobs = list(config.get("jobs") or [])
            due = [j for j in jobs if datetime.fromisoformat(j["at"]) <= now]
            if not due:
                return []
            keep = [j for j in jobs if j not in due]
            keep += [{**j, "at": next_run(now, j["hhmm"], "", j["repeat"]).isoformat(timespec="seconds")}
                     for j in due if j.get("repeat")]
            config["jobs"] = keep
            await self._save(config, actor="jarvis")
        said = []
        for job in due:
            late = (now - datetime.fromisoformat(job["at"])).total_seconds() > LATE_S
            verb = "on" if job["on"] else "off"
            if late:
                line = f"I missed the {job['plug']} timer ({verb} at {when_words(datetime.fromisoformat(job['at']), now)}): JARVIS wasn't running then, so I left it as it is."
            elif not self.allowed():
                line = f"The {job['plug']} timer didn't switch it {verb}: “Control smart home” is off in Settings → Permissions."
            else:
                words = await self._switch_many([{"id": job["plug_id"], "name": job["plug"], "on": job["on"]}], "timer")
                line = f"🔌 Timer: {words[0]}."
            said.append(line)
            await self._tell("Smart plug timer", line)
        self._changed()
        return said

    # -- routines: when you leave, say goodnight, or your alarm goes off ---------------------------------------
    async def routines(self) -> Dict[str, List[Dict[str, Any]]]:
        kept = (await self._config()).get("routines") or {}
        return {r: [{"id": i, "name": v["name"], "on": v["on"]} for i, v in (kept.get(r) or {}).items()] for r in ROUTINES}

    async def set_routine(self, routine: str, plug: str, on: Optional[bool]) -> str:
        """on True/False puts the plug in that routine; None takes it out."""
        if routine not in ROUTINES:
            raise PlugError("Plugs can be part of leaving, goodnight, or your wake-up alarm.")
        target = await self.find(plug)
        async with self._lock:
            config = await self._config()
            kept = {r: dict(v) for r, v in (config.get("routines") or {}).items()}
            part = kept.setdefault(routine, {})
            if on is None:
                if target["id"] not in part:
                    return f"{target['name']} isn't part of {ROUTINES[routine]} anyway."
                part.pop(target["id"])
            else:
                part[target["id"]] = {"name": target["name"], "on": bool(on)}
            config["routines"] = kept
            await self._save(config)
        said = (f"{target['name']} is no longer switched {ROUTINES[routine]}." if on is None else
                f"I'll turn {target['name']} {'on' if on else 'off'} {ROUTINES[routine]}.")
        await self._note("smartplug.routine", said)
        self._changed()
        return said

    async def run_routine(self, routine: str) -> Dict[str, Any]:
        """Switches the plugs that belong to it, then (leaving and goodnight) says if something that heats is still
        on. {'done': [...], 'said': ''} when there's nothing to do or say."""
        if routine not in ROUTINES or not await self.connected():
            return {"done": [], "said": ""}
        wanted = (await self.routines())[routine]
        if not self.allowed():
            return {"done": [], "said": "I didn't switch your smart plugs: “Control smart home” is off" if wanted else ""}
        done = await self._switch_many(wanted, routine) if wanted else []
        said = ["smart plugs: " + "; ".join(done)] if done else []
        if routine in ("leaving", "goodnight"):
            on = await self.hot_on()
            if on:
                said.append("heads up: " + _join(on) + (" is" if len(on) == 1 else " are") + " still on (say “turn off "
                            + ("the " + on[0] if len(on) == 1 else "all my plugs") + "”)")
        return {"done": done, "said": "; ".join(said)}

    async def hot_on(self) -> List[str]:
        """Plugs that heat (by their name in the app) and are on right now."""
        hot = [p for p in await self.known() if HOT.search(p["name"]) and p.get("online", True)]
        on = []
        for plug in hot:
            try:
                if await self.state(plug):
                    on.append(plug["name"])
            except PlugError:
                continue
        return on

    async def on_now(self) -> List[str]:
        """Every plug that's on right now ("is anything still on?")."""
        view = await self.overview(fresh=True)
        return [p["name"] for p in view["plugs"] if p.get("on")]

    async def check_hot(self, now: Optional[datetime] = None) -> List[str]:
        """Says, once each time, when a plug that heats has been on for HOT_HOURS (or the owner's choice). JARVIS
        counts from when it first saw it on, so it's "at least" that long."""
        now = now or self.clock()
        hours = (await self._config()).get("hot_hours", HOT_HOURS)
        if not hours or not self.allowed():
            return []
        said = []
        for plug in [p for p in await self.known() if HOT.search(p["name"]) and p.get("online", True)]:
            try:
                on = await self.state(plug)
            except PlugError:
                continue
            if not on:
                self._hot_since.pop(plug["id"], None)
                self._hot_told.discard(plug["id"])
                continue
            since = self._hot_since.setdefault(plug["id"], now)
            if plug["id"] not in self._hot_told and (now - since).total_seconds() >= hours * 3600:
                self._hot_told.add(plug["id"])
                line = (f"{plug['name']} has been on for at least {hours} hour{'s' * (hours != 1)}. Say “turn off the "
                        f"{plug['name']}” if nobody's using it.")
                said.append(line)
                if self.notifications is not None:
                    try:
                        await self.notifications.create("Smart plug left on", line, priority="high", source="smart_plugs")
                    except Exception:
                        logger.debug("couldn't post the notification", exc_info=True)
        return said

    async def set_hot_hours(self, hours: int) -> int:
        hours = max(0, min(int(hours), 12))
        async with self._lock:
            config = await self._config()
            config["hot_hours"] = hours
            await self._save(config)
        self._changed()
        return hours

    async def _woke(self, event: Any) -> None:
        result = await self.run_routine("wake")
        if result["said"]:
            await self._tell("Smart plugs", result["said"][0].upper() + result["said"][1:] + ".")

    # -- scenes: how the plugs are now, kept under a name ----------------------------------------------------
    async def scenes(self) -> List[Dict[str, Any]]:
        kept = (await self._config()).get("scenes") or {}
        return [{"key": k, "name": v["name"], "plugs": [{"id": i, **p} for i, p in v["plugs"].items()]}
                for k, v in sorted(kept.items())]

    async def find_scene(self, words: str) -> Optional[Dict[str, Any]]:
        key = _scene_key(words)
        return next((s for s in await self.scenes() if s["key"] == key), None) if key else None

    async def save_scene(self, name: str) -> Dict[str, Any]:
        """Every plug that answers, on or off as it is right now."""
        name = " ".join((name or "").strip(" .\"'“”").split())[:40]
        key = _scene_key(name)
        if not key:
            raise PlugError("Give the scene a name, like “movie time”.")
        if key in RESERVED or len(key) < 3:
            raise PlugError(f"“{name}” is already something I do when it's said, so a scene can't have that name: "
                            "pick another, like “movie time”.")
        plugs = await self.refresh()
        looks = await asyncio.gather(*(self._quiet_look(p) for p in plugs))
        caught = {p["id"]: {"name": p["name"], "on": on} for p, (on, _) in zip(plugs, looks) if on is not None}
        if not caught:
            raise PlugError("None of your plugs answered just now, so there's nothing to save.")
        async with self._lock:
            config = await self._config()
            kept = dict(config.get("scenes") or {})
            if key not in kept and len(kept) >= SCENES_MAX:
                raise PlugError(f"There are {SCENES_MAX} scenes already: delete one first.")
            kept[key] = {"name": name, "plugs": caught}
            config["scenes"] = kept
            await self._save(config)
        await self._note("smartplug.scene_saved", name)
        self._changed()
        return {"key": key, "name": name, "plugs": [{"id": i, **p} for i, p in caught.items()]}

    async def run_scene(self, words: str) -> Dict[str, Any]:
        scene = await self.find_scene(words)
        if scene is None:
            names = ", ".join(s["name"] for s in await self.scenes()) or "none yet"
            raise PlugError(f"I don't have a scene called “{words}”. Yours: {names}.")
        done = await self._switch_many(scene["plugs"], f"scene {scene['name']}")
        return {"scene": scene, "done": done}

    async def delete_scene(self, words: str) -> str:
        scene = await self.find_scene(words)
        if scene is None:
            raise PlugError(f"I don't have a scene called “{words}”.")
        async with self._lock:
            config = await self._config()
            kept = dict(config.get("scenes") or {})
            kept.pop(scene["key"], None)
            config["scenes"] = kept
            await self._save(config)
        await self._note("smartplug.scene_deleted", scene["name"])
        self._changed()
        return scene["name"]

    # -- running in the background ---------------------------------------------------------------------------
    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._run())
            self._unsubscribe.append(bus.subscribe("wake.ring", self._woke))

    async def stop(self) -> None:
        for undo in self._unsubscribe:
            undo()
        self._unsubscribe = []
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                if (await self._config()).get("jobs"):
                    await self.tick()
                if time.monotonic() - self._hot_looked >= HOT_CHECK_S:
                    self._hot_looked = time.monotonic()
                    if await self.connected() and any(HOT.search(p["name"]) for p in await self.known()):
                        await self.check_hot()
            except Exception:
                logger.warning("the plug timers couldn't run this time", exc_info=True)

    async def _tell(self, title: str, body: str) -> None:
        if self.notifications is not None:
            try:
                await self.notifications.create(title, body, priority="normal", source="smart_plugs")
            except Exception:
                logger.debug("couldn't post the notification", exc_info=True)

    async def _note(self, kind: str, what: str) -> None:
        if self.audit is not None:
            try:
                await self.audit.record(kind, what)
            except Exception:
                logger.debug("couldn't write the audit line", exc_info=True)


__all__ = ["SmartPlugs", "PlugError", "named", "next_run", "timer_says", "clock_words", "SETTING", "EVENT",
           "ROUTINES", "REPEATS"]
