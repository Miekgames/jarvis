"""Putting a downloaded JARVIS update in place, while JARVIS isn't running (2.1).

The running JARVIS (backend/services/jarvis_update.py) downloads a release, checks it, unpacks it into
.update/stage-<version>/ and leaves .update/pending.json. Then it stops, and one of two things carries on:

  * the Startup supervisor (scripts/autostart.py) calls `apply_pending()` before it starts JARVIS again;
  * otherwise JARVIS starts this script on its own first:
        python scripts/apply_update.py --root <folder> --wait <pid> [--wait <pid>] --relaunch
    which waits for JARVIS to stop, puts the update in place and starts JARVIS.bat again.

What it never touches -- the owner's own things: data/ (the database: conversations, memories, notes,
settings), .env and its copies, backups/, the Python environment (.venv), and anything in the folder the
release doesn't have. Every file it replaces is copied to .update/previous-<old version>/ first, and if
copying fails part-way everything is put back as it was. The outcome is written to .update/result.json,
which JARVIS reads (and tells the owner about) when it starts.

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


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def apply(root: Path, stage: Path, previous: Path) -> Dict[str, object]:
    """Copy the staged release over JARVIS's folder. All or nothing: on any failure what was copied is undone."""
    plan: List[PurePosixPath] = []
    for path in sorted(stage.rglob("*")):
        if path.is_file():
            rel = PurePosixPath(path.relative_to(stage).as_posix())
            if not kept(rel):
                plan.append(rel)
    done: List[tuple] = []                              # (target, backup or None)
    try:
        for rel in plan:
            source, target = stage.joinpath(*rel.parts), root.joinpath(*rel.parts)
            backup = None
            if target.exists():
                backup = previous.joinpath(*rel.parts)
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup)
            target.parent.mkdir(parents=True, exist_ok=True)
            done.append((target, backup))
            shutil.copy2(source, target)
    except Exception as exc:                             # put back everything touched so far
        undone = 0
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
    return {"ok": True, "files": len(plan)}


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
    except Exception as exc:
        result: Dict[str, object] = {"ok": False, "error": f"the waiting update couldn't be read ({exc})"}
        version, before, stage = "", "", None
    else:
        previous = folder / f"previous-{before}"
        if previous.exists():
            shutil.rmtree(previous, ignore_errors=True)
        log(f"putting JARVIS {version} in place (from {before})")
        result = apply(root, stage, previous)
        result["previous"] = previous.name
    result.update({"version": version, "from": before, "at": _now()})
    (folder / RESULT).write_text(json.dumps(result, indent=2), encoding="utf-8")
    pending_file.unlink()
    if stage is not None:
        shutil.rmtree(stage, ignore_errors=True)
    for download in folder.glob("*.zip"):
        try:
            download.unlink()
        except OSError:
            pass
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
