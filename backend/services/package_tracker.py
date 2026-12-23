"""Package tracker (3.0, the owner's list 41). Packages already came from shipping emails (services/mail_watch.py,
mail_sense.package_from); this adds the rest:

* tracking numbers the owner gives JARVIS ("track 1Z999AA10123456784 as the new keyboard"), kept for 30 days, so a
  package shows up even without email (or before its email comes);
* the carrier's own tracking page for each one with a number ("Track on UPS") -- JARVIS doesn't read those pages,
  the link just opens them;
* one list: the emails' packages and the owner's own, the same number shown once (the email's status, the owner's
  name for it).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

SETTING = "packages_tracked"
KEEP_DAYS = 30
MOST = 40

# (carrier, whole-number pattern), most particular first.
_NUMBERS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("UPS", re.compile(r"1Z[0-9A-Z]{16}")),
    ("Amazon", re.compile(r"TBA\d{12}")),
    ("USPS", re.compile(r"9[2-5]\d{20}|9[2-5]\d{24}|[A-Z]{2}\d{9}US")),
    ("FedEx", re.compile(r"96\d{20}|\d{12}|\d{15}|\d{20}")),
    ("DHL", re.compile(r"\d{10}|JD\d{18}")),
]
CARRIERS = ("UPS", "USPS", "FedEx", "DHL", "Amazon")
_PAGES = {
    "UPS": "https://www.ups.com/track?tracknum={n}",
    "USPS": "https://tools.usps.com/go/TrackConfirmAction?tLabels={n}",
    "FedEx": "https://www.fedex.com/fedextrack/?trknbr={n}",
    "DHL": "https://www.dhl.com/global-en/home/tracking.html?tracking-id={n}&submit=1",
    "Amazon": "https://track.amazon.com/tracking/{n}",
}


def clean_number(text: str) -> str:
    return re.sub(r"[\s-]", "", text or "").upper()


def carrier_for(number: str) -> str:
    number = clean_number(number)
    for carrier, pattern in _NUMBERS:
        if pattern.fullmatch(number):
            return carrier
    return ""


def carrier_named(text: str) -> str:
    said = (text or "").strip().lower()
    for carrier in CARRIERS:
        if said in (carrier.lower(), carrier.lower() + "s") or carrier.lower() in said.split():
            return carrier
    return ""


def page_for(carrier: str, number: str) -> str:
    form = _PAGES.get(carrier or "")
    return form.format(n=clean_number(number)) if form and number else ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PackageTracker:
    def __init__(self, settings_store, clock=_now) -> None:
        self.store = settings_store
        self._clock = clock

    async def own(self) -> List[Dict[str, Any]]:
        rows = await self.store.get(SETTING, []) or []
        cutoff = self._clock() - timedelta(days=KEEP_DAYS)
        kept = []
        for row in rows:
            try:
                added = datetime.fromisoformat(row.get("added", ""))
            except ValueError:
                continue
            if added >= cutoff:
                kept.append(row)
        if len(kept) != len(rows):
            await self.store.set(SETTING, kept, actor="jarvis")
        return kept

    async def add(self, number: str, label: str = "", carrier: str = "") -> Dict[str, Any]:
        number = clean_number(number)
        if not re.fullmatch(r"[A-Z0-9]{8,34}", number) or not re.search(r"\d", number):
            raise ValueError("That doesn't look like a tracking number.")
        carrier = carrier_named(carrier) or carrier_for(number)
        rows = [r for r in await self.own() if r["tracking"] != number]
        row = {"tracking": number, "carrier": carrier, "label": (label or "").strip()[:80],
               "added": self._clock().isoformat()}
        rows.insert(0, row)
        await self.store.set(SETTING, rows[:MOST], actor="owner")
        return row

    async def remove(self, which: str) -> Optional[Dict[str, Any]]:
        """By its number, or by the owner's name for it ("the keyboard")."""
        rows = await self.own()
        found = self.find(rows, which)
        if found is None:
            return None
        await self.store.set(SETTING, [r for r in rows if r is not found], actor="owner")
        return found

    @staticmethod
    def find(rows: List[Dict[str, Any]], which: str) -> Optional[Dict[str, Any]]:
        said = (which or "").strip().lower()
        said = re.sub(r"^(?:the|my)\s+", "", said)
        number = clean_number(which)
        for row in rows:
            if number and row["tracking"] == number:
                return row
        for row in rows:
            label = (row.get("label") or "").lower()
            if said and label and (said == label or said in label or label in said):
                return row
        return None

    async def together(self, from_mail: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """The emails' packages and the owner's own, each number once, each with its carrier's page."""
        own = await self.own()
        by_number = {r["tracking"]: r for r in own}
        out: List[Dict[str, Any]] = []
        for package in from_mail:
            row = dict(package)
            mine = by_number.pop(row.get("tracking") or "", None)
            if mine is not None and mine.get("label"):
                row["label"] = mine["label"]
            row["link"] = page_for(row.get("carrier", ""), row.get("tracking", ""))
            out.append(row)
        for mine in own:
            if mine["tracking"] not in by_number:
                continue                      # its email is in the list already
            out.append({"key": "own:" + mine["tracking"], "tracking": mine["tracking"], "carrier": mine["carrier"],
                        "shop": "", "what": mine.get("label", ""), "label": mine.get("label", ""), "status": "tracking",
                        "eta": "", "order": "", "own": True,
                        "link": page_for(mine["carrier"], mine["tracking"])})
        return out


def line(p: Dict[str, Any]) -> str:
    """One package, for the reply."""
    who = p.get("label") or p.get("shop") or p.get("carrier") or "A package"
    by = f" via {p['carrier']}" if p.get("carrier") and p.get("carrier") != who else ""
    if p.get("own"):
        state = "you added it (its status is on the carrier's page)" if p.get("link") else \
            "you added it (I don't know its carrier: say “it's FedEx” or the like)"
    else:
        state = p.get("status", "ordered")
        if p.get("eta") and p.get("status") != "delivered":
            try:
                day = datetime.fromisoformat(p["eta"]).date()
                today = datetime.now().date()
                state += ", today" if day == today else f", expected {day.strftime('%a %d %b')}"
            except ValueError:
                pass
    number = f" · {p['tracking']}" if p.get("tracking") else (f" · order {p['order']}" if p.get("order") else "")
    return f"- {who[:40]}{by}: {state}{number}"
