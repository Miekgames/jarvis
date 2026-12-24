"""Tuya's cloud (the "OpenAPI" at iot.tuya.com): what Smart Life, Tuya Smart and most own-brand Wi-Fi plugs
(Aoycocr, Gosund, Teckin, Treatlife, ...) are run through.

The owner makes a free cloud project on iot.tuya.com themselves, links their Smart Life app to it, and gives
JARVIS the project's Access ID and Access Secret (sealed on this PC, core/secrets.py). JARVIS signs each request
with them (HMAC-SHA256, Tuya's "new" signing: the method, the body's SHA-256 and the path are part of what's
signed) and asks only for the owner's own devices, their switches, and to turn them on or off.

No library beyond httpx; nothing about the owner is sent besides what the requests need.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlencode

# The data centre must be the one the cloud project was made in (it matches the Smart Life app's region).
REGIONS: Dict[str, Tuple[str, str]] = {
    "us": ("Western America", "https://openapi.tuyaus.com"),
    "us-e": ("Eastern America", "https://openapi-ueaz.tuyaus.com"),
    "eu": ("Central Europe", "https://openapi.tuyaeu.com"),
    "eu-w": ("Western Europe", "https://openapi-weaz.tuyaeu.com"),
    "in": ("India", "https://openapi.tuyain.com"),
    "cn": ("China", "https://openapi.tuyacn.com"),
}
EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
# Tuya device categories that are something you switch: socket, power strip, switch, light, fan, heater ...
SWITCHED = {"cz": "plug", "pc": "power strip", "kg": "switch", "dj": "light", "dd": "light strip", "fs": "fan",
            "qn": "heater", "xdd": "ceiling light", "tgq": "dimmer", "tgkg": "dimmer switch", "fsd": "fan light",
            "dlq": "breaker", "wk": "thermostat"}


class TuyaError(RuntimeError):
    def __init__(self, message: str, code: Any = None) -> None:
        super().__init__(message)
        self.code = code


def string_to_sign(method: str, path: str, query: Optional[Dict[str, Any]] = None, body: str = "") -> str:
    """Method, the body's SHA-256, the (empty) signed headers, and the path with its query sorted by key."""
    url = path
    if query:
        url += "?" + "&".join(f"{k}={query[k]}" for k in sorted(query))
    digest = hashlib.sha256(body.encode("utf-8")).hexdigest() if body else EMPTY_SHA256
    return f"{method.upper()}\n{digest}\n\n{url}"


def sign(client_id: str, secret: str, t: str, nonce: str, to_sign: str, access_token: str = "") -> str:
    message = client_id + access_token + t + nonce + to_sign
    return hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest().upper()


def _said(reply: Dict[str, Any]) -> str:
    """Tuya's error, in words the owner can act on."""
    code, msg = reply.get("code"), str(reply.get("msg") or "").strip()
    low = msg.lower()
    if code in (1004,) or "sign invalid" in low:
        return "Tuya says the Access Secret doesn't match the Access ID."
    if code in (1005, 2009) or "clientid invalid" in low or "client id invalid" in low:
        return "Tuya doesn't know that Access ID in this data centre: check both, and the data centre."
    if "expired" in low or code in (28841002, 28841105):
        return ("Tuya says the cloud project's free plan has run out: extend it on iot.tuya.com (Cloud → "
                "Cloud Services → IoT Core), then try again.")
    if code in (1106,) or "permission deny" in low or "no permission" in low:
        return ("Tuya refused: the cloud project can't see that. Make sure the Smart Life app account is "
                "linked to the project (Devices → Link App Account).")
    if code in (2008,) or "offline" in low:
        return "The plug is offline: it's unplugged, or off the Wi-Fi."
    return f"Tuya said: {msg or 'no reason given'}" + (f" (code {code})." if code is not None else ".")


