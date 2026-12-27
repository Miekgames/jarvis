"""
Reliability (2.0 stage 11): daily backups kept on another drive, a daily check
that the database is sound, and telling the owner -- by Discord DM and on
screen -- about problems ORION can't fix by restarting the part that broke.

The owner's answers (2026-12-05):

  * Backups: every day, the last 14 kept, on ANOTHER drive (C:, since ORION's
    data lives on M:), each copy checked after it's written.
  * Problems restarting can't fix -- ORION crashing again and again, a part of
    it that stays down, a drive nearly full, a damaged database: a Discord DM
    and a notification on screen. Each is said once (and again every 12 hours
    while it lasts), and when it clears, that's said too.

The health monitor (systemmon/health.py) already restarts ORION's own stopped
parts; this is what comes after it gives up. The autostart supervisor
(scripts/autostart.py) restarts a crashed backend; this notices when that keeps
happening. Backups contain the encrypted parts as they are, so they can only be
read by the owner's Windows account on this PC.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso, parse_iso

logger = logging.getLogger("orion.reliability")

SETTING = "reliability"
CHECK_SECONDS = 600                  # how often it looks
FIRST_CHECK_SECONDS = 90
BACKUP_EVERY_HOURS = 24
RETRY_BACKUP_SECONDS = 3600          # after a failed backup, try again in an hour
KEEP = 14
INTEGRITY_EVERY_HOURS = 24
DOWN_FOR_SECONDS = 600               # a part down this long, after the restarts: tell the owner
REMIND_SECONDS = 12 * 3600
LOW_DISK_GB = 5.0
LOW_DISK_SHARE = 0.05
LOW_DISK_CAP_GB = 20.0               # under 5% only counts while it's also under 20 GB (big drives)
CRASH_WINDOW_MINUTES = 15
CRASHES_FOR_A_LOOP = 2               # quick deaths in a row (the supervisor's own "crash n/6" count)

# The parts worth a message when they stay down. ("No dashboard connected" and
# a wake word that's off are not faults.)
WATCHED = {
    "database": "ORION's database",
    "tasks": "the task engine",
    "scheduler": "the scheduler",
    "automations": "automations",
    "ai": "the AI model (Ollama)",
}
# Only the supervisor's quick deaths count: a backend that stops after running a
# while is how the owner (or an update) restarts it, and its exit code is the same.
_CRASHED = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s+backend exited with code -?\d+ after \d+s \(crash (\d+)/")
_GAVE_UP = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s+! the backend has died (\d+) times in a row")


class BackupError(Exception):
    pass


def default_folder() -> Path:
    return Path.home() / "ORION Backups"


def _drive(path: Path) -> str:
    anchor = Path(path).resolve().anchor or str(path)
    return anchor.rstrip("\\/") or anchor


def _gb(value: float) -> float:
    return round(value / (1024 ** 3), 1)


def _size(value: float) -> str:
    return f"{_gb(value)} GB" if value >= 1024 ** 3 else f"{max(0.1, round(value / 1024 ** 2, 1))} MB"


def verify(path: Path) -> Tuple[bool, str]:
    """Open the copy on its own and make sure it's a whole, readable ORION database."""
    try:
        connection = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
        try:
            result = connection.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                return False, f"the copy failed its integrity check ({result[0] if result else 'no answer'})"
            version = connection.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
            settings = connection.execute("SELECT COUNT(*) FROM settings").fetchone()[0]
            return True, f"checked: sound, schema v{version}, {settings} settings"
        finally:
            connection.close()
    except Exception as exc:
        return False, f"the copy couldn't be opened ({exc})"


def _standalone(path: Path) -> None:
    """Make the copy one self-contained file. A copy of a WAL database is WAL
    too, and opening it leaves -wal and -shm files beside it."""
    connection = sqlite3.connect(str(path))
    try:
        connection.execute("PRAGMA journal_mode=DELETE").fetchone()
    finally:
        connection.close()
    for extra in _sidecars(path):
        extra.unlink(missing_ok=True)


def _sidecars(path: Path) -> List[Path]:
    return [Path(f"{path}{suffix}") for suffix in ("-wal", "-shm", "-journal")]


