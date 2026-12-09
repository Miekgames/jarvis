"""Directions on the phone (2.0.2): what the phone needs for GPS -- an https address -- and the next step to it.

Tailscale is never really asked here: its answers are made up.
"""
from __future__ import annotations

import json

from backend.remote import phone_https


def _tailscale(monkeypatch, status, served=""):
    """Pretend Tailscale answers `status --json` with `status`, and `serve status` with `served`."""
    asked = []

    def ask(exe, *args, timeout=10.0):
        asked.append(args)
        if args[:2] == ("status", "--json"):
            return json.dumps(status)
        if args[:2] == ("serve", "status"):
            return served
        return ""

    monkeypatch.setattr(phone_https, "_ask", ask)
    phone_https.forget()
    return asked


def test_each_next_step_toward_an_https_address(monkeypatch):
    assert phone_https.read_status("")["next"] == "install"

    _tailscale(monkeypatch, {"BackendState": "Stopped"})
    assert phone_https.read_status("ts.exe")["next"] == "connect"

    _tailscale(monkeypatch, {"BackendState": "Running", "CertDomains": None})
    state = phone_https.read_status("ts.exe")
    assert (state["running"], state["certs"], state["next"]) == (True, False, "certs")

    _tailscale(monkeypatch, {"BackendState": "Running", "CertDomains": ["pc-test-01.example-tailnet.ts.net"]},
               served="No serve config")
    assert phone_https.read_status("ts.exe")["next"] == "serve"

    _tailscale(monkeypatch, {"BackendState": "Running", "CertDomains": ["pc-test-01.example-tailnet.ts.net"]},
               served="https://pc-test-01.example-tailnet.ts.net (tailnet only)\n|-- / proxy http://127.0.0.1:8000\n")
    state = phone_https.read_status("ts.exe")
    assert state["next"] == "open"
    assert state["url"] == "https://pc-test-01.example-tailnet.ts.net"


async def test_the_answer_is_kept_briefly_and_forgotten_when_serving_changes(monkeypatch):
    asked = _tailscale(monkeypatch, {"BackendState": "Running", "CertDomains": ["a.ts.net"]}, served="")
    monkeypatch.setattr(phone_https, "tailscale_exe", lambda: "ts.exe")
    first = await phone_https.status()
    again = await phone_https.status()
    assert first == again and first["next"] == "serve"
    assert len([a for a in asked if a[0] == "status"]) == 1          # kept, not asked twice
    await phone_https.status(fresh=True)
    assert len([a for a in asked if a[0] == "status"]) == 2
    phone_https.forget()
    await phone_https.status()
    assert len([a for a in asked if a[0] == "status"]) == 3


def test_setting_it_up_is_refused_with_the_reason_or_points_at_the_address(monkeypatch):
    from backend.ai.tools import system_extra_tools as tools

    monkeypatch.setattr(tools, "_tailscale", lambda: "ts.exe")
    _tailscale(monkeypatch, {"BackendState": "Running", "CertDomains": []})
    refused = tools._https_ready()
    assert not refused.ok and "HTTPS Certificates" in refused.message

    _tailscale(monkeypatch, {"BackendState": "Running", "CertDomains": ["a.ts.net"]}, served="")
    assert tools._https_ready() == {}                                 # possible: go on and ask

    _tailscale(monkeypatch, {"BackendState": "Running", "CertDomains": ["a.ts.net"]},
               served="https://a.ts.net (tailnet only)")
    done = tools._https_ready()
    assert done.ok and "https://a.ts.net" in done.message and "GPS" in done.message


def test_a_request_through_tailscale_serve_is_not_treated_as_at_the_pc():
    """tailscale serve hands JARVIS the phone's requests from 127.0.0.1: the proxy headers keep the
    phone a phone (its device switches still apply)."""
    from types import SimpleNamespace

    from backend.api.security_routes import at_the_pc

    def request(headers):
        return SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers=headers)

    assert at_the_pc(request({})) is True
    assert at_the_pc(request({"x-forwarded-for": "100.64.0.10"})) is False
    assert at_the_pc(request({"tailscale-user-login": "someone@example.com"})) is False
