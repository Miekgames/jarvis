"""Getting something done in another app: look, decide, act, check -- again until it's done.

"In the test pad, put Ada in the Name box and press Say hello", "in Calculator
work out 12 times 7". One click or one line of typing is `app_click` /
`app_type`; a job of several steps is this loop:

  observe  read the window through Windows UI Automation (its buttons, fields, text)
  plan     the model picks ONE next step from what is really on screen
  act      that step runs through the ordinary app tools -- so every permission,
           every "this sends/deletes/buys, ask first", the password-field refusal
           and the audit log apply exactly as they do when asked directly
  verify   the window is read again; a step that changed nothing is said to have
           changed nothing, and the model sees that before choosing again

It stops when the model says the goal is met (and the window it last read is
what's reported, not the model's word for it), when it's stuck, after two
failures in a row, or after MAX_STEPS. The reply lists every step and whether
the window changed, so "done" is never just claimed.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

from .app_tools import _window, apps_of
from .registry import ToolRegistry, fail, ok

logger = logging.getLogger("jarvis.operate")

MAX_STEPS = 10
_NOT_APPROVED = re.compile(r"didn'?t approve|did not approve|not approved|timed out", re.I)

PLAN_SYSTEM = ("You operate a Windows app for the owner one step at a time, using only the buttons and fields "
               "the window really has. Reply with JSON only.")
PLAN_PROMPT = """Goal: {goal}

The {title} window shows now:
{view}

Steps taken so far:
{history}

What is the ONE next step? Reply with one of these JSON objects:
{{"do": "type", "text": "<text to type>", "field": "<a field's name from Fields>", "replace": true, "expect": "<what should change>"}}
{{"do": "click", "target": "<a name from Can press>", "expect": "<what should change>"}}
{{"do": "keys", "keys": "<like ctrl+s or enter>", "expect": "<what should change>"}}
{{"do": "done", "proof": "<what the window above shows that means the goal is met>"}}
{{"do": "stuck", "why": "<what is missing>"}}
Use only names that appear above. Say done only if the window above ALREADY shows the goal is met."""


CHECK_PROMPT = """Goal: {goal}

Steps taken so far:
{history}

The {title} window shows now:
{view}

