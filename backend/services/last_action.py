"""The last thing JARVIS did, and how to take it back ("undo that").

Most of what JARVIS does is a change to what it keeps: a reminder, a list, a page, a countdown, an event, a
widget. So for those, the records a command may touch are read just before and just after it runs, and undoing
puts back exactly what that command changed -- nothing else. If something has been changed again since (you
ticked things off the list it made), it's left alone and JARVIS says so.

What isn't in those records is undone through the command that does the opposite, which keeps its own
permission and its own "are you sure?". And what can't be taken back -- an email that's been sent -- is said
plainly, with why.

Only what was asked for in a conversation counts; background work is never the "that" in "undo that".
"""
from __future__ import annotations

import json
import logging
import re
import time
from collections import deque
from contextvars import ContextVar
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple

from ..core.events import bus

logger = logging.getLogger("jarvis.undo")

WINDOW_S = 60 * 60                       # "that" is something recent
MOST = 20
MOST_ROWS = 6000                         # a table bigger than this isn't copied for one command

# command -> the tables it may change, parents before children.
_CHECKLISTS = ("checklists", "checklist_items", "schedules")
TABLES: Dict[str, Tuple[str, ...]] = {
    "schedule_notification": ("schedules",), "set_reminder": ("schedules",), "cancel_reminder": ("schedules",),
    "timer": ("timers", "schedules"),
    "add_to_checklist": _CHECKLISTS, "remove_from_checklist": _CHECKLISTS, "check_off": _CHECKLISTS,
    "make_checklist": _CHECKLISTS, "delete_checklist": _CHECKLISTS, "reset_checklist": _CHECKLISTS,
    "auto_reset_checklist": _CHECKLISTS, "split_workout": _CHECKLISTS,
    "make_page": ("custom_pages",), "change_page": ("custom_pages",), "delete_page": ("custom_pages",),
    "add_countdown": ("countdowns",), "remove_countdown": ("countdowns",),
    "plan_my_time": ("schedules",), "goal_control": ("goals",),
    "capture": ("notes", "open_loops", "schedules"), "close_loop": ("open_loops", "schedules"),
    "calendar_create": ("calendar_events",), "calendar_modify": ("calendar_events",),
    "remember": ("memory",), "remember_scoped": ("memory",), "forget": ("memory",), "restore_memory": ("memory",),
    "tell_about_me": ("twin_items", "memory", "countdowns", "schedules", "timeline"),
    "set_life_goal": ("life_goals", "goal_milestones", "goal_checkins"),
    "goal_checkin": ("life_goals", "goal_milestones", "goal_checkins"),
    "goal_milestone": ("life_goals", "goal_milestones", "goal_checkins"),
    "life_goal_status": ("life_goals", "goal_milestones", "goal_checkins"),
    "start_loop": ("loops", "schedules"), "stop_loop": ("loops", "schedules"), "pause_loop": ("loops", "schedules"),
    "create_schedule": ("schedules",), "delete_schedule": ("schedules",),
    "bookmark_page": ("bookmarks",), "remove_bookmark": ("bookmarks",), "save_contact": ("contacts",),
    "add_to_timeline": ("timeline",), "learn_phrase": ("vocabulary",), "log_set": ("workout_sets",),
    "add_widget": ("widgets", "custom_pages"), "change_widget": ("widgets",), "remove_widget": ("widgets",),
    "widget_preset": ("widgets", "widget_presets"),
}
# Columns that move by themselves: a schedule that only ticked on wasn't changed by the command, and a list
# isn't a different list because something else on it was ticked off since.
_MOVES = {"updated_at"}
_TICKS = {"schedules": {"last_run", "next_run", "fire_count"}, "memory": {"last_used", "use_count"},
          "vocabulary": {"uses"}, "countdowns": {"checked_at", "sources", "source_name", "source_url"}}
_EVENTS = {"schedules": "schedule.changed", "timers": "timers.changed", "checklists": "checklists.changed",
           "checklist_items": "checklists.changed", "custom_pages": "custom_pages.changed", "countdowns": "countdowns.changed",
           "calendar_events": "calendar.changed", "widgets": "widgets.changed", "widget_presets": "widgets.changed",
           "twin_items": "about_you.changed", "open_loops": "open_loops.changed", "life_goals": "life_goals.changed"}

_SLOW = frozenset({"make_page", "change_page"})

