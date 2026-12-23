"""Tasks, schedules, automations and system-monitoring routes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from ..container import container
from .deps import current_user
from .device_guard import device_may

router = APIRouter()


# ===========================================================================
# tasks
# ===========================================================================
class CreateTaskRequest(BaseModel):
    name: str
    type: str
    params: Dict[str, Any] = {}
    description: str = ""
    priority: str = "normal"
    project_id: Optional[str] = None
    depends_on: Optional[List[str]] = None


@router.get("/tasks", tags=["tasks"])
async def list_tasks(
    status: Optional[str] = None,
    active_only: bool = False,
    limit: int = Query(100, le=500),
    project_id: Optional[str] = None,
    user: Dict[str, Any] = Depends(current_user),
):
    engine = container.get("tasks")
    return {
        "tasks": await engine.list(status, limit, active_only, project_id),
        "stats": await engine.stats(),
    }


@router.post("/tasks", tags=["tasks"])
async def create_task(payload: CreateTaskRequest, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("tasks").create(
            name=payload.name, task_type=payload.type, params=payload.params,
            description=payload.description, priority=payload.priority,
            project_id=payload.project_id, depends_on=payload.depends_on,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/tasks/types", tags=["tasks"])
async def task_types(user: Dict[str, Any] = Depends(current_user)):
    from ..tasks.handlers import HANDLERS

    return {"types": [
        {"type": key, "label": spec["label"], "description": spec["description"],
         "resumable": spec["resumable"]}
        for key, spec in sorted(HANDLERS.items())
    ]}


@router.get("/tasks/{task_id}", tags=["tasks"])
async def get_task(task_id: str, user: Dict[str, Any] = Depends(current_user)):
    engine = container.get("tasks")
    record = await engine.get(task_id)
    if not record:
        raise HTTPException(status_code=404, detail="No such task.")
    return {"task": record, "logs": await engine.logs(task_id)}


@router.post("/tasks/{task_id}/{action}", tags=["tasks"])
async def control_task(
    task_id: str,
    action: str,
    priority: str = Query("normal"),
    user: Dict[str, Any] = Depends(current_user),
):
    engine = container.get("tasks")
    handlers = {
        "pause": lambda: engine.pause(task_id),
        "resume": lambda: engine.resume(task_id),
        "cancel": lambda: engine.cancel(task_id),
        "retry": lambda: engine.retry(task_id),
        "prioritise": lambda: engine.prioritise(task_id, priority),
        "prioritize": lambda: engine.prioritise(task_id, priority),
    }
    handler = handlers.get(action)
    if handler is None:
        raise HTTPException(status_code=400, detail=f"Unknown action '{action}'.")
    try:
        return await handler()
    except KeyError:
        raise HTTPException(status_code=404, detail="No such task.")
    except (PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/tasks/control/stop-all", tags=["tasks"])
async def stop_all(user: Dict[str, Any] = Depends(current_user)):
    result = await container.get("tasks").stop_all()
    await container.get("audit").record("tasks.stop_all", detail=result)
    return result


# ===========================================================================
# schedules
# ===========================================================================
class ScheduleRequest(BaseModel):
    name: str
    kind: str = "once"
    action: Dict[str, Any]
    cron: str = ""
    interval_seconds: int = 0
    run_at: Optional[str] = None
    enabled: bool = True


@router.get("/schedules", tags=["schedules"])
async def list_schedules(user: Dict[str, Any] = Depends(current_user)):
    scheduler = container.get("scheduler")
    return {"schedules": await scheduler.list(), "stats": await scheduler.stats()}


@router.post("/schedules", tags=["schedules"])
async def create_schedule(payload: ScheduleRequest, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("scheduler").create(
            name=payload.name, action=payload.action, kind=payload.kind, cron=payload.cron,
            interval_seconds=payload.interval_seconds, run_at=payload.run_at, enabled=payload.enabled,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/schedules/{schedule_id}", tags=["schedules"])
async def update_schedule(
    schedule_id: str, payload: Dict[str, Any], user: Dict[str, Any] = Depends(current_user)
):
    return await container.get("scheduler").update(schedule_id, **payload)


@router.delete("/schedules/{schedule_id}", tags=["schedules"])
async def delete_schedule(schedule_id: str, user: Dict[str, Any] = Depends(current_user)):
    return {"deleted": await container.get("scheduler").delete(schedule_id)}


@router.post("/schedules/{schedule_id}/run", tags=["schedules"])
async def run_schedule(schedule_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await container.get("scheduler").run_now(schedule_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="No such schedule.")


@router.get("/schedules/validate/cron", tags=["schedules"])
async def validate_cron(expression: str, user: Dict[str, Any] = Depends(current_user)):
    from ..scheduler.cron import CronExpression, validate

    error = validate(expression)
    if error:
        return {"valid": False, "error": error}
    following = CronExpression(expression).next_after()
    return {"valid": True, "next_run": following.isoformat() if following else None}


# ===========================================================================
# automations
# ===========================================================================
class AutomationRequest(BaseModel):
    name: str
    trigger: Dict[str, Any]
    actions: List[Dict[str, Any]]
    conditions: List[Dict[str, Any]] = []
    description: str = ""
    enabled: bool = True
    cooldown: int = 0


@router.get("/automations", tags=["automations"])
async def list_automations(user: Dict[str, Any] = Depends(current_user)):
    engine = container.get("automations")
    records = await engine.list()
    return {"automations": [{**a, "preview": engine.preview(a)} for a in records]}


@router.get("/automations/schema", tags=["automations"])
async def automation_schema(user: Dict[str, Any] = Depends(current_user)):
    from ..automations.actions import ACTION_KINDS
    from ..automations.engine import CONDITION_KINDS, TRIGGER_KINDS

    return {
        "triggers": TRIGGER_KINDS,
        "conditions": CONDITION_KINDS,
        "actions": ACTION_KINDS,
        "task_types": container.get("tasks").handler_types(),
        "tools": container.get("registry").names(),
    }


def _checked(payload: Dict[str, Any]) -> None:
    """The builder's steps get the same strict check as an imported file."""
    from ..automations import sharing

    verdict = sharing.check({"format": sharing.FORMAT, "version": sharing.VERSION, **payload})
    if not verdict["ok"]:
        raise HTTPException(status_code=400, detail=" ".join(verdict["errors"]))


