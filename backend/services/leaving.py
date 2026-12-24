"""When the owner says "I'm leaving" (2.0.2): what JARVIS does while they're gone.

Four parts, each one the owner can switch off (all on to start with -- their choice):

  secure  -- pause whatever is playing (only what's playing: the play/pause key would
             START music when nothing was on), then lock the PC a few seconds later.
  upkeep  -- make a backup, check itself for bugs (its whole test suite), refresh the
             research watches that haven't run for a while, and look at its GitHub.
  todo    -- build the next thing on the leaving list ("next time I leave, build me a
             habit tracker"), with the while-away builder: risky steps are held, never
             done alone. "I'm leaving, build me X" builds X instead.
  watch   -- while they're out nothing waits for them to be free (there's no one to
             interrupt), so alerts reach the phone at once; and when they're back,
             "while you were out": what came in, and what all of the above did.

Every action goes through the tool registry like anything else -- the owner's own
permissions, the device switches of the device they said it from, the Security
Guardian and the audit log. "I'm leaving" is the owner's go-ahead for these, so the
lock doesn't ask "Lock this computer now?" a second time.

JARVIS notices them coming back at the PC by itself: once the PC has been left alone
for a couple of minutes, new input there means they're back. "I'm back" (from
anywhere) gives the full account. Nothing is said aloud unasked.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.events import bus
from ..core.util import new_id, now_iso, parse_iso
from ..security.vault import protect, reveal

logger = logging.getLogger("jarvis.leaving")

SETTING = "leaving"
QUEUE = "leaving_todo"
STATE = "leaving_state"
REMIND = "leaving_when_back"       # "when I'm back, remind me to …"
REMIND_MAX = 20
PARTS = ("secure", "upkeep", "todo", "watch")
PART_NAMES = {"secure": "locking the PC and pausing what's playing",
              "upkeep": "my own upkeep (a backup, checking myself for bugs, research watches, GitHub)",
              "todo": "building what's on your leaving list",
              "watch": "keeping watch (alerts to your phone, and a catch-up when you're back)"}

LOCK_AFTER_S = 4           # long enough for the reply to show (and start being read out)
BACK_IDLE_S = 120          # the PC has to have been left alone this long...
BACK_INPUT_S = 20          # ...before input this recent means the owner is back
WATCH_EVERY_S = 15
WATCHES_AT_MOST = 3
WATCH_STALE_H = 12
AWAY_DEFAULT_MIN = 60
QUEUE_MAX = 20
TASK_MAX = 400


class LeavingError(Exception):
    """Something the owner should hear, as it is."""


def _minutes_between(start: Optional[str], end: Optional[str] = None) -> int:
    a = parse_iso(start or "")
    b = parse_iso(end or "") if end else datetime.now(timezone.utc)
    if a is None or b is None:
        return 0
    return max(0, int((b - a).total_seconds() // 60))


def how_long(minutes: int) -> str:
    if minutes < 1:
        return "under a minute"
    if minutes < 60:
        return f"{minutes} min"
    hours, rest = divmod(minutes, 60)
    if hours < 24:
        return f"{hours} h {rest} min" if rest else f"{hours} h"
    days, hours = divmod(hours, 24)
    return f"{days} d {hours} h" if hours else f"{days} d"


def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower())
            if w not in {"a", "an", "the", "me", "my", "build", "make", "create", "app", "to"}}


class Leaving:
    def __init__(self, store, activity=None, audit=None, notifications=None, registry=None, autonomy=None,
                 self_release=None, reliability=None, research_watches=None, web_push=None):
        self.store = store
        self.activity = activity
        self.audit = audit
        self.notifications = notifications
        self.registry = registry
        self.autonomy = autonomy
        self.self_release = self_release
        self.reliability = reliability
        self.research_watches = research_watches
        self.web_push = web_push
        self.smart_plugs = None              # services/smart_plugs.py, set by the container
        self._lock = asyncio.Lock()
        self._jobs: set = set()
        self._watcher: Optional[asyncio.Task] = None
        self._was_idle = False
        self._out = False
        # Swapped in tests: never the real idle clock, never a real lock or pause there.
        self.idle_seconds: Callable[[], float] = _idle_seconds
        self.lock_after_s = LOCK_AFTER_S

    # ------------------------------------------------------------------ settings
    async def options(self) -> Dict[str, bool]:
        kept = await self.store.get(SETTING, {}) or {}
        return {part: bool(kept.get(part, True)) for part in PARTS}

    async def set_options(self, changes: Dict[str, Any]) -> Dict[str, bool]:
        unknown = [k for k in changes if k not in PARTS]
        if unknown:
            raise LeavingError(f"There's no “{unknown[0]}” part to leaving; the parts are " + ", ".join(PARTS) + ".")
        current = await self.options()
        current.update({k: bool(v) for k, v in changes.items()})
        await self.store.set(SETTING, current, actor="user")
        bus.publish("leaving.changed", {"options": current}, source="leaving")
        return current

    # ------------------------------------------------------------------ the leaving list
    async def queue(self) -> List[Dict[str, Any]]:
        return [{**item, "task": reveal(item.get("task", ""))} for item in await self.store.get(QUEUE, []) or []]

    async def _set_queue(self, items: List[Dict[str, Any]], actor: str = "user") -> None:
        """What's to be built is the owner's own words: kept encrypted on disk, like their notes."""
        await self.store.set(QUEUE, [{**item, "task": protect(item["task"])} for item in items], actor=actor)

    async def add(self, task: str) -> Dict[str, Any]:
        task = re.sub(r"\s+", " ", (task or "").strip().strip(".")).strip()
        if len(task) < 3:
            raise LeavingError("Say what to do while you're out, e.g. “next time I leave, build me a habit tracker”.")
        items = await self.queue()
        if len(items) >= QUEUE_MAX:
            raise LeavingError(f"The leaving list is full ({QUEUE_MAX}). Take something off it first.")
        if any(item["task"].lower() == task.lower() for item in items):
            raise LeavingError(f"“{task}” is already on the leaving list.")
        item = {"id": new_id("lv"), "task": task[:TASK_MAX], "added": now_iso()}
        await self._set_queue(items + [item])
        bus.publish("leaving.changed", {"queue": len(items) + 1}, source="leaving")
        return item

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        items = await self.queue()
        for item in items:
            if item["id"] == words:
                return item
        wanted = _words(words)
        if not wanted:
            return None
        scored = sorted(((len(wanted & _words(item["task"])) / len(wanted), item) for item in items),
                        key=lambda pair: -pair[0])
        return scored[0][1] if scored and scored[0][0] >= 0.5 else None

    async def remove(self, which: str) -> Dict[str, Any]:
        item = await self.find(which)
        if item is None:
            raise LeavingError(f"Nothing on the leaving list matches “{which}”.")
        await self._set_queue([i for i in await self.queue() if i["id"] != item["id"]])
        bus.publish("leaving.changed", {}, source="leaving")
        return item

    async def clear(self) -> int:
        count = len(await self.queue())
        await self._set_queue([])
        bus.publish("leaving.changed", {}, source="leaving")
        return count

    # ------------------------------------------------------------------ state
    async def record(self) -> Dict[str, Any]:
        record = dict(await self.store.get(STATE, {}) or {})
        if (record.get("todo") or {}).get("task"):
            record["todo"] = {**record["todo"], "task": reveal(record["todo"]["task"])}
        if record.get("reminders"):
            record["reminders"] = [{**r, "text": reveal(r.get("text", ""))} for r in record["reminders"]]
        if ((record.get("upkeep") or {}).get("model3d") or {}).get("title"):
            made = record["upkeep"]["model3d"]
            record["upkeep"] = {**record["upkeep"], "model3d": {**made, "title": reveal(made["title"])}}
        return record

    # ------------------------------------------------------------------ "when I'm back, remind me to …"
    async def reminders(self) -> List[Dict[str, Any]]:
        return [{**r, "text": reveal(r.get("text", ""))} for r in await self.store.get(REMIND, []) or []]

    async def _set_reminders(self, items: List[Dict[str, Any]]) -> None:
        await self.store.set(REMIND, [{**r, "text": protect(r["text"])} for r in items], actor="user")
        bus.publish("leaving.changed", {"reminders": len(items)}, source="leaving")

    async def remind(self, text: str) -> Dict[str, Any]:
        """Kept until they're back: then it's in the welcome-back notification and the "I'm back" account."""
        text = re.sub(r"\s+", " ", (text or "").strip().rstrip(".!")).strip()
        if len(text) < 2:
            raise LeavingError("Say what to remind you of, e.g. “when I'm back, remind me to call the bank”.")
        items = await self.reminders()
        if len(items) >= REMIND_MAX:
            raise LeavingError(f"There are {REMIND_MAX} things to remind you of already. Take one off first.")
        if any(r["text"].lower() == text.lower() for r in items):
            raise LeavingError(f"I'm already going to remind you to {text}.")
        item = {"id": new_id("rb"), "text": text[:TASK_MAX], "added": now_iso()}
        await self._set_reminders(items + [item])
        return item

    async def forget_reminder(self, which: str) -> Dict[str, Any]:
        items = await self.reminders()
        found = next((r for r in items if r["id"] == which), None)
        if found is None:
            wanted = _words(which)
            scored = sorted(((len(wanted & _words(r["text"])) / len(wanted), r) for r in items if wanted),
                            key=lambda pair: -pair[0])
            found = scored[0][1] if scored and scored[0][0] >= 0.5 else None
        if found is None:
            raise LeavingError(f"I'm not keeping a reminder like “{which}” for when you're back.")
        await self._set_reminders([r for r in items if r["id"] != found["id"]])
        return found

    async def _take_reminders(self) -> List[Dict[str, Any]]:
        items = await self.reminders()
        if items:
            await self._set_reminders([])
        return items

    @property
    def out(self) -> bool:
        """The owner said they were leaving and hasn't come back yet (for the notification centre)."""
        return self._out

    async def _save(self, record: Dict[str, Any]) -> None:
        stored = dict(record)
        if (stored.get("todo") or {}).get("task"):
            stored["todo"] = {**stored["todo"], "task": protect(stored["todo"]["task"])}
        if stored.get("reminders"):
            stored["reminders"] = [{**r, "text": protect(r["text"])} for r in stored["reminders"]]
        if ((stored.get("upkeep") or {}).get("model3d") or {}).get("title"):
            made = stored["upkeep"]["model3d"]
            stored["upkeep"] = {**stored["upkeep"], "model3d": {**made, "title": protect(made["title"])}}
        await self.store.set(STATE, stored, actor="jarvis")
        self._out = bool(record.get("left_at")) and not record.get("returned_at")
        bus.publish("leaving.changed", {"out": self._out}, source="leaving")

    async def _note(self, record_id: str, **changes: Any) -> None:
        """Fill in what a background step found, if it's still the same trip."""
        async with self._lock:
            record = await self.record()
            if record.get("id") != record_id:
                return
            upkeep = dict(record.get("upkeep") or {})
            upkeep.update(changes)
            record["upkeep"] = upkeep
            await self._save(record)

    async def start(self) -> None:
        """At start-up: still out from before a restart? Keep watching for the owner's return."""
        record = await self.record()
        self._out = bool(record.get("left_at")) and not record.get("returned_at")
        if self._out:
            self._start_watching()

    async def stop(self) -> None:
        for job in list(self._jobs) + ([self._watcher] if self._watcher else []):
            if job is not None and not job.done():
                job.cancel()

    def _spawn(self, coro: Awaitable[Any], name: str) -> None:
        job = asyncio.ensure_future(coro)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)

    # ------------------------------------------------------------------ leaving
    async def leave(self, task: str = "", minutes: int = 0) -> Dict[str, Any]:
        """The owner is leaving now. Returns {'said', 'record'}."""
        async with self._lock:
            options = await self.options()
            away = max(15, min(int(minutes or 0) or AWAY_DEFAULT_MIN, 24 * 60))
            record: Dict[str, Any] = {
                "id": new_id("out"), "left_at": now_iso(), "minutes": int(minutes or 0), "parts": options,
                "returned_at": None, "returned_by": None, "told": False, "steps": [], "upkeep": {},
                "todo": None, "github_before": None,
            }
            said: List[str] = []

            # -- the to-do list: what's built is part of the reply, so it comes first
            if options["todo"] or task:
                record["todo"], line = await self._start_todo(task, away, record["id"])
                if line:
                    said.append(line)

            # -- securing the PC: pause now (the reply says what), lock once the reply is out
            if options["secure"]:
                paused = await self._dispatch("media_control", {"action": "pause"})
                record["steps"].append({"what": "pause", "ok": paused["ok"], "said": paused["message"]})
                if paused["ok"] and (paused.get("data") or {}).get("paused"):
                    said.append(f"I've paused {', '.join(paused['data']['paused'])}")
                elif not paused["ok"]:
                    said.append(f"I couldn't pause what's playing ({paused['message'].rstrip('.')})")
                said.append("I'll lock the PC in a few seconds")
                self._spawn(self._lock_soon(record["id"]), "leaving-lock")

            # -- smart plugs the owner put in the "leaving" routine ("turn off the lamp when I leave")
            if self.smart_plugs is not None:
                try:
                    plugs = await self.smart_plugs.run_routine("leaving")
                except Exception as exc:
                    plugs = {"done": [], "said": f"I couldn't reach your smart plugs ({str(exc)[:80]})"}
                if plugs.get("said"):
                    record["steps"].append({"what": "plugs", "ok": bool(plugs["done"]), "said": plugs["said"]})
                    said.append(plugs["said"])

            # -- upkeep, in the background
            if options["upkeep"]:
                plans = await self._plan_upkeep(record)
                if plans:
                    said.append("while you're out I'll " + _join(plans))

            # -- keeping watch
            if options["watch"]:
                phones = await self._phones()
                record["phones"] = phones
                if phones:
                    said.append("important alerts go to your phone")
                else:
                    said.append("I can't reach your phone with alerts yet (turn on notifications in JARVIS on "
                                "the phone, from its https address), so they'll wait for you here")

            waiting = len(await self.reminders())
            if waiting:
                said.append(f"when you're back I'll remind you of the {waiting} thing{'s' if waiting != 1 else ''} "
                            "you asked" if waiting > 1 else "when you're back I'll remind you of what you asked")

            await self._save(record)
            self._was_idle = False
            self._start_watching()

        if self.audit is not None:
            await self.audit.record("leaving.left", subject=record["id"],
                                    detail={"parts": options, "todo": (record.get("todo") or {}).get("task")})
        if self.activity is not None:
            await self.activity.record("The owner left: " + "; ".join(said)[:300], source="leaving")
        if not said:
            text = "See you later. Everything I'd do while you're out is switched off, so I'll just wait here."
        else:
            text = "See you later. " + _sentence(said) + " Say “I'm back” when you're home."
        return {"said": text, "record": record}

    async def _start_todo(self, task: str, away: int, record_id: str = ""):
        """(todo record, line for the reply)."""
        from_list = None
        if not task:
            items = await self.queue()
            if not items:
                return None, ""
            from_list, task = items[0], items[0]["task"]
        model = _three_d(task)
        if model:
            # "Make me a 3D model of a castle": the 3D tool makes that, not the app builder.
            if self.registry is None or self.registry.get("make_3d_model") is None:
                return {"task": task, "started": False, "why": "3D models aren't available here"}, \
                    f"I can't make “{task}” here: 3D models aren't available"
            self._spawn(self._make_model(record_id, model), "leaving-3d")
            if from_list is not None:
                await self._set_queue([i for i in await self.queue() if i["id"] != from_list["id"]], actor="jarvis")
            return ({"task": task, "started": True, "from_list": from_list is not None, "kind": "3d"},
                    f"I'm making the 3D model of {model}")
        if self.autonomy is None:
            return {"task": task, "started": False, "why": "the while-away builder isn't running"}, \
                f"I can't build “{task}” while you're out: the while-away builder isn't running"
        if getattr(self.autonomy, "busy", False):
            current = getattr(getattr(self.autonomy, "current", None), "prompt", "") or "something"
            return {"task": task, "started": False, "why": "already building"}, \
                f"I'm still building “{current[:60]}”, so “{task}” waits for next time"
        from ..autonomy.session import MAX_WORK_MINUTES

        work = max(10, min(int(away * 0.75), MAX_WORK_MINUTES))
        try:
            await self.autonomy.start(task, away, work, False)
        except (ValueError, RuntimeError) as exc:
            return {"task": task, "started": False, "why": str(exc)}, f"I couldn't start on “{task}”: {exc}"
        if from_list is not None:
            await self._set_queue([i for i in await self.queue() if i["id"] != from_list["id"]], actor="jarvis")
        return ({"task": task, "started": True, "from_list": from_list is not None, "work_minutes": work},
                f"I'm building “{task}” (about {work} minutes of work; anything risky is held for you)")

    async def _make_model(self, record_id: str, description: str) -> None:
        made = await self._dispatch("make_3d_model", {"description": description})
        model = (made.get("data") or {}).get("model") or {}
        await self._note(record_id, model3d={"ok": made["ok"], "title": model.get("title", ""), "id": model.get("id", ""),
                                             "why": "" if made["ok"] else made["message"][:200]})

    async def _lock_soon(self, record_id: str) -> None:
        await asyncio.sleep(self.lock_after_s)
        record = await self.record()
        if record.get("id") != record_id or record.get("returned_at"):
            return                                   # called off, or back already: no lock
        locked = await self._dispatch("power_control", {"action": "lock"})
        async with self._lock:
            record = await self.record()
            if record.get("id") == record_id:
                record["steps"].append({"what": "lock", "ok": locked["ok"], "said": locked["message"]})
                await self._save(record)

    async def _plan_upkeep(self, record: Dict[str, Any]) -> List[str]:
        """Start the upkeep in the background; what it will do, for the reply."""
        plans: List[str] = []
        rid = record["id"]
        if self.reliability is not None:
            plans.append("make a backup")
            self._spawn(self._backup(rid), "leaving-backup")
        if self.self_release is not None and not self.self_release.checking():
            plans.append("check myself for bugs")
            try:
                await self.self_release.start_check()
                record["upkeep"]["check"] = {"started": now_iso()}
            except Exception as exc:
                record["upkeep"]["check"] = {"error": str(exc)[:200]}
                plans.pop()
        stale = await self._stale_watches()
        if stale:
            plans.append(f"refresh {len(stale)} research watch{'es' if len(stale) != 1 else ''}")
            self._spawn(self._refresh_watches(rid, stale), "leaving-watches")
        if self.self_release is not None:
            try:
                record["github_before"] = _github_counts(await self.self_release.github())
            except Exception:
                record["github_before"] = None
            if record["github_before"]:
                plans.append("keep an eye on GitHub")
        return plans

    async def _backup(self, record_id: str) -> None:
        try:
            made = await self.reliability.backup_now(note="while you were out")
            await self._note(record_id, backup={"ok": True, "verified": bool(made.get("verified")),
                                                "size": made.get("size"), "path": made.get("path") or ""})
        except Exception as exc:
            await self._note(record_id, backup={"ok": False, "why": str(exc)[:200]})

    async def _stale_watches(self) -> List[Dict[str, Any]]:
        if self.research_watches is None:
            return []
        try:
            watches = await self.research_watches.list()
        except Exception:
            return []
        stale = [w for w in watches if _minutes_between(w.get("last_run")) >= WATCH_STALE_H * 60
                 or not w.get("last_run")]
        return stale[:WATCHES_AT_MOST]

    async def _refresh_watches(self, record_id: str, watches: List[Dict[str, Any]]) -> None:
        done = []
        for watch in watches:
            try:
                await self.research_watches.run_now(watch["id"])
                done.append(watch.get("topic") or "a watch")
            except Exception:
                logger.debug("research watch refresh failed", exc_info=True)
        await self._note(record_id, watches=done)

    async def _phones(self) -> int:
        if self.web_push is None:
            return 0
        try:
            return len(await self.web_push.devices())
        except Exception:
            return 0

    async def _dispatch(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Through the registry: permissions, device switches, Guardian, audit. "I'm leaving" was the
        owner's go-ahead, so the lock doesn't ask again (a Guardian question still would)."""
        if self.registry is None:
            return {"ok": False, "message": "JARVIS's tools aren't available.", "data": None}
        try:
            result = await self.registry.dispatch(tool, arguments, skip_confirmation=True)
        except Exception as exc:
            return {"ok": False, "message": str(exc)[:200], "data": None}
        return {"ok": bool(result.ok), "message": result.message or "", "data": result.data}

    # ------------------------------------------------------------------ coming back
    def _start_watching(self) -> None:
        if self._watcher is not None and not self._watcher.done():
            return
        self._watcher = asyncio.ensure_future(self._watch())

    async def _watch(self) -> None:
        """Is the owner back at the PC? Input after the PC has been left alone means yes."""
        while self._out:
            await asyncio.sleep(WATCH_EVERY_S)
            try:
                idle = float(self.idle_seconds())
            except Exception:
                continue
            if idle >= BACK_IDLE_S:
                self._was_idle = True
            elif self._was_idle and idle <= BACK_INPUT_S:
                await self.came_back(by="pc")
                return

    async def came_back(self, by: str = "you") -> Optional[Dict[str, Any]]:
        """Mark the owner back (once). At the PC: one notification with the short version."""
        async with self._lock:
            record = await self.record()
            if not record.get("left_at") or record.get("returned_at"):
                return None
            record["returned_at"], record["returned_by"] = now_iso(), by
            record["reminders"] = (record.get("reminders") or []) + await self._take_reminders()
            await self._save(record)
        if self.notifications is not None and by == "pc":
            short = await self.summary(record, brief=True)
            try:
                await self.notifications.create(title="Welcome back", body=short + " Say “I'm back” for the rest.",
                                                priority="normal", source="leaving",
                                                action={"type": "open_panel", "panel": "away"})
            except Exception:
                logger.debug("couldn't notify the return", exc_info=True)
        if self.activity is not None:
            await self.activity.record("The owner is back" + (" (at the PC)" if by == "pc" else ""), source="leaving")
        return record

    async def call_off(self) -> Optional[Dict[str, Any]]:
        """"Never mind, I'm staying": out of away mode now, so alerts come to the PC again and a lock
        still to come is skipped. Nothing already started is undone (the backup, the self-check, a build:
        the reply says how to stop one), and reminders for when they're back wait for the next trip.
        None when they weren't out."""
        async with self._lock:
            record = await self.record()
            if not record.get("left_at") or record.get("returned_at"):
                return None
            record.update(returned_at=now_iso(), returned_by="stayed", called_off=True, told=True)
            await self._save(record)
        if self.activity is not None:
            await self.activity.record("The owner called off leaving", source="leaving")
        lines = ["Okay, you're staying: you're out of away mode, so alerts come to the PC again."]
        if any(step["what"] == "lock" and step["ok"] for step in record.get("steps") or []):
            lines.append("The PC was already locked.")
        todo = record.get("todo") or {}
        if todo.get("started") and todo.get("kind") == "3d":
            lines.append("The 3D model I started will still be made.")
        elif todo.get("started"):
            lines.append(f"I'm still building “{todo['task']}”; say “stop the away work” to stop it.")
        pending = await self.reminders()
        if pending:
            lines.append("I'll still remind you of " + ("what you asked" if len(pending) == 1
                                                         else f"the {len(pending)} things you asked")
                         + " when you're back.")
        return {"said": " ".join(lines), "record": record}

    async def back(self) -> Optional[Dict[str, Any]]:
        """"I'm back": the whole account of the latest trip, or None when there wasn't one."""
        record = await self.record()
        if not record.get("left_at") or (record.get("returned_at") and record.get("told")
                                         and _minutes_between(record.get("returned_at")) > 6 * 60):
            # No trip to tell of (or an old one, already told): only what they asked to be reminded of.
            pending = await self._take_reminders()
            if not pending:
                return None
            return {"said": _reminded(pending), "record": {"reminders": pending}}
        if not record.get("returned_at"):
            record = await self.came_back(by="you") or await self.record()
        else:
            added = await self._take_reminders()          # asked for after they were already back
            if added:
                async with self._lock:
                    record = await self.record()
                    record["reminders"] = (record.get("reminders") or []) + added
                    await self._save(record)
        text = await self.summary(record)
        async with self._lock:
            latest = await self.record()
            if latest.get("id") == record.get("id"):
                latest["told"] = True
                await self._save(latest)
        return {"said": text, "record": record}

    async def summary(self, record: Dict[str, Any], brief: bool = False) -> str:
        """What happened while the owner was out, from what's on record -- never from a guess."""
        lines: List[str] = []
        if record.get("reminders"):
            lines.append(_reminded(record["reminders"]))
        gone = _minutes_between(record.get("left_at"), record.get("returned_at"))
        lines.append(f"You were out for {how_long(gone)}.")

        came_in = await self._while_out(record)
        if came_in:
            important = [n for n in came_in if n.get("priority") in ("high", "critical")]
            titles = "; ".join(n.get("title", "") for n in (important or came_in)[:4])
            lines.append(f"{len(came_in)} notification{'s' if len(came_in) != 1 else ''} came in"
                         + (f", {len(important)} important" if important else "") + f": {titles}.")
        elif (record.get("parts") or {}).get("watch", True):
            lines.append("No notifications came in.")
        if brief:
            todo = record.get("todo") or {}
            if todo.get("started"):
                lines.append(f"I worked on “{todo['task']}”.")
            return " ".join(lines)

        for step in record.get("steps") or []:
            if step["what"] == "lock" and not step["ok"]:
                lines.append(f"Locking the PC didn't work: {step['said'].rstrip('.')}.")
        upkeep = record.get("upkeep") or {}
        backup = upkeep.get("backup")
        if backup:
            lines.append(("I made a backup and checked it." if backup.get("verified") else
                          "I made a backup, but checking it didn't pass.") if backup.get("ok")
                         else f"The backup failed: {backup.get('why', '')}.")
        check = upkeep.get("check") or {}
        if check.get("started"):
            lines.append(await self._check_line(check["started"]))
        elif check.get("error"):
            lines.append(f"I couldn't check myself: {check['error']}.")
        if upkeep.get("watches"):
            lines.append("I refreshed the research watch" + ("es" if len(upkeep["watches"]) != 1 else "")
                         + " on " + _join([f"“{t}”" for t in upkeep["watches"]]) + " (their reports are in your "
                         "notifications).")
        github = await self._github_line(record.get("github_before"))
        if github:
            lines.append(github)
        made = upkeep.get("model3d")
        if made:
            lines.append(f"I made the 3D model “{made.get('title') or 'it'}”: it's in 3D models." if made.get("ok")
                         else f"I couldn't make the 3D model: {made.get('why', '').rstrip('.')}.")
        elif (record.get("todo") or {}).get("kind") == "3d" and (record.get("todo") or {}).get("started"):
            lines.append("The 3D model I started is still being made.")
        todo = record.get("todo") or {}
        if todo and not todo.get("started"):
            lines.append(f"I didn't build “{todo['task']}”: {todo.get('why', '')}.")
        return " ".join(line for line in lines if line)

    async def _while_out(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        if self.notifications is None:
            return []
        start, end = record.get("left_at") or "", record.get("returned_at") or now_iso()
        try:
            listed = await self.notifications.list(include_dismissed=True, limit=200)
        except Exception:
            return []
        return [n for n in listed if start <= (n.get("ts") or "") <= end and n.get("source") != "leaving"]

    async def _check_line(self, started: str) -> str:
        if self.self_release is not None and self.self_release.checking():
            return "I'm still checking myself for bugs; I'll say when it's done."
        result = await self.store.get("self_check", {}) or {}
        if not result or (result.get("at") or "") < started:
            return "Checking myself for bugs didn't finish."
        if result.get("passed"):
            return f"I checked myself for bugs: {result.get('summary', 'all passed')}."
        failed = "; ".join((result.get("failed") or [])[:3])
        return f"Checking myself found problems: {result.get('summary', '')}" + (f" ({failed})." if failed else ".")

    async def _github_line(self, before: Optional[Dict[str, int]]) -> str:
        if not before or self.self_release is None:
            return ""
        try:
            now = await self.self_release.github(fresh=True)
        except Exception:
            return ""
        after = _github_counts(now)
        if not after:
            return ""
        bits = []
        for key, word in (("stars", "star"), ("downloads", "download"), ("forks", "fork")):
            gained = after[key] - before.get(key, after[key])
            if gained > 0:
                bits.append(f"+{gained} {word}{'s' if gained != 1 else ''}")
        known = set(before.get("issue_numbers") or [])
        new_issues = [i for i in now.get("issues") or [] if i.get("number") not in known]
        if new_issues:
            bits.append(f"{len(new_issues)} new issue{'s' if len(new_issues) != 1 else ''}: "
                        + "; ".join(f"#{i['number']} {i.get('title', '')}" for i in new_issues[:3]))
        return ("On GitHub: " + ", ".join(bits) + ".") if bits else ""

    # ------------------------------------------------------------------ for the panel
    async def overview(self) -> Dict[str, Any]:
        record = await self.record()
        public = {k: record.get(k) for k in ("left_at", "returned_at", "returned_by", "todo", "steps", "upkeep",
                                             "told", "minutes")} if record else {}
        return {"options": await self.options(), "queue": await self.queue(), "out": self._out,
                "last": public, "names": PART_NAMES, "reminders": await self.reminders()}


def _three_d(task: str) -> str:
    """What to model, when the task is "make me a 3D model of …"; else ""."""
    try:
        from ..ai.tools.models3d_tools import model_said
    except Exception:
        return ""
    found = model_said(task)
    return found[1].get("description", "") if found and found[0] == "make_3d_model" else ""


def _reminded(items: List[Dict[str, Any]]) -> str:
    texts = [r["text"] for r in items if r.get("text")]
    return ("You asked me to remind you when you got back: " + "; ".join(texts) + ".") if texts else ""


def _github_counts(info: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not info or "stars" not in info:
        return None
    return {"stars": int(info.get("stars") or 0), "forks": int(info.get("forks") or 0),
            "downloads": int(info.get("downloads") or 0),
            "issue_numbers": [i.get("number") for i in info.get("issues") or []]}


def _join(items: List[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _sentence(parts: List[str]) -> str:
    text = "; ".join(p.rstrip(".") for p in parts if p)
    return (text[:1].upper() + text[1:] + ".") if text else ""


def _idle_seconds() -> float:
    from ..intelligence.awareness import idle_seconds

    return idle_seconds()
