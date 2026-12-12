"""Get to know me (2.0.3): a short interview, and what JARVIS does with the answers.

"Get to know me" asks one question at a time, in the chat, out loud or on the You page. Every question
can be skipped, and the whole thing stopped and picked up later. Each answer changes something real:

  what to call you      the name JARVIS uses
  what you're into      answers that fit you, and "what's new for me?"
  your days             planning and suggestions
  what you open first   an automation that opens them (or "start my day")
  when the day starts   the time of the morning brief
  news                  headlines in the morning brief
  teams                 results and games in the brief (services/sports.py)
  food, people, goals   kept in mind; birthdays are mentioned before they come round
  how to answer         the answer-length setting

After that it asks a small follow-up now and then (one a day at most, on the JARVIS screen, never a
notification). What's said is kept encrypted on this PC. A local model is told about it; an online one
only if the owner switches that on. Each answer can be changed or deleted, which undoes what it set up.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable, Dict, List, NamedTuple, Optional, Tuple

from ..core.events import bus
from ..core.util import new_id, now_iso
from ..security.vault import protect, reveal

logger = logging.getLogger("jarvis.about_you")

STORE = "about_you"
PENDING_S = 45 * 60
MAX_ANSWER = 1000
MAX_MORE = 60
MAX_OPENS = 8


class AboutError(Exception):
    """Something the owner should be told plainly."""


class Question(NamedTuple):
    key: str
    label: str
    ask: str
    used_for: str
    example: str = ""
    choices: Tuple[Tuple[str, str], ...] = ()        # (what's saved, what's shown)


QUESTIONS: Tuple[Question, ...] = (
    Question("name", "What to call you", "What should I call you?", "The name I use for you."),
    Question("interests", "What you're into", "What are you into? Hobbies, games, shows, music, anything you like.",
             "Answers and ideas that fit you, and “what's new for me?”.", "3D printing, strategy games, cooking"),
    Question("days", "Your days", "What does a normal day look like for you?",
             "Planning your day, and suggesting things at sensible times.", "work 9 to 5, gym after, free on weekends"),
    Question("opens", "What you open first", "What do you usually open first on your PC? I can open them for you.",
             "Opening them for you.", "Discord, Spotify, youtube.com"),
    Question("opens_when", "When to open them", "When should I open them: the first time you're at the PC each day, "
             "at a set time, or only when you say “start my day”?", "The automation that opens them.", "",
             (("first", "First time at the PC each day"), ("asked", "Only when I say “start my day”"))),
    Question("start", "When your day starts", "What time does your day usually start? I'll have your morning brief "
             "ready then.", "The time of your morning brief.", "7:30"),
    Question("news", "Morning news", "What would you like news about in the morning? Say “my interests”, name some "
             "topics, or say “none”.", "Headlines in your morning brief. Only the topic words are searched for.",
             "space, electric cars", (("my interests", "My interests"), ("none", "No news"))),
    Question("teams", "Your teams", "Do you follow any sports teams?",
             "Results and today's games in your morning brief, and scores when you ask.", "Yankees, Bears"),
    Question("food", "Food", "Any food you love, avoid or can't eat?", "Recipe and restaurant ideas.",
             "love Thai, no mushrooms, allergic to peanuts"),
    Question("people", "Your people", "Who should I know about? Family, friends, pets, and birthdays if you like.",
             "Knowing who you mean, and a mention in your brief before a birthday.",
             "Sam is my sister, birthday May 4; Rex is my dog"),
    Question("goals", "What you're working toward", "What are you working toward at the moment?",
             "Suggestions that help you get there. Say “my goal is …” to track one properly.", "learning Spanish"),
    Question("printer", "Your 3D printer", "Do you have a 3D printer? Which one, or how big is its bed?",
             "Every 3D model I make says whether it fits it.", "Bambu Lab A1 mini, or 220 by 220",
             (("none", "I don't have one"),)),
    Question("style", "How I answer", "How do you like your answers: short, normal or detailed?",
             "How long my answers are.", "",
             (("concise", "Short"), ("balanced", "Normal"), ("detailed", "Detailed"))),
    Question("anything", "Anything else", "Last one: anything else I should know, or something I should never do?",
             "Kept in mind in every answer."),
)
BY_KEY = {q.key: q for q in QUESTIONS}

# When there's no model to think of one (or it thinks of a bad one).
MORE = (
    "What's your favourite way to spend a free evening?", "What music do you put on the most?",
    "What have you watched lately that you really liked?", "What's something you keep meaning to do?",
    "Which part of your week would you happily hand over to me?", "Where would you go if you had a week off?",
    "What would you like to get better at this year?", "Are you more of a morning person or a night owl?",
    "What do you usually do to unwind?", "What's a small thing that always makes your day better?",
    "Which apps or sites do you spend the most time in?", "What do you do to stay active, if anything?",
    "What's the last thing you bought that you love?", "What kind of reminders actually work for you?",
)
_PRYING = re.compile(r"password|passcode|\bpin\b|credit|\bcard\b|bank|salary|income|how much (?:money|do you (?:earn|make))"
                     r"|social security|\bssn\b|passport|address|where (?:exactly )?do you live|phone number|medical|diagnos|"
                     r"medication|illness|religio|politic|\bvote|sexual|\bsex\b|weigh|trauma|illegal|drugs?\b", re.I)
MORE_SYSTEM = (
    "You are JARVIS, getting to know the person you work for, the way a good assistant would. Write ONE short, "
    "friendly question that follows up on what they've told you, about one specific thing they mentioned, so you can "
    "help them better day to day. At most 20 words. Never ask about health, money, politics, religion, passwords, "
    "or where they live. Never ask something already answered. Reply with the question only."
)

KNOWN_SITES = {
    "youtube": "youtube.com", "gmail": "mail.google.com", "google": "google.com", "reddit": "reddit.com",
    "twitter": "x.com", "x": "x.com", "netflix": "netflix.com", "twitch": "twitch.tv", "facebook": "facebook.com",
    "instagram": "instagram.com", "tiktok": "tiktok.com", "amazon": "amazon.com", "github": "github.com",
    "chatgpt": "chatgpt.com", "claude": "claude.ai", "wikipedia": "wikipedia.org", "linkedin": "linkedin.com",
    "pinterest": "pinterest.com", "ebay": "ebay.com", "hulu": "hulu.com", "espn": "espn.com", "outlook": "outlook.com",
    "google calendar": "calendar.google.com", "google docs": "docs.google.com", "google drive": "drive.google.com",
    "whatsapp": "web.whatsapp.com", "disney plus": "disneyplus.com", "disney+": "disneyplus.com",
}
_DOMAIN = re.compile(r"(?:https?://)?(?P<host>(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24})(?P<path>/[\w./%-]{0,150})?/?",
                     re.I)

_MONTHS = {name: number for number, names in enumerate((
    ("january", "jan"), ("february", "feb"), ("march", "mar"), ("april", "apr"), ("may",), ("june", "jun"),
    ("july", "jul"), ("august", "aug"), ("september", "sept", "sep"), ("october", "oct"), ("november", "nov"),
    ("december", "dec")), 1) for name in names}
_MONTH = "(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + ")"
_DATE = re.compile(rf"\b(?:{_MONTH}\.?\s+(?:the\s+)?(\d{{1,2}})|(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH})(?:st|nd|rd|th)?\b", re.I)
MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
               "November", "December")


# ===========================================================================
# reading an answer
# ===========================================================================
def tidy(text: str) -> str:
    return re.sub(r"[ \t]+", " ", (text or "").replace("\r", "").replace("’", "'")).strip()[:MAX_ANSWER]


def name_in(text: str) -> str:
    """"you can call me Sam" -> "Sam"."""
    said = tidy(text).split("\n")[0].strip(" .!\"“”")
    said = re.sub(r"^(?:(?:oh|um|well|hi|hey)[,!]?\s+)?(?:you\s+can\s+|just\s+|please\s+)*(?:call\s+me|my\s+name(?:'s|\s+is)|it's|"
                  r"i'm|i\s+am|i\s+go\s+by|everyone\s+calls\s+me|people\s+call\s+me)\s+", "", said, flags=re.I)
    said = re.sub(r"^just\s+|(?:\s+(?:is\s+fine|please|works|will\s+do))+$", "", said, flags=re.I).strip(" .!,")
    if not said or len(said) > 40 or len(said.split()) > 4 or not re.search(r"[^\W\d_]", said):
        raise AboutError("Just the name or nickname you'd like, e.g. “Sam”.")
    return said[0].upper() + said[1:]


_LEAD = re.compile(
    r"^(?:(?:and|also|plus|or|then|oh|um|uh|well|mostly|mainly|usually|probably|definitely|obviously|maybe|sometimes|just|really|open|launch)\s+"
    r"|i(?:'m|\s+am)?\s+|(?:really|also|usually|always|mostly|do|like\s+to|love\s+to|enjoy)\s+"
    r"|(?:like|love|enjoy|into|big\s+on|a\s+(?:big\s+)?fan\s+of|interested\s+in|obsessed\s+with|collect|follow)\s+"
    r"|(?:play|playing|watch|watching|listen(?:ing)?\s+to|read|reading|go(?:ing)?|do(?:ing)?|make|making)\s+"
    r"|(?:a\s+lot\s+of|lots\s+of|some|all\s+kinds\s+of|stuff\s+like|things\s+like|my|the)\s+)+", re.I)


def things_in(text: str, most: int = 12, words: int = 5) -> List[str]:
    """The separate things in "I like gaming, 3D printing and F1, oh and cooking"."""
    out: List[str] = []
    for piece in re.split(r"[,;\n•]+|\.\s+|\s+(?:and|&|plus|then)\s+", tidy(text)):
        piece = _LEAD.sub("", piece.strip(" .!?\"“”-")).strip(" .!?\"“”-")
        piece = re.sub(r"\s+(?:a\s+lot|too|as\s+well|mostly|usually|and\s+stuff|and\s+so\s+on|etc|sometimes|first)$", "", piece, flags=re.I)
        if 1 < len(piece) <= 60 and len(piece.split()) <= words and piece.lower() not in {o.lower() for o in out} \
                and not re.fullmatch(r"(?:nothing|none|not much|not really|idk|i don'?t know|stuff|things|it|that|oh|um|uh|well|etc)", piece, re.I):
            out.append(piece)
    return out[:most]


_NONE = re.compile(r"(?:no(?:pe|ne|thing|t\s+really|t\s+any)?|nah|don'?t\s+(?:have\s+any|follow\s+any|care)|"
                   r"i\s+don'?t(?:\s+(?:follow|have|want)\s+any(?:thing)?)?|no\s+(?:news|teams?|thanks?)|not\s+(?:for\s+me|into\s+sports?))"
                   r"(?:[,.!\s].{0,30})?", re.I)


def clock_in(text: str) -> str:
    """"around half past 7", "7ish", "6:45am", "noon" -> "07:30"... or "" when there's no time in it."""
    said = " ".join(tidy(text).lower().split())
    if re.search(r"\b(?:noon|midday)\b", said):
        return "12:00"
    half = re.search(r"\b(half|quarter)\s+(past|after|to|till)\s+(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b", said)
    words = {w: i for i, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)}
    if half:
        hour = words.get(half.group(3)) or int(half.group(3))
        minute = {"half": 30, "quarter": 15}[half.group(1)]
        if half.group(2) in ("to", "till"):
            hour, minute = hour - 1, 60 - minute
    else:
        found = (re.search(r"\b(\d{1,2})[:.](\d{2})(?!\d)", said) or re.search(r"\b(\d{1,2})(?=\s*(?:am|pm|a\.m|p\.m|ish|o'?clock)|\b)", said))
        if found:
            hour, minute = int(found.group(1)), int(found.group(2)) if found.lastindex and found.lastindex > 1 else 0
        else:
            spelled = re.search(r"\b(" + "|".join(words) + r")\b(?:[- ](thirty|fifteen|forty[- ]five))?", said)
            if not spelled:
                return ""
            hour = words[spelled.group(1)]
            minute = {"thirty": 30, "fifteen": 15}.get(spelled.group(2) or "", 45 if spelled.group(2) else 0)
    if hour > 23 or minute > 59 or hour < 0:
        return ""
    if re.search(r"\d\s*(?:pm|p\.m)|\b(?:afternoon|evening|at\s+night)\b", said) and hour < 12:
        hour += 12
    elif re.search(r"\d\s*(?:am|a\.m)", said) and hour == 12:
        hour = 0
    elif 1 <= hour <= 3 and not re.search(r"\d\s*(?:am|a\.m)|morning", said):
        hour += 12                       # "my day starts at 2": a late shift, not the middle of the night
    return f"{hour:02d}:{minute:02d}"


