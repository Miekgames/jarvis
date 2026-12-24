"""Widgets on the main screen, by asking (2.4): services/widgets.py.

  "add a weather widget", "put my timers on the screen", "days till Christmas widget"  -- built in, there at once
  "make me a widget that counts my pushups today"                                       -- from the safe page parts
  "make the timer widget bigger", "move the clock to the left", "remove the weather widget", "bring back my pushup widget"
  "edit my widgets", "what widgets can I add?", "reset my widgets"
  "save my widgets as school day", "use my gaming widgets", "use my night widgets at night"

Nothing here asks "are you sure?": a removed widget is only hidden, and "undo that" puts any of it back.
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from ...core.events import bus
from ...services import custom_pages, widgets as w
from .registry import ToolRegistry, fail, ok

_W = r"(?:widgets?|cards?)"
_SCREEN = r"(?:(?:the|my)\s+)?(?:(?:main|home|jarvis)\s+)?(?:screen|display|dashboard)"
_ON_SCREEN = rf"(?:\s+(?:(?:up\s+)?on|to|onto)\s+{_SCREEN})?"
_SPOT = (r"(?P<where>(?:(?:upper|lower|top|bottom)\s*-?\s*(?:left|right)|left|right|top|bottom)(?:\s*-?\s*hand)?)"
         r"(?:\s+(?:side|corner|edge))?(?:\s+of\s+" + _SCREEN + r")?")
_AT = rf"(?:\s+(?:in|on|at|to)\s+the\s+{_SPOT})?"
_EDIT = re.compile(r"(?:edit|arrange|re-?arrange|customi[sz]e|move|resize)\s+(?:my|the)\s+widgets(?:\s+around)?"
                   r"|widget\s+edit(?:ing)?\s+mode|edit\s+widgets", re.I)
_EDIT_OFF = re.compile(r"(?:(?:stop|finish|quit|exit|end|i'm\s+done|done|finished)\s+(?:editing|arranging|moving|with))"
                       r"(?:\s+(?:my|the))?\s+widgets", re.I)
_LIST = re.compile(r"(?:what|which)(?:\s+kinds?\s+of)?\s+widgets\s+(?:do\s+i\s+have|are\s+(?:there|on\b.*)|"
                   r"can\s+(?:i|you)\s+(?:add|have|make|use|put\s+up).*)"
                   r"|(?:list|show)\s+(?:me\s+)?(?:all\s+)?(?:(?:my|the)\s+)?widgets", re.I)
_ALL_OFF = re.compile(rf"(?:reset|clear|remove|hide|delete|take\s+(?:off|down|away)|get\s+rid\s+of)\s+"
                      rf"(?:(?:all\s+(?:of\s+)?)?(?:(?:my|the)\s+)?widgets|every\s+widget)(?:\s+(?:from|off)\s+{_SCREEN})?"
                      rf"|take\s+(?:all\s+(?:of\s+)?)?(?:my|the)\s+widgets\s+(?:off|down|away)(?:\s+{_SCREEN})?", re.I)
_REMOVE = re.compile(rf"(?:remove|hide|delete|close|dismiss|take\s+(?:off|down|away)|get\s+rid\s+of|lose)\s+(?:the|my|that)\s+"
                     rf"(?P<what>[\w' -]{{2,50}}?)\s+{_W}(?:\s+(?:from|off)\s+{_SCREEN})?"
                     rf"|take\s+(?:the|my|that)\s+(?P<what2>[\w' -]{{2,50}}?)(?:\s+{_W})?\s+off(?:\s+{_SCREEN})?", re.I)
# Without the word "widget": only for one that's on the screen (or was), by its name.
_HIDE = re.compile(rf"(?P<verb>hide|lose|remove|get\s+rid\s+of|take\s+(?:off|down|away))\s+(?:the|my|that)\s+(?P<what>[\w' -]{{2,50}}?)"
                   rf"(?:\s+(?:from|off)\s+{_SCREEN})?", re.I)
# What these show is also a thing of its own: "remove the timer" stops it and "get rid of my list" deletes it.
_ALSO_A_THING = frozenset({"timers", "countdowns", "note", "checklist", "event", "page", "music"})
# Names a widget goes by that mean something else in "remove the ...".
_OTHER_THINGS = re.compile(r"(?:time|date|memory|ram|status|usage|temperature|forecast)", re.I)
_BRING = re.compile(rf"(?:bring|put|get)\s+(?:back\s+(?:the|my)\s+(?P<a>[\w' -]{{2,50}}?)|(?:the|my)\s+(?P<b>[\w' -]{{2,50}}?)\s+back)"
                    rf"(?:\s+(?:(?:up\s+)?on|to|onto)\s+{_SCREEN})?", re.I)
_BACK_ALL = re.compile(r"(?:bring|put|get)\s+(?:back\s+(?:all\s+)?(?:my|the)\s+widgets|(?:all\s+)?(?:my|the)\s+widgets\s+back)", re.I)
_BACK = re.compile(rf"(?:bring|put|get)\s+(?:back\s+(?:the|my)\s+(?P<a>[\w' -]{{2,50}}?)\s+{_W}|"
                   rf"(?:the|my)\s+(?P<b>[\w' -]{{2,50}}?)\s+{_W}\s+back)(?:\s+{_SCREEN})?", re.I)
_SIZES = {"bigger": (1, 1), "larger": (1, 1), "smaller": (-1, -1), "wider": (1, 0), "narrower": (-1, 0), "thinner": (-1, 0),
          "taller": (0, 1), "longer": (0, 1), "shorter": (0, -1), "huge": (9, 9), "enormous": (9, 9), "tiny": (-9, -9)}
_SIZE = re.compile(rf"make\s+(?:the|my|that)\s+(?P<what>[\w' -]{{2,50}}?)(?:\s+{_W})?\s+"
                   rf"(?P<lot>(?:a\s+(?:lot|bit|little|tad)|much|way|even|slightly)\s+)?"
                   rf"(?P<size>{'|'.join(_SIZES)}|as\s+(?:big|large|small)\s+as\s+(?:possible|it\s+(?:can|gets|goes)(?:\s+(?:be|go))?))"
                   rf"|(?P<verb>enlarge|grow|expand|shrink)\s+(?:the|my)\s+(?P<what2>[\w' -]{{2,50}}?)(?:\s+{_W})?", re.I)
_MOVE = re.compile(rf"(?:move|put|drag|shift|place|slide)\s+(?:the|my|that)\s+(?P<what>[\w' -]{{2,50}}?)(?:\s+{_W})?\s+(?:over\s+)?"
                   rf"(?:(?:to|on|in|at)\s+the\s+{_SPOT}|(?P<way>up|down|left|right))", re.I)
_RENAME = re.compile(rf"(?:rename|call)\s+(?:the|my)\s+(?P<what>[\w' -]{{2,50}}?)\s+{_W}\s+(?:to\s+|as\s+)?(?P<name>.{{1,60}})", re.I)
_MAKE = (r"(?:add|put|show(?:\s+me)?|give\s+me|get\s+me|i\s+want|i'd\s+like|i\s+would\s+like|(?:can|could|may)\s+i\s+(?:have|get)|"
         r"stick|pin|place|make(?:\s+me)?|create|build(?:\s+me)?|set\s+up|new)")
_A = r"(?:(?:a|an|the|my|another|some|one\s+of\s+my)\s+)?(?:new\s+)?"
_ADD = re.compile(rf"{_MAKE}\s+{_A}(?P<what>[\w'&, -]{{2,60}}?)\s+widget{_ON_SCREEN}{_AT}", re.I)
_ADD_FOR = re.compile(rf"{_MAKE}\s+{_A}widget{_ON_SCREEN}\s+"
                      rf"(?:(?:that|which)\s+(?:can\s+)?(?:shows?|tells?\s+me|has|gives?\s+me|displays?)|with|for|of|to\s+(?:show|see))\s+"
                      rf"(?P<what>.{{2,200}}?)", re.I)
_ADD_THAT = re.compile(rf"{_MAKE}\s+{_A}widget{_ON_SCREEN}\s+(?P<what>(?:that|which|to|where|so)\s+.{{3,300}}?)", re.I)
_COUNTDOWN_FOR = re.compile(rf"{_MAKE}\s+{_A}count\s*down\s+widget{_ON_SCREEN}\s+(?:for|to|till|until)\s+(?P<event>.{{2,60}})", re.I)
_PUT_UP = re.compile(rf"(?:add|put|show|stick|pin|keep|display|place)\s+(?:me\s+)?{_A}(?P<what>[\w'&, -]{{2,60}}?)\s+(?:up\s+)?"
                     rf"(?:on|to|onto)\s+{_SCREEN}{_AT}", re.I)
_DAYS = re.compile(r"(?:a\s+)?(?:(?:the\s+)?(?:number\s+of\s+)?days|count\s*down)\s+(?:left\s+)?(?:till|until|to|before|for)\s+(?P<event>.{2,60})", re.I)
_BARE_DAYS = re.compile(r"days\s+(?:till|until|to)\s+(?P<event>[\w' ]{2,40}?)\s+widget", re.I)
# The same in other words: "christmas countdown", "that counts (down) the days till my birthday", "how many days to the trip".
_COUNTDOWN = re.compile(r"(?:(?:that|which|to|where|so)\s+)?(?:it\s+|i\s+can\s+|you\s+)?(?:(?:shows?|tells?\s+me|sees?|says?)\s+)?(?:me\s+)?(?:"
                        r"(?:(?:keeps?\s+)?counts?|counting)(?:\s*down)?(?:\s+(?:the|how\s+many|number\s+of))*\s+(?:days|weeks)(?:\s+(?:left|there\s+are|it\s+is))*"
                        r"|(?:counts?|counting)\s*down|a\s+count\s*down|how\s+(?:many\s+days|long)(?:\s+(?:left|there\s+(?:is|are)|it\s+is|is\s+left|are\s+left))*"
                        r"|(?:the\s+)?days\s+(?:left|to\s+go)"
                        r")\s+(?:till?|until|'til|to|before|for)\s+(?P<a>.{2,60})"
                        r"|(?P<b>.{2,50}?)\s+count\s*down(?:\s+(?:days|clock))?", re.I)
# "A ten minute countdown" is a timer, and "my countdown" is all of them.
_NOT_A_DAY = re.compile(r"(?:my|the|a|an|new|next|all|other|days?|timer|stop\s*watch|rocket|launch)"
                        r"|.*\b(?:\d+|\w+)[\s-]*(?:seconds?|secs?|minutes?|mins?|hours?|hrs?)\b.*", re.I)


def countdown_to(words: str) -> str:
    """The event a countdown widget asked for in any of these words is about, or ""."""
    plain = " ".join((words or "").replace("’", "'").split())
    found = _DAYS.fullmatch(plain)
    if found:
        return found.group("event").strip()
    found = _COUNTDOWN.fullmatch(plain)
    event = re.sub(r"^(?:a|an)\s+", "", (found.group("a") or found.group("b")).strip(), flags=re.I) if found else ""
    return "" if _NOT_A_DAY.fullmatch(event) else event


_COUNTS = re.compile(r"(?:(?:that|which|to|where|so)\s+)?(?:i\s+can\s+|can\s+|it\s+|you\s+)?(?:counts?(?:\s+up)?|tall(?:y|ies)|tracks?|"
                     r"keeps?\s+(?:track|count)\s+of)\s+(?:(?:how\s+many|the\s+number\s+of)\s+)?(?:my\s+)?(?P<thing>[\w' -]{2,40}?)"
                     r"(?:\s+i(?:'ve)?\s+(?:do|did|done|drink|drank|drunk|have|had|eat|ate|read|take|took))?"
                     r"(?P<daily>\s+(?:today|(?:each|every|per|a)\s+day|daily))?", re.I)
_SET = r"(?:widgets|widget\s+(?:preset|layout|set))"
_SAVE_SET = re.compile(r"(?:save|keep|remember)\s+(?:these|my|the|this)\s+(?:set\s+of\s+)?(?:widgets?(?:\s+(?:layout|set\s?up))?|layout)\s+as\s+"
                       r"(?:(?:a|the|my)\s+)?(?P<name>.{2,40}?)(?:\s+(?:widgets|preset|layout|set))?", re.I)
_USE_WHEN = re.compile(rf"(?:use|show|switch\s+to|put\s+up)\s+(?:my|the)\s+(?P<name>.{{2,40}}?)\s+{_SET}\s+"
                       rf"(?:at|in\s+the|every|during\s+the|on|each)\s+(?P<mood>night|evening|morning|day)(?:s|\s*time)?", re.I)
_NOT_WHEN = re.compile(rf"(?:stop|don't)\s+(?:using|use|showing|show|switching\s+to|switch\s+to)\s+(?:my|the)\s+(?P<name>.{{2,40}}?)\s+{_SET}"
                       rf"\s+(?:by\s+(?:it|them)sel(?:f|ves)|automatically|(?:at|in\s+the|every)\s+\w+)", re.I)
_USE_SET = re.compile(rf"(?:use|show(?:\s+me)?|switch\s+to|load|put\s+up|change\s+to|bring\s+up)\s+(?:my|the)\s+(?P<name>.{{2,40}}?)\s+"
                      rf"(?:{_SET}|preset|layout)", re.I)
_DROP_SET = re.compile(r"(?:delete|remove|forget|get\s+rid\s+of)\s+(?:my|the)\s+(?P<name>.{2,40}?)\s+(?:widget\s+)?"
                       r"(?:preset|layout|set(?:\s+of\s+widgets)?)", re.I)
_SETS = re.compile(r"(?:what|which)\s+(?:widget\s+(?:presets|sets|layouts)|sets\s+of\s+widgets)\s+(?:do\s+i\s+have|are\s+there|have\s+i\s+saved)"
                   r"|(?:list|show)\s+(?:me\s+)?my\s+widget\s+(?:presets|sets|layouts)", re.I)
# "Show me the Santa tracker", "track Santa": Google's Santa Tracker widget, at Christmas (services/widgets.py).
# "Where's Santa?" is said instead, from the tracker (christmas_tools.santa_said); "show me where Santa is" is this.
_SANTA = re.compile(r"(?:(?:show|open|pull\s+up|bring\s+up|put\s+up|turn\s+on|start)\s+(?:me\s+)?)?"
                    r"(?:google'?s\s+|the\s+)?santa\s+track(?:er|ing)(?:\s+(?:widget|on\s+(?:my|the)\s+screen))?"
                    r"|track\s+santa|show\s+me\s+where\s+santa\s+is(?:\s+(?:right\s+)?now)?(?:\s+on\s+(?:the|a)\s+map)?",
                    re.I)
_WHEN_WORDS = {"morning": "in the morning", "day": "during the day", "evening": "in the evening", "night": "at night"}


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?)", "", said, flags=re.I)
    return re.sub(r",?\s+(?:please|for\s+me|jarvis)$", "", said, flags=re.I)


def _cap(text: str) -> str:
    text = " ".join((text or "").split()).strip(" .,")
    return text[:1].upper() + text[1:]


async def widget_match(message: str, context: Any) -> Optional[Tuple[str, Dict[str, Any]]]:
    """A widget command. One that doesn't say "widget" ("move the clock to the left") only when there's one by that name."""
    said = _said(message)
    shelf = context.get("widgets") if context is not None else None
    if not said or len(said) > 320 or shelf is None:
        return None
    if _EDIT.fullmatch(said):
        return "my_widgets", {"edit": True}
    if _EDIT_OFF.fullmatch(said):
        return "my_widgets", {"edit": False}
    if _SETS.fullmatch(said):
        return "widget_preset", {"action": "list"}
    if _LIST.fullmatch(said):
        return "my_widgets", {}
    if _ALL_OFF.fullmatch(said):
        return "remove_widget", {"all": True}
    if _BACK_ALL.fullmatch(said):
        return "add_widget", {"what": "", "back": True}
    back = _BACK.fullmatch(said)
    if back:
        return "add_widget", {"what": (back.group("a") or back.group("b")).strip(), "back": True}
    preset = await _preset_match(said, shelf)
    if preset is not None:
        return preset

    says_widget = re.search(r"\bwidget\b", said, re.I) is not None

    async def there(what: str) -> bool:
        return says_widget or await shelf.find(what) is not None

    gone = _REMOVE.fullmatch(said)
    if gone:
        what = (gone.group("what") or gone.group("what2")).strip()
        if await there(what):
            return "remove_widget", {"widget": what}
    hide = _HIDE.fullmatch(said)
    if hide:
        what = hide.group("what").strip()
        shown = await shelf.find(what)
        clearly = re.match(r"hide|take", hide.group("verb"), re.I) is not None
        if shown is not None and (clearly or (shown["kind"] not in _ALSO_A_THING and not _OTHER_THINGS.fullmatch(what))):
            return "remove_widget", {"widget": what}
    bring = _BRING.fullmatch(said)
    if bring:
        what = (bring.group("a") or bring.group("b")).strip()
        if await shelf.find(what, hidden=True) is not None or await shelf.find(what) is not None:
            return "add_widget", {"what": what, "back": True}
    renamed = _RENAME.fullmatch(said)
    if renamed and says_widget:
        return "change_widget", {"widget": renamed.group("what").strip(), "title": _cap(renamed.group("name").strip("“”\"' "))}
    sized = _SIZE.fullmatch(said)
    if sized:
        what = (sized.group("what") or sized.group("what2")).strip()
        if await there(what):
            return "change_widget", {"widget": what, "size": _size_words(sized)}
    moved = _MOVE.fullmatch(said)
    if moved:
        what = moved.group("what").strip()
        if await there(what):
            where = (moved.group("where") or moved.group("way")).lower()
            return "change_widget", {"widget": what, "move": re.sub(r"\s*-?\s*hand$", "", where)}

    if _SANTA.fullmatch(said):
        return "add_widget", {"what": "Santa tracker"}
    days = _BARE_DAYS.fullmatch(said)
    if days:
        return "add_widget", {"what": f"days until {days.group('event').strip()}"}
    about = _COUNTDOWN_FOR.fullmatch(said)
    if about and not _NOT_A_DAY.fullmatch(about.group("event")):
        return "add_widget", {"what": f"days until {about.group('event').strip()}"}
    for pattern in (_ADD, _ADD_FOR, _ADD_THAT):
        found = pattern.fullmatch(said)
        if found:
            where = found.groupdict().get("where")
            return "add_widget", {"what": found.group("what").strip(), **({"where": where.lower()} if where else {})}
    # "A Christmas countdown on my screen" never says widget.
    up = _PUT_UP.fullmatch(said)
    if up:
        # "Put my timers on the screen": a kind there is, or one of their own lists or pages -- not "put the game on my screen".
        what = up.group("what").strip()
        if w.kind_of(what) is not None or countdown_to(what) or await _own(context, what) is not None:
            where = up.group("where")
            return "add_widget", {"what": what, **({"where": where.lower()} if where else {})}
    return None


# What changing a widget sounds like, for one that's named without saying "widget": "the clock is way too big".
_DOES = {
    "remove_widget": re.compile(r"\b(?:hide|hidden|lose|remove|rid|gone|off|away|down|without|don't\s+(?:want|need))\b", re.I),
    "change_widget": re.compile(r"\b(?:big|bigger|large|larger|small|smaller|wide|wider|narrow|narrower|tall|taller|short|shorter|huge|tiny|size|"
                                r"resize|shrink|grow|expand|enlarge|move|moved|left|right|top|bottom|up|down|corner|side|rename|call)\b", re.I),
    "add_widget": re.compile(r"\b(?:back|again|return|missing)\b", re.I),
}


async def names_a_widget(said: str, context: Any) -> List[str]:
    """Widget commands these words are about although they never say "widget": they name one that's there (or, to bring
    back, one that was), and what to do with it. The gate lets those through (ai/understand.py)."""
    shelf = context.get("widgets") if context is not None else None
    plain = (said or "").replace("’", "'")
    tools = [tool for tool, does in _DOES.items() if does.search(plain)]
    if shelf is None or not tools or len(plain.split()) > 16:
        return []
    try:
        shown, hidden = await shelf.all(), await shelf.all(hidden=True) if "add_widget" in tools else []
    except Exception:                                   # only ever lets more through: never in the way of a reply
        return []
    return [tool for tool in tools if any(_named(widget, plain) for widget in (hidden if tool == "add_widget" else shown))]


def _named(widget: Dict[str, Any], said: str) -> bool:
    names = [re.escape(widget["title"])] + ([w.KINDS[widget["kind"]].words] if widget["kind"] not in _ALSO_A_THING else [])
    return any(re.search(rf"\b(?:the|my|that)\s+(?:{name})\b", said, re.I) for name in names)


async def _preset_match(said: str, shelf: Any) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Saving a set of widgets, and using, timing or deleting one there is."""
    found = _SAVE_SET.fullmatch(said)
    if found:
        return "widget_preset", {"action": "save", "name": found.group("name").strip()}
    for pattern, arguments in ((_DROP_SET, {"action": "delete"}), (_USE_WHEN, {"action": "when"}),
                               (_NOT_WHEN, {"action": "when", "when": ""}), (_USE_SET, {"action": "use"})):
        found = pattern.fullmatch(said)
        if found and await shelf.preset(found.group("name")) is not None:
            mood = found.groupdict().get("mood")
            return "widget_preset", {**arguments, "name": found.group("name").strip(), **({"when": mood.lower()} if mood else {})}
    return None


