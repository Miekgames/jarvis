"""Ordering by voice (3.0): "order coffee pods from the practice shop", "cancel that order", "what have you
ordered?", "stop ordering on your own". services/shopping.py does the work and keeps the limits.

An order inside every limit goes without asking (it waits out the undo window instead); outside them, the
confirmation card says which limit. `cleared` is set here, by the orderer's own check, before the Guardian looks.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_COUNT = r"(?:(?P<count>\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|a|an|some|another)\s+)?"
_ORDER_FROM = re.compile(r"^(?:order|buy)\s+" + _COUNT + r"(?:(?:more|packs?\s+of|boxes\s+of|box\s+of)\s+)?"
                         r"(?P<item>.+?)\s+from\s+(?P<shop>.+)$")
_REORDER = re.compile(r"^(?:re-?order|order\s+more|buy\s+more)\s+" + _COUNT + r"(?P<item>.+)$")
_CANCEL = re.compile(r"^(?:cancel|stop|undo|scrap)\s+(?:that|the|my|this|the\s+last)\s+order$"
                     r"|^don'?t\s+(?:order|buy)\s+(?:that|it)(?:\s+after\s+all)?$|^never\s*mind\s+the\s+order$")
_LOG = re.compile(r"^(?:what\s+(?:have\s+you|did\s+you)\s+(?:ordered|order|bought|buy)(?:\s+lately|\s+this\s+month)?"
                  r"|show\s+(?:me\s+)?(?:my\s+)?orders|(?:my\s+|the\s+)?order\s+log|what\s+did\s+i\s+order)$")
_OFF = re.compile(r"^(?:stop|no\s+more)\s+ordering(?:\s+(?:on\s+your\s+own|by\s+yourself|things|alone))?$"
                  r"|^don'?t\s+order\s+(?:anything\s+|things\s+)?(?:on\s+your\s+own|by\s+yourself)(?:\s+any\s*more)?$")


def _plain(message: str) -> str:
    said = " ".join((message or "").lower().replace("’", "'").split()).strip(" .!?")
    said = re.sub(r"^(?:jarvis,?\s+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?", "", said)
    return re.sub(r",?\s+(?:please|for\s+me|now)$", "", said)


def shopping_said(message: str, shops: Any = None) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The words, without the model. "order X from Y" only when Y is a shop JARVIS knows (else it's left alone)."""
    said = _plain(message)
    if _CANCEL.match(said):
        return "shop_cancel", {}
    if _LOG.match(said):
        return "shop_orders", {}
    if _OFF.match(said):
        return "shop_alone", {"on": False}
    found = _ORDER_FROM.match(said)
    if found and shops is not None and shops.shop_named(found.group("shop")) is not None:
        return "shop_order", {"shop": found.group("shop"), "item": found.group("item"),
                              "quantity": found.group("count") or 1}
    found = _REORDER.match(said)
    if found:
        return "shop_order", {"shop": "", "item": found.group("item"), "quantity": found.group("count") or 1}
    return None


async def _prepare(ctx, arguments: Dict[str, Any]):
    """Before anyone's asked: price it at the shop and check every limit. Only what this check finds is used --
    nothing the request says about the price, the plan or being cleared."""
    shopping = ctx.get("shopping")
    if shopping is None:
        return fail("Ordering isn't available.")
    plan, problem = await shopping.plan(str(arguments.get("shop") or ""), str(arguments.get("item") or ""),
                                        arguments.get("quantity") or 1)
    if plan is None:
        return fail(problem)
    return {"shop": plan["shop"], "item": plan["item"], "quantity": plan["quantity"], "plan_id": plan["id"],
            "cleared": not plan["why"], "summary": shopping.asking(plan) if plan["why"] else shopping.described(plan)}


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "shop_order",
        "Order something from a shop JARVIS can order from (the practice shop, or a shop plugin). Inside the owner's "
        "ordering limits it goes on its own after an undo window; outside them it asks first. For 'order coffee pods "
        "from the practice shop', 'order more paper towels'.",
        {"type": "object", "properties": {
            "shop": {"type": "string", "description": "the shop's name; empty for the usual one"},
            "item": {"type": "string", "description": "what to order"},
            "quantity": {"type": "integer", "description": "how many (1 if not said)"}},
         "required": ["item"]},
        risk=Risk.HIGH,
        prepare=_prepare,
        risk_for=lambda _ctx, arguments: Risk.LOW if arguments.get("cleared") is True else Risk.HIGH,
        confirm_summary=lambda arguments: str(arguments.get("summary") or "Place this order?"),
        category="shopping order buy shop groceries supplies",
    )
    async def shop_order(ctx, plan_id: str = "", cleared: bool = False, **_ignored):
        shopping = ctx.get("shopping")
        if shopping is None:
            return fail("Ordering isn't available.")
        done, said = await shopping.hold(plan_id, via="voice", asked=not cleared)
        return ok({"held": done}, said) if done else fail(said)

    @registry.add(
        "shop_cancel",
        "Cancel the order that's waiting in its undo window, so nothing reaches the shop. For 'cancel that order', "
        "'don't order that'.",
        {"type": "object", "properties": {"order_id": {"type": "string"}}},
        category="shopping order cancel undo stop",
    )
    async def shop_cancel(ctx, order_id: str = ""):
        shopping = ctx.get("shopping")
        if shopping is None:
            return fail("Ordering isn't available.")
        done, said = await shopping.cancel(order_id, via="voice")
        return ok({"cancelled": done}, said) if done else fail(said)

    @registry.add(
        "shop_orders",
        "Say what JARVIS has ordered lately (the order log). For 'what have you ordered?', 'show my orders'.",
        {"type": "object", "properties": {}},
        category="shopping orders log history bought",
    )
    async def shop_orders(ctx):
        shopping = ctx.get("shopping")
        if shopping is None:
            return fail("Ordering isn't available.")
        return ok({"orders": shopping.log()[:5]}, shopping.summary())

    @registry.add(
        "shop_alone",
        "Turn ordering on its own off (always allowed), or on (asks first; needs the 'Order on its own' permission). "
        "For 'stop ordering on your own'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        risk=Risk.HIGH,
        risk_for=lambda _ctx, arguments: Risk.HIGH if arguments.get("on") else Risk.LOW,
        confirm_summary=lambda _a: ("Let JARVIS order from your trusted shops on its own, inside your limits? Every "
                                    "order still waits out the undo window first."),
        category="shopping order alone permission off stop",
    )
    async def shop_alone(ctx, on: bool = False):
        shopping = ctx.get("shopping")
        if shopping is None:
            return fail("Ordering isn't available.")
        done, said = await shopping.configure({"alone": bool(on)}, via="voice")
        return ok({"alone": bool(on)}, said) if done else fail(said)


__all__ = ["shopping_said", "register"]
