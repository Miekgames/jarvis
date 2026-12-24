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


# 3.0 (the owner, 2026-12-23: "Never mind, just turn on camera mode.", "what are you doing? Activate the virtual desk.",
# "No, but activate ultra mode." went to the model): when the whole isn't a command, the last part may be -- after a
# short lead-in that doesn't change what it means. Not after "when I leave, …", "if …", "don't …", "tomorrow …".
_SPLIT = re.compile(r"[.?!]+\s+|,\s+")
_CHANGES_IT = re.compile(r"\b(?:don'?t|do\s+not|not|never(?!\s*mind)|if|when|whenever|unless|after|before|until|once|"
                         r"tomorrow|tonight|later|at|in|on|every|each|while|then)\b", re.I)
_FILLER = re.compile(r"^(?:(?:but|just|now|instead|please|so|and|okay|ok|alright|jarvis)[,\s]+)+", re.I)


def last_command_part(message: str) -> str:
    """The part after a short lead-in, to try on its own; "" when there's none to try."""
    text = " ".join((message or "").split())
    if not text or len(text.split()) > 20:
        return ""
    cuts = [m.end() for m in _SPLIT.finditer(text) if m.end() < len(text)]
    for cut in cuts:                                   # the longest remainder first
        lead, rest = text[:cut], _FILLER.sub("", text[cut:]).strip()
        if len(lead.split()) > 7 or _CHANGES_IT.search(lead) or len(rest.split()) < 2:
            continue
        return rest
    return ""


async def assist_said(message: str, context) -> Optional[Tuple[str, Dict[str, Any]]]:
    found = await _assist_said_whole(message, context)
    if found is not None:
        return found
    rest = last_command_part(message)
    if rest and not (context is not None and context.get("dictation") is not None
                     and getattr(context.get("dictation"), "on", False)):
        return await _assist_said_whole(rest, context)
    return None