def style_in(text: str) -> str:
    said = tidy(text).lower()
    if re.search(r"\b(?:short|brief|concise|quick|to the point|straight|one line|less)\b", said):
        return "concise"
    if re.search(r"\b(?:detail(?:ed|s)?|long|thorough|in depth|full|explain|everything|more)\b", said):
        return "detailed"
    if re.search(r"\b(?:normal|medium|balanced|middle|either|in between|depends|whatever)\b", said):
        return "balanced"
    raise AboutError("Short, normal or detailed?")


def when_in(text: str) -> str:
    """When to open their things: "first", "asked" or "HH:MM"."""
    said = tidy(text).lower()
    if said in ("first", "asked"):
        return said
    if re.search(r"\bstart\s+my\s+day\b|\bwhen\s+i\s+(?:ask|say|tell)|\bonly\s+(?:when|if)\b|\bnever\b|\bmyself\b|\bdon'?t\b", said):
        return "asked"
    clock = clock_in(re.sub(r"\bfirst\s+one\b|\bone\b", "", said))
    if clock and re.search(r"\d|noon|midday|half|quarter", said):
        return clock
    if re.search(r"\bfirst\b|\beach\s+day\b|\bevery\s+(?:day|morning)\b|\bsit\s+down\b|\bturn\s+(?:it|the|my)|\bstart\s+up\b|\blog\s*(?:in|on)\b|"
                 r"\bautomatic|\byes\b|\bsure\b|\bwhen\s+i\s+(?:get|start|open)", said):
        return "first"
    raise AboutError("The first time you're at the PC each day, at a time like 8:30, or only when you say “start my day”?")


PETS = ("dog", "cat", "pet", "puppy", "kitten", "hamster", "rabbit", "bunny", "bird", "parrot", "fish", "horse", "pony",
        "guinea pig", "tortoise", "turtle", "lizard", "snake", "ferret")


_KIN = {"mom": "mum", "mother": "mum", "mommy": "mum", "mummy": "mum", "ma": "mum", "father": "dad", "daddy": "dad", "pa": "dad",
        "grandma": "gran", "granny": "gran", "grandmother": "gran", "nan": "gran", "nana": "gran", "grandpa": "grandad",
        "granddad": "grandad", "grandfather": "grandad", "bro": "brother", "sis": "sister", "wife": "wife", "hubby": "husband",
        "gf": "girlfriend", "bf": "boyfriend", "bestie": "best friend", "doggy": "dog", "puppy": "dog", "kitty": "cat", "kitten": "cat"}


