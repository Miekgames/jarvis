"""Permissions given for a while, taken back when the time is up (2.0 security).

Two kinds can be for a while: a capability switch ("allow web search for an hour", the
PermissionService) and a device switch ("let my phone delete files for an hour",
device_permissions). Both stop counting the moment they run out -- this only writes that back,
records it in the audit log and tells the owner, every 30 seconds.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import device_permissions as dp

logger = logging.getLogger("jarvis.expiry")

EVERY_SECONDS = 30
_OTHERS = {dp.DISCORD: "Discord", dp.UNPAIRED: "Devices that aren't paired"}


class PermissionExpiry:
    def __init__(self, services: Dict[str, Any]):
        self.services = services
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop(), name="permission-expiry")

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):
                pass
            self._task = None

    async def _loop(self) -> None:
        while True:
            try:
                await self.run()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("taking back expired permissions failed")
            await asyncio.sleep(EVERY_SECONDS)

    async def _names(self) -> Dict[str, str]:
        names = dict(_OTHERS)
        devices = self.services.get("devices")
        if devices is not None and hasattr(devices, "list"):
            try:
                for d in await devices.list():
                    names[d["id"]] = d.get("name") or "a device"
            except Exception:
                logger.debug("couldn't list devices", exc_info=True)
        return names

    async def run(self, now: Optional[datetime] = None) -> List[str]:
        """One pass. Returns what was said, one line per change taken back."""
        now = now or datetime.now(timezone.utc)
        said: List[str] = []
        permissions = self.services.get("permissions")
        if permissions is not None and hasattr(permissions, "expire_due"):
            for item in await permissions.expire_due(now):
                said.append(f"“{item['label']}” is {'on' if item['enabled'] else 'off'} again: "
                            "the time you gave it is up.")
        store = self.services.get("settings_store")
        if store is not None:
            stored = await store.get(dp.SETTING, {}) or {}
            kept, gone = dp.sweep(stored, now)
            if gone:
                await store.set(dp.SETTING, kept)
                names = await self._names()
                audit = self.services.get("audit")
                for device, key, back_to in gone:
                    label = dp.BY_KEY[key].label
                    label = label[:1].lower() + label[1:]
                    if audit is not None:
                        await audit.record("device.switch_expired", subject=device,
                                           detail={"switch": key, "back_to": back_to})
                    who = names.get(device, "A device")
                    said.append(f"{who} may {label} again: the time you set is up." if back_to else
                                f"{who} may no longer {label}: the time you gave it is up.")
        notifications = self.services.get("notifications")
        if said and notifications is not None:
            try:
                await notifications.create("Permission time is up", "\n".join(said), "normal", source="security",
                                           action={"panel": "devices"})
            except Exception:
                logger.debug("notification failed", exc_info=True)
        return said
