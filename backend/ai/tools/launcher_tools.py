"""Opening and closing JARVIS itself (2.4): services/launcher.py.

  "open when I say wake up Jarvis", "stop listening when you're closed", "is wake up Jarvis on?"
  "open in your own window", "open in my browser"
  "close JARVIS", "shut yourself down"     -- asks first
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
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
_APP = re.compile(rf"open\s+(?:{_YOU}\s+)?in\s+(?:your|its|a|an)\s+(?:own\s+)?(?:separate\s+)?(?:app\s+)?window(?:\s+of\s+(?:your|its)\s+own)?", re.I)
_BROWSER = re.compile(rf"open\s+(?:{_YOU}\s+)?in\s+(?:my|the|a)\s+(?:normal\s+|own\s+)?browser(?:\s+again)?", re.I)
_CLOSE = re.compile(r"(?:close|quit|exit|shut\s+down|stop|turn\s+off)\s+(?:jarvis|yourself)(?:\s+(?:completely|fully|now|down|off))?"
                    r"|(?:shut|turn|switch)\s+(?:yourself|jarvis)\s+(?:down|off)(?:\s+(?:completely|fully|now))?", re.I)


def launcher_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("\u2019", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis[,:]?\s+(?!wake)", "", said, flags=re.I)
    said = re.sub(r"^(?:(?:please|can\s+you|could\s+you)\s+)+|\s+please$", "", said, flags=re.I)
    for pattern, command in ((_ON, ("wake_launch", {"action": "on"})), (_OFF, ("wake_launch", {"action": "off"})),
                             (_ASK, ("wake_launch", {"action": "status"})), (_APP, ("wake_launch", {"window": "app"})),
                             (_BROWSER, ("wake_launch", {"window": "browser"})), (_CLOSE, ("close_jarvis", {}))):
        if pattern.fullmatch(said):
            return command
    return None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "wake_launch",
        "“Wake up, Jarvis” while JARVIS is closed: a small listener on this PC opens JARVIS when it's said. Turn it on "
        "or off, say how it's doing, or choose whether JARVIS opens in the browser or in a window of its own.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["on", "off", "status"]},
            "window": {"type": "string", "enum": ["browser", "app"]},
        }},
        permission="apps.launch",
        category="wake up open launch start jarvis exe closed listen window browser",
    )
    async def wake_launch(ctx, action: str = "status", window: str = ""):
        launcher = ctx.get("launcher")
        if launcher is None:
            return fail("That isn't available here.")
        try:
            if window:
                await launcher.change(window=window)
                return ok({"window": window}, "JARVIS opens in a window of its own from now on." if window == "app"
                          else "JARVIS opens in your browser from now on.")
            if action in ("on", "off"):
                state = await launcher.change(wake_launch=action == "on")
                return ok(state, "Done. When I'm closed, say “wake up, Jarvis” and I'll open. This PC listens for that by "
                                 "itself: nothing is recorded or sent anywhere." if action == "on" else
                                 "Done. Nothing listens when I'm closed any more.")
        except ValueError as exc:
            return fail(str(exc))
        state = await launcher.status()
        if not state["wake_launch"]:
            return ok(state, "It's off: while I'm closed, nothing listens. Say “turn on wake up Jarvis” to change that.")
        if not state["listener"]["running"]:
            return ok(state, "It's on, but the listener isn't running right now. Turn it off and on again.")
        if state["listener"]["state"] == "can't listen":
            return ok(state, f"It's on, but it can't listen: {state['listener']['detail']}.")
        return ok(state, "It's on. When I'm closed, say “wake up, Jarvis” and I'll open.")

    @registry.add(
        "close_jarvis",
        "Close JARVIS itself: everything it does stops until it's opened again. Only when the owner asks for that.",
        {"type": "object", "properties": {}},
        permission="apps.close",
        risk=Risk.HIGH,
        confirm_summary=lambda a: "Close JARVIS on this PC? Reminders, timers and anything running in the background "
                                  "wait until it's opened again.",
        category="close quit exit jarvis itself shut down",
    )
    async def close_jarvis(ctx):
        launcher = ctx.get("launcher")
        if launcher is None:
            return fail("That isn't available here.")
        return ok(None, await launcher.close())