def _size_words(sized: "re.Match[str]") -> str:
    size = (sized.group("size") or "").lower()
    if sized.group("verb"):
        return "smaller" if sized.group("verb").lower() == "shrink" else "bigger"
    if size.startswith("as "):
        return "tiny" if "small" in size else "huge"
    lot = re.search(r"lot|much|way", sized.group("lot") or "", re.I)
    return f"much {size}" if lot and size not in ("huge", "enormous", "tiny") else size


async def _own(context: Any, words: str) -> Optional[Dict[str, Any]]:
    """One of the owner's own pages or checklists by this name: {"kind", "settings", "title"}."""
    plain = " ".join(re.sub(r"\b(?:my|the|a|page|tracker|check\s*list|list|widget)\b", " ", words, flags=re.I).split())
    if not plain:
        return None
    pages = context.get("custom_pages")
    page = await pages.find(plain) if pages is not None else None
    as_page = {"kind": "page", "settings": {"page_id": page["id"]}, "title": page["title"]} if page is not None else None
    if as_page is not None and not re.search(r"\blist\b", words, re.I):
        return as_page
    lists = context.get("checklists")
    found = await lists.find(plain) if lists is not None else None
    if found is not None:
        return {"kind": "checklist", "settings": {"checklist_id": found["id"]}, "title": found["title"]}
    return as_page