class Reliability:
    def __init__(self, db, settings, settings_store, activity=None, notifications=None,
                 services: Optional[Dict[str, Any]] = None):
        self.db = db
        self.settings = settings
        self.settings_store = settings_store
        self.activity = activity
        self.notifications = notifications
        self.services = services if services is not None else {}
        self.problems: Dict[str, Dict[str, Any]] = {}
        self.integrity: Dict[str, Any] = {}
        self._down_since: Dict[str, float] = {}
        self._backup_failed_at = 0.0
        self._offline_checks = 0
        self._lock = asyncio.Lock()
        self._task: Optional[asyncio.Task] = None

    # ==================================================================
    async def start(self) -> None:
        try:
            await self._after_restore()
        except Exception:
            logger.exception("couldn't report how the restore went")
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="reliability")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_CHECK_SECONDS)
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("reliability check failed")
            await asyncio.sleep(CHECK_SECONDS)

    async def check(self, now: Optional[datetime] = None) -> Dict[str, Any]:
        """One pass: backup if due, the integrity check if due, drives, parts that
        stay down, and ORION crashing repeatedly."""
        now = now or datetime.now().astimezone()
        done: Dict[str, Any] = {}
        done["backup"] = await self._backup_if_due(now)
        done["integrity"] = await self._integrity_if_due(now)
        done["disks"] = await self._disks()
        done["down"] = await self._parts_down()
        done["crashes"] = await self._crash_loop(now)
        done["tidy"] = await self._tidy_if_due(now, done["backup"])
        done["checkup"] = await self._checkup_if_due(now)
        return done

    async def _tidy_if_due(self, now: datetime, backup: str) -> str:
        """Old records go only once today's checked backup exists, so they stay in the backups."""
        retention = self.services.get("retention")
        if retention is None:
            return "off"
        if backup not in ("done", "not due"):
            return "waiting for a backup"
        try:
            return await retention.run_if_due(now)
        except Exception:
            logger.exception("tidying old records failed")
            return "failed"

    async def _checkup_if_due(self, now: datetime) -> str:
        checkup = self.services.get("checkup")
        if checkup is None:
            return "off"
        try:
            return await checkup.run_if_due(now)
        except Exception:
            logger.exception("the weekly security check-up failed")
            return "failed"

    # ==================================================================
    # backups
    # ==================================================================
    async def folder(self) -> Path:
        stored = (await self.settings_store.get(SETTING, {}) or {}).get("folder")
        return Path(stored) if stored else default_folder()

    async def backup_now(self, note: str = "", spare: str = "") -> Dict[str, Any]:
        """`spare`: a copy that mustn't be pruned by this backup (the one about to be restored)."""
        async with self._lock:
            folder = await self.folder()
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise BackupError(f"I couldn't make the backup folder {folder}: {exc}")
            size_now = Path(self.settings.DB_PATH).stat().st_size if Path(self.settings.DB_PATH).exists() else 0
            free = shutil.disk_usage(folder).free
            if free < size_now * 2 + 256 * 1024 ** 2:
                raise BackupError(f"There isn't room on {_drive(folder)} for a backup: {_gb(free)} GB free.")

            stamp = f"{datetime.now():%Y-%m-%d_%H%M%S}"
            destination = folder / f"orion_{stamp}.db"
            extra = 2
            while destination.exists():           # two in one second never share a file
                destination = folder / f"orion_{stamp}_{extra}.db"
                extra += 1
            await self.db.backup_to(destination)
            loop = asyncio.get_event_loop()
            try:
                await loop.run_in_executor(None, _standalone, destination)
            except Exception:
                logger.warning("couldn't make the backup a single file", exc_info=True)
            size = destination.stat().st_size
            ok, detail = await loop.run_in_executor(None, verify, destination)
            settings_kept, settings_error = [], ""
            if ok:                               # the settings files outside the database, sealed
                from . import config_backup

                try:
                    settings_kept = await loop.run_in_executor(
                        None, config_backup.write, config_backup.beside(destination), self._root(),
                        Path(self.settings.DATA_DIR))
                except Exception as exc:
                    settings_error = str(exc) or type(exc).__name__
                    logger.warning("couldn't keep a copy of the settings files: %s", settings_error)
            backup_id = new_id("bkp")
            await self.db.execute(
                "INSERT INTO backups (id, ts, path, size, verified, note) VALUES (?,?,?,?,?,?)",
                (backup_id, now_iso(), str(destination), size, 1 if ok else 0, note or detail))
            pruned = await self._prune(spare) if ok else 0
            if not ok:
                raise BackupError(f"The backup in {destination} was written but {detail}.")
            kept_too = " and the settings files (sealed)" if settings_kept else ""
            await self._record(f"Backed up ORION's database{kept_too} to {folder} ({_size(size)}, checked)",
                               "reliability.backup",
                               {"path": str(destination), "size": size, "pruned": pruned, "settings": settings_kept,
                                "settings_error": settings_error})
            return {"id": backup_id, "path": str(destination), "size": size, "verified": ok,
                    "detail": detail, "pruned": pruned, "settings": settings_kept, "settings_error": settings_error}

    def _root(self) -> Path:
        root = getattr(self.settings, "ROOT", None)
        return Path(root) if root else Path(self.settings.DATA_DIR).parent

    async def _prune(self, spare: str = "") -> int:
        """Keep the newest KEEP checked copies; copies that failed their check go
        too. Only ORION's own backup files (orion*.db) are ever removed, and
        never `spare` or the copy a waiting restore will use."""
        from .restore import pending

        waiting = (pending(Path(self.settings.DATA_DIR)) or {}).get("path", "")
        keep_anyway = {str(Path(p).resolve()).lower() for p in (spare, waiting) if p}
        rows = await self.db.fetch_all("SELECT id, path, verified FROM backups ORDER BY ts DESC")
        kept, removed = 0, 0
        for row in rows:
            path = Path(row["path"] or "")
            if row["path"] and str(path.resolve()).lower() in keep_anyway:
                continue
            if row["verified"] and kept < KEEP and path.exists():
                kept += 1
                continue
            if path.suffix.lower() == ".db" and path.name.lower().startswith("orion"):
                try:
                    path.unlink(missing_ok=True)
                    for extra in _sidecars(path) + [path.with_suffix(".config")]:
                        extra.unlink(missing_ok=True)
                except OSError:
                    continue
            await self.db.execute("DELETE FROM backups WHERE id = ?", (row["id"],))
            removed += 1
        return removed

    # ==================================================================
    # restoring (see restore.py)
    # ==================================================================
    async def restore(self, backup_id: str, said: str = "") -> Dict[str, Any]:
        """Ask for this backup to replace ORION's data. The caller has the owner's yes."""
        from . import restore as restoring

        row = await self.db.fetch_one("SELECT * FROM backups WHERE id = ?", (backup_id,))
        if row is None:
            raise BackupError("There's no backup by that name.")
        folder = (await self.folder()).resolve()
        copy = Path(row["path"] or "")
        if (copy.suffix.lower() != ".db" or not copy.name.lower().startswith("orion")
                or copy.resolve().parent != folder):
            raise BackupError(f"Only ORION's own backups in {folder} can be restored.")
        if not copy.exists():
            raise BackupError(f"That backup isn't there any more ({copy.name}).")
        loop = asyncio.get_event_loop()
        sound, detail = await loop.run_in_executor(None, verify, copy)
        if not sound:
            raise BackupError(f"That backup can't be used: {detail}.")
        if await loop.run_in_executor(None, restoring.schema_version, copy) > restoring.newest_schema():
            raise BackupError("That backup was made by a newer ORION than this one.")
        said = said or f"the backup from {_local(row['ts'])}"
        before = await self.backup_now(note=f"before the restore of {said}", spare=str(copy))
        await loop.run_in_executor(None, restoring.write_pending, Path(self.settings.DATA_DIR), copy,
                                   before["path"], said)
        await self._record(f"Restoring {said}: a checked copy of how things were first is {before['path']}",
                           "reliability.restore_asked", {"backup": str(copy), "before": before["path"]})
        restarting = restoring.supervised()
        if restarting:
            restoring.shut_down_soon()
        return {"restoring": str(copy), "said": said, "before": before["path"], "restarting": restarting}

    async def restore_settings(self, backup_id: str = "", undo: bool = False, said: str = "") -> Dict[str, Any]:
        """Put the settings files (.env, sealed keys, mail accounts) back as a backup kept them.
        The caller has the owner's yes, at the PC. The files as they are now are sealed first."""
        from . import config_backup

        folder = (await self.folder()).resolve()
        if undo:
            befores = sorted(folder.glob(f"{config_backup.BEFORE_PREFIX}*{config_backup.SUFFIX}"),
                             key=lambda p: p.name, reverse=True) if folder.exists() else []
            if not befores:
                raise BackupError("There's no settings restore to undo.")
            copy, said = befores[0], said or "how they were before the last settings restore"
        else:
            row = await self.db.fetch_one("SELECT * FROM backups WHERE id = ?", (backup_id,))
            if row is None:
                raise BackupError("There's no backup by that name.")
            database = Path(row["path"] or "")
            if database.suffix.lower() != ".db" or database.resolve().parent != folder:
                raise BackupError(f"Only ORION's own backups in {folder} can be used.")
            copy = config_backup.beside(database)
            if not copy.exists():
                raise BackupError("That backup has no copy of the settings files (backups made before ORION "
                                  "2.0.1, or on a PC that couldn't seal them, don't).")
            said = said or f"the backup from {_local(row['ts'])}"
        loop = asyncio.get_event_loop()
        try:
            result = await loop.run_in_executor(None, config_backup.put_back, copy, self._root(),
                                                Path(self.settings.DATA_DIR), folder)
        except config_backup.ConfigBackupError as exc:
            raise BackupError(str(exc))
        await self._record(f"Put back the settings files ({config_backup.said(result['restored'])}) from {said}",
                           "reliability.settings_restored",
                           {"from": str(copy), "restored": result["restored"], "before": result["before"]})
        return {**result, "said": said}

    async def cancel_restore(self) -> bool:
        from .restore import cancel

        done = cancel(Path(self.settings.DATA_DIR))
        if done:
            await self._record("The restore that was waiting for a restart was called off",
                               "reliability.restore_cancelled", {})
        return done

    async def _after_restore(self) -> None:
        """Once up again: say how the restore went, and list every copy in the folder again
        (the restored database only knew the copies made before it)."""
        from .restore import take_result

        result = take_result(Path(self.settings.DATA_DIR))
        if result is None:
            return
        said = result.get("said") or "the backup"
        before = Path(result.get("before") or "")
        if result.get("ok"):
            found = await self._index_folder(before if result.get("before") else None, said)
            title = f"Restored {said}"
            body = (f"ORION's data is back as it was then. How things were just before is kept as {before.name}: "
                    "restore that one to undo this.")
            await self._record(f"{title}. {body}", "reliability.restored",
                               {"backup": result.get("path"), "before": str(before), "listed_again": found})
        else:
            title = "The restore didn't happen"
            body = f"{str(result.get('why') or 'unknown reason').rstrip('.')}. Your data is exactly as it was."
            await self._record(f"{title}: {body}", "reliability.restore_failed",
                               {"backup": result.get("path"), "why": result.get("why")}, level="warn")
        if self.notifications is not None:
            try:
                await self.notifications.create(title=title, body=body,
                                                priority="normal" if result.get("ok") else "high",
                                                source="reliability")
            except Exception:
                logger.warning("couldn't put up a notification about the restore", exc_info=True)

    async def _index_folder(self, before: Optional[Path] = None, said: str = "") -> int:
        """Copies in the backup folder this database has no record of, checked and listed. Their
        times and labels come from the copy made just before the restore, which knew them all."""
        folder = await self.folder()
        known = {_key(r["path"]) for r in await self.db.fetch_all("SELECT path FROM backups")}
        loop = asyncio.get_event_loop()
        labels: Dict[str, Tuple[str, str]] = {}
        if before is not None and before.exists():
            labels = await loop.run_in_executor(None, _labels_in, before)
        added = 0
        # Copies made while it was JARVIS (before 3.0) are named jarvis-...: still ORION's backups.
        for copy in sorted([*folder.glob("orion*.db"), *folder.glob("jarvis*.db")]) if folder.exists() else []:
            key = _key(copy)
            if key in known:
                continue
            sound, detail = await loop.run_in_executor(None, verify, copy)
            stamp, note = labels.get(key) or (datetime.fromtimestamp(copy.stat().st_mtime).astimezone().isoformat(), "")
            if before is not None and key == _key(before):
                note = f"before the restore of {said}"
            await self.db.execute(
                "INSERT INTO backups (id, ts, path, size, verified, note) VALUES (?,?,?,?,?,?)",
                (new_id("bkp"), stamp, str(copy), copy.stat().st_size, 1 if sound else 0,
                 (note or "listed again after a restore") if sound else detail))
            added += 1
        return added

    async def last_backup(self) -> Optional[Dict[str, Any]]:
        row = await self.db.fetch_one("SELECT * FROM backups WHERE verified = 1 ORDER BY ts DESC LIMIT 1")
        return dict(row) if row else None

    async def _backup_if_due(self, now: datetime) -> str:
        last = await self.last_backup()
        when = parse_iso(last["ts"]) if last else None
        if when is not None and now - when.astimezone(now.tzinfo) < timedelta(hours=BACKUP_EVERY_HOURS):
            return "not due"
        if self._backup_failed_at and time.time() - self._backup_failed_at < RETRY_BACKUP_SECONDS:
            return "waiting to retry"
        try:
            await self.backup_now(note="daily")
        except Exception as exc:
            self._backup_failed_at = time.time()
            folder = await self.folder()
            await self.alert("backup", "ORION's daily backup failed",
                             f"{exc} It'll try again in an hour. The backups are kept in {folder}.")
            return "failed"
        self._backup_failed_at = 0.0
        await self.resolved("backup", "ORION's backups are working again.")
        return "done"

    # ==================================================================
    # integrity
    # ==================================================================
    async def _integrity_if_due(self, now: datetime) -> str:
        checked = parse_iso(self.integrity.get("checked_at"))
        if checked is not None and now - checked.astimezone(now.tzinfo) < timedelta(hours=INTEGRITY_EVERY_HOURS):
            return "not due"
        try:
            result = await self.db.integrity_check()
        except Exception as exc:
            result = f"the check couldn't run ({exc})"
        self.integrity = {"checked_at": now_iso(), "result": result}
        if result == "ok":
            await self.resolved("database", "ORION's database checks out as sound again.")
            return "ok"
        last = await self.last_backup()
        backup = (f" The last good backup is from {_local(last['ts'])}, in {Path(last['path']).parent}."
                  if last else " There's no good backup to go back to yet.")
        await self.alert("database", "ORION's database is damaged",
                         f"The daily check found: {str(result)[:300]}.{backup}")
        return "damaged"

    # ==================================================================
    # drives
    # ==================================================================
    async def _disks(self) -> List[Dict[str, Any]]:
        drives: Dict[str, Path] = {}
        drives.setdefault(_drive(Path(self.settings.DATA_DIR)), Path(self.settings.DATA_DIR))
        folder = await self.folder()
        drives.setdefault(_drive(folder), folder if folder.exists() else Path(folder.anchor or folder))
        out = []
        for drive, path in drives.items():
            try:
                usage = shutil.disk_usage(path)
            except OSError:
                continue
            free_gb = _gb(usage.free)
            low = usage.free < LOW_DISK_GB * 1024 ** 3 or (usage.free / max(1, usage.total) < LOW_DISK_SHARE
                                                           and usage.free < LOW_DISK_CAP_GB * 1024 ** 3)
            out.append({"drive": drive, "free_gb": free_gb, "total_gb": _gb(usage.total), "low": low})
            key = f"disk:{drive}"
            if low:
                what = ("ORION's data" if path == Path(self.settings.DATA_DIR) else "the backups")
                await self.alert(key, f"Drive {drive} is nearly full",
                                 f"Only {free_gb} GB free of {_gb(usage.total)} GB. It holds {what}; "
                                 f"when it fills up, ORION can't save anything.")
            else:
                await self.resolved(key, f"Drive {drive} has room again ({free_gb} GB free).")
        return out

    # ==================================================================
    # parts that stay down, after the health monitor's restarts
    # ==================================================================
    async def _parts_down(self) -> List[str]:
        health = self.services.get("health")
        if health is None:
            return []
        checks = (health.last() or {}).get("checks") or {}
        down = []
        for key, label in WATCHED.items():
            check = checks.get(key)
            if not check:
                continue
            if check.get("status") in ("offline", "error"):
                since = self._down_since.setdefault(key, time.time())
                if time.time() - since >= DOWN_FOR_SECONDS:
                    down.append(key)
                    detail = (check.get("detail") or "It stopped responding").strip()
                    detail = detail[:1].upper() + detail[1:]
                    if detail[-1:] not in (".", "?", "!"):
                        detail += "."
                    extra = (" ORION can't answer until it's running again." if key == "ai"
                             else " Restarting it didn't help.")
                    await self.alert(f"down:{key}", f"{label[0].upper()}{label[1:]} has stopped working",
                                     f"{detail}{extra}")
            else:
                self._down_since.pop(key, None)
                await self.resolved(f"down:{key}", f"{label[0].upper()}{label[1:]} is working again.")
        return down

    # ==================================================================
    # crashing again and again
    # ==================================================================
    async def _crash_loop(self, now: datetime) -> int:
        """ORION dying again and again right after starting. While that's happening
        nothing can be sent, so it's said once ORION is running again: a run of
        quick crashes in the last few minutes, or the supervisor having given up
        (it stops after 6) since the last time this was said."""
        log = Path(self.settings.DATA_DIR) / "logs" / "autostart.log"
        crashes, gave_up = await asyncio.get_event_loop().run_in_executor(None, _crash_lines, log, now)
        said = (await self.settings_store.get(SETTING, {}) or {}).get("crash_said", "")
        recent = f"{now.astimezone().replace(tzinfo=None) - timedelta(days=3):%Y-%m-%d %H:%M:%S}"
        if gave_up and gave_up[0] > said and gave_up[0] >= recent:
            at, times = gave_up
            await self._remember_crash(at)
            self.problems.pop("crashes", None)
            await self.alert("crashes", "ORION kept crashing and stopped",
                             f"On {_when(at)} it died {times} times in a row right after starting, so it "
                             f"stopped trying until it was started again. It's running now; the reason is "
                             f"at the end of data/logs/backend.log.")
            return times
        if len(crashes) < CRASHES_FOR_A_LOOP:
            self.problems.pop("crashes", None)          # quiet again: nothing more to say
            return len(crashes)
        latest = crashes[-1]
        if latest <= said:
            return len(crashes)
        await self._remember_crash(latest)
        self.problems.pop("crashes", None)              # each run of crashes is said once
        await self.alert("crashes", "ORION keeps crashing",
                         f"It died {len(crashes)} times right after starting in the last "
                         f"{CRASH_WINDOW_MINUTES} minutes (the last at {latest[11:16]}). It's running again "
                         f"now; the reason is at the end of data/logs/backend.log.")
        return len(crashes)

    async def _remember_crash(self, at: str) -> None:
        await self.settings_store.patch(SETTING, {"crash_said": at}, actor="orion")

    # ==================================================================
    # telling the owner
    # ==================================================================
    async def alert(self, key: str, title: str, body: str) -> bool:
        """Discord DM and on screen. Once, then again every 12 hours while it lasts."""
        known = self.problems.get(key)
        if known and time.time() - known["said_at"] < REMIND_SECONDS:
            known["body"] = body
            return False
        self.problems[key] = problem = {"key": key, "title": title, "body": body, "said_at": time.time(),
                                        "since": (known or {}).get("since") or now_iso(), "dm": False}
        if self.notifications is not None:
            try:
                await self.notifications.create(title=title, body=body, priority="high", source="reliability")
            except Exception:
                logger.warning("couldn't put up a notification about %s", key, exc_info=True)
        problem["dm"] = await self._dm(f"⚠️ **{title}**\n{body}") > 0 or bool((known or {}).get("dm"))
        await self._record(f"{title}: {body}", "reliability.problem", {"key": key}, level="warn")
        return True

    async def resolved(self, key: str, message: str) -> bool:
        if key not in self.problems:
            return False
        self.problems.pop(key)
        if self.notifications is not None:
            try:
                await self.notifications.create(title=message, body="", priority="normal", source="reliability")
            except Exception:
                logger.debug("couldn't note a fix", exc_info=True)
        await self._dm(f"✅ {message}")
        await self._record(message, "reliability.fixed", {"key": key})
        return True

    async def _dm(self, text: str) -> int:
        """How many paired owners it reached (0 when Discord isn't connected)."""
        discord = self.services.get("discord")
        if discord is None or not hasattr(discord, "dm_owners"):
            return 0
        try:
            return int(await discord.dm_owners(text) or 0)
        except Exception:
            logger.info("couldn't send a Discord DM about a problem", exc_info=True)
            return 0

    async def _record(self, what: str, event: str, detail: Dict[str, Any], level: str = "info") -> None:
        if self.activity is not None:
            try:
                await self.activity.record(what, level=level, source="reliability")
            except Exception:
                logger.debug("activity record failed", exc_info=True)
        audit = self.services.get("audit")
        if audit is not None:
            try:
                await audit.record(event, subject="reliability", detail=detail)
            except Exception:
                logger.debug("audit record failed", exc_info=True)

    # ==================================================================
    async def status(self) -> Dict[str, Any]:
        folder = await self.folder()
        rows = await self.db.fetch_all("SELECT * FROM backups ORDER BY ts DESC LIMIT ?", (KEEP + 5,))
        backups = [{"id": r["id"], "ts": r["ts"], "path": r["path"], "size": r["size"],
                    "verified": bool(r["verified"]), "note": r["note"], "exists": Path(r["path"]).exists(),
                    "settings": bool(r["path"]) and Path(r["path"]).with_suffix(".config").exists()}
                   for r in rows]
        last = next((b for b in backups if b["verified"] and b["exists"]), None)
        due = None
        if last and parse_iso(last["ts"]):
            due = (parse_iso(last["ts"]) + timedelta(hours=BACKUP_EVERY_HOURS)).isoformat()
        data_drive = _drive(Path(self.settings.DATA_DIR))
        return {
            "folder": str(folder), "drive": _drive(folder), "data_drive": data_drive,
            "other_drive": _drive(folder).lower() != data_drive.lower(),
            "keep": KEEP, "every_hours": BACKUP_EVERY_HOURS, "last": last, "next_due": due,
            "backups": backups, "integrity": self.integrity,
            "restore_waiting": _waiting(Path(self.settings.DATA_DIR)),
            "problems": [{k: v for k, v in p.items() if k != "said_at"} for p in self.problems.values()],
            "disks": await self._disks_quiet(),
        }

    async def _disks_quiet(self) -> List[Dict[str, Any]]:
        folder = await self.folder()
        drives: Dict[str, Path] = {}
        for path in (Path(self.settings.DATA_DIR), folder if folder.exists() else Path(folder.anchor or folder)):
            drives.setdefault(_drive(path).upper(), path)
        out = []
        for drive, path in drives.items():
            try:
                usage = shutil.disk_usage(path)
            except OSError:
                continue
            out.append({"drive": drive, "free_gb": _gb(usage.free), "total_gb": _gb(usage.total)})
        return sorted(out, key=lambda d: d["drive"])


