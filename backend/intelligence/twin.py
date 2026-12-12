"""
The digital twin (2.0 stage 10): what JARVIS has learned about how you work.

What the owner chose (2026-12-05):

  * It learns from four kinds of thing, all kept on this PC: commands and chats;
    the apps you use (names and times, never screenshots); your projects and
    files; and the rhythm of your calendar and email (who and when, never what
    they say). Calendar and email have a switch each.
  * Predictions are quiet cards on the JARVIS screen: no sound, no notification.
    A card that keeps being ignored or waved away stops being shown.
  * Adapting: JARVIS says what it noticed and asks once. A yes becomes a rule you
    can see and undo (an automation, or a setting); a no is remembered.
  * The "You" page shows every item with where it came from. Any item can be
    corrected or deleted, and a whole kind of learning can be switched off --
    which also forgets what was learned from it.

Nothing here leaves the PC. The learned profile is given to a local model only
(ai/orchestrator.py), never to a cloud one.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.util import iso, new_id, now_iso, parse_iso, truncate
from ..security.vault import fingerprint as _kept_as
from .patterns import normalise as _normalise_command
from ..db.database import dumps, loads

logger = logging.getLogger("jarvis.twin")

SETTING = "twin"
SOURCES: Dict[str, Dict[str, str]] = {
    "commands": {"label": "Commands and chats",
                 "what": "What you ask JARVIS, how often, and at what times of day."},
    "apps": {"label": "Apps you use",
             "what": "Which apps you use and when: names and times only, never screenshots."},
    "projects": {"label": "Projects and files",
                 "what": "The projects open in your code editor, and the folders you change files in."},
    "calendar": {"label": "Calendar",
                 "what": "When your events happen: days and times only, never titles or details."},
    "email": {"label": "Email",
              "what": "Who emails you and when: never subjects or what the emails say."},
}
KIND_LABELS = {                         # (in the order the You page lists them)
    "answer_style": "How you like answers",
    "command_routine": "Something you ask at the same time",
    "frequent_command": "Something you ask often",
    "favourite_app": "An app you use a lot",
    "app_routine": "An app you open at the same time",
    "app_pair": "Apps you use together",
    "project": "A project you're working on",
    "folder": "A folder you're working in",
    "calendar_rhythm": "A regular time in your calendar",
    "busy_day": "Your busiest day",
    "email_contact": "Someone who emails you often",
    "email_rhythm": "When your email comes in",
}
# Things JARVIS may ask about once: a yes turns them into a rule.
ASKABLE = {"app_routine", "app_pair", "command_routine", "answer_style"}

REFRESH_SECONDS = 6 * 3600
FIRST_REFRESH_SECONDS = 120
STALE_DAYS = 14              # not seen again for this long (and nothing said about it): it fades out
APP_DAYS = 28
CALENDAR_DAYS = 42
MUTE_AFTER = 3               # waved away or ignored this many more times than used: stop showing the card
FOLDER_SCAN_SECONDS = 15    # longest the recently-changed-files walk may take
SCREEN_DAYS = 3              # an unanswered question leaves the screen after this many days (stays on the You page)

_DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_CRON_DAYS = {"weekdays": "1-5", "weekends": "0,6", "every day": "*"}
_SHORTER = re.compile(r"\b(?:shorter|too long|(?:be|keep it|keep them) (?:brief|short)|less detail|tl ?;? ?dr)\b", re.I)
_LONGER = re.compile(r"\b(?:more detail(?:ed)?|go deeper|elaborate|explain (?:it |that )?more|longer answers?)\b", re.I)

# Not apps anyone "uses": the shell, Windows' own helpers, JARVIS's own processes.
_SKIP_APPS = {
    "explorer.exe", "searchhost.exe", "searchapp.exe", "shellexperiencehost.exe",
    "startmenuexperiencehost.exe", "lockapp.exe", "textinputhost.exe", "applicationframehost.exe",
    "systemsettingsbroker.exe", "dwm.exe", "pickerhost.exe", "openwith.exe", "consent.exe",
    "python.exe", "pythonw.exe", "py.exe", "googledrivefs.exe", "onedrive.exe",
    "rundll32.exe", "taskmgr.exe", "snippingtool.exe",
}
_NAMES = {
    "chrome.exe": "Chrome", "msedge.exe": "Edge", "firefox.exe": "Firefox", "opera.exe": "Opera",
    "brave.exe": "Brave", "code.exe": "VS Code", "cursor.exe": "Cursor", "claude.exe": "Claude",
    "discord.exe": "Discord", "spotify.exe": "Spotify", "steam.exe": "Steam", "steamwebhelper.exe": "Steam",
    "epicgameslauncher.exe": "Epic Games Launcher", "fortniteclient-win64-shipping.exe": "Fortnite",
    "winword.exe": "Word", "excel.exe": "Excel", "powerpnt.exe": "PowerPoint", "outlook.exe": "Outlook",
    "olk.exe": "Outlook", "ms-teams.exe": "Teams", "teams.exe": "Teams", "windowsterminal.exe": "Terminal",
    "devenv.exe": "Visual Studio", "notepad.exe": "Notepad", "obs64.exe": "OBS", "vlc.exe": "VLC",
}
_EDITORS = {"code.exe", "cursor.exe", "code - insiders.exe", "windsurf.exe", "devenv.exe", "zed.exe",
            "sublime_text.exe", "pycharm64.exe", "idea64.exe", "webstorm64.exe", "rider64.exe"}
_NOT_PROJECTS = {"welcome", "settings", "keyboard shortcuts", "release notes", "untitled", "get started"}
_DULL_FOLDERS = ("\\appdata\\", "/appdata/", "node_modules", "__pycache__", "\\.git\\", "/.git/",
                 "\\temp\\", "/tmp/", "\\.cache", "/.cache", "\\$recycle.bin")


def app_name(process: str) -> str:
    """'Discord.exe' -> 'Discord', 'steamwebhelper.exe' -> 'Steam'."""
    lowered = (process or "").lower()
    if lowered in _NAMES:
        return _NAMES[lowered]
    stem = re.sub(r"\.exe$", "", process or "", flags=re.I).replace("_", " ").strip()
    return stem.title() if stem.islower() or stem.isupper() else stem


def _key(kind: str, identity: str) -> str:
    """A stable id with no names in it: the key column isn't encrypted."""
    return f"{kind}:{hashlib.sha256(identity.lower().encode('utf-8')).hexdigest()[:20]}"


