"""Notifications on the owner's phone (and any other browser they turn them on in).

The JARVIS app on the phone's home screen subscribes once ("Turn on
notifications on this phone"). After that, JARVIS's notifications -- reminders,
"Rest's up", "JARVIS answered" -- arrive on the phone even with the app closed.

Standard Web Push, written out here rather than adding packages:
  - RFC 8292 (VAPID): JARVIS signs each push with its own key, made once and
    sealed with Windows' encryption like the other secrets.
  - RFC 8291 / RFC 8188 (aes128gcm): each message is encrypted for that one
    browser; the push service (Apple's, Google's) can't read it.

Needs the app opened over https (Tailscale's address), and on an iPhone the
app added to the home screen: that's where iOS allows web notifications.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import struct
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

logger = logging.getLogger("jarvis.push")

# Who the push services can contact about these pushes (RFC 8292 asks for one).
CONTACT = "https://github.com/Miekgames/jarvis"
TTL_S = 24 * 3600


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def unb64url(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:length]


def encrypt(payload: bytes, p256dh: str, auth: str, salt: Optional[bytes] = None,
            server_key: Any = None) -> bytes:
    """The message encrypted for one browser (RFC 8291, aes128gcm)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    ua_public = unb64url(p256dh)
    auth_secret = unb64url(auth)
    server_key = server_key or ec.generate_private_key(ec.SECP256R1())
    as_public = server_key.public_key().public_bytes(serialization.Encoding.X962,
                                                     serialization.PublicFormat.UncompressedPoint)
    browser = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    shared = server_key.exchange(ec.ECDH(), browser)
    prk_key = hmac.new(auth_secret, shared, hashlib.sha256).digest()
    ikm = _hkdf_expand(prk_key, b"WebPush: info\x00" + ua_public + as_public, 32)
    salt = salt or os.urandom(16)
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    cek = _hkdf_expand(prk, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf_expand(prk, b"Content-Encoding: nonce\x00", 12)
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)      # one record: delimiter 2
    return salt + struct.pack(">I", 4096) + bytes([len(as_public)]) + as_public + body


class WebPush:
    def __init__(self, settings_store: Any, http: Any = None):
        self.store = settings_store
        self._http = http
        self._key = None

    # -- JARVIS's own key ---------------------------------------------------------------
    async def _config(self) -> Dict[str, Any]:
        return dict(await self.store.get("web_push", {}) or {})

    async def _private_key(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        from ..core.secrets import seal, unseal

        if self._key is not None:
            return self._key
        config = await self._config()
        if config.get("key"):
            self._key = serialization.load_pem_private_key(unseal(config["key"]).encode(), password=None)
        else:
            self._key = ec.generate_private_key(ec.SECP256R1())
            pem = self._key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                          serialization.NoEncryption()).decode()
            config["key"] = seal(pem)
            await self.store.set("web_push", config)
        return self._key

    async def public_key(self) -> str:
        """What a browser subscribes with (the applicationServerKey)."""
        from cryptography.hazmat.primitives import serialization

        key = await self._private_key()
        return b64url(key.public_key().public_bytes(serialization.Encoding.X962,
                                                    serialization.PublicFormat.UncompressedPoint))

    async def _vapid(self, endpoint: str) -> str:
        """The signed "it's really JARVIS" header for one push service (RFC 8292)."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        key = await self._private_key()
        origin = "{0.scheme}://{0.netloc}".format(urlparse(endpoint))
        header = b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
        claims = b64url(json.dumps({"aud": origin, "exp": int(time.time()) + 12 * 3600, "sub": CONTACT},
                                   separators=(",", ":")).encode())
        signing = f"{header}.{claims}".encode()
        r, s = decode_dss_signature(key.sign(signing, ec.ECDSA(hashes.SHA256())))
        token = f"{header}.{claims}.{b64url(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
        return f"vapid t={token}, k={await self.public_key()}"

    # -- the devices --------------------------------------------------------------------
    async def devices(self) -> List[Dict[str, Any]]:
        return list((await self._config()).get("devices") or [])

    async def subscribe(self, subscription: Dict[str, Any], label: str = "") -> Dict[str, Any]:
        endpoint = str(subscription.get("endpoint") or "")
        keys = subscription.get("keys") or {}
        if not endpoint.startswith("https://") or not keys.get("p256dh") or not keys.get("auth"):
            raise ValueError("That isn't a browser push subscription.")
        config = await self._config()
        devices = [d for d in config.get("devices") or [] if d.get("endpoint") != endpoint]
        device = {"endpoint": endpoint, "p256dh": keys["p256dh"], "auth": keys["auth"],
                  "label": (label or "a browser")[:60], "added": int(time.time())}
        config["devices"] = devices + [device]
        await self.store.set("web_push", config)
        return device

    async def unsubscribe(self, endpoint: str) -> bool:
        config = await self._config()
        before = config.get("devices") or []
        config["devices"] = [d for d in before if d.get("endpoint") != endpoint]
        await self.store.set("web_push", config)
        return len(config["devices"]) != len(before)

    # -- sending ------------------------------------------------------------------------
    def _client(self):
        if self._http is None:
            import httpx

            self._http = httpx.AsyncClient(timeout=15.0)
        return self._http

    async def send(self, title: str, body: str = "", url: str = "/", urgent: bool = False) -> Dict[str, int]:
        """To every device that turned it on. Devices the push service says are gone are forgotten."""
        devices = await self.devices()
        sent, gone, failed = 0, [], 0
        payload = json.dumps({"title": title[:120], "body": (body or "")[:400], "url": url},
                             ensure_ascii=False).encode("utf-8")
        for device in devices:
            try:
                response = await self._client().post(
                    device["endpoint"], content=encrypt(payload, device["p256dh"], device["auth"]),
                    headers={"Authorization": await self._vapid(device["endpoint"]), "TTL": str(TTL_S),
                             "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream",
                             "Urgency": "high" if urgent else "normal"})
            except Exception as exc:
                failed += 1
                logger.info("push to %s didn't go: %s", device.get("label"), exc)
                continue
            if response.status_code in (200, 201, 202):
                sent += 1
            elif response.status_code in (404, 410):
                gone.append(device["endpoint"])
            else:
                failed += 1
                logger.info("push to %s refused: %s %s", device.get("label"), response.status_code,
                            response.text[:160])
        for endpoint in gone:
            await self.unsubscribe(endpoint)
        return {"sent": sent, "gone": len(gone), "failed": failed}
