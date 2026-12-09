"""The per-device switches, for API routes that act directly (the panels' own buttons).

Chat, tasks, schedules and automations are checked in the tool runner; a few
routes do the same risky things without going through it (sending mail from
the Mail panel, running a build from the Developer panel, applying a
self-edit, emptying the trash). Each of those carries `device_may(<switch>)`,
so a phone can't do with a button what it can't do by asking.
"""
from __future__ import annotations

from fastapi import Depends, HTTPException

from ..container import container


def device_may(switch: str):
    from ..security import device_permissions

    group = device_permissions.BY_KEY[switch]

    async def check() -> None:
        from ..security.context import device_key, origin

        device = device_key()
        if device is None:
            return
        store = container.get("settings_store")
        stored = store.get_cached(device_permissions.SETTING, {}) if store is not None else {}
        if device_permissions.allowed_for(stored, device).get(group.key, group.default):
            return
        name = ((origin().get("authorized") or {}).get("name")
                or {"discord": "Discord", "unpaired": "a device that isn't paired"}.get(device) or "that device")
        raise HTTPException(status_code=403, detail=device_permissions.refusal(group, name))

    return Depends(check)
