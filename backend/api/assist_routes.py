"""Routes for the assistant layer: the Chrome extension, the API hub, screen
watching, the picture index, and the knowledge graph."""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .device_guard import device_may
from ..container import container
from ..integrations.browser_extension import origin_ok
from .deps import current_user

router = APIRouter()


def _need(name: str):
    service = container.get(name)
    if service is None:
        raise HTTPException(status_code=503, detail=f"{name} isn't available.")
    return service


# -- JARVIS's own browser -----------------------------------------------------
class BrowserGo(BaseModel):
    go: str = Field("", max_length=2000)    # a website, a search, or nothing for its start page


async def _own_browser_state() -> Dict[str, Any]:
    browser = _need("own_browser")
    ready = browser.available()
    permissions = container.get("permissions")
    state: Dict[str, Any] = {"open": False}
    if ready["ok"]:
        try:
            state = await asyncio.wait_for(browser.status(), timeout=8)
        except asyncio.TimeoutError:
            state = {"open": True, "busy": True}    # in the middle of loading a page
        except Exception:
            state = {"open": False}
    return {"available": bool(ready["ok"]), "reason": ready.get("reason", ""),
            "allowed": permissions is None or permissions.allowed("browser.own"), **state}


async def _own_browser_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Through the tool runner, as saying it does: permissions, device switches, the web filter,
    fake-site warnings and the audit log."""
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(status_code=503, detail="JARVIS isn't ready yet.")
    result = await orchestrator.registry.dispatch(name, arguments)
    if not result.ok:
        raise HTTPException(status_code=400, detail=result.message or "That couldn't be done.")
    return {**await _own_browser_state(), "said": result.message}


@router.get("/own-browser", tags=["browser"])
async def own_browser_status(user: Dict[str, Any] = Depends(current_user)):
    return await _own_browser_state()


@router.post("/own-browser/open", tags=["browser"])
async def own_browser_open(body: BrowserGo, user: Dict[str, Any] = Depends(current_user)):
    from ..integrations.own_browser import address_of

    go = " ".join(body.go.split())
    arguments = {} if not go else ({"address": go} if address_of(go) else {"search": go})
    return await _own_browser_tool("browser_open", arguments)


@router.post("/own-browser/back", tags=["browser"])
async def own_browser_back(user: Dict[str, Any] = Depends(current_user)):
    return await _own_browser_tool("browser_back", {})


@router.post("/own-browser/close", tags=["browser"])
async def own_browser_close(user: Dict[str, Any] = Depends(current_user)):
    return await _own_browser_tool("browser_close", {})


# -- the Chrome extension ----------------------------------------------------
class Pairing(BaseModel):
    code: str
    name: str = ""


@router.get("/extension", tags=["extension"])
async def extension_status(user: Dict[str, Any] = Depends(current_user)):
    return _need("browser_extension").status()


@router.post("/extension/code", tags=["extension"])
async def extension_code(user: Dict[str, Any] = Depends(current_user)):
    """A pairing code to type into the extension (shown in JARVIS, never sent to it)."""
    return {"code": _need("browser_extension").start_pairing(), "seconds": 300}


@router.post("/extension/pair", tags=["extension"])
async def extension_pair(body: Pairing, request: Request):
    """Called by the extension itself: the code for a token. Only from an extension origin."""
    extension = _need("browser_extension")
    try:
        token = extension.pair(body.code, request.headers.get("origin"), body.name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    audit = container.get("audit")
    if audit is not None:
        await audit.record("extension.paired", subject=body.name or "browser extension")
    return {"token": token}


class PairAsk(BaseModel):
    name: str = ""


@router.post("/extension/request", tags=["extension"])
async def extension_request(body: PairAsk, request: Request):
    """Called by a freshly loaded extension: ask the owner, on JARVIS's screen, to let it connect."""
    import asyncio

    from ..core.permissions import Risk

    extension = _need("browser_extension")
    origin = request.headers.get("origin")
    try:
        asked = extension.ask_to_pair(origin, body.name)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    if asked["new"]:
        confirmations = _need("confirmations")

        async def ask_owner():
            approved = await confirmations.request(
                tool="pair_chrome_extension",
                summary=(f"Let the JARVIS extension in {asked['name']} connect ({origin})? When you ask JARVIS, "
                         "it can then read your current tab, selection, open tabs, bookmarks, history and "
                         "downloads, and open tabs and add bookmarks; it also has the addresses of sites you "
                         "open checked for fakes."),
                risk=Risk.HIGH, always=True, timeout=300)
            extension.decide(asked["request_id"], approved)
            audit = container.get("audit")
            if audit is not None:
                await audit.record("extension.pair_request", subject=origin or "",
                                   detail={"approved": approved})

        asyncio.create_task(ask_owner())
    return {"request_id": asked["request_id"]}