def _clock(minute: int) -> str:
    return f"{(minute // 60) % 24:02d}:{minute % 60:02d}"


def _days_words(days: str) -> str:
    return {"weekdays": " on weekdays", "weekends": " at weekends"}.get(days, "")


def _part_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def _duration(seconds: float) -> str:
    if seconds < 3600:
        return f"{max(1, round(seconds / 60))} min"
    hours = seconds / 3600
    return f"{hours:.1f} h" if hours < 10 else f"{round(hours)} h"


def _which_days(dates: List[Any]) -> str:
    if not dates:
        return "every day"
    weekdays = sum(1 for d in dates if d.weekday() < 5) / len(dates)
    if weekdays >= 0.85:
        return "weekdays"
    if weekdays <= 0.15:
        return "weekends"
    return "every day"


def _day_fits(days: str, moment: datetime) -> bool:
    if days == "weekdays":
        return moment.weekday() < 5
    if days == "weekends":
        return moment.weekday() >= 5
    return True


def _decode(row: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(row)
    item["data"] = loads(item.get("data"), {}) or {}
    item["rule"] = loads(item.get("rule"), {}) or {}
    item["feedback"] = loads(item.get("feedback"), {}) or {}
    return item


class DigitalTwin:
    def __init__(self, db, settings_store, activity=None, services: Optional[Dict[str, Any]] = None):
        self.db = db
        self.settings_store = settings_store
        self.activity = activity
        self.services = services if services is not None else {}
        self.refreshed_at = ""
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None

    # ==================================================================
    # lifecycle
    # ==================================================================
    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="digital-twin")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_REFRESH_SECONDS)
        while True:
            try:
                await self.refresh()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("learning about the owner failed")
            await asyncio.sleep(REFRESH_SECONDS)

    # ==================================================================
    # settings
    # ==================================================================
    async def settings(self) -> Dict[str, Any]:
        stored = await self.settings_store.get(SETTING, {}) or {}
        learning = {key: True for key in SOURCES}
        for key, value in (stored.get("learning") or {}).items():
            if key in SOURCES:
                learning[key] = bool(value)
        return {"learning": learning, "cards": bool(stored.get("cards", True))}

    async def configure(self, learning: Optional[Dict[str, bool]] = None,
                        cards: Optional[bool] = None) -> Dict[str, Any]:
        """Switch kinds of learning (and the quiet cards) on or off. Off forgets what
        that kind taught -- except the answers you gave, so a no stays a no and a
        rule you said yes to stays until you undo it."""
        stored = dict(await self.settings_store.get(SETTING, {}) or {})
        current = (await self.settings())["learning"]
        turned_off: List[str] = []
        if learning:
            unknown = [k for k in learning if k not in SOURCES]
            if unknown:
                raise ValueError(f"Unknown kind of learning: {', '.join(unknown)}")
            for key, value in learning.items():
                if current.get(key) and not value:
                    turned_off.append(key)
                current[key] = bool(value)
            stored["learning"] = current
        if cards is not None:
            stored["cards"] = bool(cards)
        await self.settings_store.set(SETTING, stored)
        forgotten = 0
        for source in turned_off:
            forgotten += await self.db.execute(
                "DELETE FROM twin_items WHERE source = ? AND status != 'deleted'"
                " AND offer NOT IN ('yes', 'no', 'undone')", (source,))
            # What's kept (the answers) loses its learned details too.
            await self.db.execute(
                "UPDATE twin_items SET evidence = '', owner_text = '' WHERE source = ?", (source,))
            await self._record(f"Stopped learning from {SOURCES[source]['label'].lower()} and forgot what it learned",
                               "twin.learning_off", {"source": source})
        return {**(await self.settings()), "forgotten": forgotten}

    # ==================================================================
    # learning
    # ==================================================================
    async def refresh(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        async with self._lock:
            now = (now or datetime.now()).astimezone()
            learning = (await self.settings())["learning"]
            learned: Dict[str, Optional[int]] = {}
            collectors = (("commands", self._commands), ("apps", self._apps), ("projects", self._projects),
                          ("calendar", self._calendar), ("email", self._email))
            for source, collect in collectors:
                if not learning.get(source):
                    continue
                try:
                    found = await collect(now)
                except Exception:
                    logger.warning("learning from %s failed", source, exc_info=True)
                    learned[source] = None
                    continue
                learned[source] = await self._save(source, found, now)
            self.refreshed_at = now_iso()
            return {"learned": learned, "refreshed_at": self.refreshed_at}

    async def _save(self, source: str, found: List[Dict[str, Any]], now: datetime) -> int:
        stamp = now_iso()
        for item in found:
            key = _key(item["kind"], item["identity"])
            row = await self.db.fetch_one("SELECT id, status FROM twin_items WHERE key = ?", (key,))
            values = (item["text"], item["evidence"], dumps(item.get("data") or {}),
                      round(float(item.get("confidence", 0.5)), 2))
            if row is None:
                await self.db.execute(
                    "INSERT INTO twin_items (id, key, source, kind, text, evidence, data, confidence,"
                    " first_seen, last_seen, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (new_id("twin"), key, source, item["kind"], *values, stamp, stamp, stamp))
            elif row["status"] != "deleted":          # deleted stays deleted: never learned again
                await self.db.execute(
                    "UPDATE twin_items SET text = ?, evidence = ?, data = ?, confidence = ?,"
                    " last_seen = ?, updated_at = ? WHERE id = ?", (*values, stamp, stamp, row["id"]))
        # Habits change: what hasn't been seen for a while fades out, unless the
        # owner said something about it (corrected it, or answered its question).
        await self.db.execute(
            "DELETE FROM twin_items WHERE source = ? AND status = 'active' AND offer IN ('', 'asked')"
            " AND last_seen < ?", (source, iso(now - timedelta(days=STALE_DAYS))))
        return len(found)

    # -- commands and chats ---------------------------------------------
    async def _commands(self, now: datetime) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT normalised, example, count, hour_hist, weekday_hist, first_used, last_used"
            " FROM command_patterns ORDER BY count DESC LIMIT 2000")
        out: List[Dict[str, Any]] = []
        style = Counter()
        routines: List[Dict[str, Any]] = []
        frequent: List[Dict[str, Any]] = []
        for row in rows:
            # `normalised` is stored as a fingerprint; the readable form comes from the example.
            words = _normalise_command(row["example"] or "")
            said = f"{row['example']} {words}"
            count = int(row["count"] or 0)
            if _SHORTER.search(said):
                style["concise"] += count
                continue
            if _LONGER.search(said):
                style["detailed"] += count
                continue
            if count < 5 or len((row["example"] or "").strip()) < 3:
                continue
            hours = {int(h): int(n) for h, n in (loads(row["hour_hist"], {}) or {}).items()}
            weekdays = {int(d): int(n) for d, n in (loads(row["weekday_hist"], {}) or {}).items()}
            best_hour, best = max(((h, hours.get(h, 0) + hours.get((h + 1) % 24, 0)) for h in range(24)),
                                  key=lambda pair: pair[1])
            share = best / max(1, count)
            if share >= 0.5:
                peak = best_hour if hours.get(best_hour, 0) >= hours.get((best_hour + 1) % 24, 0) \
                    else (best_hour + 1) % 24
                total_days = sum(weekdays.values()) or 1
                weekday_share = sum(n for d, n in weekdays.items() if d < 5) / total_days
                days = "weekdays" if weekday_share >= 0.85 else "weekends" if weekday_share <= 0.15 else "every day"
                routines.append({
                    "kind": "command_routine", "identity": words,
                    "text": f"You usually ask “{truncate(row['example'], 80)}” between "
                            f"{best_hour:02d}:00 and {(best_hour + 2) % 24:02d}:00{_days_words(days)}.",
                    "evidence": f"{best} of the {count} times you asked it were at that time of day.",
                    "data": {"command": row["example"], "normalised": words, "start_hour": best_hour,
                             "peak_hour": peak, "days": days, "times": count},
                    "confidence": min(0.95, 0.35 + share * 0.5 + min(count, 30) / 200),
                })
            else:
                frequent.append({
                    "kind": "frequent_command", "identity": words,
                    "text": f"You often ask JARVIS: “{truncate(row['example'], 80)}”.",
                    "evidence": f"{count} times since {(parse_iso(row['first_used']) or now).astimezone():%d %B %Y}.",
                    "data": {"command": row["example"], "times": count},
                    "confidence": min(0.95, 0.4 + count / 40),
                })
        out.extend(routines[:5])
        out.extend(frequent[:5])
        wants = "concise" if style["concise"] >= style["detailed"] else "detailed"
        times = style[wants]
        if times >= 3:
            out.append({
                "kind": "answer_style", "identity": f"answer_style:{wants}",
                "text": ("You often ask for shorter answers." if wants == "concise"
                         else "You often ask for more detail."),
                "evidence": (f"You've said things like “shorter” or “too long” {times} times." if wants == "concise"
                             else f"You've asked for more detail {times} times."),
                "data": {"wants": wants, "times": times},
                "confidence": min(0.95, 0.5 + times / 20),
            })
        return out

    # -- apps you use -------------------------------------------------------
    async def _focus(self, now: datetime, days: int) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all(
            "SELECT app, title, started_at, seconds FROM focus_sessions WHERE idle = 0 AND started_at >= ?"
            " ORDER BY started_at", (iso(now - timedelta(days=days)),))
        out = []
        for row in rows:
            started = parse_iso(row["started_at"])
            if started is None:
                continue
            out.append({**row, "local": started.astimezone(now.tzinfo)})
        return out

    async def _apps(self, now: datetime) -> List[Dict[str, Any]]:
        sessions = [s for s in await self._focus(now, APP_DAYS)
                    if (s["app"] or "").lower() not in _SKIP_APPS and s["app"]]
        seconds: Counter = Counter()
        part_seconds: Dict[str, Counter] = defaultdict(Counter)
        exes: Dict[str, set] = defaultdict(set)
        first_open: Dict[Any, Dict[str, datetime]] = defaultdict(dict)   # date -> name -> first time
        for s in sessions:
            name = app_name(s["app"])
            exes[name].add(s["app"])
            seconds[name] += int(s["seconds"] or 0)
            part_seconds[name][_part_of_day(s["local"].hour)] += int(s["seconds"] or 0) or 1
            day = s["local"].date()
            if name not in first_open[day]:
                first_open[day][name] = s["local"]

        out: List[Dict[str, Any]] = []
        total_all = sum(seconds.values()) or 1
        for rank, (name, secs) in enumerate(seconds.most_common(5)):
            if secs < 1800:
                break
            part = part_seconds[name].most_common(1)[0][0]
            lead = f"Your most-used app is {name}" if rank == 0 else f"You use {name} a lot"
            out.append({
                "kind": "favourite_app", "identity": name,
                "text": f"{lead}: about {_duration(secs)} in the last 4 weeks, mostly in the {part}.",
                "evidence": f"Time {name} was the window in front, while you were at the PC.",
                "data": {"app": name, "exes": sorted(exes[name]), "seconds": secs, "part": part},
                "confidence": min(0.95, 0.55 + secs / total_all),
            })

        # Routines: the time of day you first open an app.
        by_app: Dict[str, List[datetime]] = defaultdict(list)
        for day, opened in first_open.items():
            for name, moment in opened.items():
                by_app[name].append(moment)
        routines = []
        for name, moments in by_app.items():
            if len(moments) < 5:
                continue
            minutes = [m.hour * 60 + m.minute for m in moments]
            best = []
            for start in range(0, 24 * 60, 30):
                inside = [m for m in minutes if start <= m < start + 120]
                if len(inside) > len(best):
                    best = inside
            share = len(best) / len(moments)
            if share < 0.6:
                continue
            typical = sorted(best)[len(best) // 2]
            typical = int(round(typical / 15.0) * 15) % (24 * 60)
            # Told as "within an hour of the usual time", counted that way too.
            near = [m for m in moments if abs(m.hour * 60 + m.minute - typical) <= 60]
            days = _which_days([m.date() for m in near])
            routines.append({
                "kind": "app_routine", "identity": name,
                "text": f"You usually open {name} around {_clock(typical)}{_days_words(days)}.",
                "evidence": (f"On {len(near)} of the {len(moments)} days you used it in the last 4 weeks, "
                             f"you first opened it between {_clock(max(0, typical - 60))} and "
                             f"{_clock(min(24 * 60 - 1, typical + 60))}."),
                "data": {"app": name, "exes": sorted(exes[name]), "minute": typical, "days": days,
                         "open_days": len(moments)},
                "confidence": min(0.95, 0.3 + share * 0.5 + min(len(moments), 20) / 100),
            })
        routines.sort(key=lambda r: -r["confidence"])

        # Pairs: B opened within five minutes after A, day after day.
        pairs: Counter = Counter()
        for day, opened in first_open.items():
            ordered = sorted(opened.items(), key=lambda kv: kv[1])
            for i, (a, at) in enumerate(ordered):
                for b, bt in ordered[i + 1:]:
                    gap = (bt - at).total_seconds()
                    if gap > 300:
                        break
                    if gap > 0:
                        pairs[(a, b)] += 1
        found_pairs = []
        for (a, b), together in pairs.most_common():
            a_days = len(by_app.get(a, []))
            if together < 4 or together / max(1, a_days) < 0.5:
                continue
            found_pairs.append({
                "kind": "app_pair", "identity": f"{a}>{b}",
                "text": f"When you open {a}, you usually open {b} within a few minutes.",
                "evidence": f"{together} of the {a_days} days you used {a} in the last 4 weeks.",
                "data": {"app": a, "then": b, "app_exes": sorted(exes[a]), "together": together},
                "confidence": min(0.95, 0.3 + together / max(1, a_days) * 0.5 + min(together, 20) / 100),
            })
        found_pairs = found_pairs[:3]
        # An app that just follows another one (Discord after Steam) is the pair's
        # habit, not its own: one question about it, not two.
        followers = {p["data"]["then"] for p in found_pairs}
        out.extend([r for r in routines if r["data"]["app"] not in followers][:5])
        out.extend(found_pairs)
        return out

    # -- projects and files ---------------------------------------------------
    async def _projects(self, now: datetime) -> List[Dict[str, Any]]:
        sessions = [s for s in await self._focus(now, APP_DAYS) if (s["app"] or "").lower() in _EDITORS]
        time_in: Counter = Counter()
        editor: Dict[str, str] = {}
        last: Dict[str, datetime] = {}
        shown: Dict[str, str] = {}
        for s in sessions:
            project = _project_from_title(s["title"] or "", s["app"])
            if not project:
                continue
            key = project.lower()
            shown.setdefault(key, project)
            time_in[key] += int(s["seconds"] or 0)
            editor[key] = app_name(s["app"])
            last[key] = max(last.get(key, s["local"]), s["local"])
        out: List[Dict[str, Any]] = []
        for key, secs in time_in.most_common(6):
            if secs < 1200:
                break
            out.append({
                "kind": "project", "identity": key,
                "text": f"You've been working on {shown[key]}: about {_duration(secs)} in {editor[key]} "
                        f"over the last 4 weeks.",
                "evidence": f"From your code editor's window titles; last worked on {last[key]:%A %d %B}.",
                "data": {"project": shown[key], "editor": editor[key], "seconds": secs},
                "confidence": min(0.95, 0.5 + secs / 36000),
            })

        fileops = self.services.get("fileops")
        if fileops is not None:
            try:
                # A walk of every allowed folder can take a while: give it a limit,
                # so "look again" answers promptly (the folders wait for next time). The walk
                # stops itself at the limit; wait_for is only the backstop.
                recent = await asyncio.wait_for(
                    fileops.recent_files(hours=168, limit=400, seconds=FOLDER_SCAN_SECONDS),
                    FOLDER_SCAN_SECONDS * 2)
                if recent.get("partial"):                 # half a walk would skew the folders
                    logger.info("recently changed files took too long to list; folders skipped this time")
                    recent = {}
            except asyncio.TimeoutError:
                logger.info("recently changed files took too long to list; folders skipped this time")
                recent = {}
            except Exception:
                logger.debug("recent files unavailable", exc_info=True)
                recent = {}
            # The top folders themselves (home, Documents, Downloads) hold settings files and
            # downloads, not work: only folders inside them count.
            try:
                tops = {str(root).lower() for root in fileops._roots()} | {str(Path.home()).lower()}
            except Exception:
                tops = {str(Path.home()).lower()}
            folders: Counter = Counter()
            for item in (recent or {}).get("files", []):
                path = str(item.get("path") or "")
                if (not path or Path(path).name.startswith(".")
                        or any(dull in path.lower() for dull in _DULL_FOLDERS)):
                    continue
                parent = Path(path).parent
                if str(parent).lower() in tops or any(part.startswith(".") for part in parent.parts):
                    continue
                folders[str(parent)] += 1
            projects = {key for key in time_in}
            added = 0
            for folder, files in folders.most_common():
                if files < 5 or added >= 4:
                    break
                name = Path(folder).name or folder
                if name.lower() in projects:
                    continue
                added += 1
                out.append({
                    "kind": "folder", "identity": folder,
                    "text": f"You've been changing files in {name} ({files} this week).",
                    "evidence": "Recently changed files, in the folders JARVIS is allowed to look in.",
                    "data": {"folder": folder, "files": files},
                    "confidence": min(0.9, 0.4 + files / 50),
                })
        return out

    # -- calendar -------------------------------------------------------------
    async def _calendar(self, now: datetime) -> List[Dict[str, Any]]:
        start = now - timedelta(days=CALENDAR_DAYS)
        rows = await self.db.fetch_all(
            "SELECT start_at, all_day FROM calendar_events WHERE start_at >= ?",
            ((start - timedelta(days=1)).date().isoformat(),))
        slots: Counter = Counter()
        per_day: Counter = Counter()
        for row in rows:
            moment = parse_iso(row["start_at"])
            if moment is None:
                continue
            moment = moment.astimezone(now.tzinfo)
            if not (start <= moment <= now):
                continue
            per_day[moment.weekday()] += 1
            if not row["all_day"]:
                slots[(moment.weekday(), moment.hour)] += 1
        out: List[Dict[str, Any]] = []
        for (weekday, hour), times in slots.most_common(3):
            if times < 3:
                break
            out.append({
                "kind": "calendar_rhythm", "identity": f"{weekday}:{hour}",
                "text": f"You often have something on {_DAY_NAMES[weekday]}s around {hour:02d}:00.",
                "evidence": f"{times} events at about that time in the last 6 weeks.",
                "data": {"weekday": weekday, "hour": hour, "times": times},
                "confidence": min(0.95, 0.4 + times / 10),
            })
        weeks = CALENDAR_DAYS / 7
        if sum(per_day.values()) >= 10:
            day, count = per_day.most_common(1)[0]
            others = [per_day.get(d, 0) for d in range(7) if d != day]
            average = count / weeks
            if average >= 1.5 and count >= 1.5 * (sum(others) / len(others) or 0.1):
                out.append({
                    "kind": "busy_day", "identity": "busy_day",
                    "text": f"{_DAY_NAMES[day]} is usually your busiest day: about {round(average)} events.",
                    "evidence": f"{count} events on {_DAY_NAMES[day]}s in the last 6 weeks.",
                    "data": {"weekday": day, "average": round(average, 1)},
                    "confidence": 0.6,
                })
        return out

    # -- email ----------------------------------------------------------------
    async def _email(self, now: datetime) -> List[Dict[str, Any]]:
        email = self.services.get("email")
        if email is None:
            return []
        try:
            result = await email.inbox(unread_only=False, limit=50)
        except Exception:
            logger.debug("no inbox to learn from", exc_info=True)       # not set up: nothing to learn
            return []
        messages = (result or {}).get("messages") or []
        senders: Counter = Counter()
        names: Dict[str, str] = {}
        parts: Counter = Counter()
        for message in messages:                    # who and when only: subjects and snippets are never read
            address = (message.get("from_address") or "").strip().lower()
            if address:
                senders[address] += 1
                names.setdefault(address, (message.get("from") or "").strip())
            sent = parse_iso(message.get("date"))
            if sent is not None:
                parts[_part_of_day(sent.astimezone(now.tzinfo).hour)] += 1
        out: List[Dict[str, Any]] = []
        for address, count in senders.most_common(5):
            if count < 3:
                break
            who = names.get(address) or address
            out.append({
                "kind": "email_contact", "identity": address,
                "text": f"{who} emails you often.",
                "evidence": f"{count} of your last {len(messages)} emails.",
                "data": {"name": names.get(address, ""), "address": address, "count": count},
                "confidence": min(0.95, 0.4 + count / len(messages)),
            })
        dated = sum(parts.values())
        if dated >= 15:
            part, count = parts.most_common(1)[0]
            if count / dated >= 0.5:
                out.append({
                    "kind": "email_rhythm", "identity": "email_when",
                    "text": f"Most of your email arrives in the {part}.",
                    "evidence": f"{count} of your last {dated} emails.",
                    "data": {"part": part, "count": count},
                    "confidence": min(0.9, 0.3 + count / dated * 0.6),
                })
        return out

    # ==================================================================
    # the You page
    # ==================================================================
    async def profile(self) -> Dict[str, Any]:
        config = await self.settings()
        personality = await self.settings_store.get("personality", {}) or {}
        rows = [_decode(r) for r in await self.db.fetch_all(
            "SELECT * FROM twin_items ORDER BY confidence DESC, updated_at DESC")]
        order = {kind: n for n, kind in enumerate(KIND_LABELS)}
        sources = []
        for key, about in SOURCES.items():
            items = [self._view(r) for r in sorted(rows, key=lambda r: (order.get(r["kind"], 99), -r["confidence"]))
                     if r["source"] == key and r["status"] in ("active", "corrected") and config["learning"][key]]
            sources.append({"key": key, **about, "learning": config["learning"][key], "items": items})
        return {
            "sources": sources,
            "questions": [q for r in rows if (q := self._question(r, config, personality))],
            "rules": [self._rule_view(r) for r in rows if r["offer"] == "yes"],
            "said_no": sum(1 for r in rows if r["offer"] == "no"),
            "deleted": sum(1 for r in rows if r["status"] == "deleted" and r["offer"] != "yes"),
            "cards": config["cards"],
            "refreshed_at": self.refreshed_at,
        }

    def _view(self, row: Dict[str, Any]) -> Dict[str, Any]:
        feedback = row["feedback"]
        return {
            "id": row["id"], "kind": row["kind"], "label": KIND_LABELS.get(row["kind"], row["kind"]),
            "text": row["owner_text"] or row["text"], "learned": row["text"],
            "corrected": row["status"] == "corrected", "evidence": row["evidence"],
            "confidence": row["confidence"], "muted": bool(feedback.get("muted")),
            "offer": row["offer"], "first_seen": row["first_seen"], "last_seen": row["last_seen"],
        }

    def _rule_view(self, row: Dict[str, Any]) -> Dict[str, Any]:
        rule = row["rule"]
        return {"id": row["id"], "says": rule.get("says", ""), "kind": rule.get("kind", ""),
                "automation_id": rule.get("automation_id", ""), "made_at": rule.get("made_at", ""),
                "noticed": row["owner_text"] or row["text"]}

    async def _item(self, item_id: str) -> Dict[str, Any]:
        row = await self.db.fetch_one("SELECT * FROM twin_items WHERE id = ?", (item_id,))
        if row is None:
            raise KeyError("There's no such item on the You page.")
        return _decode(row)

    async def correct(self, item_id: str, text: str) -> Dict[str, Any]:
        """The owner's own words replace what was learned (empty: go back to it)."""
        item = await self._item(item_id)
        if item["status"] == "deleted":
            raise ValueError("That item was deleted.")
        words = " ".join((text or "").split())[:300]
        await self.db.execute(
            "UPDATE twin_items SET owner_text = ?, status = ?, updated_at = ? WHERE id = ?",
            (words, "corrected" if words else "active", now_iso(), item_id))
        await self._record("Corrected something JARVIS learned about you" if words
                           else "Put back what JARVIS learned about you", "twin.corrected", {"kind": item["kind"]})
        return self._view(await self._item(item_id))

    async def delete(self, item_id: str) -> Dict[str, Any]:
        """Forgotten, and never learned again. Only a fingerprint of it is kept
        (and, if you said yes to a rule from it, what's needed to undo that)."""
        item = await self._item(item_id)
        await self.db.execute(
            "UPDATE twin_items SET status = 'deleted', text = '', evidence = '', data = '{}', owner_text = '',"
            " feedback = '{}', offer = CASE WHEN offer = 'yes' THEN 'yes' ELSE '' END, updated_at = ? WHERE id = ?",
            (now_iso(), item_id))
        await self._record("Deleted something JARVIS learned about you", "twin.deleted", {"kind": item["kind"]})
        return {"deleted": item_id}

    async def relearn(self) -> int:
        """Let deleted things be learned again."""
        count = await self.db.execute("DELETE FROM twin_items WHERE status = 'deleted' AND offer != 'yes'")
        await self._record("Allowed deleted items to be learned again", "twin.relearn", {"count": count})
        return count

    async def unmute(self, item_id: str) -> Dict[str, Any]:
        await self._item(item_id)
        await self.db.execute("UPDATE twin_items SET feedback = '{}', updated_at = ? WHERE id = ?",
                              (now_iso(), item_id))
        return self._view(await self._item(item_id))

    # ==================================================================
    # quiet cards: predictions, and the one question at a time
    # ==================================================================
    async def cards(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        now = (now or datetime.now()).astimezone()
        config = await self.settings()
        if not config["cards"]:
            return {"cards": [], "question": None}
        today = now.date().isoformat()
        rows = [_decode(r) for r in await self.db.fetch_all(
            "SELECT * FROM twin_items WHERE status = 'active' AND kind IN ('app_routine', 'command_routine')")]
        found = []
        for row in rows:
            feedback = row["feedback"]
            if (not config["learning"].get(row["source"]) or feedback.get("muted")
                    or feedback.get("answered_on") == today or row["offer"] == "yes"):
                continue
            card = await (self._app_card(row, now) if row["kind"] == "app_routine" else self._command_card(row, now))
            if card:
                found.append(card)
        found.sort(key=lambda c: -c["confidence"])
        found = found[:3]
        for card in found:
            await self._shown(card["id"], today)

        personality = await self.settings_store.get("personality", {}) or {}
        question = None
        for row in [_decode(r) for r in await self.db.fetch_all(
                "SELECT * FROM twin_items WHERE status = 'active' AND offer IN ('', 'asked')"
                " ORDER BY confidence DESC")]:
            asked = self._question(row, config, personality)
            if asked is None:
                continue
            days = row["feedback"].get("asked_days", [])
            if len(days) >= SCREEN_DAYS and today not in days:
                continue                       # asked on three days already: it waits on the You page
            if today not in days:
                days = (days + [today])[-SCREEN_DAYS:]
                feedback = {**row["feedback"], "asked_days": days}
                await self.db.execute("UPDATE twin_items SET offer = 'asked', feedback = ? WHERE id = ?",
                                      (dumps(feedback), row["id"]))
            question = asked
            break
        return {"cards": found, "question": question}

    async def _app_card(self, row: Dict[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
        data = row["data"]
        minute, name = int(data.get("minute", -1)), data.get("app", "")
        if minute < 0 or not name or not _day_fits(data.get("days", ""), now):
            return None
        current = now.hour * 60 + now.minute
        if not (minute - 30 <= current <= minute + 90):
            return None
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        exes = data.get("exes") or []
        if exes:
            marks = ",".join("?" for _ in exes)
            opened = await self.db.fetch_value(
                f"SELECT COUNT(*) FROM focus_sessions WHERE app IN ({marks}) AND started_at >= ?",
                (*exes, iso(midnight)), default=0)
            if opened:
                return None                    # already open today: nothing to predict
        return {"id": row["id"], "kind": "app", "title": f"Open {name}?",
                "body": f"You usually open it around {_clock(minute)}.", "why": row["evidence"],
                "command": f"open {name}", "confidence": row["confidence"]}

    async def _command_card(self, row: Dict[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
        data = row["data"]
        start, command = int(data.get("start_hour", -1)), data.get("command", "")
        if start < 0 or not command or not _day_fits(data.get("days", ""), now):
            return None
        if not (start <= now.hour < start + 2 or (start == 23 and now.hour == 0)):
            return None
        used = await self.db.fetch_value("SELECT last_used FROM command_patterns WHERE normalised = ?",
                                         (_kept_as(data.get("normalised", "")),), default=None)
        last = parse_iso(used)
        if last is not None and last.astimezone(now.tzinfo).date() == now.date():
            return None                        # already asked today
        return {"id": row["id"], "kind": "command", "title": f"“{truncate(command, 70)}”?",
                "body": f"You usually ask this between {start:02d}:00 and {(start + 2) % 24:02d}:00.",
                "why": row["evidence"], "command": command, "confidence": row["confidence"]}

    async def _shown(self, item_id: str, today: str) -> None:
        item = await self._item(item_id)
        feedback = dict(item["feedback"])
        if feedback.get("shown_on") == today:
            return
        previous = feedback.get("shown_on")
        if previous and feedback.get("answered_on") != previous:
            feedback["ignored"] = int(feedback.get("ignored", 0)) + 1     # shown that day, never touched
        feedback["shown"] = int(feedback.get("shown", 0)) + 1
        feedback["shown_on"] = today
        feedback["muted"] = _muted(feedback)
        await self.db.execute("UPDATE twin_items SET feedback = ? WHERE id = ?", (dumps(feedback), item_id))

    async def answer_card(self, item_id: str, answer: str, now: Optional[datetime] = None) -> Dict[str, Any]:
        """'used' (the owner tapped it) or 'dismissed' (not now). Either way it's done for today."""
        if answer not in ("used", "dismissed"):
            raise ValueError("The answer is 'used' or 'dismissed'.")
        item = await self._item(item_id)
        feedback = dict(item["feedback"])
        feedback[answer] = int(feedback.get(answer, 0)) + 1
        feedback["answered_on"] = (now or datetime.now()).astimezone().date().isoformat()
        feedback["muted"] = _muted(feedback)
        await self.db.execute("UPDATE twin_items SET feedback = ? WHERE id = ?", (dumps(feedback), item_id))
        return {"id": item_id, "muted": feedback["muted"]}

    # ==================================================================
    # asking once, and the rules a yes makes
    # ==================================================================
    def _question(self, row: Dict[str, Any], config: Dict[str, Any],
                  personality: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if (row["kind"] not in ASKABLE or row["status"] != "active" or row["offer"] not in ("", "asked")
                or not config["learning"].get(row["source"])):
            return None
        data = row["data"]
        if row["kind"] == "app_routine":
            ask = f"Want me to open {data.get('app')} for you at {_clock(int(data.get('minute', 0)))}" \
                  f"{_days_words(data.get('days', ''))}?"
        elif row["kind"] == "app_pair":
            ask = f"Want me to open {data.get('then')} whenever {data.get('app')} opens?"
        elif row["kind"] == "command_routine":
            ask = (f"Want me to ask “{truncate(data.get('command', ''), 60)}” for you at "
                   f"{int(data.get('peak_hour', 0)):02d}:00{_days_words(data.get('days', ''))} "
                   f"and send you the answer?")
        else:
            wants = data.get("wants")
            if personality.get("response_length", "concise") == wants:
                return None                    # already how JARVIS answers
            ask = ("Want me to keep my answers short from now on?" if wants == "concise"
                   else "Want me to give fuller, more detailed answers from now on?")
        return {"id": row["id"], "kind": row["kind"], "noticed": row["text"], "ask": ask,
                "why": row["evidence"], "source": SOURCES[row["source"]]["label"]}

    async def answer_question(self, item_id: str, yes: bool) -> Dict[str, Any]:
        item = await self._item(item_id)
        if item["status"] != "active" or item["offer"] not in ("", "asked") or item["kind"] not in ASKABLE:
            raise ValueError("That question has already been answered.")
        if not yes:
            await self.db.execute("UPDATE twin_items SET offer = 'no', updated_at = ? WHERE id = ?",
                                  (now_iso(), item_id))
            await self._record(f"You said no to: {truncate(item['text'], 80)}", "twin.declined",
                               {"kind": item["kind"]})
            return {"id": item_id, "offer": "no", "message": "Okay, I won't ask about that again."}
        rule = await self._make_rule(item)
        await self.db.execute("UPDATE twin_items SET offer = 'yes', rule = ?, updated_at = ? WHERE id = ?",
                              (dumps(rule), now_iso(), item_id))
        await self._record(f"Set up from the You page: {rule['says']}", "twin.rule_made",
                           {"kind": item["kind"], "rule": {k: v for k, v in rule.items() if k != "says"}})
        return {"id": item_id, "offer": "yes", "rule": rule,
                "message": f"Done: {rule['done']} You can undo it on the You page."}

    async def _make_rule(self, item: Dict[str, Any]) -> Dict[str, Any]:
        data, kind = item["data"], item["kind"]
        made = {"made_at": now_iso(), "kind": kind}
        why = f"Set up from the You page, because you said yes to: “{truncate(item['text'], 120)}”"
        if kind == "answer_style":
            personality = await self.settings_store.get("personality", {}) or {}
            previous = personality.get("response_length", "concise")
            await self.settings_store.patch("personality", {"response_length": data["wants"]})
            says = ("Answers are kept short." if data["wants"] == "concise"
                    else "Answers go into more detail.")
            return {**made, "setting": "personality.response_length", "previous": previous,
                    "now": data["wants"], "says": says,
                    "done": "my answers are short from now on." if data["wants"] == "concise"
                    else "my answers go into more detail from now on."}

        automations = self.services.get("automations")
        if automations is None:
            raise RuntimeError("Automations aren't running, so I can't set that up.")
        if kind == "app_routine":
            minute, days = int(data["minute"]), data.get("days", "every day")
            name = f"Open {data['app']} at {_clock(minute)}{_days_words(days)}"
            record = await automations.create(
                name=name, description=why,
                trigger={"kind": "schedule", "cron": f"{minute % 60} {minute // 60} * * {_CRON_DAYS.get(days, '*')}"},
                actions=[{"kind": "launch_app", "name": data["app"]}])
        elif kind == "app_pair":
            stems = sorted(re.sub(r"\.exe$", "", e, flags=re.I).lower() for e in data.get("app_exes") or [])
            stem = min(stems, key=len) if stems else data["app"].lower().replace(" ", "")
            name = f"Open {data['then']} when {data['app']} opens"
            record = await automations.create(
                name=name, description=why, cooldown=1800,
                trigger={"kind": "event", "event": "app.launched"},
                conditions=[{"kind": "field", "field": "app", "op": "contains", "value": stem}],
                actions=[{"kind": "launch_app", "name": data["then"]}])
        else:                                   # command_routine
            hour, days = int(data["peak_hour"]), data.get("days", "every day")
            name = f"Ask “{truncate(data['command'], 50)}” at {hour:02d}:00{_days_words(days)}"
            record = await automations.create(
                name=name, description=why,
                trigger={"kind": "schedule", "cron": f"0 {hour} * * {_CRON_DAYS.get(days, '*')}"},
                actions=[{"kind": "command", "text": data["command"]}])
        return {**made, "automation_id": record["id"], "says": f"Automation: “{name}”",
                "done": f"I set up an automation, “{name}”."}

    async def undo(self, item_id: str) -> Dict[str, Any]:
        item = await self._item(item_id)
        rule = item["rule"]
        if item["offer"] != "yes" or not rule:
            raise ValueError("There's no rule from that to undo.")
        if rule.get("setting") == "personality.response_length":
            personality = await self.settings_store.get("personality", {}) or {}
            if personality.get("response_length", "concise") == rule.get("now"):
                await self.settings_store.patch("personality", {"response_length": rule.get("previous", "concise")})
                message = f"Undone: answers are back to how they were ({rule.get('previous', 'concise')})."
            else:
                message = "You've changed the answer length yourself since, so I left it as it is."
        else:
            automations = self.services.get("automations")
            automation_id = rule.get("automation_id", "")
            gone = False
            if automations is not None and automation_id:
                try:
                    automations.stop_automation(automation_id)
                except Exception:
                    pass
                gone = await automations.delete(automation_id)
            message = ("Undone: that automation is deleted." if gone
                       else "That automation was already gone, so there was nothing left to remove.")
        await self.db.execute("UPDATE twin_items SET offer = 'undone', updated_at = ? WHERE id = ?",
                              (now_iso(), item_id))
        await self._record(f"Undid a rule from the You page: {rule.get('says', '')}", "twin.rule_undone",
                           {"kind": item["kind"]})
        return {"id": item_id, "offer": "undone", "message": message}

    # ==================================================================
    # for the brain (a local model only -- see ai/orchestrator.py)
    # ==================================================================
    async def context_block(self, limit: int = 8) -> str:
        config = await self.settings()
        rows = await self.db.fetch_all(
            "SELECT source, kind, text, owner_text, status FROM twin_items WHERE status IN ('active', 'corrected')"
            " ORDER BY CASE status WHEN 'corrected' THEN 0 ELSE 1 END, confidence DESC LIMIT 60")
        lines = []
        for row in rows:
            if not config["learning"].get(row["source"]) or row["kind"] == "answer_style":
                continue
            lines.append("- " + (row["owner_text"] or row["text"]))
            if len(lines) >= limit:
                break
        if not lines:
            return ""
        return ("What you've learned about the owner's habits (their You page; their own corrections come "
                "first). Use it to fit answers and suggestions to them; don't recite it unprompted:\n"
                + "\n".join(lines))

    # ------------------------------------------------------------------
    async def _record(self, what: str, event: str, detail: Dict[str, Any]) -> None:
        if self.activity is not None:
            try:
                await self.activity.record(what, source="twin")
            except Exception:
                logger.debug("activity record failed", exc_info=True)
        audit = self.services.get("audit")
        if audit is not None:
            try:
                await audit.record(event, subject="you page", detail=detail)
            except Exception:
                logger.debug("audit record failed", exc_info=True)


def _muted(feedback: Dict[str, Any]) -> bool:
    waved = int(feedback.get("ignored", 0)) + int(feedback.get("dismissed", 0))
    return waved - 2 * int(feedback.get("used", 0)) >= MUTE_AFTER


def _project_from_title(title: str, app: str) -> str:
    """'twin.py - project-jarvis - Visual Studio Code' -> 'project-jarvis'."""
    text = re.sub(r"^[●•*]\s*", "", title or "").strip()
    text = re.sub(r"\s*\[(?:administrator|unsupported|wsl[^\]]*|ssh[^\]]*)\]\s*", " ", text, flags=re.I).strip()
    parts = [p.strip() for p in re.split(r"\s+[-—–]\s+", text) if p.strip()]
    lowered = (app or "").lower()
    if lowered in {"pycharm64.exe", "idea64.exe", "webstorm64.exe", "rider64.exe"}:
        candidate = parts[0] if parts else ""
    else:
        if parts and re.search(r"visual studio|cursor|windsurf|sublime|zed", parts[-1], re.I):
            parts = parts[:-1]
        if not parts:
            return ""
        candidate = parts[-1]
        if len(parts) == 1 and re.search(r"\.\w{1,5}$", candidate):
            return ""                             # just a file open on its own, no project
    if not candidate or candidate.lower() in _NOT_PROJECTS or candidate.lower().startswith(("extension:", "settings")):
        return ""
    return candidate[:80]