async def _until(context: Any, event: str) -> Dict[str, Any]:
    """The day an event is on: one of their countdowns, else a date the words give ("Christmas", "March 3")."""
    event = re.sub(r"^(?:the|my)\s+|\s+(?:on|to)\s+(?:the|my)\s+(?:main\s+)?screen$", "", event.strip(" .?!"), flags=re.I)
    countdowns = context.get("countdowns")
    if countdowns is not None:
        found = await countdowns.find(event)
        if found is not None:
            return {"title": found["title"], "until": found["day"]}
    from ...scheduler import phrases

    now = datetime.now()
    when = phrases.parse(f"on {event}", now) or phrases.parse(event, now)
    if when is None or when.kind != "once" or when.run_at is None:
        raise w.WidgetError(f"I don't know what day {event} is. Say it with the date, e.g. “add a days until {event} on June 12 widget”, "
                            f"or say “count down to {event}” first and I'll look it up.")
    return {"title": _cap(event), "until": when.run_at.strftime("%Y-%m-%d")}


_DATED = re.compile(r"(?P<event>.+?)\s+(?:on|\()\s*(?P<day>[a-z]+\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{1,2}\s+[a-z]+(?:\s+\d{4})?)\)?", re.I)
_WEATHER_IN = re.compile(r"(?:the\s+)?(?:weather|temperature|forecast)\s+(?:in|for|at)\s+(?P<a>[\w .'-]{2,40})"
                         r"|(?P<b>[\w .'-]{2,40}?)\s+(?:weather|forecast)", re.I)
