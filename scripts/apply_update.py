"""Putting a downloaded JARVIS update in place, while JARVIS isn't running (2.1).

The running JARVIS (backend/services/jarvis_update.py) downloads a release, checks it, unpacks it into
.update/stage-<version>/ and leaves .update/pending.json. Then it stops, and one of two things carries on:

  * the Startup supervisor (scripts/autostart.py) calls `apply_pending()` before it starts JARVIS again;
  * otherwise JARVIS starts this script on its own first:
        python scripts/apply_update.py --root <folder> --wait <pid> [--wait <pid>] --relaunch
    which waits for JARVIS to stop, puts the update in place and starts JARVIS.bat again.

What it never touches -- the owner's own things: data/ (the database: conversations, memories, notes,
settings), .env and its copies, backups/, the Python environment (.venv), and anything in the folder that
didn't come with JARVIS. Every file it replaces is copied to .update/previous-<old version>/ first. A file the
old version came with that the new one no longer has (2.1.1) is moved there too, rather than left behind to be
loaded by mistake -- only files on the old version's list (release-files.txt in each download, or
.update/files.json from the last update); with no list, nothing is moved. If anything fails part-way everything
is put back as it was. The outcome is written to .update/result.json, which JARVIS reads (and tells the owner
about) when it starts.

Undoing the last update (2.1.1) goes the same way: JARVIS leaves a pending.json marked "undo" whose files are
.update/previous-<old version>/, and this copies them back (keeping what they replace in .update/undone-<version>/)
and moves the files that update added out of the way too. .update/last-update.json says what the last update did.

Standard library only: it runs with whatever Python JARVIS runs with, before anything else is loaded.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Callable, Dict, Iterable, List, Optional

UPDATE_DIR = ".update"
PENDING = "pending.json"
RESULT = "result.json"
MANIFEST = "release-files.txt"                          # in each download: the files that release has
FILES = "files.json"                                    # in .update/: the files the last update put in
LAST = "last-update.json"                               # in .update/: what the last update did, to undo it
# The owner's own things, never replaced: top-level folders and files.
KEEP_TOP = {"data", "backups", ".venv", "venv", ".update", ".git", ".install-stamp.json"}
KEEP_UNDER = ("frontend/node_modules/",)


def kept(rel: PurePosixPath) -> bool:
    """Whether this path (relative to JARVIS's folder) belongs to the owner and is left alone."""
    parts = rel.parts
    if not parts:
        return True
    top = parts[0]
    if top.lower() in KEEP_TOP or top.lower().startswith(".env"):
        return True
    text = rel.as_posix().lower()
    return any(text.startswith(prefix) for prefix in KEEP_UNDER) or "__pycache__" in parts


def release_files(root: Path) -> Optional[List[PurePosixPath]]:
    """The files the installed version came with, or None when there's no telling (then nothing is removed)."""
    listed, recorded = root / MANIFEST, root / UPDATE_DIR / FILES
    try:
        if listed.is_file():
            names = listed.read_text(encoding="utf-8").splitlines()
        elif recorded.is_file():
            names = [str(name) for name in json.loads(recorded.read_text(encoding="utf-8"))]
        else:
            return None
    except (OSError, ValueError):
        return None
    return [PurePosixPath(name.strip().replace("\\", "/")) for name in names if name.strip()]


def dropped(root: Path, old: Optional[List[PurePosixPath]], new: List[PurePosixPath]) -> List[PurePosixPath]:
    """Files the old version came with that the new one doesn't have, and that are still there. Never the
    owner's own things, never anything outside JARVIS's folder, never a file the new version has under another
    spelling (Windows doesn't tell "Start.py" from "start.py")."""
    if not old:
        return []
    keep = {rel.as_posix().lower() for rel in new}
    base = root.resolve()
    gone: List[PurePosixPath] = []
    for rel in old:
        if rel.is_absolute() or ".." in rel.parts or kept(rel) or rel.as_posix().lower() in keep:
            continue
        target = root.joinpath(*rel.parts)
        try:
            inside = base in target.resolve().parents
        except OSError:
            continue
        if inside and target.is_file() and not target.is_symlink():
            gone.append(rel)
    return gone


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apply(root: Path, stage: Path, previous: Path, full: bool = True) -> Dict[str, object]:
    """Copy the staged release over JARVIS's folder. All or nothing: on any failure what was copied is undone.
    `full`: the stage is a whole release (so the old version's files it lacks are moved aside); an undo's isn't."""
    plan: List[PurePosixPath] = []
    for path in sorted(stage.rglob("*")):
        if path.is_file():
            rel = PurePosixPath(path.relative_to(stage).as_posix())
            if not kept(rel):
                plan.append(rel)
    gone = dropped(root, release_files(root), plan) if full else []   # before the new list replaces the old
    added: List[str] = []                               # files that weren't there before
    done: List[tuple] = []                              # (target, backup or None)
    moved: List[tuple] = []                             # (where it was, where it went)
    try:
        for rel in plan:
            source, target = stage.joinpath(*rel.parts), root.joinpath(*rel.parts)
            backup = None
            if target.exists():
                backup = previous.joinpath(*rel.parts)
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup)
            else:
                added.append(rel.as_posix())
            target.parent.mkdir(parents=True, exist_ok=True)
            done.append((target, backup))
            shutil.copy2(source, target)
        for rel in gone:                                # the old version's files the new one dropped
            target, kept_at = root.joinpath(*rel.parts), previous.joinpath(*rel.parts)
            kept_at.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(kept_at))
            moved.append((target, kept_at))
    except Exception as exc:                             # put back everything touched so far
        undone = 0
        for target, kept_at in reversed(moved):
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(kept_at), str(target))
                undone += 1
            except Exception:
                pass
        for target, backup in reversed(done):
            try:
                if backup is not None:
                    shutil.copy2(backup, target)
                elif target.exists():
                    target.unlink()
                undone += 1
            except Exception:
                pass
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "files": len(plan), "undone": undone}
    _tidy(root, [target for target, _kept_at in moved])
    if full:
        try:
            record = root / UPDATE_DIR / FILES
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(json.dumps([rel.as_posix() for rel in plan], indent=0), encoding="utf-8")
        except OSError:
            pass
    return {"ok": True, "files": len(plan), "removed": len(moved),
            "removed_files": [rel.as_posix() for rel in gone[:20]], "added": added}