def _key(path: Any) -> str:
    return str(Path(path).resolve()).lower()


def _labels_in(copy: Path) -> Dict[str, Tuple[str, str]]:
    """(time, label) of every backup a database copy has a record of, by file."""
    try:
        connection = sqlite3.connect(f"file:{Path(copy).as_posix()}?mode=ro", uri=True)
        try:
            rows = connection.execute("SELECT path, ts, note FROM backups").fetchall()
        finally:
            connection.close()
    except sqlite3.Error:
        return {}
    return {_key(path): (ts, note or "") for path, ts, note in rows if path}


def _waiting(data_dir: Path) -> Optional[Dict[str, Any]]:
    from .restore import pending

    note = pending(data_dir)
    return {"path": note.get("path", ""), "said": note.get("said", ""), "asked_at": note.get("asked_at", "")} \
        if note else None


def _local(iso_text: str) -> str:
    moment = parse_iso(iso_text)
    return f"{moment.astimezone():%A %d %B, %H:%M}" if moment else iso_text


def _when(stamp: str) -> str:
    try:
        return f"{datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S'):%A %d %B at %H:%M}"
    except ValueError:
        return stamp


def _crash_lines(log: Path, now: datetime) -> Tuple[List[str], Optional[Tuple[str, int]]]:
    """From the supervisor's log: when the backend died right after starting in
    the last few minutes, and the last time the supervisor gave up on it."""
    try:
        with open(log, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 40000))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return [], None
    cutoff = f"{now.astimezone().replace(tzinfo=None) - timedelta(minutes=CRASH_WINDOW_MINUTES):%Y-%m-%d %H:%M:%S}"
    crashes: List[str] = []
    gave_up: Optional[Tuple[str, int]] = None
    for line in lines:
        matched = _CRASHED.match(line)
        if matched and matched.group(1) >= cutoff:
            crashes.append(matched.group(1))
            continue
        matched = _GAVE_UP.match(line)
        if matched:
            gave_up = (matched.group(1), int(matched.group(2)))
    return crashes, gave_up
