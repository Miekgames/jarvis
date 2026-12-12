"""Local models, the self-check, and https for the phone.

"Which models do you use?", "use qwen2.5-coder:14b for coding", "use the
default model for coding"; "run diagnostics", "check yourself", "is
everything working?"; "set up https for my phone".
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

PURPOSES = ("conversation", "fast", "reasoning", "coding", "vision")
_PURPOSE_WORDS = {"chat": "conversation", "chatting": "conversation", "talking": "conversation",
                  "conversation": "conversation", "quick": "fast", "fast": "fast", "small": "fast",
                  "thinking": "reasoning", "reasoning": "reasoning", "hard questions": "reasoning",
                  "code": "coding", "coding": "coding", "programming": "coding",
                  "pictures": "vision", "images": "vision", "vision": "vision", "seeing": "vision",
                  "the screen": "vision", "screenshots": "vision"}

# A local model's name: a family word, a spoken version of one, or a name:tag.
_MODEL = (r"(?:[\w.-]*(?:gemma|jemma|qwen|deepseek|stral|llama|olmo|nemotron|granite|mimo)[\w.:-]*"
          r"|gpt[-\s]?oss[\w.:-]*|deep\s+seek[\w.:-]*|dev\s+(?:stral|straw)|(?:quinn|queen|kwen|quen)\s*\d[\w.:-]*"
          r"|phi\s?\d[\w.:-]*|glm[\w.:-]*|[\w.-]+:[\w.-]+)")
_MODEL_NAME = rf"(?P<model>(?:the\s+)?{_MODEL}(?:[\s.-]+[\w.:-]+){{0,4}}?)(?:\s+model)?"

_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    ("current", re.compile(r"(?:what|which)\s+(?:ai\s+|local\s+)?model\s+(?:are\s+you\s+(?:using|on|running(?:\s+on)?)|"
                           r"is\s+(?:this|talking|answering(?:\s+me)?|in\s+use)|do\s+you\s+use)(?:\s+(?:now|right\s+now))?|"
                           r"what'?s\s+your\s+(?:brain|model|ai\s+model)|what\s+are\s+you\s+running\s+on|"
                           r"(?:which|what)\s+model\s+(?:is\s+)?(?:talking|answering)", re.I)),
    ("back", re.compile(r"(?:switch|go|change|put\s+(?:it|the\s+model))\s+back\s+to\s+(?:the\s+)?(?:default|automatic|normal|usual)"
                        r"(?:\s+model)?|use\s+the\s+(?:default|automatic|normal|usual)\s+model", re.I)),
    ("switch_code", re.compile(r"(?:switch|change|swap|set|move)\s+(?:the\s+|your\s+|my\s+)?(?:coding|code|programming)"
                               r"(?:\s+(?:model|brain|ai|bot))?\s+(?:over\s+)?to\s+(?P<model>[\w.:/ -]+?)(?:\s+model)?", re.I)),
    ("switch", re.compile(r"(?:switch|change|swap|set)\s+(?:(?:your|the|my)\s+)?(?:brain|main\s+model|chat\s+model|ai\s+model|"
                          r"ai|model|models|llm)\s+(?:over\s+)?to\s+(?P<model>[\w.:/ -]+?)(?:\s+model)?", re.I)),
    ("switch", re.compile(r"(?:switch|swap|change)\s+(?:over\s+)?to\s+" + _MODEL_NAME
                          + r"(?:\s+for\s+(?:chat|chatting|talking|everything))?", re.I)),
    ("try", re.compile(r"(?:speed\s+test|test|time|try\s+out)\s+" + _MODEL_NAME + r"|how\s+fast\s+is\s+" + _MODEL_NAME.replace(
        "?P<model>", "?P<model2>"), re.I)),
    ("diagnose", re.compile(r"(?:run\s+(?:a\s+)?(?:diagnostics|self[-\s]?check|check-?up|health\s+check)|"
                            r"check\s+(?:yourself|your\s+(?:setup|health|systems))|diagnose\s+yourself|"
                            r"(?:is\s+)?(?:everything|all)\s+(?:working|ok(?:ay)?|alright)|what'?s\s+broken|"
                            r"anything\s+broken)", re.I)),
    ("models", re.compile(r"(?:which|what)\s+(?:ai\s+|local\s+)?models?\s+(?:do\s+you\s+use|are\s+you\s+(?:using|running)|"
                          r"(?:is|are)\s+(?:loaded|running|in\s+use))(?:\s+for\s+\w+)?|(?:list|show)\s+(?:me\s+)?(?:your|the)\s+models", re.I)),
    ("use", re.compile(r"use\s+(?P<model>[\w.:/-]+)\s+for\s+(?P<purpose>chat(?:ting)?|talking|conversation|quick\s+answers|"
                       r"fast\s+answers|thinking|reasoning|hard\s+questions|code|coding|programming|pictures|images|"
                       r"vision|seeing|the\s+screen|screenshots)", re.I)),
    ("use_bare", re.compile(r"use\s+" + _MODEL_NAME + r"(?:\s+(?:from\s+now\s+on|instead|for\s+(?:everything|now)|"
                            r"as\s+(?:your|the)\s+(?:brain|main\s+model|model)))?", re.I)),
    ("https", re.compile(r"set\s+up\s+https(?:\s+for\s+(?:my\s+)?phone)?|(?:make|let)\s+(?:my\s+)?phone\s+voice\s+work|"
                         r"turn\s+on\s+https(?:\s+for\s+(?:my\s+)?phone)?", re.I)),
]


def system_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        if action == "diagnose":
            return "run_diagnostics", {}
        if action == "models":
            return "local_models", {}
        if action == "current":
            return "current_model", {}
        if action == "back":
            return "switch_model", {"role": "talking", "model": ""}
        if action in ("switch", "switch_code", "use_bare"):
            model = re.sub(r"^the\s+", "", m.group("model").strip(), flags=re.I)
            return "switch_model", {"role": "coding" if action == "switch_code" else "talking",
                                    "model": "" if model.lower() in ("default", "auto", "automatic") else model}
        if action == "try":
            return "try_model", {"model": re.sub(r"^the\s+", "", (m.group("model") or m.group("model2")).strip(), flags=re.I)}
        if action == "use":
            purpose = _PURPOSE_WORDS.get(re.sub(r"\s+(?:answers|questions)$", "", m.group("purpose").lower()),
                                         _PURPOSE_WORDS.get(m.group("purpose").lower(), "conversation"))
            model = m.group("model")
            model = "" if model.lower() in ("default", "auto") else model
            # Talking and coding are switched as a whole job (see services/model_switcher.py).
            if purpose in ("conversation", "coding"):
                return "switch_model", {"role": "talking" if purpose == "conversation" else "coding", "model": model}
            return "use_model", {"purpose": purpose, "model": model}
        if action == "https":
            return "phone_https", {}
    return None


async def choose_model(ollama, store, purpose: str, model: str = "") -> Tuple[bool, str, Dict[str, Any]]:
    """Point a kind of work at an installed model ("" = back to automatic). Used by the
    use_model tool and by the Models screen, so both behave the same.
    Returns (ok, what to say, data)."""
    if purpose not in PURPOSES:
        return False, f"Which kind of work: {', '.join(PURPOSES)}?", {}
    if model:
        installed = await ollama.models()
        match = next((m for m in installed if m == model or m == f"{model}:latest" or m.split(":")[0] == model), None)
        if match is None:
            return False, (f"{model} isn't installed. You have: {', '.join(sorted(installed))}. "
                           f"(`ollama pull {model}` would install it.)"), {}
        model = match
    ollama.set_override(purpose, model)
    if store is not None:
        routing = dict(await store.get("local_routing", {}) or {})
        if model:
            routing[purpose] = model
        else:
            routing.pop(purpose, None)
        await store.set("local_routing", routing)
    if not model:
        return True, (f"{purpose.capitalize()} goes back to automatic: "
                      f"{await ollama.resolve_for(purpose)}."), {"purpose": purpose}
    return True, f"From now on {purpose} uses **{model}**.", {"purpose": purpose, "model": model}


def _ollama(ctx):
    orchestrator = ctx.get("orchestrator")
    return getattr(orchestrator, "providers", {}).get("ollama") if orchestrator is not None else None


def _tailscale() -> str:
    path = r"C:\Program Files\Tailscale\tailscale.exe"
    return shutil.which("tailscale") or (path if os.path.exists(path) else "")


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "local_models",
        "Which local AI models JARVIS uses for what (chat, quick answers, reasoning, coding, "
        "seeing pictures), which are installed, and which are loaded on the graphics card now.",
        {"type": "object", "properties": {}},
        category="models local ai ollama which model routing gpu loaded",
    )
    async def local_models(ctx):
        ollama = _ollama(ctx)
        if ollama is None:
            return fail("Local models (Ollama) aren't set up here.")
        if not await ollama.available():
            return fail("Ollama isn't answering. Start it from the Start menu.")
        table = await ollama.routing_table()
        installed = await ollama.models()
        loaded = await ollama.loaded()
        chosen = ollama.overrides()
        store = ctx.get("settings_store")
        said = (await store.get("local_routing", {}) or {}) if store is not None else {}
        lines = ["**What runs where** (all on this PC, nothing sent to the cloud):"]
        for purpose in PURPOSES:
            model = table.get(purpose) or "none installed"
            how = ("you chose it" if purpose in said else "set in .env" if purpose in chosen
                   else "picked automatically")
            lines.append(f"- {purpose}: **{model}** ({how})")
        if loaded:
            lines.append("Loaded now: " + ", ".join(f"{m['model']} ({m['vram_gb']} GB on the graphics card)"
                                                     for m in loaded))
        lines.append("Installed: " + ", ".join(sorted(installed)))
        lines.append("Say “use <model> for coding” to change one.")
        return ok({"routing": table, "installed": installed, "loaded": loaded, "chosen": chosen}, "\n".join(lines))

    @registry.add(
        "use_model",
        "Choose which installed local model handles a kind of work: 'use qwen2.5-coder:14b for "
        "coding', 'use gemma3 for pictures', 'use the default model for coding' (model empty).",
        {"type": "object", "properties": {
            "purpose": {"type": "string", "enum": list(PURPOSES)},
            "model": {"type": "string", "description": "An installed model, or empty for automatic"},
        }, "required": ["purpose"]},
        category="model use switch change local ai coding vision routing",
    )
    async def use_model(ctx, purpose: str, model: str = ""):
        ollama = _ollama(ctx)
        if ollama is None:
            return fail("Local models (Ollama) aren't set up here.")
        done, message, data = await choose_model(ollama, ctx.get("settings_store"), purpose, model)
        return ok(data, message) if done else fail(message)

    @registry.add(
        "switch_model",
        "Switch which installed local model talks to you (role 'talking': chat, quick answers and reasoning "
        "together) or writes code (role 'coding': coding questions, the coding specialist and changes to JARVIS "
        "itself). 'switch to gemma4:26b', 'use devstral for coding', 'switch back to the default model' (model empty).",
        {"type": "object", "properties": {
            "role": {"type": "string", "enum": ["talking", "coding"]},
            "model": {"type": "string", "description": "An installed model as said ('qwen 3.8'), or empty for automatic"},
        }, "required": ["role"]},
        category="model switch change swap brain local ai coding talking chat switcher",
    )
    async def switch_model(ctx, role: str = "talking", model: str = ""):
        from ...services.model_switcher import switch

        try:
            result = await switch(ctx, role, model)
        except ValueError as exc:
            return fail(str(exc))
        return ok({"role": result["role"], "model": result["model"], "open_panel": "models"}, result["message"])

    @registry.add(
        "current_model",
        "Which local model is talking to you and which writes code, how fast each is on this PC, and what else "
        "is installed to switch to.",
        {"type": "object", "properties": {}},
        category="model which current brain using local ai switcher",
    )
    async def current_model(ctx):
        from ...services.model_switcher import describe

        return ok({}, await describe(ctx))

    @registry.add(
        "try_model",
        "Time an installed local model on this PC: ask it one short question and report its speed, then give the "
        "graphics card back to the model that talks to you. 'how fast is gemma4:26b?', 'test devstral'.",
        {"type": "object", "properties": {"model": {"type": "string"}}, "required": ["model"]},
        category="model speed test try benchmark fast local ai",
    )
    async def try_model(ctx, model: str):
        from ...services.model_switcher import short, try_model as run_try

        try:
            result = await run_try(ctx, model)
        except ValueError as exc:
            return fail(str(exc))
        speed = f"{result['tok_s']:g} tokens a second" if result.get("tok_s") else "no speed reported"
        load = f", after {result['load_s']:g}s loading it" if result.get("load_s") else ""
        return ok(result, f"{short(result['model'])}: {speed}{load}. It said: {result['answer'][:300]}")

    @registry.add(
        "phone_https",
        "Give the phone an https address for JARVIS through Tailscale, so the phone's browser lets "
        "directions use GPS and voice mode use the microphone. 'set up https for my phone'.",
        {"type": "object", "properties": {}},
        permission="system.control",
        risk=Risk.HIGH,
        confirm_summary=lambda a: ("Serve JARVIS at an https address on your Tailscale network "
                                   "(tailscale serve), so your phone can use GPS for directions and voice "
                                   "mode. Only devices signed in to your tailnet can reach it."),
        prepare=lambda context, arguments: _https_ready(),
        category="phone https tailscale microphone voice secure mobile",
        timeout=60.0,
    )
    async def phone_https(ctx):
        from ...core.proc import run

        exe = _tailscale()
        settings = ctx.get("settings")
        port = int(getattr(settings, "PORT", 8000) or 8000)
        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(None, lambda: run(
            [exe, "serve", "--bg", "--https=443", f"http://127.0.0.1:{port}"],
            capture_output=True, text=True, timeout=45))
        status = await loop.run_in_executor(None, lambda: run([exe, "serve", "status"], capture_output=True,
                                                               text=True, timeout=10))
        url = next(iter(re.findall(r"https://[\w.-]+", status.stdout or "")), "")
        from ...remote.phone_https import forget

        forget()
        if result.returncode != 0 or not url:
            return fail("Tailscale didn't start serving: " + ((result.stderr or result.stdout or "").strip()[:300]
                                                              or "no reason given"))
        audit = ctx.get("audit")
        if audit is not None:
            await audit.record("tailscale.serve", subject=url, detail={"port": port})
        return ok({"url": url}, f"📱 Done. On your phone, open **{url}** (and add it to your home screen "
                                "again from there). Directions can use GPS and voice mode the microphone on "
                                "that address.")


def _https_ready():
    """Before asking: is it possible, and not done already? Tailscale connected, HTTPS certificates on."""
    from ...remote.phone_https import read_status

    state = read_status(_tailscale())
    if not state["tailscale"]:
        return fail("Tailscale isn't installed here, so there's no https address to give the phone.")
    if not state["running"]:
        return fail("Tailscale isn't connected on this PC. Open Tailscale and sign in.")
    if not state["certs"]:
        return fail("Your tailnet doesn't have HTTPS certificates turned on yet. In the Tailscale admin "
                    "console, open DNS and enable “HTTPS Certificates” (MagicDNS must be on too), then "
                    "say “set up https for my phone” again.")
    if state["url"]:
        return ok({"url": state["url"]}, f"📱 It's already set up: on your phone, open **{state['url']}**. "
                                         "Directions can use GPS and voice mode the microphone there.")
    return {}
