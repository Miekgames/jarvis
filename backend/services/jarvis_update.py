"""Updating a downloaded JARVIS from inside the app (2.1).

For people who installed JARVIS from the release download: twice a day it looks at JARVIS's GitHub
releases (public data, no sign-in, nothing about the owner is sent) and, when a newer version is out,
says so once. "update JARVIS" -- asked first, every time -- downloads that release, checks it (its size,
GitHub's SHA-256 for it, that it really is JARVIS and the version it says), unpacks it next to JARVIS in
.update/, and restarts JARVIS. The files are put in place while JARVIS isn't running, by
scripts/apply_update.py, which never touches the owner's own things: data/ (conversations, memories,
notes, settings), .env and the sealed keys, backups/, the Python environment. Files it replaces are kept
first, so a copy that fails part-way is put back as it was.

Only a copy installed from the download offers this: the zip carries release.json, written by the
release workflow. A git checkout or a developer's own copy is updated the way it was set up, and this
says so instead.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

logger = logging.getLogger("jarvis.jarvis_update")

REPO = "Miekgames/jarvis"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
MARKER = "release.json"                       # in the download's folder: what it was installed from
UPDATE_DIR = ".update"
LAST_UPDATE = "last-update.json"                       # what the last update did (scripts/apply_update.py writes it)
SETTING = "jarvis_updates"                    # {"tell_me": bool, "told": "2.0.6"}
CHECK_EVERY_S = 12 * 3600
FIRST_CHECK_S = 120
ASKED_CACHE_S = 15 * 60
MAX_DOWNLOAD = 400 * 1024 * 1024
MAX_UNPACKED = 1500 * 1024 * 1024
NEEDED = ("backend/__init__.py", "start.bat", "start.py", "requirements.txt")


class UpdateError(Exception):
    """Something the owner should be told, in words."""


def version_tuple(text: str) -> Optional[Tuple[int, ...]]:
    """3.0: test builds too ("3.0.0-alpha1"), each before its release (core/versions.py)."""
    from ..core.versions import parse

    return parse(text)


def is_newer(candidate: str, current: str) -> bool:
    a, b = version_tuple(candidate), version_tuple(current)
    return bool(a and b and a > b)


def from_download(root: Path) -> Optional[Dict[str, Any]]:
    """What release.json says, when this copy came from the release download; None otherwise."""
    marker = Path(root) / MARKER
    if not marker.is_file():
        return None
    try:
        data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def summarise(release: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The parts of GitHub's release record that matter here; None when it has no Windows download."""
    tag = str(release.get("tag_name") or "")
    if version_tuple(tag) is None or release.get("draft") or release.get("prerelease"):
        return None
    wanted = f"JARVIS-{tag}-windows.zip"
    assets = [a for a in release.get("assets") or [] if isinstance(a, dict)]
    asset = next((a for a in assets if a.get("name") == wanted), None) or next(
        (a for a in assets if str(a.get("name", "")).endswith("-windows.zip")), None)
    if asset is None:
        return None
    url = str(asset.get("browser_download_url") or "")
    if not url.startswith(DOWNLOADS):
        return None
    digest = str(asset.get("digest") or "")
    notes = re.sub(r"\n{3,}", "\n\n", str(release.get("body") or "")).strip()
    return {"version": tag.lstrip("v"), "tag": tag, "zip_url": url, "zip_name": str(asset.get("name")),
            "size": int(asset.get("size") or 0),
            "sha256": digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else "",
            "notes": notes[:1200], "published": str(release.get("published_at") or ""),
            "page": str(release.get("html_url") or f"https://github.com/{REPO}/releases/tag/{tag}")}


def unchecked_why(release: Dict[str, Any]) -> str:
    """Why a release GitHub gave no checksum for isn't installed (2.1.1): without one there's no telling the download
    is the real one, so it's refused rather than installed unchecked."""
    return (f"GitHub gave no checksum for JARVIS {release.get('version') or 'this version'}, so there's no way to be "
            "sure the download is the real one -- it won't be installed from here, and nothing was changed. If you "
            f"want it, download it by hand from {release.get('page') or 'its GitHub release page'}.")


