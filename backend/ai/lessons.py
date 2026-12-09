"""Learning from being corrected.

"Skip this" -- and JARVIS skipped the reminder instead of the song. "No, I
meant the next song." Until now that correction did the right thing once and
taught nothing: the next "skip this" went wrong the same way.

Now, the moment the owner corrects JARVIS:

* **It does what they meant**, straight away, as the request.
* **It learns only if that worked.** The lesson is kept only when the
  corrected request really ran a command (and a different one from the first
  time) -- a correction that also failed teaches nothing. Learning "skip this
  means skip the song" from a song that didn't skip would be learning a lie.
* **It says what it learned**: “Got it: next time “skip this” means “skip to
  the next song”.” -- and how to undo it.
* **It uses it.** The same words next time go straight to what was meant; and
  each lesson becomes one more worked example for the step that works out
  which command a request means, so wordings close to it improve too.
* **"No, don't…" / "always…" become standing rules**, given to the model with
  any request they bear on.
* **Every lesson can be seen and forgotten**: "what have you learned from me",
  "forget that lesson", or the list in the Memory panel.

Not a correction: "no" answering a question JARVIS asked ("Want me to research
that?" -- "no, thanks"), or anything said long after.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from ..core.util import new_id, now_iso, truncate

logger = logging.getLogger("jarvis.lessons")

TURN_FRESH_S = 15 * 60              # a correction is about what just happened
MAX_EXAMPLES = 30                    # learned wordings shown to the understanding step
MAX_RULES_IN_PROMPT = 4

_LEAD = (r"(?:no+|nope|nah|wrong|incorrect|not\s+that(?:\s+one)?|that'?s\s+(?:not\s+(?:what\s+i\s+(?:meant|mean|"
         r"asked(?:\s+for)?|wanted|said)|it|right|correct)|wrong)|you\s+(?:got\s+(?:it|that)\s+wrong|misunderstood"
         r"(?:\s+me)?|misheard(?:\s+me)?))")
_I_MEANT = r"i\s+(?:meant|mean|wanted(?:\s+you\s+to)?|asked(?:\s+you)?(?:\s+to|\s+for)?|said)\b"
# "no, I meant X" / "that's not what I asked, X" / "I meant X"
_CORRECTED = re.compile(rf"^{_LEAD}[\s,.!:;—-]+(?:{_I_MEANT}\s*[:,]?\s*)?(?P<rest>.+)$|^{_I_MEANT}\s*[:,]?\s*(?P<rest2>.+)$",
                        re.I)
# "that's not what I meant" on its own: ask what was.
_BARE = re.compile(rf"^(?:no+[\s,.!]+)?{_LEAD}[\s.!]*$", re.I)
# "no, always use the app" / "no, never do that again": a standing rule for next time. Durable
# wording only -- "no, don't remind me about that" is a request about this once, not a rule.
_RULE = re.compile(r"^(?:never|always|next\s+time|from\s+now\s+on|in\s+(?:the\s+)?future|from\s+here\s+on)\b"
                   r"|^(?:please\s+)?(?:don'?t|do\s+not)\b.*\b(?:ever|again|anymore|any\s+more|in\s+(?:the\s+)?"
                   r"future|next\s+time)\b"
                   r"|^stop\s+\w+ing\b", re.I)
# Just "no" / "no thanks": declining, not correcting.
_DECLINE = re.compile(r"^(?:thanks|thank\s+you|that'?s\s+(?:ok|okay|fine|all)|i'?m\s+good|not\s+now|nevermind|never\s+mind"
                      r"|forget\s+it|no\s+need|leave\s+it|maybe\s+later|later)\b", re.I)

_FORGET = re.compile(
    r"^(?:please\s+)?(?:forget|unlearn|delete|remove|undo|drop)\s+(?:that|the\s+last|this)\s+lesson$"
    r"|^(?:please\s+)?(?:forget|unlearn|delete|remove|drop)\s+lesson\s+(?:number\s+)?(?P<n>\d{1,3})$"
    r"|^(?:please\s+)?(?:forget|unlearn|delete|remove|clear|drop)\s+(?:all\s+(?:of\s+)?)?(?:your|the|my)?\s*lessons$", re.I)
_LIST = re.compile(
    r"^(?:what\s+(?:have\s+you|did\s+you)\s+learn(?:ed|t)?(?:\s+from\s+(?:me|my\s+corrections))?"
    r"|(?:show|list)\s+(?:me\s+)?(?:your|the|my)\s+lessons|what\s+are\s+your\s+lessons|your\s+lessons)$", re.I)


def normalise(text: str) -> str:
    """The words, as compared for "the same thing said again"."""
    said = (text or "").lower().replace("’", "'").replace("‘", "'")
    said = re.sub(r"^(?:hey\s+)?jarvis[,!.]?\s+", "", said.strip())
    said = re.sub(r"[^\w\s']", " ", said)
    said = re.sub(r"\b(?:please|for\s+me|thanks|thank\s+you|now|jarvis)\b", " ", said)
    return " ".join(said.split())


def correction_of(message: str, previous_reply: str = "", acted: bool = True) -> Optional[Tuple[str, str]]:
    """("meant", X) / ("rule", text) / ("ask", "") for a correction, else None.

    `acted`: whether JARVIS did (or tried) something for the last request. If it
    only talked, a bare "no, ..." is more likely disagreement than a correction,
    so only "I meant ..." / "that's not what I asked ..." count."""
    said = " ".join((message or "").replace("’", "'").split()).strip()
    if not said or len(said) > 400:
        return None
    if re.fullmatch(r"(?:no+|nope|nah)[\s.!]*", said, re.I):
        return None                                 # a bare "no" declines; it doesn't say what was wrong
    if _BARE.match(said.rstrip("?")):
        return "ask", ""
    m = _CORRECTED.match(said)
    if m is None:
        return None
    rest = (m.group("rest") or m.group("rest2") or "").strip(" .,!")
    if not rest or _DECLINE.match(rest):
        return None
    explicit = bool(re.match(rf"^{_I_MEANT}", said, re.I) or re.search(rf"{_I_MEANT}", said[:40], re.I)
                    or not re.match(r"^no+\b|^nope\b|^nah\b", said, re.I))
    # A bare "no, ..." answering a question JARVIS asked is an answer, not a correction.
    if not explicit and (not acted or (previous_reply or "").rstrip().endswith("?")):
        return None
    if _RULE.match(rest):
        return "rule", rest[:1].upper() + rest[1:]
    if _STATEMENT.match(rest):
        return None                 # "no, it's at 3": a fact put right, for the model -- not another request
    return "meant", rest


# "it's at 3", "that was yesterday", "she's my sister": correcting a fact, not asking for something else.
_STATEMENT = re.compile(r"^(?:it|that|this|he|she|they|we|there|those|these)(?:'s|'re|'d|\s+(?:is|was|are|were|"
                        r"has|have|had|will|would|did|does|isn'?t|wasn'?t|aren'?t|weren'?t|doesn'?t|didn'?t))\b"
                        r"|^i(?:'m|'ve|\s+am|\s+was|\s+have|\s+had)\b", re.I)
# Commands that keep or drop what the owner said: a correction that ends in one of these
# put a fact right; it isn't what their first words meant.
NOT_A_MEANING = frozenset({"remember", "remember_scoped", "forget", "memory", "memory_cleanup", "memory_explain",
                           "list_lessons", "forget_lesson", "set_personality", "undo_setting",
                           "ask_specialist"})


def declined(text: str) -> bool:
    """ "Never mind" in answer to "what did you mean?" """
    said = " ".join((text or "").replace("’", "'").split()).strip(" .!?")
    return bool(re.fullmatch(r"(?:no+|nope|nah|nothing|none|neither)", said, re.I) or _DECLINE.match(said))


_FRAGMENT = re.compile(r"^(?:the|a|an|my|your|that|this|these|those|its|one|other|another|just|only|both)\b", re.I)
_POINTER = re.compile(r"\b(?:it|this|that|them|those|these|one)\b(?!.*\b(?:it|this|that|them|those|these|one)\b)",
                      re.I)


def runnable(said: str, meant: str) -> str:
    """What to run: their corrected request, or -- for a fragment like "the song" -- it put into what
    they first said: "skip this" + "the song" is "skip the song"."""
    words = meant.split()
    if not (len(words) <= 2 or (len(words) <= 3 and _FRAGMENT.match(meant))):
        return meant
    if _POINTER.search(said):
        return _POINTER.sub(meant, said, count=1)
    return f"{said.rstrip(' .!?')}, I mean {meant}"


def lessons_said(message: str) -> Optional[Tuple[str, Optional[int]]]:
    """("list", None) / ("forget", n or None) / ("forget_all", None) for talk about the lessons."""
    said = " ".join((message or "").replace("’", "'").split()).strip(" .!?")
    if _LIST.match(said):
        return "list", None
    m = _FORGET.match(said)
    if m is None:
        return None
    if re.search(r"\blessons$", said, re.I):
        return "forget_all", None
    return "forget", (int(m.group("n")) if m.group("n") else None)


class Lessons:
    def __init__(self, db) -> None:
        self.db = db
        # The last request in each conversation, and what ran for it.
        self._turns: Dict[str, Dict[str, Any]] = {}
        # "That's not what I meant" -- waiting to hear what was.
        self.pending: Dict[str, Dict[str, Any]] = {}

    # -- what just happened ---------------------------------------------------------------------
    def remember_turn(self, conversation_id: str, said: str, ran: List[str], failed: List[str],
                      reply: str) -> None:
        if conversation_id:
            self._turns[conversation_id] = {"said": said, "ran": list(ran), "failed": list(failed),
                                            "reply": reply or "", "at": time.monotonic()}

    def last_turn(self, conversation_id: Optional[str]) -> Optional[Dict[str, Any]]:
        turn = self._turns.get(conversation_id or "")
        if turn and time.monotonic() - turn["at"] <= TURN_FRESH_S:
            return turn
        return None

    # -- keeping them -----------------------------------------------------------------------------------
    async def all(self) -> List[Dict[str, Any]]:
        return await self.db.fetch_all("SELECT * FROM lessons ORDER BY created_at ASC, rowid ASC")

    async def learn_meaning(self, said: str, meant: str, tool: str, wrong_tool: str,
                            conversation_id: str = "") -> Dict[str, Any]:
        key = normalise(said)
        for lesson in await self.all():
            if lesson["kind"] == "meaning" and normalise(lesson["said"]) == key:
                await self.db.execute("DELETE FROM lessons WHERE id = ?", (lesson["id"],))   # the newer one wins
        lesson = {"id": new_id("lesson"), "kind": "meaning", "said": said.strip(), "meant": meant.strip(),
                  "tool": tool, "wrong_tool": wrong_tool, "conversation_id": conversation_id or "",
                  "created_at": now_iso()}
        await self.db.execute(
            "INSERT INTO lessons (id, kind, said, meant, tool, wrong_tool, conversation_id, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            tuple(lesson[k] for k in ("id", "kind", "said", "meant", "tool", "wrong_tool", "conversation_id",
                                      "created_at")))
        logger.info("learned: %r means %r (%s, not %s)", said[:60], meant[:60], tool, wrong_tool or "nothing")
        return lesson

    async def learn_rule(self, rule: str, said: str = "", conversation_id: str = "") -> Dict[str, Any]:
        rule = " ".join(rule.split())[:300]
        for lesson in await self.all():
            if lesson["kind"] == "rule" and normalise(lesson["meant"]) == normalise(rule):
                return lesson
        lesson = {"id": new_id("lesson"), "kind": "rule", "said": said.strip()[:300], "meant": rule,
                  "conversation_id": conversation_id or "", "created_at": now_iso()}
        await self.db.execute(
            "INSERT INTO lessons (id, kind, said, meant, conversation_id, created_at) VALUES (?,?,?,?,?,?)",
            tuple(lesson[k] for k in ("id", "kind", "said", "meant", "conversation_id", "created_at")))
        logger.info("learned a rule: %r", rule[:80])
        return lesson

    async def forget(self, which: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """Lesson number `which` (1 = oldest, as listed), or the newest one."""
        lessons = await self.all()
        if not lessons:
            return None
        if which is None:
            lesson = lessons[-1]
        elif 1 <= which <= len(lessons):
            lesson = lessons[which - 1]
        else:
            return None
        await self.db.execute("DELETE FROM lessons WHERE id = ?", (lesson["id"],))
        return lesson

    async def forget_id(self, lesson_id: str) -> bool:
        before = await self.db.fetch_one("SELECT id FROM lessons WHERE id = ?", (lesson_id,))
        if before is None:
            return False
        await self.db.execute("DELETE FROM lessons WHERE id = ?", (lesson_id,))
        return True

    async def forget_all(self) -> int:
        count = len(await self.all())
        await self.db.execute("DELETE FROM lessons")
        return count

    # -- using them --------------------------------------------------------------------------------------
    async def meaning_for(self, message: str) -> Optional[Dict[str, Any]]:
        """The lesson for these exact words (as normalised), if one was learned."""
        key = normalise(message)
        if not key:
            return None
        for lesson in reversed(await self.all()):
            if lesson["kind"] == "meaning" and normalise(lesson["said"]) == key:
                await self.db.execute("UPDATE lessons SET used = used + 1, last_used = ? WHERE id = ?",
                                      (now_iso(), lesson["id"]))
                return lesson
        return None

    async def examples(self) -> List[Tuple[str, str]]:
        """(the owner's wording, the command it means) -- for the understanding step."""
        found = [(lesson["said"], lesson["tool"]) for lesson in await self.all()
                 if lesson["kind"] == "meaning" and lesson["tool"] and lesson["said"]]
        return found[-MAX_EXAMPLES:]

    async def rules_for(self, message: str) -> str:
        """The standing rules that bear on this request, for the model."""
        rules = [lesson for lesson in await self.all() if lesson["kind"] == "rule"]
        if not rules:
            return ""
        if len(rules) <= MAX_RULES_IN_PROMPT:      # few enough: all of them, every time
            return ("Lessons the owner taught you by correcting you (follow them):\n"
                    + "\n".join(f"- {lesson['meant']}" for lesson in rules))
        words = set(normalise(message).split())
        scored = []
        for lesson in rules:
            shared = words & set(normalise(lesson["meant"]).split()) & _content(words)
            if shared:
                scored.append((len(shared), lesson["meant"]))
        if not scored:
            return ""
        picked = [rule for _, rule in sorted(scored, reverse=True)[:MAX_RULES_IN_PROMPT]]
        return "Lessons the owner taught you by correcting you (follow them):\n" + "\n".join(f"- {r}" for r in picked)

    async def listing(self) -> str:
        lessons = await self.all()
        if not lessons:
            return ("I haven't learned anything from corrections yet. When I get something wrong, say "
                    "“no, I meant …” and I'll do that, and remember it.")
        lines = []
        for number, lesson in enumerate(lessons, 1):
            if lesson["kind"] == "meaning":
                lines.append(f"{number}. “{truncate(lesson['said'], 80)}” means “{truncate(lesson['meant'], 100)}”"
                             + (f" (used {lesson['used']}×)" if lesson.get("used") else ""))
            else:
                lines.append(f"{number}. {truncate(lesson['meant'], 160)}")
        return ("What I've learned from your corrections:\n" + "\n".join(lines)
                + "\n\nSay “forget lesson 2” (or “forget that lesson” for the newest) to undo one.")


_STOP = frozenset("""a an the and or but to of in on at for with my your me i you it this that is are was be do
don't dont not no never always use using from now next time future please just""".split())


def _content(words: set) -> set:
    return {w for w in words if w not in _STOP and len(w) > 2}
