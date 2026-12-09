"""What the browser extension says on its own, turned into notices.

  * A big or slow download finished: a notification ("Finished downloading
    ubuntu.iso, 5.8 GB, in Edge").
  * A page the owner opened: checked by site_check. The warning itself shows
    on the page (the extension draws it); a "danger" one is also a JARVIS
    notification and an audit entry, at most once an hour per site.

Nothing here can make JARVIS do anything: it only checks and tells.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict

from ..core.util import truncate
from . import site_check
from .fileops import human_bytes

logger = logging.getLogger("jarvis.browser_watch")

WARN_AGAIN_S = 3600
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _clean(text: Any, limit: int) -> str:
    return truncate(_CONTROL.sub(" ", str(text or "")).strip(), limit)


class BrowserWatch:
    def __init__(self, services: Dict[str, Any]):
        self.services = services
        self._warned: Dict[str, float] = {}

    def wire(self, extension) -> None:
        extension.on_download = self.download_done
        extension.check_site = self.site

    async def download_done(self, data: Dict[str, Any], browser: str) -> None:
        name = _clean(data.get("name"), 120) or "a file"
        try:
            size = int(data.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        flagged = str(data.get("danger") or "") not in ("", "safe", "accepted")
        body = f"{name}" + (f", {human_bytes(size)}" if size else "") + f", in {browser}."
        if flagged:
            body += f" {browser} flagged it as possibly unsafe: don't open it unless you're sure."
        notifications = self.services.get("notifications")
        if notifications is not None:
            await notifications.create("Download finished", body, "high" if flagged else "normal", source="browser")

    async def site(self, data: Dict[str, Any], browser: str) -> Dict[str, Any]:
        verdict = site_check.check(str(data.get("url") or "")[:300], password=bool(data.get("password")),
                                   first_visit=bool(data.get("first_visit")))
        if verdict["level"] == "danger":
            host = verdict["host"]
            now = time.monotonic()
            if now - self._warned.get(host, -WARN_AGAIN_S) >= WARN_AGAIN_S:
                self._warned[host] = now
                await self._tell(verdict, browser)
        return verdict

    async def _tell(self, verdict: Dict[str, Any], browser: str) -> None:
        notifications = self.services.get("notifications")
        if notifications is not None:
            try:
                await notifications.create(f"Possible fake site: {verdict['host']}",
                                           site_check.said(verdict) + f" (in {browser})", "high", source="browser")
            except Exception:
                logger.debug("couldn't post the site warning", exc_info=True)
        audit = self.services.get("audit")
        if audit is not None:
            try:
                await audit.record("site.warning", subject=verdict["host"],
                                   detail={"reasons": verdict["reasons"], "browser": browser})
            except Exception:
                pass
