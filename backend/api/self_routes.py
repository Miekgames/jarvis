"""JARVIS about itself, and its own updates -- the "JARVIS itself" panel (2026-12-09).

Everything that does something goes through the tool runner, as asking in chat does: the same
permission, device switch, Security Guardian and -- for publishing -- the owner's yes every time.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from ..services.self_release import ReleaseError
from .deps import current_user
from .device_guard import device_may

logger = logging.getLogger("jarvis.self_routes")
router = APIRouter()
_running: set = set()


def _service():
    service = container.get("self_release")
    if service is None:
        raise HTTPException(503, "JARVIS can't look at itself here.")
    return service


async def _tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")
    result = await orchestrator.registry.dispatch(name, arguments)
    if not result.ok:
        raise HTTPException(400, result.message or "That couldn't be done.")
    return {"data": result.data if isinstance(result.data, dict) else {}, "said": result.message}


@router.get("/how-it-works", tags=["self"])
async def how_it_works(user: Dict[str, Any] = Depends(current_user)):
    """The diagram's words, from how this copy is set up now. Nothing about the owner is in it."""
    from ..services.how_it_works import now

    return await now(container.services)


@router.get("/whats-new", tags=["self"])
async def whats_new(user: Dict[str, Any] = Depends(current_user)):
    """This version's new things, one short sentence each, for the tour."""
    from .. import __version__
    from ..services.whats_new import tour

    return await tour(_service().root, __version__, container.services)


class ModeRequest(BaseModel):
    on: bool


@router.post("/show-mode", tags=["self"])
async def show_mode(payload: ModeRequest, user: Dict[str, Any] = Depends(current_user)):
    """The button that says "I'm done showing"."""
    return await _tool("show_mode", {"on": payload.on})


