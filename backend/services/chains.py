"""Multi-step actions (3.0): one thing said runs a chain of steps. "Set up for homework" opens Classroom, starts
study mode for 45 minutes and plays the study playlist.

A chain is an automation whose trigger is what's said (trigger kind "phrase"), so it's listed, edited, stopped and
kept in the run history with the rest (the Automations panel). It's made from a sentence --

    "when I say set up for homework, open Google Classroom, start study mode for 45 minutes and play my study playlist"
    "make a routine called movie night: dim the lights, then put on Netflix"

-- read by rules, not guessed, and shown to the owner before it's saved. Saying the phrase later runs each step as
if the owner had said it, one after the other, so every step goes through the same permissions and asks the same
questions it would on its own. Each step's progress shows as it goes ("stop" stops it), a step that fails doesn't
stop the rest, and when it ends the conversation gets what each step really answered -- nothing is said to be done
that its step didn't say it did.
"""
from __future__ import annotations

import asyncio
import contextvars
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from ..core.events import bus
from ..core.util import truncate

logger = logging.getLogger("jarvis.chains")

KIND = "phrase"
MAX_STEPS = 12
# The routines a run is inside of: a routine's own steps never start it again.
_inside: "contextvars.ContextVar[frozenset]" = contextvars.ContextVar("jarvis_inside_chain", default=frozenset())

_QUOTE = "\"'“”‘’"
_DEFINE = (
    re.compile(r"^(?:when(?:ever)?|each\s+time|every\s+time|if)\s+i\s+(?:say|tell\s+you(?:\s+to)?|ask\s+(?:you\s+)?(?:to|for))\s+"
               r"(?P<phrase>[" + _QUOTE + r"][^" + _QUOTE + r"]{2,60}[" + _QUOTE + r"]|[^,:]{2,60}?)\s*[,:]\s*(?P<steps>.+)$", re.I),
    re.compile(r"^(?:make|create|set\s+up|add|save)\s+(?:me\s+)?(?:a|an)\s+(?:new\s+)?(?:routine|chain|shortcut|sequence|"
               r"multi-?step\s+(?:action|command))\s+(?:called|named)\s+(?P<phrase>[" + _QUOTE + r"]?[^,:" + _QUOTE + r"]{2,60}[" + _QUOTE + r"]?)"
               r"\s*(?:[,:]|that|which|to)\s*(?P<steps>.+)$", re.I),
    re.compile(r"^(?P<phrase>[" + _QUOTE + r"][^" + _QUOTE + r"]{2,60}[" + _QUOTE + r"])\s+(?:means|should\s+mean|is)\s*:?\s*(?P<steps>.+)$", re.I),
)
# Where one step ends and the next begins.
_JOINS = re.compile(r"\s*(?:[;,]\s*(?:and\s+)?(?:then\s+)?|\s+and\s+then\s+|\s+then\s+|\s+after\s+that\s*,?\s+|"
                    r"\s+and\s+also\s+|\.\s+(?:then\s+)?)", re.I)
_FILLER = re.compile(r"^(?:and|then|also|after\s+that|next|finally|lastly|first(?:ly)?|please)[\s,]+", re.I)


def _job_word():
    from ..ai.steps import ACTION
    return ACTION


def normal(text: str) -> str:
    """How a phrase is compared: "Jarvis, set up for homework please!" is "set up for homework"."""
    said = " ".join((text or "").lower().replace("’", "'").split())
    said = re.sub(r"[" + _QUOTE + r"]", "", said)
    said = re.sub(r"^(?:(?:hey|ok|okay|yo)[,\s]+)?(?:jarvis[,:!]?\s*)?", "", said)
    said = re.sub(r"^(?:(?:please|can\s+you|could\s+you|would\s+you|let'?s|time\s+to)\s+)+", "", said)
    said = said.strip(" .!?,")
    said = re.sub(r"(?:[\s,]+(?:please|jarvis|now|thanks?|thank\s+you))+$", "", said)
    return said.strip(" .!?,")


def split(steps: str) -> List[str]:
    """"open Classroom, start study mode for 45 minutes and play my study playlist" is three steps."""
    out: List[str] = []
    job = _job_word()
    for piece in _JOINS.split(steps or ""):
        for part in re.split(r",?\s+and\s+(?=(?:please\s+)?" + job + r"\b)", piece, flags=re.I):
            part = _FILLER.sub("", part.strip(" .;,")).strip(" .;,")
            if part:
                out.append(part)
    return out


