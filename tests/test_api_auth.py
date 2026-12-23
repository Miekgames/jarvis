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
    # 3.0: a Siri shortcut and a home screen widget carry a phone key (X-Jarvis-Device), not a session; each route
    # refuses with 401 unless that key is on (tests/test_share_and_siri.py, tests/test_phone_widget.py).
    ("POST", "/phone/ask"), ("GET", "/phone/widget"),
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