@router.post("/extension/request/{request_id}", tags=["extension"])
async def extension_request_status(request_id: str, request: Request):
    return _need("browser_extension").collect(request_id, request.headers.get("origin"))


@router.post("/extension/unpair", tags=["extension"])
async def extension_unpair(id: str = "", user: Dict[str, Any] = Depends(current_user)):
    """Forget one browser (?id=...) or every browser; their connections close now."""
    extension = _need("browser_extension")
    gone = extension.unpair(id)
    audit = container.get("audit")
    if audit is not None:
        await audit.record("extension.unpaired", subject=id or "all", detail={"forgotten": gone})
    return extension.status()


@router.websocket("/extension/ws")
async def extension_socket(websocket: WebSocket):
    extension = container.get("browser_extension")
    origin = websocket.headers.get("origin")
    token = websocket.query_params.get("token", "")
    pairing = extension.which(token, origin) if extension is not None else None
    if pairing is None:
        # Accepted only to say why: a close before accepting reaches the browser as a bare
        # failure, and the extension would keep retrying a key JARVIS has forgotten.
        if extension is not None and origin_ok(origin):
            await websocket.accept()
        await websocket.close(code=4401)
        return
    await websocket.accept()
    try:
        await extension.serve(websocket, websocket.query_params.get("browser", ""), pairing["id"])
    except WebSocketDisconnect:
        pass


# -- the API hub ---------------------------------------------------------------
class NewApi(BaseModel):
    name: str
    base_url: str
    auth: str = "none"
    key: str = ""
    key_name: str = ""
    description: str = ""
    replace: bool = False


@router.get("/hub/apis", tags=["hub"])
async def hub_list(user: Dict[str, Any] = Depends(current_user)):
    return {"apis": _need("api_hub").all()}


@router.post("/hub/apis", tags=["hub"])
async def hub_add(body: NewApi, user: Dict[str, Any] = Depends(current_user)):
    try:
        added = _need("api_hub").add(body.name, body.base_url, body.auth, body.key, body.key_name,
                                     body.description, body.replace)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    audit = container.get("audit")
    if audit is not None:
        await audit.record("api.added", subject=added["name"], detail={"base_url": added["base_url"],
                                                                         "auth": added["auth"]})
    return added


@router.delete("/hub/apis/{name}", tags=["hub"])
async def hub_remove(name: str, user: Dict[str, Any] = Depends(current_user)):
    if not _need("api_hub").remove(name):
        raise HTTPException(status_code=404, detail=f"There's no API called {name}.")
    return {"removed": name}