def megabytes(size: int) -> str:
    return f"{size / (1024 * 1024):.0f} MB" if size else "a few hundred MB at most"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def safe_unpack(zip_path: Path, dest: Path) -> Path:
    """Unpack the download into dest and return the JARVIS folder inside it. Refuses anything that would
    land outside dest, a download that's far too big unpacked, or one that isn't JARVIS."""
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as archive:
        names = archive.infolist()
        if sum(i.file_size for i in names) > MAX_UNPACKED:
            raise UpdateError("The download unpacks to far more than JARVIS should; it wasn't used.")
        tops = set()
        for info in names:
            name = info.filename.replace("\\", "/")
            rel = PurePosixPath(name)
            if (name.startswith("/") or re.match(r"^[A-Za-z]:", name) or ".." in rel.parts):
                raise UpdateError("The download has a file that would land outside JARVIS's folder; it wasn't used.")
            if rel.parts:
                tops.add(rel.parts[0])
        if len(tops) != 1:
            raise UpdateError("The download isn't laid out like a JARVIS release; it wasn't used.")
        archive.extractall(dest)
    folder = dest / tops.pop()
    missing = [n for n in NEEDED if not (folder / n).is_file()]
    if missing:
        raise UpdateError(f"The download is missing {', '.join(missing)}, so it isn't a whole JARVIS; it wasn't used.")
    return folder


def version_in(folder: Path) -> str:
    text = (folder / "backend" / "__init__.py").read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^__version__\s*=\s*[\"']([^\"']+)[\"']", text, re.M)
    return m.group(1) if m else ""


async def _github_json(url: str) -> Dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(timeout=20.0, headers={"Accept": "application/vnd.github+json",
                                                         "User-Agent": "JARVIS-updater"}) as client:
        response = await client.get(url)
    if response.status_code == 404:
        return {}
    if response.status_code in (403, 429):
        raise UpdateError("GitHub is limiting how often it can be asked right now; try again in an hour.")
    response.raise_for_status()
    return response.json()


async def _download(url: str, target: Path, limit: int) -> None:
    import httpx

    async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=20.0), follow_redirects=True,
                                 headers={"User-Agent": "JARVIS-updater"}) as client:
        async with client.stream("GET", url) as response:
            if response.url.scheme != "https":
                raise UpdateError("The download was sent somewhere that isn't secure; it wasn't used.")
            response.raise_for_status()
            got = 0
            with open(target, "wb") as handle:
                async for chunk in response.aiter_bytes(1024 * 1024):
                    got += len(chunk)
                    if got > limit:
                        raise UpdateError("The download is bigger than GitHub said it would be; it wasn't used.")
                    handle.write(chunk)


