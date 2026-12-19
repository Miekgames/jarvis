"""Every API route needs the owner's session, except the few that check their own token.

Until 2.0 the 106 routes in personal_routes.py (notes, clipboard, file renaming, network
details...) checked nothing at all. This keeps any route from slipping through again.
"""
from __future__ import annotations

import importlib
import pkgutil

from fastapi.routing import APIRoute

import backend.api as api_package
from backend.api.deps import current_user

# Each of these checks its own credential (a pairing key, an OAuth state) or must work signed out.
EXEMPT = {
    ("POST", "/auth/login"), ("GET", "/health"), ("GET", "/boot"),
    ("POST", "/extension/pair"), ("POST", "/extension/request"), ("POST", "/extension/request/{request_id}"),
    ("GET", "/spotify/callback"),
    # JARVIS.exe has no session: only a program on this PC gets through (the next test, and test_wake_and_launch.py).
    ("POST", "/launcher/show"),
}


def _needs_session(dependant) -> bool:
    for dependency in dependant.dependencies:
        if dependency.call is current_user or _needs_session(dependency):
            return True
    return False


def test_every_route_needs_the_owners_session():
    unprotected = []
    for module_info in pkgutil.iter_modules(api_package.__path__):
        if not module_info.name.endswith("_routes"):
            continue
        module = importlib.import_module(f"backend.api.{module_info.name}")
        router = getattr(module, "router", None)
        if router is None:
            continue
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            for method in route.methods:
                if (method, route.path) in EXEMPT:
                    continue
                if not _needs_session(route.dependant):
                    unprotected.append(f"{module_info.name}: {method} {route.path}")
    assert unprotected == [], "\n".join(unprotected)


def test_the_one_request_of_the_exe_turns_everyone_else_away(monkeypatch):
    """Without the launcher's header, from another device or through a proxy: no, before anything happens."""
    from types import SimpleNamespace

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import launcher_routes

    shown = []

    async def show(source):
        shown.append(source)
        return {"shown": True}
    monkeypatch.setattr(launcher_routes, "_launcher", lambda: SimpleNamespace(show=show))
    app = FastAPI()
    app.include_router(launcher_routes.router, prefix="/api")
    header = {"X-JARVIS-Launcher": "1"}
    with TestClient(app, client=("127.0.0.1", 5000), base_url="http://127.0.0.1:8000") as pc:
        assert pc.post("/api/launcher/show", json={}).status_code == 403
        assert pc.post("/api/launcher/show", json={}, headers={**header, "X-Forwarded-For": "100.64.0.10"}).status_code == 403
        assert shown == []
        assert pc.post("/api/launcher/show", json={}, headers=header).status_code == 200
    with TestClient(app, client=("100.64.0.10", 5000), base_url="http://127.0.0.1:8000") as phone:
        assert phone.post("/api/launcher/show", json={}, headers=header).status_code == 403
    assert shown == ["exe"]
