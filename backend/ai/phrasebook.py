"""Everyday words and the command each one means, kept in one place so they can be checked (2.4).

JARVIS has rules that stop the model running a command nobody asked for. A rule that's too strict stops a
command somebody did ask for: "put that away" did nothing, because it doesn't say "screen" or "board". So:

  * SAID    -- words that must be let through to their command;
  * AT_ONCE -- words that must run their command straight away, without the model;
  * NOT     -- words that must not run it.

`check()` goes through all of them, and everything on the /help list. It needs no model, runs nothing and takes
a second or two. tests/test_phrases_table.py runs it before a release; services/self_check.py every night.
"""
from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

SAID: Tuple[Tuple[str, str], ...] = (
    ("put that away", "screen_view"), ("get rid of that", "screen_view"), ("bring that back", "screen_view"),
    ("take that down", "screen_view"), ("close that", "screen_view"), ("tidy up", "screen_view"),
    ("stop being so sleepy", "jarvis_mood"), ("act like it's morning", "jarvis_mood"), ("be sleepy", "jarvis_mood"),
    ("night mode", "jarvis_mood"), ("cheer up", "jarvis_mood"),
    ("anything new from Sam?", "summarise_inbox"), ("did anyone write to me today?", "summarise_inbox"),
    ("what's in my inbox", "summarise_inbox"), ("do I have any new mail", "summarise_inbox"),
    ("show me what you drew", "my_images"), ("show me my pictures", "my_images"),
    ("how far is Chicago", "navigation_view"), ("how do I get to the airport", "navigation_view"),
    ("what's my favorite color", "about_me"), ("what do you know about me", "about_me"), ("who am I", "about_me"),
    ("my favorite color is green, remember that", "tell_about_me"), ("is my birthday march 3? remember that", "tell_about_me"),
    ("I'm allergic to peanuts", "tell_about_me"),
    ("write me a story and put it on my desktop", "create_document"), ("make a word document about otters", "create_document"),
    ("make me a habit app", "make_page"), ("make me a page to track my water", "make_page"),
    ("stop telling me about new jarvis stuff", "jarvis_update_alerts"),
    ("play some music", "spotify_play"), ("put on some jazz", "spotify_play_music"), ("turn it down", "spotify_volume"),
    ("set a timer for ten minutes", "timer"), ("how much time is left", "timer"), ("pause the timer", "timer"),
    ("how long until Christmas", "how_long_until"), ("count down to my birthday", "add_countdown"),
    ("add a weather widget", "add_widget"), ("put my timers on the screen", "add_widget"),
    ("stick a clock card on my main screen", "add_widget"), ("edit my widgets", "my_widgets"),
    ("make the clock widget bigger", "change_widget"), ("remove the weather widget", "remove_widget"),
    ("take that card off my screen", "remove_widget"), ("use my gaming widgets", "widget_preset"),
    ("undo that", "undo_that"), ("good morning", "brain_brief"), ("what's the weather today?", "weather"),
    ("what's on this weekend?", "calendar_view"), ("am I free on friday", "calendar_view"),
    ("could you make me a little toy robot", "make_3d_model"), ("I want a keychain with my name on it", "make_3d_word"),
    ("make me a blue aurora for my phone", "make_images"), ("start Ollama", "start_ollama"),
    ("why didn't you do that?", "why_not"), ("download the coding model", "get_coding_model"),
    ("wake up, jarvis", "sleep_mode"), ("jarvis, wake up", "sleep_mode"), ("turn on wake up jarvis", "wake_launch"),
    ("show my mum how you work", "show_how_it_works"), ("how does jarvis work?", "show_how_it_works"),
    ("my friends are here, I'm showing them jarvis", "show_mode"), ("I need to study for an hour", "study_mode"),
    ("what homework is due", "due_soon"), ("what's new in jarvis?", "whats_new"), ("is everything set up right?", "check_setup"),
    ("my city is Chicago", "weather_place"), ("turn on the local ai", "start_ollama"),
    ("turn the volume up", "volume_control"), ("it's too dark in here", "smart_home_control"),
    ("what did we talk about yesterday?", "earlier_days"), ("when did we last talk about the printer?", "when_we_talked"),
)

