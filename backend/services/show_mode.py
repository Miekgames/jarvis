"""Show mode (2.5): "I'm showing someone", so what's private is off the screen until "I'm done showing".

While it's on:
  * the conversation starts fresh. What was said before isn't on the screen, can't be scrolled back to, and isn't
    given to the AI either, so it can't come up in an answer. The old one carries on afterwards.
  * email, notes, memory, chat history, notifications and the pages made of them don't open (the screen has the same
    list, frontend/src/lib/showing.ts), and the commands that read them aloud say so instead of doing it.
  * notifications wait, reminders and timers too (a timer still shows on the screen that it's done). Only a critical one (a security warning) still comes.
  * of the widgets the clock, the weather, the music, timers and this PC's numbers stay.

Nothing is deleted or moved: "I'm done showing" puts everything back as it was. It's kept as a setting, so it's
still on after a restart. Discord is the owner's own, on their own phone, so nothing changes there.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from ..core.util import now_iso

logger = logging.getLogger("jarvis.show_mode")

SETTING = "show_mode"                # {"on", "since", "conversation": this one's, "before": the one that waits}
WHY = "showing JARVIS to someone"    # why a notification waits, as it's said afterwards
SAFE_WIDGETS = ("clock", "weather", "music", "timers", "stats", "santa")

# Commands that would put private things on the screen or say them. Adding a note or sending a mail isn't here:
# those show only what was just said.
READS = frozenset((
    # 3.0: what the owner asked (the command history), the prices they watch
    "command_history", "price_watches",
    # email
    "check_email", "read_email", "search_email", "important_emails", "summarise_inbox", "packages", "email_watch",
    "check_assistant_mail", "mail_replies_waiting", "redraft_mail_reply",
    # notes, memory, what JARVIS knows about the owner
    "recall", "ask_brain", "brain_brief", "knowledge_about", "memory_explain", "memory_history", "memory_cleanup", "confirm_memories",
    "open_loops", "timeline", "about_me", "my_habits", "follow_ups", "list_lessons", "get_to_know_me", "find_contact",
    "my_documents", "search_documents", "summarise_document", "search_everything",
    # what's been said and done, and what came in
    "recent_activity", "check_notifications", "desktop_notifications", "screen_recap", "welcome_back", "day_summary",
    "where_my_time_went", "app_usage", "what_am_i_doing", "browser_history", "browser_downloads", "bookmarks", "downloads",
    "recently_changed_files", "clipboard", "pc_clipboard", "start_my_day", "away_work_report", "list_tasks", "task_detail", "draft_message",
    # files, pictures and pages that are open on the PC
    "find_files", "list_folder", "read_file", "open_recent_file", "find_duplicate_files", "find_picture", "my_images",
    "chrome_tabs", "chrome_current_tab", "chrome_selection", "what_went_wrong", "why_did_you_do_that",
    "new_for_me", "suggestions", "discord_servers", "your_github", "leaving_list", "list_loops",
    # plans
    "calendar_view", "calendar_find", "calendar_addresses", "calendar_clashes", "plan_my_day", "plan_my_time", "find_free_time",
    "what_should_i_do_next", "deadline_check", "due_soon", "list_reminders", "list_countdowns", "show_checklists", "life_goals",
    "life_goal_status", "goal_status", "goal_progress", "list_schedules", "list_automations", "automation_history",
    "saved_places", "search_research", "research_projects", "list_research_watches", "workout_history", "exercise_progress",
))
# The same pages as frontend/src/lib/showing.ts (tests/test_show_mode.py compares them).
HIDDEN_PANELS = frozenset((
    "email", "brain", "memory", "history", "notifications", "activity", "voice", "you", "away", "command", "assist",
    "documents", "calendar", "reminders", "countdowns", "checklists", "goals", "research", "tasks", "automations",
    "integrations", "discord",
))
RULE = ("The owner is showing you to other people right now (show mode). Be friendly to whoever is there. Don't bring up "
        "anything private about the owner: no emails, notes, plans, people or things said before. If somebody asks for those, "
        "say they're hidden until the owner says “I'm done showing”.")
HIDDEN = "That's hidden while you're showing me to someone. Say “I'm done showing” and ask again."


def state(settings_store: Any) -> Dict[str, Any]:
    if settings_store is None:
        return {}
    try:
        found = settings_store.get_cached(SETTING, {})
    except Exception:
        return {}
    return found if isinstance(found, dict) else {}


def is_on(settings_store: Any) -> bool:
    return state(settings_store).get("on") is True


def _elsewhere() -> bool:
    """Discord, or something JARVIS does by itself: nobody is looking at that."""
    from ..security import context

    request = context.current() or {}
    return context.device_key() == "discord" or str(request.get("source") or "") in ("discord", "automation", "loop")


def hushed(settings_store: Any) -> bool:
    """Should this answer leave out what's private?"""
    return is_on(settings_store) and not _elsewhere()


def refuses(tool: str, settings_store: Any) -> str:
    """What to say instead of running this, or ""."""
    return HIDDEN if tool in READS and hushed(settings_store) else ""


def refuses_panel(panel: str, settings_store: Any) -> str:
    return HIDDEN if panel in HIDDEN_PANELS and hushed(settings_store) else ""


def conversation(settings_store: Any, asked: Optional[str]) -> Optional[str]:
    """Which conversation something said belongs to. A screen that still has the old one's name in hand (it was told a
    moment ago) goes on in the right one, both on the way in and on the way out."""
    now = state(settings_store)
    if not now.get("conversation") or _elsewhere():
        return asked
    if now.get("on"):
        return now["conversation"]
    return (now.get("before") or asked) if asked == now["conversation"] else asked


async def turn(services: Dict[str, Any], on: bool) -> Dict[str, Any]:
    store, orchestrator = services["settings_store"], services.get("orchestrator")
    was = state(store)
    if bool(was.get("on")) == on:
        return {"changed": False, "on": on}
    if on:
        before = getattr(orchestrator, "active_conversation_id", None)
        fresh = None
        if orchestrator is not None:
            before = before or await orchestrator.recent_conversation()
            fresh = await orchestrator.ensure_conversation(None)
            orchestrator.active_conversation_id = fresh
        await store.set(SETTING, {"on": True, "since": now_iso(), "conversation": fresh, "before": before}, actor="owner")
        if fresh:
            # Other people's questions never go into JARVIS's write-up of the day (3.0, services/days.py).
            kept = [c for c in (await store.get("show_mode_chats", []) or []) if c != fresh]
            await store.set("show_mode_chats", [*kept, fresh][-200:], actor="jarvis")
    else:
        if orchestrator is not None:
            orchestrator.active_conversation_id = was.get("before")
        await store.set(SETTING, {**was, "on": False}, actor="owner")
    from ..core.events import bus

    bus.publish("widgets.changed", {}, source="show_mode")          # the private ones go, or come back
    waited: Optional[Dict[str, Any]] = None
    notifications = services.get("notifications")
    if not on and notifications is not None:
        waited = await notifications.release_held()
    audit = services.get("audit")
    if audit is not None:
        await audit.record("show_mode", "on" if on else "off")
    return {"changed": True, "on": on, "waited": (waited or {}).get("count", 0)}
