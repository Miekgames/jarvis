"""Is everything set up? (2.5): what works, what's switched off and how to turn it on, in plain words.

For anyone who has just been given ORION. Every line is looked at now, nothing is assumed: a line that can't be
checked isn't shown. `fix` is there only when ORION can really do it, and it goes the way the same thing goes when
it's asked for: through a tool, with the same permission and the same question first. The rest open the screen where
it's done (`open`), or say what to do (`how`).

States: "ok" works, "off" is switched off or not connected (most are a choice), "problem" should work and doesn't.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger("orion.setup_check")

Item = Dict[str, Any]


def _item(id_: str, name: str, state: str, say: str, how: str = "", fix: Optional[Dict[str, Any]] = None,
          panel: str = "", button: str = "", ask: str = "") -> Item:
    """`ask`: the fix needs a word from the owner first (the city), typed on the screen."""
    out: Item = {"id": id_, "name": name, "state": state, "say": say, "how": how}
    if fix:
        out["fix"] = {"label": button or "Turn it on", "ask": ask}
        out["_do"] = fix
    elif panel:
        out["open"] = {"panel": panel, "label": button or "Open it"}
    return out


def _setting(name: str, value: str = "on") -> Dict[str, Any]:
    return {"tool": "change_setting", "arguments": {"setting": name, "value": value}}


# ----------------------------------------------------------------------
async def _the_ai(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    from . import local_ai

    orchestrator = services.get("orchestrator")
    if orchestrator is None:
        return None
    providers = getattr(orchestrator, "providers", {}) or {}
    status = await orchestrator.provider_status()
    order = orchestrator._provider_order() or []
    up = next((name for name in order if (status.get(name) or {}).get("available")), None)
    ollama = providers.get("ollama")
    if up == "ollama" or (up is None and (status.get("ollama") or {}).get("available")):
        models = await ollama.models()
        if not models:
            return _item("ai", "The AI", "problem", "Ollama is running, but it has no AI model yet.",
                         "Get one by typing “ollama pull qwen2.5” in a command window; it's a few GB.", panel="models",
                         button="Open AI and models")
        model = await ollama.resolve_for("conversation") if hasattr(ollama, "resolve_for") else ollama.default_model
        return _item("ai", "The AI", "ok", f"It runs on this PC ({model.split(':')[0]}).")
    if up is not None:
        return _item("ai", "The AI", "ok", "It answers from your own AI server." if up == "local_server"
                     else "It answers over the internet, with your own key.")
    if ollama is not None and local_ai.on_this_pc(getattr(ollama, "host", "") or "http://127.0.0.1") and local_ai.programs():
        return _item("ai", "The AI", "problem", "Ollama, the program that runs the AI, is closed.",
                     fix={"tool": "start_ollama", "arguments": {}}, button="Start it")
    return _item("ai", "The AI", "problem", "There's no AI to answer yet. Lists, timers, widgets and the calendar work without one.",
                 "Install Ollama from ollama.com (free, and it runs on this PC), or use a key of your own.", panel="models",
                 button="Open AI and models")


async def _speaking(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    if prefs.get("tts_engine", "edge") == "off":
        return _item("speaking", "Talking back", "off", "ORION answers in writing only: its voice is set to “off”.",
                     panel="settings", button="Open Settings")
    if prefs.get("enabled") is False:
        return _item("speaking", "Talking back", "off", "ORION answers in writing only.", fix=_setting("voice replies"))
    return _item("speaking", "Talking back", "ok", "ORION can answer out loud.")


async def _hearing(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    hotword = services.get("hotword")
    if hotword is None:
        return None
    now = hotword.status()
    name = "Saying “Orion”"
    if not now.get("available"):
        return _item("wake", name, "off", "The part that listens for “Orion” isn't installed. The microphone button works without it.",
                     "Start ORION once with “start.bat --setup” to add it.")
    if not prefs.get("wake_word_enabled"):
        return _item("wake", name, "off", "It doesn't listen for its name. Press the microphone button to talk.",
                     "When it's on, the microphone is listened to on this PC only, and nothing is kept.", fix=_setting("wake word"))
    if now.get("held"):
        return _item("wake", name, "off", "You paused the listening.", fix={"tool": "wake_word_pause", "arguments": {"action": "resume"}},
                     button="Listen again")
    if now.get("phase") == "error" or (not now.get("running") and not now.get("auto_paused")):
        return _item("wake", name, "problem", f"It's switched on, but it isn't listening. {now.get('detail') or ''}".strip(),
                     panel="voice", button="Open Voice")
    if now.get("running") and now.get("phase") == "listening" and not now.get("heard_anything"):
        return _item("wake", name, "problem", "It's listening, but the microphone hasn't given a sound yet.",
                     "Check that it's plugged in and not muted, and which microphone is chosen.", panel="voice", button="Open Voice")
    return _item("wake", name, "ok", "Say “Orion”, then what you want.")


async def _email(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    email = services.get("email")
    if email is None:
        return None
    if getattr(email, "connected", False):
        return _item("email", "Email", "ok", "Connected. It reads when you ask, and sends nothing without your yes.")
    return _item("email", "Email", "off", "Not connected.", "Connect it to ask “any new emails?” and to have replies drafted.",
                 panel="email", button="Connect it")


async def _music(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    spotify = services.get("spotify")
    if spotify is None:
        return None
    if not await spotify.connected():
        return _item("spotify", "Spotify", "off", "Not connected.", "Connect it to say “play …”, “skip” or “what's playing”.",
                     panel="assist", button="Connect it")
    held = spotify.limited()
    if held:
        return _item("spotify", "Spotify", "problem", f"Connected, but Spotify has asked ORION to wait ({held.get('wait', 'a while')}).",
                     "It works again by itself after that.")
    return _item("spotify", "Spotify", "ok", "Connected.")


async def _weather(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    weather = services.get("weather")
    if weather is None:
        return None
    place = await weather.place()
    if place:
        return _item("weather", "Weather", "ok", f"For {place}. Say “my city is …” to change it.")
    return _item("weather", "Weather", "off", "ORION doesn't know your city, so it has to ask each time.",
                 fix={"tool": "weather_place", "arguments": {}, "word": "place"}, button="Use it", ask="Your city")


async def _phone(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    devices = services.get("devices")
    if devices is None:
        return None
    count = len(await devices.list())
    if not count:
        return _item("phone", "Your phone", "off", "No phone is linked. ORION works without one.",
                     "Link it to use ORION, and get its notifications, away from this PC.", panel="devices", button="Link a phone")
    push = services.get("web_push")
    told = len(await push.devices()) if push is not None else 0
    return _item("phone", "Your phone", "ok", f"{count} device{'' if count == 1 else 's'} linked"
                 + (", with notifications." if told else ". Notifications can be turned on there, in Settings."))


async def _notifications(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    store = services.get("settings_store")
    rules = (await store.get("notifications", {}) or {}) if store is not None else {}
    if rules.get("enabled", True):
        return _item("notifications", "Notifications", "ok", "On, for reminders, finished jobs and anything important.")
    return _item("notifications", "Notifications", "off", "Switched off: reminders won't show up.", fix=_setting("notifications"))


def startup_shortcut() -> Optional[Path]:
    """Where the "start with Windows" shortcut is (scripts/autostart.py puts it there); None when it's not Windows."""
    home = os.environ.get("APPDATA")
    if os.name != "nt" or not home:
        return None
    folder = Path(home) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
    # Made as JARVIS.lnk before the rename (3.0): it's renamed ORION.lnk the next time it starts ORION.
    return folder / "JARVIS.lnk" if (folder / "JARVIS.lnk").exists() and not (folder / "ORION.lnk").exists() \
        else folder / "ORION.lnk"