_NAMED_COUNTER = re.compile(r"(?P<thing>[\w' -]{2,30}?)\s+(?:counter|tally)(?P<daily>\s+(?:for\s+)?(?:today|each\s+day|every\s+day|daily))?", re.I)


async def what_kind(ctx: Any, what: str) -> Dict[str, Any]:
    """What to add for these words: {"kind", "settings", "title"}, making a page for it when it's nothing built in."""
    words = " ".join(what.split())
    event = countdown_to(words)
    if event:
        dated = _DATED.fullmatch(event)
        found = await _until(ctx, dated.group("day") if dated else event)
        title = _cap(re.sub(r"^(?:the|my)\s+", "", dated.group("event"), flags=re.I)) if dated else found["title"]
        return {"kind": "countdowns", "settings": {"until": found["until"]}, "title": title}
    kind = w.kind_of(words)
    place = _WEATHER_IN.fullmatch(words) if kind is None else None
    if place:
        where = _cap(place.group("a") or place.group("b"))
        return {"kind": "weather", "settings": {"place": where}, "title": where}
    if kind == "checklist":
        return await _checklist(ctx)
    if kind == "counter":
        return await counter(ctx, "Counter", daily=False)
    if kind is not None:
        return {"kind": kind, "settings": {}, "title": ""}
    own = await _own(ctx, words)
    if own is not None:
        return own
    counts = _COUNTS.fullmatch(words) or _NAMED_COUNTER.fullmatch(words)
    if counts:
        return await counter(ctx, counts.group("thing"), daily=bool(counts.group("daily")))
    pages, orchestrator = ctx.get("custom_pages"), ctx.get("orchestrator")
    if pages is None or orchestrator is None:
        raise w.WidgetError("I can't make a new kind of widget here. Built in: " + built_in() + ".")
    spec = await custom_pages.design(orchestrator.ask, f"a small card that is for: {words}. Use one part if one will do, three at most.")
    spec["parts"] = spec["parts"][:3]
    page = await pages.make(spec)
    return {"kind": "page", "settings": {"page_id": page["id"]}, "title": page["title"], "made": page}


