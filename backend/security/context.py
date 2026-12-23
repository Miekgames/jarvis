"""What the Guardian knows about the request being handled right now.

Every action JARVIS takes is judged against what the owner actually asked. The
request, where it came from, and whether anything read along the way (a web
page, an email) tried to give orders, travel with the turn as context
variables, so a check deep inside the tool runner can see them without every
caller passing them along.

  begin(message, source)  the orchestrator, at the start of a turn
  taint(why)              the screener, when a tool's result tries to instruct the model
  set_origin(local=...)   the chat route: typed on the PC itself, or from another device
"""
from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Dict, Iterator, Optional

_REQUEST: "ContextVar[Optional[Dict[str, Any]]]" = ContextVar("jarvis_security_request", default=None)
_ORIGIN: "ContextVar[Dict[str, Any]]" = ContextVar("jarvis_security_origin", default={})

# Sources that are the PC itself: the wake word hears the room the PC is in.
LOCAL_SOURCES = frozenset({"wake_word"})


def set_origin(local: bool, device: str = "", authorized: Optional[Dict[str, Any]] = None,
               screen: str = "") -> None:
    """Where the request physically came from (set by the route that received it), and -- for
    another device -- what that device was authorized to do with the PC (remote/devices.py).
    `screen` is the JARVIS screen (one browser tab) that sent it, when one did (3.0)."""
    _ORIGIN.set({"local": bool(local), "device": device, "authorized": authorized or {},
                 "screen": clean_screen(screen)})


# 3.0 (the owner, 2026-12-23: camera mode "only on the screen that asked"; "each [screen] that everyone has should
# always be separate"): every screen makes up its own id and sends it with what it asks (X-Jarvis-Screen).
_SCREEN = re.compile(r"^[A-Za-z0-9_-]{6,64}$")


def clean_screen(value: Any) -> str:
    """A screen id as a screen sent it, or "" if it isn't one."""
    text = str(value or "").strip()
    return text if _SCREEN.match(text) else ""


def screen() -> str:
    """The screen the request in hand came from, or "" (voice, Discord, a text, a schedule)."""
    request = _REQUEST.get()
    if request is not None and request.get("screen"):
        return request["screen"]
    return (_ORIGIN.get() or {}).get("screen", "")


def may(permission: str) -> bool:
    """Whether this request may use the PC this way: at the PC itself, always; from another
    device, only if that device was authorized for it ("view", "control" or "approve")."""
    if is_local():
        return True
    request = _REQUEST.get()
    authorized = (request or {}).get("authorized") or (_ORIGIN.get() or {}).get("authorized") or {}
    return bool(authorized.get(f"can_{permission}"))


def begin(message: str, source: str = "text", conversation_id: Optional[str] = None) -> Dict[str, Any]:
    origin = _ORIGIN.get() or {}
    request = {
        "message": message or "",
        "source": source or "text",
        "conversation_id": conversation_id,
        "local": bool(origin.get("local")) or source in LOCAL_SOURCES,
        "device": origin.get("device", ""),
        "device_key": origin.get("device_key", ""),
        "screen": origin.get("screen", ""),
        "authorized": origin.get("authorized") or {},
        "tainted": [],
        "ran": [],                      # (tool, ok) for every tool that ran for this request
    }
    _REQUEST.set(request)
    return request


def note_ran(tool: str, ok: bool) -> None:
    """A tool ran for the request in hand (registry.dispatch, after running it)."""
    request = _REQUEST.get()
    if request is not None:
        request.setdefault("ran", []).append((tool, bool(ok)))


def ran_ok() -> list:
    """The tools that ran and worked for the request in hand, in order."""
    request = _REQUEST.get()
    return [tool for tool, ok in (request or {}).get("ran", []) if ok]


def current() -> Optional[Dict[str, Any]]:
    return _REQUEST.get()


def taint(why: str) -> None:
    """Something read during this request tried to give orders: what follows is suspect."""
    request = _REQUEST.get()
    if request is not None and why not in request["tainted"]:
        request["tainted"].append(why)


def is_local() -> bool:
    request = _REQUEST.get()
    if request is not None:
        return bool(request.get("local"))
    return bool((_ORIGIN.get() or {}).get("local"))


def origin() -> Dict[str, Any]:
    """Where the request in hand came from: the turn's own record if one has begun, else the route's."""
    request = _REQUEST.get()
    return request if request is not None else (_ORIGIN.get() or {})


def device_key() -> Optional[str]:
    """Whose device switches apply right now (security/device_permissions.py), or None for none."""
    from .device_permissions import device_of

    return device_of(origin())


@contextmanager
def acting_for(key: Optional[str]) -> Iterator[None]:
    """Run saved work as the device that set it up: a background task, schedule or automation a
    phone started keeps that phone's limits when it runs later. No key: nothing changes."""
    if not key:
        yield
        return
    origin_token = _ORIGIN.set({"local": False, "device": "saved", "device_key": key, "authorized": {}})
    request_token = _REQUEST.set(None)
    try:
        yield
    finally:
        _REQUEST.reset(request_token)
        _ORIGIN.reset(origin_token)