async def _assist_said_whole(message: str, context) -> Optional[Tuple[str, Dict[str, Any]]]:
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

    # 3.0 (the owner's list 71): while dictation is on, what the owner says is typed (only "stop dictating" isn't);
    # "type this: …", "dictate into this", "type what I say next". First, so dictated words aren't read as commands.
    from .dictation_tools import dictation_said

    dictated = dictation_said(message, context.get("dictation") if context is not None else None)
    if dictated is not None:
        return dictated

    # 3.0 (the owner's list 74 and 75): the alarm ringing ("snooze", "I'm up"), "wake me up at 7", "goodnight".
    from .routine_tools import routine_said

    routine = routine_said(message, context.get("wake_routine") if context is not None else None)
    if routine is not None:
        return routine

    # 3.0 online: "put JARVIS online" (asks first), "take JARVIS offline", "is JARVIS online?".
    from .online_tools import online_said

    online = online_said(message)
    if online is not None:
        return online

    # 3.0 (the owner's list 22): "show my PC stats", "hide the stats", "how's my PC's health?".
    from .pc_health_tools import pc_said

    pc = pc_said(message)
    if pc is not None:
        return pc

    # 3.0 (the owner's list 25): "translate for me into Spanish", "stop translating".
    from .translate_tools import translate_said

    translating = translate_said(message)
    if translating is not None:
        return translating

    # 3.0 (the owner's list 24): "show my drafts".
    from .draft_tools import drafts_said

    drafted = drafts_said(message)
    if drafted is not None:
        return drafted

    # 3.0 (the owner's list 23): "where's my budget spreadsheet?", "find the PDF I downloaded last week".
    from ...services.file_finder import file_said

    found_file = file_said(message)
    if found_file is not None:
        return found_file

    # 3.0 (the owner's list 81): "where are my keys?" -- when the camera is on, or they're in a kept room picture.
    from .room_tools import room_said

    room = room_said(message, context.get("room_memory") if context is not None else None,
                     context.get("camera") if context is not None else None)
    if room is not None:
        return room

    # 3.0 (the owner's list 50): "fun mode on", "flip a coin", "roll a d20", "rock paper scissors", "quiz me" -- and
    # the answer to the game that's waiting ("rock", "B"), first, so it isn't read as something else.
    from .fun_tools import fun_said

    played = fun_said(message, context.get("fun") if context is not None else None)
    if played is not None:
        return played

    # 3.0 (the owner's list 49): "add a habit: read 20 minutes", "what are my streaks?" -- and, for a habit the
    # owner tracks, "mark reading done", "I meditated today", "how's my reading streak?".
    from .habit_tools import habit_did, habit_said, might_be_habit

    habitual = habit_said(message)
    if habitual is not None:
        return habitual
    focus = context.get("focus") if context is not None else None
    if focus is not None and might_be_habit(message):
        try:
            habitual = habit_did(message, await focus.habits())
        except Exception:
            habitual = None
        if habitual is not None:
            return habitual

    # 3.0 (the owner's list 48): "send this to Claude Code", "ask Claude Code to fix the login bug".
    from .claude_handoff_tools import handoff_said

    handed = handoff_said(message)
    if handed is not None:
        return handed

    # 3.0 (the owner's list 47): "battery levels", "how much battery do my headphones have?".
    from .battery_tools import battery_said

    powered = battery_said(message)
    if powered is not None:
        return powered

    # 3.0 (the owner's list 46): "play Elden Ring", "what games do I have?" -- only an installed game's name.
    from .game_tools import games_said, might_be_games

    if might_be_games(message):
        import asyncio

        library = context.get("game_library") if context is not None else None
        gamed = await asyncio.get_event_loop().run_in_executor(None, games_said, message, library)
        if gamed is not None:
            return gamed

    # 3.0 (the owner's list 42): "watch the price of https://...", "what prices am I watching?".
    from .price_watch_tools import price_said

    priced = price_said(message)
    if priced is not None:
        return priced

    # 3.0 (the owner's list 41): "track 1Z999AA10123456784 as the new keyboard", "stop tracking the keyboard package".
    from .package_tools import track_said

    tracking = track_said(message)
    if tracking is not None:
        return tracking

    # 3.0 (the owner's list 39, 52): "tune the wake word", "test my mic".
    from .wake_tuning_tools import tune_said

    tuning = tune_said(message)
    if tuning is not None:
        return tuning

    # 3.0 (the owner's list 38): "show my command history", "what did I ask you yesterday?".
    from .command_history_tools import history_said

    asked_before = history_said(message)
    if asked_before is not None:
        return asked_before

    # 3.0 (the owner's list 37): "is the internet down?", "what still works offline?", "forget what's waiting".
    from .offline_tools import offline_said

    unplugged = offline_said(message)
    if unplugged is not None:
        return unplugged

    # 3.0 (the owner's list 36): "did you crash?", "why did you restart?".
    from .crash_tools import crash_said

    crashed = crash_said(message)
    if crashed is not None:
        return crashed

    # 3.0 (the owner's list 34, 35): "send a screenshot to my phone", "send number 2 to my phone".
    from .phone_drop_tools import drop_said

    dropped = drop_said(message)
    if dropped is not None:
        return dropped

    # 3.0 (the owner's list 33): "put Chrome on the left", "save this layout as coding", "put them back".
    from .window_layout_tools import layout_said

    arranged = layout_said(message)
    if arranged is not None:
        if arranged[0] == "snap_window":
            # "move the core to the left" is JARVIS's own screen (61), not a window called "the core".
            from .layout_tools import layout_said as core_layout_said

            core = core_layout_said(message)
            if core is not None:
                return core
            # "move the music to the right": a card on JARVIS's own screen by that name goes first.
            from .widget_tools import widget_match

            card = await widget_match(message, context)
            if card is not None:
                return card
        return arranged

    # 3.0 (the owner's list 32): "be my DJ", "more like this" (while the DJ is on). With Spotify connected the
    # music phrases ask first (workout_tools); this is for when it isn't (the DJ says so) and the DJ's own words.
    from .dj_tools import dj_said

    dj = context.get("dj") if context is not None else None
    djed = dj_said(message, active=getattr(dj, "session", None) is not None)
    if djed is not None:
        # "play some music" without Spotify connected is left for whatever else can play music; "be my DJ" isn't.
        spotify = context.get("spotify") if context is not None else None
        try:
            linked = spotify is not None and await spotify.connected()
        except Exception:
            linked = False
        if linked or re.search(r"\bdj\b", message, re.I):
            return djed

    # 3.0 (the owner's list 31): "what's the news?", "headlines", "news about SpaceX".
    from .news_tools import news_said

    news = news_said(message)
    if news is not None:
        return news

    # 3.0 (the owner's list 30): "any weather alerts?", "turn off weather alerts".
    from .weather_alert_tools import weather_alert_said

    warned = weather_alert_said(message)
    if warned is not None:
        return warned

    # 3.0 (the owner's list 28): "take a voice note", "show my voice notes", "read my last voice note".
    from .voice_note_tools import voice_note_said

    noted = voice_note_said(message)
    if noted is not None:
        return noted

    # 3.0 (the owner's list 27): "turn on clipboard history", "what did I copy earlier?", "clear my clipboard history".
    from .clipboard_history_tools import clip_said

    clipped = clip_said(message)
    if clipped is not None:
        return clipped

    # 3.0 (the owner's list 26): "focus for 45 minutes on my essay", "stop focusing", "how long left?".
    from .focus_guard_tools import focus_said

    focusing = focus_said(message, context.get("focus_guard") if context is not None else None)
    if focusing is not None:
        return focusing

    # 3.0 AI apps: "which AI apps are connected?", "disconnect the AI apps".
    from .ai_apps_tools import ai_apps_said

    apps = ai_apps_said(message)
    if apps is not None:
        return apps

    # 3.0 ordering: "order coffee pods from the practice shop", "cancel that order", "what have you ordered?".
    from .shopping_tools import shopping_said

    shop = shopping_said(message, context.get("shopping") if context is not None else None)
    if shop is not None:
        return shop

    # 3.0 the virtual desk: "turn on the virtual desk", "stop watching my hands", its menu.
    from .desk_tools import desk_said

    desk = desk_said(message)
    if desk is not None:
        return desk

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
    # "Where's Santa?": said from Google's Santa Tracker ("show me the Santa tracker" is the widget, below).
    from .christmas_tools import santa_said

    santa = santa_said(message)
    if santa is not None:
        return santa

    # 3.0 (51, 55, 56): live TV's channels, scheduled messages, and God's eye view.
    from .globe_tools import globe_said
    from .live_tv_tools import tv_said
    from .scheduled_message_tools import scheduled_said
    from .brain_view_tools import brain_view_said
    from .face_tools import face_said
    from .home_look_tools import look_said
    from .layout_tools import layout_said as core_layout_said
    from .task_board_tools import board_said

    for said_here in (globe_said, tv_said, scheduled_said, brain_view_said, face_said, look_said, core_layout_said,
                      board_said):
        found = said_here(message)
        if found is not None:
            return found

    # Self-upgrade (67): "build an add-on that ...", "stop the add-on", and "yep" / "not now" while one waits.
    from .addon_tools import addon_said

    addon = addon_said(message, context.get("addon_builder") if context is not None else None)
    if addon is not None:
        return addon

    # The outing planner (68): "plan a night out in Leeds", "find somewhere for dinner near York", "show me more".
    from .outing_tools import outing_said

    outing = outing_said(message, context.get("outings") if context is not None else None)
    if outing is not None:
        return outing

    # The song finder (69): "what's the song that goes …", "find the song about …".
    from .song_finder_tools import song_said

    song = song_said(message)
    if song is not None:
        return song

    # Video breakdown (70): "break down this video <link>", "summarise this transcript: …".
    from .video_tools import video_said

    video = video_said(message)
    if video is not None:
        return video

    # Quick maths and conversions (79): "how many km in 5 miles", "$20 in euros", "square root of 144", "20% tip on 45".
    from .quick_math_tools import quick_math_said

    maths = quick_math_said(message)
    if maths is not None:
        return maths

    # Clip that (73): "Jarvis, clip that", "save the last 30 seconds".
    from .clip_tools import clip_said

    clipped = clip_said(message)
    if clipped is not None:
        return clipped

    # GitHub watcher, backups, holiday themes, the weekly report (76, 77, 78, 80).
    from .upkeep_tools import upkeep_said

    upkeep = upkeep_said(message)
    if upkeep is not None:
        return upkeep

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

    # "What did we talk about yesterday?", "when did we last talk about the printer?" (3.0).
    from .days_tools import days_said

    day = days_said(message)
    if day is not None:
        return day

    # "Pick up where I left off", "pull up the essay I worked on Tuesday", "what have I been working on?" (3.0).
    from .worked_on_tools import work_said

    work = work_said(message)
    if work is not None:
        return work

    # Routines (3.0): "when I say set up for homework, ...", "what routines do I have?", "set up for homework".
    from .chain_tools import chain_said

    routine = await chain_said(message, context)
    if routine is not None:
        return routine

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

    # 3.0 (83): "switch to my Beats" -- the sound moves there (only when it's a speaker the PC has or a paired one).
    from .sound_words import sound_match

    sound = await sound_match(message)
    if sound is not None:
        return sound

    # Smart plugs (Smart Life / Tuya): "turn off the desk lamp" -- only the owner's own plugs by name.
    from .smart_plug_tools import plug_match

    plugged = await plug_match(message, context.get("smart_plugs") if context is not None else None)
    if plugged is not None:
        return plugged

    from .email_tools import email_search_said
    from .everyday_phrases import everyday_said       # 3.0 (the tester's list): timers, the weather, ... last
    from .quick_search_tools import quick_search_said  # 3.0 (89): "search YouTube for X" opens the results
    from .phone_alert_tools import phone_alert_said    # 3.0 (87): phone notifications on the screen
    from .downloads_tidy_tools import tidy_said        # 3.0 (88): the Downloads cleaner
    from .read_aloud_tools import read_said            # 3.0 (85): "read it to me"
    from .tab_words import tab_said                    # 3.0 (86): "close my YouTube tabs", "reopen what I closed"
    from .screen_record_tools import record_said       # 3.0 (84): "record my screen" ... "stop recording"

    for matcher in (night_said, update_said, report_said, spending_said, recovery_said, email_search_said, about_said, leave_said, model_said, tidy_said, loop_said, document_said, mail_assistant_said, photo_said, image_said, doer_said, brain_said, screen_said, knowledge_said, automation_said, file_check_said, quick_search_said, phone_alert_said, read_said, tab_said, record_said, site_said, page_said, self_said, browser_said, personal_said, voice_said, research_said, search_said, restore_said, privacy_said, device_said, system_said, everyday_said):
        found = matcher(message)
        if found is not None:
            return found

    # Plugins (3.0): "turn on the dice plugin", and a plugin's own words once it's on ("roll 2d6") -- after
    # JARVIS's own, so a plugin never takes over something JARVIS already understands.
    from .plugin_tools import plugin_said

    plugged = plugin_said(message, context)
    if plugged is not None:
        return plugged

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