@router.post("/study-mode", tags=["self"])
async def study_mode(payload: ModeRequest, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("study_mode", {"on": payload.on})


class ChristmasRequest(BaseModel):
    on: bool
    music: str = "ask"            # turned on from the button, it asks about music too


@router.post("/christmas-mode", tags=["self"])
async def christmas_mode(payload: ChristmasRequest, user: Dict[str, Any] = Depends(current_user)):
    """The top bar's "Christmas" button: the same tool as saying it."""
    return await _tool("christmas_mode", {"on": payload.on, "music": payload.music})


class FixRequest(BaseModel):
    word: str = ""


@router.get("/setup-check", tags=["self"])
async def setup_check(user: Dict[str, Any] = Depends(current_user)):
    """What works, what's off and what needs a look, checked now."""
    from ..services import setup_check as check

    return check.shown(await check.look(container.services))


@router.post("/setup-check/{item}/fix", tags=["self"])
async def setup_fix(item: str, payload: FixRequest, user: Dict[str, Any] = Depends(current_user)):
    from ..services import setup_check as check

    try:
        done = await check.fix(container.services, item, payload.word)
    except KeyError as exc:
        raise HTTPException(404, str(exc).strip("'\""))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {**done, "check": check.shown(await check.look(container.services))}


class UpdateRequest(BaseModel):
    version: str = ""
    notes: str = ""


class NotesRequest(BaseModel):
    text: str


@router.get("/self", tags=["self"])
async def about(user: Dict[str, Any] = Depends(current_user)):
    return await _service().facts()


@router.get("/self/github", tags=["self"])
async def github(fresh: bool = False, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _service().github(fresh=fresh)
    except ReleaseError as exc:
        raise HTTPException(404, str(exc))
    except Exception as exc:
        raise HTTPException(502, f"GitHub couldn't be reached: {type(exc).__name__}.")


@router.get("/self/update", tags=["self"])
async def update(user: Dict[str, Any] = Depends(current_user)):
    service = _service()
    state = await service.state()
    notes: Optional[str] = None
    if state.get("version"):
        try:
            notes = service.notes_path(state["version"]).read_text(encoding="utf-8")
        except OSError:
            notes = None
    check = await service.store.get("self_check", {}) if service.store is not None else {}
    return {"state": {k: v for k, v in state.items() if k != "conversation_id"}, "notes": notes,
            "busy": service.busy(), "checking": service.checking(), "check": check or {},
            "repo": service.slug(), "release_folder": str(service.repo()) if service.repo() else None,
            "next": await service.next_version() if service.repo() else None}


@router.post("/self/update/prepare", tags=["self"])
async def prepare(payload: UpdateRequest, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("prepare_update", {"version": payload.version, "notes": payload.notes})


@router.post("/self/update/publish", tags=["self"])
async def publish(payload: UpdateRequest, user: Dict[str, Any] = Depends(current_user)):
    """Asks the owner first (every screen shows the question), so it runs in the background: the
    panel follows it by its events, not by waiting on this request."""
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")

    async def run() -> None:
        try:
            result = await orchestrator.registry.dispatch("publish_update", {"version": payload.version})
            if not result.ok:
                logger.info("publish_update from the panel: %s", result.message)
            from ..core.events import bus

            bus.publish("self_release.said", {"text": result.message, "ok": result.ok}, source="self_release")
        except Exception:
            logger.exception("publishing from the panel failed")

    task = asyncio.ensure_future(run())
    _running.add(task)
    task.add_done_callback(_running.discard)
    return {"started": True}


@router.post("/self/update/stop", tags=["self"])
async def stop(user: Dict[str, Any] = Depends(current_user)):
    return await _tool("stop_update", {})


@router.put("/self/update/notes", tags=["self"], dependencies=[device_may("self_edit")])
async def save_notes(payload: NotesRequest, user: Dict[str, Any] = Depends(current_user)):
    """The owner's own words for the release notes, before it's published (not after)."""
    service = _service()
    state = await service.state()
    if not state.get("version") or state.get("stage") in ("publishing", "watching", "published"):
        raise HTTPException(409, "There's no update waiting for notes.")
    text = payload.text.strip()
    if len(text) < 10:
        raise HTTPException(400, "The notes are too short.")
    if len(text) > 60_000:
        raise HTTPException(400, "The notes are too long.")
    from ..services.self_release import _read, _write_like

    path = service.notes_path(state["version"])
    _write_like(path, text + "\n", _read(path))
    return {"saved": True}


@router.post("/self/check", tags=["self"])
async def check(user: Dict[str, Any] = Depends(current_user)):
    return await _tool("check_yourself", {})


# -- updating this copy from the download (2.1) ----------------------------------------------------------------
class AlertsRequest(BaseModel):
    on: bool


def _updater():
    service = container.get("jarvis_update")
    if service is None:
        raise HTTPException(503, "Looking for JARVIS updates isn't running.")
    return service


@router.get("/self/jarvis-update", tags=["self"])
async def jarvis_update(fresh: bool = False, user: Dict[str, Any] = Depends(current_user)):
    """This copy's version, the newest one on GitHub (public data, no sign-in), and whether it can update itself."""
    service = _updater()
    settings = await service.settings()
    state: Dict[str, Any] = {"current": service.current, "downloaded": service.downloaded,
                             "can_install": service.can_install(), "tell_me": settings["tell_me"],
                             "undo": (lambda last: {"version": last["from"], "from": last["version"],
                                                    "files": last["files"]} if last else None)(service.last_update()),
                             "latest": "", "newer": False, "release": None, "problem": ""}
    if fresh:
        from ..services.jarvis_update import UpdateError, unchecked_why

        try:
            result = await service.check(fresh=True)
        except UpdateError as exc:
            state["problem"] = str(exc)
        except Exception as exc:
            state["problem"] = f"GitHub couldn't be reached ({type(exc).__name__}). Try again later."
        else:
            release = result.get("release") or {}
            state.update(latest=result.get("latest", ""), newer=bool(result.get("newer")),
                         release={"version": release.get("version", ""), "page": release.get("page", ""),
                                  "published": release.get("published", ""), "size": release.get("size", 0),
                                  "notes": (release.get("notes") or "")[:1200],
                                  "checksum": bool(release.get("sha256")),
                                  "unchecked": "" if release.get("sha256") else unchecked_why(release)}
                         if release else None)
    return state


@router.get("/self/jarvis-update/at-start", tags=["self"])
async def jarvis_update_at_start(user: Dict[str, Any] = Depends(current_user)):
    """When a screen opens (3.0): "This JARVIS is an older version -- want to update?" if a newer one is out.
    Offline or GitHub busy: nothing is shown, rather than a card that's wrong."""
    try:
        return await _updater().at_start()
    except HTTPException:
        raise
    except Exception as exc:
        logger.info("couldn't look for a newer JARVIS at start: %s", exc)
        return {"show": False, "problem": f"GitHub couldn't be reached ({type(exc).__name__})."}


@router.post("/self/jarvis-update/undo", tags=["self"], dependencies=[device_may("self_edit")])
async def jarvis_update_undo(user: Dict[str, Any] = Depends(current_user)):
    """The same as saying "undo the last update": it asks the owner first, on every screen (2.1.1)."""
    why = _updater().can_undo()
    if why:
        raise HTTPException(409, why)
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")

    async def run() -> None:
        try:
            result = await orchestrator.registry.dispatch("undo_jarvis_update", {})
            from ..core.events import bus

            bus.publish("self_release.said", {"text": result.message, "ok": result.ok}, source="jarvis_update")
        except Exception:
            logger.exception("undoing the JARVIS update from the panel failed")

    task = asyncio.ensure_future(run())
    _running.add(task)
    task.add_done_callback(_running.discard)
    return {"started": True, "said": "I've asked you to confirm undoing the update -- answer on the card."}


@router.put("/self/jarvis-update/alerts", tags=["self"])
async def jarvis_update_alerts(payload: AlertsRequest, user: Dict[str, Any] = Depends(current_user)):
    return await _tool("jarvis_update_alerts", {"on": payload.on})


@router.post("/self/jarvis-update/install", tags=["self"], dependencies=[device_may("self_edit")])
async def jarvis_update_install(user: Dict[str, Any] = Depends(current_user)):
    """The same as saying "update JARVIS": it asks the owner first, on every screen, so this only starts it."""
    why = _updater().can_install()
    if why:
        raise HTTPException(409, why)
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(503, "JARVIS isn't ready yet.")

    async def run() -> None:
        try:
            result = await orchestrator.registry.dispatch("update_jarvis", {})
            from ..core.events import bus

            bus.publish("self_release.said", {"text": result.message, "ok": result.ok}, source="jarvis_update")
        except Exception:
            logger.exception("updating JARVIS from the panel failed")

    task = asyncio.ensure_future(run())
    _running.add(task)
    task.add_done_callback(_running.discard)
    return {"started": True, "said": "I've asked you to confirm the update -- answer on the card."}


# -- the problem report (2.1): read it here first, then save it to the desktop ------------------------------
@router.get("/self/problem-report", tags=["self"])
async def problem_report_preview(user: Dict[str, Any] = Depends(current_user)):
    """The report as it would be saved, already scrubbed. Nothing is written, and nothing is sent anywhere."""
    report = container.get("problem_report")
    if report is None:
        raise HTTPException(503, "Problem reports aren't available here.")
    text = await report.build()
    return {"text": text, "lines": text.count("\n") + 1}


@router.post("/self/problem-report", tags=["self"])
async def problem_report_save(user: Dict[str, Any] = Depends(current_user)):
    """The same as saying "make a problem report": the tool, its permission and its audit entry."""
    return await _tool("problem_report", {})