@router.post("/automations", tags=["automations"])
async def create_automation(payload: AutomationRequest, user: Dict[str, Any] = Depends(current_user)):
    engine = container.get("automations")
    _checked({"trigger": payload.trigger, "conditions": payload.conditions, "actions": payload.actions})
    try:
        record = await engine.create(
            name=payload.name, trigger=payload.trigger, actions=payload.actions,
            conditions=payload.conditions, description=payload.description,
            enabled=payload.enabled, cooldown=payload.cooldown,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {**record, "preview": engine.preview(record)}


@router.post("/automations/preview", tags=["automations"])
async def preview_automation(payload: AutomationRequest, user: Dict[str, Any] = Depends(current_user)):
    """Render an automation in plain English before it's created."""
    return container.get("automations").preview(payload.dict())


@router.patch("/automations/{automation_id}", tags=["automations"])
async def update_automation(
    automation_id: str, payload: Dict[str, Any], user: Dict[str, Any] = Depends(current_user)
):
    engine = container.get("automations")
    current = await engine.get(automation_id)
    if not current:
        raise HTTPException(status_code=404, detail="No such automation.")
    if any(key in payload for key in ("trigger", "conditions", "actions")):
        _checked({key: payload.get(key, current[key]) for key in ("trigger", "conditions", "actions")})
    record = await engine.update(automation_id, **payload)
    return {**record, "preview": engine.preview(record)}


@router.delete("/automations/{automation_id}", tags=["automations"])
async def delete_automation(automation_id: str, user: Dict[str, Any] = Depends(current_user)):
    return {"deleted": await container.get("automations").delete(automation_id)}


@router.post("/automations/{automation_id}/run", tags=["automations"])
async def run_automation(automation_id: str, user: Dict[str, Any] = Depends(current_user)):
    """Starts it and answers at once (an approval step can wait a long time): watch /automations/live."""
    engine = container.get("automations")
    record = await engine.get(automation_id)
    if not record:
        raise HTTPException(status_code=404, detail="No such automation.")
    return {"status": "started", "run_id": engine.start_run(record, None)}


@router.get("/automations/{automation_id}/runs", tags=["automations"])
async def automation_runs(automation_id: str, user: Dict[str, Any] = Depends(current_user)):
    return {"runs": await container.get("automations").runs(automation_id)}


# -- stage 9: watch, stop, test, templates, share ------------------------------
@router.get("/automations-live", tags=["automations"])
async def automations_live(user: Dict[str, Any] = Depends(current_user)):
    return {"running": container.get("automations").live()}


@router.post("/automations-live/{run_id}/stop", tags=["automations"])
async def stop_automation_run(run_id: str, user: Dict[str, Any] = Depends(current_user)):
    return {"stopped": container.get("automations").stop_run(run_id)}


@router.post("/automations/{automation_id}/test", tags=["automations"])
async def test_saved_automation(automation_id: str, user: Dict[str, Any] = Depends(current_user)):
    engine = container.get("automations")
    record = await engine.get(automation_id)
    if not record:
        raise HTTPException(status_code=404, detail="No such automation.")
    return await engine.test(record)


@router.post("/automations-test", tags=["automations"])
async def test_draft_automation(payload: AutomationRequest, user: Dict[str, Any] = Depends(current_user)):
    """A test run of the builder's draft, before it's saved: nothing is done or asked."""
    _checked({"trigger": payload.trigger, "conditions": payload.conditions, "actions": payload.actions})
    return await container.get("automations").test(payload.dict())


@router.get("/automations-templates", tags=["automations"])
async def automation_templates(user: Dict[str, Any] = Depends(current_user)):
    from ..automations import sharing

    return {"templates": sharing.templates()}


@router.get("/automations/{automation_id}/export", tags=["automations"])
async def export_automation(automation_id: str, user: Dict[str, Any] = Depends(current_user)):
    from ..automations import sharing

    record = await container.get("automations").get(automation_id)
    if not record:
        raise HTTPException(status_code=404, detail="No such automation.")
    file, removed = sharing.export(record)
    return {"file": file, "removed": removed}


class ImportRequest(BaseModel):
    file: Dict[str, Any]
    size: int = 0


@router.post("/automations-import/check", tags=["automations"])
async def check_import(payload: ImportRequest, user: Dict[str, Any] = Depends(current_user)):
    from ..automations import sharing

    return sharing.check(payload.file, payload.size)


@router.post("/automations-import", tags=["automations"])
async def import_automation(payload: ImportRequest, user: Dict[str, Any] = Depends(current_user)):
    """Saved switched OFF: someone else's steps get looked at and tested before they run."""
    from ..automations import sharing

    verdict = sharing.check(payload.file, payload.size)
    if not verdict["ok"]:
        raise HTTPException(status_code=400, detail=" ".join(verdict["errors"]))
    item = verdict["automation"]
    engine = container.get("automations")
    record = await engine.create(item["name"], item["trigger"], item["actions"], item["conditions"],
                                 description=item["description"] or "Imported from a file.",
                                 enabled=False, cooldown=item["cooldown"])
    return {**record, "preview": engine.preview(record)}


@router.get("/automations-suggestions", tags=["automations"])
async def automation_suggestions(user: Dict[str, Any] = Depends(current_user)):
    """Routines JARVIS noticed and offered to automate, still unanswered (answer at /suggestions/{id})."""
    proactive = container.get("proactive")
    pending = await proactive.pending(limit=10) if proactive is not None else []
    return {"suggestions": [s for s in pending if s.get("kind") == "workflow"]}


# ===========================================================================
# system monitoring
# ===========================================================================
@router.get("/system/metrics", tags=["system"])
async def metrics(user: Dict[str, Any] = Depends(current_user)):
    service = container.get("metrics")
    return {"latest": service.latest(), "recent": service.recent(90)}


@router.get("/system/metrics/history", tags=["system"])
async def metrics_history(
    hours: int = Query(6, le=48), user: Dict[str, Any] = Depends(current_user)
):
    return {"history": await container.get("metrics").history(hours)}


class TranslateRequest(BaseModel):
    text: str
    to: str
    source: str = ""


def _translator():
    translator = container.get("translator")
    if translator is None:
        raise HTTPException(503, "JARVIS is still starting.")
    return translator


@router.get("/translate/status", tags=["translate"])
async def translate_status(user: Dict[str, Any] = Depends(current_user)):
    """3.0: the translator card's languages, and whether other languages can be heard yet."""
    return _translator().status()


@router.post("/translate", tags=["translate"])
async def translate(body: TranslateRequest, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _translator().translate(body.text, body.to, body.source)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post("/translate/hear", tags=["translate"])
async def translate_hear(request: Request, lang: str = Query("English"),
                         user: Dict[str, Any] = Depends(current_user)):
    """Raw audio, written down on the PC in `lang` (the translator's Me / Them buttons)."""
    audio = await request.body()
    if not audio:
        raise HTTPException(400, "No audio received.")
    if len(audio) > 25_000_000:
        raise HTTPException(413, "That recording is too long.")
    try:
        text = await _translator().hear(audio, lang, request.headers.get("x-filename", "speech.webm"))
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    return {"text": text, "lang": lang}


def _voice_notes():
    keeper = container.get("voice_notes")
    if keeper is None:
        raise HTTPException(503, "JARVIS is still starting.")
    return keeper


@router.get("/voice-notes", tags=["voice notes"])
async def voice_notes_list(user: Dict[str, Any] = Depends(current_user)):
    """3.0: the voice notes card -- newest first, with what was said."""
    return {"notes": await _voice_notes().recent(30)}


@router.post("/voice-notes", tags=["voice notes"])
async def voice_notes_save(request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A recording from the card (raw audio): written down on the PC and kept as a note."""
    audio = await request.body()
    try:
        return await _voice_notes().save(audio, request.headers.get("x-filename", "voice.webm"))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.get("/voice-notes/{note_id}/audio", tags=["voice notes"])
async def voice_notes_audio(note_id: str, user: Dict[str, Any] = Depends(current_user)):
    from fastapi.responses import FileResponse

    path = _voice_notes().audio_path(note_id)
    if path is None or not path.exists():
        raise HTTPException(404, "That recording isn't here.")
    kinds = {".webm": "audio/webm", ".ogg": "audio/ogg", ".mp4": "audio/mp4", ".m4a": "audio/mp4",
             ".wav": "audio/wav", ".mp3": "audio/mpeg"}
    return FileResponse(str(path), media_type=kinds.get(path.suffix, "application/octet-stream"),
                        headers={"Cache-Control": "no-store"})


@router.delete("/voice-notes/{note_id}", tags=["voice notes"])
async def voice_notes_delete(note_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _voice_notes().delete(note_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))


def _drop():
    keeper = container.get("phone_drop")
    if keeper is None:
        raise HTTPException(503, "JARVIS is still starting.")
    return keeper


# Opened in the page only for these (a file never runs as a page here); everything else downloads.
_DROP_SHOWN = {"image/png", "image/jpeg", "image/gif", "image/webp", "video/mp4", "video/webm", "video/quicktime",
               "audio/mpeg", "audio/mp4", "audio/wav", "audio/x-wav", "audio/ogg", "application/pdf", "text/plain"}


@router.get("/drop", tags=["phone drop"])
async def drop_list(user: Dict[str, Any] = Depends(current_user)):
    """3.0: the phone drop card -- what went to the phone and what came from it."""
    return await _drop().recent()


@router.get("/drop/{item_id}/file", tags=["phone drop"])
async def drop_file(item_id: str, inline: bool = False, user: Dict[str, Any] = Depends(current_user)):
    import mimetypes

    from fastapi.responses import FileResponse

    item = await _drop().find(item_id)
    path = _drop().path_of(item) if item else None
    if path is None:
        raise HTTPException(404, "That isn't here any more.")
    kind = mimetypes.guess_type(item["name"])[0] or "application/octet-stream"
    shown = inline and kind in _DROP_SHOWN
    return FileResponse(str(path), media_type=kind if shown else "application/octet-stream", filename=item["name"],
                        content_disposition_type="inline" if shown else "attachment",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                 "Content-Security-Policy": "sandbox"})


@router.post("/drop", tags=["phone drop"])
async def drop_receive(request: Request, user: Dict[str, Any] = Depends(current_user)):
    """A file from the phone (the raw bytes; its name in X-Filename): saved in Downloads\\From your phone."""
    from urllib.parse import unquote

    from ..services.phone_drop import MAX_BYTES

    if int(request.headers.get("content-length") or 0) > MAX_BYTES:
        raise HTTPException(413, "That's more than 200 MB, so it can't go this way.")
    try:
        return await _drop().receive(unquote(request.headers.get("x-filename", "file")), request.stream())
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.delete("/drop/{item_id}", tags=["phone drop"])
async def drop_remove(item_id: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _drop().remove(item_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc))


class WakeTuneFinish(BaseModel):
    use: bool = False


@router.post("/wake-tune/{step}", tags=["voice"])
async def wake_tune(step: str, request: Request, payload: Optional[WakeTuneFinish] = None,
                    user: Dict[str, Any] = Depends(current_user)):
    """3.0 (the owner's list 39, 52): the tuning card's steps. At the PC only: it opens the PC's microphone."""
    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(403, "Tuning runs at the PC itself: it listens through the PC's microphone.")
    tuner = container.get("wake_tuning")
    if tuner is None:
        raise HTTPException(503, "The wake word isn't available on this PC.")
    try:
        if step == "begin":
            return await tuner.begin()
        if step in ("quiet", "voice", "wake", "talk"):
            return await getattr(tuner, step)()
        if step == "result":
            return tuner.result()
        if step == "finish":
            return await tuner.finish(bool(payload and payload.use))
        if step == "default":
            from ..services.wake_tuning import DEFAULT_THRESHOLD

            return {"threshold": await tuner.set_threshold(DEFAULT_THRESHOLD)}
    except RuntimeError as exc:
        await tuner.stop()
        raise HTTPException(409, str(exc))
    raise HTTPException(404, "There's no such step.")


@router.get("/offline", tags=["offline"])
async def offline_state(user: Dict[str, Any] = Depends(current_user)):
    """3.0: whether the PC's internet is up, and what waits for it (components/OfflinePill.tsx)."""
    offline = container.get("offline")
    if offline is None:
        return {"online": True, "waiting": [], "still_works": ""}
    return offline.status()


@router.post("/translate/get-hearing", tags=["translate"])
async def translate_get_hearing(user: Dict[str, Any] = Depends(current_user)):
    """The owner pressed "Get it": Whisper's multilingual model, downloaded once if it isn't on the PC."""
    try:
        await _translator().load_hearing(allow_download=True)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    return _translator().status()


class DraftEdit(BaseModel):
    to: Optional[str] = None
    subject: Optional[str] = None
    body: Optional[str] = None


def _drafts():
    drafts = container.get("drafts")
    if drafts is None:
        raise HTTPException(503, "JARVIS is still starting.")
    return drafts


@router.get("/drafts", tags=["drafts"])
async def drafts_waiting(user: Dict[str, Any] = Depends(current_user)):
    """3.0: the emails and calendar events waiting for the owner's OK (components/DraftsCard.tsx)."""
    email = container.get("email")
    connected = bool(email is not None and getattr(email, "connected", False))
    return {"drafts": await _drafts().waiting(),
            "email": {"connected": connected, "address": getattr(email, "address", "") if connected else ""}}


@router.post("/drafts/{draft_id}/send", tags=["drafts"], dependencies=[device_may("email")])
async def drafts_send(draft_id: str, body: DraftEdit, user: Dict[str, Any] = Depends(current_user)):
    """The owner pressed Send on this exact text: that is the approval."""
    from ..services.drafts import DraftError

    try:
        return {"said": (await _drafts().send(draft_id, body.to, body.subject, body.body))["said"]}
    except DraftError as exc:
        raise HTTPException(400, str(exc))


@router.post("/drafts/{draft_id}/add", tags=["drafts"])
async def drafts_add(draft_id: str, body: DraftEdit, user: Dict[str, Any] = Depends(current_user)):
    """The owner pressed Add on these words: that is the approval."""
    from ..services.drafts import DraftError

    try:
        return {"said": (await _drafts().add(draft_id, body.body))["said"]}
    except DraftError as exc:
        raise HTTPException(400, str(exc))


@router.post("/drafts/{draft_id}/save", tags=["drafts"])
async def drafts_save(draft_id: str, body: DraftEdit, user: Dict[str, Any] = Depends(current_user)):
    from ..services.drafts import DraftError

    try:
        return await _drafts().update(draft_id, body.to, body.subject, body.body)
    except DraftError as exc:
        raise HTTPException(400, str(exc))


@router.post("/drafts/{draft_id}/discard", tags=["drafts"])
async def drafts_discard(draft_id: str, user: Dict[str, Any] = Depends(current_user)):
    from ..services.drafts import DraftError

    try:
        return await _drafts().discard(draft_id)
    except DraftError as exc:
        raise HTTPException(400, str(exc))


class FoundOpen(BaseModel):
    number: int
    show: bool = False


@router.post("/files/found/open", tags=["files"])
async def open_found(body: FoundOpen, user: Dict[str, Any] = Depends(current_user)):
    """3.0: the file card's Open / Show in folder -- through the tool, so permissions, the file check and the
    audit log apply as when it's said."""
    registry = container.get("registry")
    if registry is None:
        raise HTTPException(503, "JARVIS is still starting.")
    result = await registry.dispatch("open_found_file", {"number": body.number, "show": body.show})
    return {"ok": result.ok, "said": result.message}


@router.get("/system/pc-health", tags=["system"])
async def pc_health(user: Dict[str, Any] = Depends(current_user)):
    """3.0: "how's my PC's health?" -- findings and what to do (systemmon/pc_health.py; it only reads)."""
    from ..systemmon.pc_health import check

    return await check(container.services)


@router.get("/system/info", tags=["system"])
async def system_info(user: Dict[str, Any] = Depends(current_user)):
    return container.get("metrics").static_info()


@router.get("/system/processes", tags=["system"])
async def processes(
    sort_by: str = Query("cpu"), limit: int = Query(25, le=100),
    user: Dict[str, Any] = Depends(current_user),
):
    import asyncio

    from ..systemmon.apps import list_processes

    items = await asyncio.get_event_loop().run_in_executor(None, list_processes, limit, sort_by)
    return {"processes": items}


@router.get("/system/observability", tags=["system"])
async def observability(user: Dict[str, Any] = Depends(current_user)):
    """Developer diagnostics: latency, queue depth, worker state, DB size."""
    db = container.get("db")
    orchestrator = container.get("orchestrator")
    tasks = container.get("tasks")

    usage = await orchestrator.usage_summary(24)
    task_stats = await tasks.stats()
    counts = await db.table_counts()
    failures = int(await db.fetch_value(
        "SELECT COUNT(*) FROM tasks WHERE status = 'failed'", default=0))

    return {
        "ai": usage,
        "tasks": task_stats,
        "task_failures": failures,
        "database": {
            "path": str(container.settings.DB_PATH),
            "size_bytes": container.settings.DB_PATH.stat().st_size
            if container.settings.DB_PATH.exists() else 0,
            "tables": counts,
            "integrity": await db.integrity_check(),
        },
        "realtime": container.get("hub").stats(),
        "integrations": await container.get("integrations").health(),
        "events": {"recent_count": len(container.get("hub").stats()["connections"])},
    }
