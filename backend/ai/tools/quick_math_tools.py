"""Quick math and conversions by voice (3.0, the owner's list 79): services/quick_math.py works them out. Unit and
currency questions go straight to the converters that were already here (convert_units, convert_currency), so
they're answered at once instead of waiting for the AI."""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

from ...services import quick_math
from .registry import ToolRegistry, fail, ok


def quick_math_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    found = quick_math.conversion(message)
    if found is not None:
        return found
    if quick_math.answer(message) is not None:
        return "quick_math", {"question": message}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "quick_math",
        "Work out a square or cube root, a number squared or cubed, a tip, a discount ('30% off 80'), or half, a "
        "third or double of a number, exactly. 'what's the square root of 144', '20% tip on 45'.",
        {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
        category="math calculate square root cube tip discount percent off half double quick",
    )
    async def quick_math_tool(ctx, question: str):
        found = quick_math.answer(question)
        if found is None:
            return fail("I couldn't work that one out. Say it as a sum, like “17 times 23”.")
        return ok(found, found["answer"])
