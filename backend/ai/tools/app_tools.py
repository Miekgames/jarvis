"""Using other apps: read a window, click, type, press keys, copy between apps.

"What windows are open?", "what's in my Notepad window?", "click Save in
Notepad", "type hello there into Notepad", "press ctrl+s in Notepad",
"copy the selection from Chrome into Word". Works through Windows UI
Automation (see systemmon/uia.py), so it reaches the apps that expose their
controls -- most of them -- and says plainly when one doesn't.

Clicking anything that sends, deletes, buys, posts or confirms asks first;
so does typing into a terminal. Password fields are refused outright.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from ...systemmon.uia import RISKY_KEYS, parse_keys, risky_target
from .registry import ToolRegistry, fail, ok

_APP = r"(?:(?:my|the)\s+)?(?P<app>[\w .&'()+#-]{2,60}?)(?:\s+(?:window|app))?"
_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    ("windows", re.compile(r"what\s+(?:windows|apps|programs)\s+(?:are|do\s+i\s+have)\s+open|"
                           r"(?:list|show)\s+(?:me\s+)?(?:my\s+|the\s+)?open\s+(?:windows|apps)", re.I)),
    ("read", re.compile(r"(?:what'?s|what\s+is)\s+(?:in|on)\s+" + _APP + r"|read\s+(?:me\s+)?(?:what'?s\s+in\s+)?"
                        r"(?:my|the)\s+(?P<app2>[\w .&'()+#-]{2,60}?)\s+(?:window|app)", re.I)),
    ("keys", re.compile(r"(?:press|hit)\s+(?P<keys>(?:ctrl|control|alt|shift|win|windows)(?:\s*\+\s*\w+)+|enter|escape|"
                        r"esc|tab|f\d{1,2}|delete|backspace)\s+(?:in|on)\s+" + _APP, re.I)),
    ("click", re.compile(r"(?:click|press|tap|hit|select|choose)\s+(?:on\s+)?(?:the\s+)?[\"“']?(?P<target>.+?)[\"”']?"
                         r"(?:\s+(?:button|link|tab|menu|item|option))?\s+(?:in|on)\s+" + _APP, re.I)),
    ("type_field", re.compile(r"(?:type|write|enter|put)\s+[\"“']?(?P<text>.+?)[\"”']?\s+(?:into|in)\s+(?:the\s+)?"
                              r"(?P<field>[\w .'-]{2,40}?)\s+(?:field|box)\s+(?:in|of|on)\s+" + _APP, re.I)),
    ("type", re.compile(r"(?:type|write)\s+[\"“']?(?P<text>.+?)[\"”']?\s+(?:into|in)\s+" + _APP, re.I)),
    ("copy", re.compile(r"copy\s+(?P<what>.+?)\s+from\s+(?:my\s+|the\s+)?(?P<source>[\w .&'()+#-]{2,60}?)"
                        r"(?:\s+window)?\s+(?:into|to|over\s+to)\s+(?:my\s+|the\s+)?(?P<target_app>[\w .&'()+#-]{2,60}?)"
                        r"(?:\s+window)?", re.I)),
]


def app_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(tool, arguments) for a plainly worded request to use another app."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = {k: (v or "").strip() for k, v in m.groupdict().items()}
        app = g.get("app") or g.get("app2") or ""
        if action == "windows":
            return "app_windows", {}
        if action == "read":
            return "app_read", {"app": app}
        if action == "click":
            return "app_click", {"app": app, "target": g["target"]}
        if action == "keys":
            return "app_keys", {"app": app, "keys": g["keys"]}
        if action == "type_field":
            return "app_type", {"app": app, "text": g["text"], "field": g["field"]}
        if action == "type":
            return "app_type", {"app": app, "text": g["text"]}
        if action == "copy":
            return "app_copy_between", {"from_app": g["source"], "to_app": g["target_app"],
                                        "what": g["what"]}
    return None


def apps_of(ctx):
    return ctx.get("apps_ui")


async def ask_owner(ctx, tool: str, summary: str, risk: str = Risk.HIGH) -> bool:
    """A yes from the owner for this one step (used where the risk depends on
    what's on screen, which the tool only knows once it has looked)."""
    confirmations = ctx.get("confirmations")
    if confirmations is None:
        return False
    from .registry import _request_source

    return await confirmations.request(tool=tool, summary=summary, risk=risk,
                                       conversation_id=ctx.get("conversation_id"),
                                       task_id=ctx.get("task_id"), source=_request_source())


async def _record(ctx, event: str, subject: str, detail: Dict[str, Any]) -> None:
    audit = ctx.get("audit")
    if audit is not None:
        try:
            await audit.record(event, subject=subject, detail=detail)
        except Exception:
            pass


async def _window(ctx, app: str):
    apps = apps_of(ctx)
    if apps is None:
        return None, fail("Using other apps isn't available here.")
    ready = apps.available()
    if not ready["ok"]:
        return None, fail(ready["reason"])
    window = await apps.find_window(app)
    if window is None:
        names = sorted({w.process for w in await apps.windows() if w.process})[:12]
        return None, fail(f"There's no {app} window open." + (f" Open now: {', '.join(names)}." if names else ""))
    return window, None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "app_windows",
        "List the windows open on the owner's PC, with their apps: 'what windows are open?'.",
        {"type": "object", "properties": {}},
        permission="apps.read",
        category="app apps window windows open programs running desktop",
    )
    async def app_windows(ctx):
        apps = apps_of(ctx)
        if apps is None or not apps.available()["ok"]:
            return fail("Using other apps isn't available here.")
        windows = await apps.windows()
        if not windows:
            return ok({"windows": []}, "No app windows are open.")
        rows = [f"- **{w.process or 'app'}**: {w.title}" for w in windows[:30]]
        return ok({"windows": [w.describe() for w in windows]}, "Open windows:\n" + "\n".join(rows))

    @registry.add(
        "app_read",
        "Read what's in another app's window: its buttons, fields (with what's typed in them) and "
        "text. 'what's in my Notepad window?', 'read the Spotify window'. Password fields are never read.",
        {"type": "object", "properties": {
            "app": {"type": "string", "description": "The app or window title, e.g. 'notepad', 'excel'"},
        }, "required": ["app"]},
        permission="apps.read",
        category="app window read see what's in screen text buttons fields",
    )
    async def app_read(ctx, app: str):
        window, problem = await _window(ctx, app)
        if problem:
            return problem
        seen = await apps_of(ctx).read(window)
        lines = [f"**{window.title}** ({window.process})"]
        if seen["fields"]:
            lines.append("Fields: " + "; ".join(
                f"{f['field']} = “{f['value'][:120]}”" if f["value"] else f"{f['field']} (empty)"
                for f in seen["fields"][:8]))
        if seen["can_press"]:
            lines.append("Can press: " + ", ".join(seen["can_press"][:25]))
        if seen["text"]:
            lines.append("Text: " + " · ".join(seen["text"][:25]))
        if len(lines) == 1:
            lines.append("It doesn't show its controls to Windows (games and some custom-drawn apps "
                         "don't), so I can't read it. A screenshot would: say “what am I looking at?”.")
        return ok(seen, "\n".join(lines))

    @registry.add(
        "app_click",
        "Press a button, menu item, tab, link or checkbox in another app's window, found by its "
        "name: 'click Save in Notepad', 'press Play in Spotify'. Anything that sends, deletes, buys, "
        "posts or confirms asks the owner first.",
        {"type": "object", "properties": {
            "app": {"type": "string"},
            "target": {"type": "string", "description": "The button or item's name as shown"},
        }, "required": ["app", "target"]},
        permission="apps.control",
        category="app click press button menu tab item select window control use",
    )
    async def app_click(ctx, app: str, target: str):
        window, problem = await _window(ctx, app)
        if problem:
            return problem
        apps = apps_of(ctx)
        from ...systemmon.uia import CLICKABLE

        control = await apps._run(apps._find, window, target, CLICKABLE)
        if control is None:
            seen = await apps.read(window)
            choices = ", ".join(seen["can_press"][:15])
            return fail(f"There's nothing called “{target}” in {window.title}."
                        + (f" It has: {choices}." if choices else ""))
        if not control.enabled:
            return fail(f"“{control.label()}” is greyed out in {window.title} right now.")
        if risky_target(control.label()) or risky_target(target):
            if not await ask_owner(ctx, "app_click", f"Press “{control.label()}” in {window.title}"):
                return fail("You didn't approve it, so I didn't press it.")
        how = await apps._run(apps._press, window, control)
        await _record(ctx, "app.click", window.title, {"pressed": control.label(), "app": window.process})
        return ok({"pressed": control.label(), "how": how, **window.describe()},
                  f"Pressed “{control.label()}” in {window.title}.")

    @registry.add(
        "app_type",
        "Type text into another app: into the field named, or its main text area. 'type hello there "
        "into Notepad', 'type Sam in the Name field in the sign-up form'. Never types passwords.",
        {"type": "object", "properties": {
            "app": {"type": "string"},
            "text": {"type": "string"},
            "field": {"type": "string", "description": "The field's name, if not the main text area"},
            "replace": {"type": "boolean", "description": "Replace what's there instead of adding to it"},
            "press_enter": {"type": "boolean"},
        }, "required": ["app", "text"]},
        permission="apps.control",
        category="app type write enter text field input box window control use",
    )
    async def app_type(ctx, app: str, text: str, field: str = "", replace: bool = False,
                       press_enter: bool = False):
        window, problem = await _window(ctx, app)
        if problem:
            return problem
        apps = apps_of(ctx)
        if apps.is_terminal(window):
            # Typed into a terminal, words become commands.
            if not await ask_owner(ctx, "app_type", f"Type into the terminal {window.title}: “{text[:200]}”"
                                   + (" and press Enter" if press_enter else ""), risk=Risk.CRITICAL):
                return fail("You didn't approve it, so I didn't type it.")
        try:
            done = await apps.type_text(window, text, field, replace)
            if press_enter:
                await apps.keys(window, ["enter"])
        except PermissionError as exc:
            return fail(str(exc))
        except LookupError as exc:
            return fail(str(exc))
        await _record(ctx, "app.type", window.title, {"into": done.get("into"), "characters": len(text)})
        return ok(done, f"Typed it into {done.get('into')} in {window.title}.")

    @registry.add(
        "app_keys",
        "Press a key or shortcut in another app: 'press ctrl+s in Notepad', 'press enter in Discord'.",
        {"type": "object", "properties": {
            "app": {"type": "string"},
            "keys": {"type": "string", "description": "e.g. 'ctrl+s', 'enter', 'alt+tab'"},
        }, "required": ["app", "keys"]},
        permission="apps.control",
        category="app key keys shortcut press hotkey keyboard window control",
    )
    async def app_keys(ctx, app: str, keys: str):
        window, problem = await _window(ctx, app)
        if problem:
            return problem
        apps = apps_of(ctx)
        combo = parse_keys(keys)
        if not combo:
            return fail("Which keys?")
        joined = "+".join(combo)
        if RISKY_KEYS.match(joined) or (apps.is_terminal(window) and "enter" in combo):
            if not await ask_owner(ctx, "app_keys", f"Press {joined} in {window.title}"):
                return fail("You didn't approve it, so I didn't press it.")
        try:
            await apps.keys(window, combo)
        except ValueError as exc:
            return fail(str(exc))
        await _record(ctx, "app.keys", window.title, {"keys": joined})
        return ok({"keys": joined, **window.describe()}, f"Pressed {joined} in {window.title}.")

    @registry.add(
        "app_copy_between",
        "Move text from one app to another: 'copy the selection from Chrome into Word', 'copy "
        "everything from Notepad to Discord', 'copy the email address from Outlook into Notepad'. "
        "Uses the clipboard and puts back what was on it.",
        {"type": "object", "properties": {
            "from_app": {"type": "string"},
            "to_app": {"type": "string"},
            "what": {"type": "string", "description": "'the selection', 'everything', or what to pick out"},
            "to_field": {"type": "string", "description": "The field in the target app, if it has several"},
        }, "required": ["from_app", "to_app"]},
        permission="apps.control",
        category="app copy paste move between apps from into workflow transfer text clipboard",
        timeout=180.0,
    )
    async def app_copy_between(ctx, from_app: str, to_app: str, what: str = "the selection", to_field: str = ""):
        source, problem = await _window(ctx, from_app)
        if problem:
            return problem
        target, problem = await _window(ctx, to_app)
        if problem:
            return problem
        apps = apps_of(ctx)
        wanted = (what or "").strip().lower()
        if re.fullmatch(r"(?:the\s+)?(?:selection|selected(?:\s+text)?|highlighted(?:\s+text)?|what'?s\s+selected|it|that)", wanted):
            text = await apps.selection(source)
            if not text:
                return fail(f"Nothing is selected in {source.title}. Select it there first, or say what to copy.")
        else:
            whole = await apps.text_of(source)
            if not whole.strip():
                return fail(f"I can't read any text in {source.title}.")
            if re.fullmatch(r"(?:all|everything|all\s+(?:of\s+)?(?:it|the\s+text)|the\s+(?:whole\s+)?(?:text|thing))", wanted):
                text = whole
            else:
                text = await _pick_out(ctx, whole, what)
                if not text:
                    return fail(f"I couldn't find {what} in {source.title}.")
        if apps.is_terminal(target):
            if not await ask_owner(ctx, "app_copy_between", f"Paste into the terminal {target.title}: “{text[:200]}”",
                                   risk=Risk.CRITICAL):
                return fail("You didn't approve it, so I didn't paste it.")
        try:
            done = await apps.paste(target, text, to_field)
        except (PermissionError, LookupError) as exc:
            return fail(str(exc))
        await _record(ctx, "app.copy", f"{source.title} -> {target.title}", {"characters": len(text)})
        preview = text if len(text) <= 160 else text[:157] + "…"
        return ok({"characters": len(text), "from": source.title, "to": target.title, **done},
                  f"Copied {len(text)} characters from {source.title} into {target.title}: “{preview}”")


async def _pick_out(ctx, whole: str, what: str) -> str:
    """The part of a window's text that `what` describes -- exact text, never reworded."""
    orchestrator = ctx.get("orchestrator")
    if orchestrator is None:
        return ""
    prompt = (f"From the text below, copy out exactly {what}. Reply with only that text, character "
              f"for character as it appears, nothing else. If it isn't there, reply NONE.\n\n---\n{whole[:12000]}")
    try:
        answer = (await orchestrator.ask(prompt, purpose="fast")).strip().strip("`").strip()
    except Exception:
        return ""
    if not answer or answer.upper() == "NONE":
        return ""
    # Only what's really there: a model that rewords it has made something up.
    return answer if answer in whole else ""
