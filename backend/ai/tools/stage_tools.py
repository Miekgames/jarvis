"""The main screen by voice or chat: the top bar's Clear view and Tidy, the results board back again, and the
time-of-day mood ("keep the evening mood", "turn the mood off", "what mood are you in?").

These had buttons and settings but no words of their own, so "tidy the screen" went to the model, which said
it had cleaned the desktop (it hadn't), and "tidy up the view" offered to sort the Downloads folder.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_WHAT = r"(?:the\s+|my\s+|your\s+)?(?:(?:main\s+)?(?:view|screen|board|stage)|results?(?:\s+board)?|panels?|cards?)"
_NOW = r"(?:\s+(?:now|please|again|for\s+me))*"
_CLEAR = re.compile(rf"(?:please\s+)?(?:clear|empty|clean)(?:\s+(?:up|off|out))?\s+{_WHAT}(?:\s+(?:off|away))?{_NOW}|"
                    rf"(?:please\s+)?(?:take|get)\s+{_WHAT}\s+(?:off|down|away)(?:\s+(?:the|my)\s+screen)?{_NOW}", re.I)
_HIDE = re.compile(rf"(?:please\s+)?(?:hide|close|dismiss|put\s+away)\s+(?:the\s+|my\s+)?(?:results?(?:\s+board)?|board|panels?|cards?){_NOW}|"
                   rf"(?:please\s+)?put\s+(?:the\s+|my\s+)?(?:results?(?:\s+board)?|board|panels?|cards?)\s+away{_NOW}", re.I)
# With nothing named, only when there's a results board up for it to mean: "tidy up" is otherwise the Downloads folder.
_THAT = r"(?:all\s+(?:of\s+)?)?(?:that|this|it|those|these|them)"
_PUT_AWAY = re.compile(rf"(?:please\s+)?(?:(?:put|take|clear|move)\s+{_THAT}\s+(?:away|off|down)(?:\s+(?:the|my)\s+screen)?|get\s+rid\s+of\s+{_THAT}|"
                       rf"(?:hide|close|dismiss)\s+{_THAT}|get\s+{_THAT}\s+(?:off|out\s+of)\s+(?:the|my)\s+(?:screen|way)){_NOW}", re.I)
_TIDY_UP = re.compile(rf"(?:please\s+)?(?:tidy|straighten|neaten)(?:\s+{_THAT})?\s+up{_NOW}", re.I)
_BRING_THAT_BACK = re.compile(rf"(?:please\s+)?(?:bring|put|get)\s+{_THAT}\s+back(?:\s+(?:up|on\s+(?:the|my)\s+screen))?{_NOW}", re.I)
_TIDY = re.compile(rf"(?:please\s+)?(?:tidy|straighten|neaten|line)(?:\s+up|\s+out)?\s+{_WHAT}(?:\s+up)?{_NOW}", re.I)
_BACK = re.compile(rf"(?:please\s+)?(?:bring|put|get)\s+(?:back\s+{_WHAT}|{_WHAT}\s+back(?:\s+up)?){_NOW}|"
                   rf"(?:please\s+)?(?:show(?:\s+me)?|open)\s+the\s+(?:last\s+)?(?:results?(?:\s+board)?|board){_NOW}", re.I)

_MOODS = {"morning": "morning", "day": "day", "daytime": "day", "normal": "day", "evening": "evening",
          "night": "night", "late night": "night", "sleepy": "night", "auto": "auto", "automatic": "auto",
          "follow the clock": "auto", "follow the time": "auto", "match the time": "auto", "off": "off", "none": "off"}
_PICK = "|".join(sorted((m.replace(" ", r"\s+") for m in _MOODS), key=len, reverse=True))
_THE_MOOD = r"(?:the\s+|your\s+)?(?:time[\s-]of[\s-]day\s+)?mood"
_SET_MOOD = re.compile(rf"(?:please\s+)?(?:(?:set|change|switch|turn|keep|hold|make|put)\s+{_THE_MOOD}\s+(?:back\s+)?"
                       rf"(?:(?:to|at|in|on|as)\s+)?(?P<a>{_PICK})(?:\s+mood)?|"
                       rf"(?:use|keep|hold|set|switch\s+to|go\s+(?:in)?to|be\s+in)\s+(?:the\s+|a\s+|your\s+)?(?P<b>{_PICK})\s+"
                       rf"mood|(?:turn|switch)\s+(?P<c>on|off)\s+{_THE_MOOD}|{_THE_MOOD}\s+(?P<d>on|off)){_NOW}", re.I)
# "Stop being so sleepy", "act like it's morning", "be calmer": how it should come across, without the word mood.
_LIKE = {"sleepy": "night", "sleepier": "night", "tired": "night", "drowsy": "night", "night": "night", "nighttime": "night",
         "calm": "evening", "calmer": "evening", "evening": "evening", "morning": "morning", "energetic": "morning",
         "more energetic": "morning", "livelier": "morning", "lively": "morning", "perky": "morning", "perkier": "morning",
         "awake": "day", "more awake": "day", "daytime": "day", "day": "day"}
_LIKE_WORDS = "|".join(sorted((w.replace(" ", r"\s+") for w in _LIKE), key=len, reverse=True))
_HOW = r"(?:a\s+(?:bit|little)\s+|so\s+|really\s+|all\s+)?"
_ACT_LIKE = re.compile(rf"(?:please\s+)?(?:be|act|sound|talk|speak)\s+(?:like\s+)?(?:(?:it's|it\s+is)\s+)?(?:the\s+)?{_HOW}(?P<like>{_LIKE_WORDS}){_NOW}", re.I)
_STOP_BEING = re.compile(rf"(?:please\s+)?(?:stop|quit)\s+(?:being|acting|sounding)\s+{_HOW}(?:sleepy|tired|drowsy|calm|groggy){_NOW}|"
                         rf"(?:please\s+)?(?:wake\s+up\s+a\s+(?:bit|little)|perk\s+up|liven\s+up){_NOW}", re.I)
_ASK_MOOD = re.compile(rf"what(?:'s|\s+is)?\s+(?:your\s+|the\s+)?(?:current\s+)?mood(?:\s+are\s+you\s+in|\s+is\s+(?:on|set|it))?"
                       rf"(?:\s+(?:right\s+)?now|\s+at\s+the\s+moment)?", re.I)


def _plain(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("\u2019", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    return re.sub(r"^(?:can|could|would|will)\s+you\s+(?:please\s+)?|^let's\s+", "", said, flags=re.I)


def stage_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"Clear the view", "tidy the board", "bring the results back", "set the mood to evening"."""
    from ...services import stage_board

    said = _plain(message)
    if _CLEAR.fullmatch(said) or _HIDE.fullmatch(said):
        return "screen_view", {"action": "clear"}
    if stage_board.in_mind():                      # "that" is the board only while it's the latest thing
        if _PUT_AWAY.fullmatch(said):
            return "screen_view", {"action": "clear"}
        if _TIDY_UP.fullmatch(said):
            return "screen_view", {"action": "tidy"}
    if stage_board.just_cleared() and _BRING_THAT_BACK.fullmatch(said):
        return "screen_view", {"action": "back"}
    if _STOP_BEING.fullmatch(said):
        return "jarvis_mood", {"mode": "day"}
    like = _ACT_LIKE.fullmatch(said)
    if like is not None:
        return "jarvis_mood", {"mode": _LIKE[" ".join(like.group("like").lower().split())]}
    if _TIDY.fullmatch(said):
        return "screen_view", {"action": "tidy"}
    if _BACK.fullmatch(said):
        return "screen_view", {"action": "back"}
    if _ASK_MOOD.fullmatch(said):
        return "jarvis_mood", {}
    found = _SET_MOOD.fullmatch(said)
    if found is None:
        return None
    word = " ".join((found.group("a") or found.group("b") or found.group("c") or found.group("d")).lower().split())
    return "jarvis_mood", {"mode": "auto" if word == "on" else _MOODS[word]}


