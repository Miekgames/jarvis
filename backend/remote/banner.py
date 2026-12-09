"""Showing, updating and hiding the "JARVIS is in control" banner (banner_app.py, its own process)."""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger("jarvis.remote.banner")

APP = Path(__file__).with_name("banner_app.py")


def _pythonw() -> str:
    exe = Path(sys.executable)
    windowless = exe.with_name("pythonw.exe")
    return str(windowless if windowless.exists() else exe)


class Banner:
    def __init__(self) -> None:
        self._process: Optional[subprocess.Popen] = None

    @property
    def showing(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def show(self, text: str) -> None:
        if self.showing:
            self.say(text)
            return
        try:
            self._process = subprocess.Popen(
                [_pythonw(), str(APP), text], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            logger.warning("couldn't show the control banner", exc_info=True)
            self._process = None

    def _send(self, line: str) -> None:
        if not self.showing:
            return
        try:
            self._process.stdin.write(line.replace("\n", " ") + "\n")
            self._process.stdin.flush()
        except Exception:
            logger.debug("banner gone", exc_info=True)

    def say(self, text: str) -> None:
        self._send("text " + text)

    def state(self, state: str) -> None:
        self._send("state " + state)

    def hide(self) -> None:
        if self._process is None:
            return
        self._send("quit")
        try:
            self._process.wait(timeout=2)
        except Exception:
            try:
                self._process.kill()
            except Exception:
                pass
        self._process = None