def understood(text: str) -> Optional[Tuple[str, List[str]]]:
    """(the phrase, its steps) for a sentence that makes a chain, or None."""
    said = " ".join((text or "").strip().replace("’", "'").split())
    said = re.sub(r"^(?:(?:hey|ok|okay)[,\s]+)?(?:jarvis[,:]?\s+)?(?:(?:please|can\s+you|could\s+you)\s+)?", "", said, flags=re.I)
    for pattern in _DEFINE:
        found = pattern.match(said)
        if not found:
            continue
        phrase = normal(found.group("phrase"))
        steps = split(found.group("steps"))
        if len(phrase) < 3 or not steps or len(steps) > MAX_STEPS:
            return None
        return phrase, steps        # one step is fine too: "when I say goodnight, turn off the lights"
    return None


def chain_actions(steps: List[str]) -> List[Dict[str, Any]]:
    return [{"kind": "command", "text": step, "notify": False, "chain": True, "stop_on_error": False} for step in steps]


def says(phrase: str, steps: List[str]) -> str:
    return f"When you say “{phrase}”: " + "; ".join(f"{i + 1}. {s}" for i, s in enumerate(steps))


class Chains:
    def __init__(self, services: Dict[str, Any]) -> None:
        self.services = services
        self._reports: Dict[str, asyncio.Task] = {}
        self._mine: Dict[str, Dict[str, Any]] = {}          # run id -> {"name", "steps", "done"}
        self._unsubscribe = None

    def _follow(self) -> None:
        """The screen's work card follows a routine step by step (chain.started / .progress / .finished)."""
        if self._unsubscribe is None:
            self._unsubscribe = bus.subscribe("automation.step", self._on_step)

    async def _on_step(self, event) -> None:
        data = event.data or {}
        run = self._mine.get(data.get("run_id", ""))
        if run is None:
            return
        if data.get("status") == "running":
            run["step"] = data.get("step") or run.get("step", "")
        elif data.get("kind") not in ("if", "sequence"):
            run["done"] = run.get("done", 0) + 1
            run.setdefault("ended", []).append(data.get("status", ""))   # what a stopped run did before it stopped
        total = max(1, len(run["steps"]))
        bus.publish("chain.progress", {"id": data["run_id"], "name": run["name"], "step": _step_words(run.get("step", "")),
                                       "done": run["done"], "steps": total, "progress": min(1.0, run["done"] / total)},
                    source="chains")

    @property
    def engine(self):
        return self.services.get("automations")

    async def all(self) -> List[Dict[str, Any]]:
        engine = self.engine
        if engine is None:
            return []
        return [a for a in await engine.list() if (a.get("trigger") or {}).get("kind") == KIND]

    async def find(self, message: str, any_state: bool = False) -> Optional[Dict[str, Any]]:
        """The chain this is the phrase of, when it's said by itself. Never one a step is already inside of."""
        said = normal(message)
        if not said or len(said) > 80:
            return None
        asked = re.sub(r"^(?:run|do|start|play|go|use)\s+(?:my\s+|the\s+)?(.+?)(?:\s+(?:routine|chain|shortcut|steps))?$", r"\1", said)
        for chain in await self.all():
            if not any_state and (not chain.get("enabled", True) or chain["id"] in _inside.get()):
                continue
            phrases = [normal(p) for p in (chain.get("trigger") or {}).get("phrases") or []]
            if said in phrases or asked in phrases or normal(chain.get("name", "")) in (said, asked):
                return chain
        return None

    async def make(self, phrase: str, steps: List[str]) -> Dict[str, Any]:
        engine = self.engine
        if engine is None:
            raise RuntimeError("Automations aren't available.")
        phrase, steps = normal(phrase), [s for s in (steps or []) if s.strip()][:MAX_STEPS]
        if len(phrase) < 3 or not steps:
            raise ValueError("A chain needs something to say and at least one step.")
        for chain in await self.all():
            if normal(chain.get("name", "")) == phrase or phrase in [normal(p) for p in chain["trigger"].get("phrases") or []]:
                return await engine.update(chain["id"], actions=chain_actions(steps), description=says(phrase, steps),
                                           trigger={"kind": KIND, "phrases": [phrase]}, enabled=True)
        return await engine.create(phrase[:1].upper() + phrase[1:], {"kind": KIND, "phrases": [phrase]},
                                   chain_actions(steps), description=says(phrase, steps))

    async def run(self, chain: Dict[str, Any], conversation_id: Optional[str] = None) -> Dict[str, Any]:
        """Start it, and report each step's real answer in the conversation when it ends."""
        engine, orchestrator = self.engine, self.services.get("orchestrator")
        if engine is None:
            raise RuntimeError("Automations aren't available.")
        steps_conversation = None
        if orchestrator is not None:
            steps_conversation = await orchestrator.ensure_conversation(None)
            try:
                await self.services["db"].execute("UPDATE conversations SET title = ? WHERE id = ?",
                                                  (f"Steps of “{truncate(chain['name'], 50)}”", steps_conversation))
            except Exception:
                pass
        # Its steps share one conversation of their own; their answers come in the report, not one note each.
        record = {**chain, "actions": [{**a, "conversation_id": steps_conversation, "notify": False}
                                       if a.get("kind") == "command" else a for a in chain.get("actions") or []]}
        token = _inside.set(_inside.get() | {chain["id"]})     # the run's task is made now, and keeps this
        try:
            run_id = engine.start_run(record, None, via="said")
        finally:
            _inside.reset(token)
        task = engine._live[run_id]["task"]
        steps = [a.get("text") or a.get("kind") for a in chain.get("actions") or []]
        self._mine[run_id] = {"name": chain["name"], "steps": steps, "done": 0, "step": steps[0] if steps else ""}
        self._follow()
        bus.publish("chain.started", {"id": run_id, "name": chain["name"], "step": steps[0] if steps else "",
                                      "steps": len(steps)}, source="chains")
        self._reports[run_id] = asyncio.ensure_future(self._report(task, chain, conversation_id, run_id))
        return {"run_id": run_id, "steps": [a.get("text") or a.get("kind") for a in chain.get("actions") or []]}

    async def _report(self, task: "asyncio.Task", chain: Dict[str, Any], conversation_id: Optional[str],
                      run_id: str = "") -> None:
        try:
            outcome = await asyncio.shield(task)
        except (asyncio.CancelledError, Exception):
            outcome = {"status": "stopped", "results": []}
        if not outcome.get("results"):
            # Stopped part-way, the engine has no results: the steps' own events say what ended, and how.
            await asyncio.sleep(0.05)                                # their last events are still on the bus
            ended = (self._mine.get(run_id) or {}).get("ended") or []
            outcome = {**outcome, "results": [{"status": status} for status in ended]}
        self._mine.pop(run_id, None)
        self._reports.pop(run_id, None)
        status = outcome.get("status", "")
        bus.publish("chain.finished", {"id": run_id, "name": chain["name"], "status": status,
                                       "ok": status == "fired"}, source="chains")
        text = report(chain, outcome)
        notifications = self.services.get("notifications")
        if notifications is not None:
            # In the list, and said out loud if proactive mode speaks up when work is done.
            words = {"fired": "is done", "partial": "is done, but not every step worked", "failed": "didn't work",
                     "stopped": "was stopped", "not_approved": "was stopped: not approved"}.get(status, "is done")
            try:
                await notifications.create(title=f"Routine: {truncate(chain['name'], 60)}", body=text[:900],
                                           priority="normal", source="routine", say=f"{chain['name']} {words}.")
            except Exception:
                logger.debug("couldn't add the routine's notification", exc_info=True)
        orchestrator = self.services.get("orchestrator")
        if orchestrator is not None and conversation_id and hasattr(orchestrator, "say_later"):
            try:
                await orchestrator.say_later(conversation_id, text, source="chain")
            except Exception:
                logger.debug("couldn't post what the chain did", exc_info=True)

    async def stop_chains(self) -> int:
        """Stop the chains running now (not other automations)."""
        engine = self.engine
        if engine is None:
            return 0
        mine = {c["id"] for c in await self.all()}
        return sum(engine.stop_automation(i) for i in {r["automation_id"] for r in engine.live()} if i in mine)

    async def close(self) -> None:
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        for task in list(self._reports.values()):
            task.cancel()