AT_ONCE: Tuple[Tuple[str, str], ...] = (
    ("when I say movie night, dim the lights and then put on some music", "make_chain"),
    ("pick up where I left off", "open_worked_on"), ("what was I working on yesterday?", "worked_on"),
    ("pull up the essay I worked on on Tuesday", "open_worked_on"), ("open everything I worked on yesterday", "open_worked_on"),
    ("what routines do I have?", "list_chains"), ("stop the routine", "stop_chain"),
    ("what plugins do I have?", "list_plugins"), ("add the dice example plugin", "add_example_plugin"),
    ("turn on the virtual desk", "desk_mode"), ("stop watching my hands", "desk_mode"),
    ("put JARVIS online", "online_link_on"), ("take JARVIS offline", "online_link_off"),
    ("is JARVIS online?", "online_status"),
    ("cancel that order", "shop_cancel"), ("what have you ordered?", "shop_orders"),
    ("stop ordering on your own", "shop_alone"),
    ("which AI apps are connected?", "ai_apps_status"), ("disconnect the AI apps", "ai_apps_disconnect"),
    ("what's on my desk menu?", "desk_menu"),
    ("turn off the dice plugin", "plugin_off"),
    ("clear the view", "screen_view"), ("hide the results", "screen_view"), ("bring the results back", "screen_view"),
    ("stop being so sleepy", "jarvis_mood"), ("act like it's morning", "jarvis_mood"), ("set the mood to evening", "jarvis_mood"),
    ("add a weather widget", "add_widget"), ("put my timers on the screen", "add_widget"),
    ("make me a widget that counts my pushups today", "add_widget"), ("edit my widgets", "my_widgets"),
    ("remove the weather widget", "remove_widget"), ("make the clock widget bigger", "change_widget"),
    ("save my widgets as school day", "widget_preset"), ("pause the pasta timer", "timer"),
    ("wake up, jarvis", "sleep_mode"), ("open when I say wake up jarvis", "wake_launch"),
    ("show people a diagram of how you work", "show_how_it_works"),
    ("show mode", "show_mode"), ("I'm done showing", "show_mode"), ("study mode for 45 minutes", "study_mode"),
    ("done studying", "study_mode"), ("my study playlist is lo-fi beats", "study_playlist"), ("what's due this week?", "due_soon"),
    ("what's new?", "whats_new"), ("is everything set up?", "check_setup"), ("my city is Chicago", "weather_place"),
    ("start the timer again", "timer"), ("add a due soon widget", "add_widget"),
    ("which model are you using", "current_model"), ("run a check-up", "run_diagnostics"), ("start Ollama", "start_ollama"),
    ("show my PC stats", "pc_stats_panel"), ("hide the stats", "pc_stats_panel"),
    ("how's my PC's health?", "pc_health"), ("is my computer ok?", "pc_health"), ("check my PC", "pc_health"),
    ("where's my budget spreadsheet?", "find_files"), ("find the PDF I downloaded last week", "find_files"),
    ("find my photos from yesterday", "find_files"), ("find the file called invoice", "find_files"),
    ("show my drafts", "drafts_waiting"), ("what drafts do I have?", "drafts_waiting"),
    ("translate for me into Spanish", "live_translate"), ("be my French interpreter", "live_translate"),
    ("stop translating", "live_translate"),
    ("focus for 45 minutes on my essay", "start_focus_session"), ("start a focus session", "start_focus_session"),
    ("lock in for an hour", "start_focus_session"), ("stop focusing", "end_focus"),
    ("how long left of my focus session?", "focus_left"),
    ("turn on clipboard history", "clipboard_history"), ("what did I copy earlier?", "clipboard_history"),
    ("show my clipboard history", "clipboard_history"), ("copy number 2 again", "copy_clip_again"),
    ("clear my clipboard history", "clear_clipboard_history"),
    ("take a voice note", "voice_notes"), ("show my voice notes", "voice_notes"),
    ("read my last voice note", "voice_notes"),
    ("any weather alerts", "weather_alerts"), ("is there a tornado warning", "weather_alerts"),
    ("turn off weather alerts", "weather_alerts"),
    ("what's the news", "news_now"), ("headlines", "news_now"), ("news about SpaceX", "news_now"),
    ("what's the latest on the election", "news_now"),
    ("be my DJ", "dj"), ("stop the DJ", "dj"),       # "play something chill" too, once Spotify is connected
    ("what prices am I watching?", "price_watches"), ("what games do I have?", "list_games"),
    ("fun mode on", "fun_mode"), ("flip a coin", "flip_coin_roll_dice"), ("roll a d20", "flip_coin_roll_dice"),
    ("play rock paper scissors", "rock_paper_scissors"), ("ask me a trivia question", "trivia"),
    ("add a habit: read 20 minutes", "habits"), ("what are my streaks?", "habits"),
    ("send this to Claude Code", "send_to_claude_code"), ("battery levels", "device_batteries"), ("how much battery do my headphones have?", "device_batteries"),
    ("track 1Z999AA10123456784 as the new keyboard", "track_package"),
    ("tune the wake word", "tune_wake_word"), ("test my mic", "tune_wake_word"),
    ("show my command history", "command_history"), ("what did I ask you yesterday?", "command_history"),
    ("search my history for flights", "command_history"),
    ("did you crash?", "restart_info"), ("why did you restart?", "restart_info"),
    ("is the internet down?", "offline_status"), ("what still works offline?", "offline_status"),
    ("forget what's waiting", "offline_status"),
    ("send a screenshot to my phone", "screenshot_to_phone"), ("send number 2 to my phone", "file_to_phone"),
    ("send budget.xlsx to my phone", "file_to_phone"), ("show the phone drop", "phone_drop"),
    ("put Chrome on the left", "snap_window"), ("move Discord to my other screen", "snap_window"),
    ("VS Code and Chrome side by side", "side_by_side"), ("save this layout as coding", "window_layout"),
    ("set up my coding layout", "window_layout"), ("put the windows back", "windows_put_back"),
    ("Christmas mode", "christmas_mode"), ("let's get festive", "christmas_mode"), ("put on your Santa hat", "christmas_mode"),
    ("turn off Christmas mode", "christmas_mode"), ("Christmas is over", "christmas_mode"),
    ("where's Santa?", "santa_where"), ("has Santa left yet?", "santa_where"),
    ("how many presents has Santa delivered?", "santa_where"), ("show me the Santa tracker", "add_widget"),
)

