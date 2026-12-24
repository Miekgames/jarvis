"""Opening JARVIS by voice while it's closed (2.4): services/wake_up.py.

  "open when I say wake up Jarvis", "stop listening when you're closed", "is wake up Jarvis on?"
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_PHRASE = r"(?:[\"“']?(?:wake\s+up,?\s+jarvis|jarvis,?\s+wake\s+up)[\"”']?)"
_YOU = r"(?:jarvis|you|yourself|the\s+app)"
_CLOSED = rf"(?:when|while|if|even\s+(?:when|if|while))\s+(?:{_YOU}(?:'re|\s+are|'s|\s+is)|it's)\s+(?:closed|not\s+(?:running|open)|shut|off)"
_ON = re.compile(rf"(?:(?:turn|switch)\s+on|enable|start)\s+{_PHRASE}(?:\s+{_CLOSED})?"
                 rf"|(?:open|launch|start)(?:\s+(?:up|jarvis|yourself|the\s+app))?\s+when(?:ever)?\s+i\s+say\s+{_PHRASE}"
                 rf"|(?:keep\s+)?listen(?:ing)?(?:\s+for\s+(?:me|{_PHRASE}))?\s+{_CLOSED}", re.I)
_OFF = re.compile(rf"(?:(?:turn|switch)\s+off|disable)\s+{_PHRASE}(?:\s+{_CLOSED})?"
                  rf"|(?:stop|quit|don't)\s+(?:opening|launching|starting|open|launch|start)(?:\s+(?:up|jarvis|yourself))?\s+when(?:ever)?\s+i\s+say\s+{_PHRASE}"
                  rf"|(?:stop|don't)\s+listen(?:ing)?(?:\s+for\s+(?:me|{_PHRASE}))?\s+{_CLOSED}", re.I)
_ASK = re.compile(rf"(?:is|does)\s+{_PHRASE}\s+(?:on|off|working|work|turned\s+on)(?:\s+{_CLOSED})?"
                  rf"|(?:do|can|will)\s+you\s+(?:listen|hear\s+me|open)\s+{_CLOSED}", re.I)


def wake_up_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("\u2019", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis[,:]?\s+(?!wake)", "", said, flags=re.I)
    said = re.sub(r"^(?:(?:please|can\s+you|could\s+you)\s+)+|\s+please$", "", said, flags=re.I)
    for pattern, action in ((_ON, "on"), (_OFF, "off"), (_ASK, "status")):
        if pattern.fullmatch(said):
            return "wake_launch", {"action": action}
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "wake_launch",
        "“Wake up, Jarvis” while JARVIS is closed: a small listener on this PC opens JARVIS in the browser when it's "
        "said. Turn it on or off, or say how it's doing.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["on", "off", "status", "claps_on",
                                                                             "claps_off"],
                                                     "description": "claps_on: open only after two claps first"}}},
        permission="apps.launch",
        category="wake up open launch start jarvis closed listen browser",
    )
    async def wake_launch(ctx, action: str = "status"):
        service = ctx.get("wake_up")
        if service is None:
            return fail("That isn't available here.")
        if action in ("claps_on", "claps_off"):            # 3.0 (82): "clap clap, wake up, Jarvis"
            state = await service.set_clap_only(action == "claps_on")
            if action == "claps_off":
                return ok(state, "Done: “wake up, Jarvis” opens me without the claps now.")
            said = "Done: I'll open only when two claps come first, then “wake up, Jarvis”."
            if not state.get("wake_launch"):
                said += " Waking me while I'm closed is off, though: say “turn on wake up Jarvis” for it to work."
            return ok(state, said)
        if action in ("on", "off"):
            try:
                state = await service.change(action == "on")
            except ValueError as exc:
                return fail(str(exc))
            return ok(state, "Done. When I'm closed, say “wake up, Jarvis” and I'll open in your browser. This PC listens "
                             "for that by itself: nothing is recorded or sent anywhere." if action == "on" else
                             "Done. Nothing listens when I'm closed any more.")
        state = await service.status()
        if not state["wake_launch"]:
            return ok(state, "It's off: while I'm closed, nothing listens. Say “turn on wake up Jarvis” to change that.")
        if not state["listener"]["running"]:
            return ok(state, "It's on, but the listener isn't running right now. Turn it off and on again.")
        if state["listener"]["state"] == "can't listen":
            return ok(state, f"It's on, but it can't listen: {state['listener']['detail']}.")
        return ok(state, "It's on. When I'm closed, say “wake up, Jarvis” and I'll open in your browser.")