def _kin(relation: str) -> str:
    said = " ".join(relation.lower().split())
    return _KIN.get(said, said)


def person_in(text: str, who: str) -> Optional[Dict[str, Any]]:
    """Find "Sam" or "my sister" in "Sam is my sister, birthday May 4; Rex is my dog": name, relation, pet, birthday."""
    wanted = " ".join((who or "").split()).strip(" ,.?!")
    relation = re.fullmatch(r"(?:my|our)\s+([a-z][a-z -]{1,20})", wanted, re.I)
    found: Optional[Dict[str, Any]] = None
    for piece in re.split(r"[;\n]|\.\s+", tidy(text)):
        piece = piece.strip(" ,.")
        named = re.search(r"\b([A-Z][\w'-]+)\s+is\s+(?:my|our)\s+([a-z][a-z -]{1,20}?)(?=[,.;]|\s+(?:and|who|with|birthday|born)\b|$)", piece) \
            or re.search(r"\b(?:my|our)\s+([a-z][a-z -]{1,20}?)(?:,)?\s+([A-Z][\w'-]+)\b", piece)
        if named:
            name, rel = (named.group(1), named.group(2)) if " is " in named.group(0) else (named.group(2), named.group(1))
        else:
            mine = re.search(r"\b(?:my|our)\s+([a-z][a-z -]{1,20}?)(?:'s|\s+is|\s+has|,|$)", piece)
            name, rel = "", (mine.group(1) if mine else "")
        rel = rel.strip().lower()
        if relation and rel and _kin(rel) == _kin(relation.group(1)) or not relation and name and name.lower() == wanted.lower():
            found = {"name": name, "relation": rel, "pet": rel in PETS}
            break
    if found is None:
        return None
    for day in birthdays_in(text):
        if day["who"].lower() in ((found["name"] or "").lower(), f"your {found['relation']}"):
            found.update(month=day["month"], day=day["day"])
    return found


def birthdays_in(text: str) -> List[Dict[str, Any]]:
    """[{who, month, day}] from "Sam is my sister, birthday May 4; my mum's birthday is 12 June"."""
    out = []
    pieces = re.split(r"[;\n]|\.\s+|,(?=\s*(?:and\s+)?(?:my\s+\w+|[A-Z][\w-]+)(?:'s|\s+is|\s+was\b|\s+has\b|\s*\())|"
                      r"\band\s+(?=(?:my\s+\w+|[A-Z][\w-]+)(?:'s|\s+is|\s*\())", tidy(text))
    for piece in pieces:
        piece = (piece or "").strip(" ,.")
        found = _DATE.search(piece)
        if not found or not re.search(r"birthday|b-?day|\bborn\b", piece, re.I):
            continue
        month = _MONTHS[(found.group(1) or found.group(4)).lower()]
        day = int(found.group(2) or found.group(3))
        if not 1 <= day <= (29 if month == 2 else 30 if month in (4, 6, 9, 11) else 31):
            continue
        who = re.match(r"(?:and\s+)?(my\s+[\w-]+(?:\s+(?!is\b|was\b|has\b)[A-Z][\w-]+)?|[^\W\d_][\w-]*(?:\s+[A-Z][\w-]+)?)", piece)
        if not who or re.fullmatch(r"(?:birthday|born|on|the|his|her|their|it)", who.group(1), re.I):
            continue
        name = re.sub(r"'s?$", "", who.group(1)).strip()
        name = re.sub(r"^my\b", "your", name, flags=re.I) if name.lower() != "my" else ""
        if name and name.lower() not in ("your birthday", "your own"):
            out.append({"who": name, "month": month, "day": day})
        elif name:
            out.append({"who": "you", "month": month, "day": day})
    return out


def site_in(text: str) -> str:
    """The https address of a site named in an answer, or ""."""
    said = re.sub(r"\s+(?:site|website|page|in\s+(?:the|my)\s+browser|on\s+(?:chrome|edge|firefox))$", "", text.strip().lower())
    said = KNOWN_SITES.get(said, said)
    found = _DOMAIN.fullmatch(said)
    if not found or re.search(r"\.(?:exe|lnk|bat|cmd|msi|txt|docx?|pdf|local|lan|internal|home)$", found.group("host")):
        return ""
    return "https://" + found.group("host") + (found.group("path") or "")


# ===========================================================================
# what's being said: an answer, "skip", or something else entirely
# ===========================================================================
_JARVIS = r"(?:(?:hey\s+|ok(?:ay)?\s+)?jarvis[,:]?\s+)?(?:please\s+|(?:can|could)\s+you\s+|let's\s+|i\s+want\s+you\s+to\s+|i'd\s+like\s+you\s+to\s+)?"
_START = re.compile(
    _JARVIS + r"(?:(?:get|start\s+getting|keep\s+getting)\s+to\s+know\s+(?:me|each\s+other|one\s+another)(?:\s+(?:better|more|a\s+bit(?:\s+better)?))?"
    r"|(?:interview|quiz)\s+me(?:\s+about\s+(?:me|myself))?|learn\s+(?:more\s+)?about\s+me|ask\s+me\s+(?:some\s+|a\s+few\s+)?(?:questions?\s+)?about\s+(?:me|myself|my\s+life)"
    r"|(?:do|start|continue|finish|restart)\s+(?:the\s+)?(?:get(?:ting)?\s+to\s+know\s+(?:me|you)|about\s+me)(?:\s+(?:questions?|interview|thing))?)[.!?]*", re.I)
_MORE = re.compile(_JARVIS + r"ask\s+me\s+(?:something|another(?:\s+(?:one|question))?|more(?:\s+questions?)?|something\s+(?:else|about\s+(?:me|myself)))[.!?]*", re.I)
_SKIP = re.compile(r"(?:skip|pass|next|next\s+(?:one|question)|skip\s+(?:it|this|that|this\s+one|that\s+one)|not\s+that\s+one|"
                   r"(?:i'?d\s+)?rather\s+not(?:\s+say)?|prefer\s+not\s+to(?:\s+say)?|none\s+of\s+your\s+business|no\s+comment|"
                   r"i\s+don'?t\s+know|idk|not\s+sure|dunno)(?:\s+(?:please|thanks))?[.!]*", re.I)
_STOP = re.compile(r"(?:(?:please\s+)?(?:stop|stop\s+(?:it|asking|now|there|the\s+questions?)|that'?s\s+(?:enough|it|all)|enough(?:\s+for\s+now)?|i'?m\s+done|"
                   r"done|quit|cancel|later|maybe\s+later|not\s+now|finish\s+(?:later|this\s+later)|let'?s\s+stop(?:\s+(?:here|there))?|end|pause|"
                   r"never\s*mind))(?:\s+(?:please|thanks|thank\s+you|for\s+now|for\s+today|jarvis))*[.!]*", re.I)
_BACK = re.compile(r"(?:go\s+back|back|previous(?:\s+(?:one|question))?|go\s+back\s+(?:one|a\s+question)|last\s+question\s+again)[.!]*", re.I)
_WHY = re.compile(r"(?:why(?:\s+(?:do\s+you\s+(?:ask|need|want)(?:\s+(?:that|to\s+know(?:\s+that)?))?|are\s+you\s+asking))?|what(?:'s|\s+is)\s+(?:that|it|this)\s+for|"
                  r"what\s+(?:will|do)\s+you\s+(?:do\s+with|use)\s+(?:that|it|this)(?:\s+for)?)\??", re.I)