_NAMES = {"morning": "morning (brighter and quicker)", "day": "daytime (my normal manner)",
          "evening": "evening (calmer, a little softer)", "night": "night (slow, quiet and a bit sleepy)"}


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "screen_view",
        "JARVIS's own main screen: clear the results board and job cards off it (clear), put the board's panels "
        "square in a grid (tidy), or bring the last results board back (back). Only JARVIS's screen: not the "
        "Windows desktop, windows, files or folders.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["clear", "tidy", "back"]}},
         "required": ["action"]},
        category="screen view board results clear tidy stage panels cards",
    )
    async def screen_view(ctx, action: str = "clear"):
        from ...services import stage_board

        action = str(action or "").strip().lower()
        if action == "back":
            board = stage_board.bring_back()
            if board is None:
                return ok({"board": None}, "There's no results board to bring back: one appears when research finishes.")
            return ok({"board": board["id"]}, f"The results for “{board['title']}” are on the screen.")
        up = stage_board.last()
        if action == "tidy":
            if up is None:
                return ok({"tidied": False}, "There's no results board on the screen to tidy.")
            stage_board.tidy()
            return ok({"tidied": True}, "The panels are square in a grid.")
        if action != "clear":
            return fail("I can clear the view, tidy it, or bring the last results back.")
        stage_board.clear_view()
        return ok({"cleared": up is not None},
                  f"Cleared “{up['title']}” off the screen. Say “bring the results back” to see it again."
                  if up is not None else "The view is clear. Anything still running carries on.")

    @registry.add(
        "jarvis_mood",
        "JARVIS's time-of-day mood: how it sounds and how its screen moves. Leave mode out to say what it is now; "
        "auto follows the clock, off turns it off, or hold one: morning, day, evening, night. Not the colour theme.",
        {"type": "object", "properties": {
            "mode": {"type": "string", "enum": ["auto", "off", "morning", "day", "evening", "night"]}}},
        category="mood manner voice calm sleepy time of day",
    )
    async def jarvis_mood(ctx, mode: str = ""):
        from ...services import mood

        store = ctx.get("settings_store")
        if store is None:
            return fail("Settings aren't available, so the mood can't be changed.")
        mode = str(mode or "").strip().lower()
        if mode and mode not in mood.MODES:
            return fail("The mood can be auto, off, morning, day, evening or night.")
        if mode:
            await store.set(mood.SETTING, {"mode": mode})
        now = mood.describe(store.get_cached(mood.SETTING, mood.DEFAULT) if not mode else {"mode": mode})
        if now["mood"] is None:
            says = "The time-of-day mood is off, so I sound the same at any hour."
        elif now["mode"] == "auto":
            says = f"My mood follows the clock: it's {_NAMES[now['mood']]} now."
        else:
            says = f"I'm holding the {_NAMES[now['mood']]} mood until you say “set the mood to auto”."
        return ok({"mood": now["mood"], "mode": now["mode"]}, says)
