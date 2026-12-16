"""Notifications on the phone: encrypted the way the standard says, signed so the
push service accepts them, and a device that's gone is forgotten."""
from __future__ import annotations

import json

import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from backend.integrations.web_push import WebPush, b64url, encrypt, unb64url


def test_the_encryption_matches_the_standards_own_example():
    """RFC 8291, section 5: byte for byte."""
    sender = ec.derive_private_key(int.from_bytes(unb64url("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"),
                                   ec.SECP256R1())
    body = encrypt(b"When I grow up, I want to be a watermelon",
                   "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
                   "BTBZMqHH6r4Tts7J_aSIgg", salt=unb64url("DGv6ra1nlYgDCS1FRnbzlw"), server_key=sender)
    assert b64url(body) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3"
        "jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")


class _Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value):
        self.values[key] = value


def _browser():
    """A browser's push subscription: its key pair and auth secret."""
    from cryptography.hazmat.primitives import serialization

    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return {"endpoint": "https://push.example.com/send/abc", "keys": {"p256dh": b64url(public), "auth": b64url(b"0123456789abcdef")}}


async def test_a_push_is_signed_so_the_push_service_takes_it_and_a_gone_device_is_dropped():
    seen = []

    def push_service(request: httpx.Request):
        seen.append(request)
        return httpx.Response(201 if len(seen) == 1 else 410)

    push = WebPush(_Store(), http=httpx.AsyncClient(transport=httpx.MockTransport(push_service)))
    await push.subscribe(_browser(), "iPhone")
    assert (await push.send("Rest's up", "Next set of Chest Press.", urgent=True)) == {"sent": 1, "gone": 0, "failed": 0}

    request = seen[0]
    assert request.headers["Content-Encoding"] == "aes128gcm" and request.headers["Urgency"] == "high"
    scheme, _, rest = request.headers["Authorization"].partition(" ")
    token = rest.split(",")[0].split("=", 1)[1]
    key = rest.split("k=")[1]
    assert scheme == "vapid" and key == await push.public_key()
    header, claims, signature = token.split(".")
    assert json.loads(unb64url(claims))["aud"] == "https://push.example.com"
    raw = unb64url(signature)
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64url(key))
    public.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                  f"{header}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))       # raises if forged

    assert (await push.send("again")) == {"sent": 0, "gone": 1, "failed": 0}
    assert await push.devices() == [], "a device the push service says is gone is forgotten"


@pytest.mark.windows                    # kept with Windows' own encryption (DPAPI)
async def test_jarvis_keeps_one_key_sealed():
    store = _Store()
    first = await WebPush(store).public_key()
    assert await WebPush(store).public_key() == first, "the same key after a restart"
    assert "PRIVATE KEY" not in json.dumps(store.values), "never stored in the clear"


async def test_a_delivered_notification_goes_to_the_phone(db, settings_store):
    import asyncio

    from backend.core.notifications import NotificationService

    sent = []

    async def to_phone(record):
        sent.append(record["title"])

    notes = NotificationService(db, settings_store)
    notes.push = to_phone
    await notes.create("Rest's up", "Next set.", "high", source="workout")
    await asyncio.sleep(0.05)
    assert sent == ["Rest's up"]