def _step_words(says: str) -> str:
    """The engine describes a step as 'Run as if said: "open Classroom"': the card shows "open Classroom"."""
    found = re.search(r"[“\"]([^”\"]+)[”\"]", says or "")
    return found.group(1) if found else (says or "")


def report(chain: Dict[str, Any], outcome: Dict[str, Any]) -> str:
    """What each step really did, from its own answer."""
    steps = [a.get("text") or a.get("kind") for a in chain.get("actions") or []]
    results = outcome.get("results") or []
    lines = []
    for index, step in enumerate(steps):
        result = results[index] if index < len(results) else None
        if result is None:
            lines.append(f"⏹ {step}: not done (stopped before it)" if outcome.get("status") == "stopped"
                         else f"– {step}: not done")
            continue
        answer = " ".join(str(result.get("reply") or result.get("message") or "").split())
        first = re.split(r"(?<=[.!?])\s", answer, maxsplit=1)[0] if answer else ""
        mark = "✗" if result.get("status") == "error" else "⏹" if result.get("status") == "stopped" else "✓"
        lines.append(f"{mark} {step}" + (f": {truncate(first, 160)}" if first else ""))
    head = {"stopped": f"Stopped “{chain['name']}”.", "failed": f"“{chain['name']}” didn't work.",
            "partial": f"“{chain['name']}” is done, but not every step worked."}.get(outcome.get("status"), f"“{chain['name']}” is done.")
    return head + "\n" + "\n".join(lines)
