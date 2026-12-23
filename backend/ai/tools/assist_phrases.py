"""Plainly worded requests for the assistant layer, matched without the model.

Each area has its own matcher (app_tools.app_said, screen_tools.screen_said,
...). This tries them in order and, where a request names an app window,
only claims it when that window is really open -- "type a poem in French"
isn't a request to type into an app called French.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

_LAUNCH = re.compile(r"(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:please\s+|can\s+you\s+|could\s+you\s+)?"
                     r"(?:open|launch|start|run|fire\s+up|load)\s+(?:up\s+)?(?:the\s+|my\s+)?"
                     r"(?P<app>[\w .&'+-]{2,40}?)(?:\s+app)?(?:\s+(?:for\s+me|please))?", re.I)


# Asked so often, and so easily read as something else ("any notifications" listed the reminders; "what research have
# I done" searched the research for those very words).
_PLEASE = r"(?:(?:hey\s+)?jarvis[\s,]+)?(?:please\s+)?"
_ASKED = (
    (re.compile(_PLEASE + r"(?:what(?:'s|\s+is)?|which|list|show(?:\s+me)?)\s+(?:all\s+)?(?:(?:my|the)\s+)?(?:saved\s+|past\s+)?"
                r"research(?:\s+projects?)?(?:\s+(?:have|did|do)\s+(?:i|we|you)\s+(?:done|do|have|got|saved))?[\s?.!]*", re.I),
     ("research_projects", {"action": "list"})),
    (re.compile(_PLEASE + r"(?:(?:do\s+i\s+have|are\s+there|have\s+i\s+got)\s+)?any\s+(?:new\s+|unread\s+)?(?:notifications?|"
                r"alerts?)(?:\s+for\s+me)?[\s?.!]*", re.I), ("check_notifications", {})),
)


async def assist_said(message: str, context) -> Optional[Tuple[str, Dict[str, Any]]]:
    from .app_tools import app_said
    from .browser_tools import browser_said
    from .builder_tools import automation_said
    from .knowledge_tools import knowledge_said
    from .loop_tools import loop_said
    from .mail_assistant_tools import mail_assistant_said
    from .personal_assistant_tools import personal_said
    from .photo_tools import photo_said
    from .brain_tools import brain_said, done_said, progress_said
    from .screen_tools import screen_said
    from .system_extra_tools import system_said
    from .voice_tools import voice_said
    from .research_extra_tools import research_said
    from .search_tools import search_said
    from .reliability_tools import restore_said
    from .privacy_tools import privacy_said, recovery_said
    from .file_check_tools import file_check_said
    from .site_tools import site_said
    from .custom_page_tools import page_add_said, page_named_said, page_said
    from .device_tools import device_said
    from .self_tools import self_said
    from .leaving_tools import leave_said
    from .business_tools import image_said
    from .doer_tools import doer_said
    from .night_tools import night_said
    from .jarvis_update_tools import update_said
    from .report_tools import report_said
    from .spending_tools import spending_said
    from .models3d_tools import model_named_said, model_said, print_match
    from .writer_tools import document_match, document_said
    from .about_tools import about_said
    from .sports_tools import sports_match

    # 2.2 camera mode: on and off, and the answer to what it just asked about ("it's my Keychron K2").
    from .camera_tools import camera_said

    camera = camera_said(message)
    if camera is not None:
        return camera

    # 2.2 Ultron mode: "activate Ultron mode" (asks first), "back to JARVIS".
    from .ultron_tools import ultron_said

    ultron = ultron_said(message)
    if ultron is not None:
        return ultron

    # Christmas mode: "Christmas mode", "let's get festive", "take off your Santa hat", and "yes" / "no thanks" to
    # "Want some Christmas music?" while it waits. ("It's Christmas" and "play Christmas music" aren't these.)
    from .christmas_tools import christmas_said

    christmas = christmas_said(message, context.get("settings_store") if context is not None else None)
    if christmas is not None:
        return christmas

    # The screen's own buttons and mood, said: "clear the view", "tidy the board", "set the mood to evening".
    from .stage_tools import stage_said

    # "Why didn't you do that?", "start Ollama", "get the coding model" -- none of them need the model.
    from .care_tools import care_said

    care = care_said(message)
    if care is not None:
        return care

    # "Open when I say wake up Jarvis", "stop listening when you're closed".
    from .wake_up_tools import wake_up_said

    opening = wake_up_said(message)
    if opening is not None:
        return opening

    # "Show my friends how you work": the diagram.
    from .how_it_works_tools import how_said

    how = how_said(message)
    if how is not None:
        return how

    # "Show mode", "I'm done showing", "study mode for 45 minutes".
    from .screen_mode_tools import screen_mode_said

    screen = screen_mode_said(message)
    if screen is not None:
        return screen

    # "What's new?", "is everything set up?", "my city is Chicago".
    from .getting_started_tools import started_said

    started = started_said(message)
    if started is not None:
        return started

    for pattern, command in _ASKED:
        if pattern.fullmatch(message or ""):
            return command

    stage = stage_said(message)
    if stage is not None:
        return stage

    # The cards on the main screen: "add a weather widget", "move the clock to the left", "edit my widgets".
    from .widget_tools import widget_match

    widget = await widget_match(message, context)
    if widget is not None:
        return widget

    from .personal_tools import timer_said

    timer = timer_said(message)
    if timer is not None:
        return timer

    # Sleep mode by voice or chat: the same presence.sleep() as the button ("activate sleep mode", "wake up").
    from .work_tools import sleep_said

    sleeping = sleep_said(message)
    if sleeping is not None:
        return sleeping

    # "Done with the landlord email": a to-do finished -- only if one matches, else
    # it's someone else's words (a checklist item, a project).
    finished = done_said(message)
    brain = context.get("brain") if context is not None else None
    if finished is not None and brain is not None and await brain.find_loop(finished[1]) is not None:
        return "close_loop", {"what": finished[1], "drop": finished[0] == "drop"}

    # "I saved $300", "I read another book": progress, if one of their goals fits it.
    progress = progress_said(message)
    goals = context.get("life_goals") if context is not None else None
    if (progress is not None and goals is not None
            and re.search(r"\d|\banother\b|\bone\s+more\b|\ban?\s+extra\b", progress, re.I)
            and await goals.find(progress) is not None):
        return "goal_checkin", {"update": progress}

    # "add 2 to water": a counter or number on one of their pages, if one has that name.
    adding = page_add_said(message)
    pages = context.get("custom_pages") if context is not None else None
    if adding is not None and pages is not None:
        hit = await pages.find_part(adding[0], kinds=("counter", "number"))
        if hit is not None:
            return "change_page", {"page": hit["page"]["title"], "part": hit["part"]["label"], "op": "add",
                                   "value": adding[1]}
    # "what's on my water page", "delete my water page": only when there's a page by that name.
    named = page_named_said(message)
    if named is not None and pages is not None:
        page = await pages.find(named[1])
        if page is not None:
            return named[0], {"page": page["title"]}

    # "change the rocket model so …": only when a 3D model has that name ("the chat model" is an AI model).
    named3d = model_named_said(message)
    shelf = context.get("models3d") if context is not None else None
    if named3d is not None and shelf is not None and await shelf.find(named3d[1]["model"]) is not None:
        return named3d
    # "I printed the dragon, it came out stuck": only a 3D model by that name ("I printed my boarding pass" is paper).
    printed = await print_match(message, shelf)
    if printed is not None:
        return printed

    # "add sunscreen to the packing list doc": only when JARVIS wrote a document by that name.
    document = await document_match(message, context.get("document_writer") if context is not None else None)
    if document is not None:
        return document

    # "Did the Bears win?", "follow the Yankees": only a team there are scores for.
    sport = await sports_match(message, context.get("sports") if context is not None else None)
    if sport is not None:
        return sport

    # "What's on Friday?", "add the dentist on Friday at 3pm to my calendar"; "cancel football this week" only
    # when there's an event by that name.
    from .calendar_tools import calendar_match

    calendar = await calendar_match(message, context.get("calendar") if context is not None else None)
    if calendar is not None:
        return calendar

    from .email_tools import email_search_said

    for matcher in (night_said, update_said, report_said, spending_said, recovery_said, email_search_said, about_said, leave_said, model_said, loop_said, document_said, mail_assistant_said, photo_said, image_said, doer_said, brain_said, screen_said, knowledge_said, automation_said, file_check_said, site_said, page_said, self_said, browser_said, personal_said, voice_said, research_said, search_said, restore_said, privacy_said, device_said, system_said):
        found = matcher(message)
        if found is not None:
            return found

    # "Open Spotify": an installed app, opened -- not left to the model, which
    # once said "Spotify is now open in your Chrome browser" and did nothing.
    launch = _LAUNCH.fullmatch(" ".join((message or "").strip().rstrip(".!?").split()))
    if launch is not None:
        import asyncio

        from ...systemmon.apps import shared_launcher

        name = launch.group("app").strip()
        known = await asyncio.get_event_loop().run_in_executor(None, shared_launcher().knows, name)
        if known:
            return "launch_app", {"name": name}

    found = app_said(message)
    if found is None:
        return None
    tool, arguments = found
    apps = context.get("apps_ui") if context is not None else None
    if apps is None or not apps.available()["ok"]:
        return None
    for key in ("app", "from_app", "to_app"):
        if key in arguments and await apps.find_window(arguments[key]) is None:
            return None                       # not an open window: someone else's words
    return tool, arguments
