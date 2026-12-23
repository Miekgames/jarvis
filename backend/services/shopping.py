"""Ordering from trusted shops (3.0): JARVIS orders on its own, but only inside the owner's limits.

The limits, all set in Settings -> Ordering:

* **On only when switched on, and allowed.** "Order on its own" is off until the owner turns it on, and needs the
  "Order on its own" permission (off by default in the public copy). Without both, every order asks first.
* **Trusted shops.** Only shops on the owner's list go without asking.
* **A separate, limited card.** The owner uses a card with its own low limit (many banks give virtual ones) at the
  shop. JARVIS keeps only its name and last 4 digits -- never a card number -- and goes on its own only when the
  shop says that's the card it will charge.
* **A spending cap**, per order and per month, in the owner's currency.
* **A spoken undo window.** Every order, asked about or not, is held for the window first: "cancel that order" (or
  Cancel on the screen) stops it before anything reaches the shop.
* **An order log** of every order: held, placed, cancelled, refused, failed. Written to the audit log too.

Anything outside the limits isn't refused: it asks first, saying which limit it's outside.

The shops: the practice shop (built in, pretend: nothing is bought, no money moves -- for trying it out), and shop
plugins -- a plugin that talks to a shop's own ordering service, declared with "shop" in its plugin.json. JARVIS
never signs in to a shop, never types card details, and never uses a shop's website.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..core.events import bus
from ..core.util import now_iso

logger = logging.getLogger("jarvis.shopping")

SETTING = "shopping"
PERMISSION = "shopping.alone"
UNDO_CHOICES = (30, 60, 120, 300)
DEFAULTS: Dict[str, Any] = {"alone": False, "per_order": 25.0, "per_month": 100.0, "currency": "USD",
                            "trusted": [], "card": {"label": "", "last4": ""}, "undo_s": 60}
MOST = 10_000.0                         # the highest cap that can be set
LOG_MAX = 500
PLAN_TTL_S = 600
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
          "ten": 10, "a": 1, "an": 1, "some": 1, "another": 1}


def money(cents: int, currency: str = "USD") -> str:
    sign = {"USD": "$", "CAD": "$", "AUD": "$", "EUR": "€", "GBP": "£"}.get(currency.upper(), "")
    amount = f"{cents / 100:,.2f}"
    return f"{sign}{amount}" if sign else f"{amount} {currency.upper()}"


def cents_of(value: Any) -> Optional[int]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return None if number < 0 or number != number else int(round(number * 100))


def _key(text: str) -> str:
    text = " ".join(re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).split())
    return re.sub(r"^(?:the|my)\s+", "", text)


# -- the shops ---------------------------------------------------------------------------------------------
class PracticeShop:
    """Pretend: for trying ordering out. Nothing is bought and no money moves; it "charges" your limited card."""
    name, title, pretend, can_cancel = "practice", "Practice shop", True, True
    CATALOG = {"coffee pods": 749, "paper towels": 599, "printer paper": 899, "aa batteries": 649, "dish soap": 329,
               "toothpaste": 299, "trash bags": 949, "pens": 425, "sticky notes": 375, "hand soap": 449}

    def __init__(self, card_last4: Callable[[], str]):
        self._card = card_last4

    def find(self, item: str) -> Optional[str]:
        wanted = _key(item)
        singular = wanted[:-1] if wanted.endswith("s") else wanted
        for name in self.CATALOG:
            if wanted == name or singular == name.rstrip("s") or wanted in name or name in wanted:
                return name
        return None

    async def quote(self, item: str, quantity: int, currency: str) -> Tuple[Optional[Dict[str, Any]], str]:
        found = self.find(item)
        if found is None:
            return None, (f"The practice shop has no “{item}”. It has " + ", ".join(self.CATALOG) + ".")
        each = self.CATALOG[found]
        return {"item": found, "each": each, "total": each * quantity, "currency": currency,
                "card_last4": self._card(), "ref": ""}, ""

    async def order(self, plan: Dict[str, Any]) -> Tuple[bool, str]:
        return True, "PRACTICE-" + secrets.token_hex(3).upper()

    async def cancel(self, number: str) -> Tuple[bool, str]:
        return True, "cancelled (pretend)"


class PluginShop:
    """A shop plugin: its quote answers {"item", "each", "total", "currency", "card_last4", "ref"} as JSON (prices in
    the shop's currency, as numbers); its order answers {"order_number"}; its cancel, if it has one, any text."""
    pretend = False

    def __init__(self, plugins: Any, shown: Dict[str, Any]):
        self.plugins = plugins
        self.name, self.title, self.can_cancel = shown["name"], shown["title"], shown.get("can_cancel", False)

    async def quote(self, item: str, quantity: int, currency: str) -> Tuple[Optional[Dict[str, Any]], str]:
        done, text = await self.plugins.call_shop(self.name, "quote", {"item": item, "quantity": quantity})
        if not done:
            return None, f"{self.title} couldn't price it: {text[:200]}"
        try:
            data = json.loads(text)
            each, total = cents_of(data.get("each")), cents_of(data.get("total"))
            if not isinstance(data, dict) or total is None:
                raise ValueError("no total")
        except (ValueError, AttributeError):
            return None, f"{self.title} answered in a way JARVIS can't read, so nothing is ordered."
        return {"item": " ".join(str(data.get("item") or item).split())[:80],
                "each": each if each is not None else total // max(quantity, 1), "total": total,
                "currency": str(data.get("currency") or "").upper()[:3],
                "card_last4": re.sub(r"\D", "", str(data.get("card_last4") or ""))[-4:],
                "ref": str(data.get("ref") or "")[:120]}, ""

    async def order(self, plan: Dict[str, Any]) -> Tuple[bool, str]:
        done, text = await self.plugins.call_shop(self.name, "order", {
            "item": plan["item"], "quantity": plan["quantity"], "total": plan["total"] / 100, "ref": plan["ref"]})
        if not done:
            return False, text[:300]
        try:
            number = str((json.loads(text) or {}).get("order_number") or "")
        except (ValueError, AttributeError):
            number = ""
        return (True, number[:60]) if number else (False, "the shop didn't give an order number: " + text[:200])

    async def cancel(self, number: str) -> Tuple[bool, str]:
        return await self.plugins.call_shop(self.name, "cancel", {"order_number": number})


# -- the orderer ---------------------------------------------------------------------------------------------
class Shopping:
    def __init__(self, services: Dict[str, Any], settings: Any = None):
        self.services = services
        folder = Path(getattr(settings, "DATA_DIR", ".") or ".")
        self.path = folder / "orders.json"
        self._plans: Dict[str, Dict[str, Any]] = {}
        self._waits: Dict[str, asyncio.Task] = {}
        self._sleep = asyncio.sleep
        self._card_cache = ""

    # -- the limits ---------------------------------------------------------------------------------
    async def config(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        saved = ((await store.get(SETTING, {})) or {}) if store is not None else {}
        config = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
        config["card"] = {**DEFAULTS["card"], **(config.get("card") or {})}
        self._card_cache = config["card"]["last4"]
        return config

    def allowed(self) -> bool:
        permissions = self.services.get("permissions")
        return permissions is None or permissions.allowed(PERMISSION)

    async def configure(self, changes: Dict[str, Any], via: str = "screen") -> Tuple[bool, str]:
        config = await self.config()
        new = json.loads(json.dumps(config))
        for cap in ("per_order", "per_month"):
            if cap in changes:
                value = cents_of(changes[cap])
                if value is None or value > MOST * 100:
                    return False, f"A limit must be a number from 0 to {MOST:,.0f}."
                new[cap] = value / 100
        if "undo_s" in changes:
            if int(changes["undo_s"] or 0) not in UNDO_CHOICES:
                return False, "The undo window can be 30 seconds, 1, 2 or 5 minutes."
            new["undo_s"] = int(changes["undo_s"])
        if "currency" in changes:
            currency = str(changes["currency"] or "").upper()
            if not re.fullmatch(r"[A-Z]{3}", currency):
                return False, "The currency is its three-letter code, like USD."
            new["currency"] = currency
        if "trusted" in changes:
            known = {shop.name for shop in self.shops()}
            trusted = [str(name) for name in (changes["trusted"] or [])]
            if any(name not in known for name in trusted):
                return False, "Only shops JARVIS knows can be trusted."
            new["trusted"] = list(dict.fromkeys(trusted))
        if "card" in changes:
            card = changes["card"] or {}
            last4 = str(card.get("last4") or "").strip()
            if last4 and not re.fullmatch(r"\d{4}", last4):
                return False, ("Only the last 4 digits: JARVIS never keeps a card number." if len(re.sub(r"\D", "", last4)) > 4
                               else "The last 4 digits are four numbers.")
            new["card"] = {"label": " ".join(str(card.get("label") or "").split())[:40], "last4": last4}
        if "alone" in changes:
            if changes["alone"] and not self.allowed():
                return False, ("Ordering on its own needs the “Order on its own” permission, and it's off. Turn it on "
                               "in Permissions if you want it.")
            new["alone"] = bool(changes["alone"])
        if new == config:
            return True, "Nothing changed."
        store = self.services.get("settings_store")
        if store is not None:
            await store.set(SETTING, new)
        self._card_cache = new["card"]["last4"]
        changed = sorted(k for k in new if new[k] != config[k])
        await self._audit("shopping.settings", via, {"changed": changed, "alone": new["alone"]})
        bus.publish("shopping.changed", {"alone": new["alone"]}, source="shopping")
        if "alone" in changed:
            return True, ("JARVIS orders from your trusted shops on its own now, inside your limits. Every order waits "
                          f"{self._window(new['undo_s'])} first: say “cancel that order” to stop it."
                          if new["alone"] else "JARVIS won't order on its own: every order asks you first.")
        return True, "Saved."

    def shops(self) -> List[Any]:
        found: List[Any] = [PracticeShop(lambda: self._card_cache)]
        plugins = self.services.get("plugins")
        if plugins is not None and hasattr(plugins, "shops"):
            try:
                found += [PluginShop(plugins, shown) for shown in plugins.shops()]
            except Exception:
                logger.debug("couldn't list the shop plugins", exc_info=True)
        return found

    def shop_named(self, name: str) -> Optional[Any]:
        wanted = _key(name)
        bare = re.sub(r"\s+(?:shop|store)$", "", wanted)
        for shop in self.shops():
            for known in (_key(shop.name), _key(shop.title)):
                if wanted == known or (bare and bare == re.sub(r"\s+(?:shop|store)$", "", known)):
                    return shop
        return None

    # -- the log ------------------------------------------------------------------------------------
    def log(self) -> List[Dict[str, Any]]:
        try:
            orders = json.loads(self.path.read_text(encoding="utf-8"))
            return orders if isinstance(orders, list) else []
        except (OSError, ValueError):
            return []

    def _write(self, orders: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(orders[:LOG_MAX], indent=1), encoding="utf-8")
        temporary.replace(self.path)

    def _put(self, order: Dict[str, Any]) -> Dict[str, Any]:
        orders = [o for o in self.log() if o.get("id") != order["id"]]
        self._write([order] + orders)
        return order

    def _get(self, order_id: str) -> Optional[Dict[str, Any]]:
        return next((o for o in self.log() if o.get("id") == order_id), None)

    def spent_this_month(self, currency: str) -> int:
        now = datetime.now().astimezone()
        total = 0
        for order in self.log():
            if order.get("status") not in ("held", "placed") or order.get("currency") != currency:
                continue
            try:
                at = datetime.fromisoformat(order["at"]).astimezone()
            except (KeyError, ValueError):
                continue
            if (at.year, at.month) == (now.year, now.month):
                total += int(order.get("total") or 0)
        return total

    def held(self) -> List[Dict[str, Any]]:
        return [o for o in self.log() if o.get("status") == "held"]

    # -- an order -------------------------------------------------------------------------------------
    async def plan(self, shop_name: str, item: str, quantity: Any = 1) -> Tuple[Optional[Dict[str, Any]], str]:
        """Price it at the shop and check every limit. Nothing is ordered. (the plan, or why there's none)"""
        config = await self.config()
        try:
            quantity = int(_WORDS.get(str(quantity).strip().lower(), quantity) or 1)
        except (TypeError, ValueError):
            quantity = 1
        if not 1 <= quantity <= 50:
            return None, "That's more than 50 of one thing: JARVIS won't order that many."
        item = " ".join(str(item or "").split())[:80]
        if not item:
            return None, "What should I order?"
        shop = self.shop_named(shop_name) if shop_name else self._usual_shop(item, config)
        if shop is None:
            names = ", ".join(s.title for s in self.shops())
            return None, ((f"I don't know a shop called “{shop_name}”. " if shop_name else "From which shop? ")
                          + f"I can order from: {names}.")
        quote, problem = await shop.quote(item, quantity, config["currency"])
        if quote is None:
            return None, problem
        why: List[str] = []
        if not self.allowed():
            why.append("the “Order on its own” permission is off")
        elif not config["alone"]:
            why.append("ordering on its own is off")
        if shop.name not in config["trusted"]:
            why.append(f"{shop.title} isn't one of your trusted shops")
        card = config["card"]
        if not card["last4"]:
            why.append("no limited card is set")
        elif quote["card_last4"] != card["last4"]:
            why.append(f"{shop.title} would charge the card ending {quote['card_last4']}, not your limited card"
                       if quote["card_last4"] else f"{shop.title} didn't say which card it charges")
        if quote["currency"] != config["currency"]:
            why.append(f"it's priced in {quote['currency'] or 'an unknown currency'}, and your limits are in "
                       f"{config['currency']}")
        else:
            per_order, per_month = int(round(config["per_order"] * 100)), int(round(config["per_month"] * 100))
            spent = self.spent_this_month(config["currency"])
            if quote["total"] > per_order:
                why.append(f"it's over your per-order limit ({money(per_order, config['currency'])})")
            elif spent + quote["total"] > per_month:
                why.append(f"it would take this month past your monthly limit ({money(per_month, config['currency'])}; "
                           f"{money(spent, config['currency'])} so far)")
        self._forget_old()
        plan = {"id": "plan_" + secrets.token_hex(6), "shop": shop.name, "shop_title": shop.title,
                "pretend": shop.pretend, "item": quote["item"], "quantity": quantity, "each": quote["each"],
                "total": quote["total"], "currency": quote["currency"] or config["currency"],
                "card_last4": quote["card_last4"], "ref": quote["ref"], "why": why, "undo_s": config["undo_s"],
                "made": datetime.now(timezone.utc).timestamp()}
        self._plans[plan["id"]] = plan
        return plan, ""

    def _usual_shop(self, item: str, config: Dict[str, Any]) -> Optional[Any]:
        wanted = _key(item)
        for order in self.log():                                  # where it came from last time
            if _key(order.get("item", "")) == wanted or wanted in _key(order.get("item", "")):
                shop = self.shop_named(order.get("shop", ""))
                if shop is not None:
                    return shop
        trusted = [s for s in self.shops() if s.name in config["trusted"]]
        return trusted[0] if len(trusted) == 1 else None

    def _forget_old(self) -> None:
        now = datetime.now(timezone.utc).timestamp()
        for key in [k for k, p in self._plans.items() if now - p["made"] > PLAN_TTL_S]:
            self._plans.pop(key, None)

    def described(self, plan: Dict[str, Any]) -> str:
        what = f"{plan['quantity']} × {plan['item']}" if plan["quantity"] > 1 else plan["item"]
        card = f" on the card ending {plan['card_last4']}" if plan["card_last4"] else ""
        return f"{what} from {plan['shop_title']} for {money(plan['total'], plan['currency'])}{card}"

    def asking(self, plan: Dict[str, Any]) -> str:
        """The confirmation card's words, for an order outside the limits."""
        pretend = " (Pretend: the practice shop buys nothing.)" if plan["pretend"] else ""
        return (f"Order {self.described(plan)}? It needs your OK because " + "; ".join(plan["why"]) + ". It still "
                f"waits {self._window(plan['undo_s'])} after you say yes, so you can cancel it.{pretend}")

    async def hold(self, plan_id: str, via: str = "voice", asked: bool = False) -> Tuple[bool, str]:
        """Put the order in the undo window; it goes to the shop when the window ends, unless cancelled."""
        plan = self._plans.pop(plan_id, None)
        if plan is None:
            return False, "That order's price is too old: ask for it again."
        order = {"id": "ord_" + secrets.token_hex(5), "at": now_iso(), "status": "held", "via": via,
                 "asked": asked or bool(plan["why"]), "why": plan["why"],
                 "until": datetime.fromtimestamp(datetime.now(timezone.utc).timestamp() + plan["undo_s"],
                                                 timezone.utc).isoformat(),
                 **{k: plan[k] for k in ("shop", "shop_title", "pretend", "item", "quantity", "each", "total",
                                         "currency", "card_last4", "ref")}, "number": "", "note": ""}
        self._put(order)
        self._waits[order["id"]] = asyncio.ensure_future(self._after(order["id"], plan["undo_s"]))
        await self._audit("shopping.order.held", via, self._brief(order))
        bus.publish("shopping.held", {**self._brief(order), "until": order["until"]}, source="shopping")
        pretend = " This is the practice shop: nothing is really bought." if plan["pretend"] else ""
        return True, (f"Ordering {self.described(plan)} in {self._window(plan['undo_s'])}. Say “cancel that order” "
                      f"to stop it.{pretend}")

    async def _after(self, order_id: str, wait: float) -> None:
        try:
            await self._sleep(wait)
        except asyncio.CancelledError:
            return
        self._waits.pop(order_id, None)
        await self.place(order_id)

    async def place(self, order_id: str) -> Dict[str, Any]:
        order = self._get(order_id)
        if order is None or order.get("status") != "held":
            return order or {}
        shop = self.shop_named(order["shop"])
        if shop is None:
            done, said = False, "the shop isn't there any more"
        else:
            try:
                done, said = await shop.order({**order})
            except Exception as exc:
                done, said = False, f"it failed: {str(exc)[:200]}"
        order.update(status="placed" if done else "failed", number=said if done else "", note="" if done else said,
                     placed_at=now_iso())
        self._put(order)
        await self._audit("shopping.order." + order["status"], order["via"], self._brief(order),
                          result="ok" if done else "failed")
        what = f"{order['quantity']} × {order['item']}" if order["quantity"] > 1 else order["item"]
        await self._notify(f"Ordered {what}" if done else f"{what.capitalize()} wasn't ordered",
                           (f"From {order['shop_title']} for {money(order['total'], order['currency'])}"
                            f" (order {order['number']})." + (" Pretend: nothing was bought." if order["pretend"] else ""))
                           if done else f"{order['shop_title']} said: {said}")
        bus.publish("shopping.done", self._brief(order), source="shopping")
        return order

    async def cancel(self, order_id: str = "", via: str = "voice") -> Tuple[bool, str]:
        """Stop a held order (the newest, or the one named). Nothing reaches the shop."""
        held = self.held()
        order = next((o for o in held if o["id"] == order_id), None) if order_id else (held[0] if held else None)
        if order is None:
            last = next((o for o in self.log() if o.get("status") == "placed"), None)
            if order_id or last is None:
                return False, "There's no order waiting to go, so there's nothing to cancel."
            return False, (f"The last order ({last['item']} from {last['shop_title']}) has already gone to the shop: "
                           "cancel it with the shop itself.")
        wait = self._waits.pop(order["id"], None)
        if wait is not None:
            wait.cancel()
        order.update(status="cancelled", note=f"cancelled ({via})", cancelled_at=now_iso())
        self._put(order)
        await self._audit("shopping.order.cancelled", via, self._brief(order))
        bus.publish("shopping.done", self._brief(order), source="shopping")
        return True, f"Cancelled: {order['item']} from {order['shop_title']} won't be ordered."

    def summary(self, count: int = 5) -> str:
        orders = self.log()[:count]
        if not orders:
            return "Nothing's been ordered yet."
        lines = []
        for order in orders:
            what = f"{order['quantity']} × {order['item']}" if order["quantity"] > 1 else order["item"]
            lines.append(f"{what} from {order['shop_title']}, {money(order['total'], order['currency'])}: "
                         f"{order['status']}" + (f" (order {order['number']})" if order.get("number") else ""))
        return "Lately: " + "; ".join(lines) + "."

    # -- stopping ---------------------------------------------------------------------------------------------
    async def lockdown(self, _why: str = "") -> str:
        held = self.held()
        for order in held:
            await self.cancel(order["id"], via="lockdown")
        config = await self.config()
        if config["alone"]:
            await self.configure({"alone": False}, via="lockdown")
        return "ordering on its own" if held or config["alone"] else ""

    async def close(self) -> None:
        """JARVIS stopping: a held order isn't sent half-way through its window -- it's marked as not placed."""
        for order in self.held():
            wait = self._waits.pop(order["id"], None)
            if wait is not None:
                wait.cancel()
            order.update(status="cancelled", note="not placed: JARVIS stopped before the undo window ended")
            self._put(order)

    # -- records ------------------------------------------------------------------------------------------------
    @staticmethod
    def _window(seconds: int) -> str:
        return f"{seconds} seconds" if seconds < 60 else ("1 minute" if seconds == 60 else f"{seconds // 60} minutes")

    @staticmethod
    def _brief(order: Dict[str, Any]) -> Dict[str, Any]:
        return {k: order.get(k) for k in ("id", "status", "shop", "shop_title", "item", "quantity", "total",
                                          "currency", "pretend", "asked")}

    async def _audit(self, event: str, via: str, detail: Dict[str, Any], result: str = "ok") -> None:
        audit = self.services.get("audit")
        if audit is None:
            return
        try:
            await audit.record(event, subject=str(detail.get("shop") or "shopping"), detail={"via": via, **detail},
                               result=result)
        except Exception:
            logger.debug("couldn't write %s to the audit log", event, exc_info=True)

    async def _notify(self, title: str, body: str) -> None:
        notifications = self.services.get("notifications")
        if notifications is None:
            return
        try:
            await notifications.create(title=title, body=body, priority="high", source="shopping",
                                       action={"panel": "settings"})
        except Exception:
            logger.debug("couldn't tell about the order", exc_info=True)


__all__ = ["Shopping", "PracticeShop", "PluginShop", "money", "PERMISSION", "SETTING", "UNDO_CHOICES"]