class JarvisUpdate:
    def __init__(self, root: Path, settings_store, notifications=None, audit=None, current: str = "",
                 fetch: Optional[Callable[[str], Awaitable[Dict[str, Any]]]] = None,
                 download: Optional[Callable[[str, Path, int], Awaitable[None]]] = None,
                 stop: Optional[Callable[[], None]] = None, supervised: Optional[Callable[[], bool]] = None,
                 launch: Optional[Callable[[list, str], Any]] = None):
        from .. import __version__

        self.root = Path(root)
        self.settings_store = settings_store
        self.notifications = notifications
        self.audit = audit
        self.current = current or __version__
        self._fetch = fetch or _github_json
        self._download = download or _download
        self._stop = stop
        self._supervised = supervised
        self._launch = launch
        self._last: Optional[Dict[str, Any]] = None
        self._last_at = 0.0
        self._task: Optional[asyncio.Task] = None
        self._busy = False

    # -- what's installed, what's out ------------------------------------------------------------------
    @property
    def downloaded(self) -> bool:
        return from_download(self.root) is not None

    async def settings(self) -> Dict[str, Any]:
        stored = await self.settings_store.get(SETTING, {}) or {}
        return {"tell_me": bool(stored.get("tell_me", True)), "told": str(stored.get("told") or "")}

    async def set_tell_me(self, on: bool) -> Dict[str, Any]:
        stored = dict(await self.settings_store.get(SETTING, {}) or {})
        stored["tell_me"] = bool(on)
        await self.settings_store.set(SETTING, stored)
        return await self.settings()

    async def check(self, fresh: bool = False) -> Dict[str, Any]:
        """{"current", "latest", "newer", "downloaded", "release"} -- GitHub's latest JARVIS release."""
        if not fresh and self._last is not None and time.monotonic() - self._last_at < ASKED_CACHE_S:
            return self._last
        release = summarise(await self._fetch(LATEST) or {})
        result = {"current": self.current, "latest": release["version"] if release else "",
                  "newer": bool(release and is_newer(release["version"], self.current)),
                  "downloaded": self.downloaded, "release": release}
        self._last, self._last_at = result, time.monotonic()
        return result

    async def tell_if_new(self) -> Optional[Dict[str, Any]]:
        """Say once that a newer version is out (downloaded copies, while the owner wants to be told)."""
        if not self.downloaded:
            return None
        settings = await self.settings()
        if not settings["tell_me"]:
            return None
        result = await self.check(fresh=True)
        release = result["release"]
        if not result["newer"] or release is None or settings["told"] == release["version"]:
            return None
        if self.notifications is not None:
            await self.notifications.create(
                f"JARVIS {release['version']} is out",
                f"You have {self.current}. Say “update JARVIS” to install it -- your conversations, memories, "
                "notes and settings stay as they are.",
                source="jarvis_update",
                say=f"There's a new version of me out, {release['version']}. Say update JARVIS when you'd like it.")
        stored = dict(await self.settings_store.get(SETTING, {}) or {})
        stored["told"] = release["version"]
        await self.settings_store.set(SETTING, stored)
        return release

    async def at_start(self) -> Dict[str, Any]:
        """For the card when JARVIS opens (3.0): whether this copy is older than the newest release, and whether it
        can update itself from here. Any copy is told it's older (a git copy too, with how it's updated instead of
        an Update button); nothing is shown while "tell me when a new version is out" is off."""
        out: Dict[str, Any] = {"show": False, "current": self.current, "latest": "", "can_install": self.can_install(),
                               "notes": "", "page": "", "published": ""}
        if not (await self.settings())["tell_me"]:
            return out
        result = await self.check()                    # at most once every 15 minutes, however often it opens
        release = result.get("release")
        if result.get("newer") and release:
            out.update(show=True, latest=release["version"], notes=(release.get("notes") or "")[:600],
                       page=release.get("page", ""), published=release.get("published", ""))
        return out

    def start(self) -> None:
        if self._task is None and self.downloaded:
            self._task = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(FIRST_CHECK_S)
        while True:
            try:
                await self.tell_if_new()
            except asyncio.CancelledError:
                raise
            except Exception as exc:                    # offline, GitHub busy: try again next time
                logger.info("couldn't look for a JARVIS update: %s", exc)
            await asyncio.sleep(CHECK_EVERY_S)

    # -- installing --------------------------------------------------------------------------------------
    def can_install(self) -> str:
        """Why this copy can't update itself from here, or "" when it can."""
        if not self.downloaded:
            return ("This copy of JARVIS wasn't installed from the download, so it isn't updated from here -- "
                    "a git copy updates with `git pull`.")
        if self._busy:
            return "An update is already being got ready."
        return ""

    async def prepare(self, release: Dict[str, Any]) -> Dict[str, Any]:
        """Download, check and unpack the release into .update/, and leave pending.json for the hand-over."""
        folder = self.root / UPDATE_DIR
        folder.mkdir(exist_ok=True)
        for old in folder.glob("stage-*"):
            shutil.rmtree(old, ignore_errors=True)
        if not release.get("sha256"):
            raise UpdateError(unchecked_why(release))
        version = release["version"]
        zip_path = folder / f"JARVIS-v{version}.zip"
        limit = min(MAX_DOWNLOAD, release["size"] + 1024 * 1024) if release.get("size") else MAX_DOWNLOAD
        await self._download(release["zip_url"], zip_path, limit)
        loop = asyncio.get_event_loop()
        if release.get("size") and zip_path.stat().st_size != release["size"]:
            raise UpdateError("The download didn't arrive whole; nothing was changed. Try again later.")
        got = await loop.run_in_executor(None, sha256_file, zip_path)
        if got != release["sha256"]:
            zip_path.unlink(missing_ok=True)
            raise UpdateError("The download doesn't match GitHub's checksum for it, so it wasn't used. "
                              "Nothing was changed.")
        stage = folder / f"stage-{version}"
        unpacked = await loop.run_in_executor(None, safe_unpack, zip_path, stage)
        found = version_in(unpacked)
        if found != version:
            shutil.rmtree(stage, ignore_errors=True)
            raise UpdateError(f"The download says it's JARVIS {found or 'of no version'}, not {version}; it wasn't used.")
        pending = {"version": version, "from": self.current,
                   "stage": unpacked.relative_to(folder).as_posix(), "checked": True}
        (folder / "pending.json").write_text(json.dumps(pending, indent=2), encoding="utf-8")
        return pending

    def last_update(self) -> Optional[Dict[str, Any]]:
        """The update that can be undone (2.1.1): the last one put in, while this is still the version it put in
        and the files it replaced are still kept. None otherwise."""
        folder = self.root / UPDATE_DIR
        try:
            record = json.loads((folder / LAST_UPDATE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(record, dict):
            return None
        kept = folder / str(record.get("previous") or "")
        if (not record.get("previous") or not kept.is_dir()
                or folder.resolve() not in kept.resolve().parents or str(record.get("version")) != self.current
                or not (kept / "backend" / "__init__.py").exists()):
            return None
        return {"version": str(record["version"]), "from": str(record.get("from") or ""),
                "previous": kept.name, "at": record.get("at", ""),
                "files": sum(1 for path in kept.rglob("*") if path.is_file())}

    def can_undo(self) -> str:
        """Why the last update can't be undone from here, or "" when it can."""
        if not self.downloaded:
            return ("This copy of JARVIS wasn't installed from the download, so there's no update of mine to undo -- "
                    "a git copy goes back with git.")
        if self._busy:
            return "An update is already being got ready."
        if self.last_update() is None:
            return ("There's no update to undo: the files the last update replaced aren't kept any more, or this "
                    "version wasn't put in by an update.")
        return ""

    async def undo(self) -> Dict[str, Any]:
        """Put the version before the last update back: the kept files go back in while JARVIS is stopped, and it
        restarts. The caller has the owner's yes."""
        why = self.can_undo()
        if why:
            raise UpdateError(why)
        last = self.last_update()
        folder = self.root / UPDATE_DIR
        pending = {"version": last["from"], "from": self.current, "stage": last["previous"], "checked": True,
                   "undo": True}
        (folder / "pending.json").write_text(json.dumps(pending, indent=2), encoding="utf-8")
        if self.audit is not None:
            try:
                await self.audit.record("jarvis.update.undo", f"JARVIS {self.current} -> {last['from']} (undo)",
                                        {"from": self.current, "to": last["from"]}, result="ok")
            except Exception:
                logger.debug("couldn't write the undo to the audit log", exc_info=True)
        supervised = self._restart()
        return {"version": last["from"], "from": self.current, "files": last["files"], "supervised": supervised}

    def _restart(self) -> bool:
        """Stop JARVIS so what's waiting in .update/ goes in, and start it again. Whether a supervisor does that."""
        supervised = self._supervised() if self._supervised is not None else _supervised()
        if not supervised:                              # no supervisor: a helper puts it in place and restarts
            helper = self.root / "scripts" / "apply_update.py"
            waits = [str(os.getpid())]
            try:
                import psutil

                parent = psutil.Process(os.getpid()).parent()
                if parent is not None and "start.py" in " ".join(parent.cmdline()):
                    waits.append(str(parent.pid))
            except Exception:
                pass
            command = [sys.executable, str(helper), "--root", str(self.root), "--relaunch"]
            for pid in waits:
                command += ["--wait", pid]
            (self._launch or _launch_detached)(command, str(self.root))
        if self._stop is not None:
            self._stop()
        else:
            from ..systemmon.restore import shut_down_soon

            shut_down_soon(3.0)
        return supervised

    async def install(self) -> Dict[str, Any]:
        """Get the newest release ready and restart JARVIS to put it in place. The caller has the owner's yes."""
        why = self.can_install()
        if why:
            raise UpdateError(why)
        result = await self.check(fresh=True)
        release = result["release"]
        if not result["newer"] or release is None:
            raise UpdateError(f"You already have the newest JARVIS ({self.current}).")
        self._busy = True
        try:
            pending = await self.prepare(release)
        finally:
            self._busy = False
        if self.audit is not None:
            try:
                await self.audit.record("jarvis.update", f"JARVIS {self.current} -> {release['version']}",
                                        {"from": self.current, "to": release["version"],
                                         "checksum_checked": pending["checked"]}, result="ok")
            except Exception:
                logger.debug("couldn't write the update to the audit log", exc_info=True)
        supervised = self._restart()
        return {"version": release["version"], "from": self.current, "checked": pending["checked"],
                "size": release.get("size", 0), "supervised": supervised}

    async def after_start(self) -> Optional[Dict[str, Any]]:
        """What the last update did, said once at the next start (from .update/result.json)."""
        result_file = self.root / UPDATE_DIR / "result.json"
        if not result_file.exists():
            return None
        try:
            result = json.loads(result_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            result = {"ok": False, "error": "its record couldn't be read"}
        result_file.unlink(missing_ok=True)
        folder = self.root / UPDATE_DIR
        if (result.get("ok") and not result.get("undo") and result.get("previous") and result.get("version")
                and not (folder / LAST_UPDATE).exists() and (folder / str(result["previous"])).is_dir()):
            # put in by a helper from before 2.1.1, which kept no record: one from what it said, so it can be undone
            try:
                (folder / LAST_UPDATE).write_text(json.dumps(
                    {"version": result["version"], "from": result.get("from"), "previous": result["previous"],
                     "added": [], "at": result.get("at", "")}, indent=1), encoding="utf-8")
            except OSError:
                pass
        if self.notifications is not None and result.get("undo"):
            if result.get("ok"):
                await self.notifications.create(
                    f"Back to JARVIS {result.get('version')}",
                    f"The {result.get('from')} update was undone: the files it changed are back as they were. Your "
                    "conversations, memories, notes and settings weren't touched -- anything saved since stays.",
                    source="jarvis_update")
            else:
                await self.notifications.create(
                    "Undoing the update didn't work",
                    f"{result.get('error') or 'Something went wrong'}. Everything was put back: you're still on "
                    f"{self.current}, and nothing of yours was touched.", priority="high", source="jarvis_update")
        elif self.notifications is not None:
            if result.get("ok"):
                removed = int(result.get("removed") or 0)
                tidy = (f" {removed} file{'' if removed == 1 else 's'} the old version had and this one doesn't "
                        f"{'was' if removed == 1 else 'were'} moved to {UPDATE_DIR}/{result.get('previous')}."
                        if removed and result.get("previous") else "")
                await self.notifications.create(
                    f"Updated to JARVIS {result.get('version')}",
                    f"From {result.get('from')}. Your conversations, memories, notes and settings are as they were."
                    f"{tidy} Say “what's new?” to see what changed.", source="jarvis_update")
            else:
                await self.notifications.create(
                    "The JARVIS update didn't go in",
                    f"{result.get('error') or 'Something went wrong'}. Everything was put back: you're still on "
                    f"{self.current}, and nothing of yours was touched.", priority="high", source="jarvis_update")
        return result


def _supervised() -> bool:
    from ..systemmon.restore import supervised

    return supervised()


def _launch_detached(command: list, cwd: str) -> None:
    flags = 0
    if os.name == "nt":
        flags = (getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                 | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    subprocess.Popen(command, cwd=cwd, creationflags=flags,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)
