"""Understanding a request however it's put.

JARVIS does a request straight away when it's said one of the ways it knows:
"check off eggs", "remind me at 7 to call Dad". Put any other way, like
"stop bugging me about water", "skip this song" or "hows my pc doing", it went
to the model with only the eight tools whose descriptions shared a word with
it. "Bugging", "song" and "doing" share none with the right tools, so the
model did nothing or the wrong thing. Of 43 casually worded requests, 29 were
understood.

So the model does two small jobs that it does reliably, one at a time:

1. Which command? It sees every command JARVIS has, numbered, each with one
   way to say it (the /help list), and answers with a number and the request
   reworded the way that command is said. The rewording goes through the same
   plain phrases as anything typed.
2. With what details? If the rewording still isn't a plain phrase, the model
   gets only that one command's parameters and fills them in, and the command
   runs. Handed the right tool among eight, the model still answered "what's
   the time in London" from memory, and got it wrong.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger("jarvis.understand")

# Ways to say things that the /help list doesn't show, for commands people
# word in many ways.
EXTRA: Tuple[Tuple[str, str], ...] = (
    ("skip this song", "media_control"),
    ("how's my PC doing?", "system_status"),
    ("tick off push ups on my workout list", "check_off"),
    ("what's left on my workout list?", "show_checklists"),
    ("stop the water loop", "stop_loop"),
    ("what's the weather today?", "weather"),
    ("remind me in 20 minutes to take the pizza out", "schedule_notification"),
    ("search Amazon for a wall clock in your browser", "browser_open"),
    # Asking what there is: "what countdowns do I have" added one (the example's), "what research have I done"
    # searched for the example's topic.
    ("what countdowns do I have?", "list_countdowns"),
    ("what automations do I have?", "list_automations"),
    ("what's scheduled?", "list_schedules"),
    ("what reminders do I have?", "list_reminders"),
    ("what research have I done?", "research_projects"),
    ("what day is it on Christmas?", "how_long_until"),
    ("undo that", "undo_setting"),
)

# Commands that stop, remove or undo something run only when the owner's own
# words say so. A rewording must never turn "I'm done with my workout list"
# into "delete my workout list".
UNDOING_TOOLS = frozenset({
    "delete_checklist", "remove_from_checklist", "delete_file", "trash", "delete_schedule", "remove_countdown",
    "cancel_reminder", "forget", "discord_unpair", "discord_switch", "discord_hang_up", "stop_all_tasks",
    "power_control", "sleep_mode", "stop_loop", "pause_loop", "stop_task", "stop_research_watch", "stop_away_work",
    "stop_building", "stop_agent", "close_app", "memory_cleanup", "rollback_code_change", "discard_edit",
    "discard_mail_reply", "life_goal_status", "reset_checklist", "undo_edit", "undo_setting",
    "delete_page", "delete_3d_model", "forget_about_me", "forget_place", "forget_lesson", "leaving_remove",
    "remove_bookmark", "unblock_site",
})
# These lose something kept (a page, a model, what JARVIS knows) or lift a block, so a passing "don't" or "done"
# isn't enough: "I'm done with my lego page for now" isn't "delete it", "I don't go to that gym anymore" isn't
# "forget it", "reddit is fine to look at now" isn't "unblock it".
_DELETING = r"delete|remove|get\s+rid\s+of|erase|trash|bin|wipe|scrap"
_UNDO_WORDS_FOR = {
    "delete_page": re.compile(rf"\b(?:{_DELETING})\b", re.I),
    "delete_3d_model": re.compile(rf"\b(?:{_DELETING})\b", re.I),
    "remove_bookmark": re.compile(rf"\b(?:{_DELETING}|un-?bookmark)\b", re.I),
    "forget_about_me": re.compile(rf"\b(?:forget|{_DELETING}|clear)\b", re.I),
    "forget_place": re.compile(rf"\b(?:forget|{_DELETING})\b", re.I),
    "forget_lesson": re.compile(rf"\b(?:forget|{_DELETING}|drop|unlearn)\b", re.I),
    "leaving_remove": re.compile(rf"\b(?:{_DELETING}|take\s+\S+(?:\s+\S+)?\s+off|drop|stop\s+(?:checking|reminding)|"
                                 rf"no\s+longer\s+(?:check|remind))\b", re.I),
    # "Activate sleep mode" is asking for it as much as "turn the screen off" is.
    "sleep_mode": re.compile(r"\b(?:sleep|asleep|wake|awake|nap|night\s+night|stop|turn\s+(?:it\s+)?off|"
                             r"screen\s+off|monitor\s+off|standby)\b", re.I),
    "unblock_site": re.compile(r"\b(?:un-?block|allow|stop\s+blocking|lift\s+the\s+block|remove\s+the\s+block|"
                               r"let\s+me\s+(?:on|use|visit|go\s+(?:on|to)|open|see))\b", re.I),
}
_UNDOING_WORDS = re.compile(
    r"\b(?:delete|remove|get\s+rid|cancel|stop|quit|forget|clear|erase|drop|trash|unpair|shut|turn\s+(?:it\s+)?off|"
    r"switch\s+off|close|kill|end|hang\s+up|reset|uncheck|untick|undo|discard|pause|enough|no\s+more|don'?t)\b", re.I)

# Commands that start, send or make something run only when the owner's own
# words ask for that kind of thing. "Give me a quick 20 minute upper body
# workout" started a Claude Code project; "write a short happy birthday text
# for my mom" became a grocery checklist; "why does my phone battery drain
# faster in the cold?" got the weather on Mount Cold.
_ASKS_FOR = {
    "start_project": r"\b(?:build|make|create|code|program|develop|work\s+on|finish|fix)\b.*\b(?:app|apps|website|site|"
                     r"web\s*page|game|bot|program|script|tool|tracker|extension|project|dashboard|calculator|"
                     r"clone|api|server|plugin)\b",
    "start_away_work": r"\b(?:away|while\s+i'?m|gone|out)\b",
    "build_automation": r"\b(?:when|whenever|every\s+time|each\s+time|automat\w*|if\s+i)\b",
    "create_schedule": r"\b(?:every|each|daily|weekly|hourly|monthly|weekday|weekend|morning|evening|night)\b",
    "start_loop": r"\b(?:every|each|hourly|keep|repeat\w*|until|loop)\b",
    "watch_topic": r"\b(?:every|each|daily|weekly|watch|keep\s+an\s+eye|track|follow)\b",
    "deep_research": r"\b(?:research|look\s+into|dig\s+into|find\s+out|investigate|study)\b",
    "quick_research": r"\b(?:research|look\s+into|look\s+up|dig\s+into|find\s+out|investigate|study|sources?|compare)\b",
    "research_topic": r"\b(?:research|look\s+into|dig\s+into|find\s+out|investigate|study)\b",
    # "Help me write an email to my boss" is drafting, not sending.
    # Working another app takes words that ask for something to be done in it.
    "use_app": r"\b(?:click|press|type|fill(?:\s+in)?|put|enter|write|select|choose|save|work\s+out|go\s+to|tick)\b"
               r".*\b(?:in|on|into|using)\s+(?:my\s+|the\s+)?[\w.&'+-]{2,}"
               r"|^\s*(?:please\s+)?(?:in|on|using)\s+(?:my\s+|the\s+)?[\w.&'+-]+(?:\s+[\w.&'+-]+){0,3},?\s+(?:please\s+)?"
               r"(?:click|press|type|fill(?:\s+in)?|put|enter|write|select|choose|save|work\s+out|go\s+to|tick)\b"
               r"|\buse\s+(?:my\s+|the\s+)?(?:[\w.&'+-]+\s+){0,3}[\w.&'+-]{2,}\s+to\b",
    # A fact about a thing, not advice: "what should I pack for Chicago?" went to
    # Wikipedia, which had no article, and that was the whole answer.
    "wikipedia_lookup": r"\b(?:tell\s+me\s+about|who\s+(?:is|was|were|are)|what\s+(?:is|was|are|were)\b|what's\s+(?:a|an|the)\b"
                        r"|wiki(?:pedia)?|history\s+of|when\s+(?:was|did|were)\b|where\s+(?:is|was)\b"
                        r"|how\s+(?:tall|old|big|far|long|many|much|deep|high)\b|look\s+up)",
    # "...once you're done, email the results to sam@...": not only at the start.
    "send_email": r"\b(?:send|reply|respond|forward)\b|^email\s+(?!about\b)"
                  r"|\be-?mail\s+(?:it|them|this|that|these|those|me|him|her|us|the\s+\w+)\b(?=[^.?!\n]{0,80}\bto\b)"
                  r"|\be-?mail\b[^.?!\n]{0,80}\bto\s+[\w.+-]+@",
    "send_mail_reply": r"\b(?:send|reply|respond)\b",
    "discord_call": r"\b(?:call|ring|phone)\b",
    "make_checklist": r"\b(?:list|checklist|check\s*list)\b",
    "add_to_checklist": r"\b(?:list|checklist|check\s*list|groceries|grocery)\b",
    "set_mode": r"\bmode\b",
    "power_control": r"\b(?:shut\s*down|restart|reboot|sleep|hibernate|log\s*off|lock)\b",
    "mail_replies_waiting": r"\b(?:repl(?:y|ies)|email|mail|drafts?)\b",
    "weather": r"\b(?:weather|rain\w*|snow\w*|sunny|forecast|temperature|umbrella|jacket|coat|hot|warm|degrees|"
               r"windy|storm\w*|cold\s+(?:out|outside|today|tomorrow))\b",
    "define_word": r"\b(?:define|definition|meaning|mean)\b",
    "send_file_to_device": r"\b(?:send|share)\b",
    "discord_send_project": r"\b(?:send|share)\b",
    # Read-only, but a wrong answer: "how long should i rest between sets" got
    # the goals; "should i stretch before or after lifting", "what to do next".
    "what_should_i_do_next": r"\b(?:what\s+(?:should|do)\s+i\s+do|do\s+next|next\s+thing|now\s+what|supposed\s+to\s+do)\b",
    "plan_my_day": r"\bplan\s+(?:out\s+)?(?:my|the)\s+(?:day|morning|afternoon|evening|week)\b|\bmy\s+day\b",
    # Sets reminders: only when asked to plan a stretch of time.
    "plan_my_time": r"\b(?:plan|organi[sz]e|sort\s+out)\b.*\b(?:day|morning|afternoon|evening|tonight|night|tomorrow|today)\b",
    "camera_mode": r"\bcamera\b",
    "camera_highlight": r"\b(?:highlight|outline|circle|mark|point\s+(?:at|to|out))\b",
    "ultron_mode": r"\b(?:ultron|jarvis\s+mode|back\s+to\s+(?:jarvis|normal))\b",
    "camera_learn_more": r"\b(?:it'?s|that'?s|this\s+is|look\s+(?:it|that)\s+up|tell\s+me\s+(?:more\s+)?about|what\s+is)\b",
    "follow_ups": r"\b(?:follow(?:ing)?[\s-]?ups?|ask(?:ing)?\s+(?:me\s+)?(?:about|how))\b",
    "life_goals": r"\bgoals?\b",
    "goal_progress": r"\bgoals?\b",
    "set_life_goal": r"\b(?:goal|aim|want\s+to|wanna|trying\s+to|plan\s+to|by\s+(?:next|the\s+end|summer|winter|"
                     r"spring|fall|january|february|march|april|may|june|july|august|september|october|november|"
                     r"december|\d))\b",
    # Progress is something done or a number, not "how's it coming along?".
    "goal_checkin": r"\d|\b(?:did|done|finished|completed|saved|ran|read|lost|another|more|reached|put|added|paid)\b",
    "ask_brain": r"\b(?:did\s+i|i\s+said|i\s+told|i\s+wrote|i\s+noted|my\s+notes?|second\s+brain|my\s+brain|remember\s+when)\b",
    "system_status": r"\b(?:pc|computer|cpu|ram|memory|disk|drive|gpu|laptop|machine|system|fans?|temps?|"
                     r"temperature|slow|lag\w*|usage)\b",
    # JARVIS's own setup, not the PC: "find which apps use the most memory" was taken for it.
    "run_diagnostics": r"\b(?:diagnos\w*|broken|wrong|not\s+working|isn'?t\s+working|repair|setup|set\s+up|"
                       r"self[\s-]?test|health\s*check|check\s*up|what'?s\s+failing)\b",
    "team_task": r"\bagents?\b|\bteam\b",
    "run_agent": r"\bagents?\b",
    # Stage 7: publishing, going back and fixing only when the owner's words ask for them.
    "deploy_site": r"\b(?:deploy\w*|publish\w*|online|github|pages|host\w*|go\s+live|put\s+(?:it\s+)?up|"
                   r"live\s+site)\b",
    "restore_project": r"\b(?:restore|go(?:ing)?\s+back|put\s+(?:it\s+)?back|undo|revert|roll\s*back|"
                       r"snapshot|backup|before\s+(?:you|the|my|i))\b",
    "fix_project": r"\b(?:fix\w*|repair|failing|fails?|broken|tests?|retest|build|does\s*n[o']?t\s+work|"
                   r"check\s+(?:it|that|the|my)|works?)\b",
    "build_iphone_app": r"\b(?:iphone|ios|ipa|ipad|sideload\w*|altstore|native\s+app)\b",
    "make_installable": r"\b(?:install\w*|home\s*screen|pwa|offline|phone\s+app|app\s+on\s+my\s+phone|"
                        r"web\s*app)\b",
    "package_desktop_app": r"\b(?:exe|executable|package\w*|windows\s+app|desktop\s+app|installer|"
                           r"pyinstaller|run\s+on\s+(?:my\s+)?(?:pc|windows))\b",
    "calendar_view": r"\b(?:calendar|schedule|meetings?|appointments?|events?|busy|free|on\s+(?:today|tomorrow|"
                     r"monday|tuesday|wednesday|thursday|friday|saturday|sunday))\b",
    # A workout starts, music plays and Spotify connects only when asked.
    # Starting one, not asking for one: "give me a 20 minute upper body workout" is advice.
    "start_workout": r"\b(?:time\s+to\s+(?:work\s*out|lift|train|exercise|hit\s+the\s+gym)|start\s+(?:my\s+|a\s+|the\s+)?"
                     r"(?:workout|gym\s+session|training\s+session|session)|let'?s\s+(?:work\s*out|lift|train|go\s+to\s+the\s+gym)"
                     r"|i'?m\s+(?:at\s+the\s+gym|working\s+out|about\s+to\s+work\s*out|going\s+to\s+work\s*out)"
                     r"|begin\s+(?:my\s+)?workout|workout\s+mode|gym\s+time"
                     r"|(?:it'?s|today\s+is|start|let'?s\s+do)\s+(?:my\s+)?\w+(?:\s+body)?\s+day)\b",
    "split_workout": r"\b(?:split|divide|break\s+up|separate|organi[sz]e|sort)\b.*\b(?:workout|routine|exercises|"
                     r"lifts|training)\b|\b(?:workout|routine)\b.*\b(?:split|days?)\b",
    "set_workout_playlist": r"\b(?:my\s+(?:workout|gym|lifting)\s+playlist\s+is|(?:use|set|make)\b.*\b(?:as|for)\s+(?:my\s+)?"
                            r"(?:workout|gym)\s+(?:playlist|music)|(?:workout|gym)\s+playlist\s+(?:to|should\s+be))",
    "rest_timer": r"\b(?:rest|break)\s+(?:for\s+)?\d+|\brest\s+timer\b|\b(?:start|set)\s+(?:a\s+|my\s+)?rest\b"
                  r"|\btime\s+my\s+rest\b|\b\d+\s*(?:s|sec|secs|seconds|minutes?|mins?)\s+(?:of\s+)?rest\b",
    # Playing, pausing, skipping -- "kill spotify" closes the app instead.
    "security_lockdown": r"\block\s*(?:yourself\s+)?down\b|\blockdown\b|\bemergency\s+stop\b|\bfreeze\b|\bkill\s+switch\b",
    "security_unlock": r"\bunlock\b|\bunfreeze\b|\b(?:end|lift)\s+(?:the\s+)?lockdown\b",
    "guardian_ai": r"\bguardian\b",
    "do_on_pc": r"\b(?:on|using)\s+my\s+(?:pc|computer|desktop)\b|\buse\s+my\s+(?:pc|computer|mouse)\b|\btake\s+(?:control|over)\b",
    "remote_enable": r"\bremote\s+control\b",
    "pc_screenshot": r"\b(?:screen|screenshot|desktop)\b",
    "spotify_control": r"^(?!.*\b(?:kill|close|quit|exit|shut)\b).*\bspotify\b",
    # One of JARVIS's own jobs: "kill spotify" is an app to close, not a task to stop.
    "stop_task": r"\b(?:tasks?|research\w*|project|build\w*|jobs?|background|running|download\w*|that\s+one"
                 r"|the\s+[\w ]{1,30}?\s+one|it|that|this)\b",
    "what_went_wrong": r"\b(?:went\s+wrong|go(?:ne)?\s+wrong|mistakes?|errors?\s+(?:have\s+you|did\s+you|lately)"
                       r"|fail(?:ed|ures?)\s+(?:lately|this\s+week|recently)|mess(?:ed)?\s+up|screw(?:ed)?\s+up"
                       r"|what\s+did\s+you\s+get\s+wrong|self[- ]review)\b",
    "spotify_play": r"\b(?:play|put\s+on|start)\b",
    "spotify_play_music": r"\b(?:play|put\s+on)\b",
    "spotify_volume": r"\b(?:volume|louder|quieter|softer|turn\s+(?:it|the\s+music|spotify)\s+(?:up|down)|turn\s+(?:up|down))\b",
    "spotify_shuffle": r"\bshuffl",
    "spotify_queue": r"\b(?:queue|cue|next|up\s+next)\b",
    "spotify_like": r"\b(?:like|likes|liked|unlike|save|saved|unsave|heart|love|favou?rites?|library)\b",
    "connect_spotify": r"\bspotify\b",
    "make_images": r"\b(?:make|create|generate|design|render|paint)\b.*\b(?:images?|pictures?|wallpapers?|backgrounds?|art)\b",
    "auto_reset_checklist": r"\b(?:reset|untick|uncheck|clear)\w*\b",
    "log_set": r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)\b",
    # "Translate good morning into spanish" isn't the morning brief.
    "brain_brief": r"^(?:hey\s+)?(?:jarvis[,\s]+)?(?:good\s+(?:morning|night|evening)|morning|night)\b|\bbrief(?:ing)?\b|"
                   r"\bwrap[\s-]?up\b|\b(?:weekly\s+)?review\b|\bjournal\b|\bsummar\w+\s+(?:my|the)\s+(?:day|week)\b",
    # "How do I fix a squeaky door" is a question, not "what do you know about Sam?".
    "knowledge_about": r"\b(?:know\s+about|knowledge|connected|connection|linked|related\s+to|who\s+is\s+\w+\s+to\s+me)\b",
    "how_long_until": r"\b(?:until|till|til|days?\s+(?:to|left|before)|countdown|how\s+(?:long|many\s+\w+)\s+(?:until|till|before|to))\b"
                      # "What day is it on Christmas?": worked out, not guessed ("Saturday, 23 December").
                      r"|\bwhat\s+(?:day|date)\s+(?:is|does|will)\s+(?:it\s+on\s+)?(?!it\b|today\b|tomorrow\b|this\b|that\b|the\b)[\w']{3,}",
    # Found by saying everyday things to it (2026-12-18): each of these ran for words that never asked for it.
    "add_countdown": r"^(?!.*\b(?:what|which|list|show|any|how\s+many)\b[^.?!]*\bcount\s*downs\b).*"
                     r"\b(?:count\s*(?:ing\s+)?downs?|days\s+(?:until|till|til|to))\b",
    "tell_about_me": r"^(?!\s*(?:what|what's|who|who's|where|why|how|which|are\s+you|do\s+you|did\s+you|is|does"
                     r"|when\s+(?:do|does|did|is|are|was|were|will|can|should))\b).+",
    "ask_specialist": r"\b(?:specialist|expert|(?:maths?|mathematics|physics|engineering|science|coding|programming|medical|"
                      r"health)\s+(?:model|ai|one|brain))\b",
    "make_page": r"\b(?:pages?|track(?:er|ers|ing|s)?|counters?|dashboards?|screens?|logs?|journal|planner|scoreboard)\b",
    "create_document": r"\b(?:documents?|docs?|docx|word|pdfs?|spreadsheets?|excel|xlsx|csv|files?|letters?|essays?|reports?|"
                       r"resumes?|cvs?|memos?|invoices?|contracts?|agendas?|save|sheet|one[- ]pager|handout|flyer|"
                       r"cover\s+letter|markdown)\b",
    "downloads": r"\bdownload",
    "navigation_view": r"\b(?:directions?|navigat\w*|maps?|routes?|drive|driving|walk|get\s+to|way\s+to)\b",
    "my_images": r"\b(?:images?|pictures?|pics?|photos?|wallpapers?|art|artwork|drawings?|gallery)\b",
    "undo_document_change": r"\b(?:documents?|docs?|letters?|essays?|files?|spreadsheets?|pages?|paragraphs?|reports?|"
                            r"changes?|edits?|version|wrote|writing|memo|list)\b",
    "clear_chat_secrets": r"\b(?:keys?|tokens?|secrets?|passwords?|credentials?)\b",
    # "My favourite colour is green" is telling, not asking: it got a read-out of everything noticed so far.
    "jarvis_mood": r"\bmood\b",                                     # "tell me a joke" got the mood
    "screen_view": r"\b(?:view|screen|boards?|results?|panels?)\b",
    "next_exercise": r"\b(?:exercises?|sets?|lifts?|workout|work\s+out|gym)\b",      # "what's next" with no workout going
    "jarvis_update_alerts": r"\b(?:versions?|updates?|releases?)\b",                # "I had a rough day" turned them off
    # "What time is it" listed the timers.
    "timer": r"\b(?:timers?|stop\s*-?watch|count\s*down|minutes?|mins?|seconds?|secs?|hours?|hrs?|left|remaining|alarm)\b",
    "about_me": r"^(?!\s*my\s+fav).*\b(?:about\s+me|know|learn\w*|habits?|routines?|profile|told\s+you|notic\w+|remember\w*|who\s+am\s+i)\b",
    "summarise_inbox": r"\b(?:inbox|e-?mails?|mail|messages?|gmail|outlook)\b",       # "summarise what I did today"
    "about_yourself": r"^(?!.*\b(?:mood|feeling|feel)\b)(?=.*\b(?:you|your|yourself|jarvis|version|release|updates?|"
                      r"errors?|new|code)\b).+",
}
# The 3D printer's commands only for words about 3D printing: "check for any purchase failures
# from apple" was answered by the 3D print check.
_ABOUT_3D = r"\b(?:3d|3-d|three[\s-]?d|print\w*|printer\w*|filament\w*|stl|3mf|model\w*|bed|pla|petg|nozzle|slicer)\b"
_ASKS_FOR.update({tool: _ABOUT_3D for tool in (
    "make_3d_model", "set_printer", "check_3d_print", "split_3d_model", "make_3d_gift", "log_3d_print", "list_3d_prints", "set_filaments", "filament_low", "filament_colours", "only_my_colours", "set_printer_gap", "make_3d_word", "my_3d_models", "change_3d_model", "resize_3d_model", "copy_3d_model", "rename_3d_model", "undo_3d_model", "save_3d_model", "delete_3d_model")})
_ASKS_FOR = {tool: re.compile(pattern, re.I) for tool, pattern in _ASKS_FOR.items()}


def asked_for(tool: str, said: str) -> bool:
    """A command that starts, sends or makes something only when their words ask for it."""
    # "Kill spotify" opened it: opening never comes from words about closing.
    if tool in ("launch_app", "chrome_open", "browser_open") and _UNDOING_WORDS.search(said or ""):
        return False
    pattern = _ASKS_FOR.get(tool)
    if pattern is None or pattern.search(said or ""):
        return True
    if tool == "ask_specialist":
        # "Why does a pendulum swing slower on the Moon?" is for the science model; "who is the CEO of
        # Microsoft" isn't for the engineering one (it took 47 seconds to say it didn't know).
        from .specialists import subject_of

        return subject_of(said or "") is not None
    return False


# Telling it something: "I had a rough day", "my back hurts". Not "I want you to...", nor a question.
_TELLING = re.compile(r"^\s*(?:(?:hey\s+)?jarvis[,\s]+)?(?:i|i'?m|i'?ve|i'?d|i'?ll|my|we|we'?re|it|it'?s|that|that'?s|this|he|he'?s|she|she'?s|"
                      r"they|they'?re|today|work|school|everything|nothing)\s+(?!want\s+you|need\s+you|would\s+like\s+you|said\b|told\s+you)[^?]*$",
                      re.I)
_FILLER = frozenset("the and for that this with was were have has had are not but you your its just really very today day "
                    "been being got get went going one some any all too much more good bad can't don't didn't i'm it's "
                    "jarvis owner owner's what when how out now then there here from about they them she her him his who "
                    "will would could should did does doing like know think feel feeling want need".split())


def _stems(text: str) -> set:
    return {w[:5] for w in re.findall(r"[a-z0-9']{3,}", (text or "").replace("’", "'").lower()) if w not in _FILLER}


def is_about(tool: Any, said: str, examples: Sequence[str] = ()) -> bool:
    """Whether something they're telling JARVIS has anything to do with this command at all.

    Questions and requests are the model's call. But "I had a rough day" turned off the news about new
    versions, and no list of exceptions ever catches the next one: what they say has to share a word with the
    command, its description or a way to ask for it."""
    plain = (said or "").replace("’", "'")
    if not _TELLING.match(plain):
        return True
    about = " ".join([str(getattr(tool, "name", "")).replace("_", " "), str(getattr(tool, "description", "")),
                      str(getattr(tool, "category", "")), *examples])
    return bool(_stems(plain) & _stems(about))


_UNDONE = re.compile(r"\bun(?:check|tick|mark|do)\w*|\bnot\s+(?:done|finished)|\bdidn'?t\b|\bhaven'?t\b|\bundone\b",
                     re.I)

SYSTEM = "You match what someone said to the JARVIS command they mean. Reply with JSON only."

PROMPT = """JARVIS's commands. Each has one way to say it, then its tool in brackets:
{commands}

