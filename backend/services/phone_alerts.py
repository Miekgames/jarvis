"""3.0 (87, the owner's list): phone alerts on the PC -- the phone's notifications pop up on the JARVIS screen.

The phone's notifications reach Windows through Phone Link (the phone paired with the PC in Windows' own Phone
Link app), and JARVIS's desktop notification reader (integrations/desktop_notifications.py) already reads what
Windows has received. This only picks out Phone Link's and shows each one for a few seconds on the JARVIS screens
on the PC. Nothing is stored or logged: the notice is passed along and gone, like the reader's own.

Off until the owner turns it on ("show my phone notifications on the screen"). Turning it on starts the reader,
which still needs its own permission (Settings -> Permissions: "Read desktop notifications") and Windows' prompt;
if either is off it says so rather than pretending.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

from ..core.events import Events, bus

logger = logging.getLogger("jarvis.phone_alerts")

SETTING = "phone_alerts"
# The names Windows' phone apps show as (Phone Link was "Your Phone"; Intel Unison is another one).
PHONE_APPS = ("phone link", "your phone", "link to windows", "intel unison", "intel® unison", "unison")


def from_phone(app: str) -> bool:
    name = " ".join(str(app or "").lower().split())
    return any(name == known or name.startswith(known) for known in PHONE_APPS)


class PhoneAlerts:
    def __init__(self, settings_store: Any, desktop: Any = None) -> None:
        self.store = settings_store
        self.desktop = desktop
        self._on = False
        self._unsubscribe: Optional[Callable[[], None]] = None

    async def start(self) -> None:
        self._on = bool(await self.store.get(SETTING, False)) if self.store is not None else False
        self._unsubscribe = bus.subscribe(Events.DESKTOP_NOTIFICATION, self._seen)
        if self._on and self.desktop is not None:
            try:
                await self.desktop.start()                 # the owner turned this on; the reader's permission still rules
            except Exception:
                logger.warning("the notification reader didn't start for phone alerts", exc_info=True)

    async def stop(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None

    def on(self) -> bool:
        return self._on

    async def _seen(self, event: Any) -> None:
        data = getattr(event, "data", None) or {}
        if not self._on or not from_phone(data.get("app", "")):
            return
        bus.publish("phone.alert", {"title": str(data.get("title") or "")[:200],
                                    "body": str(data.get("body") or "")[:300]}, source="phone")

    async def turn(self, on: bool) -> Dict[str, Any]:
        """{"on", "reading", "said"}: whether alerts are on and whether the reader is really running."""
        if self.store is not None:
            await self.store.set(SETTING, bool(on), actor="owner")
        self._on = bool(on)
        if not on:
            return {"on": False, "reading": None,
                    "said": "Okay: your phone's notifications won't pop up on the screen any more."}
        if self.desktop is None:
            return {"on": True, "reading": False, "said": "I can't read this PC's notifications in this build."}
        state = await self.desktop.start()
        if state.get("running"):
            return {"on": True, "reading": True,
                    "said": "Done: notifications from your phone will pop up on the JARVIS screen, through Phone Link. "
                            "They're shown for a few seconds and never saved."}
        return {"on": True, "reading": False,
                "said": "Phone alerts are on, but I can't read this PC's notifications yet: "
                        + str(state.get("detail") or "the reader didn't start.")
                        + " Your phone also needs to be linked in Windows' Phone Link app."}


__all__ = ["PhoneAlerts", "from_phone", "SETTING"]
