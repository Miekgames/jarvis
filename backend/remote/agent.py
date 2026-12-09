"""Doing a job on the real desktop: look, decide one step, act with the real mouse and keyboard, check.

"Open Notepad, write a shopping list and save it on the desktop", "in Spotify,
search for lo-fi beats and play the first one". Across apps, with the real
pointer -- not JARVIS's own browser, not a hidden desktop.

  observe  the window in front, read through Windows UI Automation: every
           button, field and item it has, numbered, with where it is on screen
           -- plus the other open windows, and, when an app shows Windows
           nothing (games, custom-drawn apps), what the local vision model
           sees in a screenshot. Nothing leaves the PC.
  decide   the local model picks ONE step: open an app, switch window, click
           element 3, type, press keys, scroll, wait -- or done / stuck / ask.
  act      through the pc_* tools, so every click and keypress passes the
           Security Guardian (money and secret rules, its AI) and the
           control engine (stopped? paused because the owner moved the mouse?)
  check    read again: what changed, did a dialog or an error appear, and --
           asked on its own -- is the goal met yet?

It reports every step as it goes, to the screen, the phone and Discord.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import truncate
from .engine import Stopped

logger = logging.getLogger("jarvis.remote.agent")

MAX_STEPS = 15
_DIALOG = re.compile(r"\b(?:error|warning|failed|problem|not responding|save as|save changes|are you sure|"
                     r"confirm|alert|exception|denied|unable)\b", re.I)

SYSTEM = ("You operate the owner's Windows PC one step at a time for a task they asked for, using only what is "
          "really on screen. Reply with JSON only.")
PLAN = """Task: {goal}

Open windows: {windows}
In front: {front}
{vision}Its elements (number: kind "name" = value):
{elements}

Steps taken so far:
{history}

What is the ONE next step? Reply with one of:
{{"do": "open", "app": "<app name>"}}
{{"do": "switch", "window": "<words from a window title>"}}
{{"do": "click", "n": <element number>}}
{{"do": "double_click", "n": <element number>}}
{{"do": "type", "text": "<text>", "n": <element number to click first, or 0>}}
{{"do": "keys", "keys": "<like ctrl+s or enter>"}}
{{"do": "scroll", "direction": "up|down", "amount": 3}}
{{"do": "wait", "seconds": 2}}
{{"do": "done", "proof": "<what on screen shows the task is finished>"}}
{{"do": "stuck", "why": "<what is missing>"}}
{{"do": "ask", "question": "<what only the owner can answer>"}}
Use only element numbers listed above. Say done only if the screen above ALREADY shows the task is finished."""
CHECK = """Task: {goal}

Steps taken:
{history}

Now in front: {front}
{vision}Its elements:
{elements}

