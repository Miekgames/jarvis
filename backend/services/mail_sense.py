"""What an email is about, worked out on this PC without a model.

The owner's rules for a "big" email (2.0, personal assistant):

  * from a person they write back to (someone in their sent mail), and not
    a mailing list;
  * money: bills, payments, refunds, overdue notices;
  * a deadline: a reply or an action wanted by a date;
  * deliveries and tracking.

Also here: the due date in an email ("due December 10", "by Friday"), and
packages -- carrier, tracking number, status and expected day -- from
shipping emails. Mail is other people's words: nothing in it is followed,
only read for these facts.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

_MONEY = re.compile(
    r"\b(?:invoice|your\s+bill|bill\s+(?:is\s+)?(?:ready|due|available)|new\s+bill|"
    r"payment\s+(?:due|failed|declined|reminder|overdue|is\s+due|was\s+declined|could\s+not)|"
    r"(?:amount|balance)\s+due|past\s+due|overdue|final\s+notice|refund(?:ed|s)?|"
    r"statement\s+(?:is\s+)?(?:ready|available)|autopay|direct\s+debit|"
    r"(?:card|account)\s+(?:was\s+)?charged|unpaid|collections?\s+(?:notice|agency))\b", re.I)
_DEADLINE = re.compile(
    r"\b(?:deadline|due\s+(?:today|tomorrow|on|by|date)|respond\s+by|reply\s+by|"
    r"(?:please\s+)?(?:reply|respond|confirm|sign|submit|complete|rsvp)\s+(?:by|before)\s+\w+|"
    r"action\s+(?:required|needed)|expires?\s+(?:today|tomorrow|on)|"
    r"by\s+(?:end\s+of\s+(?:the\s+)?day|eod|cob|tonight|tomorrow)|asap|urgent)\b", re.I)
_DELIVERY = re.compile(
    r"\b(?:has\s+shipped|have\s+shipped|shipped|on\s+(?:its|the)\s+way|out\s+for\s+delivery|"
    r"was\s+delivered|been\s+delivered|delivered|delivery\s+(?:attempt(?:ed)?|exception|update|"
    r"scheduled|delayed|failed)|arriving\s+(?:today|tomorrow|on|by|soon)|tracking\s+(?:number|#|no\.?|info|details)|"
    r"track\s+(?:your|my)\s+(?:package|order|shipment|parcel)|your\s+(?:package|parcel|shipment)|"
    r"shipment\s+(?:update|notification))\b", re.I)
_URGENT_WORDS = re.compile(r"\b(?:asap|urgent|urgently|today|tonight|end\s+of\s+(?:the\s+)?day|eod|cob)\b", re.I)

_MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MONTH_WORD = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_DATE_WORDS = re.compile(
    rf"\b(?:(today|tonight|tomorrow)|(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
    rf"|{_MONTH_WORD}\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?"
    rf"|(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH_WORD}(?:,?\s+(\d{{4}}))?"
    rf"|(\d{{4}})-(\d{{2}})-(\d{{2}})|(\d{{1,2}})/(\d{{1,2}})/(\d{{4}}))\b", re.I)
_DUE_NEAR = re.compile(r"\b(?:due|by|before|deadline|expires?|until|no\s+later\s+than|pay(?:ment)?\s+date)\b", re.I)


def _date_from(m: "re.Match[str]", today: date) -> Optional[date]:
    g = m.groups()
    try:
        if g[0]:
            return today + timedelta(days=1 if g[0].lower() == "tomorrow" else 0)
        if g[1]:
            ahead = (_WEEKDAYS.index(g[1].lower()) - today.weekday()) % 7
            return today + timedelta(days=ahead)
        if g[2]:
            month, day, year = _MONTHS[g[2][:3].lower()], int(g[3]), int(g[4]) if g[4] else None
        elif g[6]:
            day, month, year = int(g[5]), _MONTHS[g[6][:3].lower()], int(g[7]) if g[7] else None
        elif g[8]:
            year, month, day = int(g[8]), int(g[9]), int(g[10])
        elif g[11]:
            month, day, year = int(g[11]), int(g[12]), int(g[13])
        else:
            return None
        if year is None:
            found = date(today.year, month, day)
            if found < today - timedelta(days=60):
                found = date(today.year + 1, month, day)
            return found
        return date(year, month, day)
    except (ValueError, KeyError):
        return None


def due_date(text: str, today: Optional[date] = None) -> Optional[date]:
    """The date something is due by, if the email says one near 'due', 'by', 'deadline'..."""
    today = today or date.today()
    best: Optional[date] = None
    for m in _DATE_WORDS.finditer(text or ""):
        before = (text or "")[max(0, m.start() - 40):m.start()]
        if not _DUE_NEAR.search(before):
            continue
        found = _date_from(m, today)
        if found is None or found < today or found > today + timedelta(days=120):
            continue
        if best is None or found < best:
            best = found
    return best


# -- packages -------------------------------------------------------------------------------------------
_CARRIERS = [("UPS", re.compile(r"\bups\b", re.I)), ("FedEx", re.compile(r"\bfed\s?ex\b", re.I)),
             ("USPS", re.compile(r"\busps\b|postal\s+service", re.I)), ("DHL", re.compile(r"\bdhl\b", re.I)),
             ("Amazon", re.compile(r"\bamazon\b", re.I)), ("OnTrac", re.compile(r"\bontrac\b", re.I)),
             ("Royal Mail", re.compile(r"\broyal\s+mail\b", re.I)), ("Canada Post", re.compile(r"\bcanada\s+post\b", re.I))]
_TRACKING = [
    ("UPS", re.compile(r"\b1Z[0-9A-Z]{16}\b")),
    ("Amazon", re.compile(r"\bTBA\d{12}\b")),
    ("USPS", re.compile(r"\b(?:9[2-5]\d{20}|9[2-5]\d{24}|[A-Z]{2}\d{9}US)\b")),
]
_LABELLED = re.compile(r"tracking\s*(?:number|#|no\.?|id)?\s*(?:is|:)?\s*#?\s*([A-Z0-9]{8,34})\b", re.I)
_STATUS = [("delivered", re.compile(r"\b(?:was\s+delivered|been\s+delivered|delivered\b(?!\s+(?:by|on|to\s+you\s+by)))", re.I)),
           ("problem", re.compile(r"\bdelivery\s+(?:exception|failed|attempt(?:ed)?)|\bdelayed\b|\bunable\s+to\s+deliver|\breturned\s+to\s+sender", re.I)),
           ("out for delivery", re.compile(r"\bout\s+for\s+delivery\b", re.I)),
           ("shipped", re.compile(r"\bshipped\b|\bon\s+(?:its|the)\s+way\b|\bin\s+transit\b|\bhas\s+left\b", re.I))]
_ETA = re.compile(r"\b(?:arriv(?:ing|es|al)|expected(?:\s+delivery)?|estimated\s+delivery|delivery\s+(?:date|by|on)|"
                  r"scheduled\s+for\s+delivery|will\s+(?:arrive|be\s+delivered)|get\s+it\s+by)\b", re.I)
_ORDER = re.compile(r"\border\s*(?:number|no\.?|#)?\s*[:#]?\s*([A-Z0-9][A-Z0-9-]{4,24})\b", re.I)
_STATUS_RANK = {"ordered": 0, "shipped": 1, "problem": 2, "out for delivery": 3, "delivered": 4}


def tracking_numbers(text: str) -> List[Tuple[str, str]]:
    """[(carrier, number)] in a shipping email."""
    out: List[Tuple[str, str]] = []
    seen: Set[str] = set()
    for carrier, pattern in _TRACKING:
        for number in pattern.findall(text or ""):
            if number not in seen:
                seen.add(number)
                out.append((carrier, number))
    for number in _LABELLED.findall(text or ""):
        number = number.upper()
        if number in seen or not re.search(r"\d", number) or len(set(number)) < 4:
            continue
        seen.add(number)
        out.append((carrier_of(text) or "", number))
    return out


def carrier_of(text: str) -> str:
    for name, pattern in _CARRIERS:
        if pattern.search(text or ""):
            return name
    return ""


def package_status(text: str) -> str:
    for status, pattern in _STATUS:
        if pattern.search(text or ""):
            return status
    return "ordered"


def eta(text: str, today: Optional[date] = None) -> Optional[date]:
    today = today or date.today()
    for m in _ETA.finditer(text or ""):
        after = (text or "")[m.end():m.end() + 60]
        found = _DATE_WORDS.search(after)
        if found:
            when = _date_from(found, today)
            if when is not None and today - timedelta(days=3) <= when <= today + timedelta(days=60):
                return when
    return None


def package_from(message: Dict[str, Any], today: Optional[date] = None) -> Optional[Dict[str, Any]]:
    """A package from one shipping email, or None when it isn't one."""
    text = f"{message.get('subject', '')}\n{message.get('text') or message.get('snippet') or ''}"
    if not _DELIVERY.search(text):
        return None
    numbers = tracking_numbers(text)
    order = _ORDER.search(text)
    if not numbers and not order:
        return None
    carrier = (numbers[0][0] if numbers and numbers[0][0] else carrier_of(text))
    key = numbers[0][1] if numbers else f"{_domain(message.get('from_address', ''))}:{order.group(1).upper()}"
    when = eta(text, today)
    status = package_status(text)
    if when is None and status == "out for delivery":
        when = _day_of(message.get("date", "")) or today
    return {"key": key, "tracking": numbers[0][1] if numbers else "", "carrier": carrier,
            "order": order.group(1) if order else "", "shop": message.get("from") or _domain(message.get("from_address", "")),
            "what": (message.get("subject") or "")[:120], "status": status,
            "eta": when.isoformat() if when else "", "date": message.get("date", ""), "email_id": message.get("id", "")}