# A question or an order in the middle of the interview isn't an answer: it's done, and the interview waits.
_ORDER = re.compile(
    r"(?:(?:set|start|cancel)\s+(?:a|an|the|my)\s+(?:\w+\s+){0,3}(?:timer|alarm|stopwatch|countdown)|remind\s+me|turn\s+(?:on|off|up|down)\b|"
    r"(?:pause|resume|skip|next|stop)\s+(?:the\s+|this\s+|my\s+)?(?:song|music|track|video)|show\s+me\b|search\s+(?:for|the|up)\b|look\s+up\b|"
    r"(?:what|who|when|where|how|which)(?:'s|\s+(?:is|are|does|did|was|much|many|long|far|time))\b|(?:can|could|would|will)\s+you\b|"
    r"(?:close|hide|minimi[sz]e)\s+(?:the|this|that|my)\b|lock\s+(?:down|my|the)\b|i'?m\s+leaving\b|good\s+(?:morning|night)\b|"
    r"(?:call|text|email|message)\s+(?!me\b)(?:my|the)\b|/\w)", re.I)


def is_answer(text: str, key: str) -> bool:
    said = " ".join(tidy(text).split())
    if not said:
        return False
    if said.endswith("?") and key not in ("news", "opens_when"):
        return False
    return not _ORDER.match(said)