NOT: Tuple[Tuple[str, str], ...] = (
    ("what's the capital of France", "summarise_inbox"), ("how far is the moon", "navigation_view"),
    ("how far along is the download", "navigation_view"), ("what's a good habit to have", "make_page"),
    ("tell me a story", "create_document"), ("what's new in the news", "jarvis_update_alerts"),
    ("what time is it", "timer"), ("my favourite colour is green", "about_me"), ("tell me a joke", "jarvis_mood"),
    ("make me laugh", "make_3d_model"), ("what's a good name for a dog", "make_3d_word"), ("make a plan for my day", "make_images"),
    ("plan a fun saturday in chicago", "timer"), ("what's the weather", "add_widget"), ("I'm done with my homework", "remove_widget"),
    ("show me a picture of a cat", "show_mode"), ("what does this study say", "study_mode"), ("the rent is due friday", "due_soon"),
    ("it's Christmas", "christmas_mode"), ("play Christmas music", "christmas_mode"),
    ("how many days until Christmas", "christmas_mode"),
)


class _None:
    """Stands in for the owner's widgets: there are none."""
    async def find(self, *_a: Any, **_k: Any) -> None:
        return None

    async def preset(self, *_a: Any) -> None:
        return None


async def check(registry: Any) -> Dict[str, Any]:
    """{"checked": how many, "broken": [{"said", "tool", "why"}]}. Only reads the rules: no command is run."""
    from ..services.camera_mode import ASIDE
    from ..services.help import SECTIONS
    from .tools.assist_phrases import assist_said
    from .tools.registry import ToolContext
    from .understand import asked_for

    broken: List[Dict[str, str]] = []
    checked = 0
    empty = ToolContext(widgets=_None())    # no lists, pages or widgets of the owner's: the same answer on any day

    def wrong(said: str, tool: str, why: str) -> None:
        if not any(b["said"] == said and b["tool"] == tool for b in broken):
            broken.append({"said": said, "tool": tool, "why": why})

    async def at_once(said: str) -> str:
        camera = ASIDE.set(True)            # "tell me about ..." is about what it sees while camera mode is on
        try:
            found = await assist_said(said, empty)
        except Exception as exc:
            return f"!{type(exc).__name__}"
        finally:
            ASIDE.reset(camera)
        return found[0] if found is not None else ""

    have = [(said, tool) for said, tool in SAID if registry.get(tool) is not None]
    for said, tool in have:
        checked += 1
        if not asked_for(tool, said) or not asked_for(tool, said.replace("'", "’")):
            wrong(said, tool, "my own rules stop it")
    for said, tool in NOT:
        checked += 1
        if registry.get(tool) is not None and asked_for(tool, said):
            wrong(said, tool, "it would run without being asked for")
    for said, tool in AT_ONCE:
        if registry.get(tool) is None:
            continue
        checked += 1
        got = await at_once(said)
        if got != tool:
            wrong(said, tool, f"it runs {got} instead" if got and got[0] != "!" else f"it fails ({got[1:]})" if got else "it isn't understood at once")
        await asyncio.sleep(0)
    for section in SECTIONS:
        if section.needs and registry.get(section.needs) is None:
            continue
        for line in section.lines:
            if registry.get(line.tool) is None:
                continue
            checked += 1
            got = await at_once(line.say)
            if got.startswith("!"):
                wrong(line.say, line.tool, f"it fails ({got[1:]})")
            elif got and got != line.tool and registry.get(got) is not None and (line.tool, got) not in SAME:
                wrong(line.say, line.tool, f"it runs {got} instead")
            elif not got and not asked_for(line.tool, line.say) and line.tool not in ONLY_WHILE:
                wrong(line.say, line.tool, "my own rules stop it")
            await asyncio.sleep(0)
    return {"checked": checked, "broken": broken}


# (the help list's command, another that does the same for those words)
SAME = frozenset({("open_panel", "launch_app"), ("create_schedule", "start_loop")})
# Only mean this while something is going on ("what's next?" in a workout).
ONLY_WHILE = frozenset({"next_exercise"})
