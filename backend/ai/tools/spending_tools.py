"""AI spending by voice (ai/spending.py): "how much have I spent on AI this month", "set my AI spending
limit to $20", "remove my AI spending limit". Lowering or setting a first limit just happens; raising or
removing one asks first, since it lets more money be spent.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import Risk, ToolRegistry, fail, ok

_AI = r"(?:ai|a\.i\.|cloud\s+ai|api|claude|openai|gpt|gemini|model)"
_AMOUNT = r"\$?\s*(\d{1,6}(?:[.,]\d{1,2})?)\s*(?:dollars?|bucks|usd|\$)?"
_STATUS = re.compile(
    rf"(?:how\s+much\s+(?:have\s+i|did\s+i|am\s+i|has\s+jarvis|have\s+you)\s+(?:spent|spending|spend|used|cost(?:\s+me)?)"
    rf"\s+(?:on\s+)?(?:the\s+)?{_AI}(?:\s+(?:this|so\s+far\s+this)\s+month|\s+so\s+far)?"
    rf"|how\s+much\s+(?:is|does)\s+(?:the\s+)?{_AI}\s+cost(?:ing)?(?:\s+me)?(?:\s+this\s+month)?"
    rf"|(?:what(?:'s|\s+is)\s+)?my\s+{_AI}\s+(?:spending|costs?|bill|spend)(?:\s+this\s+month)?"
    rf"|(?:what(?:'s|\s+is)\s+)?my\s+(?:monthly\s+)?{_AI}\s+(?:spending\s+)?limit"
    rf"|(?:show|check)\s+(?:me\s+)?my\s+{_AI}\s+(?:spending|costs?))", re.I)
_SET = re.compile(
    rf"(?:set|make|change|put|raise|lower|increase|decrease|cap)\s+(?:my\s+|the\s+|a\s+)?(?:monthly\s+)?{_AI}\s+"
    rf"(?:spending\s+|budget\s+|cost\s+)?(?:limit|cap|budget)(?:\s+(?:to|at|of))?\s+{_AMOUNT}(?:\s+a\s+month)?"
    rf"|(?:set|put)\s+(?:a\s+)?(?:monthly\s+)?(?:spending\s+)?(?:limit|cap|budget)\s+of\s+{_AMOUNT}\s+(?:a\s+month\s+)?on\s+(?:the\s+)?{_AI}"
    rf"|(?:don't|do\s+not|never)\s+(?:let\s+me\s+)?spend\s+more\s+than\s+{_AMOUNT}\s+(?:a\s+month\s+)?on\s+(?:the\s+)?{_AI}(?:\s+a\s+month)?",
    re.I)
_REMOVE = re.compile(
    rf"(?:remove|delete|turn\s+off|clear|drop|get\s+rid\s+of)\s+(?:my\s+|the\s+)?(?:monthly\s+)?{_AI}\s+"
    rf"(?:spending\s+|budget\s+|cost\s+)?(?:limit|cap|budget)"
    rf"|no\s+(?:more\s+)?{_AI}\s+(?:spending\s+)?(?:limit|cap)", re.I)


def spending_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    said = re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)
    if not re.search(r"(?i)\b(?:spen[dt]|spending|cost|limit|cap|budget|bill)\b", said):
        return None
    if _REMOVE.fullmatch(said):
        return "set_ai_spending_limit", {"amount": 0}
    found = _SET.fullmatch(said)
    if found:
        amount = next(g for g in found.groups() if g)
        return "set_ai_spending_limit", {"amount": float(amount.replace(",", "."))}
    if _STATUS.fullmatch(said):
        return "ai_spending", {}
    return None


def _words(status: Dict[str, Any]) -> str:
    from ..spending import money

    limit = status.get("limit")
    lines = [f"This month you've spent about **{money(status['spent'])}** on AI"
             + (f" of your **{money(limit)}** limit" if limit else " (no monthly limit set)") + "."]
    if status.get("over"):
        lines.append(f"The limit is reached, so only the local model answers until {status['resets']}.")
    paid = [r for r in status.get("by_model") or [] if r["basis"] != "free"]
    for row in paid[:5]:
        note = {"estimated": " (estimated price)", "yours": " (your price)",
                "unknown": " (price unknown -- set one in System → AI spending)"}.get(row["basis"], "")
        lines.append(f"- {row['model']} ({row['provider']}): {money(row['cost'])}, {row['requests']} "
                     f"request{'s' if row['requests'] != 1 else ''}{note}")
    if not paid:
        lines.append("Everything so far ran on local models, which cost nothing.")
    lines.append(f"Prices are list prices as of {status['prices_as_of']}; your provider's bill is the real figure.")
    if status.get("prices_note"):
        lines.append("⚠️ " + status["prices_note"])
    return "\n".join(lines)


def register(registry: ToolRegistry) -> None:

    def _service(ctx):
        return ctx.get("spending")

    @registry.add(
        "ai_spending",
        "This month's AI spending: what each cloud AI has cost (estimated from list prices; local models are "
        "free) and the monthly limit if one is set. 'how much have I spent on AI this month'.",
        {"type": "object", "properties": {}},
        permission="system.info",
        category="ai spending cost money limit budget bill month cloud",
    )
    async def ai_spending(ctx):
        service = _service(ctx)
        if service is None:
            return fail("AI spending isn't counted here.")
        status = await service.status()
        return ok(status, _words(status))

    def _risk(ctx, arguments):
        service = _service(ctx)
        before = service.limit() if service is not None else None
        amount = float(arguments.get("amount") or 0)
        # A first limit or a lower one protects the owner; a higher one or none lets more be spent.
        if amount > 0 and (before is None or amount <= before):
            return Risk.LOW
        return Risk.HIGH

    def _summary(arguments):
        amount = float(arguments.get("amount") or 0)
        if amount <= 0:
            return "Remove the monthly AI spending limit? Cloud AI would then be used however much it costs."
        return (f"Raise the monthly AI spending limit to ${amount:,.2f}? JARVIS would keep using the cloud AI "
                "until this month's spending reaches it.")

    @registry.add(
        "set_ai_spending_limit",
        "Set, change or remove the monthly AI spending limit, in US dollars (0 removes it). When the month's "
        "spending reaches it, JARVIS uses only the local model until the 1st. Raising or removing it asks first.",
        {"type": "object", "properties": {"amount": {"type": "number", "description": "USD a month; 0 = no limit"}},
         "required": ["amount"]},
        permission="system.control",
        risk=Risk.LOW,
        risk_for=_risk,
        confirm_summary=_summary,
        category="ai spending cost money limit budget cap month cloud",
    )
    async def set_ai_spending_limit(ctx, amount: float = 0):
        from ..spending import money

        service = _service(ctx)
        if service is None:
            return fail("AI spending isn't counted here.")
        try:
            result = await service.set_limit(float(amount) if amount and float(amount) > 0 else None)
        except (TypeError, ValueError) as exc:
            return fail(str(exc) or "That isn't an amount I can use.")
        audit = ctx.get("audit")
        if audit is not None:
            try:
                await audit.record("settings.spending_limit", "set the monthly AI spending limit",
                                   {"before": result["before"], "after": result["limit"]}, result="ok")
            except Exception:
                pass
        status = await service.status()
        if result["limit"] is None:
            return ok(status, f"There's no monthly AI spending limit now. This month so far: {money(status['spent'])}.")
        message = (f"Your monthly AI spending limit is now **{money(result['limit'])}**. This month so far: "
                   f"{money(status['spent'])}.")
        if status["over"]:
            message += f" That's already reached, so only the local model answers until {status['resets']}."
        return ok(status, message)
