"""Starting Ollama when it's closed, and fetching the coding model when the owner says yes (2.4).

Starting: the same way Windows does at sign-in (the Ollama app, with no window), or `ollama serve` where there's
only the command. Only on this PC, and only when nothing answers.

The coding model: qwen2.5-coder:14b (or the one named in .env / picked in Models) writes code better than the
everyday model. It's about 9 GB, so it is only ever downloaded after a yes on the card that says so; until then
code questions go to the everyday model, which says so.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger("jarvis.local_ai")

START_WAIT_S = 30.0
ROOM_TO_SPARE_GB = 3.0
SIZES_GB = {"qwen2.5-coder:14b": 9.0, "qwen2.5-coder:7b": 4.7, "qwen2.5-coder:32b": 20.0, "qwen2.5-coder:3b": 1.9,
            "devstral:24b": 14.0, "codestral:22b": 13.0}
_starting: Optional["asyncio.Task"] = None
_pull: Dict[str, Any] = {}
_pulling: Optional["asyncio.Task"] = None


def reset() -> None:
    global _starting, _pulling
    _starting = _pulling = None
    _pull.clear()


# -- starting it ------------------------------------------------------------------------------------------------
def on_this_pc(host: str) -> bool:
    return (urlparse(host).hostname or "") in ("127.0.0.1", "localhost", "::1", "0.0.0.0")


def programs() -> List[List[str]]:
    """Ways to start Ollama here, best first. [] when it isn't installed."""
    found: List[List[str]] = []
    if os.name == "nt":
        folders = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama",
                   Path(os.environ.get("PROGRAMFILES", "")) / "Ollama"]
        for folder in folders:
            app = folder / "ollama app.exe"
            if app.is_file():
                found.append([str(app), "hidden"])          # what Windows runs at sign-in: no window
        for folder in folders:
            if (folder / "ollama.exe").is_file():
                found.append([str(folder / "ollama.exe"), "serve"])
    command = shutil.which("ollama")
    if command and not any(p[0].lower() == command.lower() for p in found):
        found.append([command, "serve"])
    return found


def can_start(host: str) -> bool:
    return on_this_pc(host) and bool(programs())


def _launch(command: List[str], host: str) -> None:
    """Start it on its own: it keeps running when JARVIS closes."""
    from ..core.proc import popen

    env = dict(os.environ)
    where = urlparse(host)
    if (where.port or 11434) != 11434:
        env["OLLAMA_HOST"] = f"127.0.0.1:{where.port}"
    flags = {}
    if os.name == "nt":
        flags["creationflags"] = 0x08000000 | 0x00000200        # no window, and its own process group
    popen(command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
          close_fds=True, **flags)


async def start(ollama: Any, wait: float = START_WAIT_S) -> Dict[str, Any]:
    """{"ok", "message", "started"}. Two presses at once wait for the same start."""
    global _starting
    if _starting is None or _starting.done():
        _starting = asyncio.ensure_future(_start(ollama, wait))
    return await asyncio.shield(_starting)


async def _start(ollama: Any, wait: float) -> Dict[str, Any]:
    if await ollama.available():
        return {"ok": True, "started": False, "message": "Ollama is already running."}
    if not on_this_pc(ollama.host):
        return {"ok": False, "started": False, "message": f"Ollama is set to run on another computer ({ollama.host}), so I can't start it from here."}
    ways = programs()
    if not ways:
        return {"ok": False, "started": False, "message": "I can't find Ollama on this PC. Get it from ollama.com, then ask me again."}
    began = time.monotonic()
    for turn, command in enumerate(ways):
        try:
            _launch(command, ollama.host)
        except OSError as exc:
            logger.warning("couldn't start %s: %s", command[0], exc)
            continue
        share = wait if turn == len(ways) - 1 else wait / 2
        until = time.monotonic() + share
        while time.monotonic() < until:
            await asyncio.sleep(0.5)
            if await ollama.available():
                took = time.monotonic() - began
                logger.info("started Ollama (%s) in %.1f s", Path(command[0]).name, took)
                return {"ok": True, "started": True, "message": f"Ollama is running again (it took {max(1, round(took))} s)."}
    return {"ok": False, "started": True, "message": "I started Ollama, but it isn't answering yet. Give it a minute, or open it from the Start menu."}


# -- the coding model ---------------------------------------------------------------------------------------------
def _has(installed: List[str], model: str) -> bool:
    want = model if ":" in model else f"{model}:latest"
    return any(name == want or name == model for name in installed)


def wanted_model(ollama: Any, store: Any = None) -> str:
    """The coding model this JARVIS is set to use: the one picked or in .env, else the built-in choice."""
    from ..ai import specialists

    named = ollama.overrides().get("coding") if hasattr(ollama, "overrides") else ""
    return str(named or specialists.model_for("coding", store))


def size_words(model: str) -> str:
    size = SIZES_GB.get(model)
    return f"about {size:.0f} GB" if size else "several GB"


async def coding_status(services: Dict[str, Any]) -> Dict[str, Any]:
    """{"wanted", "installed", "size", "using", "other", "pull"} -- "other": a code model that is already here."""
    from .model_switcher import _FOR_CODE, _ollama

    ollama = _ollama(services)
    if ollama is None:
        return {}
    installed = await ollama.models()
    wanted = wanted_model(ollama, services.get("settings_store"))
    others = sorted(name for name in installed if _FOR_CODE.search(name) and name != wanted)
    return {"wanted": wanted, "installed": _has(installed, wanted), "size": size_words(wanted),
            "using": (await ollama.resolve_for("conversation") or "") if installed else "",
            "other": others[0] if others else "", "running": bool(installed), "pull": dict(_pull)}


