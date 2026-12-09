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

    for matcher in (loop_said, mail_assistant_said, photo_said, brain_said, screen_said, knowledge_said, automation_said, browser_said, personal_said, voice_said, research_said, search_said, system_said):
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
