"""How JARVIS works, for people who have never used it (2.5): the words and facts of the diagram.

"Show me how you work" opens a picture on the screen (frontend/src/components/HowItWorks.tsx): six steps, from asking to
being answered, what stays on this PC, what goes over the internet, and a request followed all the way through.

Everything it says comes from here, and is worked out from how this copy is set up at that moment: which AI answers and
where it runs, where speech is turned into words, who makes the voice, what asks first. It is made for showing to other
people, so nothing about the owner is in it: no names, places, devices, accounts or addresses.

`picture(facts)` is the whole thing; `facts_now(services)` reads the facts; `in_words(picture)` says it without a screen.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from ..security import vault

logger = logging.getLogger("jarvis.how_it_works")

STEPS = ("you", "hear", "understand", "check", "do", "answer")

# What the picture in the guides shows: nobody's own setup, so where it depends, both ways are named.
ANY_COPY: Dict[str, Any] = {
    "ai": "either", "ai_name": "", "ai_up": True, "hearing": "either", "phone_hearing": True, "voice": "online",
    "wake_word": True, "asks": True, "memory": True, "tools": 0, "allowed": {}, "email": True, "switches": True,
    "ask_first": 0, "requests": 0, "groups": [], "sealed": False,
}

# What the tools are for, by the kind of thing they use ("Show more detail").
_GROUPS = {
    "files": "files and folders", "tasks": "making and keeping things, like lists", "system": "the computer itself",
    "browser": "the web browser", "apps": "other programs", "web": "looking things up", "memory": "remembering",
    "calendar": "the calendar", "email": "email", "media": "music", "remote": "helping from a phone",
    "dev": "writing programs", "code": "writing programs", "github": "writing programs",
}


# ----------------------------------------------------------------------
# the facts
# ----------------------------------------------------------------------
def _ai(orchestrator) -> Dict[str, Any]:
    """Where the AI that answers is: on this PC ("here") or a company's computers ("online"), and whose."""
    if orchestrator is None:
        return {"ai": "here", "ai_name": "", "ai_up": False}
    first = (orchestrator._provider_order() or ["ollama"])[0]
    up = (getattr(orchestrator, "_provider_health", None) or {}).get(first) is not False
    if first in ("ollama", "local_server"):
        return {"ai": "here", "ai_name": "", "ai_up": up}
    name = "Anthropic (Claude)" if first == "anthropic" else ""
    if not name and hasattr(orchestrator, "cloud_config"):
        from ..ai import cloud                              # the public copy's: any provider, with the owner's own key

        chosen = (orchestrator.cloud_config() or {}).get("provider") or ""
        if chosen != "custom":                              # an address of their own isn't for showing
            name = (cloud.PROVIDERS.get(chosen) or {}).get("label") or ""
    return {"ai": "online", "ai_name": name, "ai_up": up}


async def facts_now(services: Dict[str, Any]) -> Dict[str, Any]:
    """How this copy is set up right now. Anything that can't be read is left at the careful answer."""
    facts: Dict[str, Any] = {**ANY_COPY, **_ai(services.get("orchestrator"))}

    store = services.get("settings_store")
    prefs = (await store.get("voice", {}) or {}) if store is not None else {}
    hotword = services.get("hotword")
    status = hotword.status() if hotword is not None else {}
    facts["wake_word"] = bool(status.get("running"))
    # The PC's own microphone and speech program when the wake word is on; otherwise the browser's.
    facts["hearing"] = "here" if status.get("running") and status.get("local_commands") else "browser"
    voice = services.get("voice")
    try:
        facts["phone_hearing"] = bool((await voice._packages(True))[1]) if voice is not None else False
    except Exception:
        logger.debug("couldn't tell whether speech is understood here", exc_info=True)
        facts["phone_hearing"] = False
    engine = prefs.get("tts_engine", "edge")
    facts["voice"] = ("off" if engine == "off" or prefs.get("enabled") is False
                      else "browser" if engine == "browser" else "online")

    confirmations = services.get("confirmations")
    facts["asks"] = bool(await confirmations.needs_confirmation("high")) if confirmations is not None else True
    memory = services.get("memory")
    facts["memory"] = bool(await memory.enabled()) if memory is not None else False

    registry, permissions = services.get("registry"), services.get("permissions")
    facts["tools"] = len(registry.names()) if registry is not None else 0
    asked = [risk for risk in ("medium", "high", "critical")
             if confirmations is None or await confirmations.needs_confirmation(risk)]
    facts.update(_counted(registry, asked))
    facts["switches"] = not all_granted()
    facts["sealed"] = vault.active()
    allowed = {}
    for example in EXAMPLES:
        tool = registry.get(example["tool"]) if registry is not None and example["tool"] else None
        if tool is not None and tool.permission and permissions is not None:
            allowed[example["id"]] = bool(permissions.allowed(tool.permission))
    facts["allowed"] = allowed
    email = services.get("email")
    facts["email"] = bool(email is not None and getattr(email, "connected", False))
    return facts


