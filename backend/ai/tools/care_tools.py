"""JARVIS explaining and looking after itself, by asking (2.4).

  "why didn't you do that?", "do it anyway"            -- services/held_back.py
  "check your phrases"                                 -- services/self_check.py
  "start Ollama", "get the coding model"               -- services/local_ai.py
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from ...core.util import truncate
from ...services import held_back, local_ai, self_check
from .registry import ToolRegistry, fail, ok

_START = re.compile(r"(?:start|restart|run|launch|open|wake\s+up|turn\s+on|boot)\s+(?:up\s+)?(?:the\s+|your\s+|my\s+)?(?:o+llama|(?:local|offline)\s+(?:ai|models?))(?:\s+(?:up|again|app|server))?", re.I)
_GET_CODER = re.compile(r"(?:get|download|install|pull|fetch|add)\s+(?:me\s+)?(?:the|your|a|that)\s+(?:cod(?:e|ing)|programming)\s+model"
                        r"|(?:get|download|install|pull)\s+(?P<named>qwen[\s-]?2\.5[\s-]?coder\S*)", re.I)
_STOP_PULL = re.compile(r"(?:stop|cancel|abort)\s+(?:the\s+|that\s+)?(?:(?:cod(?:e|ing)\s+)?model\s+(?:download|pull)|downloading\s+the\s+(?:coding\s+)?model)", re.I)
_CHECK = re.compile(r"(?:check|test)\s+(?:all\s+)?(?:your|my|the)\s+(?:everyday\s+)?phrases|run\s+(?:the|your)\s+phrase\s+check|"
                    r"(?:do|are)\s+(?:all\s+)?(?:your|my)\s+phrases\s+(?:still\s+)?work(?:ing)?", re.I)
_WHY_NOT = re.compile(r"(?:(?:so|but|hey|and|um)[\s,]+)?(?:why\s+(?:didn't|did\s+not|won't|wouldn't|don't|couldn't|haven't)\s+you(?:\s+(?:do|run|try|listen|work))?"
                      r"(?:\s+(?:that|it|this|anything|what\s+i\s+(?:said|asked)|to\s+me))?|why\s+did\s+you\s+not\s+do\s+(?:that|it|this|anything)"
                      r"|why\s+(?:didn't|did)\s+(?:that|it)\s+(?:not\s+)?(?:work|happen|run|fail)|what\s+(?:stopped|held)\s+you(?:\s+back)?"
                      r"|what\s+(?:did|have)\s+you\s+(?:held?|hold)\s+back(?:\s+(?:lately|this\s+week|today))?)", re.I)
# Not a question, but the same thing is meant -- when there is something that didn't happen.
_DIDNT = re.compile(r"(?:(?:so|but|hey|and|um|uh|huh|hmm|oh|well|no|wait)[\s,.]+){0,2}(?:(?:you|it|that|this)\s+did(?:n't|\s+not)\s+(?:do|work|happen)"
                    r"(?:\s+(?:it|that|this|anything))?|nothing\s+happened|what\s+(?:just\s+)?happened)", re.I)
_ANYWAY = re.compile(r"(?:(?:yes|yeah|ok|okay|well|please|then|just)[\s,]+){0,3}(?:do|run)\s+(?:it|that|this)\s+(?:anyway|anyways|regardless|then)", re.I)
_YES = re.compile(r"(?:yes|yeah|yep|yup|sure|ok|okay|please|do\s+it|yes\s+do\s+it|go\s+ahead|run\s+it|do\s+that)(?:[\s,]+(?:please|jarvis|do\s+it|go\s+ahead))?", re.I)


def _plain(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!. ").replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|(?:can|could|would|will)\s+you\s+(?:please\s+)?)", "", said, flags=re.I)
    return re.sub(r",?\s+(?:please|for\s+me|jarvis|then|now)$", "", said, flags=re.I) if not _ANYWAY.fullmatch(said) else said


def care_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = _plain(message)
    if _START.fullmatch(said):
        return "start_ollama", {}
    if _STOP_PULL.fullmatch(said):
        return "get_coding_model", {"stop": True}
    if _GET_CODER.fullmatch(said):
        return "get_coding_model", {}
    if _CHECK.fullmatch(said):
        return "check_phrases", {}
    if _WHY_NOT.fullmatch(said):
        return "why_not", {"lately": bool(re.search(r"hold|held", said, re.I) and re.search(r"lately|week|today|have\s+you", said, re.I))}
    return None


def didnt_said(message: str) -> bool:
    """"It didn't work", "huh, what happened?": why-not, if something was just held back or failed."""
    return _DIDNT.fullmatch(_plain(message)) is not None


def anyway_said(message: str, last_tool: str) -> bool:
    """"Do it anyway" -- or a plain yes, straight after JARVIS said why it hadn't."""
    said = _plain(message)
    return _ANYWAY.fullmatch(said) is not None or (last_tool == "why_not" and _YES.fullmatch(said) is not None)


def what_it_is(tool: str) -> str:
    """A command in words: the help list's example for it."""
    from ...services.help import SECTIONS

    for section in SECTIONS:
        for line in section.lines:
            if line.tool == tool:
                return f"a request like “{line.say}”"
    return f"“{tool.replace('_', ' ')}”"