Someone said: "{said}"

Is it one of these commands? Only if that command does exactly what they asked.
Questions and requests about their own things -- their PC, apps, music, lists, plate, notes, goals,
reminders, calendar, email, the weather, the time somewhere -- are commands.
Reply {{"tool": ""}} -- JARVIS answers it itself -- for general knowledge, an explanation, advice, ideas,
a plan for a day out, a workout, a recipe, something to write (a message, a text, an email to draft), a joke,
a story, maths in words, or an opinion. Also for small talk, a reply to something JARVIS asked, or when no
command fits.
Otherwise reply with JSON:
{{"tool": "<the tool name from the brackets>", "say": "<their request, worded like that command's example but with their own details, never the example's>"}}"""

ARGS_SYSTEM = "You fill in the details of one JARVIS command from what someone said. Reply with JSON only."

ARGS_PROMPT = """The command: {tool}
Its parameters, as JSON schema: {parameters}

Someone said: "{said}"

Reply with the command's arguments as one JSON object, using only the parameters above. Take every name,
place, number and piece of text from what they said, never from anywhere else. Leave out anything they didn't
say, unless it's required."""


def commands(registry: Any) -> List[Tuple[str, str]]:
    """(a way to say it, its tool) for every command this copy of JARVIS has."""
    from ..services.help import SECTIONS

    found: List[Tuple[str, str]] = []
    seen = set()
    lines = [(line.say, line.tool) for section in SECTIONS for line in section.lines] + list(EXTRA)
    for say, tool in lines:
        if say.startswith("(") or "…" in say or (say, tool) in seen:
            continue
        if registry is not None and registry.get(tool) is None:
            continue
        seen.add((say, tool))
        found.append((say, tool))
    return found