Is EVERY part of the task finished? Judge from the steps and what is on screen. Reply with JSON:
{{"met": true, "proof": "<what shows it>"}} or {{"met": false, "missing": "<what is still to do>"}}"""


def _reply_json(text: str) -> Dict[str, Any]:
    from ..ai.understand import _reply_json as parse

    found = parse(text)
    return found if isinstance(found, dict) else {}


class DesktopAgent:
    def __init__(self, engine, apps_ui, registry, ask, vision=None, conversation_id: Optional[str] = None):
        self.engine, self.apps, self.registry, self.ask = engine, apps_ui, registry, ask
        self.vision = vision
        self.conversation_id = conversation_id
        self.steps: List[Dict[str, Any]] = []

    # -- observe -----------------------------------------------------------------------------
    async def observe(self, look: bool = False) -> Dict[str, Any]:
        from ..systemmon.uia import CLICKABLE, CONTROL_NAMES, TEXTUAL, TYPEABLE

        windows = await self.apps.windows()
        front = await self.apps.foreground()
        elements: List[Dict[str, Any]] = []
        if front is not None:
            try:
                controls = await self.apps._run(self.apps._controls, front)
            except Exception:
                controls = []
            for control in controls:
                left, top, right, bottom = (int(v) for v in control.rect)
                if right - left < 3 or bottom - top < 3 or not (control.name or control.value):
                    continue
                if control.kind not in CLICKABLE | TYPEABLE | TEXTUAL:
                    continue
                elements.append({"n": len(elements) + 1, "kind": CONTROL_NAMES.get(control.kind, "control"),
                                 "name": control.name[:60], "value": "" if control.password else control.value[:60],
                                 "password": control.password, "enabled": control.enabled,
                                 "center": ((left + right) // 2, (top + bottom) // 2)})
                if len(elements) >= 45:
                    break
        seen = ""
        if self.vision is not None and (look or len(elements) < 3):
            seen = await self._look()
        return {"front": f"{front.title} ({front.process})" if front else "(nothing)",
                "front_title": front.title if front else "", "handle": front.handle if front else 0,
                "windows": [f"{w.title} ({w.process})" for w in windows[:14]], "elements": elements, "vision": seen}

    async def _look(self) -> str:
        try:
            shot = await self.engine.shot(max_edge=1280)
            answer = await asyncio.wait_for(self.vision._ask_image(
                [__import__("pathlib").Path(shot["path"])],
                "Describe this Windows desktop screenshot briefly: which app is in front, what it shows, any "
                "dialog, error or popup, and the main buttons and fields with roughly where they are.", "vision"), 45)
            return truncate(answer, 900)
        except Exception as exc:
            logger.info("couldn't look at the screen: %s", exc)
            return ""

    @staticmethod
    def _shown(seen: Dict[str, Any]) -> Tuple[str, str]:
        lines = []
        for e in seen["elements"]:
            value = " = (password)" if e["password"] else (f" = “{e['value']}”" if e["value"] else "")
            lines.append(f"{e['n']}: {e['kind']} “{e['name']}”{value}{'' if e['enabled'] else ' (greyed out)'}")
        vision = f"What the screen looks like: {seen['vision']}\n" if seen["vision"] else ""
        return "\n".join(lines) or "(Windows shows no elements for this window)", vision

    def _history(self) -> str:
        return "\n".join(f"{n}. {s['said']} — " + ("done" if s.get("ok") else f"didn't work: {s.get('result', '')[:120]}")
                         + (", the screen changed" if s.get("changed") else ", nothing changed")
                         for n, s in enumerate(self.steps, 1)) or "(none yet)"

    # -- the loop ----------------------------------------------------------------------------
    async def run(self, goal: str) -> Dict[str, Any]:
        outcome, proof = "limit", ""
        failures = 0
        seen = await self.observe()
        for _ in range(MAX_STEPS):
            elements, vision = self._shown(seen)
            try:
                answer = await self.ask(PLAN.format(goal=goal, windows="; ".join(seen["windows"]), front=seen["front"],
                                                    vision=vision, elements=elements, history=self._history()), SYSTEM)
            except Exception as exc:
                outcome, proof = "stuck", f"the model couldn't plan the next step ({type(exc).__name__})"
                break
            step = _reply_json(answer)
            do = str(step.get("do") or "").lower()
            if do == "done":
                met, shown = await self._goal_met(goal, seen)
                if met:
                    outcome, proof = "done", shown or str(step.get("proof") or "")
                    break
                step = {"do": "wait", "seconds": 1}
                do = "wait"
            if do in ("stuck", "ask") or do not in ("open", "switch", "click", "double_click", "type", "keys",
                                                     "scroll", "wait"):
                outcome = "ask" if do == "ask" else "stuck"
                proof = str(step.get("question") or step.get("why") or "it couldn't tell what to do next")
                break
            before = self._signature(seen)
            try:
                ok, said, result = await self._act(step, seen)
            except Stopped as stopped:
                outcome, proof = "stopped", str(stopped)
                break
            await asyncio.sleep(0.6 if do != "wait" else 0)
            seen = await self.observe()
            changed = self._signature(seen) != before
            record = {"said": said, "ok": ok, "result": result, "changed": changed, "do": do}
            repeated = bool(self.steps) and self.steps[-1]["said"] == said and not changed
            self.steps.append(record)
            if seen["front_title"] and _DIALOG.search(seen["front_title"]) and changed:
                self.engine.note(f"a window appeared: {seen['front_title']}")
            failures = 0 if ok else failures + 1
            if failures >= 2:
                outcome, proof = "stuck", "two steps in a row didn't work"
                break
            if not ok and re.search(r"approv|timed out|blocked", result, re.I):
                outcome, proof = "stuck", result
                break
            if repeated:
                outcome, proof = "unsure", ""
                break
            if ok and changed:
                met, shown = await self._goal_met(goal, seen)
                if met:
                    outcome, proof = "done", shown
                    break
        shot = None
        try:
            shot = await self.engine.shot(max_edge=1280)
        except Exception:
            pass
        return {"outcome": outcome, "proof": proof, "steps": self.steps, "front": seen["front"], "shot": shot}

    @staticmethod
    def _signature(seen: Dict[str, Any]) -> str:
        return seen["front"] + "|" + "|".join(f"{e['name']}={e['value']}" for e in seen["elements"])

    async def _goal_met(self, goal: str, seen: Dict[str, Any]) -> Tuple[bool, str]:
        elements, vision = self._shown(seen)
        try:
            answer = await self.ask(CHECK.format(goal=goal, history=self._history(), front=seen["front"],
                                                 vision=vision, elements=elements), SYSTEM)
        except Exception:
            return False, ""
        found = _reply_json(answer)
        met = found.get("met") is True or str(found.get("met")).lower() == "true"
        return met, str(found.get("proof") or "")

    async def _act(self, step: Dict[str, Any], seen: Dict[str, Any]) -> Tuple[bool, str, str]:
        """One step through the tools (Guardian, permissions, engine): (worked, what it was, result)."""
        do = str(step.get("do")).lower()
        by_number = {e["n"]: e for e in seen["elements"]}

        async def run(tool: str, arguments: Dict[str, Any]) -> Tuple[bool, str]:
            result = await self.registry.dispatch(tool, arguments, conversation_id=self.conversation_id)
            if not result.ok and "isn't in control" in (result.message or ""):
                raise Stopped(result.message)
            if not result.ok and self.engine.state == "stopping":
                raise Stopped(self.engine.pause_reason or "stopped")
            return result.ok, result.message or ""

        if do == "open":
            app = str(step.get("app") or "")
            ok, result = await run("launch_app", {"name": app})
            if ok:
                self.engine.note(f"opened {app}")
            return ok, f"opened {app}", result
        if do == "switch":
            wanted = str(step.get("window") or "")
            ok, result = await run("pc_window", {"app": wanted, "action": "focus"})
            return ok, f"switched to {wanted}", result
        if do in ("click", "double_click", "type"):
            number = int(step.get("n") or 0)
            element = by_number.get(number)
            if do != "type" and element is None:
                return False, f"clicked element {number}", f"there's no element {number} on screen"
            if element is not None:
                if element.get("password") and do == "type":
                    return False, "typed into a password field", "JARVIS never types into password fields"
                x, y = element["center"]
                ok, result = await run("pc_click", {"x": x, "y": y, "double": do == "double_click",
                                                    "target": element["name"]})
                if do != "type" or not ok:
                    return ok, f"{'double-' if do == 'double_click' else ''}clicked “{element['name']}”", result
            text = str(step.get("text") or "")
            ok, result = await run("pc_type", {"text": text})
            return ok, f"typed “{truncate(text, 50)}”" + (f" into “{element['name']}”" if element else ""), result
        if do == "keys":
            keys = str(step.get("keys") or "")
            ok, result = await run("pc_keys", {"keys": keys})
            return ok, f"pressed {keys}", result
        if do == "scroll":
            direction = str(step.get("direction") or "down")
            ok, result = await run("pc_scroll", {"direction": direction, "amount": int(step.get("amount") or 3)})
            return ok, f"scrolled {direction}", result
        seconds = max(0.5, min(float(step.get("seconds") or 1), 10))
        await self.engine.checkpoint()
        await asyncio.sleep(seconds)
        return True, f"waited {seconds:g}s", ""


def report(goal: str, result: Dict[str, Any]) -> str:
    lines = []
    for n, step in enumerate(result["steps"], 1):
        lines.append(f"{n}. {step['said']} — " + ("✓" if step["ok"] else f"didn't work: {truncate(step['result'], 120)}"))
    outcome = result["outcome"]
    head = {"done": f"Done: {result['proof']}" if result["proof"] else "Done.",
            "stopped": f"Stopped: {result['proof']}.",
            "ask": f"I need you for this: {result['proof']}",
            "unsure": "I did these steps, and the only next step I could see was one I'd already done, so it may be "
                      "finished, but I can't confirm it. Check it's what you wanted:",
            "limit": f"I stopped after {MAX_STEPS} steps without finishing.",
            }.get(outcome, f"I couldn't finish: {result['proof']}.")
    return head + ("\n" + "\n".join(lines) if lines else "") + f"\nIn front now: {result['front']}"
