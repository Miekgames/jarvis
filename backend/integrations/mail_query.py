"""A request in words -> mail search terms.

"Check for any purchase failures from apple or icloud" was sent to the mail server
as it was said, and found nothing: on Gmail every word, "from" and "any" included,
had to be in the mail, and on other providers the whole phrase was looked for as one
piece of text. Here the request becomes keywords first: filler words go, "from
apple or icloud" becomes a sender search, and close words are searched together
(failed OR failure OR declined OR unsuccessful).

Something already written as a search -- Gmail operators ("from:amazon
newer_than:7d"), quotes, or a word or two -- is left exactly as it is.
"""
from __future__ import annotations

import re
from typing import Dict, List, Optional

_OPERATORS = re.compile(r"\b(?:from|to|cc|bcc|subject|has|is|in|label|newer_than|older_than|after|before|"
                        r"filename|category|larger|smaller):\S", re.I)
_SENDERS = re.compile(r"\bfrom\s+(?P<who>[\w.@&'-]+(?:\s*,\s*[\w.@&'-]+)*(?:\s*,?\s+(?:or|and)\s+[\w.@&'-]+)*)", re.I)
_FILLER = set("""
a an the any anything something some all every my me i i'm im you your our for from about of to in on at with by as
that which who whom what whats what's when where whether if or and is are was were be been being there theres
there's it its it's this these those them they please can could would will check find look looking search see show
tell let know go through emails email mail mails message messages inbox mailbox gmail outlook got get have has had
do does did any recent recently lately new old just still also really kind sort type stuff things thing
""".split())
# Searched together: any one of them is a match.
_CLOSE: List[List[str]] = [
    ["failed", "failure", "declined", "unsuccessful"],
    ["payment", "purchase", "billing", "charge", "order", "receipt", "subscription"],
    ["invoice", "bill"],
    ["urgent", "important", "asap"],
    ["refund", "refunded"],
    ["shipped", "shipping", "delivery", "tracking"],
    ["password", "sign-in", "login", "security"],
]
_FORMS = {
    "fail": 0, "fails": 0, "failing": 0, "failed": 0, "failure": 0, "failures": 0, "declined": 0, "decline": 0,
    "unsuccessful": 0, "couldn't": 0, "rejected": 0,
    "payment": 1, "payments": 1, "purchase": 1, "purchases": 1, "billing": 1, "charge": 1, "charges": 1,
    "charged": 1, "order": 1, "orders": 1, "receipt": 1, "receipts": 1, "subscription": 1, "subscriptions": 1,
    "invoice": 2, "invoices": 2, "bill": 2, "bills": 2,
    "urgent": 3, "important": 3, "asap": 3,
    "refund": 4, "refunds": 4, "refunded": 4,
    "shipped": 5, "shipping": 5, "delivery": 5, "delivered": 5, "tracking": 5, "shipment": 5,
    "password": 6, "sign-in": 6, "login": 6, "security": 6,
}


def _sentence(text: str) -> bool:
    """Said as a request rather than written as a search."""
    words = re.findall(r"[\w'@.-]+", text.lower())
    return len(words) >= 4 or bool(_SENDERS.search(text)) or any(w in _FILLER for w in words)


def mail_query(text: str) -> Dict[str, object]:
    """{"senders": [...], "groups": [[word, ...], ...], "gmail": the Gmail search, "shown": what was searched,
    "raw": True when it was already a search and is used as it is}."""
    said = " ".join((text or "").split()).strip(" ?!.")
    if not said or _OPERATORS.search(said) or '"' in said or not _sentence(said):
        return {"senders": [], "groups": [], "gmail": said, "shown": said, "raw": True}
    senders: List[str] = []
    rest = said
    found = _SENDERS.search(said)
    if found:
        senders = [s.strip(" ,'").lower() for s in re.split(r"\s*,\s*|\s+(?:or|and)\s+", found.group("who"))
                   if s.strip(" ,'") and s.strip(" ,'").lower() not in _FILLER]
        rest = (said[:found.start()] + " " + said[found.end():]).strip()
    groups: List[List[str]] = []
    seen_groups = set()
    for word in re.findall(r"[\w'@.-]+", rest.lower()):
        word = word.strip(".'-")
        if not word or word in _FILLER or len(word) < 2:
            continue
        group = _FORMS.get(word)
        if group is not None:
            if group not in seen_groups:
                seen_groups.add(group)
                groups.append(list(_CLOSE[group]))
        elif [word] not in groups:
            groups.append([word])
    if not senders and not groups:
        return {"senders": [], "groups": [], "gmail": said, "shown": said, "raw": True}
    parts = []
    if senders:
        parts.append(f"from:{senders[0]}" if len(senders) == 1
                     else "(" + " OR ".join(f"from:{s}" for s in senders) + ")")
    for group in groups:
        parts.append(group[0] if len(group) == 1 else "(" + " OR ".join(group) + ")")
    gmail = " ".join(parts)
    return {"senders": senders, "groups": groups, "gmail": gmail, "shown": gmail, "raw": False}


def imap_criteria(query: Dict[str, object], quote) -> Optional[List[str]]:
    """IMAP SEARCH criteria for a keyword query: every group must match (any word in it, anywhere in
    the mail), and the sender must be one of those named. None for a raw query."""
    if query.get("raw"):
        return None

    def any_of(pairs: List[List[str]]) -> List[str]:
        tokens = ["OR"] * (len(pairs) - 1)
        for key, value in pairs:
            tokens += [key, quote(value)]
        return tokens

    criteria: List[str] = []
    senders = list(query.get("senders") or [])
    if senders:
        criteria += any_of([["FROM", s] for s in senders])
    for group in query.get("groups") or []:
        criteria += any_of([["TEXT", w] for w in group])
    return criteria