async def _starting(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    shortcut = startup_shortcut()
    if shortcut is None:
        return None
    if shortcut.exists():
        return _item("starting", "Starting with Windows", "ok", "ORION starts by itself when you sign in.")
    return _item("starting", "Starting with Windows", "off", "ORION starts when you open start.bat.",
                 "To have it start by itself, type “python scripts/autostart.py install” in ORION's folder.")


async def _switches(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    """What ORION isn't allowed to do. The private copy has no such switches."""
    from .how_it_works import all_granted

    permissions = services.get("permissions")
    if permissions is None or all_granted():
        return None
    off = [p["label"] for p in await permissions.list() if not p["enabled"]]
    if not off:
        return _item("allowed", "What ORION may do", "ok", "Everything is allowed. It still asks before anything risky.")
    first = ", ".join(label[:1].lower() + label[1:] for label in off[:4])
    return _item("allowed", "What ORION may do", "off", f"{len(off)} thing{' is' if len(off) == 1 else 's are'} switched off, to be safe: {first}"
                 + (f" and {len(off) - 4} more." if len(off) > 4 else "."),
                 "Switch on only what you'll use.", panel="settings", button="Open Settings")


# -- 3.0's own needs (the tester's hand-test of 3.0.0-alpha1) ------------------------------------------------------
async def _seeing(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    """Camera mode, "what do you see" and highlights need a vision model on this PC."""
    orchestrator = services.get("orchestrator")
    ollama = (getattr(orchestrator, "providers", {}) or {}).get("ollama") if orchestrator is not None else None
    if ollama is None or not hasattr(ollama, "vision_model"):
        return None
    model = await ollama.vision_model()
    if model:
        return _item("seeing", "Seeing", "ok", f"Camera mode and “what do you see” use {model.split(':')[0]}.")
    return _item("seeing", "Seeing", "off", "There's no vision model, so camera mode can't tell what it sees.",
                 "Get one by typing “ollama pull qwen2.5vl” in a command window (a few GB); it runs on this PC.",
                 panel="models", button="Open AI and models")


async def _claude_code(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    """Add-ons and Claude Duet are built by Claude Code. Whether it's signed in can't be told without running it,
    so that's said, not claimed."""
    if services.get("addon_builder") is None:
        return None
    from ..autonomy.claude_code import find_claude

    if find_claude() is None:
        return _item("claude_code", "Claude Code", "off", "Claude Code isn't on this PC, so add-ons can't be built.",
                     "Install it (see code.claude.com), then sign in to it once yourself in a command window. "
                     "ORION never signs in for you.")
    return _item("claude_code", "Claude Code", "ok", "Claude Code is on this PC. Add-ons work once you've signed in to "
                 "it yourself (type “claude” in a command window).")


async def _ships(services: Dict[str, Any], prefs: Dict[str, Any]) -> Optional[Item]:
    eye = services.get("gods_eye")
    if eye is None:
        return None
    if await eye.has_ship_key():
        return _item("ships", "Ships on the globe", "ok", "The globe shows ships with your aisstream.io key.")
    return _item("ships", "Ships on the globe", "off", "The globe shows planes and satellites, but no ships yet.",
                 "Ships need your own free key from aisstream.io (ORION never signs up for you): add it on the globe.")


CHECKS: List[Callable[[Dict[str, Any], Dict[str, Any]], Awaitable[Optional[Item]]]] = [
    _the_ai, _speaking, _hearing, _weather, _email, _music, _phone, _notifications, _starting, _switches,
    _seeing, _claude_code, _ships]
_ORDER = {"problem": 0, "off": 1, "ok": 2}


async def look(services: Dict[str, Any]) -> Dict[str, Any]:
    store = services.get("settings_store")
    prefs = (await store.get("voice", {}) or {}) if store is not None else {}
    items: List[Item] = []
    for check in CHECKS:
        try:
            found = await check(services, prefs)
        except Exception:
            logger.debug("couldn't check %s", check.__name__, exc_info=True)
            continue
        if found is not None:
            items.append(found)
    items.sort(key=lambda item: _ORDER[item["state"]])
    return {"items": items, "said": said(items)}


def shown(looked: Dict[str, Any]) -> Dict[str, Any]:
    """Without what only the PC needs to know."""
    return {**looked, "items": [{k: v for k, v in item.items() if not k.startswith("_")} for item in looked["items"]]}


def _names(items: List[Item]) -> str:
    names = [item["name"] for item in items]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def said(items: List[Item]) -> str:
    """The short answer: what's wrong first, then what's off."""
    problems = [i for i in items if i["state"] == "problem"]
    off = [i for i in items if i["state"] == "off"]
    works = len(items) - len(problems) - len(off)
    if not problems and not off:
        return f"Yes, everything is set up: all {works} things I checked work."
    out = [f"{works} of the {len(items)} things I checked work."]
    if problems:
        out.append(f"{'This needs' if len(problems) == 1 else 'These need'} a look: {_names(problems)}.")
    else:
        out.insert(0, "Yes, the main things are set up.")
    if off:
        out.append(f"Not on: {_names(off)}. Most of those are your choice.")
    return " ".join(out)


def in_words(looked: Dict[str, Any]) -> str:
    """All of it, where there's no screen to show it on."""
    marks = {"ok": "✓", "off": "–", "problem": "!"}
    lines = [f"{marks[i['state']]} **{i['name']}**: {i['say']}" + (f" {i['how']}" if i["how"] and i["state"] != "ok" else "")
             for i in looked["items"]]
    return looked["said"] + "\n\n" + "\n".join(lines)


async def fix(services: Dict[str, Any], id_: str, word: str = "") -> Dict[str, Any]:
    """What the button does: the tool, asked for like anybody would. KeyError when there's nothing to press any more."""
    item = next((i for i in (await look(services))["items"] if i["id"] == id_), None)
    do = (item or {}).get("_do")
    if not do:
        raise KeyError("There's nothing to fix there any more.")
    arguments = dict(do["arguments"])
    if do.get("word"):
        if not word.strip():
            raise ValueError("Type it in first.")
        arguments[do["word"]] = word.strip()[:80]
    result = await services["registry"].dispatch(do["tool"], arguments)
    return {"ok": bool(result.ok), "said": result.message or ("Done." if result.ok else "That didn't work.")}
