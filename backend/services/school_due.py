"""School work that's due soon, from the mail account JARVIS reads (2.5).

Google Classroom, Canvas and the like write an email for new work, and teachers write their own. Out of those: what
it is, the class, and the day it's due. Read-only, worked out on this PC without a model, and nothing is stored: the
list is made from the mail each time (services/mail_watch.py keeps it for half an hour).

It knows only what an email says. Work that's only on the school's site isn't here, so it never says "nothing is due",
only that nothing was found.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .mail_sense import _MONTH_WORD, _WEEKDAYS, _MONTHS

DAYS = 7                       # "the next few days"
LOOK_BACK_DAYS = 45            # work is often set weeks before it's due
SITES = ("classroom.google.com", "instructure.com", "schoology.com", "blackboard.com", "bblearn.com", "brightspace.com", "d2l.com",
         "moodle", "managebac.com", "edmodo.com", "powerschool.com", "seesaw.me", "toddleapp.com", "teams.microsoft.com", "parentsquare.com",
         "turnitin.com", "gradescope.com", "mheducation.com", "ixl.com", "khanacademy.org", "edpuzzle.com")
# For Gmail, which can search: the rest is read from the newest mail in the inbox.
QUERY = ("newer_than:%dd -from:me -category:promotions (from:(%s) OR ((assignment OR homework OR quiz OR essay OR worksheet OR \"lab report\" OR "
         "project OR exam OR test) (due OR deadline)))" % (LOOK_BACK_DAYS, " OR ".join(SITES)))

_WORK = re.compile(r"\b(?:assignments?|home\s?work|quiz(?:zes)?|tests?|exams?|mid-?terms?|essays?|papers?|worksheets?|lab(?:\s+reports?)?|"
                   r"projects?|presentations?|problem\s+sets?|readings?|book\s+reports?|study\s+guides?|discussion\s+posts?|class\s?work|course\s?work)\b", re.I)
_CLASSY = re.compile(r"\b(?:class(?:room|es)?|course|students?|teacher|professor|semester|period\s+\d|syllabus|turn\s+(?:it|them|this)?\s*in|hand\s+in|"
                     r"submit|canvas|schoology|blackboard|grade[sd]?|lecture|textbook|chapter)\b", re.I)
_SCHOOL_ADDRESS = re.compile(r"(?:\.edu|\.edu\.[a-z]{2}|\.ac\.[a-z]{2}|\.sch\.[a-z]{2}|\bk12\.[a-z.]+|schools?\.[a-z.]+|[\w-]*(?:isd|usd|school|schools|academy|college|university)\.[a-z.]+)$", re.I)
# It's been handed in, marked or taken away: nothing left to do.
_DONE = re.compile(r"\b(?:graded|returned|submitted|submission\s+(?:received|posted|confirmation|receipt)|turned\s+in|handed\s+in|marked\s+(?:as\s+)?done|"
                   r"your\s+(?:grade|mark)|score\s+posted|(?:has\s+been|was)\s+(?:deleted|removed|cancell?ed))\b", re.I)
_DUE = re.compile(r"\b(?:due(?:\s+date)?|deadline|turn(?:ed)?\s+(?:it\s+|this\s+|them\s+)?in|hand(?:ed)?\s+(?:it\s+|this\s+|them\s+)?in|submit(?:ted)?|closes?)\b", re.I)
_DAY = re.compile(
    rf"\b(?:(?P<near>today|tonight|tomorrow)|(?P<next>next\s+)?(?P<week>mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b"
    rf"|{_MONTH_WORD.replace('(jan', '(?P<m1>jan', 1)}\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(?P<y1>\d{{4}}))?"
    rf"|(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_WORD.replace('(jan', '(?P<m2>jan', 1)}(?:,?\s+(?P<y2>\d{{4}}))?"
    rf"|(?P<y3>\d{{4}})-(?P<m3>\d{{2}})-(?P<d3>\d{{2}})|(?P<m4>\d{{1,2}})/(?P<d4>\d{{1,2}})(?:/(?P<y4>\d{{2,4}}))?)", re.I)
_TIME = re.compile(r"^[\s,]*(?:(?:at|by|@|before)\s+)?(?:(?P<h>\d{1,2})(?::(?P<min>\d{2}))?\s*(?P<ap>[ap]\.?m\b\.?)|(?P<h24>[01]?\d|2[0-3]):(?P<m24>[0-5]\d)|(?P<word>noon|midnight))", re.I)
_SHORT_DAYS = [d[:3] for d in _WEEKDAYS]
_QUOTED = re.compile(r"[\"“”‘']([^\"“”]{2,120}?)[\"“”’']")


def _the_day(m: "re.Match[str]", sent: date) -> Optional[date]:
    """A day said in an email that was sent on `sent`: "tomorrow" is the day after that, not after today."""
    g = m.groupdict()
    try:
        if g["near"]:
            return sent + timedelta(days=1 if g["near"].lower() == "tomorrow" else 0)
        if g["week"]:
            ahead = (_SHORT_DAYS.index(g["week"][:3].lower()) - sent.weekday()) % 7
            if g["next"]:                       # "next Friday", said on a Monday, is the one of next week
                ahead += 7 if ahead + sent.weekday() < 7 else 0
            return sent + timedelta(days=ahead)
        for n in "1234":
            if g[f"d{n}"]:
                month = _MONTHS[g[f"m{n}"][:3].lower()] if n in "12" else int(g[f"m{n}"])
                day, year = int(g[f"d{n}"]), g[f"y{n}"]
                if year:
                    return date(int(year) + (2000 if len(year) == 2 else 0), month, day)
                found = date(sent.year, month, day)
                return date(sent.year + 1, month, day) if found < sent - timedelta(days=60) else found
    except (ValueError, KeyError):
        pass
    return None


def _time_after(text: str) -> str:
    m = _TIME.match(text)
    if m is None:
        return ""
    if m.group("word"):
        return "12:00" if m.group("word").lower() == "noon" else "23:59"
    if m.group("h24"):
        return f"{int(m.group('h24')):02d}:{m.group('m24')}"
    hour = int(m.group("h"))
    if not 1 <= hour <= 12:
        return ""
    return f"{hour % 12 + (12 if m.group('ap')[0].lower() == 'p' else 0):02d}:{m.group('min') or '00'}"


def due_in(text: str, sent: date) -> Optional[Tuple[date, str]]:
    """The day (and the time, "23:59", if one is said) that something is due, from the words just after "due"."""
    for due in _DUE.finditer(text or ""):
        rest = text[due.end():due.end() + 70]
        day = _DAY.search(rest)
        if day is None or re.search(r"[.!?]\s+[A-Z]", rest[:day.start()]):        # a day in the next sentence isn't its day
            continue
        when, end = _the_day(day, sent), day.end()
        if day.group("week"):                                                    # "Friday, Dec 19": the date decides
            dated = _DAY.match(rest, end + len(re.match(r"[\s,(]*", rest[end:]).group(0)))
            if dated is not None and not dated.group("week"):
                when, end = _the_day(dated, sent), dated.end()
        if when is None or not sent - timedelta(days=1) <= when <= sent + timedelta(days=200):
            continue
        before = re.search(r"(?:at|by)\s+([\d:]+\s*[ap]\.?m\.?)\s+(?:on\s+)?$", rest[:day.start()], re.I)      # "due by 5 pm on Friday"
        return when, _time_after(rest[end:]) or (_time_after(before.group(1)) if before else "")
    return None


# ------------------------------------------------------------------
def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "").strip(" \t-–—:,.\"“”'‘’*_#•·|")
    return text[:90].rstrip()


def title_and_class(subject: str, text: str) -> Tuple[str, str]:
    """"New assignment: “Essay 2”" -> ("Essay 2", its class when the email says it)."""
    subject = re.sub(r"^(?:\s*(?:re|fwd?|fw)\s*:)+\s*", "", subject or "", flags=re.I).strip()
    room = ""
    canvas = re.match(r"(?:assignment\s+(?:created|due\s+date\s+changed)|new\s+assignment|upcoming|reminder)\s*[-:–]\s*(.+),\s*([^,]{3,60})$", subject, re.I)
    quoted = _QUOTED.search(subject)
    if quoted:
        title = quoted.group(1)
    elif canvas:
        title, room = canvas.group(1), canvas.group(2)
    else:
        title = re.sub(r"^(?:\[[^\]]{1,40}\]\s*)?(?:(?:new|upcoming)\s+(?:assignment|material|quiz|work)|assignment(?:\s+(?:created|posted|reminder|due\s+date\s+changed))?|"
                       r"reminder|don'?t\s+forget|due\s+(?:soon|today|tomorrow|\w+day))\s*[-:–!]+\s*", "", subject, flags=re.I)
        title = re.sub(r"[\s,(–-]+(?:is\s+|are\s+)?(?:due|deadline)\b.*$", "", title, flags=re.I) or title
    if not room:
        said = re.search(r"\b(?:posted|added|assigned|created)\b[^.\n]{0,60}?\b(?:in|to|for)\s+([^.\n]{3,60})", text or "", re.I) \
            or re.search(r"^\s*(?:class|course)\s*:\s*([^\n]{3,60})$", text or "", re.I | re.M) \
            or re.search(r"\bfor\s+the\s+course,\s*([^,\n]{3,60}),", text or "", re.I)
        room = said.group(1) if said else ""
    return _clean(title), _clean(re.sub(r"\s+(?:due|on|at)\b.*$", "", room))


def _listed(text: str, sent: date) -> List[Tuple[str, date, str]]:
    """A round-up ("Essay 2 - due Friday" on a line each): what each line names."""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^\W*(?P<title>\w.{2,88}?)[\s,:(|–-]+(?:is\s+)?due\b", line.strip(), re.I)
        when = due_in(line, sent) if m else None
        if m and when and len(line) < 200:
            out.append((_clean(m.group("title")), when[0], when[1]))
    return out if len(out) > 1 else []


def _sent_on(message: Dict[str, Any]) -> Optional[date]:
    try:
        at = datetime.fromisoformat(str(message.get("date") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return (at.astimezone() if at.tzinfo else at).date()


def from_school(message: Dict[str, Any]) -> bool:
    address = (message.get("from_address") or "").lower()
    return any(site in address.rsplit("@", 1)[-1] for site in SITES) or bool(_SCHOOL_ADDRESS.search(address.rsplit("@", 1)[-1]))


def read(message: Dict[str, Any], own: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """What one email says is due: usually nothing, or one thing. {"title", "course", "due", "time", "from", "done"}."""
    sender = (message.get("from_address") or "").lower()
    if sender and sender in {o.lower() for o in own}:
        return []
    sent = _sent_on(message)
    subject, text = message.get("subject") or "", message.get("text") or message.get("snippet") or ""
    if sent is None:
        return []
    school = from_school(message)
    if not school and (message.get("bulk") or not _WORK.search(f"{subject}\n{text}") or not _CLASSY.search(f"{subject}\n{text}")):
        return []                                                     # a shop's "project sale, due Friday" isn't homework
    base = {"from": message.get("from") or "", "email_id": message.get("id", ""), "said_at": message.get("date", "")}
    if _DONE.search(subject):
        about = re.sub(r"^.*?\b(?:graded|returned|submitted|posted|received|removed|deleted)\b\s*[-:–]\s*", "", subject, flags=re.I)
        title, room = title_and_class(f"New assignment: {about}", text)          # worded like the one that set it
        return [{**base, "title": title, "course": room, "due": "", "time": "", "done": True}] if title else []
    if school and not re.search(r"\bdue\b|\bdeadline\b", f"{subject}\n{text}", re.I):
        return []
    listed = _listed(text, sent) if school else []
    if listed:
        return [{**base, "title": title, "course": "", "due": day.isoformat(), "time": at, "done": False} for title, day, at in listed]
    when = due_in(text, sent) or due_in(subject, sent)
    title, room = title_and_class(subject, text)
    if when is None or not title:
        return []
    return [{**base, "title": title, "course": room, "due": when[0].isoformat(), "time": when[1], "done": False}]


def _same(item: Dict[str, Any]) -> str:
    return re.sub(r"\W+", " ", item["title"].lower()).strip()


def soon(messages: Iterable[Dict[str, Any]], today: Optional[date] = None, days: int = DAYS, own: Iterable[str] = ()) -> List[Dict[str, Any]]:
    """What's due from today to `days` from now, the soonest first. The newest email about something counts: a due date
    that moved, or work that has been handed in since."""
    today, own = today or date.today(), list(own)
    newest: Dict[str, Dict[str, Any]] = {}
    for message in sorted(messages, key=lambda m: str(m.get("date") or "")):
        for item in read(message, own):
            before = newest.get(_same(item))
            if before is not None:
                item = {**item, "course": item["course"] or before["course"], "time": item["time"] or (before["time"] if item["due"] == before["due"] else "")}
            newest[_same(item)] = item
    last = (today + timedelta(days=days)).isoformat()
    found = [i for i in newest.values() if not i["done"] and today.isoformat() <= i["due"] <= last]
    return sorted(({k: v for k, v in i.items() if k != "done"} for i in found), key=lambda i: (i["due"], i["time"] or "99", i["title"].lower()))


def day_word(due: str, today: Optional[date] = None) -> str:
    day, today = date.fromisoformat(due), today or date.today()
    ahead = (day - today).days
    return "today" if ahead <= 0 else "tomorrow" if ahead == 1 else day.strftime("%A") if ahead < 7 else day.strftime("%A, %B ") + str(day.day)
