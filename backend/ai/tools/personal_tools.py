"""Contacts, projects, timers and communication drafting (the calendar: calendar_tools.py)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from ...core.util import humanize_duration, iso, new_id, now_iso, truncate
from ...db.database import dumps
from ...services import timers
from ..plainly import listed
from .countdown_tools import _said
from .registry import ToolRegistry, fail, ok
from .work_tools import _parse_when


_STOPPING = re.compile(r"\b(?:stop|cancel|end|clear|delete|remove|kill|off|reset|forget|dismiss|quit|scrap|never\s*mind|don'?t\s+need|"
                       r"no\s+longer|get\s+rid)|^\s*(?:yes|yeah|yep|sure|ok(?:ay)?|do\s+it|go\s+ahead)\b", re.I)


_TIMER_HOLD = re.compile(r"(?:please\s+)?(?:(?P<pause>pause|hold|freeze)|(?P<go>resume|unpause|un-pause|continue|carry\s+on\s+with|restart))\s+"
                         r"(?:the|my|that)\s+(?:(?P<label>[\w' -]{1,40}?)\s+)?(?:timer|stop\s*watch)", re.I)


_TIMER_AGAIN = re.compile(r"(?:please\s+)?(?:(?:start|set|run|do)\s+(?:the|my|that)\s+(?:(?:same|last)\s+)?(?:(?P<label>[\w' -]{1,40}?)\s+)?timer\s+(?:again|over|once\s+more)"
                          r"|(?:the\s+)?same\s+timer(?:\s+again)?|(?:repeat|redo)\s+(?:the|my|that)\s+(?:(?P<label2>[\w' -]{1,40}?)\s+)?timer)", re.I)


def timer_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"Pause the pasta timer", "resume the timer", "start that timer again"."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:(?:can|could)\s+you\s+)?", "", said, flags=re.I)
    again = _TIMER_AGAIN.fullmatch(said)
    if again:
        return "timer", {"action": "again", "label": (again.group("label") or again.group("label2") or "").strip()}
    found = _TIMER_HOLD.fullmatch(said)
    if found is None:
        return None
    return "timer", {"action": "pause" if found.group("pause") else "resume", "label": (found.group("label") or "").strip()}


def register(registry: ToolRegistry) -> None:

    # The calendar's tools are in calendar_tools.py.

    # ==================================================================
    # contacts
    # ==================================================================
    @registry.add(
        "find_contact",
        "Look someone up in the contacts book.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        permission="contacts.read",
        category="contacts",
    )
    async def find_contact(ctx, name: str):
        db = ctx.get("db")
        rows = await db.fetch_all(
            "SELECT * FROM contacts WHERE name LIKE ? OR email LIKE ? OR organization LIKE ?"
            " ORDER BY name LIMIT 10",
            (f"%{name}%", f"%{name}%", f"%{name}%"),
        )
        if not rows:
            return ok({"contacts": []}, f"No contact matching '{name}'.")
        return ok({"contacts": [
            {"id": r["id"], "name": r["name"], "phone": r["phone"], "email": r["email"],
             "organization": r["organization"], "notes": truncate(r["notes"], 200)}
            for r in rows
        ]})

    @registry.add(
        "save_contact",
        "Create or update a contact.",
        {"type": "object", "properties": {
            "name": {"type": "string"},
            "phone": {"type": "string"},
            "email": {"type": "string"},
            "organization": {"type": "string"},
            "notes": {"type": "string"},
        }, "required": ["name"]},
        permission="contacts.write",
        category="contacts",
    )
    async def save_contact(ctx, name: str, phone: str = "", email: str = "",
                           organization: str = "", notes: str = ""):
        db = ctx.get("db")
        existing = await db.fetch_one("SELECT id FROM contacts WHERE name = ?", (name,))
        if existing:
            await db.execute(
                "UPDATE contacts SET phone = COALESCE(NULLIF(?,''), phone),"
                " email = COALESCE(NULLIF(?,''), email),"
                " organization = COALESCE(NULLIF(?,''), organization),"
                " notes = COALESCE(NULLIF(?,''), notes), updated_at = ? WHERE id = ?",
                (phone, email, organization, notes, now_iso(), existing["id"]),
            )
            return ok({"contact_id": existing["id"]}, f"Updated {name}.")

        contact_id = new_id("con")
        await db.execute(
            "INSERT INTO contacts (id, name, phone, email, organization, notes, tags, created_at,"
            " updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (contact_id, name, phone, email, organization, notes, dumps([]), now_iso(), now_iso()),
        )
        return ok({"contact_id": contact_id}, f"Saved {name}.")

    # ==================================================================
    # projects
    # ==================================================================
    @registry.add(
        "project",
        "Create, list or inspect a project. Projects group tasks, notes, files and conversations, and "
        "give later commands context ('add that to the website project').",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["list", "create", "get", "add_note"]},
            "name": {"type": "string"},
            "project_id": {"type": "string"},
            "description": {"type": "string"},
            "deadline": {"type": "string"},
            "note": {"type": "string"},
        }, "required": ["action"]},
        category="projects",
    )
    async def project(ctx, action: str, name: str = "", project_id: str = "",
                      description: str = "", deadline: str = "", note: str = ""):
        db = ctx.get("db")

        if action == "list":
            rows = await db.fetch_all(
                "SELECT * FROM projects WHERE status = 'active' ORDER BY updated_at DESC LIMIT 25"
            )
            return ok({"projects": [
                {"id": r["id"], "name": r["name"], "description": truncate(r["description"], 150),
                 "deadline": r["deadline"]} for r in rows
            ]}, listed("active project", [r["name"] + (f" (due {r['deadline'][:10]})" if r["deadline"] else "")
                                          for r in rows]))

        if action == "create":
            if not name:
                return fail("A project needs a name.")
            new_project_id = new_id("prj")
            deadline_iso = iso(_parse_when(deadline)) if deadline else None
            await db.execute(
                "INSERT INTO projects (id, name, description, status, deadline, created_at, updated_at)"
                " VALUES (?,?,?,'active',?,?,?)",
                (new_project_id, name, description, deadline_iso, now_iso(), now_iso()),
            )
            return ok({"project_id": new_project_id}, f"Project '{name}' created.")

        if action == "get":
            row = await db.fetch_one(
                "SELECT * FROM projects WHERE id = ? OR name LIKE ?", (project_id, f"%{name}%")
            )
            if not row:
                return fail("No matching project.")
            items = await db.fetch_all(
                "SELECT kind, title, body, created_at FROM project_items WHERE project_id = ?"
                " ORDER BY created_at DESC LIMIT 20",
                (row["id"],),
            )
            tasks = await db.fetch_all(
                "SELECT id, name, status FROM tasks WHERE project_id = ? ORDER BY created_at DESC LIMIT 10",
                (row["id"],),
            )
            return ok({
                "project": {"id": row["id"], "name": row["name"], "description": row["description"],
                            "deadline": row["deadline"]},
                "items": [dict(i) for i in items],
                "tasks": [dict(t) for t in tasks],
            })

        if action == "add_note":
            row = await db.fetch_one(
                "SELECT id, name FROM projects WHERE id = ? OR name LIKE ?", (project_id, f"%{name}%")
            )
            if not row:
                return fail("No matching project.")
            await db.execute(
                "INSERT INTO project_items (project_id, kind, ref_id, title, body, created_at)"
                " VALUES (?,?,?,?,?,?)",
                (row["id"], "note", "", truncate(note, 80), note, now_iso()),
            )
            return ok({"project_id": row["id"]}, f"Note added to '{row['name']}'.")

        return fail(f"Unknown action '{action}'.")

    # ==================================================================
    # timers
    # ==================================================================
    @registry.add(
        "timer",
        "Start, check, pause, resume, stop or list timers and stopwatches. again: the one that just finished, for the same time.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["start", "list", "stop", "pause", "resume", "stopwatch", "again"]},
            "minutes": {"type": "number"},
            "label": {"type": "string"},
            "timer_id": {"type": "string"},
        }, "required": ["action"]},
        category="productivity",
    )
    async def timer(ctx, action: str, minutes: float = 0, label: str = "Timer", timer_id: str = ""):
        db = ctx.get("db")
        scheduler = ctx.get("scheduler")
        if action == "stop":
            # "How long is left on the pasta timer" stopped it: stopping takes a word that says so.
            said, _ = await _said(ctx)
            if said and not _STOPPING.search(said):
                action = "list"

        if action == "start":
            if minutes <= 0:
                return fail("How long should the timer run?")
            seconds = int(minutes * 60)
            started = await timers.start(db, scheduler, seconds, label)
            return ok(started, f"{timers.timer_name(label)} set for {humanize_duration(seconds)}.")

        if action == "stopwatch":
            return ok(await timers.stopwatch(db, label if label != "Timer" else "Stopwatch"), "Stopwatch started.")

        going = await timers.rows(db)
        if action == "again" or (action in ("resume", "stop") and not going):
            # One that has just finished: "start it again", and "stop" for the one still flashing.
            done = await timers.finished(db, timers.DONE_S if action == "stop" else timers.AGAIN_S)
            if done and action == "stop":
                for one in done:
                    await timers.put_away(db, scheduler, one["id"])
                return ok({"put_away": [d["id"] for d in done]}, f"{done[0]['label']} was finished. I've put it away.")
            if done:
                chosen = timers.named(done, timer_id, label if label != "Timer" else "")[0]
                new = await timers.again(db, scheduler, chosen["id"])
                return ok(new, f"{new['label']} set again for {humanize_duration(new['duration'])}.")
            if action == "again":
                return fail("No timer has finished in the last hour. How long should the new one run?")
        if action == "list":
            items = []
            for found in map(timers.shown, going):
                took = humanize_duration(found["seconds"])
                items.append({"id": found["id"], "label": found["label"], "kind": found["kind"], "paused": found["paused"],
                              ("elapsed" if found["kind"] == "stopwatch" else "remaining"): took})
            if not items:
                return ok({"timers": []}, "No timers running.")
            return ok({"timers": items}, listed("timer", [
                f"{i['label']}: " + (f"{i['elapsed']} so far" if i["kind"] == "stopwatch" else f"{i['remaining']} left")
                + (" (paused)" if i["paused"] else "") for i in items]))

        if action in ("stop", "pause", "resume"):
            if not going:
                return ok(None, "No timer is running.")
            if action != "stop":
                # "Pause the timer": the ones that can be; "resume" the paused ones.
                able = [r for r in going if (r["status"] == "paused") == (action == "resume")]
                if not able:
                    return ok(None, "Nothing is paused." if action == "resume" else "It's paused already.")
                going = able
            chosen = timers.named(going, timer_id, label)
            do = {"stop": timers.stop, "pause": timers.pause, "resume": timers.carry_on}[action]
            for row in chosen:
                await do(db, scheduler, row["id"])
            names = [timers.timer_name(r["label"]) for r in chosen]
            word = {"stop": "stopped", "pause": "paused", "resume": "going again"}[action]
            return ok({"stopped" if action == "stop" else "changed": [r["id"] for r in chosen]},
                      f"{names[0]} {word}." if len(names) == 1 else
                      f"{len(names)} timers {word}: {', '.join(names)}." if action != "stop" else
                      f"Stopped {len(names)} timers: {', '.join(names)}.")

        return fail(f"Unknown action '{action}'.")

    # ==================================================================
    # communications drafting
    # ==================================================================
    @registry.add(
        "desktop_notifications",
        "Notifications OTHER APPLICATIONS sent to this computer -- Discord, email, calendar, "
        "messages -- read from the Windows Action Center. This is what someone means by "
        "'what did I miss', 'any notifications', 'did anyone message me', 'what came in'. "
        "NOT JARVIS's own alerts about tasks and disk space: those are check_notifications. "
        "Only works while notification reading is switched on; say so plainly if it is off "
        "rather than guessing at what they missed.",
        {"type": "object", "properties": {
            "limit": {"type": "integer", "description": "How many to return (default 15)"},
            "app": {"type": "string", "description": "Only from this application"},
        }},
        permission="notifications.read",
        risk=Risk.LOW,
        category="personal",
    )
    async def desktop_notifications(ctx, limit: int = 15, app: str = ""):
        service = ctx.get("desktop_notifications")
        if service is None:
            return fail("Desktop notification reading is not available in this build.")

        state = service.status()
        if not state["running"]:
            return fail(
                "I am not reading this computer's notifications, so I cannot tell you what "
                "you missed. {} Turn it on in Settings -> Notifications.".format(state["detail"]))

        items = service.recent(200)
        if app:
            needle = app.lower()
            items = [i for i in items if needle in i["app"].lower()]
        items = items[:max(1, min(limit, 50))]

        if not items:
            return ok({"notifications": [], "count": 0},
                      "Nothing has come in{}.".format(f" from {app}" if app else ""))

        apps = sorted({i["app"] for i in items})
        return ok(
            {"notifications": items, "count": len(items), "apps": apps},
            "{} notification(s) from {}.".format(len(items), ", ".join(apps)))

    @registry.add(
        "draft_message",
        "Draft an email or message to a contact and save it for the owner to check. This never sends "
        "anything: an email draft waits on the screen with Send and Discard (send_draft sends it after the "
        "owner's yes). Use for 'draft a reply to Sam saying ...', 'write an email to the landlord for me to look "
        "at'. When it answers an email, pass that email as reply_to.",
        {"type": "object", "properties": {
            "to": {"type": "string", "description": "Contact name, email address or phone number"},
            "channel": {"type": "string", "enum": ["email", "sms", "note"]},
            "subject": {"type": "string"},
            "body": {"type": "string"},
            "reply_to": {"type": "string", "description": "When it answers an email: that email (id, number or "
                                                          "words from its sender/subject)"},
        }, "required": ["to", "body"]},
        permission="contacts.read",
        category="communication",
    )
    async def draft_message(ctx, to: str, body: str, channel: str = "email", subject: str = "",
                            reply_to: str = ""):
        db = ctx.get("db")
        contact = await db.fetch_one(
            "SELECT * FROM contacts WHERE name LIKE ? OR email = ? OR phone = ?", (f"%{to}%", to, to)
        )
        drafts = ctx.get("drafts")
        if channel == "email" and drafts is not None:
            # 3.0 (the owner's list 24): on the screen with Send and Discard; nothing goes until they say so.
            from ...services.drafts import DraftError

            try:
                item = await drafts.save_email(to, body, subject, reply_to, contact)
            except DraftError as exc:
                return fail(str(exc))
            email = ctx.get("email")
            where = (f"Send sends it from {email.address}" if email is not None and email.connected
                     else "it can be sent once email is connected (Email in JARVIS's menu)")
            return ok({"draft_id": item["id"], "to": item["to"], "channel": "email", "subject": subject,
                       "body": body, "to_address": item["to_address"]},
                      f"Drafted an email to {contact['name'] if contact else to}, not sent. It's on the screen with "
                      f"Send and Discard; {where}. Say “send it” when it's right.")
        draft_id = new_id("cmm")
        await db.execute(
            "INSERT INTO communications (id, ts, contact_id, channel, direction, subject, body, status, meta)"
            " VALUES (?,?,?,?,'outbound',?,?, 'draft', ?)",
            (draft_id, now_iso(), contact["id"] if contact else None, channel, subject, body,
             dumps({"to": to})),
        )
        recipient = contact["name"] if contact else to
        email = ctx.get("email")
        if channel == "email" and email is not None and email.connected:
            sending = ("If they want it sent, send_email can send it from "
                       f"{email.address} -- they'll see it and approve it first.")
        elif channel == "email":
            sending = ("I can't send it until email is connected (Email in JARVIS's menu).")
        elif channel == "sms" and (ctx.get("phone_line") is not None and ctx.get("phone_line").status()["on"]):
            sending = "If they want it sent, text_someone can send it -- they'll see it and approve it first."
        else:
            sending = ("Texts can't be sent until Calls and texts is set up (Settings)." if channel == "sms"
                       else "It can't be sent from here.")
        return ok(
            {"draft_id": draft_id, "to": recipient, "channel": channel, "subject": subject,
             "body": body, "to_address": contact["email"] if contact else ""},
            f"Drafted a {channel} to {recipient}. It's saved as a draft. {sending}",
        )