# Commands whose change is one of JARVIS's settings, put back through the settings store.
SETTINGS = frozenset({"jarvis_mood", "wake_word_pause", "announcements", "suggestions",
                      "jarvis_update_alerts", "set_ai_spending_limit", "use_model", "switch_model", "set_data_limit",
                      "follow_ups", "discord_call_reminders", "set_workout_playlist", "leaving_add", "leaving_remove",
                      "leaving_setting", "follow_team", "save_place", "forget_place", "night_restart", "tell_about_me"})

# What can't be called back, and what can be done instead.
CANT = {
    "send_email": "an email can't be called back once it's sent", "send_mail_reply": "an email can't be called back once it's sent",
    "discord_call": "a call can't be un-rung", "discord_notify": "a message can't be called back once it's sent",
    "discord_send_project": "what's been sent can't be called back", "send_file_to_device": "the file is already on the other device",
    "send_images_to_phone": "the pictures are already on the phone", "send_photo": "the photo has already been sent",
    "send_screenshot": "the screenshot has already been sent", "github_create_issue": "it's on GitHub now; close it there",
    "git_commit": "ask me to show the git log, and say which commit to go back to",
    "deploy_site": "it's online now; say “take the site down” on GitHub Pages", "publish_update": "a published release stays published",
    "power_control": "that has already happened", "close_app": "I can open the app again, but not what wasn't saved in it",
    "launch_app": "say “close” and its name to close it", "run_command": "a terminal command has no undo",
    "spotify_queue": "Spotify doesn't let apps take a song out of the queue", "spotify_play": "say “pause” or name another song",
    "spotify_play_music": "say “pause” or name another song", "media_control": "say “pause”, “play” or “previous song”",
    "write_file": "I don't keep the old version of a file I write over", "install_updates": "Windows' own update history can remove it",
    "start_project": "say “stop the project” to stop it", "research_topic": "say “stop the research” to stop it",
    "deep_research": "say “stop the research” to stop it", "clear_chat_secrets": "they're gone for good, which was the point",
    "make_images": "they're in the image maker, where you can delete them", "create_document": "it's in your documents folder; say “delete” and its name",
    "make_3d_model": "say “delete the” and its name, then “model”", "make_3d_word": "say “delete the” and its name, then “model”",
    "make_3d_gift": "say “delete the” and its name, then “model”", "delete_3d_model": "a deleted model is gone",
    "im_leaving": "say “never mind, I'm staying”", "ultron_mode": "say “back to JARVIS”",
    "christmas_mode": "say “turn off Christmas mode”", "camera_mode": "say “turn the camera off”",
    "sleep_mode": "say “wake up”", "wake_launch": "say “turn off wake up Jarvis”", "security_lockdown": "say “unlock JARVIS”", "start_workout": "say “end the workout”",
    "start_focus_session": "say “stop the focus session”", "start_away_work": "say “I'm back”", "open_panel": "say “close it”", "show_how_it_works": "say “close it”",
    "browser_open": "say “close your browser”", "chrome_open": "close the tab in Chrome", "open_site": "close the tab",
    "update_jarvis": "say “undo the last update”", "restore_backup": "say “undo the restore”",
    "restore_settings_files": "say “undo the settings restore”", "apply_code_change": "say “roll back the code change”",
}
# Other things JARVIS does that have no undo: named here so "undo that" never reaches past them to something older.
DOES = frozenset({
    "app_click", "app_keys", "app_type", "use_app", "do_on_pc", "pc_click", "pc_drag", "pc_keys", "pc_type", "pc_window",
    "pc_clipboard", "clipboard", "backup_jarvis", "block_site", "unblock_site", "content_filter", "content_filter_off",
    "bluetooth", "sound_output", "display_mode", "printers", "windows_settings", "startup_apps", "restart_app",
    "browser_submit_form", "call_api", "change_with_api", "control_automation", "create_automation", "build_automation",
    "copy_file", "create_folder", "convert_document", "export_research", "save_skill", "data_tidying", "memory_cleanup",
    "device_permission", "authorize_device", "disconnect_device", "sign_out_everywhere", "remote_enable", "security_unlock",
    "end_workout", "skip_exercise", "rest_timer", "link_things", "log_3d_print", "rename_3d_model", "copy_3d_model",
    "save_3d_model", "split_3d_model", "set_printer", "set_filaments", "set_printer_gap", "only_my_colours", "pursue_goal",
    "goal_control", "run_agent", "team_task", "watch_topic", "stop_research_watch", "stop_task", "stop_all_tasks",
    "stop_building", "rollback_code_change", "restore_project", "snapshot_project", "fix_project", "package_desktop_app",
    "make_installable", "build_iphone_app", "create_task", "im_leaving", "leaving_call_off", "start_my_day", "overnight_work",
    "undo_edit", "undo_jarvis_update", "undo_3d_model", "undo_document_change", "desktop_notifications", "email_watch",
    "redraft_mail_reply", "discard_mail_reply", "draft_message", "change_about_me", "forget_about_me", "forget_lesson",
    "open_document", "open_recent_file", "open_download", "continue_on_phone", "continue_on_computer",
})


