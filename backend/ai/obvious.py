"""No obvious questions (3.0, idea 54): "JARVIS won't ask about things it already knows or that are plain to see".

A small local model asks "what city are you in?" for the weather, "what's your name?" when it was told, or "what
are you working on?" with the work open in front of it. It asks because the answer isn't in front of *it*. So:

* **The rule**, in both system prompts (OBVIOUS): don't ask what you already know or can see -- what you remember
  about them, this conversation, the facts below, what's on screen or in view -- use it; ask only what really isn't
  known, once and briefly.
* **The facts it was missing**, in the prompt's "Current facts" (known_lines): where home is, which is what "the
  weather" and "near me" mean. (What they're called is already the prompt's first line; what's in view of the
  camera and what's next on the calendar are already facts there.) Left out in show mode, like the rest of what's
  theirs.
"""
from __future__ import annotations

from typing import Any, List

OBVIOUS = ("- Don't ask what you already know or can plainly see: what you remember about them, what was said in "
           "this conversation, the facts below, and what's on their screen or in view of the camera. Use it. Ask only "
           "about what really isn't known, and then just once, briefly.")


async def known_lines(settings_store: Any) -> List[str]:
    """Facts about the owner the model would otherwise ask for."""
    lines: List[str] = []
    try:
        stored = await settings_store.get("weather_location", None) if settings_store is not None else None
    except Exception:
        stored = None
    if isinstance(stored, dict):
        from ..services.weather import place_name

        home = place_name(stored)
    else:
        home = str(stored or "").strip()
    if home:
        lines.append(f"- Home: {home} (what “the weather”, “near me” and “around here” mean unless they name a place)")
    return lines