def all_granted() -> bool:
    from ..core import permissions

    return bool(permissions.ALL_GRANTED)


def _counted(registry: Any, asked: List[str]) -> Dict[str, Any]:
    """What "Show more detail" counts, from the tools this copy really has."""
    if registry is None:
        return {}
    from collections import Counter

    from ..ai.tools.registry import ALWAYS_ASK
    from ..ai.understand import commands

    tools = [t for t in (registry.get(name) for name in registry.names()) if t is not None]
    groups = Counter(_GROUPS[kind] for kind in (str(getattr(t, "permission", "") or "").split(".")[0] for t in tools) if kind in _GROUPS)
    return {"ask_first": sum(1 for t in tools if str(getattr(t, "risk", "low")) in asked or getattr(t, "name", "") in ALWAYS_ASK),
            "requests": len({tool for _say, tool in commands(registry)}),
            "groups": [[label, count] for label, count in groups.most_common(5)]}


# ----------------------------------------------------------------------
# a request, followed through
# ----------------------------------------------------------------------
# `tool`: what really runs, so a switch that's off here is said. `ai`: does the AI have a part in it?
EXAMPLES: List[Dict[str, Any]] = [
    {"id": "list", "say": "Add milk to my shopping list", "tool": "add_to_checklist", "ai": False, "online": False},
    {"id": "weather", "say": "What's the weather?", "tool": "weather", "ai": True, "online": True},
    {"id": "email", "say": "Email Sam that I'm running late", "tool": "send_email", "ai": True, "online": True},
    {"id": "question", "say": "Why is the sky blue?", "tool": "", "ai": True, "online": False},
    {"id": "delete", "say": "Delete all my files", "tool": "delete_file", "ai": True, "online": False},
]


def _example(example: Dict[str, Any], facts: Dict[str, Any]) -> Dict[str, Any]:
    key = example["id"]
    ai = {"here": "the AI on this PC", "online": "the AI", "either": "the AI"}[facts["ai"]]
    said = {
        "you": f"Somebody says: “{example['say']}”",
        "hear": "The sound of the voice is turned into those words.",
        "understand": {
            "list": "JARVIS knows this kind of request by heart, so it doesn't even need the AI.",
            "weather": f"{_cap(ai)} reads the words and picks the right tool: the weather one.",
            "email": f"{_cap(ai)} works out that this is an email, who it's for, and writes it.",
            "question": f"{_cap(ai)} reads the question. It's something it has learned about, so it can answer.",
            "delete": f"{_cap(ai)} reads the words and works out that this would delete files.",
        }[key],
        "check": {
            "list": "Adding to a list can't do any harm, so it goes straight ahead.",
            "weather": "Looking things up on the internet is allowed, so it goes ahead.",
            "email": "Sending an email is a big step, so it shows the email and waits. Nothing goes out until somebody says yes.",
            "question": "Nothing on the PC is being used or changed, so there's nothing to ask about.",
            "delete": "Deleting is a big step, so it stops here, shows what would go, and waits. This time somebody says no.",
        }[key],
        "do": {
            "list": "The list tool writes “milk” on the shopping list, which is kept on this PC.",
            "weather": "The weather tool asks a weather website for today's forecast.",
            "email": "After the yes, the email tool sends it from the owner's own email account.",
            "question": "No tool is needed for this one.",
            "delete": "Nothing is deleted. Without a yes, it never gets this far.",
        }[key],
        "answer": {
            "list": "“Added milk to Shopping.”",
            "weather": "Something like: “It's 18 degrees and cloudy, with rain later.”",
            "email": "“Sent.” It only says so once the email has really gone.",
            "question": "A short explanation, in plain words: “Sunlight is scattered by the air, and blue scatters the most.”",
            "delete": "It says that nothing was deleted.",
        }[key],
    }
    stops = key == "delete" and facts["asks"]
    if key == "delete" and not facts["asks"]:           # the owner switched asking first off: then it wouldn't wait
        said["check"] = "Asking first has been switched off here, so it wouldn't wait for a yes."
        said["do"] = "What it deletes goes into a trash folder of its own, so it can be put back."
        said["answer"] = "It says what it moved there."
    off = facts["allowed"].get(key) is False            # this copy would stop at the check, so that's what is shown
    if off:
        said["check"] = "That kind of job is switched off here, so it stops and doesn't do it."
        said["do"] = "Nothing is done."
        said["answer"] = "It says that this is switched off, instead of pretending it worked."
    online = []
    if facts["hearing"] == "browser":
        online.append("hear")
    if example["ai"] and facts["ai"] == "online":
        online.append("understand")
    if example["online"] and not off:
        online.append("do")
    if facts["voice"] == "online":
        online.append("answer")
    note = ""
    if off:
        note = ("The owner can switch it on. Even then, it asks for a yes first." if stops else
                "The owner can switch it on. Then this goes all the way through.")
    elif stops:
        note = "With a yes, they go into a trash folder first, so they can still be put back."
    elif key == "email" and not facts["email"]:
        note = "This one needs an email account connected first. There isn't one here yet, so JARVIS would say that."
    return {"id": key, "say": example["say"], "steps": said, "online": online,
            "skips": ["do"] if key == "question" or stops or off else [],
            "waits": ["check"] if (key == "email" or stops) and not off else [],
            "off": off, "stops": stops and not off, "note": note}


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