Has EVERY part of the goal been done? Judge from the steps taken and what the window shows. Reply with JSON:
{{"met": true, "proof": "<what in the window shows it>"}} or {{"met": false, "missing": "<what is still to do>"}}"""


def _view(seen: Dict[str, Any], limit: int = 1400) -> str:
    lines = []
    if seen.get("fields"):
        lines.append("Fields: " + "; ".join(
            f"{f['field']} = “{f['value'][:80]}”" if f.get("value") else f"{f['field']} (empty)"
            for f in seen["fields"][:12]))
    if seen.get("can_press"):
        lines.append("Can press: " + ", ".join(seen["can_press"][:30]))
    if seen.get("text"):
        lines.append("Text: " + " · ".join(t[:100] for t in seen["text"][:30]))
    return ("\n".join(lines) or "(no controls Windows can see)")[:limit]


def _reply_json(text: str) -> Optional[Dict[str, Any]]:
    from ..understand import _reply_json as parse

    found = parse(text)
    return found if isinstance(found, dict) else None


def _same(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
    return all(str(a.get(key) or "") == str(b.get(key) or "") for key in ("do", "target", "text", "field", "keys"))


def _presses_left(goal: str, seen: Dict[str, Any], steps: List[Dict[str, Any]]) -> List[str]:
    """Buttons the goal says to press that no step has pressed yet. The model's
    "met" can't be trusted alone: it called "put Ada in, press Say hello" done
    once Ada was typed."""
    import re

    pressed = {str(s.get("target") or "").lower() for s in steps if s.get("do") == "click" and s.get("ok")}
    left = []
    for item in seen.get("can_press") or []:
        name = re.sub(r"\s*\((?:button|link|menu item|tab|check ?box|item)\)$", "", str(item)).strip()
        if len(name) < 2 or name.lower() in pressed:
            continue
        if re.search(r"\b(?:press|click|hit|tap|choose|select)\s+(?:on\s+)?(?:the\s+)?[\"“']?" + re.escape(name) + r"\b",
                     goal, re.I):
            left.append(name)
    return left


async def _goal_met(orchestrator, goal: str, title: str, seen: Dict[str, Any], steps: List[Dict[str, Any]]):
    """(met, the window's own words that show it)."""
    if _presses_left(goal, seen, steps):
        return False, ""
    history = "\n".join(_step_line(n, s) for n, s in enumerate(steps, 1)) or "(none)"
    try:
        answer = await orchestrator.ask(CHECK_PROMPT.format(goal=goal, title=title, view=_view(seen), history=history),
                                        PLAN_SYSTEM, purpose="conversation", max_tokens=100, temperature=0.0)
    except Exception:
        return False, ""
    found = _reply_json(answer) or {}
    met = found.get("met") is True or str(found.get("met")).lower() == "true"
    return met, str(found.get("proof") or "")


def _step_line(n: int, step: Dict[str, Any]) -> str:
    what = {"type": lambda s: f"typed “{s.get('text', '')[:60]}”" + (f" into {s['field']}" if s.get("field") else ""),
            "click": lambda s: f"pressed “{s.get('target', '')}”",
            "keys": lambda s: f"pressed {s.get('keys', '')}"}.get(step.get("do"), lambda s: str(s.get("do")))(step)
    if not step.get("ok"):
        return f"{n}. {what} — didn't work: {step.get('result', '')[:160]}"
    return f"{n}. {what} — " + ("the window changed" if step.get("changed") else "nothing visibly changed")


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "use_app",
        "Do a job of several steps in another app's window by looking, acting and checking until it's "
        "done: 'in the test pad, put Ada in the Name box and press Say hello', 'in Calculator work out 12 "
        "times 7'. Each click, keypress or line of typing goes through the usual app permissions; anything "
        "that sends, deletes, buys or confirms asks first. For a single click or line, app_click or "
        "app_type is enough.",
        {"type": "object", "properties": {
            "app": {"type": "string", "description": "The app or window title, e.g. 'notepad', 'calculator'"},
            "goal": {"type": "string", "description": "What should be true when it's done, in the owner's words"},
        }, "required": ["app", "goal"]},
        permission="apps.control",
        category="app use operate do task steps window control automate fill form several",
        timeout=420.0,
    )
    async def use_app(ctx, app: str, goal: str):
        orchestrator = ctx.get("orchestrator")
        if orchestrator is None or getattr(orchestrator, "registry", None) is None:
            return fail("Using apps step by step needs the AI core, which isn't available here.")
        window, problem = await _window(ctx, app)
        if problem:
            return problem
        apps = apps_of(ctx)
        conversation_id = ctx.get("conversation_id")
        steps: List[Dict[str, Any]] = []
        failures_in_a_row = 0
        seen = await apps.read(window)
        outcome, proof = "limit", ""

        for _ in range(MAX_STEPS):
            # -- plan: one step, from what's really there ---------------------------------
            history = "\n".join(_step_line(n, s) for n, s in enumerate(steps, 1)) or "(none yet)"
            prompt = PLAN_PROMPT.format(goal=goal, title=window.title, view=_view(seen), history=history)
            try:
                answer = await orchestrator.ask(prompt, PLAN_SYSTEM, purpose="conversation", max_tokens=160,
                                                temperature=0.0)
            except Exception as exc:
                outcome, proof = "stuck", f"the model couldn't plan the next step ({type(exc).__name__})"
                break
            step = _reply_json(answer) or {}
            do = str(step.get("do") or "").lower()
            if do == "done":
                outcome, proof = "done", str(step.get("proof") or "")
                break
            if do == "stuck" or do not in ("type", "click", "keys"):
                outcome, proof = "stuck", str(step.get("why") or "it couldn't tell what to do next")
                break

            # -- act: through the ordinary tools, with their checks ------------------------
            if do == "type":
                tool, arguments = "app_type", {"app": app, "text": str(step.get("text") or ""),
                                               "field": str(step.get("field") or ""),
                                               "replace": bool(step.get("replace", True))}
            elif do == "click":
                tool, arguments = "app_click", {"app": app, "target": str(step.get("target") or "")}
            else:
                tool, arguments = "app_keys", {"app": app, "keys": str(step.get("keys") or "")}
            result = await orchestrator.registry.dispatch(tool, arguments, conversation_id=conversation_id)
            step.update(ok=result.ok, result=result.message or "")
            logger.info("use_app %s: %s %s -> %s", app, tool, json.dumps(arguments)[:120],
                        "ok" if result.ok else (result.message or "failed")[:120])

            # -- verify: read the window again --------------------------------------------
            before = _view(seen)
            again, _ = await _window(ctx, app)
            if again is None:
                step["changed"] = True
                steps.append(step)
                outcome, proof = "closed", "the window closed"
                break
            window = again
            seen = await apps.read(window)
            step["changed"] = _view(seen) != before
            repeated = bool(steps) and _same(steps[-1], step) and not step["changed"]
            steps.append(step)
            failures_in_a_row = 0 if result.ok else failures_in_a_row + 1
            if not result.ok and _NOT_APPROVED.search(result.message or ""):
                # Asked first and not approved (or nobody answered): never asked again.
                outcome, proof = "stuck", "that step needed your approval and didn't get it"
                break
            if failures_in_a_row >= 2:
                outcome, proof = "stuck", "two steps in a row didn't work"
                break
            if repeated:
                # Nothing left it could think of but what it already did: maybe
                # finished, maybe not. Said as exactly that (the repeat is listed:
                # it really happened).
                outcome, proof = "unsure", ""
                break
            # Done yet? Asked on its own -- a small model answers "is it met?"
            # far better than it remembers to say "done" while planning.
            if result.ok and step["changed"]:
                met, shown = await _goal_met(orchestrator, goal, window.title, seen, steps)
                if met:
                    outcome, proof = "done", shown
                    break

        lines = [_step_line(n, s) for n, s in enumerate(steps, 1)]
        now = _view(seen, 600)
        data = {"app": window.title, "goal": goal, "outcome": outcome, "steps": steps, "window_now": now}
        if outcome == "done":
            said = f"Done in {window.title}" + (f": {proof}" if proof else ".")
        elif outcome == "closed":
            said = f"The {app} window closed after the last step, so I can't check the result."
        elif outcome == "limit":
            said = f"I stopped after {MAX_STEPS} steps without the goal being met in {window.title}."
        elif outcome == "unsure":
            said = (f"I did these steps in {window.title}, and the only next step I could see was one I'd "
                    "already done -- so it may be finished, but I can't confirm it. Check it's what you wanted:")
        else:
            said = f"I couldn't finish in {window.title}: {proof}."
        report = said + ("\n" + "\n".join(lines) if lines else "") + f"\nThe window now shows: {now}"
        if outcome in ("done", "unsure"):
            return ok(data, report)
        return fail(report)
