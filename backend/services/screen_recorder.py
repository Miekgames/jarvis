"""3.0 (84, the owner's list): the screen recorder -- "record my screen" until "stop recording".

The main screen is taken about ten times a second (Pillow's ImageGrab, already one of JARVIS's libraries) and
written as an MP4 with PyAV, which is optional: without it, JARVIS says so instead of pretending. No sound is
recorded. The clip goes in Videos\\JARVIS recordings, named by the date and time; it's written to a ".part" file
first, so a half-written clip is never mistaken for a finished one. A recording stops by itself after an hour.

While it records, every JARVIS screen shows that it is (the "recording" event), and the audit log notes the start
and the stop (never what was on screen).
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from ..core.events import bus

logger = logging.getLogger("jarvis.screen_recorder")

FPS = 10
MOST_S = 60 * 60


def _grab() -> Any:
    from PIL import ImageGrab

    return ImageGrab.grab()


def videos_folder() -> Path:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders") as key:
            return Path(os.path.expandvars(winreg.QueryValueEx(key, "My Video")[0]))
    except (OSError, ImportError):
        return Path.home() / "Videos"


def can_record() -> str:
    """"" when it can, else why not, in words."""
    try:
        import av  # noqa: F401
    except ImportError:
        return ("Recording the screen needs PyAV, which isn't installed on this PC. Ask me to install it "
                "(it's the “av” package), or install it with: pip install av")
    try:
        from PIL import ImageGrab  # noqa: F401
    except ImportError:
        return "Recording the screen needs Pillow's ImageGrab, which isn't available here."
    return ""


def _codec(av: Any) -> str:
    for name in ("libx264", "h264_mf", "mpeg4"):
        if name in av.codecs_available:
            return name
    return "mpeg4"


class ScreenRecorder:
    def __init__(self, folder: Optional[Path] = None, grab: Callable[[], Any] = _grab, fps: int = FPS,
                 most_s: float = MOST_S, audit: Any = None, check: Callable[[], str] = can_record,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._folder = folder
        self.grab = grab
        self.fps = fps
        self.most_s = most_s
        self.audit = audit
        self.check = check
        self.clock = clock
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._state: Dict[str, Any] = {}
        self._error = ""
        self._loop: Any = None                             # events from the recording thread go through the loop

    def folder(self) -> Path:
        return self._folder if self._folder is not None else videos_folder() / "JARVIS recordings"

    def recording(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def status(self) -> Dict[str, Any]:
        if not self.recording():
            return {"recording": False}
        return {"recording": True, "path": self._state.get("path", ""),
                "seconds": round(self.clock() - self._state.get("started", self.clock()))}

    async def _note(self, what: str) -> None:
        if self.audit is not None:
            try:
                await self.audit.record("screen.recording", what)
            except Exception:
                pass

    async def start(self) -> Dict[str, Any]:
        if self.recording():
            return {"started": False, "already": True, **self.status()}
        why = self.check()
        if why:
            return {"started": False, "why": why}
        folder = self.folder()
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now()
        hour = (stamp.hour % 12) or 12
        name = f"Screen {stamp:%Y-%m-%d} at {hour}.{stamp:%M.%S} {'AM' if stamp.hour < 12 else 'PM'}.mp4"
        path = folder / name
        self._stop.clear()
        self._error = ""
        self._state = {"path": str(path), "started": self.clock(), "frames": 0}
        import asyncio

        self._loop = asyncio.get_running_loop()
        self._thread = threading.Thread(target=self._record, args=(path,), name="screen-recorder", daemon=True)
        self._thread.start()
        bus.publish("recording.state", {"on": True}, source="recorder")
        await self._note("started")
        return {"started": True, "path": str(path), "folder": str(folder)}

    async def stop(self) -> Dict[str, Any]:
        import asyncio

        if self._thread is None:
            return {"stopped": False, "none": True}
        self._stop.set()
        thread = self._thread
        await asyncio.get_event_loop().run_in_executor(None, thread.join, 30)
        self._thread = None
        bus.publish("recording.state", {"on": False}, source="recorder")
        seconds = round(self._state.get("ended", self.clock()) - self._state.get("started", self.clock()))
        await self._note(f"stopped after {seconds} s")
        path = Path(self._state.get("path", ""))
        if self._error or not path.exists():
            return {"stopped": True, "saved": False, "why": self._error or "the clip wasn't written"}
        return {"stopped": True, "saved": True, "path": str(path), "seconds": seconds,
                "frames": self._state.get("frames", 0)}

    # -- the recording itself, on its own thread -------------------------------------------------------------
    def _record(self, path: Path) -> None:
        part = path.with_name(path.stem + ".part.mp4")
        output = None
        try:
            import av

            first = self.grab().convert("RGB")
            width, height = first.width - first.width % 2, first.height - first.height % 2
            output = av.open(str(part), mode="w")
            stream = output.add_stream(_codec(av), rate=self.fps)
            stream.width, stream.height, stream.pix_fmt = width, height, "yuv420p"
            stream.codec_context.time_base = Fraction(1, self.fps)
            if stream.codec_context.name == "libx264":
                stream.options = {"preset": "veryfast", "crf": "28"}     # light on the PC while it records
            started, last = self.clock(), -1
            image = first
            while True:
                elapsed = self.clock() - started
                pts = int(elapsed * self.fps)
                if pts > last:
                    if image.size != (width, height):
                        image = image.resize((width, height))
                    frame = av.VideoFrame.from_image(image)
                    frame.pts = pts
                    for packet in stream.encode(frame):
                        output.mux(packet)
                    last = pts
                    self._state["frames"] = self._state.get("frames", 0) + 1
                if self._stop.is_set() or elapsed >= self.most_s:
                    break
                wait = (last + 1) / self.fps - (self.clock() - started)
                if wait > 0:
                    self._stop.wait(wait)
                if self._stop.is_set():
                    break
                image = self.grab().convert("RGB")
            for packet in stream.encode():
                output.mux(packet)
            output.close()
            output = None
            os.replace(part, path)
        except Exception as exc:
            logger.warning("the screen recording failed", exc_info=True)
            self._error = f"{type(exc).__name__}: {str(exc)[:160]}"
            try:
                if output is not None:
                    output.close()
            except Exception:
                pass
            try:
                part.unlink()
            except OSError:
                pass
        finally:
            self._state["ended"] = self.clock()
            if not self._stop.is_set() and self._loop is not None:   # stopped by itself (the hour was up, or it failed)
                try:
                    self._loop.call_soon_threadsafe(bus.publish, "recording.state", {"on": False, "ended": True},
                                                    "recorder")
                except RuntimeError:
                    pass


__all__ = ["ScreenRecorder", "can_record", "videos_folder"]