class TuyaCloud:
    def __init__(self, client_id: str, secret: str, region: str = "us", http: Any = None,
                 clock: Callable[[], float] = time.time) -> None:
        if region not in REGIONS:
            raise TuyaError("That isn't one of Tuya's data centres.")
        self.client_id, self.secret, self.region = client_id, secret, region
        self.base = REGIONS[region][1]
        self._http = http
        self.clock = clock
        self._token = ""
        self._until = 0.0

    def http(self) -> Any:
        if self._http is None:
            import httpx

            self._http = httpx.AsyncClient(timeout=12.0)
        return self._http

    async def close(self) -> None:
        if self._http is not None and hasattr(self._http, "aclose"):
            await self._http.aclose()

    async def _send(self, method: str, path: str, query: Optional[Dict[str, Any]] = None,
                    payload: Optional[Dict[str, Any]] = None, token: bool = True, again: bool = True) -> Any:
        body = json.dumps(payload, separators=(",", ":")) if payload is not None else ""
        access = await self.token() if token else ""
        t, nonce = str(int(self.clock() * 1000)), uuid.uuid4().hex
        headers = {"client_id": self.client_id, "t": t, "nonce": nonce, "sign_method": "HMAC-SHA256",
                   "sign": sign(self.client_id, self.secret, t, nonce, string_to_sign(method, path, query, body), access)}
        if access:
            headers["access_token"] = access
        if body:
            headers["Content-Type"] = "application/json"
        url = self.base + path + ("?" + urlencode(sorted(query.items())) if query else "")
        try:
            response = await self.http().request(method, url, headers=headers, content=body or None)
        except Exception as exc:
            raise TuyaError(f"I couldn't reach Tuya ({type(exc).__name__}). Is the internet up?") from exc
        try:
            reply = response.json()
        except ValueError:
            raise TuyaError(f"Tuya answered in a way I can't read ({response.status_code}).")
        if not reply.get("success"):
            if token and again and reply.get("code") in (1010, 1011):   # the token ran out early: once more, fresh
                self._token, self._until = "", 0.0
                return await self._send(method, path, query, payload, token=True, again=False)
            raise TuyaError(_said(reply), reply.get("code"))
        return reply.get("result")

    async def token(self) -> str:
        if self._token and self.clock() < self._until:
            return self._token
        result = await self._send("GET", "/v1.0/token", {"grant_type": 1}, token=False) or {}
        self._token = str(result.get("access_token") or "")
        if not self._token:
            raise TuyaError("Tuya didn't hand over a sign-in token.")
        self._until = self.clock() + max(60, int(result.get("expire_time") or 7200) - 120)
        return self._token

    # -- the owner's devices -----------------------------------------------------------------------------------
    async def devices(self) -> List[Dict[str, Any]]:
        """Every device in the Smart Life account(s) linked to the cloud project."""
        rows: List[Dict[str, Any]] = []
        try:
            key, more = "", True
            while more and len(rows) < 500:
                query: Dict[str, Any] = {"size": 100}
                if key:
                    query["last_row_key"] = key
                result = await self._send("GET", "/v1.0/iot-01/associated-users/devices", query) or {}
                rows += list(result.get("devices") or [])
                key, more = str(result.get("last_row_key") or ""), bool(result.get("has_more")) and bool(result.get("last_row_key"))
        except TuyaError as first:
            if first.code not in (1106, 1108, 1109, 28841101, None) and "permission" not in str(first).lower():
                raise
            result = await self._send("GET", "/v2.0/cloud/thing/device", {"page_size": 20})
            rows = list(result if isinstance(result, list) else (result or {}).get("list") or [])
        seen, out = set(), []
        for row in rows:
            device_id = str(row.get("id") or row.get("device_id") or "")
            if not device_id or device_id in seen:
                continue
            seen.add(device_id)
            category = str(row.get("category") or "")
            out.append({"id": device_id, "name": str(row.get("name") or row.get("customName") or "Plug").strip(),
                        "category": category, "kind": SWITCHED.get(category, "device"),
                        "online": bool(row.get("online", row.get("isOnline", True)))})
        return out

    async def status(self, device_id: str) -> List[Dict[str, Any]]:
        return list(await self._send("GET", f"/v1.0/devices/{device_id}/status") or [])

    async def specifications(self, device_id: str) -> Dict[str, Any]:
        """What each reading means: its unit and how many decimal places ("scale")."""
        return dict(await self._send("GET", f"/v1.0/devices/{device_id}/specifications") or {})

    async def command(self, device_id: str, code: str, value: Any) -> bool:
        result = await self._send("POST", f"/v1.0/devices/{device_id}/commands",
                                  payload={"commands": [{"code": code, "value": value}]})
        return bool(result)


def switch_code(status: List[Dict[str, Any]]) -> Optional[str]:
    """The on/off one: switch_1, else switch, else switch_led, else any switch that's true or false."""
    codes = {str(s.get("code")): s.get("value") for s in status}
    for code in ("switch_1", "switch", "switch_led", "switch_on"):
        if isinstance(codes.get(code), bool):
            return code
    return next((c for c, v in codes.items() if c.startswith("switch") and isinstance(v, bool)), None)


__all__ = ["TuyaCloud", "TuyaError", "REGIONS", "SWITCHED", "string_to_sign", "sign", "switch_code"]