class Action:
    __slots__ = ("tool", "said", "at", "undo", "cant", "added", "removed")

    def __init__(self, tool: str, said: str, undo: Optional[Callable[[], Awaitable[str]]] = None, cant: str = "",
                 added: bool = False, removed: bool = False, at: Optional[float] = None):
        self.tool, self.said, self.undo, self.cant = tool, said, undo, cant
        self.added, self.removed = added, removed
        self.at = time.monotonic() if at is None else at


_done: Deque[Action] = deque(maxlen=MOST)
# While something is being undone, the command doing it isn't itself the last thing done: "undo that" twice goes
# back two steps, not back and forth.
_undoing: ContextVar[bool] = ContextVar("jarvis_undoing", default=False)


def reset() -> None:
    _done.clear()


def latest() -> Optional[Action]:
    """The last thing done, if it was recent enough to be "that"."""
    while _done and time.monotonic() - _done[-1].at > WINDOW_S:
        _done.pop()
    return _done[-1] if _done else None


def latest_at() -> float:
    action = latest()
    return action.at if action is not None else 0.0


def note(action: Action) -> None:
    _done.append(action)


def _first_line(text: str) -> str:
    """What was done, in one short line, as it was said at the time."""
    plain = re.sub(r"[*_`#]+", "", text or "")
    line = next((part.strip() for part in plain.splitlines() if part.strip()), "")
    sentence = re.split(r"(?<=[.!?])\s+(?=[A-Z“\"])", line)[0].strip().rstrip(".")
    return sentence if len(sentence) <= 140 else sentence[:139].rstrip() + "…"


# ----------------------------------------------------------------------
# what JARVIS keeps: the records before, and after
# ----------------------------------------------------------------------
async def _rows(db: Any, table: str) -> Optional[Dict[Any, Dict[str, Any]]]:
    count = await db.fetch_value(f"SELECT COUNT(*) FROM {table}", default=0)
    if int(count or 0) > MOST_ROWS:
        return None
    return {row["_rid"]: {k: v for k, v in row.items() if k != "_rid"}
            for row in await db.fetch_all(f"SELECT {_key(table)} AS _rid, * FROM {table}")}


def _key(table: str) -> str:
    return {"vocabulary": "phrase", "widget_presets": "name"}.get(table, "id")


def _same(table: str, one: Optional[Dict[str, Any]], two: Optional[Dict[str, Any]]) -> bool:
    if one is None or two is None:
        return one is two
    ticks = _MOVES | _TICKS.get(table, set())
    return all(one.get(k) == two.get(k) for k in set(one) | set(two) if k not in ticks)


async def before(tool: str, arguments: Dict[str, Any], context: Any) -> Dict[str, Any]:
    """What a command may be about to change, read just before it runs."""
    held: Dict[str, Any] = {}
    try:
        db = context.get("db")
        if tool in TABLES and db is not None:
            held["tables"] = {t: await _rows(db, t) for t in TABLES[tool]}
        store = context.get("settings_store")
        if tool in SETTINGS and store is not None:
            held["settings"] = json.loads(json.dumps(await store.all(), default=str))
        special = _SPECIAL.get(tool)
        if special is not None and special[0] is not None:
            held["special"] = await special[0](context, arguments)
    except Exception:
        logger.debug("couldn't read what %s may change", tool, exc_info=True)
        return {}
    return held