# ----------------------------------------------------------------------
# the picture
# ----------------------------------------------------------------------
def picture(facts: Dict[str, Any]) -> Dict[str, Any]:
    """Everything the diagram shows, in everyday words."""
    ai, hearing, voice = facts["ai"], facts["hearing"], facts["voice"]
    whose = f", from {facts['ai_name']}," if facts.get("ai_name") else ""

    hear = ("A program on this PC turns the sound into written words. The sound isn't sent anywhere."
            if hearing == "here" else
            "With the wake word switched on, or from a phone, a program on the PC turns the sound into written words. "
            "Otherwise the web browser does it, and Chrome and Edge send the sound to the company that makes them."
            if hearing == "either" else
            "The web browser turns the sound into written words. Chrome and Edge do that by sending the sound to the "
            "company that makes them."
            + (" From a phone, this PC does it by itself." if facts["phone_hearing"] else ""))
    hear += " If you type, this step is skipped."

    think = {"here": "That AI runs on this PC, so your words stay here.",
             "online": f"That AI{whose} runs on a company's computers, so your words are sent there over the internet.",
             "either": "That AI can run on the PC itself, or be an online one that the owner picks. Only with an online one "
                       "do your words leave the PC."}[ai]
    if not facts["ai_up"]:
        think += " It isn't answering right now, so only the requests JARVIS knows by heart work."

    tools = f"{facts['tools']} tools" if facts["tools"] else "lots of tools"
    speak = {"online": " Its voice is made by an online Microsoft service, so the words it says are sent there and come back "
                       "as sound.",
             "browser": " The web browser reads the answer out loud.",
             "off": " Its voice is switched off, so the answer is only on the screen."}[voice]

    steps = [
        {"id": "you", "title": "You ask", "short": "Say it or type it, on the PC or a phone",
         "detail": "Talk to it like you would to a person. There are no special words to learn."
                   + (" Say its name and it starts listening; until then, it only waits for its name."
                      if facts["wake_word"] else ""),
         "online": None},
        {"id": "hear", "title": "It listens", "short": "Your voice becomes written words", "detail": hear,
         "online": {"title": "Your browser's maker", "short": "turns sound into words"} if hearing == "browser" else
         {"title": "Or the browser's maker", "short": "with the wake word off"} if hearing == "either" else None},
        {"id": "understand", "title": "It understands", "short": "It works out what you mean",
         "detail": "Simple requests it knows by heart. For the rest, an AI reads your words and works out what you want: a "
                   "program that has learned from a huge amount of writing. " + think,
         "online": {"title": "The AI", "short": facts.get("ai_name") or "a company's computers"} if ai == "online" else
         {"title": "Or an online AI", "short": "if the owner picks one"} if ai == "either" else None},
        {"id": "check", "title": "It checks", "short": "Is it allowed? Should it ask first?",
         "detail": ("The owner decides what JARVIS may use, with an on/off switch for each kind of thing: email, files, the "
                    "camera. If a switch is off, it won't do it. " if facts["switches"] else
                    "It looks at what it's about to do. Small things go ahead, because the owner has allowed them. ")
                   + ("Big steps, like sending an email or deleting a file, wait for a yes first." if facts["asks"] else
                      "Sending an email always waits for a yes first."),
         "online": None},
        {"id": "do", "title": "It does it", "short": "With the right tool for the job",
         "detail": f"JARVIS has {tools}, each for one kind of job: one sets timers, one looks up the weather, one opens "
                   "programs. The AI picks, and the tool does the work. Only some jobs need the internet.",
         "online": {"title": "Websites and apps", "short": "only if the job needs them"}},
        {"id": "answer", "title": "It answers", "short": {
            "online": "On the screen and out loud", "browser": "On the screen and out loud", "off": "On the screen"}[voice],
         "detail": "It tells you what really happened. If something didn't work, it says that too." + speak,
         "online": {"title": "Voice service", "short": "Microsoft, makes it talk"} if voice == "online" else None},
    ]
    more = _more(facts)
    for number, step in enumerate(steps, 1):
        step["number"] = number
        step["more"] = more[step["id"]]

    memory = {
        "title": "It remembers",
        "short": "What you've told it" if facts["memory"] else "Switched off",
        "detail": ("Things you've told it before, like your favourite team, so you don't have to repeat yourself. They're "
                   "kept on this PC, and you can ask to see them or have them forgotten."
                   + (" The ones that matter for a question are sent to the online AI along with it." if ai == "online" else "")
                   if facts["memory"] else "Remembering is switched off here, so it isn't keeping new things about you."),
        "on": facts["memory"], "more": more["memory"],
    }

    used = [step["title"].replace("It ", "") for step in steps if step["online"] and step["id"] != "do"]
    if ai == "either":
        sums_up = "Most of it happens on the PC itself. The internet is only used for the parts with a dashed line."
    elif not used:
        sums_up = "Everything happens on this PC, except jobs that need the internet themselves, like the weather."
    else:
        parts = {"listens": "hearing you", "understands": "thinking", "answers": "its voice"}
        named = [parts[u] for u in used]
        # An online AI also gets what it needs from the memory: "the rest stays here" alone would hide that.
        along = " What it remembers goes along when the AI needs it." if ai == "online" and facts["memory"] else ""
        sums_up = (f"The internet is used for {_and(named)}, and for jobs that need it themselves, like the weather.{along} "
                   "The rest stays on this PC.")
    return {
        "title": "How JARVIS works",
        "lead": "JARVIS is a helper that lives on a computer. You ask for something in your own words, and it does it.",
        "steps": steps, "memory": memory, "sums_up": sums_up, "numbers": _numbers(facts),
        "zones": {"pc": "On this PC" if ai != "either" else "On the PC", "online": "On the internet"},
        "examples": [_example(example, facts) for example in EXAMPLES],
    }


