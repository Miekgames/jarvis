"""JARVIS is now ORION (3.0): an install that ran as JARVIS carries on as ORION, with everything it had.

The owner (2026-12-26): "we are rebranding jarvis to be named orion" ... "this includes everything" ... "including
the jarvis settings and jarvis.db, just have it check for those names instead". So ORION reads only its own names
-- ORION_* settings, data/orion.db -- and the first time it starts on a PC that ran JARVIS, it renames what JARVIS
left there, once, before anything reads it:

- .env: every JARVIS_ setting becomes ORION_ (the file as it was is kept beside it, as .env.before-orion);
- data/jarvis.db (with its -wal and -shm) becomes data/orion.db, and the logs move to orion.log;
- values sealed by the security check-up under JARVIS_ names are read under their ORION_ names;
- settings an older supervisor still hands down in the environment (JARVIS_SUPERVISED) are read the new way.

Nothing is deleted. A name that already exists under ORION is never overwritten.
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import List

OLD, NEW = "JARVIS_", "ORION_"
ENV_BACKUP = ".env.before-orion"
_SETTING = re.compile(r"^(\s*(?:export\s+)?|#\s*)JARVIS_(?=[A-Z0-9_]*\s*(?:=|is sealed))", re.M)


def new_name(name: str) -> str:
    """JARVIS_HOST -> ORION_HOST; any other name as it is."""
    return NEW + name[len(OLD):] if name.startswith(OLD) else name


def migrate_env(path: Path) -> bool:
    """Rename the JARVIS_ settings in .env to ORION_ (once). True if it was changed."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    if not _SETTING.search(text):
        return False
    have = {m.group(1) for m in re.finditer(r"^\s*(?:export\s+)?(ORION_[A-Z0-9_]+)\s*=", text, re.M)}

    def rename(match: "re.Match") -> str:
        rest = text[match.end():]
        name = NEW + re.match(r"[A-Z0-9_]*", rest).group(0)
        return match.group(1) + ("JARVIS_" if name in have else NEW)   # an ORION_ one already set wins

    changed = _SETTING.sub(rename, text)
    try:
        backup = path.with_name(ENV_BACKUP)
        if not backup.exists():
            backup.write_text(text, encoding="utf-8")
        temp = path.with_name(".env.orion-tmp")
        temp.write_text(changed, encoding="utf-8")
        os.replace(temp, path)
    except OSError:
        return False
    return True


def migrate_data(data_dir: Path) -> List[str]:
    """data/jarvis.db (and -wal, -shm) -> data/orion.db; logs/jarvis.log* -> logs/orion.log*. What was moved."""
    moved = []
    data_dir = Path(data_dir)
    if (data_dir / "jarvis.db").exists() and not (data_dir / "orion.db").exists():
        # All three or none: the journal holds changes not yet written into the file, so orion.db without it would
        # lose them. The file itself goes last, because its new name is what says the move happened. If anything
        # still has it open (Windows won't rename that), it all stays as it was and db_file() keeps using jarvis.db.
        done = []
        for suffix in ("-wal", "-shm", ""):
            old, new = data_dir / f"jarvis.db{suffix}", data_dir / f"orion.db{suffix}"
            if not old.exists():
                continue
            try:
                os.replace(old, new)
                done.append((old, new))
            except OSError:
                for back_old, back_new in reversed(done):
                    try:
                        os.replace(back_new, back_old)
                    except OSError:
                        pass
                done = []
                break
        moved += [old.name for old, _ in done]
    logs = data_dir / "logs"
    if logs.is_dir():
        for old in sorted(logs.glob("jarvis.log*")):
            target = logs / ("orion.log" + old.name[len("jarvis.log"):])
            if not target.exists():
                try:
                    os.replace(old, target)
                    moved.append(f"logs/{old.name}")
                except OSError:
                    pass
    return moved


def db_file(data_dir: Path) -> Path:
    """The database to open: orion.db, or jarvis.db while that couldn't be renamed yet (never a new, empty orion.db
    beside the owner's own)."""
    data_dir = Path(data_dir)
    new, old = data_dir / "orion.db", data_dir / "jarvis.db"
    return old if old.exists() and not new.exists() else new


def migrate_environ() -> None:
    """JARVIS_ names an older process handed down (the supervisor started before the update): read as ORION_."""
    for name in [n for n in os.environ if n.startswith(OLD)]:
        os.environ.setdefault(new_name(name), os.environ[name])


def adopt(path: Path, old_name: str) -> Path:
    """A record JARVIS kept under its own name (".jarvis-deploy.json"): renamed to ORION's, once. The path."""
    old = Path(path).with_name(old_name)
    if not Path(path).exists() and old.exists():
        try:
            os.replace(old, path)
        except OSError:
            pass
    return Path(path)


def migrate(root: Path) -> None:
    """All of it, at start-up, before .env is read. Never raises."""
    try:
        migrate_env(Path(root) / ".env")
        migrate_environ()
        data = Path(os.environ.get("ORION_DATA_DIR") or os.environ.get("JARVIS_DATA_DIR") or Path(root) / "data")
        migrate_data(data)
    except Exception:
        pass