async def done(tool: str, arguments: Dict[str, Any], result: Any, held: Dict[str, Any], context: Any,
               registry: Any = None) -> None:
    """A command has run: keep how to take it back, if it did anything."""
    if not getattr(result, "ok", False) or tool in ("undo_that", "undo_setting") or _undoing.get():
        return
    said = _first_line(getattr(result, "message", "") or "")
    try:
        special = _SPECIAL.get(tool)
        if special is not None:
            undo = await special[1](context, arguments, result, held.get("special"), registry)
            if undo is not None:
                note(Action(tool, said or tool.replace("_", " "), undo=undo))
                return
        changes = await _changes(held.get("tables") or {}, context.get("db"))
        if tool in _SLOW:
            # The model worked on this for a while: only the page it names, not one changed by hand meanwhile.
            named = json.dumps(getattr(result, "data", None), default=str)
            changes = [c for c in changes if str(c[1]) in named] or changes
        settings = await _setting_changes(held.get("settings"), context.get("settings_store"))
        if changes or settings:
            note(Action(tool, said or tool.replace("_", " "), undo=_put_back(changes, settings, context),
                        added=bool(changes) and not settings and (all(c[2] is None for c in changes) or tool.startswith(("add_", "make_"))),
                        removed=any(c[3] is None for c in changes) or tool.startswith(("remove_", "delete_", "cancel_"))))
        elif tool in CANT or tool in DOES:
            note(Action(tool, said or tool.replace("_", " "), cant=CANT.get(tool, "I don't have a way to take that one back")))
    except Exception:
        logger.debug("couldn't keep how to undo %s", tool, exc_info=True)


async def _changes(tables: Dict[str, Any], db: Any) -> List[Tuple[str, Any, Optional[dict], Optional[dict]]]:
    """(table, id, the row before, the row after) for each record the command changed."""
    out = []
    for table, was in tables.items():
        if was is None or db is None:
            continue
        now = await _rows(db, table) or {}
        for rid in list(was) + [r for r in now if r not in was]:
            if not _same(table, was.get(rid), now.get(rid)):
                out.append((table, rid, was.get(rid), now.get(rid)))
    return out


async def _setting_changes(was: Optional[Dict[str, Any]], store: Any) -> Dict[str, Tuple[Any, Any]]:
    if was is None or store is None:
        return {}
    now = json.loads(json.dumps(await store.all(), default=str))
    return {key: (was.get(key), now.get(key)) for key in set(was) | set(now) if was.get(key) != now.get(key)}


class ChangedSince(RuntimeError):
    pass


def _put_back(changes, settings, context) -> Callable[[], Awaitable[str]]:
    async def undo() -> str:
        db, store = context.get("db"), context.get("settings_store")
        if changes:
            operations = await _operations(changes, db)
            await db.transaction(operations)
        for key, (was, now) in settings.items():
            current = json.loads(json.dumps(await store.get(key), default=str))
            if current != now:
                raise ChangedSince()
            await store.set(key, was if was is not None else {})           # every screen hears of it from the store
        for event in {_EVENTS[c[0]] for c in changes if c[0] in _EVENTS}:
            bus.publish(event, {"undone": True}, source="undo")
        return ""
    return undo


async def _operations(changes, db) -> List[Tuple[str, tuple]]:
    """The statements that put those records back, or ChangedSince if any has moved on."""
    for table, rid, _was, now in changes:
        row = await db.fetch_one(f"SELECT * FROM {table} WHERE {_key(table)} = ?", (rid,))
        if not _same(table, row, now):
            raise ChangedSince()
    out: List[Tuple[str, tuple]] = []
    for table, rid, was, now in reversed(changes):              # children go before their parents
        if was is None:
            out.append((f"DELETE FROM {table} WHERE {_key(table)} = ?", (rid,)))
    for table, rid, was, now in changes:                        # and come back after them
        if was is None:
            continue
        columns = list(was)
        if now is None:
            out.append((f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
                        tuple(was[c] for c in columns)))
        else:
            # An upsert would delete and cascade: only the columns that changed are written.
            moved = [c for c in columns if was[c] != now.get(c) and c not in _MOVES | _TICKS.get(table, set())]
            out.append((f"UPDATE {table} SET {', '.join(c + ' = ?' for c in moved)} WHERE {_key(table)} = ?",
                        tuple(was[c] for c in moved) + (rid,)))
    return out


# ----------------------------------------------------------------------
# what isn't in those records: undone by the command that does the opposite
# ----------------------------------------------------------------------
def _through(registry: Any, tool: str, arguments: Dict[str, Any], says: str = "") -> Callable[[], Awaitable[str]]:
    async def undo() -> str:
        result = await registry.dispatch(tool, arguments)
        if not result.ok:
            raise RuntimeError(result.message or "it didn't work")
        return says or result.message
    return undo


