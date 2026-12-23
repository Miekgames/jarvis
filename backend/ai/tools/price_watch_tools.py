"""Price tracker (3.0, the owner's list 42): "watch the price of https://...", "tell me when https://... is under
$250", "what prices am I watching?", "stop watching the price of the headphones". services/price_watch.py does it."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_URL = r"(?P<url>https?://\S+)"
_WATCH = re.compile(r"(?:watch|track|follow|keep\s+an\s+eye\s+on)\s+(?:the\s+)?price(?:\s+of)?\s+(?:this\s+)?" + _URL +
                    r"(?P<rest>.*)"
                    r"|(?:tell|let)\s+me\s+(?:know\s+)?when\s+(?:the\s+price\s+of\s+)?" + _URL.replace("url", "url2") +
                    r"\s+(?:is|goes|gets|drops|falls|comes)\b(?P<rest2>.*)", re.I)
_LIST = re.compile(r"(?:what|which)\s+prices?\s+(?:am\s+i|are\s+you)\s+(?:watching|tracking)|(?:show|list)\s+(?:me\s+)?"
                   r"(?:my\s+)?(?:price\s+watch(?:es)?|watched\s+prices|prices?\s+i'?m\s+watching)|my\s+price\s+watch(?:es)?"
                   r"|check\s+(?:my\s+|the\s+)?(?:watched\s+)?prices?\s+(?:now|again)", re.I)
_STOP = re.compile(r"(?:stop|quit)\s+(?:watching|tracking)\s+the\s+price\s+of\s+(?P<what>.+)", re.I)


def price_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    from ...services.price_watch import target_from

    said = " ".join((message or "").strip().replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+|^(?:please|can\s+you|could\s+you)\s+", "", said, flags=re.I)
    found = _WATCH.fullmatch(said.rstrip("?!"))
    if found:
        url = (found.group("url") or found.group("url2") or "").rstrip(".,!?)")
        rest = found.group("rest") or found.group("rest2") or ""
        below = target_from(rest)
        return "watch_price", {"url": url, **({"below": below} if below is not None else {})}
    plain = said.rstrip("?!.")
    if _LIST.fullmatch(plain):
        return "price_watches", {"check": plain.lower().startswith("check")}
    found = _STOP.fullmatch(plain)
    if found:
        return "price_watches", {"stop": found.group("what").strip()}
    return None


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "watch_price",
        "Watch a product page's price (the owner gives its link): checked twice a day, and a notification when it "
        "reaches `below` (their target) or, with no target, drops by 5% or more. Read-only: nothing is bought. "
        "'watch the price of https://...', 'tell me when https://... is under $250'.",
        {"type": "object", "properties": {
            "url": {"type": "string", "description": "The product page's link"},
            "below": {"type": "number", "description": "Tell the owner when it's at or under this"},
            "name": {"type": "string"},
        }, "required": ["url"]},
        permission="web.fetch",
        risk=Risk.LOW,
        category="price watch track drop deal cheaper sale product shop",
    )
    async def watch_price(ctx, url: str, below: Optional[float] = None, name: str = ""):
        from ...services.price_watch import money

        watch = ctx.get("price_watch")
        if watch is None:
            return fail("Price watching isn't available.")
        try:
            row = await watch.add(url, float(below) if below not in (None, "") else None, name)
        except ValueError as exc:
            return fail(str(exc))
        target = (f" I'll tell you when it's {money(float(row['below']), row['currency'])} or less."
                  if row.get("below") is not None else " I'll tell you if it drops by 5% or more.")
        return ok({"watch": row}, f"Watching {row['name']}: {money(row['price'], row['currency'])} now.{target} "
                                  "I look twice a day.", links=[{"label": "Open the page", "url": row["url"]}])

    @registry.add(
        "price_watches",
        "The prices being watched (with their links), or `check` them all again now, or `stop` one (by its name). "
        "'what prices am I watching?', 'stop watching the price of the headphones'.",
        {"type": "object", "properties": {
            "check": {"type": "boolean"},
            "stop": {"type": "string"},
        }},
        permission="web.fetch",
        risk=Risk.LOW,
        category="price watch watching prices deals",
    )
    async def price_watches(ctx, check: bool = False, stop: str = ""):
        from ...services.price_watch import money

        watch = ctx.get("price_watch")
        if watch is None:
            return fail("Price watching isn't available.")
        if stop:
            gone = await watch.remove(stop)
            if gone is None:
                return fail("I'm not watching a price by that name.")
            return ok({"stopped": gone["id"]}, f"I've stopped watching the price of {gone['name']}.")
        news = await watch.check_due(everything=True) if check else []
        rows = await watch.watches()
        if not rows:
            return ok({"watches": []}, "I'm not watching any prices. Say “watch the price of” and the product's link.")
        lines = []
        for row in rows:
            target = f", telling you at {money(float(row['below']), row['currency'])}" if row.get("below") is not None else ""
            low = (f", lowest {money(row['lowest'], row['currency'])}"
                   if row.get("lowest") is not None and row.get("lowest") != row.get("price") else "")
            problem = f" ({row['problem']})" if row.get("problem") else ""
            lines.append(f"- {row['name'][:60]}: {money(row.get('price'), row['currency'])}{low}{target}{problem}")
        head = ("\n".join(news) + "\n\n") if news else ""
        return ok({"watches": rows}, head + f"Watching {len(rows)} price{'s' if len(rows) != 1 else ''}:\n"
                  + "\n".join(lines), links=[{"label": r["name"][:30], "url": r["url"]} for r in rows[:3]])
