"""The knowledge graph, research watches, the API hub, and handing a chat between devices.

"What do you know about Sam?", "Sam works on the board game app", "how is
the Brightwater project connected?"; "research AI news every Monday and tell
me what changed", "what topics are you watching?", "stop watching AI news";
"what APIs do I have?", "ask my weather API for /forecast?city=Denver";
"continue this on my phone", "continue on my computer".
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    ("about", re.compile(r"what\s+do\s+you\s+know\s+about\s+(?P<name>.+)|"
                         r"(?:how\s+is|what'?s)\s+(?P<name3>.+?)\s+connected(?:\s+to)?(?:\s+anything)?|"
                         r"what'?s\s+connected\s+to\s+(?P<name4>.+)", re.I)),
    ("link", re.compile(r"(?:remember\s+(?:that\s+)?|note\s+(?:that\s+)?)?(?P<fact>[A-Z][\w'-]+(?:\s+[A-Z][\w'-]+)?\s+"
                        r"(?:works?\s+(?:on|at|for|with)|lives?\s+in|is\s+my|belongs?\s+to|is\s+part\s+of|manages|leads|runs|made|built)\s+.+)")),
    ("watch", re.compile(r"(?:research|keep\s+(?:an\s+)?eye\s+on|keep\s+track\s+of|follow|watch|check\s+on|look\s+into)\s+"
                         r"(?P<topic>.+?)\s+(?P<when>every\s+.+?|each\s+.+?|daily|weekly|monthly)"
                         r"(?:\s+and\s+(?:tell|let|send|show)\s+me\s+(?:what'?s?\s+(?:changed|new)|about\s+(?:changes|anything\s+new)).*)?", re.I)),
    ("watches", re.compile(r"what\s+(?:topics|research)\s+(?:are\s+you|do\s+you)\s+(?:watching|following|keeping\s+an\s+eye\s+on)|"
                           r"(?:list|show)\s+(?:me\s+)?(?:my\s+)?research\s+watches", re.I)),
    ("unwatch", re.compile(r"stop\s+(?:watching|researching|following|tracking|keeping\s+an\s+eye\s+on)\s+(?P<topic>.+)", re.I)),
    ("apis", re.compile(r"what\s+apis\s+(?:do\s+i\s+have|have\s+i\s+added|are\s+(?:there|in\s+the\s+hub))|(?:list|show)\s+(?:me\s+)?my\s+apis", re.I)),
    ("to_phone", re.compile(r"(?:continue|carry\s+on|move|take|hand)\s+(?:this|it|this\s+conversation|the\s+conversation|us)?\s*"
                            r"(?:on|to|over\s+to)\s+(?:my\s+)?(?:phone|discord|mobile)|call\s+me\s+(?:and\s+)?(?:continue|carry\s+on)(?:\s+this)?", re.I)),
    ("to_pc", re.compile(r"(?:continue|carry\s+on|move|take|hand)\s+(?:this|it|this\s+conversation|the\s+conversation|us)?\s*"
                         r"(?:on|to|over\s+to|at)\s+(?:my\s+|the\s+)?(?:computer|pc|desktop|laptop)", re.I)),
]


def knowledge_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    from ...intelligence.graph import link_said

    raw = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    raw = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", raw, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", raw, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = {k: (v or "").strip() for k, v in m.groupdict().items()}
        if action == "about":
            name = g.get("name") or g.get("name3") or g.get("name4")
            if re.match(r"^(?:the\s+)?(?:weather|time|news|today|tomorrow|this|that|it)\b", name, re.I):
                return None                               # "what do you know about the weather" isn't the graph
            return "knowledge_about", {"name": re.sub(r"^(?:the|my)\s+", "", name, flags=re.I)}
        if action == "link":
            # Said outright, only work and home count; anything else needs "remember that".
            asked = re.match(r"(?:remember|note)\b", said, re.I)
            if not asked and not re.search(r"\s(?:works?\s+(?:on|at|for|with)|lives?\s+in)\s", g["fact"], re.I):
                continue
            found = link_said(g["fact"])
            if found:
                return "link_things", {"thing": found[0], "relation": found[1], "other": found[2]}
            continue
        if action == "watch":
            return "watch_topic", {"topic": g["topic"], "when": g["when"]}
        if action == "watches":
            return "list_research_watches", {}
        if action == "unwatch":
            if re.fullmatch(r"(?:my|the)\s+screen", g["topic"], re.I):
                continue
            return "stop_research_watch", {"topic": re.sub(r"^(?:the\s+)?", "", g["topic"])}
        if action == "apis":
            return "list_apis", {}
        if action == "to_phone":
            return "continue_on_phone", {}
        if action == "to_pc":
            return "continue_on_computer", {}
    return None


async def _remembered(ctx, name: str) -> List[str]:
    """What JARVIS was told to remember that names this person or thing."""
    memory = ctx.get("memory")
    wanted = [w for w in re.findall(r"[\w'-]+", (name or "").lower()) if len(w) > 2]
    if memory is None or not wanted:
        return []
    try:
        rows = await memory.search(name, limit=20)
    except Exception:
        return []
    kept = []
    for row in rows:
        value = str(row.get("value") or "").strip()
        words = set(re.findall(r"[\w-]+", value.lower().replace("\u2019", "'").replace("'s", "")))
        if value and all(w.replace("'s", "") in words for w in wanted) and value not in kept:
            kept.append(value[:200])
    return kept[:6]


def register(registry: ToolRegistry) -> None:

    # -- the knowledge graph ------------------------------------------------
    @registry.add(
        "knowledge_about",
        "What JARVIS knows about a person, project, place, organisation or event, and how it's "
        "connected to everything else: 'what do you know about Sam?', 'how is Brightwater connected?'.",
        {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
        category="knowledge graph about who person project connected related know memory",
    )
    async def knowledge_about(ctx, name: str):
        from ...intelligence.graph import describe_about

        graph = ctx.get("graph")
        if graph is None:
            return fail("The knowledge graph isn't available here.")
        found = await graph.about(name)
        if found is None or not found["links"]:
            # Not built yet (it fills in a few minutes after start): build it now.
            await graph.rebuild(use_model=False)
            found = await graph.about(name)
        if found is None or not found["links"]:
            # "Remember that my sister's name is Ana", then "what do you know about my sister": it was kept, as a
            # memory, and the graph alone said there was nothing.
            kept = await _remembered(ctx, name)
            if kept:
                return ok({"found": True, "remembered": kept},
                          f"What I have on {name}:\n" + "\n".join(f"- {line}" for line in kept))
        if found is None:
            return ok({"found": False}, f"I don't have anything on “{name}” yet. Tell me (“{name} works "
                                        f"on …”) or ask me to remember something about them.")
        return ok(found, describe_about(found))

    @registry.add(
        "link_things",
        "Note how two things are connected, as the owner says it: 'Sam works on the board game "
        "app', 'Alex lives in Denver', 'Brightwater is part of my side business'.",
        {"type": "object", "properties": {
            "thing": {"type": "string"}, "relation": {"type": "string"}, "other": {"type": "string"},
        }, "required": ["thing", "relation", "other"]},
        permission="memory.write",
        category="knowledge graph link connect relate remember works on lives in",
    )
    async def link_things(ctx, thing: str, relation: str, other: str):
        graph = ctx.get("graph")
        if graph is None:
            return fail("The knowledge graph isn't available here.")
        made = await graph.say_link(thing, relation, other)
        # Kept as a lasting memory too, so "what do you remember?" includes it.
        memory = ctx.get("memory")
        if memory is not None:
            try:
                await memory.remember(f"{thing} {relation} {other}.", "fact", "", 3, source="owner")
            except Exception:
                pass
        return ok(made, f"Noted: **{made['from']['name']}** {relation} **{made['to']['name']}**.")

    @registry.add(
        "rebuild_knowledge",
        "Rebuild the knowledge graph from memories, contacts, calendar, projects and goals.",
        {"type": "object", "properties": {}},
        category="knowledge graph rebuild refresh update",
        timeout=600.0,
    )
    async def rebuild_knowledge(ctx):
        graph = ctx.get("graph")
        if graph is None:
            return fail("The knowledge graph isn't available here.")
        counts = await graph.rebuild()
        stats = await graph.stats()
        kinds = ", ".join(f"{n} {k}s" for k, n in sorted(stats["nodes"].items()))
        return ok({**counts, **stats}, f"Rebuilt: {kinds}, {stats['links']} links.")

    # -- research on a schedule ---------------------------------------------
    @registry.add(
        "watch_topic",
        "Research a topic on a schedule and report only what changed since last time: 'research "
        "Switch 2 emulators every Monday at 9 and tell me what changed', 'keep an eye on AI Act "
        "news every week'.",
        {"type": "object", "properties": {
            "topic": {"type": "string"},
            "when": {"type": "string", "description": "e.g. 'every Monday at 9am', 'every day', 'weekly'"},
        }, "required": ["topic", "when"]},
        permission="web.search",
        category="research watch schedule every week monitor topic changes news follow",
    )
    async def watch_topic(ctx, topic: str, when: str):
        watches = ctx.get("research_watches")
        if watches is None:
            return fail("Scheduled research isn't available here.")
        try:
            watch = await watches.create(topic, when, ctx.get("conversation_id"))
        except ValueError as exc:
            return fail(str(exc))
        nxt = _when(watch.get("next_run"))
        return ok(watch, f"🔁 I'll research “{watch['topic']}” {watch['cadence']} (next: {nxt}), about ten "
                         "minutes of reading each time. The first report is the baseline; after that I'll "
                         "tell you only what changed. “Stop watching …” ends it.")

    @registry.add(
        "list_research_watches",
        "The topics JARVIS researches on a schedule.",
        {"type": "object", "properties": {}},
        category="research watch watching topics list schedule",
    )
    async def list_research_watches(ctx):
        watches = ctx.get("research_watches")
        if watches is None:
            return fail("Scheduled research isn't available here.")
        items = await watches.list()
        if not items:
            return ok({"watches": []}, "I'm not researching anything on a schedule. Try “research AI news "
                                       "every Monday and tell me what changed”.")
        rows = [f"- **{w['topic']}**: {w['cadence']}, next {_when(w.get('next_run'))}, {w['runs']} run(s) so far"
                for w in items]
        return ok({"watches": items}, "Researching on a schedule:\n" + "\n".join(rows))

    @registry.add(
        "stop_research_watch",
        "Stop researching a topic on a schedule: 'stop watching AI news'.",
        {"type": "object", "properties": {"topic": {"type": "string"}}, "required": ["topic"]},
        category="research watch stop cancel unwatch",
    )
    async def stop_research_watch(ctx, topic: str):
        watches = ctx.get("research_watches")
        if watches is None:
            return fail("Scheduled research isn't available here.")
        found = await watches.find(topic)
        if found is None:
            items = await watches.list()
            names = ", ".join(w["topic"] for w in items)
            return fail(f"I'm not watching “{topic}”." + (f" I'm watching: {names}." if names else ""))
        await watches.stop(found["id"])
        return ok(found, f"Stopped researching “{found['topic']}”.")

    # -- the API hub --------------------------------------------------------
    @registry.add(
        "list_apis",
        "The web APIs the owner has added to the API hub, and what each is for.",
        {"type": "object", "properties": {}},
        permission="api.hub",
        category="api apis hub integrations services list",
    )
    async def list_apis(ctx):
        hub = ctx.get("api_hub")
        if hub is None:
            return fail("The API hub isn't available here.")
        apis = hub.all()
        if not apis:
            return ok({"apis": []}, "No APIs in the hub yet. Add one in the API hub panel: a name, its "
                                    "address, and its key (kept sealed on this PC).")
        rows = [f"- **{a['name']}** ({a['base_url']})" + (f": {a['description']}" if a["description"] else "")
                for a in apis]
        return ok({"apis": apis}, "Your APIs:\n" + "\n".join(rows))

    def _confirm_call(arguments: Dict[str, Any]) -> str:
        body = arguments.get("body")
        shown = json.dumps(body)[:300] if body not in (None, "") else "no body"
        return f"{(arguments.get('method') or 'GET').upper()} {arguments.get('path') or '/'} on {arguments.get('api')} ({shown})"

    async def _call(ctx, api: str, path: str = "/", method: str = "GET",
                    params: Optional[Dict[str, Any]] = None, body: Any = None):
        from ...integrations.api_hub import short

        hub = ctx.get("api_hub")
        if hub is None:
            return fail("The API hub isn't available here.")
        try:
            result = await hub.call(api, path, method, params, body)
        except (LookupError, ValueError) as exc:
            return fail(str(exc))
        except Exception as exc:
            return fail(f"The API didn't answer: {type(exc).__name__}: {exc}")
        return ok(result, short(result)) if result["ok"] else fail(short(result))

    @registry.add(
        "call_api",
        "Read from one of the owner's APIs in the hub (a GET request): 'ask my weather API for "
        "/forecast with city Denver'. For anything that changes data use change_with_api.",
        {"type": "object", "properties": {
            "api": {"type": "string", "description": "The API's name in the hub"},
            "path": {"type": "string", "description": "e.g. /status or /items?limit=5"},
            "params": {"type": "object", "description": "Query parameters"},
        }, "required": ["api"]},
        permission="api.hub",
        category="api call request get fetch hub service integration endpoint",
    )
    async def call_api(ctx, api: str, path: str = "/", params: Optional[Dict[str, Any]] = None):
        return await _call(ctx, api, path, "GET", params)

    @registry.add(
        "change_with_api",
        "Send a change to one of the owner's APIs in the hub (POST, PUT, PATCH or DELETE). Always "
        "asks the owner first, showing what will be sent.",
        {"type": "object", "properties": {
            "api": {"type": "string"},
            "path": {"type": "string"},
            "method": {"type": "string", "enum": ["POST", "PUT", "PATCH", "DELETE"]},
            "body": {"description": "JSON to send"},
            "params": {"type": "object"},
        }, "required": ["api", "path", "method"]},
        permission="api.hub",
        risk=Risk.HIGH,
        confirm_summary=_confirm_call,
        category="api post put patch delete send create update hub service",
    )
    async def change_with_api(ctx, api: str, path: str, method: str = "POST", body: Any = None,
                              params: Optional[Dict[str, Any]] = None):
        return await _call(ctx, api, path, method, params, body)

    # -- handing a conversation between devices -----------------------------
    @registry.add(
        "continue_on_phone",
        "Carry this conversation on from the phone: JARVIS calls the owner on Discord and the "
        "call continues this same conversation. 'continue this on my phone'.",
        {"type": "object", "properties": {}},
        permission="discord.chat",
        category="continue phone handoff hand over move conversation discord call mobile",
    )
    async def continue_on_phone(ctx):
        bridge = ctx.get("discord")
        calls = getattr(bridge, "calls", None)
        if calls is None:
            return fail("Discord isn't set up, so there's no way to reach your phone. Set up your bot "
                        "in the Discord panel.")
        conversation = ctx.get("conversation_id")
        try:
            said = await calls.call("Carrying on from your computer. What were we saying?",
                                    conversation_id=conversation)
        except RuntimeError as exc:
            return fail(str(exc))
        return ok({"conversation_id": conversation}, f"📱 {said} The call carries on this conversation.")

    @registry.add(
        "continue_on_computer",
        "Carry this conversation on at the computer: the JARVIS screen on the PC switches to it and "
        "listens (any call hangs up). 'continue on my computer'.",
        {"type": "object", "properties": {}},
        category="continue computer pc desktop handoff hand over move conversation",
    )
    async def continue_on_computer(ctx):
        from ...core.events import bus

        conversation = ctx.get("conversation_id")
        bridge = ctx.get("discord")
        calls = getattr(bridge, "calls", None)
        if calls is not None and calls.active:
            conversation = calls.last_conversation or calls.conversation or conversation
            await calls.speak("Okay. Carry on at your computer.")
            await calls.hang_up("Handed over to the computer.")
        orchestrator = ctx.get("orchestrator")
        if orchestrator is not None and conversation:
            orchestrator.active_conversation_id = conversation
        bus.publish("conversation.handoff", {"conversation_id": conversation, "listen": True,
                                             "say": "I'm here. Carry on."}, source="handoff")
        return ok({"conversation_id": conversation},
                  "💻 Over to your computer: the JARVIS screen there has this conversation and is "
                  "listening. If it isn't open, say “Jarvis” there and carry on.")


def _when(iso: Optional[str]) -> str:
    from ...core.util import parse_iso

    try:
        from ...core.util import day_clock

        return day_clock(parse_iso(iso).astimezone()) if iso else "not scheduled"
    except Exception:
        return str(iso)