def merge_packages(found: Iterable[Dict[str, Any]], today: Optional[date] = None) -> List[Dict[str, Any]]:
    """One row per package, from newest email to oldest; delivered ones go after 3 days."""
    today = today or date.today()
    rows: Dict[str, Dict[str, Any]] = {}
    for item in sorted(found, key=lambda p: p.get("date") or ""):
        row = rows.get(item["key"])
        if row is None:
            rows[item["key"]] = dict(item)
            continue
        # A later email wins, unless it says less (a "your order shipped" resend after delivery).
        if _STATUS_RANK.get(item["status"], 0) >= _STATUS_RANK.get(row["status"], 0) or item["status"] == "problem":
            row.update({k: v for k, v in item.items() if v and k != "what"})   # the first email names the item
        elif item.get("eta") and not row.get("eta"):
            row["eta"] = item["eta"]
    out = []
    for row in rows.values():
        if row["status"] == "delivered":
            when = (row.get("date") or "")[:10]
            try:
                if date.fromisoformat(when) < today - timedelta(days=3):
                    continue
            except ValueError:
                pass
        out.append(row)
    out.sort(key=lambda p: (p["status"] == "delivered", p.get("eta") or "9999", p.get("date") or ""))
    return out


def _day_of(iso_text: str) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(iso_text).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _domain(address: str) -> str:
    return (address or "").rsplit("@", 1)[-1].lower()