async def _checklist(ctx: Any) -> Dict[str, Any]:
    """The checklist they used last; with none yet, a new one to fill in."""
    lists = ctx.get("checklists")
    if lists is None:
        raise w.WidgetError("Checklists aren't available here.")
    every = await lists.all()
    chosen = every[0] if every else await lists.create("To do", [])
    return {"kind": "checklist", "settings": {"checklist_id": chosen["id"]}, "title": chosen["title"]}


async def counter(ctx: Any, thing: str, daily: bool) -> Dict[str, Any]:
    pages = ctx.get("custom_pages")
    if pages is None:
        raise w.WidgetError("Counters aren't available here.")
    title = _cap(re.sub(r"^(?:the|my|a|an)\s+", "", thing.strip(), flags=re.I))[:40] or "Counter"
    page = await pages.make({"title": title, "parts": [{"kind": "counter", "label": title, "step": 1, "daily": daily}]})
    return {"kind": "counter", "settings": {"page_id": page["id"]}, "title": title, "made": page}


_PROPER = ("Santa", "Spotify", "Google", "Christmas", "NASA")   # kept capitalized ("the Santa tracker")


def built_in() -> str:
    def said(label: str) -> str:
        return label if label.split(" ")[0] in _PROPER else label[:1].lower() + label[1:]

    return ", ".join(said(k.label) if name != "stats" else "this PC" for name, k in w.KINDS.items() if name != "page")


