"""Putting JARVIS's data back from one of its own backups (follows 2.0 stage 11).

Asking (the running JARVIS, see Reliability.restore): only one of JARVIS's own
copies in its backup folder, and only one that passes its check. A checked copy
of how things are right now is made first, so a restore can itself be undone.
Then a note is left for the next start and JARVIS shuts down; the supervisor
(scripts/autostart.py) starts it again.

Doing it (the next start, before the database is opened): the same file,
unchanged since it was chosen, is checked again and copied in with SQLite's own
backup API -- all or nothing, and safe with the write-ahead log. If anything is
wrong, the data is left exactly as it was. Either way the outcome is written
down and said on screen once JARVIS is up.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import signal
import sqlite3
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from ..core.util import now_iso

logger = logging.getLogger("jarvis.restore")

PENDING = "restore-pending.json"
RESULT = "restore-result.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def schema_version(path: Path) -> int:
    connection = sqlite3.connect(f"file:{Path(path).as_posix()}?mode=ro", uri=True)
    try:
        return int(connection.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] or 0)
    finally:
        connection.close()


def newest_schema() -> int:
    from ..db.schema import MIGRATIONS

    return max(version for version, _name, _statements in MIGRATIONS)


def write_pending(data_dir: Path, backup: Path, before: str, said: str) -> Dict[str, Any]:
    note = {"path": str(backup), "sha256": sha256(backup), "before": before, "said": said, "asked_at": now_iso()}
    target = Path(data_dir) / PENDING
    partial = target.with_suffix(".partial")
    partial.write_text(json.dumps(note, indent=2), encoding="utf-8")
    os.replace(partial, target)
    return note


def pending(data_dir: Path) -> Optional[Dict[str, Any]]:
    try:
        return json.loads((Path(data_dir) / PENDING).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def cancel(data_dir: Path) -> bool:
    try:
        (Path(data_dir) / PENDING).unlink()
        return True
    except FileNotFoundError:
        return False


def apply_pending(data_dir: Path, db_path: Path) -> Optional[Dict[str, Any]]:
    """At start, before the database is opened: carry out a restore that was asked for.
    One attempt only -- the note is gone before anything is touched, so a failure can't loop."""
    from .reliability import verify

    data_dir, db_path = Path(data_dir), Path(db_path)
    note = pending(data_dir)
    if note is None:
        return None
    cancel(data_dir)
    result: Dict[str, Any] = {"ok": False, "path": note.get("path", ""), "before": note.get("before", ""),
                              "said": note.get("said", ""), "at": now_iso()}
    try:
        backup = Path(note["path"])
        if not backup.exists():
            result["why"] = "the backup isn't there any more"
        elif sha256(backup) != note.get("sha256"):
            result["why"] = "the backup file changed after it was chosen"
        else:
            sound, detail = verify(backup)
            if not sound:
                result["why"] = detail
            elif schema_version(backup) > newest_schema():
                result["why"] = "it was made by a newer JARVIS than this one"
            else:
                _copy_in(backup, db_path)
                result["ok"] = True
    except Exception as exc:                       # never stop JARVIS starting
        logger.exception("restoring the backup failed")
        result["why"] = f"{type(exc).__name__}: {exc}"
    if result["ok"]:
        logger.warning("restored JARVIS's data from %s (how it was before: %s)", result["path"], result["before"])
    else:
        logger.error("the restore from %s didn't happen: %s", result["path"], result.get("why"))
    try:
        (data_dir / RESULT).write_text(json.dumps(result, indent=2), encoding="utf-8")
    except OSError:
        logger.warning("couldn't write down how the restore went", exc_info=True)
    return result


def _copy_in(backup: Path, db_path: Path) -> None:
    """The copy's pages into the live file, in one transaction (the write-ahead log included)."""
    source = sqlite3.connect(f"file:{backup.as_posix()}?mode=ro", uri=True)
    try:
        target = sqlite3.connect(str(db_path))
        try:
            source.backup(target)
            check = target.execute("PRAGMA quick_check").fetchone()
            if not check or check[0] != "ok":
                raise RuntimeError(f"the restored database failed its check ({check[0] if check else 'no answer'})")
        finally:
            target.close()
    finally:
        source.close()


def take_result(data_dir: Path) -> Optional[Dict[str, Any]]:
    """How the last restore went, once: read and removed."""
    path = Path(data_dir) / RESULT
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    try:
        path.unlink()
    except OSError:
        pass
    return result


# -- starting again -----------------------------------------------------------------------------------
def supervised() -> bool:
    """Whether something will start JARVIS again after it stops (the Startup supervisor)."""
    if os.environ.get("JARVIS_SUPERVISED") == "1":
        return True
    try:
        import psutil

        return any("autostart" in part.lower() for part in psutil.Process(os.getppid()).cmdline())
    except Exception:
        return False


def shut_down_soon(delay: float = 2.0) -> None:
    """Stop the way Ctrl+C does -- services wound down, the database closed -- after the
    answer has gone out. If that hangs, the process ends anyway after 45 seconds."""
    def _now() -> None:
        stuck = threading.Timer(45.0, os._exit, (0,))
        stuck.daemon = True
        stuck.start()
        try:
            signal.raise_signal(signal.SIGINT)
        except Exception:
            logger.exception("couldn't stop cleanly; ending the process")
            os._exit(0)

    asyncio.get_event_loop().call_later(delay, _now)