async def _light_was(context: Any, arguments: Dict[str, Any]) -> Any:
    integrations = context.get("integrations")
    home = integrations.get("home_assistant") if integrations is not None else None
    if home is None:
        return None
    wanted = arguments.get("entity_id")
    return next((s for s in await home.states(str(wanted or "").split(".")[0]) if s.get("entity_id") == wanted), None)


async def _light(context, arguments, result, was, registry):
    state = str((was or {}).get("state") or "")
    entity, action = arguments.get("entity_id"), arguments.get("action")
    if registry is None or not entity:
        return None
    if action == "set_temperature":
        before_t = ((was or {}).get("attributes") or {}).get("temperature")
        return _through(registry, "smart_home_control", {"entity_id": entity, "action": action, "temperature": before_t},
                        f"{entity} is back to {before_t}°.") if before_t is not None else None
    back = {"on": "turn_on", "off": "turn_off"}.get(state) or ("toggle" if action == "toggle" else "")
    if not back:
        return None
    again: Dict[str, Any] = {"entity_id": entity, "action": back}
    level = ((was or {}).get("attributes") or {}).get("brightness")
    if back == "turn_on" and level is not None:
        again["brightness"] = int(level)
    return _through(registry, "smart_home_control", again, f"{entity} is back {'on' if back == 'turn_on' else 'off'}."
                    if back != "toggle" else f"{entity} is back the way it was.")


async def _volume(context, arguments, result, was, registry):
    action, amount = arguments.get("action"), int(arguments.get("amount") or 10)
    if action == "mute":
        return _through(registry, "volume_control", {"action": "mute"}, "Muted the other way again.")
    if action in ("up", "down"):
        return _through(registry, "volume_control", {"action": "down" if action == "up" else "up", "amount": amount},
                        f"The volume is back {'down' if action == 'up' else 'up'} by about {amount}%.")
    return None


async def _brightness_was(context, arguments):
    import asyncio

    from ..systemmon import control

    found = await asyncio.get_event_loop().run_in_executor(None, control.brightness)
    return found.get("level") if found.get("ok") else None


async def _brightness(context, arguments, result, was, registry):
    return _through(registry, "brightness_control", {"level": int(was)}, f"The brightness is back to {was}%.") if was is not None else None


async def _liked(context, arguments, result, was, registry):
    on = bool(arguments.get("on", True))
    return _through(registry, "spotify_like", {"on": not on})


async def _shuffled(context, arguments, result, was, registry):
    return _through(registry, "spotify_shuffle", {"on": not bool(arguments.get("on", True))})


async def _spotify_louder(context, arguments, result, was, registry):
    change = int(arguments.get("change") or 0)
    return _through(registry, "spotify_volume", {"change": -change}) if change and arguments.get("level") is None else None


async def _document(context, arguments, result, was, registry):
    return _through(registry, "undo_document_change", {"document": str(arguments.get("document") or "")})


async def _model3d(context, arguments, result, was, registry):
    return _through(registry, "undo_3d_model", {"model": str(arguments.get("model") or "")})


async def _edit(context, arguments, result, was, registry):
    return _through(registry, "undo_edit", {})


async def _moved(context, arguments, result, was, registry):
    data = result.data if isinstance(result.data, dict) else {}
    here, there = data.get("to"), data.get("from") or arguments.get("source")
    return _through(registry, "move_file", {"source": str(here), "destination": str(there)}) if here and there else None


async def _deleted(context, arguments, result, was, registry):
    data = result.data if isinstance(result.data, dict) else {}
    kept, home, service = data.get("recoverable_at"), data.get("deleted"), context.get("files")
    if not kept or not home or service is None:
        return None

    async def undo() -> str:
        await service.restore(str(kept), to=str(home))
        return "It's back where it was."
    return undo


async def _setting(context, arguments, result, was, registry):
    from ..ai.tools.control_tools import last_change, undo_last

    change = last_change()
    if change is None:
        return None

    async def undo() -> str:
        if last_change() is not change:
            raise ChangedSince()
        return (await undo_last(context.get("settings_store")))[1]
    return undo


async def _view(context, arguments, result, was, registry):
    from . import stage_board

    action = str(arguments.get("action") or "clear")
    data = result.data if isinstance(result.data, dict) else {}
    if action == "clear" and data.get("cleared"):
        return _through(registry, "screen_view", {"action": "back"})
    if action == "back" and data.get("board"):
        async def undo() -> str:
            stage_board.clear()
            return "The results are off the screen again."
        return undo
    return None


async def _mode_was(context, arguments):
    modes = context.get("modes")
    return await modes.active() if modes is not None else None


