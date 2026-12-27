"""Which phones and Discord accounts may watch or control the PC, and for how long.

Nothing reaches the real desktop from another device unless the owner
authorized that device, at the PC:

  * "authorize my phone" (at the PC) shows a 6-digit code, good for 5 minutes.
    The phone enters it once; it gets a device token. Only a hash of the token
    is kept here, so a copied database can't be used to pose as the phone.
  * "let Discord control my PC" (at the PC) authorizes the paired Discord account.
  * Each device has its own permissions: view (screenshots, progress), control
    (start jobs, tap, type), approve (answer approval questions).
  * Devices expire (30 days, renewed while in use) and can be disconnected one
    at a time -- or all at once, from anywhere, with "disconnect all devices".

Stopping ORION never needs any of this: any signed-in device can always stop it.
"""
from __future__ import annotations

import hashlib
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso

CODE_TTL_S = 5 * 60
DEVICE_DAYS = 30
COOKIE = "orion_device"
# Paired as JARVIS (before 3.0): the phone's cookie and a Siri shortcut's header still carry the old names.
OLD_COOKIE = "jarvis_device"


def token_of(request) -> str:
    """The device key a request carries: ORION's header or cookie, or the ones it was paired with as JARVIS."""
    return (request.headers.get("x-orion-device") or request.headers.get("x-jarvis-device")
            or request.cookies.get(COOKIE) or request.cookies.get(OLD_COOKIE) or "")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _ahead(days: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat()


class Devices:
    def __init__(self, db, audit=None):
        self.db = db
        self.audit = audit
        self._codes: Dict[str, Dict[str, Any]] = {}
        self._seen: Dict[str, Tuple[Optional[Dict[str, Any]], float]] = {}   # token hash -> (device, until)

    # -- pairing ------------------------------------------------------------------------------
    def start_pairing(self, kind: str = "phone", can_control: bool = True, can_approve: bool = True,
                      name: str = "") -> Dict[str, Any]:
        """At the PC: a code the other device enters."""
        self._codes = {c: v for c, v in self._codes.items() if v["until"] > time.monotonic()}
        code = f"{secrets.randbelow(10 ** 6):06d}"
        self._codes[code] = {"kind": kind, "name": name, "until": time.monotonic() + CODE_TTL_S,
                             "can_control": can_control, "can_approve": can_approve, "tries": 0}
        return {"code": code, "expires_in": CODE_TTL_S}

    async def pair(self, code: str, name: str = "") -> Tuple[Dict[str, Any], str]:
        """The other device: the code -> (device, token). The token is shown once."""
        code = "".join(ch for ch in (code or "") if ch.isdigit())
        waiting = self._codes.pop(code, None)
        if waiting is None or waiting["until"] < time.monotonic():
            raise PermissionError("That code is wrong or has expired. Ask for a new one at the PC.")
        token = secrets.token_urlsafe(32)
        device = await self._create(waiting["kind"], name or waiting["name"] or "My phone", _hash(token),
                                    can_control=waiting["can_control"], can_approve=waiting["can_approve"])
        return device, token

    async def make_key(self, name: str, kind: str = "shortcut") -> Tuple[Dict[str, Any], str]:
        """At the PC (3.0): a key for a Shortcut on the phone (Siri, the share sheet) -> (device, key). Shown once;
        only its hash is kept; no remote control or approvals; Disconnect turns it off at once."""
        token = secrets.token_urlsafe(32)
        device = await self._create(kind, name or "Siri", _hash(token), can_control=False, can_approve=False)
        return device, token

    async def authorize_discord(self, user_id: str, name: str = "Discord") -> Dict[str, Any]:
        """At the PC: the paired Discord account may watch and control the PC (with approvals)."""
        existing = await self.find_discord(user_id)
        if existing is not None:
            await self.db.execute("UPDATE remote_devices SET expires_at = ?, revoked = 0 WHERE id = ?",
                                  (_ahead(DEVICE_DAYS), existing["id"]))
            return await self.get(existing["id"])
        return await self._create("discord", name, "discord:" + str(user_id), can_control=True, can_approve=True)

    async def _create(self, kind: str, name: str, token_hash: str, can_control: bool, can_approve: bool):
        device_id = new_id("dev")
        await self.db.execute(
            "INSERT INTO remote_devices (id, name, kind, token_hash, can_view, can_control, can_approve, created_at,"
            " last_seen, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (device_id, name[:60], kind, token_hash, 1, 1 if can_control else 0, 1 if can_approve else 0,
             now_iso(), now_iso(), _ahead(DEVICE_DAYS)))
        if self.audit is not None:
            await self.audit.record("remote.device_authorized", subject=name, detail={"kind": kind, "id": device_id})
        return await self.get(device_id)

    # -- who is this -----------------------------------------------------------------------------
    async def by_token(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        if not token:
            return None
        row = await self.db.fetch_one("SELECT * FROM remote_devices WHERE token_hash = ?", (_hash(token),))
        return await self._live(row)

    async def lookup(self, token: Optional[str]) -> Optional[Dict[str, Any]]:
        """by_token for every API request: remembered for a minute so the phone's many small
        requests don't each write to the database. Disconnecting forgets it at once."""
        if not token:
            return None
        key = _hash(token)
        seen = self._seen.get(key)
        if seen is not None and seen[1] > time.monotonic():
            return seen[0]
        device = await self.by_token(token)
        if len(self._seen) > 256:
            self._seen.clear()
        self._seen[key] = (device, time.monotonic() + 60)
        return device

    def _forget_seen(self) -> None:
        self._seen.clear()

    async def find_discord(self, user_id: str) -> Optional[Dict[str, Any]]:
        row = await self.db.fetch_one("SELECT * FROM remote_devices WHERE kind = 'discord' AND token_hash = ?",
                                      ("discord:" + str(user_id),))
        return await self._live(row, renew=False) if row else None

    async def _live(self, row, renew: bool = True) -> Optional[Dict[str, Any]]:
        if row is None or row["revoked"] or row["expires_at"] < now_iso():
            return None
        if renew:
            await self.db.execute("UPDATE remote_devices SET last_seen = ?, expires_at = ? WHERE id = ?",
                                  (now_iso(), _ahead(DEVICE_DAYS), row["id"]))
        return _public(row)

    async def get(self, device_id: str) -> Optional[Dict[str, Any]]:
        row = await self.db.fetch_one("SELECT * FROM remote_devices WHERE id = ?", (device_id,))
        return _public(row) if row else None

    async def list(self) -> List[Dict[str, Any]]:
        rows = await self.db.fetch_all("SELECT * FROM remote_devices WHERE revoked = 0 ORDER BY created_at DESC")
        return [_public(r) for r in rows if r["expires_at"] >= now_iso()]

    # -- what a device may do with the PC (2.0 stage 8: the Devices panel) -------------------------------
    async def set_remote(self, device_id: str, changes: Dict[str, bool], at_pc: bool) -> Dict[str, Any]:
        """Watch / control / approve for one device. Taking away works anywhere; giving only at the PC."""
        device = await self.get(device_id)
        if device is None:
            raise KeyError("There's no device with that id.")
        fields = {k: bool(v) for k, v in changes.items() if k in ("can_view", "can_control", "can_approve")}
        giving = [k for k, v in fields.items() if v and not device[k]]
        if giving and not at_pc:
            raise PermissionError("Giving a device more can only be done at the PC itself. "
                                  "Taking things away works from anywhere.")
        if fields.get("can_view") is False:              # can't control or approve what it can't see
            fields.update(can_control=False, can_approve=False)
        for key, value in fields.items():
            await self.db.execute(f"UPDATE remote_devices SET {key} = ? WHERE id = ?", (1 if value else 0, device_id))
        self._forget_seen()
        if fields and self.audit is not None:
            await self.audit.record("device.remote_changed", subject=device_id, detail=fields)
        return await self.get(device_id)

    async def rename(self, device_id: str, name: str) -> Dict[str, Any]:
        name = " ".join((name or "").split())[:60]
        if not name:
            raise ValueError("The new name is empty.")
        if await self.db.execute("UPDATE remote_devices SET name = ? WHERE id = ?", (name, device_id)) == 0:
            raise KeyError("There's no device with that id.")
        self._forget_seen()
        return await self.get(device_id)

    async def find(self, words: str) -> Optional[Dict[str, Any]]:
        """A device by id, name, or kind ("my phone", "discord", "the iPhone app")."""
        words = (words or "").strip().lower()
        if not words:
            return None
        listed = await self.list()
        for d in listed:
            if words in (d["id"].lower(), d["name"].lower()):
                return d
        bare = words.replace("my ", "").replace("the ", "").strip()
        for d in listed:
            if bare and (bare in d["name"].lower() or d["name"].lower() in bare):
                return d
        kinds = {"phone": ("phone", "iphone", "mobile", "ipad", "tablet", "app"), "discord": ("discord",)}
        for kind, said in kinds.items():
            if any(w in bare for w in said):
                matching = [d for d in listed if d["kind"] == kind]
                if len(matching) == 1:
                    return matching[0]
        return None

    # -- disconnecting -------------------------------------------------------------------------------
    async def revoke(self, device_id: str) -> bool:
        done = await self.db.execute("UPDATE remote_devices SET revoked = 1 WHERE id = ?", (device_id,)) > 0
        self._forget_seen()
        if done and self.audit is not None:
            await self.audit.record("remote.device_disconnected", subject=device_id)
        return done

    async def revoke_all(self) -> int:
        count = await self.db.execute("UPDATE remote_devices SET revoked = 1 WHERE revoked = 0")
        self._forget_seen()
        if self.audit is not None:
            await self.audit.record("remote.all_disconnected", subject="all", detail={"count": count})
        return count


def _public(row: Dict[str, Any]) -> Dict[str, Any]:
    return {"id": row["id"], "name": row["name"], "kind": row["kind"], "can_view": bool(row["can_view"]),
            "can_control": bool(row["can_control"]), "can_approve": bool(row["can_approve"]),
            "created_at": row["created_at"], "last_seen": row["last_seen"], "expires_at": row["expires_at"]}