async def missing_note(services: Dict[str, Any]) -> str:
    """What to say before an everyday-model answer to a code question; "" when the coding model is there."""
    from .model_switcher import short

    now = await coding_status(services)
    if not now or not now["running"] or now["installed"] or _pull.get("running"):
        return ""
    other = f" You also have {short(now['other'])}, which is made for code: “use {short(now['other'])} for coding”." if now["other"] else ""
    return (f"(The coding model, {now['wanted']}, isn't installed, so this is from my everyday one. "
            f"Say “get the coding model” to download it ({now['size']}).{other})")


def _models_folder() -> Path:
    named = os.environ.get("OLLAMA_MODELS", "").strip()
    return Path(named) if named else Path.home() / ".ollama" / "models"


def _free_gb(folder: Path) -> Optional[float]:
    while not folder.exists() and folder.parent != folder:
        folder = folder.parent
    try:
        return shutil.disk_usage(folder).free / 1e9
    except OSError:
        return None


def pull_state() -> Dict[str, Any]:
    return dict(_pull)


async def get_coding_model(services: Dict[str, Any]) -> Dict[str, Any]:
    """Start the download (the owner has said yes). {"ok", "message"}; it goes on in the background."""
    global _pulling
    from .model_switcher import _ollama

    ollama = _ollama(services)
    if ollama is None:
        return {"ok": False, "message": "Local models (Ollama) aren't set up here."}
    if not await ollama.available():
        return {"ok": False, "message": "Ollama isn't running. Say “start Ollama” first."}
    model = wanted_model(ollama, services.get("settings_store"))
    if _has(await ollama.models(), model):
        return {"ok": True, "message": f"The coding model, {model}, is already installed and in use for code."}
    if _pulling is not None and not _pulling.done():
        return {"ok": True, "message": f"It's already downloading: {model}, {_pull.get('percent', 0)}% so far."}
    free, need = _free_gb(_models_folder()), SIZES_GB.get(model, 10.0) + ROOM_TO_SPARE_GB
    if on_this_pc(ollama.host) and free is not None and free < need:
        return {"ok": False, "message": f"There isn't room for it: {model} needs {need:.0f} GB free where Ollama keeps models, and there's {free:.0f} GB."}
    _pull.clear()
    _pull.update(running=True, model=model, percent=0, error="")
    _pulling = asyncio.ensure_future(_download(services, ollama, model))
    return {"ok": True, "message": f"Downloading {model} ({size_words(model)}). I'll tell you when it's ready; say “stop the model download” to stop it. "
                                   "Code questions go to my everyday model until then."}


async def stop_download() -> bool:
    if _pulling is None or _pulling.done():
        return False
    _pulling.cancel()
    return True


def _publish() -> None:
    from ..core.events import bus

    bus.publish("models.pull", dict(_pull), source="models")


async def _download(services: Dict[str, Any], ollama: Any, model: str) -> None:
    sizes: Dict[str, List[int]] = {}
    said = -1
    try:
        _publish()
        async for step in _pull_steps(ollama, model):
            if step.get("error"):
                raise RuntimeError(str(step["error"]))
            if step.get("digest") and step.get("total"):
                sizes[step["digest"]] = [int(step.get("completed") or 0), int(step["total"])]
                total = sum(t for _, t in sizes.values())
                percent = int(100 * sum(c for c, _ in sizes.values()) / total) if total else 0
                _pull["percent"] = max(_pull.get("percent", 0), min(99, percent))
                if _pull["percent"] != said:
                    said = _pull["percent"]
                    _publish()
        if not _has(await ollama.models(), model):
            raise RuntimeError("Ollama finished, but the model isn't in its list")
        await ollama.capabilities(refresh=True)
        ollama.set_override("coding", ollama.overrides().get("coding", ""))     # look again: it was missing a moment ago
        _pull.update(running=False, percent=100)
        _publish()
        await _tell(services, "The coding model is ready", f"{model} is installed. Code questions and changes to myself use it from now on.")
    except asyncio.CancelledError:
        _pull.update(running=False, error="stopped")
        _publish()
        raise
    except Exception as exc:
        logger.warning("downloading %s failed: %s", model, exc)
        _pull.update(running=False, error=str(exc) or type(exc).__name__)
        _publish()
        await _tell(services, "The coding model didn't download", f"{model}: {_pull['error']}. Say “get the coding model” to carry on from where it stopped.")


async def _pull_steps(ollama: Any, model: str):
    """Ollama's own progress lines for a download."""
    async with ollama._http().stream("POST", "/api/pull", json={"model": model, "stream": True}, timeout=None) as response:
        if response.status_code != 200:
            body = (await response.aread()).decode("utf-8", "replace")
            raise RuntimeError(f"Ollama said no ({response.status_code}): {body[:160]}")
        async for line in response.aiter_lines():
            if line.strip():
                yield json.loads(line)


async def _tell(services: Dict[str, Any], title: str, body: str) -> None:
    notifications = services.get("notifications")
    if notifications is not None:
        try:
            await notifications.create(title=title, body=body, source="models", action={"panel": "models"})
        except Exception:
            logger.debug("couldn't say the download finished", exc_info=True)