def _numbers(facts: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Counted just now, for "Show more detail" with the whole picture in view."""
    shown = [(facts["tools"], "tools"), (facts["ask_first"], "of them ask for a yes first"),
             (facts["requests"], "kinds of request it knows")]
    return [{"value": value, "label": label} for value, label in shown if value]


def _more(facts: Dict[str, Any]) -> Dict[str, List[str]]:
    """A little further into each step, for people who want it. Still no words that only a programmer knows."""
    groups = [f"{count} for {label}" for label, count in facts["groups"]]
    return {
        "you": ["Buttons and menus go the same way as words: every step after this one is the same for them.",
                "On a phone it's a web page. The work still happens on the PC."],
        "hear": (["It listens for its name on the PC itself. Until it hears it, nothing is kept."] if facts["wake_word"] else [])
                + ["Only the written words go on to the next step, not the sound."],
        "understand": [
            "First it compares your words with the requests it knows by heart.",
            (f"If none of them fit, the AI gets a list of the {facts['requests']} kinds of request there are and picks one, or none."
             if facts["requests"] else "If none of them fit, the AI gets a list of what JARVIS can do and picks one, or none."),
            "Then a second check, without the AI, looks at whether your words really asked for that. If not, it isn't done."],
        "check": ([f"{facts['ask_first']} of its {facts['tools']} tools wait for a yes."] if facts["ask_first"] else [])
                 + ["Everything it does is written down in a log, so the owner can look back at it.",
                    "The yes has to come from a person. If nobody answers, that counts as a no."],
        "do": ([f"Among them: {_and(groups)}."] if groups else [])
              + ["A tool can only do its own job. The one that sets timers can't open a file."],
        "answer": ["The tool reports what happened, and the answer is made from that.",
                   "Asked something else meanwhile? It keeps the last part of the conversation in mind, so “and tomorrow?” works."],
        "memory": ["It's kept in JARVIS's own file on the PC."
                   + (" That file is locked with a key that belongs to the owner's Windows account, so a copy of it can't be read."
                      if facts["sealed"] else "")],
    }


def _and(words: List[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def in_words(shown: Dict[str, Any]) -> str:
    """The same without a screen: on Discord, or when JARVIS isn't open anywhere."""
    lines = [shown["lead"], ""]
    lines += [f"{step['number']}. **{step['title']}.** {step['detail']}" for step in shown["steps"]]
    lines += ["", f"**{shown['memory']['title']}.** {shown['memory']['detail']}", "", shown["sums_up"]]
    return "\n".join(lines)


async def now(services: Dict[str, Any]) -> Dict[str, Any]:
    return picture(await facts_now(services))


def spoken(shown: Optional[Dict[str, Any]] = None) -> str:
    """With the picture on the screen: short, because this is also said out loud."""
    return ("It's on your screen. You ask, I turn your voice into words, I work out what you mean, I check that I'm allowed, "
            "I do it, and I tell you how it went. Pick a request there to follow it all the way through.")