def _name(widget: Dict[str, Any]) -> str:
    name = widget["title"]
    return name if re.search(r"widget", name, re.I) else f"{name} widget"


def _place(widget: Dict[str, Any]) -> Dict[str, int]:
    return {k: widget[k] for k in ("x", "y", "w", "h")}


async def put_up(ctx: Any, what: str, where: str = "", title: str = "") -> Dict[str, Any]:
    """Add the widget these words mean: {"widget", "made": the page made for it or None}. Nothing is left behind if there's no room."""
    shelf = ctx.get("widgets")
    found = await what_kind(ctx, what)
    try:
        widget = await shelf.add(found["kind"], title=_cap(title) or found["title"], settings=found["settings"], where=where)
    except w.WidgetError:
        if found.get("made"):
            await ctx.get("custom_pages").delete(found["made"]["id"])
        raise
    return {"widget": widget, "made": found.get("made")}


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "add_widget",
        "Put a widget (a small card) on JARVIS's main screen. `what`: a built-in one -- clock, timers, countdowns, weather, next "
        "event, now playing, note, checklist, counter, this PC, the Santa tracker (Google's, 1 December to 6 January) -- or 'days until Christmas', or one of the owner's own pages or "
        "checklists by name, or in their own words what a new one should do ('counts my pushups today'). back=true brings back one "
        "that was removed. `where`: left, right, top left, bottom right...",
        {"type": "object", "properties": {
            "what": {"type": "string", "description": "Which widget, or what a new one is for"},
            "where": {"type": "string", "description": "Where on the screen, if they said"},
            "title": {"type": "string", "description": "A name for it, if they gave one"},
            "back": {"type": "boolean", "description": "Bring back one that was removed"},
        }, "required": ["what"]},
        category="widget card screen add put show clock weather timers countdown note checklist counter",
        timeout=120.0,
    )
    async def add_widget(ctx, what: str, where: str = "", title: str = "", back: bool = False):
        shelf = ctx.get("widgets")
        if shelf is None:
            return fail("Widgets aren't available here.")
        words = " ".join((what or "").split())
        words = re.sub(r"^(?:a|an|the|my|another|new)\s+|\s+widgets?$", "", words, flags=re.I).strip()
        try:
            if back:
                return await _bring_back(shelf, words)
            if not words:
                return fail(f"Which widget? There's {built_in()}, or say what a new one should count, list or show.")
            again = await _same_again(shelf, words)
            if again is not None:
                if where:
                    again = await _go(shelf, again, where) or again
                return ok({"widget": again}, f"Put the {_name(again)} back on your screen, {shelf.where(again)}.")
            put = await put_up(ctx, words, where, title)
        except (w.WidgetError, custom_pages.PageError) as exc:
            return fail(str(exc))
        widget, made = put["widget"], put["made"]
        spot = shelf.where(widget)
        said = f"Added the {_name(widget)} to your screen, {spot}."
        if made:
            parts = ", ".join(f"{p['label']} ({p['kind']})" for p in made["parts"])
            said = f"Made a “{widget['title']}” widget ({parts}) and put it on your screen, {spot}. It's in Your pages too."
        from ...services import show_mode

        if widget.get("kind") not in show_mode.SAFE_WIDGETS and show_mode.is_on(ctx.get("settings_store")):
            return ok({"widget": widget}, said + " It shows once you say “I'm done showing”.")
        return ok({"widget": widget}, said + " Say “edit my widgets” to drag or resize it.")

    @registry.add(
        "my_widgets",
        "The widgets on JARVIS's main screen and the ones that can be added. edit=true turns on arranging them (drag, resize, "
        "remove) on the screen, edit=false turns it off.",
        {"type": "object", "properties": {"edit": {"type": "boolean"}}},
        category="widget card screen edit arrange list",
    )
    async def my_widgets(ctx, edit: Optional[bool] = None):
        shelf = ctx.get("widgets")
        if shelf is None:
            return fail("Widgets aren't available here.")
        shown = await shelf.all()
        if edit is not None:
            bus.publish("widgets.edit", {"on": bool(edit)}, source="widgets")
            if not edit:
                return ok({"editing": False}, "Done: your widgets stay where they are.")
            if not shown:
                return ok({"editing": True}, "You don't have any widgets yet. Press + on the screen to pick one, or say “add a weather widget”.")
            return ok({"editing": True}, "You can arrange your widgets now: drag one to move it, pull its corner to resize it, and the × "
                                         "removes it. Say “done editing widgets” or press Done when you're finished.")
        names = "On your screen: " + ", ".join(s["title"] for s in shown) + ". " if shown else "You don't have any widgets on the screen. "
        return ok({"widgets": shown}, names + f"You can add: {built_in()}, one of your own pages, or a new one: say what it should "
                                              "count, list or show.")

    @registry.add(
        "change_widget",
        "Move, resize or rename a widget on JARVIS's main screen. `move`: left, right, up, down, top left, bottom right... "
        "`size`: bigger, smaller, wider, narrower, taller, shorter, much bigger, huge, tiny.",
        {"type": "object", "properties": {
            "widget": {"type": "string", "description": "Which widget, by name"},
            "move": {"type": "string"}, "size": {"type": "string"},
            "title": {"type": "string", "description": "A new name for it"},
        }, "required": ["widget"]},
        category="widget card screen move resize bigger smaller rename",
    )
    async def change_widget(ctx, widget: str, move: str = "", size: str = "", title: str = ""):
        shelf = ctx.get("widgets")
        if shelf is None:
            return fail("Widgets aren't available here.")
        found = await shelf.find(widget)
        if found is None:
            return fail(await _none_called(shelf, widget))
        said: List[str] = []
        if title:
            old = _name(found)
            found = await shelf.update(found["id"], title=title)
            said.append(f"The {old} is called “{found['title']}” now.")
        if size:
            found, words = await _resize(shelf, found, size)
            said.append(words)
        if move:
            moved = await _go(shelf, found, move)
            if moved is None:
                return fail(" ".join(said + [f"There's no free room {_towards(move)} for the {_name(found)}. Move or shrink another widget first."]))
            said.append(f"The {_name(found)} is already there." if _place(moved) == _place(found) else
                        f"Moved the {_name(found)}: it's {shelf.where(moved)}.")
            found = moved
        if not said:
            return fail("Say what to change: “bigger”, “to the left”, or a new name.")
        return ok({"widget": found}, " ".join(said))

    @registry.add(
        "remove_widget",
        "Take a widget off JARVIS's main screen (all=true: every one). What's in it is kept, so it can be brought back.",
        {"type": "object", "properties": {
            "widget": {"type": "string", "description": "Which widget, by name"}, "all": {"type": "boolean"},
        }},
        category="widget card screen remove hide reset",
    )
    async def remove_widget(ctx, widget: str = "", all: bool = False):          # noqa: A002 -- the word they'd use
        shelf = ctx.get("widgets")
        if shelf is None:
            return fail("Widgets aren't available here.")
        if all:
            gone = await shelf.reset()
            if not gone:
                return ok({"removed": 0}, "There are no widgets on your screen.")
            return ok({"removed": len(gone)}, (f"Took all {len(gone)} widgets off your screen." if len(gone) > 1 else
                                               "Took your widget off the screen.") + " Say “bring my widgets back” to have them again.")
        found = await shelf.find(widget)
        if found is None:
            return fail(await _none_called(shelf, widget))
        await shelf.remove(found["id"])
        return ok({"widget": found}, f"Removed the {_name(found)}. Say “undo that” or “bring back my {found['title'].lower()} widget” "
                                     "to have it again.")

    @registry.add(
        "widget_preset",
        "Whole sets of widgets under a name ('school day', 'gaming', 'night'). action: save (what's on the screen now), use, delete, "
        "list, or when (show it by itself at a time of day: `when` = morning, day, evening, night, or empty to stop that).",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["save", "use", "delete", "list", "when"]},
            "name": {"type": "string"}, "when": {"type": "string", "enum": ["morning", "day", "evening", "night", ""]},
        }, "required": ["action"]},
        category="widget preset layout set save use switch",
    )
    async def widget_preset(ctx, action: str, name: str = "", when: str = ""):
        shelf = ctx.get("widgets")
        if shelf is None:
            return fail("Widgets aren't available here.")
        try:
            if action == "list":
                sets = await shelf.presets()
                if not sets:
                    return ok({"presets": []}, "You haven't saved a set of widgets yet. Arrange some, then say “save my widgets as school day”.")
                return ok({"presets": sets}, "Your sets of widgets: " + ", ".join(
                    s["name"] + (f" (comes up by itself {' and '.join(_WHEN_WORDS[m] for m in s['moods'] if m in _WHEN_WORDS)})"
                                 if s["moods"] else "") for s in sets) + ".")
            if action == "save":
                made = await shelf.save_preset(name)
                return ok({"preset": made}, f"Saved {'these' if made['widgets'] != 1 else 'this'} {made['widgets']} "
                                            f"widget{'s' if made['widgets'] != 1 else ''} as “{made['name']}”. "
                                            f"Say “use my {made['name'].lower()} widgets” to switch to them.")
            if action == "delete":
                gone = await shelf.delete_preset(name)
                return ok({}, f"Deleted the “{gone['name']}” set. The widgets themselves are still there.")
            if action == "when":
                if when and when not in _WHEN_WORDS:
                    return fail("Say morning, day, evening or night.")
                made = await shelf.preset_moods(name, [when] if when else [])
                return ok({"preset": made}, f"Your “{made['name']}” widgets come up by themselves {_WHEN_WORDS[when]} now." if when else
                          f"Your “{made['name']}” widgets only come up when you ask for them now.")
            used = await shelf.use_preset(name)
            return ok(used, f"Switched to your “{used['name']}” widgets." if used["shown"] else
                      f"“{used['name']}” is empty: the widgets in it are gone.")
        except (w.WidgetError, KeyError) as exc:
            return fail(str(exc).strip("'\""))