async def _mode(context, arguments, result, was, registry):
    asleep = isinstance(result.data, dict) and result.data.get("sleeping")
    return _through(registry, "set_mode", {"mode": str(was)}) if was and not asleep else None


# command -> (what to read before it runs, how to undo it)
_SPECIAL: Dict[str, Tuple[Optional[Callable], Callable]] = {
    "smart_home_control": (_light_was, _light), "volume_control": (None, _volume),
    "brightness_control": (_brightness_was, _brightness), "spotify_like": (None, _liked),
    "spotify_shuffle": (None, _shuffled), "spotify_volume": (None, _spotify_louder),
    "change_document": (None, _document), "change_3d_model": (None, _model3d), "resize_3d_model": (None, _model3d),
    "apply_edit": (None, _edit), "move_file": (None, _moved), "delete_file": (None, _deleted),
    "screen_view": (None, _view), "set_mode": (_mode_was, _mode),
    "change_setting": (None, _setting), "set_personality": (None, _setting),
}


# ----------------------------------------------------------------------
async def undo(skip_stuck: bool = False) -> Tuple[bool, str]:
    """Take back the last thing done. Returns (done, what to say)."""
    action = latest()
    if skip_stuck and action is not None and action.undo is None and len(_done) > 1:
        _done.pop()
        action = latest()
    if action is None:
        return False, "There's nothing to undo: I haven't changed anything in the last hour."
    if action.undo is None:
        earlier = next((a for a in list(_done)[-2::-1] if a.undo is not None), None)
        more = f" Before that: “{earlier.said}”. Say “undo the one before” for that one." if earlier is not None else ""
        return False, f"I can't undo that one (“{action.said}”): {action.cant}.{more}"
    token = _undoing.set(True)
    try:
        says = await action.undo()
    except ChangedSince:
        _done.remove(action)
        return False, f"“{action.said}” has been changed again since, so I left it as it is now."
    except Exception as exc:
        logger.info("undoing %s failed: %s", action.tool, exc)
        return False, f"I couldn't undo “{action.said}”: {str(exc)[:160] or 'it didn’t work'}"
    finally:
        _undoing.reset(token)
    _done.remove(action)
    return True, f"Undone: “{action.said}”." + (f" {says}" if says else "")


_PLEASE = r"(?:\s+(?:please|for\s+me|now|jarvis|again))*"
_UNDO = re.compile(r"(?:(?:no|oops|wait|never\s*mind|actually)[,.\s]+)*(?:please\s+)?(?:undo(?:\s+(?:that|it|this|the\s+last\s+(?:thing|one|action)"
                   r"(?:\s+(?:that\s+)?you\s+did)?|what\s+you\s+(?:just\s+)?did))?|take\s+that\s+back|reverse\s+that|revert\s+(?:that|it)"
                   r"|(?:change|put|switch|turn)\s+(?:it|that)\s+back(?:\s+(?:to\s+)?(?:how|the\s+way|what)\s+it\s+was)?|go\s+back\s+to\s+(?:how|what|the\s+way)\s+it\s+was)" + _PLEASE, re.I)
_BEFORE = re.compile(r"(?:please\s+)?undo\s+(?:the\s+)?(?:one|thing)\s+before(?:\s+(?:that|it))?" + _PLEASE, re.I)
_DROP_IT = re.compile(r"(?:please\s+)?(?:get\s+rid\s+of|remove|delete|scrap|take\s+off)\s+(?:that|it|this)(?:\s+one)?" + _PLEASE, re.I)
_BRING_BACK = re.compile(r"(?:please\s+)?(?:bring|put|get)\s+(?:that|it|this)(?:\s+one)?\s+back" + _PLEASE, re.I)


def undo_said(message: str) -> Optional[Dict[str, Any]]:
    """"Undo that", "take that back"; "get rid of that" for something just added, "bring that back" for something just removed."""
    said = " ".join((message or "").replace("’", "'").strip(" .!?").split())
    said = re.sub(r"^(?:(?:hey\s+)?jarvis[,\s]+)?(?:(?:can|could|would)\s+you\s+)?", "", said, flags=re.I)
    action = latest()
    if action is None:
        return None
    if _BEFORE.fullmatch(said):
        return {"before": True}
    if _UNDO.fullmatch(said) or (action.added and _DROP_IT.fullmatch(said)) or (action.removed and _BRING_BACK.fullmatch(said)):
        return {}
    return None