def _reply_json(text: str) -> Optional[dict]:
    match = re.search(r"\{.*\}", text or "", re.S)
    if match is None:
        return None
    try:
        data = json.loads(match.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def allowed(tool: str, said: str) -> bool:
    """A command that stops, removes or undoes something only on the owner's own say-so."""
    if tool not in UNDOING_TOOLS:
        return True
    return bool(_UNDO_WORDS_FOR.get(tool, _UNDOING_WORDS).search(said or ""))


def _which(data: dict, menu: List[Tuple[str, str]], registry: Any) -> str:
    """The tool the reply names, or the one whose example it wrote instead.

    Not by number: asked for a number from the list, the model picked the
    line next to the right one ("am i on track with my goals" made a goal)."""
    named = str(data.get("tool") or "").strip().strip("[]")
    if not named:
        return ""
    if registry.get(named) is not None:
        return named
    # A small model sometimes writes the example ("skip this song") or a near
    # name ("search_web") where the tool goes.
    examples = {say.lower(): tool for say, tool in menu}
    close = difflib.get_close_matches(named.lower(), list(examples), n=1, cutoff=0.8)
    if close:
        return examples[close[0]]
    close = difflib.get_close_matches(named, sorted({tool for _, tool in menu}), n=1, cutoff=0.75)
    return close[0] if close else ""


_QUICKLY = re.compile(r"\b(?:quick(?:ly)?|briefly|fast|in\s+a\s+(?:minute|hurry|few\s+(?:seconds|minutes)))[\s.!?]*$"
                      r"|^\W*(?:(?:hey\s+)?jarvis\W+)?(?:please\s+|can\s+you\s+)?(?:do\s+(?:a|some)\s+)?quick", re.I)


async def understand(ask, registry: Any, said: str,
                     learned: Sequence[Tuple[str, str]] = ()) -> Optional[Tuple[str, str]]:
    """(the request reworded as a JARVIS command, its tool), or None if it isn't one.

    `ask(prompt, system)` is one short, deterministic model call. `learned`: the
    owner's own wordings, learned when they corrected JARVIS (ai/lessons.py) --
    more ways to say each command, so wordings close to them are understood too.
    """
    menu = commands(registry)
    known = set(menu)
    menu += [(say, tool) for say, tool in learned
             if say and tool and (say, tool) not in known and registry is not None and registry.get(tool) is not None]
    if not menu or registry is None or is_talk(said):
        return None
    listing = "\n".join(f"- {say} [{tool}]" for say, tool in menu)
    data = _reply_json(await ask(PROMPT.format(commands=listing, said=said.replace('"', "'")), SYSTEM))
    if not data:
        return None
    tool = _which(data, menu, registry)
    if not tool:
        return None
    if tool in ("research_topic", "deep_research") and _QUICKLY.search(said) and registry.get("quick_research") is not None:
        tool = "quick_research"                       # "research 3D printers quickly" started the 17-minute one
    if not allowed(tool, said):
        logger.info("not taking %r as %s: nothing in it says to stop or remove anything", said[:80], tool)
        return None
    if not asked_for(tool, said):
        logger.info("not taking %r as %s: their words don't ask for that", said[:80], tool)
        return None
    if not is_about(registry.get(tool), said, [say for say, t in menu if t == tool]):
        logger.info("not taking %r as %s: it has nothing to do with that", said[:80], tool)
        return None
    reworded = " ".join(str(data.get("say") or "").split())
    if borrowed(reworded, said, [say for say, t in menu if t == tool], [say for say, t in menu if t != tool]):
        # "whats the time in london" came back as "time in Tokyo": the
        # example's details, not theirs. Their own words are used instead.
        logger.info("rewording %r of %r took the example's details; using their words", reworded[:80], said[:80])
        reworded = said
    return reworded, tool


def _details(text: str, sentence: bool = True) -> set:
    """Names, places and numbers: what a rewording must not invent.

    In a sentence the first word's capital says nothing; in a value on its
    own ("Sams place") it does."""
    words = re.findall(r"[\w$£€%.:']+", text or "")
    found = set()
    for i, word in enumerate(words):
        clean = word.strip(".:'").lower()
        if not clean or clean == "i":
            continue
        if re.search(r"\d", word) or ((i > 0 or not sentence) and word[:1].isupper()):
            found.add(clean)
    return found


def _words(text: str) -> set:
    return {w.strip(".:'").lower() for w in re.findall(r"[\w$£€%.:']+", text or "")}


# The last "about ...", "for ...", "to ..." of an example: its own detail, never theirs.
_SLOT = re.compile(r".*\b(?:about|for|on|to|called|named|of|with|in)\s+(.+?)[\s?!.]*$", re.I | re.S)
_PLAIN_WORDS = frozenset("have this that them they your mine some with from what when where which today tomorrow tonight "
                         "week month year list screen phone computer answers please thing things everything".split())


def borrowed(reworded: str, said: str, examples: List[str], others: List[str] = ()) -> bool:
    """Whether a rewording carries details that came from an example, not the owner.

    Two ways it happens: the chosen command's own example ("time in Tokyo"
    for "whats the time in london"), or words from some other example
    ("...the spare key is under the blue pot" for "where did i say the spare
    key was"). A false alarm only means their own words are used instead."""
    theirs, mine = _words(said), _words(reworded)
    from_example = set().union(*(_details(e) for e in examples)) if examples else set()
    if (from_example & mine) - theirs:
        return True
    # What the example is about ("...say about heat pumps?" for "what research have I done").
    for example in examples or ():
        about = _SLOT.search(example)
        slot = {w for w in _words(about.group(1)) if len(w) > 3 and w not in _PLAIN_WORDS} if about else set()
        if slot and slot <= mine and not slot & theirs:
            return True
    phrasing = set().union(*(_words(e) for e in examples)) if examples else set()
    elsewhere = set().union(*(_words(e) for e in others)) if others else set()
    return any(len(w) > 2 and w in elsewhere for w in mine - theirs - phrasing)


# Greetings, thanks and one-word replies are talk, never a command: "hello
# jarvis" was taken as "good morning" and read out the morning brief.
_TALK_WORD = (r"(?:hi|hello|hey|yo|sup|hiya|howdy|thanks?|thank\s+you|thx|ty|ok(?:ay)?|cool|nice|great|"
              r"awesome|perfect|yes|yeah|yep|no|nope|nah|sure|alright|all\s+right|lol|haha|bye|goodbye|see\s+ya|"
              r"later|jarvis|buddy|man|mate|so\s+much|that'?s\s+all|for\s+that|you|again)")
_TALK = re.compile(rf"{_TALK_WORD}(?:[\s,!.?]+{_TALK_WORD})*[\s!.?]*", re.I)


def is_talk(said: str) -> bool:
    return bool(_TALK.fullmatch(" ".join((said or "").split())))


async def arguments(ask, registry: Any, tool: str, said: str, reworded: str) -> Optional[Dict[str, Any]]:
    """The arguments for one known command, or None if they can't be made out."""
    found = registry.get(tool) if registry is not None else None
    if found is None:
        return None
    schema = next((s for s in registry.schemas() if s.get("name") == tool), None)
    if schema is None:                       # switched off: the model path says so
        return None
    parameters = schema.get("input_schema") or {"type": "object", "properties": {}}
    properties = parameters.get("properties") or {}
    if not properties:
        return {}
    data = _reply_json(await ask(ARGS_PROMPT.format(
        tool=tool, description=getattr(found, "description", "")[:400], parameters=json.dumps(parameters),
        said=said.replace('"', "'"), reworded=(reworded or said).replace('"', "'")), ARGS_SYSTEM))
    if data is None:
        return None
    # Some models wrap the arguments: {"arguments": {...}}.
    if set(data) - set(properties) and isinstance(data.get("arguments"), dict):
        data = data["arguments"]
    required = set(parameters.get("required") or [])
    theirs = {w.strip(".:'").lower() for w in re.findall(r"[\w$£€%.:']+", said or "")}
    kept = {}
    for key, value in data.items():
        if key not in properties or value in (None, ""):
            continue
        # A name or number they never said ("Sam's place" for the weather)
        # is left out, so the command uses its own default.
        if isinstance(value, str) and key not in required and _details(value, sentence=False) - theirs:
            continue
        # "Super Bowl 2027" for "what countdowns do I have": the example in the command's own description.
        if (isinstance(value, str) and key in required and not _words(value) & theirs
                and len(value) > 3 and value.lower() in json.dumps(parameters, ensure_ascii=False).lower()
                and value not in ((properties.get(key) or {}).get("enum") or [])):
            logger.info("%s=%r for %r is the example's, not theirs", key, value[:60], said[:80])
            continue
        # "check leg curl off of my workout" came back as done=false: a
        # reversal they never said. Left out, it's the tool's own default.
        if value is False and key == "done" and not _UNDONE.search(said or ""):
            continue
        kept[key] = value
    missing = [k for k in required if k not in kept]
    if missing:
        logger.info("couldn't make out %s for %s from %r", ", ".join(missing), tool, said[:80])
        return None
    return kept