async def _same_again(shelf: Any, words: str) -> Optional[Dict[str, Any]]:
    """One asked for again after being removed: the same one, with everything it had ("add a pushups widget")."""
    old = await shelf.find(words, hidden=True)
    if old is None:
        return None
    kind = w.kind_of(words)
    if kind is not None:
        if w.KINDS[kind].many or old["kind"] != kind or any(s["kind"] == kind for s in await shelf.all()):
            return None
    elif w._plain(old["title"]) != w._plain(words):
        return None
    return await shelf.bring_back(old["id"])


async def _bring_back(shelf: Any, words: str):
    if not words:
        rows = await shelf.db.fetch_all("SELECT id FROM widgets WHERE hidden = 1 AND updated_at ="
                                        " (SELECT MAX(updated_at) FROM widgets WHERE hidden = 1) ORDER BY created_at")
        if not rows:
            return fail("No widgets have been removed, so there are none to bring back.")
        back = []
        for row in rows:
            try:
                back.append(await shelf.bring_back(row["id"]))
            except w.WidgetError:
                continue
        if not back:
            return fail("There's no room for them now, or the same ones are up already.")
        return ok({"widgets": back}, "Brought back " + ", ".join(b["title"] for b in back) + ".")
    widget = await shelf.find(words, hidden=True)
    if widget is None:
        up = await shelf.find(words)
        if up is not None:
            return ok({"widget": up}, f"The {_name(up)} is already on your screen.")
        gone = [g["title"] for g in (await shelf.all(hidden=True))[-6:]]
        return fail(f"There's no removed widget called “{words}”." + (f" Removed ones: {', '.join(gone)}." if gone else ""))
    widget = await shelf.bring_back(widget["id"])
    return ok({"widget": widget}, f"Brought the {_name(widget)} back, {shelf.where(widget)}, with everything it had.")