def _tidy(root: Path, gone_from: Iterable[Path]) -> None:
    """Folders left empty by moving files out go too -- never JARVIS's own folder."""
    for target in gone_from:
        folder = target.parent
        while folder != root and root in folder.parents:
            try:
                folder.rmdir()                          # only when empty
            except OSError:
                break
            folder = folder.parent


def take_back_added(root: Path, added: Iterable[str], keep_in: Path) -> int:
    """Undoing an update: the files it added (none of the owner's) are moved into `keep_in`. How many."""
    moved: List[Path] = []
    base = root.resolve()
    for name in added:
        rel = PurePosixPath(str(name).replace("\\", "/"))
        if not rel.parts or rel.is_absolute() or ".." in rel.parts or kept(rel):
            continue
        target = root.joinpath(*rel.parts)
        try:
            if not (target.is_file() and base in target.resolve().parents):
                continue
            kept_at = keep_in.joinpath(*rel.parts)
            kept_at.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(target), str(kept_at))
            moved.append(target)
        except OSError:
            continue                                    # a leftover new file is harmless to the old version
    _tidy(root, moved)
    return len(moved)


def last_update(root: Path) -> Optional[Dict[str, object]]:
    """What the last update did (.update/last-update.json), or None."""
    try:
        record = json.loads((root / UPDATE_DIR / LAST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def apply_pending(root: Path, log: Callable[[str], None] = print) -> Optional[Dict[str, object]]:
    """Put a waiting update in place, if there is one. Returns what happened (also in .update/result.json)."""
    folder = root / UPDATE_DIR
    pending_file = folder / PENDING
    if not pending_file.exists():
        return None
    try:
        pending = json.loads(pending_file.read_text(encoding="utf-8"))
        stage = (folder / str(pending["stage"])).resolve()
        if folder.resolve() not in stage.parents or not (stage / "backend" / "__init__.py").exists():
            raise ValueError("the unpacked update isn't where it should be")
        version, before = str(pending["version"]), str(pending.get("from") or "the old version")
        undo = bool(pending.get("undo"))
    except Exception as exc:
        result: Dict[str, object] = {"ok": False, "error": f"the waiting update couldn't be read ({exc})"}
        version, before, stage, undo = "", "", None, False
    else:
        record = last_update(root) if undo else None
        previous = folder / (f"undone-{before}" if undo else f"previous-{before}")
        if previous.exists():
            shutil.rmtree(previous, ignore_errors=True)
        log(f"putting JARVIS {version} back (undoing {before})" if undo else
            f"putting JARVIS {version} in place (from {before})")
        result = apply(root, stage, previous, full=not undo)
        added = result.pop("added", [])
        result["previous"] = previous.name
        if result.get("ok") and undo:
            result["removed"] = take_back_added(root, (record or {}).get("added") or [], previous)
            for name in (FILES, LAST):                  # they describe the version that was undone
                (folder / name).unlink(missing_ok=True)
        elif result.get("ok"):
            try:
                (folder / LAST).write_text(json.dumps({"version": version, "from": before, "previous": previous.name,
                                                       "added": added, "at": _now()}, indent=1), encoding="utf-8")
            except OSError:
                pass
        result["undo"] = undo
    result.update({"version": version, "from": before, "at": _now()})
    (folder / RESULT).write_text(json.dumps(result, indent=2), encoding="utf-8")
    pending_file.unlink()
    if stage is not None and (not undo or result.get("ok")):   # a failed undo keeps its files, to try again
        shutil.rmtree(stage, ignore_errors=True)
    for download in folder.glob("*.zip"):
        try:
            download.unlink()
        except OSError:
            pass
    if undo:
        log(("back to " + version) if result.get("ok") else f"! the undo didn't go in: {result.get('error')}")
    else:
        log(("updated to " + version) if result.get("ok") else f"! the update didn't go in: {result.get('error')}")
    return result


def apply_and_install(root: Path, log: Callable[[str], None] = print) -> Optional[Dict[str, object]]:
    """For a launcher about to start JARVIS: put a waiting update in place, then install anything the new
    version needs (scripts/install.py, as start.bat does before every start)."""
    result = apply_pending(root, log)
    installer = root / "scripts" / "install.py"
    if result and result.get("ok") and installer.exists():
        log("installing anything the new version needs")
        try:
            code = subprocess.call([sys.executable, str(installer)], cwd=str(root), timeout=1800)
            if code:
                log(f"! the installer stopped with code {code}; start.bat --setup runs it again")
        except Exception as exc:
            log(f"! the installer couldn't run: {exc}")
    return result


def load(root: Path):
    """This file as a module, for a launcher that isn't in the scripts folder."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("jarvis_apply_update", str(root / "scripts" / "apply_update.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def wait_for(pids: Iterable[int], timeout: float = 180.0) -> bool:
    """Wait for these processes to end. True when they all have."""
    pids = [p for p in pids if p and p != os.getpid()]
    if not pids:
        return True
    try:
        import psutil
    except ImportError:                                 # no psutil: a fixed wait is the best there is
        time.sleep(min(timeout, 20.0))
        return True
    procs = []
    for pid in pids:
        try:
            procs.append(psutil.Process(pid))
        except psutil.Error:
            pass
    _gone, alive = psutil.wait_procs(procs, timeout=timeout)
    return not alive


def relaunch(root: Path) -> None:
    """Start JARVIS again the way it's started by hand: JARVIS.bat in its own window (it installs anything the
    new version needs, then starts)."""
    bat = root / "JARVIS.bat"
    if os.name == "nt" and bat.exists():
        subprocess.Popen(["cmd", "/c", "start", "JARVIS", "/D", str(root), str(bat)], cwd=str(root),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        subprocess.Popen([sys.executable, str(root / "start.py"), "--prebuilt"], cwd=str(root),
                         start_new_session=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Put a downloaded JARVIS update in place.")
    parser.add_argument("--root", required=True, help="JARVIS's folder")
    parser.add_argument("--wait", type=int, action="append", default=[], help="a process to wait for first")
    parser.add_argument("--relaunch", action="store_true", help="start JARVIS again afterwards")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    logs = root / "data" / "logs"
    logs.mkdir(parents=True, exist_ok=True)

    def log(line: str) -> None:
        with open(logs / "update.log", "a", encoding="utf-8") as handle:
            handle.write(f"{_now()}  {line}\n")

    if not wait_for(args.wait):
        log("! JARVIS didn't stop within 3 minutes; the update waits for the next start")
        return 1
    try:
        apply_pending(root, log)
    finally:
        if args.relaunch:
            relaunch(root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
