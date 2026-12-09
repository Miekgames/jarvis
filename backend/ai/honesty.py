"""Saying when JARVIS isn't sure -- and only then.

The owner asked for uncertainty to show "only when it matters": no source
tag on every reply, but a plain "I'm not sure" / "I'm guessing" / "I didn't
check" when that's the truth. Two parts:

* **The rule**, in both system prompts (HONESTY): say so when guessing or
  answering from memory about something that changes; when sure, no caveats.
* **The check**, after a reply (from_memory_note): a small local model often
  states a fact that changes -- who runs a company, what something costs, the
  latest version -- from its training, as if it had just looked. When the
  question was about the outside world and changeable, nothing was looked up
  or run, and the reply didn't hedge on its own, one short line is added.
  Questions about the owner, their PC or JARVIS itself are left alone: those
  come from tools and context, not from memory of the world.
"""
from __future__ import annotations

import re

HONESTY = ("- Say plainly when you're unsure, guessing, or answering from memory about something that changes "
           "(prices, news, who holds a job, the latest version): a few words like “I think” or “I haven't "
           "checked, but”. If you don't know, say so. When you are sure, add no caveats.")

NOTE = "(That's from memory, not checked just now, so it may have changed.)"

_CHANGES = re.compile(
    r"\b(?:current|currently|latest|newest|most\s+recent|these\s+days|anymore|nowadays)\b"
    r"|\b(?:price|prices|cost|costs|stock\s+price|share\s+price|exchange\s+rate|interest\s+rates?|net\s+worth"
    r"|market\s+cap)\b"
    r"|\bhow\s+much\s+(?:is|are|does|do)\s+(?:a|an|the)?\s*[\w' -]{2,40}\s+(?:cost|go\s+for|sell\s+for)\b"
    r"|\bwho\s+(?:is|are|'s|runs|owns|leads|coaches)\s+(?:the\s+)?(?:[\w.'-]+\s+){0,3}?"
    r"(?:president|prime\s+minister|pm|ceo|owner|leader|champions?|coach|king|queen|chancellor|mayor|governor"
    r"|manager|richest|best\s+player|head\s+of)\b"
    r"|\bwho\s+(?:runs|owns|leads)\b"
    r"|\b(?:release\s+date|come\s+out|coming\s+out|be\s+released|new\s+version|latest\s+version|still\s+alive)\b",
    re.I)
# About the owner, their things, or JARVIS: answered from tools and context, not world knowledge.
_OWN = re.compile(r"\b(?:my|mine|me|i|i'm|i've|we|our|us|you|your|yours|jarvis)\b", re.I)
_TIME_ASK = re.compile(r"\bwhat\s+(?:time|day|date)\b|\bwhat'?s\s+(?:the\s+)?(?:time|date)\b", re.I)
_QUESTION = re.compile(
    r"\?\s*$|^(?:who|what|what's|which|when|where|why|how|is|are|was|were|does|do|did|has|have|can|could|will|"
    r"would|should)\b", re.I)
HEDGED = re.compile(
    r"\b(?:i\s+think|i\s+believe|i'?m\s+not\s+(?:sure|certain)|not\s+(?:sure|certain)|as\s+of|last\s+i\s+"
    r"(?:knew|heard|checked)|(?:may|might|could)\s+(?:well\s+)?have\s+changed|(?:may|might|could)\s+be\s+"
    r"(?:out\s+of\s+date|outdated|different\s+now)|haven'?t\s+checked|didn'?t\s+check|from\s+memory|to\s+my\s+"
    r"knowledge|as\s+far\s+as\s+i\s+know|at\s+the\s+time\s+of|can'?t\s+check|i\s+don'?t\s+know|probably|"
    r"likely|real[- ]time|up[- ]to[- ]date|latest\s+information|check\s+(?:a|the)\s+(?:current|latest|official)"
    r"|knowledge\s+cut-?off|training\s+data)\b",
    re.I)


def asks_changeable_fact(question: str) -> bool:
    """A question about the outside world whose answer changes over time."""
    said = " ".join((question or "").replace("’", "'").split())
    return bool(said and _QUESTION.search(said) and _CHANGES.search(said)
                and not _OWN.search(said) and not _TIME_ASK.search(said))


def from_memory_note(question: str, reply: str, looked_or_ran: bool) -> str:
    """The note to add when a changeable fact was answered from memory without saying so, else ""."""
    if looked_or_ran or not (reply or "").strip():
        return ""
    if not asks_changeable_fact(question) or HEDGED.search(reply.replace("’", "'")):
        return ""
    return NOTE