def _towards(move: str) -> str:
    return {"up": "further up", "down": "further down"}.get(move.lower().strip(), f"at the {move.strip()}")


async def _none_called(shelf: Any, words: str) -> str:
    shown = await shelf.all()
    if not shown:
        return "There are no widgets on your screen. Say “add a weather widget” to put one there."
    return f"There's no widget called “{words}” on your screen. There's " + ", ".join(s["title"] for s in shown) + "."


async def _go(shelf: Any, widget: Dict[str, Any], move: str) -> Optional[Dict[str, Any]]:
    """The nearest free place in that direction; None when there's no room there."""
    wide, high = min(widget["w"], w.CORE[0]), widget["h"]
    words = set(re.findall(r"[a-z]+", move.lower()))
    near = w.corner(move, wide, high, widget["x"], widget["y"], shelf.rows)
    if near is None:
        return None
    others = [o for o in await shelf.all() if o["id"] != widget["id"]]
    spot = w.free_spot(others, wide, high, near, shelf.rows)
    if spot is None or ("left" in words and spot[0] >= w.CORE[0]) or ("right" in words and spot[0] < w.CORE[0]):
        return None
    return await shelf.settle(widget["id"], spot[0], spot[1], wide, high)


async def _resize(shelf: Any, widget: Dict[str, Any], size: str) -> Tuple[Dict[str, Any], str]:
    words = size.lower().split()
    by = next((_SIZES[word] for word in words if word in _SIZES), None)
    if by is None:
        return widget, f"I don't know the size “{size}”. Say bigger, smaller, wider, taller or shorter."
    times = 2 if "much" in words else 1
    wide, high = w.fits(widget["kind"], max(1, min(w.CORE[0], widget["w"] + by[0] * times)), max(1, widget["h"] + by[1] * times))
    smaller = min(by) < 0
    if (wide, high) == (widget["w"], widget["h"]):
        return widget, f"The {_name(widget)} is already as {'small' if smaller else 'big'} as it goes."
    x = min(widget["x"], w.CORE[0] - wide) if widget["x"] < w.CORE[0] else widget["x"]
    changed = await shelf.settle(widget["id"], min(x, w.COLUMNS - wide), min(widget["y"], max(0, shelf.rows - high)), wide, high)
    words_said = ("as small as it goes" if smaller else "as big as it goes") if abs(by[0]) == 9 else size.lower()
    return changed, f"Made the {_name(changed)} {words_said}."