@router.post("/hub/apis/{name}/test", tags=["hub"])
async def hub_test(name: str, path: str = "/", user: Dict[str, Any] = Depends(current_user)):
    """A GET to see the API answers (reading only)."""
    try:
        result = await _need("api_hub").call(name, path, "GET")
    except (LookupError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        return {"ok": False, "status": 0, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": result["ok"], "status": result["status"]}


# -- photos ------------------------------------------------------------------------
@router.get("/assist/photo/{photo_id}", tags=["assist"])
async def photo_file(photo_id: str, user: Dict[str, Any] = Depends(current_user)):
    """A picture JARVIS registered, by its id: never an arbitrary path."""
    from fastapi.responses import FileResponse

    path = await _need("photos").path_of(photo_id)
    if path is None:
        raise HTTPException(status_code=404, detail="That photo isn't here any more.")
    return FileResponse(str(path), headers={"Cache-Control": "private, max-age=86400"})


@router.post("/assist/photos", tags=["assist"])
async def photo_upload(request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A photo from the owner (raw body, like voice), with an optional question in
    X-Question: saved, looked at by the local vision model, and both kept in
    the conversation."""
    from urllib.parse import unquote

    shelf, orchestrator = _need("photos"), _need("orchestrator")
    question = unquote(request.headers.get("x-question", "")).strip()[:500]
    conversation = await orchestrator.ensure_conversation(request.headers.get("x-conversation") or None)
    try:
        photo = await shelf.save_upload(await request.body(), unquote(request.headers.get("x-filename", "photo")),
                                        "upload", conversation)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    asked = question or "What's in this photo?"
    await orchestrator._save_message(conversation, "user", f"📷 {asked}",
                                     [{"type": "text", "text": f"📷 {asked}"},
                                      {"type": "photos", "photos": [{"id": photo["id"], "caption": photo["caption"]}]}])
    result = await orchestrator.registry.dispatch("look_at_photo", {"question": question, "photo_id": photo["id"]},
                                                  conversation_id=conversation)
    answer = result.message or "I couldn't look at that one."
    await orchestrator._save_message(conversation, "assistant", answer, [{"type": "text", "text": answer}])
    return {"conversation_id": conversation, "photo": {"id": photo["id"], "caption": photo["caption"]},
            "question": asked, "answer": answer, "ok": result.ok}


# -- the second brain ---------------------------------------------------------------
class Capture(BaseModel):
    text: str
    kind: str = ""


class Ask(BaseModel):
    question: str


class Close(BaseModel):
    drop: bool = False


class Rhythm(BaseModel):
    which: str
    on: Optional[bool] = None
    at: str = ""


@router.get("/brain", tags=["brain"])
async def brain_home(user: Dict[str, Any] = Depends(current_user)):
    brain = _need("brain")
    recent = await brain.db.fetch_all(
        "SELECT id, title, kind, tags, created_at FROM notes WHERE archived = 0 ORDER BY created_at DESC LIMIT 15")
    return {"loops": await brain.open_loops(), "recent": [dict(r) for r in recent], "rhythm": await brain.rhythm()}


@router.post("/brain/capture", tags=["brain"])
async def brain_capture(body: Capture, user: Dict[str, Any] = Depends(current_user)):
    from ..ai.tools.brain_tools import classify

    brain = _need("brain")
    kind, text = (body.kind, body.text) if body.kind else classify(body.text)
    try:
        if kind == "dump":
            return {"made": await brain.dump(text, "panel")}
        return await brain.capture(text, kind or "note", "panel")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/brain/ask", tags=["brain"])
async def brain_ask(body: Ask, user: Dict[str, Any] = Depends(current_user)):
    return await _need("brain").ask(body.question)


@router.post("/brain/loops/{loop_id}", tags=["brain"])
async def brain_close(loop_id: str, body: Close, user: Dict[str, Any] = Depends(current_user)):
    brain = _need("brain")
    if not await brain.loop(loop_id):
        raise HTTPException(status_code=404, detail="No such to-do.")
    return await brain.close_loop(loop_id, "dropped" if body.drop else "done")


@router.get("/brain/brief", tags=["brain"])
async def brain_brief(which: str = "morning", user: Dict[str, Any] = Depends(current_user)):
    brain = _need("brain")
    if which not in ("morning", "evening", "weekly"):
        raise HTTPException(status_code=400, detail="morning, evening or weekly")
    # Looking at it isn't the wrap-up itself: no journal entry for a peek.
    if which == "morning":
        return {"which": which, "text": await brain.morning()}
    return {"which": which, "text": await (brain.evening(keep=False) if which == "evening" else brain.weekly(keep=False))}


class QuickButtonsBody(BaseModel):
    buttons: List[Dict[str, Any]]


@router.get("/phone/buttons", tags=["phone"])
async def phone_buttons(user: Dict[str, Any] = Depends(current_user)):
    """Quick buttons on the phone (3.0): the owner's one-tap phrases, the same on every phone."""
    from ..services import quick_buttons

    return {"buttons": quick_buttons.buttons_of(await _need("settings_store").get(quick_buttons.SETTING, None))}


@router.put("/phone/buttons", tags=["phone"])
async def phone_buttons_set(body: QuickButtonsBody, user: Dict[str, Any] = Depends(current_user)):
    from ..services import quick_buttons

    try:
        rows = quick_buttons.validate(body.buttons)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await _need("settings_store").set(quick_buttons.SETTING, rows)
    return {"buttons": quick_buttons.buttons_of(rows)}


@router.get("/phone/morning", tags=["phone"])
async def phone_morning(user: Dict[str, Any] = Depends(current_user)):
    """The morning card on the phone (3.0): the morning brief, cut into lines. Looking isn't the brief itself."""
    from datetime import datetime

    from ..services import morning_card

    card = morning_card.card_from(await _need("brain").morning())
    return {**card, "morning": morning_card.is_morning(datetime.now()), "said": morning_card.spoken(card)}


@router.post("/brain/rhythm", tags=["brain"])
async def brain_rhythm(body: Rhythm, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _need("brain").set_rhythm(body.which, body.on, body.at)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# -- life goals ---------------------------------------------------------------------
class NewGoal(BaseModel):
    goal: str
    horizon: str = ""


class CheckIn(BaseModel):
    update: str


class GoalStatus(BaseModel):
    status: str


class Tick(BaseModel):
    done: bool = True


@router.get("/brain/goals", tags=["brain"])
async def goals_list(user: Dict[str, Any] = Depends(current_user)):
    goals = _need("life_goals")
    return {"active": await goals.all("active"), "paused": await goals.all("paused"),
            "done": (await goals.all("done"))[:10]}


@router.post("/brain/goals", tags=["brain"])
async def goals_add(body: NewGoal, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _need("life_goals").create(body.goal, body.horizon)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/brain/goals/{goal_id}/checkin", tags=["brain"])
async def goals_checkin(goal_id: str, body: CheckIn, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _need("life_goals").check_in(goal_id, body.update)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/brain/goals/{goal_id}/status", tags=["brain"])
async def goals_status(goal_id: str, body: GoalStatus, user: Dict[str, Any] = Depends(current_user)):
    if body.status not in ("active", "paused", "done", "dropped"):
        raise HTTPException(status_code=400, detail="active, paused, done or dropped")
    return await _need("life_goals").set_status(goal_id, body.status)


@router.post("/brain/goals/{goal_id}/milestones/{milestone_id}", tags=["brain"])
async def goals_tick(goal_id: str, milestone_id: str, body: Tick, user: Dict[str, Any] = Depends(current_user)):
    goals = _need("life_goals")
    await goals.tick(milestone_id, body.done)
    return await goals.get(goal_id)


# -- loops -----------------------------------------------------------------------
class Paused(BaseModel):
    paused: bool


@router.get("/assist/loops", tags=["assist"])
async def loops_list(user: Dict[str, Any] = Depends(current_user)):
    from ..services.loops import describe

    items = await _need("loops").list()
    return {"loops": [{**l, "says": describe(l)} for l in items]}


@router.post("/assist/loops/{loop_id}/pause", tags=["assist"])
async def loops_pause(loop_id: str, body: Paused, user: Dict[str, Any] = Depends(current_user)):
    loops = _need("loops")
    if not await loops.get(loop_id):
        raise HTTPException(status_code=404, detail="No such loop.")
    return await loops.set_paused(loop_id, body.paused)


@router.delete("/assist/loops/{loop_id}", tags=["assist"])
async def loops_stop(loop_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _need("loops").stop(loop_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# -- JARVIS's own mailbox ----------------------------------------------------------
class MailConnect(BaseModel):
    address: str
    password: str
    owner_address: str = ""


class MailSettings(BaseModel):
    on: Optional[bool] = None
    owner_address: Optional[str] = None
    copy_owner: Optional[bool] = None
    signature: Optional[str] = None


class DraftText(BaseModel):
    text: str


class Redraft(BaseModel):
    how: str


@router.get("/assist/mail", tags=["assist"])
async def mail_status(user: Dict[str, Any] = Depends(current_user)):
    mail = _need("assistant_mail")
    return {**await mail.status(), "drafts": await mail.drafts("waiting"),
            "recent": (await mail.drafts("sent", 10))}


@router.post("/assist/mail/connect", tags=["assist"])
async def mail_connect(body: MailConnect, user: Dict[str, Any] = Depends(current_user)):
    from ..integrations.email_account import EmailError

    mail = _need("assistant_mail")
    personal = container.get("email")
    if personal is not None and personal.connected and personal.address.lower() == body.address.strip().lower():
        raise HTTPException(status_code=400, detail="That's your own mailbox. JARVIS's mailbox should be a separate "
                                                    "account made for it.")
    try:
        await mail.account.connect(body.address, body.password)
    except EmailError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    owner = body.owner_address.strip() or (personal.address if personal is not None and personal.connected else "")
    return await mail.configure(owner_address=owner)


@router.post("/assist/mail/settings", tags=["assist"])
async def mail_settings(body: MailSettings, user: Dict[str, Any] = Depends(current_user)):
    return await _need("assistant_mail").configure(**body.dict())


@router.post("/assist/mail/disconnect", tags=["assist"])
async def mail_disconnect(user: Dict[str, Any] = Depends(current_user)):
    mail = _need("assistant_mail")
    await mail.configure(on=False)
    await mail.account.disconnect()
    return await mail.status()


@router.post("/assist/mail/check", tags=["assist"])
async def mail_check(user: Dict[str, Any] = Depends(current_user)):
    mail = _need("assistant_mail")
    try:
        made = await mail.check()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"new": len(made)}


@router.post("/assist/mail/drafts/{draft_id}/send", tags=["assist"], dependencies=[device_may("email")])
async def mail_send(draft_id: str, body: DraftText, user: Dict[str, Any] = Depends(current_user)):
    """The owner pressed Send on this exact text: that is the approval."""
    mail = _need("assistant_mail")
    try:
        await mail.edit(draft_id, body.text)
        return await mail.send_approved(draft_id, body.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"It wasn't sent: {exc}")


@router.post("/assist/mail/drafts/{draft_id}/discard", tags=["assist"])
async def mail_discard(draft_id: str, user: Dict[str, Any] = Depends(current_user)):
    return await _need("assistant_mail").discard(draft_id)


@router.post("/assist/mail/drafts/{draft_id}/redraft", tags=["assist"])
async def mail_redraft(draft_id: str, body: Redraft, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _need("assistant_mail").redraft(draft_id, body.how)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# -- screen watching, pictures, the knowledge graph ------------------------------
class Switch(BaseModel):
    on: bool


@router.get("/assist/status", tags=["assist"])
async def assist_status(user: Dict[str, Any] = Depends(current_user)):
    out: Dict[str, Any] = {}
    for name in ("screen_watch", "pictures"):
        service = container.get(name)
        if service is not None:
            out[name] = await service.status()
    graph = container.get("graph")
    if graph is not None:
        out["graph"] = await graph.stats()
    doctor = container.get("doctor")
    if doctor is not None:
        out["doctor"] = doctor.last
    return out


@router.post("/assist/screen_watch", tags=["assist"])
async def screen_watch_switch(body: Switch, user: Dict[str, Any] = Depends(current_user)):
    permissions = container.get("permissions")
    if body.on and permissions is not None and not permissions.allowed("screen.watch"):
        raise HTTPException(status_code=403, detail="Turn on “Watch the screen” in Permissions first.")
    return await _need("screen_watch").switch(body.on)


@router.get("/assist/graph", tags=["assist"])
async def graph_about(name: str, user: Dict[str, Any] = Depends(current_user)):
    found = await _need("graph").about(name)
    if found is None:
        raise HTTPException(status_code=404, detail=f"Nothing on {name} yet.")
    return found


# -- Spotify sign-in -----------------------------------------------------------------
# Where Spotify sends the owner back after they allow JARVIS. No JARVIS login is
# asked for here -- the page opens from Spotify's redirect -- but only the
# one-time state from the latest sign-in link JARVIS made is accepted.
@router.get("/spotify/callback", tags=["spotify"], include_in_schema=False)
async def spotify_callback(code: str = "", state: str = "", error: str = ""):
    import html

    from fastapi.responses import HTMLResponse

    from ..integrations.spotify import SpotifyError

    def page(message: str, status: int = 200):
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>JARVIS - Spotify</title>"
            "<body style='font-family:system-ui;background:#04070d;color:#cfe8ff;padding:48px'>"
            f"<h2>JARVIS</h2><p>{html.escape(message)}</p></body>", status_code=status)

    spotify = container.get("spotify")
    if spotify is None:
        return page("Spotify isn't set up in this JARVIS.", 404)
    import logging

    log = logging.getLogger("jarvis.spotify")
    if error:
        log.info("Spotify sign-in came back with an error: %s", error)
        return page(f"Spotify said “{error}”, so nothing was connected. Say “connect Spotify” to try again.", 400)
    try:
        await spotify.finish(code, state)
    except SpotifyError as exc:
        log.info("Spotify sign-in didn't finish: %s", exc)
        return page(str(exc), 400)
    except Exception as exc:
        log.warning("Spotify sign-in failed: %s", exc, exc_info=True)
        return page(f"Connecting Spotify failed: {type(exc).__name__}. Say “connect Spotify” to try again.", 500)
    log.info("Spotify connected")
    return page("Spotify is connected. You can close this tab and go back to JARVIS.")


# -- notifications on the phone (web push) ------------------------------------------------
class PushSubscription(BaseModel):
    subscription: Dict[str, Any]
    label: str = ""


class PushEndpoint(BaseModel):
    endpoint: str


@router.get("/push/key", tags=["push"])
async def push_key(user: Dict[str, Any] = Depends(current_user)):
    return {"key": await _need("web_push").public_key()}


@router.get("/push/devices", tags=["push"])
async def push_devices(user: Dict[str, Any] = Depends(current_user)):
    return {"devices": [{"label": d.get("label"), "added": d.get("added"), "endpoint": d.get("endpoint")}
                        for d in await _need("web_push").devices()]}


@router.post("/push/subscribe", tags=["push"])
async def push_subscribe(body: PushSubscription, user: Dict[str, Any] = Depends(current_user)):
    try:
        device = await _need("web_push").subscribe(body.subscription, body.label)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True, "label": device["label"]}


@router.post("/push/unsubscribe", tags=["push"])
async def push_unsubscribe(body: PushEndpoint, user: Dict[str, Any] = Depends(current_user)):
    return {"ok": await _need("web_push").unsubscribe(body.endpoint)}


class PhoneRules(BaseModel):
    groups: Dict[str, bool] = {}
    quiet: Dict[str, Any] = {}
    away_only: bool = False


def _phone_rules_reply(rules: Dict[str, Any]) -> Dict[str, Any]:
    from ..services import phone_push

    return {"rules": rules, "groups": [{"key": g, "label": phone_push.LABELS[g]} for g in phone_push.GROUPS]}


@router.get("/push/rules", tags=["push"])
async def push_rules(user: Dict[str, Any] = Depends(current_user)):
    """Which notifications come to the phones, quiet hours there, and "only while I'm away" (3.0)."""
    from ..services import phone_push

    return _phone_rules_reply(phone_push.rules_of(await _need("settings_store").get(phone_push.SETTING, {})))


@router.put("/push/rules", tags=["push"])
async def push_rules_set(body: PhoneRules, user: Dict[str, Any] = Depends(current_user)):
    from ..services import phone_push

    try:
        rules = phone_push.validate(body.dict())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    await _need("settings_store").set(phone_push.SETTING, rules)
    return _phone_rules_reply(rules)


@router.post("/push/test", tags=["push"])
async def push_test(user: Dict[str, Any] = Depends(current_user)):
    result = await _need("web_push").send("JARVIS", "Notifications on this device are working. 👋")
    return {"ok": result["sent"] > 0, **result}


# -- Spotify on screen (2.1): what's playing, the buttons, volume, shuffle -- and when it's out of requests ----
class SpotifyAction(BaseModel):
    action: str = Field(pattern="^(next|previous|pause|resume)$")


class SpotifyVolume(BaseModel):
    level: int = Field(ge=0, le=100)


class SpotifyShuffle(BaseModel):
    on: bool


def _spotify_limit(held: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not held:
        return None
    return {"used_up": bool(held.get("used_up")), "until_ms": int(held["until"] * 1000), "wait": held.get("wait", "")}


@router.get("/spotify", tags=["spotify"])
async def spotify_state(user: Dict[str, Any] = Depends(current_user)):
    """Connected?, what's playing, and -- while Spotify isn't taking requests -- until when (it isn't asked then)."""
    from ..integrations.spotify import SpotifyError

    spotify = container.get("spotify")
    if spotify is None:
        return {"available": False, "connected": False, "limited": None, "playing": None, "problem": ""}
    state: Dict[str, Any] = {"available": True, "connected": await spotify.connected(),
                             "limited": _spotify_limit(spotify.limited()), "playing": None, "problem": ""}
    if state["connected"] and state["limited"] is None:
        try:
            state["playing"] = await spotify.now_playing()
        except SpotifyError as exc:
            state["problem"] = str(exc)
        except Exception as exc:
            state["problem"] = f"Spotify couldn't be reached ({type(exc).__name__})."
        state["limited"] = _spotify_limit(spotify.limited())
    return state


async def _spotify_tool(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    """Through the tool runner, as saying it does: the media permission, device switches and the activity log."""
    orchestrator = container.get("orchestrator")
    if orchestrator is None or orchestrator.registry is None:
        raise HTTPException(status_code=503, detail="JARVIS isn't ready yet.")
    result = await orchestrator.registry.dispatch(name, arguments)
    if not result.ok:
        raise HTTPException(status_code=400, detail=result.message or "Spotify didn't do that.")
    return {"said": result.message}


@router.post("/spotify/control", tags=["spotify"])
async def spotify_control(payload: SpotifyAction, user: Dict[str, Any] = Depends(current_user)):
    return await _spotify_tool("spotify_control", {"action": payload.action})


@router.put("/spotify/volume", tags=["spotify"])
async def spotify_volume(payload: SpotifyVolume, user: Dict[str, Any] = Depends(current_user)):
    return await _spotify_tool("spotify_volume", {"level": payload.level})


@router.put("/spotify/shuffle", tags=["spotify"])
async def spotify_shuffle(payload: SpotifyShuffle, user: Dict[str, Any] = Depends(current_user)):
    return await _spotify_tool("spotify_shuffle", {"on": payload.on})