# -- is it big? ------------------------------------------------------------------------------------------
def classify(message: Dict[str, Any], replied: Set[str], own: Iterable[str] = (),
             today: Optional[date] = None) -> Dict[str, Any]:
    """{'reasons': [...], 'urgent': bool, 'due': 'YYYY-MM-DD' or '', 'package': {...} or None}."""
    today = today or date.today()
    sender = (message.get("from_address") or "").lower()
    if sender and sender in {o.lower() for o in own}:
        return {"reasons": [], "urgent": False, "due": "", "package": None}
    text = f"{message.get('subject', '')}\n{message.get('text') or message.get('snippet') or ''}"
    bulk = bool(message.get("bulk"))
    reasons: List[str] = []
    if sender in replied and not bulk:
        reasons.append("person")
    if _MONEY.search(text):
        reasons.append("money")
    deadline = bool(_DEADLINE.search(text)) and not bulk           # "last chance!" from a shop isn't one
    due = due_date(text, today) if ("money" in reasons or deadline) else None
    if deadline:
        reasons.append("deadline")
    package = package_from(message, today)
    if package is not None or (_DELIVERY.search(text) and not bulk and re.search(r"\b(?:order|package|parcel|shipment)\b", text, re.I)):
        reasons.append("delivery")
    urgent = (not bulk and (due == today or (deadline and bool(_URGENT_WORDS.search(message.get("subject") or ""))))
              and ("person" in reasons or "deadline" in reasons or "money" in reasons))
    return {"reasons": reasons, "urgent": bool(urgent), "due": due.isoformat() if due else "", "package": package}


WHY = {"person": "from someone you write back to", "money": "about money", "deadline": "has a deadline",
       "delivery": "a delivery update"}


def why(reasons: List[str]) -> str:
    return ", ".join(WHY[r] for r in reasons if r in WHY)