def _ollama(ctx: Any) -> Any:
    orchestrator = ctx.get("orchestrator")
    return getattr(orchestrator, "providers", {}).get("ollama") if orchestrator is not None else None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "why_not",
        "Why JARVIS didn't do what was just asked: the rule that held a command back, or what went wrong with it. lately=true lists "
        "what was held back this week.",
        {"type": "object", "properties": {"lately": {"type": "boolean"}}},
        category="why not held back refused didn't transparency",
    )
    async def why_not(ctx, lately: bool = False):
        db, conversation = ctx.get("db"), ctx.get("conversation_id")
        if lately:
            items = await held_back.recent(db)
            if not items:
                return ok({"held": []}, "Nothing this week.")
            return ok({"held": items}, "Held back this week, because the words didn't clearly ask for it:\n" + "\n".join(
                f"- “{truncate(i['said'], 70)}”: I took it as {what_it_is(i['tool'])}" + (" (you had me do it anyway)" if i["ran"] else "")
                for i in items))
        failed = held_back.last_failed(conversation)
        if failed is not None:
            return ok({"tool": failed[0], "failed": True}, f"I did try: I took it as {what_it_is(failed[0])}, and it didn't work. "
                                                          f"What came back: {truncate(failed[1], 300) or 'nothing at all'}")
        held = await held_back.latest(db, conversation)
        if held is None:
            return ok({"held": None}, "I haven't held anything back in the last hour. If I missed something, say it again in a few more words.")
        details = ", ".join(f"{k}: {truncate(str(v), 60)}" for k, v in held["arguments"].items() if v not in ("", None, [], {}))
        return ok({"held": held}, f"You said “{truncate(held['said'], 100)}”. I took that as {what_it_is(held['tool'])}"
                                  + (f" ({details})" if details else "") + f", but held back: {held['why']}. "
                                  "Say “do it anyway” and I will, and I won't hold back on those words next time.")

    @registry.add(
        "do_it_anyway",
        "Run the command JARVIS last held back, once the owner has said to ('do it anyway'). It asks first where it always would.",
        {"type": "object", "properties": {}},
        category="do it anyway run held back",
        timeout=900.0,
    )
    async def do_it_anyway(ctx):
        db, conversation = ctx.get("db"), ctx.get("conversation_id")
        held = await held_back.latest(db, conversation)
        if held is None:
            return fail("There's nothing I held back in the last hour. Say what you'd like and I'll do it.")
        orchestrator = ctx.get("orchestrator")
        runner = getattr(orchestrator, "registry", None)
        if runner is None or runner.get(held["tool"]) is None:
            return fail("I can't run that one any more.")
        await held_back.ran(db, held["id"])
        if held["arguments"]:
            return await runner.dispatch(held["tool"], held["arguments"], conversation_id=conversation)
        said = await orchestrator._run_meant(held["tool"], held["said"], held["said"], conversation)
        return ok({"tool": held["tool"]}, said) if said else fail("I couldn't make out the details. Say it again with what it's about.")

    @registry.add(
        "check_phrases",
        "Check that everyday phrases still reach the right commands (JARVIS also does this each night). Uses no model and runs nothing.",
        {"type": "object", "properties": {}},
        category="self check phrases test",
        timeout=120.0,
    )
    async def check_phrases(ctx):
        result = await self_check.run(registry, ctx.get("db"))
        return ok(result, self_check.describe(result))

    @registry.add(
        "start_ollama",
        "Start Ollama, the program that runs JARVIS's local AI models, when it's closed.",
        {"type": "object", "properties": {}},
        permission="apps.launch",
        category="ollama start local ai",
        timeout=90.0,
    )
    async def start_ollama(ctx):
        ollama = _ollama(ctx)
        if ollama is None:
            return fail("Local models (Ollama) aren't set up here.")
        done = await local_ai.start(ollama)
        return ok(done, done["message"]) if done["ok"] else fail(done["message"])

    def _what(arguments: Dict[str, Any]) -> str:
        ollama = _ollama(registry.context)
        model = local_ai.wanted_model(ollama, registry.context.get("settings_store")) if ollama is not None else "the coding model"
        return f"Download {model} from ollama.com ({local_ai.size_words(model)}), for code questions and changes to JARVIS itself"

    @registry.add(
        "get_coding_model",
        "Download the model JARVIS uses for code (asks the owner first: it's big). stop=true stops a download.",
        {"type": "object", "properties": {"stop": {"type": "boolean"}}},
        permission="apps.launch", risk=Risk.LOW, confirm_summary=_what,
        category="coding model download install pull code",
        timeout=120.0,
    )
    async def get_coding_model(ctx, stop: bool = False):
        if stop:
            return (ok(None, "Stopped the download. What's here already is kept, so it can carry on later.")
                    if await local_ai.stop_download() else ok(None, "No model is downloading."))
        services = {name: ctx.get(name) for name in ("orchestrator", "settings_store", "notifications")}
        done = await local_ai.get_coding_model(services)
        return ok(local_ai.pull_state(), done["message"]) if done["ok"] else fail(done["message"])
