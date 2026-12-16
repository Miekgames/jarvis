"""This month's AI spending, and an optional monthly limit (2.1).

Every reply from a paid AI is priced (ai/pricing.py) and added up for the calendar month (local time).
With a limit set, JARVIS tells the owner at 80% and when it's reached; from then until the 1st it uses
only the local model -- it never quietly keeps spending. No limit is set unless the owner sets one.

The figures are estimates from list prices; the provider's own bill is the real one.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from . import pricing

logger = logging.getLogger("jarvis.spending")

SETTING = "spending"
WARN_AT = 0.8
MAX_LIMIT = 100_000.0


def _now() -> datetime:
    return datetime.now().astimezone()


def month_key(now: Optional[datetime] = None) -> str:
    return (now or _now()).strftime("%Y-%m")


def month_start(now: Optional[datetime] = None) -> str:
    """The start of this month (local time) in the usage table's form (UTC ISO)."""
    local = (now or _now())
    return local.replace(day=1, hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()


def next_month_words(now: Optional[datetime] = None) -> str:
    local = now or _now()
    first = local.replace(year=local.year + (local.month == 12), month=local.month % 12 + 1, day=1)
    return f"{first:%B} {first.day}"


def money(amount: float) -> str:
    if 0 < amount < 0.005:
        return "under 1¢"
    return f"${amount:,.2f}"


class Spending:
    def __init__(self, db, settings_store, notifications=None, clock: Callable[[], datetime] = _now):
        self.db = db
        self.settings_store = settings_store
        self.notifications = notifications
        self._clock = clock
        self._spent = 0.0
        self._month = ""

    # -- settings ------------------------------------------------------
    def config(self) -> Dict[str, Any]:
        return dict(self.settings_store.get_cached(SETTING, {}) or {})

    def limit(self) -> Optional[float]:
        try:
            value = float(self.config().get("monthly_limit") or 0)
        except (TypeError, ValueError):
            return None
        return value if value > 0 else None

    def prices(self) -> Dict[str, Any]:
        return dict(self.config().get("prices") or {})

    async def _save(self, **changes: Any) -> Dict[str, Any]:
        config = dict(await self.settings_store.get(SETTING, {}) or {})
        config.update(changes)
        await self.settings_store.set(SETTING, config)
        return config

    # -- counting ------------------------------------------------------
    def cost(self, provider: str, model: str, tokens_in: int, tokens_out: int):
        return pricing.cost(provider, model, tokens_in, tokens_out, self.prices())

    async def month_rows(self) -> List[Dict[str, Any]]:
        now = self._clock()
        rows = await self.db.fetch_all(
            "SELECT provider, model, COUNT(*) AS requests, SUM(tokens_in) AS tokens_in, SUM(tokens_out) AS tokens_out"
            " FROM usage WHERE ts >= ? GROUP BY provider, model", (month_start(now),))
        out = []
        for row in rows:
            provider = str(row.get("provider") or "")
            model = str(row.get("model") or "")
            tokens_in, tokens_out = int(row.get("tokens_in") or 0), int(row.get("tokens_out") or 0)
            cost, basis = self.cost(provider, model, tokens_in, tokens_out)
            out.append({"provider": provider if provider != "cloud" else (pricing.guess_provider(model) or "cloud"),
                        "model": model, "requests": int(row.get("requests") or 0), "tokens_in": tokens_in,
                        "tokens_out": tokens_out, "cost": round(cost, 4), "basis": basis})
        out.sort(key=lambda r: (-r["cost"], -r["requests"]))
        return out

    async def refresh(self) -> float:
        rows = await self.month_rows()
        self._spent = sum(r["cost"] for r in rows)
        self._month = month_key(self._clock())
        try:
            await self.tell_if_prices_old(rows)
        except Exception:
            logger.debug("couldn't say the price table is old", exc_info=True)
        return self._spent

    # -- the price table's age (2.1) ---------------------------------
    def prices_age(self) -> int:
        return pricing.prices_age_days(self._clock().date())

    def prices_note(self) -> str:
        """"" while the price table is fresh; past STALE_AFTER_DAYS, what that means and what to do."""
        days = self.prices_age()
        if days <= pricing.STALE_AFTER_DAYS:
            return ""
        return (f"JARVIS's AI price table was last checked against the providers' price lists on "
                f"{pricing.PRICES_AS_OF}, {days} days ago. Providers change their prices, so these costs may be "
                "off. A newer JARVIS brings a newer table; until then you can set your own price for a model here.")

    async def tell_if_prices_old(self, rows: Optional[List[Dict[str, Any]]] = None) -> bool:
        """Say once (per price table) that it's over STALE_AFTER_DAYS old -- only when the costs matter:
        a paid AI was used this month, or there's a limit."""
        note = self.prices_note()
        if not note or self.notifications is None:
            return False
        checked = pricing.PRICES_CHECKED.isoformat()
        if self.config().get("told_prices") == checked:
            return False
        rows = rows if rows is not None else await self.month_rows()
        if self.limit() is None and not any(r["basis"] != "free" for r in rows):
            return False
        await self._save(told_prices=checked)
        await self.notifications.create("JARVIS's AI prices are over 90 days old", note,
                                        source="spending", action={"panel": "system"})
        return True

    def spent(self) -> float:
        month = month_key(self._clock())
        if month != self._month:                  # a new month: nothing spent yet
            self._month, self._spent = month, 0.0
        return self._spent

    def held_words(self) -> str:
        """Said once in a conversation when the limit, not the owner's settings, kept the cloud from answering."""
        limit = self.limit()
        return (f"This month's AI spending limit ({money(limit or 0)}) is reached, so the local model answered "
                f"this. The cloud AI is back on {next_month_words(self._clock())}, or raise the limit in "
                "System → AI spending.")

    def over(self) -> bool:
        """True while this month's limit is reached: only local models answer until the 1st."""
        limit = self.limit()
        return limit is not None and self.spent() >= limit

    async def record(self, provider: str, model: str, tokens_in: int, tokens_out: int) -> float:
        cost, _ = self.cost(provider, model, tokens_in, tokens_out)
        self.spent()
        self._spent += cost
        if cost > 0:
            try:
                await self._tell()
            except Exception:
                logger.debug("couldn't tell the owner about AI spending", exc_info=True)
        return cost

    async def _tell(self) -> None:
        limit = self.limit()
        if limit is None or self.notifications is None:
            return
        spent, now = self.spent(), self._clock()
        level = "100" if spent >= limit else "80" if spent >= limit * WARN_AT else ""
        if not level:
            return
        told = str(self.config().get("told") or "")
        key = f"{month_key(now)}:{level}"
        if told == key or (level == "80" and told == f"{month_key(now)}:100"):
            return
        await self._save(told=key)
        if level == "100":
            await self.notifications.create(
                "Monthly AI limit reached",
                f"{money(spent)} of your {money(limit)} limit is used, so only the local model answers until "
                f"{next_month_words(now)}. Raise or remove the limit in System → AI spending, or say "
                "“set my AI spending limit to …”.",
                priority="high", source="spending", action={"panel": "system"},
                say=f"You've reached this month's AI spending limit of {money(limit)}. I'll use the local model "
                    f"until {next_month_words(now)}.")
        else:
            await self.notifications.create(
                "AI spending is at 80% of the limit",
                f"{money(spent)} of {money(limit)} this month. At the limit JARVIS switches to the local model "
                f"until {next_month_words(now)}.",
                source="spending", action={"panel": "system"})

    # -- what the owner sees and sets ----------------------------------
    async def status(self) -> Dict[str, Any]:
        rows = await self.month_rows()
        spent = sum(r["cost"] for r in rows)
        self._spent, self._month = spent, month_key(self._clock())
        limit = self.limit()
        paid = [r for r in rows if r["basis"] != "free"]
        return {
            "month": month_key(self._clock()), "spent": round(spent, 4), "limit": limit,
            "left": None if limit is None else round(max(0.0, limit - spent), 4),
            "over": limit is not None and spent >= limit, "resets": next_month_words(self._clock()),
            "by_model": rows, "unknown": [r["model"] for r in paid if r["basis"] == "unknown"],
            "prices": self.prices(), "prices_as_of": pricing.PRICES_AS_OF,
            "prices_checked": pricing.PRICES_CHECKED.isoformat(), "prices_age_days": self.prices_age(),
            "prices_old": bool(self.prices_note()), "prices_note": self.prices_note(),
        }

    async def set_limit(self, amount: Optional[float]) -> Dict[str, Any]:
        if amount is not None:
            amount = round(float(amount), 2)
            if amount <= 0:
                amount = None
            elif amount > MAX_LIMIT:
                raise ValueError(f"That's more than the {money(MAX_LIMIT)} the limit can be.")
        before = self.limit()
        await self._save(monthly_limit=amount, told="")
        return {"limit": amount, "before": before}

    async def set_price(self, model: str, price_in: Optional[float], price_out: Optional[float] = None) -> Dict[str, Any]:
        model = (model or "").strip()
        if not model:
            raise ValueError("Which model?")
        prices = self.prices()
        if price_in is None:
            prices.pop(model, None)
        else:
            values = (float(price_in), float(price_out if price_out is not None else price_in))
            if min(values) < 0 or max(values) > 1000:
                raise ValueError("Prices are dollars per million tokens, between 0 and 1000.")
            prices[model] = {"in": values[0], "out": values[1]}
        await self._save(prices=prices)
        await self.refresh()
        return {"model": model, "price": prices.get(model)}
