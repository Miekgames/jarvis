"""JARVIS's settings files, backed up with its database (2.0 security: configuration backups).

Settings, permissions, automations and device switches live in the database, so every daily
backup has them. A few things don't: `.env` (keys, the address JARVIS answers on), `.env.sealed`
(the keys the check-up sealed) and the mail accounts JARVIS was connected to. A backup holds them
too, as `<backup>.config` beside the database copy.

That file is sealed whole with Windows DPAPI, like the vault key, so the keys in it are never on the
backup drive in plain text and only this Windows account can open it. If this PC can't seal, no
settings copy is made at all (never a plain one).

Putting them back is its own step ("put my settings files back from yesterday's backup"): only at
the PC, asked first, and the files as they are now are sealed into a copy first, so it can be
undone. Restoring the database leaves these files alone.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

SUFFIX = ".config"
BEFORE_PREFIX = "settings_before_restore_"
KEEP_BEFORE = 5
MOST_BYTES = 1_000_000
# (where, name): "root" is JARVIS's folder, "data" its data folder.
FILES: Tuple[Tuple[str, str], ...] = (("root", ".env"), ("root", ".env.sealed"),
                                      ("data", "email.json"), ("data", "assistant_email.json"))
LABELS = {".env": ".env", ".env.sealed": "the sealed keys", "email.json": "your mail account",
          "assistant_email.json": "JARVIS's own mail account"}


class ConfigBackupError(RuntimeError):
    pass


def _place(where: str, root: Path, data_dir: Path) -> Path:
    return root if where == "root" else data_dir


def gather(root: Path, data_dir: Path) -> Dict[str, str]:
    """The settings files there are now, as text, keyed "root/.env", "data/email.json"."""
    found: Dict[str, str] = {}
    for where, name in FILES:
        path = _place(where, root, data_dir) / name
        try:
            if path.is_file() and path.stat().st_size <= MOST_BYTES:
                found[f"{where}/{name}"] = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
    return found


def _seal(files: Dict[str, str]) -> str:
    from ..core import secrets

    text = json.dumps({"v": 1, "made": datetime.now().astimezone().isoformat(), "files": files})
    stored = secrets.seal(text)
    if not stored.startswith(secrets.PREFIX):
        raise ConfigBackupError("This PC can't seal (Windows DPAPI isn't available), so no settings copy was made.")
    if secrets.unseal(stored) != text:
        raise ConfigBackupError("The settings copy didn't read back the same, so it wasn't kept.")
    return stored


def _write(path: Path, stored: str) -> None:
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(stored, encoding="utf-8")
    os.replace(temp, path)


def write(destination: Path, root: Path, data_dir: Path) -> List[str]:
    """Seal the settings files into `destination`. Returns the names kept (empty: nothing to keep)."""
    files = gather(root, data_dir)
    if not files:
        return []
    _write(destination, _seal(files))
    return [key.split("/", 1)[1] for key in files]


def read(path: Path) -> Dict[str, str]:
    from ..core import secrets

    try:
        stored = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigBackupError(f"The settings copy {path.name} couldn't be read ({exc}).")
    try:
        data = json.loads(secrets.unseal(stored))
    except Exception:
        raise ConfigBackupError(f"The settings copy {path.name} couldn't be opened: it was sealed by another "
                                "Windows account, or it's damaged.")
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        raise ConfigBackupError(f"The settings copy {path.name} isn't one JARVIS made.")
    allowed = {f"{where}/{name}" for where, name in FILES}
    return {key: str(text) for key, text in files.items() if key in allowed}


def beside(backup: Path) -> Path:
    """The settings copy that goes with a database backup."""
    return backup.with_suffix(SUFFIX)


def put_back(copy: Path, root: Path, data_dir: Path, folder: Path) -> Dict[str, object]:
    """Put the settings files back as `copy` has them. The ones there now are sealed into a
    copy in `folder` first. Files the copy doesn't have are left as they are."""
    files = read(copy)
    if not files:
        raise ConfigBackupError("That settings copy has no files in it.")
    now = gather(root, data_dir)
    before = ""
    if now:
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{BEFORE_PREFIX}{datetime.now():%Y-%m-%d_%H%M%S}{SUFFIX}"
        _write(target, _seal(now))
        before = str(target)
    restored = []
    for key, text in files.items():
        where, name = key.split("/", 1)
        path = _place(where, root, data_dir) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".restoring")
        with open(temp, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(temp, path)
        restored.append(name)
    _tidy_befores(folder)
    return {"restored": restored, "before": before}


def _tidy_befores(folder: Path) -> None:
    try:
        befores = sorted(folder.glob(f"{BEFORE_PREFIX}*{SUFFIX}"), key=lambda p: p.name, reverse=True)
    except OSError:
        return
    for old in befores[KEEP_BEFORE:]:
        try:
            old.unlink()
        except OSError:
            continue


def said(names: List[str]) -> str:
    return ", ".join(LABELS.get(name, name) for name in names)