# ===========================================================================
class AboutYou:
    def __init__(self, store, ask: Optional[Callable[..., Awaitable[str]]] = None, activity=None, audit=None,
                 services: Optional[Dict[str, Any]] = None, launcher: Any = None,
                 online: Callable[[], bool] = lambda: False, today: Callable[[], date] = date.today):
        self.store = store
        self.ask = ask
        self.activity = activity
        self.audit = audit
        self.services = services if services is not None else {}
        self._launcher = launcher
        self.online = online                      # whether answers come from an online model
        self.today = today
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._thinking: Optional[asyncio.Task] = None
        self._lock_made: Optional[asyncio.Lock] = None

    @property
    def _lock(self) -> asyncio.Lock:
        if self._lock_made is None:
            self._lock_made = asyncio.Lock()
        return self._lock_made

    @property
    def launcher(self):
        if self._launcher is None:
            from ..systemmon.apps import shared_launcher

            self._launcher = shared_launcher()
        return self._launcher

    # -- what's kept -------------------------------------------------------------------
    async def _load(self) -> Dict[str, Any]:
        raw = await self.store.get(STORE, {}) or {}
        try:
            kept = json.loads(reveal(raw.get("kept") or "{}"))
        except (ValueError, TypeError):
            kept = {}
        answers = kept.get("answers") or {}
        sports = self.services.get("sports")
        if sports is not None:                    # "follow the Cubs" said anywhere counts as the answer here
            following = ", ".join(t.name for t in await sports.teams())
            had = answers.get("teams", {}).get("text", "")
            if following and had != following:
                answers["teams"] = {"text": following, "at": now_iso(), "via": "teams"}
            elif had and not following:
                answers["teams"]["text"] = "none"
        return {"answers": answers, "skipped": kept.get("skipped") or [], "more": kept.get("more") or [],
                "opens": kept.get("opens") or {}, "before": kept.get("before") or {}, "next_more": kept.get("next_more") or "",
                "passed": kept.get("passed") or [],
                "share_online": bool(raw.get("share_online", False)), "now_and_then": bool(raw.get("now_and_then", True)),
                "card": str(raw.get("card") or ""), "asked_on": str(raw.get("asked_on") or ""),
                "touched": str(raw.get("touched") or "")}

    async def _save(self, state: Dict[str, Any]) -> None:
        kept = {k: state[k] for k in ("answers", "skipped", "more", "opens", "before", "next_more", "passed")}
        await self.store.set(STORE, {"kept": protect(json.dumps(kept, ensure_ascii=False)),
                                     **{k: state[k] for k in ("share_online", "now_and_then", "card", "asked_on", "touched")}},
                             actor="user")
        bus.publish("about_you.changed", {}, source="about_you")

    def _left(self, state: Dict[str, Any]) -> List[str]:
        """The questions still to ask, in order."""
        out = []
        for question in QUESTIONS:
            key = question.key
            if key in state["answers"] or key in state["skipped"]:
                continue
            if key == "opens_when" and not (state["opens"].get("items")):
                continue                          # nothing to open, so no "when"
            out.append(key)
        return out

    # -- answering ------------------------------------------------------------------------
    async def answer(self, key: str, text: str, via: str = "page") -> Dict[str, Any]:
        """Save one answer and do what it's for. {"says", "again"}; again = the same question needs a word more."""
        question = BY_KEY.get(key)
        if question is None:
            raise AboutError("I don't know that question.")
        said = tidy(text)
        if not said:
            raise AboutError("Say something, or skip it.")
        async with self._lock:
            state = await self._load()
            use = getattr(self, f"_use_{key}", None)
            kept, says, again = said, "Got it.", False
            if use is not None:
                kept, says, again = await use(said, state)
            state["answers"][key] = {"text": kept, "at": now_iso(), "via": via}
            state["skipped"] = [k for k in state["skipped"] if k != key]
            state["touched"] = self.today().isoformat()
            if key == "interests":
                state["next_more"] = ""
            await self._save(state)
        if self.activity is not None:
            await self.activity.record(f"Learned from you: {question.label.lower()}", source="about_you")
        return {"key": key, "says": says, "again": again, "answer": kept}

    async def _use_name(self, said: str, state: Dict[str, Any]):
        name = name_in(said)
        personality = await self.store.get("personality", {}) or {}
        state["before"].setdefault("name", personality.get("address_user_as", ""))
        await self.store.patch("personality", {"address_user_as": name})
        return name, f"Nice to meet you, {name}.", False

    async def _use_interests(self, said: str, state: Dict[str, Any]):
        things = things_in(said)
        return said, ("Good to know: " + _and(things) + "." if 1 <= len(things) <= 6 else "Good to know."), False

    async def _use_style(self, said: str, state: Dict[str, Any]):
        style = said if said in ("concise", "balanced", "detailed") else style_in(said)
        personality = await self.store.get("personality", {}) or {}
        state["before"].setdefault("style", personality.get("response_length", "concise"))
        await self.store.patch("personality", {"response_length": style})
        return style, {"concise": "Short it is.", "balanced": "Normal length, then.", "detailed": "I'll go into detail."}[style], False

    async def _use_start(self, said: str, state: Dict[str, Any]):
        clock = clock_in(said)
        if not clock:
            raise AboutError("What time, roughly? E.g. “7:30”.")
        brain = self.services.get("brain")
        if brain is None:
            return said, f"Noted: around {clock}.", False
        rhythm = (await brain.rhythm())["morning"]
        state["before"].setdefault("start", rhythm.get("at", "08:00"))
        item = await brain.set_rhythm("morning", at=clock)
        return said, (f"Your morning brief will be ready at {clock}." if item["on"] else
                      f"Noted: {clock}. Your morning brief is off; say “send my morning brief at {clock}” to have it."), False

    async def _use_news(self, said: str, state: Dict[str, Any]):
        if _NONE.fullmatch(said):
            return "none", "No news, then. You can still ask for it.", False
        if re.search(r"\b(?:my\s+interests|same|what\s+i'?m\s+into|those|all\s+of\s+(?:it|them|that)|what\s+i\s+(?:said|like))\b", said, re.I) \
                or re.fullmatch(r"(?:yes|yeah|sure|yep|ok(?:ay)?)(?:\s+please)?[.!]*", said, re.I):
            topics = things_in(state["answers"].get("interests", {}).get("text", ""))
            if not topics:
                raise AboutError("You haven't told me your interests yet, so name a topic or two, e.g. “space and cars”.")
            return "my interests", f"A headline or two on {_and(topics[:5])} in your morning brief.", False
        topics = things_in(re.sub(r"^(?:news\s+(?:about|on)|anything\s+(?:about|on))\s+", "", said, flags=re.I), most=6)
        if not topics:
            raise AboutError("Name a topic or two, e.g. “space and cars”, or say “none”.")
        return ", ".join(topics), f"A headline or two on {_and(topics)} in your morning brief.", False

    async def _use_printer(self, said: str, state: Dict[str, Any]):
        from . import models3d

        found = models3d.printer_said(said)              # first: "nah, I've got an Ender 3" names one
        if found is None and (said == "none" or _NONE.fullmatch(said)):
            return "none", "No 3D printer, then.", False
        if found is None:
            raise AboutError("I don't know that one's bed. Say its size, e.g. “220 by 220”, or “none”.")
        shelf = self.services.get("models3d")
        if shelf is None:
            return said, "Noted.", False
        had = shelf.printer()
        state["before"].setdefault("printer", {k: had[k] for k in ("name", "bed_mm") if k in had})
        try:
            kept = shelf.set_bed(found["name"], found["bed_mm"])
        except models3d.ModelError as exc:
            raise AboutError(str(exc))
        bed = " × ".join(str(x) for x in kept["bed_mm"] if x)
        return said, f"Got it: {kept['name'] + ', ' if kept['name'] else ''}a {bed} mm bed. Every 3D model will say whether it fits.", False

    async def _use_teams(self, said: str, state: Dict[str, Any]):
        if _NONE.fullmatch(said):
            return "none", "No sports, then.", False
        sports = self.services.get("sports")
        if sports is None:
            return said, "Noted.", False
        from .sports import SportsError, WhichTeam
        from .sports_teams import split_names

        names = split_names(re.sub(r"^(?:yes|yeah|yep|sure)[,.!]?\s+", "", said, flags=re.I))
        followed, unsure = [], []
        for name in names[:10]:
            try:
                followed.append(await sports.follow(name))
            except WhichTeam as exc:
                unsure.append(str(exc))
            except SportsError as exc:
                raise AboutError(str(exc))
        if not followed and not unsure:
            raise AboutError("Which teams?")
        everyone = [t.name for t in await sports.teams()]
        says = f"Following {_and([t.name for t in followed])}." if followed else ""
        if unsure:
            return ", ".join(everyone) or said, (says + " " + " ".join(unsure)).strip(), True
        return ", ".join(everyone), says + " Results and today's games go in your morning brief.", False

    async def _use_people(self, said: str, state: Dict[str, Any]):
        days = birthdays_in(said)
        if not days:
            return said, "I'll remember.", False
        return said, "I'll remember, and mention " + _and(
            [f"{_whose(b['who'])} birthday ({MONTH_NAMES[b['month'] - 1]} {b['day']})" for b in days]) + " before it comes round.", False

    async def _use_goals(self, said: str, state: Dict[str, Any]):
        return said, "Good one. I'll keep it in mind.", False

    async def _use_anything(self, said: str, state: Dict[str, Any]):
        return said, "Understood.", False

    # -- what they open first -----------------------------------------------------------------
    async def _resolve(self, names: List[str]) -> Tuple[List[Dict[str, str]], List[str]]:
        """(what can be opened, what couldn't be found). An installed app wins over a site of the same name."""
        items, missing = [], []
        loop = asyncio.get_event_loop()
        for name in names:
            name = re.sub(r"^(?:open|launch|start)\s+|\s+(?:app|application|program)$", "", name.strip(), flags=re.I)
            url = site_in(name)
            app = None if url and "." in name else await loop.run_in_executor(None, self.launcher.knows, name)
            if app:
                shown = app if app != app.lower() else name[0].upper() + name[1:]
                item = {"kind": "app", "name": shown}
            elif url:
                item = {"kind": "site", "name": name if "." in name else name[0].upper() + name[1:], "url": url}
            else:
                missing.append(name)
                continue
            if item not in items:
                items.append(item)
        return items[:MAX_OPENS], missing

    async def _use_opens(self, said: str, state: Dict[str, Any]):
        if _NONE.fullmatch(said):
            await self._drop_automation(state)
            state["opens"] = {}
            state["answers"].pop("opens_when", None)
            return "none", "Fine, I won't open anything.", False
        items, missing = await self._resolve(things_in(said, most=MAX_OPENS + 4))
        if not items:
            raise AboutError("I couldn't find " + (_and([f"“{m}”" for m in missing[:4]], "or") if missing else "an app in that")
                             + " on this PC. Try the app's name as it is in the Start menu, or a site like youtube.com.")
        when = state["opens"].get("when", "")
        state["opens"] = {**state["opens"], "items": items, "missing": missing}
        says = f"{_and([i['name'] for i in items])}: got it."
        if missing:
            says += f" I couldn't find {_and([f'“{m}”' for m in missing[:4]], 'or')} on this PC, so I left {'it' if len(missing) == 1 else 'them'} out."
        if when:
            says += " " + await self._automate(state, when)
        return ", ".join(i["name"] if i["kind"] == "app" else i["url"][8:] for i in items), says, False

    async def _use_opens_when(self, said: str, state: Dict[str, Any]):
        if not state["opens"].get("items"):
            raise AboutError("Tell me what to open first.")
        when = when_in(said)
        return when, await self._automate(state, when), False

    async def _drop_automation(self, state: Dict[str, Any]) -> None:
        automations, old = self.services.get("automations"), state["opens"].pop("automation_id", "")
        if automations is not None and old:
            automations.stop_automation(old)
            await automations.delete(old)

    async def _automate(self, state: Dict[str, Any], when: str) -> str:
        """Make (or remake) the automation that opens their things. It shows in Automations like any other."""
        opens = state["opens"]
        names = _and([i["name"] for i in opens["items"]])
        automations = self.services.get("automations")
        if when != "asked" and automations is None:
            raise AboutError("Automations aren't running, so I can't set that up just now.")
        await self._drop_automation(state)
        opens["when"] = when
        if when == "asked":
            return f"Say “start my day” and I'll open {names} and give you your brief."
        steps: List[Dict[str, Any]] = [
            {"kind": "launch_app", "name": i["name"]} if i["kind"] == "app"
            else {"kind": "run_tool", "tool": "open_site", "arguments": {"address": i["url"]}} for i in opens["items"]]
        if when == "first":
            trigger: Dict[str, Any] = {"kind": "event", "event": "awareness.first_today"}
            title = f"Open {names} when I first use the PC each day"
        else:
            hour, minute = when.split(":")
            trigger = {"kind": "schedule", "cron": f"{int(minute)} {int(hour)} * * *"}
            title = f"Open {names} at {when}"
        made = await automations.create(name=title[:120], trigger=trigger, actions=steps,
                                        description="Set up from “get to know me”. Change it on the You page.")
        opens["automation_id"] = made["id"]
        if self.audit is not None:
            await self.audit.record("about_you.automation_made", subject="you page", detail={"when": when, "steps": len(steps)})
        if when != "first":
            return f"I'll open {names} at {when} every day."
        awareness = self.services.get("awareness")
        if awareness is not None and not await awareness.enabled():
            return (f"I'll open {names} the first time you're at the PC each day, but noticing that needs “awareness”, which is "
                    "off in Settings. “Start my day” works either way.")
        return f"From tomorrow I'll open {names} the first time you're at the PC each day. “Start my day” does it any time."

    async def usuals(self) -> List[Dict[str, str]]:
        return list((await self._load())["opens"].get("items") or [])

    async def often_open(self, most: int = 6) -> List[str]:
        """Apps they really use, to pick from on the page."""
        awareness = self.services.get("awareness")
        if awareness is None:
            return []
        out: List[str] = []
        loop = asyncio.get_event_loop()
        try:
            rows = await awareness.usage(hours=24 * 14, limit=20)
        except Exception:
            logger.debug("app use unavailable", exc_info=True)
            return []
        for row in rows:
            stem = re.sub(r"\.exe$", "", str(row.get("app") or ""), flags=re.I)
            if row.get("category") == "system" or len(stem) < 3 or re.search(r"host|python|node|lockapp|shell|search", stem, re.I):
                continue
            name = await loop.run_in_executor(None, self.launcher.knows, stem)
            if name and name.lower() not in {o.lower() for o in out}:
                out.append(name if name != name.lower() else name[0].upper() + name[1:])
            if len(out) >= most:
                break
        return out

    # -- skipping, deleting -----------------------------------------------------------------------
    async def skip(self, key: str) -> None:
        if key not in BY_KEY:
            raise AboutError("I don't know that question.")
        async with self._lock:
            state = await self._load()
            if key not in state["answers"] and key not in state["skipped"]:
                state["skipped"].append(key)
            state["touched"] = self.today().isoformat()
            await self._save(state)

    async def forget(self, key: str) -> str:
        """Delete an answer, and undo what it set up."""
        question = BY_KEY.get(key)
        if question is None:
            raise AboutError("I don't know that question.")
        async with self._lock:
            state = await self._load()
            gone = state["answers"].pop(key, None)
            if gone is None:
                raise AboutError("There's no answer there to delete.")
            says = "Deleted."
            before = state["before"].pop(key, None)
            if key in ("name", "style"):
                field = {"name": "address_user_as", "style": "response_length"}[key]
                personality = await self.store.get("personality", {}) or {}
                if personality.get(field) == gone["text"]:             # unless they've changed it themselves since
                    await self.store.patch("personality", {field: before or ("" if key == "name" else "concise")})
                    says = "Deleted, and put back as it was."
            elif key == "start" and before and self.services.get("brain") is not None:
                await self.services["brain"].set_rhythm("morning", at=before)
                says = f"Deleted. Your morning brief is back at {before}."
            elif key in ("opens", "opens_when"):
                had = bool(state["opens"].get("automation_id"))
                await self._drop_automation(state)
                if key == "opens":
                    state["opens"] = {}
                    state["answers"].pop("opens_when", None)
                else:
                    state["opens"].pop("when", None)
                says = "Deleted, and the automation with it." if had else "Deleted."
            elif key == "printer" and self.services.get("models3d") is not None and gone["text"] != "none":
                self.services["models3d"].set_bed_back(before or {})
                says = "Deleted, and your printer's bed with it." if not (before or {}).get("bed_mm") else "Deleted, and put back as it was."
            elif key == "teams" and self.services.get("sports") is not None:
                for team in await self.services["sports"].teams():
                    await self.services["sports"].unfollow(team.key)
                says = "Deleted. I'm not following any teams now."
            if key not in state["skipped"]:
                state["skipped"].append(key)                # deleted on purpose: not asked again by itself
            if gone.get("via") == "chat":
                says += " What you typed is still in that conversation; delete the conversation to lose that too."
            await self._save(state)
        return says

    async def forget_all(self) -> str:
        for key in [q.key for q in QUESTIONS if q.key != "opens_when"]:
            if key in (await self._load())["answers"]:
                await self.forget(key)
        async with self._lock:
            state = await self._load()
            state.update(answers={}, skipped=[], more=[], opens={}, before={}, next_more="", passed=[], touched="")
            await self._save(state)
        self._pending.clear()
        return "I've forgotten everything you told me here."

    # -- the little follow-ups -------------------------------------------------------------------------
    def _facts(self, state: Dict[str, Any], to_them: bool = False) -> List[str]:
        """What they've said, a line each, in their words: for the model, or (to_them) read back to them."""
        lines = []
        for question in QUESTIONS:
            found = state["answers"].get(question.key)
            if not found or question.key in ("opens_when", "style", "news") or found["text"] == "none":
                continue
            label = {"name": "They like to be called", "interests": "Into", "days": "A normal day", "opens": "Opens first on the PC",
                     "start": "Their day starts around", "teams": "Sports teams", "food": "Food", "people": "People and pets",
                     "goals": "Working toward", "printer": "Their 3D printer", "anything": "Also"}[question.key]
            if to_them:
                label = {"name": "You like to be called", "opens": "You open first on the PC", "start": "Your day starts around",
                         "interests": "You’re into", "goals": "You’re working toward",
                         "printer": "Your 3D printer"}.get(question.key, label)
            lines.append(f"{label}: {' '.join(found['text'].split())[:400]}")
        lines += [f"{m['question']} {' '.join(m['answer'].split())[:200]}" for m in state["more"][:20]]
        return lines

    def _may_ask_model(self, state: Dict[str, Any]) -> bool:
        return self.ask is not None and (state["share_online"] or not self.online())

    async def think_of_one(self) -> str:
        """The next follow-up: the model's when there's a model and it's a good one, otherwise from the list."""
        state = await self._load()
        asked = {m["question"].lower() for m in state["more"]} | {p.lower() for p in state["passed"]}
        facts = self._facts(state)
        if facts and self._may_ask_model(state):
            try:
                reply = await asyncio.wait_for(self.ask(
                    "What you know so far:\n" + "\n".join(f"- {f}" for f in facts)
                    + ("\nAlready asked, so not these again:\n" + "\n".join(f"- {a}" for a in sorted(asked)) if asked else "")
                    + "\nYour question:", system=MORE_SYSTEM, purpose="fast", max_tokens=80, temperature=0.7), timeout=40)
                found = re.search(r"[^\n?]{8,180}\?", (reply or "").strip().strip("\"“”"))
                question = " ".join(found.group(0).split()).strip("\"“”* ") if found else ""
                if question and not _PRYING.search(question) and question.lower() not in asked:
                    return question
            except Exception:
                logger.debug("no follow-up from the model", exc_info=True)
        return next((q for q in MORE if q.lower() not in asked), "")

    async def more(self, fresh: bool = False) -> str:
        """The follow-up to ask now ("" = none left). Kept until it's answered or passed."""
        state = await self._load()
        if state["next_more"] and not fresh:
            return state["next_more"]
        question = await self.think_of_one()
        async with self._lock:
            state = await self._load()
            state["next_more"] = question
            await self._save(state)
        return question

    async def answer_more(self, question: str, text: str, via: str = "page") -> str:
        question, said = " ".join(tidy(question).split())[:200], tidy(text)
        if not question or not said:
            raise AboutError("Say something, or pass.")
        async with self._lock:
            state = await self._load()
            state["more"] = ([{"id": new_id("more"), "question": question, "answer": said, "at": now_iso(), "via": via}]
                             + [m for m in state["more"] if m["question"].lower() != question.lower()])[:MAX_MORE]
            state["next_more"], state["touched"] = "", self.today().isoformat()
            state["asked_on"] = state["touched"]
            await self._save(state)
        return "Good to know."

    async def pass_more(self, question: str = "") -> None:
        async with self._lock:
            state = await self._load()
            gone = question or state["next_more"]
            if gone:
                state["passed"] = ([" ".join(gone.split())[:200]] + state["passed"])[:80]
            state["next_more"], state["asked_on"] = "", self.today().isoformat()
            await self._save(state)

    async def change_more(self, more_id: str, text: str) -> None:
        """Change a follow-up's answer; an empty one deletes it."""
        async with self._lock:
            state = await self._load()
            found = next((m for m in state["more"] if m["id"] == more_id), None)
            if found is None:
                raise AboutError("That one isn't there any more.")
            if tidy(text):
                found.update(answer=tidy(text), at=now_iso())
            else:
                state["more"].remove(found)
                state["passed"] = [found["question"], *state["passed"]][:80]
            await self._save(state)

    # -- the interview, in a conversation --------------------------------------------------------------------
    def _ask_next(self, conversation: Optional[str], key: str, ask: str, single: bool = False) -> str:
        self._pending[conversation or ""] = {"key": key, "ask": ask, "at": time.monotonic(), "single": single}
        return ask

    def pending(self, conversation: Optional[str]) -> Optional[Dict[str, Any]]:
        found = self._pending.get(conversation or "")
        if found and time.monotonic() - found["at"] > PENDING_S:
            self._pending.pop(conversation or "", None)
            return None
        return found

    async def begin(self, conversation: Optional[str]) -> str:
        """The first question, or the next one if it was started before."""
        state = await self._load()
        left = self._left(state)
        if not left:
            return await self._ask_more(conversation, "I know the main things already. ", single=True)
        ask = self._ask_next(conversation, left[0], BY_KEY[left[0]].ask)
        if state["answers"] or state["skipped"]:
            return f"Where were we. {ask}"
        return (f"I'd like that. A few quick questions, one at a time: say “skip” to any of them, or “stop” whenever you "
                f"like. Your answers stay on this PC, and you can change or delete them on the You page.\n\n{ask}")

    async def _ask_more(self, conversation: Optional[str], lead: str = "", single: bool = False) -> str:
        question = await self.more()
        if not question:
            self._pending.pop(conversation or "", None)
            return "I've run out of questions. Tell me anything new whenever you like."
        return lead + self._ask_next(conversation, "more", question, single)

    async def _onward(self, conversation: Optional[str], says: str, after: str = "") -> str:
        """What was just done, and the next question."""
        state = await self._load()
        if after == "interests" and not state["more"] and self._may_ask_model(state):
            return await self._ask_more(conversation, f"{says} ")      # one follow-up: it was listening
        left = self._left(state)
        if left:
            return f"{says} {self._ask_next(conversation, left[0], BY_KEY[left[0]].ask)}".strip()
        self._pending.pop(conversation or "", None)
        return (f"{says} That's everything I wanted to ask. It's all on the You page, where you can change any of it. Try "
                "“start my day”, or “what's new for me?”.").strip()

    def might_be(self, message: str, conversation: Optional[str]) -> bool:
        """Whether `said` is worth asking: a question is waiting, or this starts it."""
        said = " ".join(tidy(message).split())
        return bool(self._pending.get(conversation or "") or _START.fullmatch(said) or _MORE.fullmatch(said))

    async def said(self, message: str, conversation: Optional[str], last_reply: Callable[[], Awaitable[str]]) -> Optional[str]:
        """JARVIS's reply when this message is part of getting to know them, else None."""
        said = " ".join(tidy(message).split())
        if not said:
            return None
        if _START.fullmatch(said):
            return await self.begin(conversation)
        if _MORE.fullmatch(said):
            return await self._ask_more(conversation, single=True)
        waiting = self.pending(conversation)
        if waiting is None:
            return None
        if waiting["ask"] not in (await last_reply()):
            self._pending.pop(conversation or "", None)         # the conversation moved on
            return None
        key = waiting["key"]
        if _STOP.fullmatch(said):
            self._pending.pop(conversation or "", None)
            left = len(self._left(await self._load()))
            return ("OK. Say “get to know me” to carry on where we stopped." if left and not waiting["single"]
                    else "OK. Say “ask me something” any time.")
        if _SKIP.fullmatch(said):
            if key == "more":
                await self.pass_more(waiting["ask"])
                if waiting["single"]:
                    self._pending.pop(conversation or "", None)
                    return "No problem."
            else:
                await self.skip(key)
            return await self._onward(conversation, "No problem.")
        if _BACK.fullmatch(said) and key != "more":
            order = [q.key for q in QUESTIONS]
            state = await self._load()
            earlier = [k for k in order[:order.index(key)] if k in state["answers"] or k in state["skipped"]]
            if not earlier:
                return f"That's the first one. {self._ask_next(conversation, key, waiting['ask'])}"
            had = state["answers"].get(earlier[-1], {}).get("text", "")
            return (f"You said “{had[:120]}”. " if had else "") + self._ask_next(conversation, earlier[-1], BY_KEY[earlier[-1]].ask)
        if _WHY.fullmatch(said):
            why = BY_KEY[key].used_for if key in BY_KEY else "So I can fit what I say and suggest to you."
            return f"{why} You can say “skip”. {self._ask_next(conversation, key, waiting['ask'], waiting['single'])}"
        if not is_answer(message, key):
            self._pending.pop(conversation or "", None)
            return None
        if key == "more":
            says = await self.answer_more(waiting["ask"], message, via="chat")
            if waiting["single"]:
                self._pending.pop(conversation or "", None)
                return f"{says} Say “ask me another” if you like."
            return await self._onward(conversation, says)
        try:
            done = await self.answer(key, message, via="chat")
        except AboutError as exc:
            return self._ask_next(conversation, key, str(exc))
        if done["again"]:
            return self._ask_next(conversation, key, done["says"])
        return await self._onward(conversation, done["says"], after=key)

    # -- putting it to use ---------------------------------------------------------------------------------------
    async def context_block(self) -> str:
        """For the model answering them. See `allowed_online` for who gets it."""
        facts, used = self._facts(await self._load()), 0
        lines = []
        for fact in facts:
            used += len(fact)
            if used > 2400:
                break
            lines.append(f"- {fact}")
        if not lines:
            return ""
        return ("What the owner told you about themselves. Let it shape your answers, examples and suggestions where it fits; "
                "don't recite it or bring it up for no reason, and never suggest food they can't eat:\n" + "\n".join(lines))

    async def told(self) -> List[str]:
        return self._facts(await self._load(), to_them=True)

    async def stop(self) -> None:
        if self._thinking is not None and not self._thinking.done():
            self._thinking.cancel()

    async def allowed_online(self) -> bool:
        return bool((await self._load())["share_online"])

    async def topics(self, brief: bool = False) -> List[str]:
        """What to look for news about. For the morning brief, only what they asked to have there."""
        answers = (await self._load())["answers"]
        news, interests = answers.get("news", {}).get("text", ""), things_in(answers.get("interests", {}).get("text", ""))
        if news == "my interests" or (not brief and news in ("", "none")):
            return interests
        return [] if news in ("", "none") else things_in(news)

    async def headlines(self, topics: List[str], each: int = 2) -> List[Dict[str, Any]]:
        """[{topic, items: [{title, url, source}]}]; a topic with nothing new is left out."""
        web = self.services.get("web")
        if web is None or not topics:
            return []

        async def look(topic: str) -> Dict[str, Any]:
            try:
                found = await asyncio.wait_for(web.news(topic, 8), timeout=20)
            except Exception:
                logger.info("no news for one of their topics", exc_info=True)
                return {"topic": topic, "items": [], "failed": True}
            words = {w for w in re.findall(r"\w+", topic.lower()) if len(w) > 2 or w.isdigit() or any(c.isdigit() for c in w)}
            about = [n for n in found if n.get("url", "").startswith("https://") and (not words or words & set(re.findall(
                r"\w+", f"{n.get('title', '')} {n.get('snippet', '')}".lower())))]
            return {"topic": topic, "items": about, "failed": False}

        seen, out = set(), []
        for found in await asyncio.gather(*(look(t) for t in topics)):
            items = []
            for item in found["items"]:
                key = re.sub(r"\W+", "", item.get("title", "").lower())[:50]
                if key and key not in seen and len(items) < each:
                    seen.add(key)
                    items.append({"title": " ".join(item["title"].split())[:160], "url": item["url"],
                                  "source": " ".join(str(item.get("source") or "").split())[:40]})
            if items or found["failed"]:
                out.append({"topic": found["topic"], "items": items, "failed": found["failed"]})
        return out

    async def person(self, who: str) -> Optional[Dict[str, Any]]:
        """Someone from "Your people": {"name", "relation", "pet", "month", "day"}, by name ("Sam") or by who they
        are ("my sister"); None if they weren't mentioned."""
        return person_in((await self._load())["answers"].get("people", {}).get("text", ""), who)

    async def birthday_of(self, who: str) -> Optional[Dict[str, Any]]:
        """When someone's birthday is, from "Your people": {"who", "month", "day"} for "Sam", "my sister", or "my"/"me"
        for the owner's own (if they said it there); None if it wasn't mentioned."""
        text = (await self._load())["answers"].get("people", {}).get("text", "")
        who = " ".join((who or "").split()).strip(" ,.?!")
        if re.fullmatch(r"my|me|mine|i|you|your|yours", who, re.I):
            own = next((b for b in birthdays_in(text) if b["who"] == "you"), None)
            return {"who": "you", "month": own["month"], "day": own["day"]} if own else None
        found = person_in(text, who)
        if not (found and found.get("month")) and not re.match(r"(?:my|our)\s", who, re.I):
            found = person_in(text, "my " + who)                       # "mum's birthday"
        if found and found.get("month"):
            return {"who": found["name"] or who, "month": found["month"], "day": found["day"]}
        return None

    async def birthday_list(self) -> List[Dict[str, Any]]:
        """Every birthday from "Your people": [{"who", "month", "day"}] ("you" for the owner's own). For the calendar."""
        return birthdays_in((await self._load())["answers"].get("people", {}).get("text", ""))

    async def birthdays(self) -> List[str]:
        """Birthdays today, tomorrow, in 3 days and in a week."""
        people = (await self._load())["answers"].get("people", {}).get("text", "")
        today, lines = self.today(), []
        for item in birthdays_in(people):
            for year in (today.year, today.year + 1):
                try:
                    day = date(year, item["month"], item["day"])
                except ValueError:
                    day = date(year, 2, 28)                       # 29 February, most years
                gap = (day - today).days
                if gap in (0, 1, 3, 7):
                    when = {0: "today", 1: "tomorrow", 3: "in 3 days", 7: "in a week"}[gap]
                    lines.append("Happy birthday!" if item["who"] == "you" and not gap else
                                 f"{_whose(item['who']).capitalize() if item['who'] == 'you' else _upper(_whose(item['who']))} birthday is {when}"
                                 + (f" ({day.strftime('%A')})." if gap > 1 else "."))
                    break
        return lines

    async def morning_lines(self) -> List[str]:
        """Their part of the morning brief: birthdays, teams, headlines."""
        lines = []
        birthdays = await self.birthdays()
        if birthdays:
            lines.append("🎂 " + " ".join(birthdays))
        sports = self.services.get("sports")
        if sports is not None:
            try:
                scores = await asyncio.wait_for(sports.morning_lines(), timeout=40)
                if scores:
                    lines.append("\n".join(scores))
            except Exception:
                logger.debug("scores unavailable for the morning", exc_info=True)
        topics = (await self.topics(brief=True))[:5]
        if topics:
            found = [(h["topic"], h["items"][0]) for h in await self.headlines(topics, each=1) if h["items"]]
            if found:
                lines.append("📰 For you:\n" + "\n".join(
                    f"- {topic[0].upper() + topic[1:]}: {item['title']}" + (f" ({item['source']})" if item["source"] else "")
                    for topic, item in found))
        return lines

    # -- the page and the card -----------------------------------------------------------------------------------------
    async def overview(self) -> Dict[str, Any]:
        state = await self._load()
        left = self._left(state)
        questions = []
        for question in QUESTIONS:
            found = state["answers"].get(question.key)
            if question.key == "opens_when" and not state["opens"].get("items"):
                continue
            shown = dict(question.choices).get(found["text"], found["text"]) if found else ""
            questions.append({"key": question.key, "label": question.label, "ask": question.ask, "used_for": question.used_for,
                              "example": question.example, "choices": [{"value": v, "label": l} for v, l in question.choices],
                              "answer": found["text"] if found else "", "shown": shown,
                              "skipped": question.key in state["skipped"]})
        return {"questions": questions, "left": left, "next": left[0] if left else "", "answered": len(state["answers"]),
                "started": bool(state["answers"] or state["skipped"]), "more": state["more"], "next_more": state["next_more"],
                "opens": {"items": state["opens"].get("items") or [], "missing": state["opens"].get("missing") or [],
                          "when": state["opens"].get("when", ""), "automation": bool(state["opens"].get("automation_id"))},
                "online": bool(self.online()), "share_online": state["share_online"], "now_and_then": state["now_and_then"]}

    async def configure(self, share_online: Optional[bool] = None, now_and_then: Optional[bool] = None) -> None:
        async with self._lock:
            state = await self._load()
            if share_online is not None:
                state["share_online"] = bool(share_online)
            if now_and_then is not None:
                state["now_and_then"] = bool(now_and_then)
            await self._save(state)
        if share_online is not None and self.audit is not None:
            await self.audit.record("about_you.share_online", subject="you page", detail={"on": bool(share_online)})

    async def card(self) -> Dict[str, Any]:
        """The quiet card on the JARVIS screen: an offer to start or carry on, or one small question a day."""
        state = await self._load()
        today = self.today().isoformat()
        left, started = self._left(state), bool(state["answers"] or state["skipped"])
        if state["card"] != "no" and not (state["card"].startswith("later:") and state["card"][6:] > today):
            if not started:
                return {"kind": "start", "title": "Let me get to know you", "left": len(left),
                        "body": "A few quick questions, so I can fit your day: what to open first, your news, your people."}
            if left and state["touched"] < today:
                return {"kind": "continue", "title": "Carry on getting to know you?", "left": len(left),
                        "body": f"{len(left)} question{'s' if len(left) != 1 else ''} left."}
        if started and not left and state["now_and_then"] and state["asked_on"] < today and state["touched"] < today:
            if state["next_more"]:
                return {"kind": "question", "title": state["next_more"], "body": "", "left": 0}
            if self._thinking is None or self._thinking.done():
                self._thinking = asyncio.create_task(self._think(), name="about-you-question")
        return {"kind": "", "title": "", "body": "", "left": 0}

    async def _think(self) -> None:
        try:
            await self.more()                        # it'll be there the next time the screen looks
        except Exception:
            logger.debug("couldn't think of a question", exc_info=True)

    async def answer_card(self, answer: str) -> None:
        """later: not for a few days. no: never offer it again (the You page still has it)."""
        if answer not in ("later", "no"):
            raise AboutError("Later or no.")
        async with self._lock:
            state = await self._load()
            state["card"] = "no" if answer == "no" else f"later:{(self.today() + timedelta(days=3)).isoformat()}"
            await self._save(state)


def _and(words: List[str], joiner: str = "and") -> str:
    words = [w for w in words if w]
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} {joiner} {words[-1]}" if words else ""


def _upper(text: str) -> str:
    return text[:1].upper() + text[1:]


def _whose(who: str) -> str:
    return "your" if who == "you" else f"{who}'s"


__all__ = ["AboutYou", "AboutError", "QUESTIONS", "name_in", "things_in", "clock_in", "style_in", "when_in", "birthdays_in",
           "site_in", "is_answer"]
