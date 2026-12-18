"""Handing a question to a model made for its subject -- and saying so.

The main model is a small all-rounder. For a maths problem, physics, an
engineering question, science, code, or something medical there are local
models built for exactly that, and the owner asked for JARVIS to hand those over on its own: "Thinking
this through with the maths model…", then the answer.

* **Which subject** is decided plainly, from the words (subject_of): a sum or
  an equation, a physics or chemistry question, code or a programming
  question, a symptom or a medicine. Nothing else goes -- a slow thinking
  model for "what's a good pasta recipe" would just be slow. And only
  questions nothing else has claimed: "build me an app" is still a project,
  "what's changed in my code" still the developer tools.
* **Only models that are installed.** A subject can name more than one model,
  best first; physics goes to the science model when the physics model isn't
  there. Failing all that, the main model answers as before; nothing pretends.
* **Checked where it can be.** When a maths question holds plain arithmetic,
  JARVIS works it out exactly itself and compares; a wrong number is said,
  with the right one.
* **Health answers carry the caveat**, and anything that sounds like an
  emergency starts with what to do now.
* **Follow-ups stay with the specialist**: "and what if it's 3x?" right after
  goes to the same model, with the question before it.
"""
from __future__ import annotations

import ast
import json
import logging
import operator
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.specialists")

KEEP_ALIVE = "3m"                   # quick for a follow-up, then the GPU is the main model's again
NUM_CTX = 8192
TIMEOUT_S = 240.0
FOLLOW_UP_S = 10 * 60


@dataclass(frozen=True)
class Specialist:
    subject: str
    label: str                      # "the maths model"
    model: str                      # the Ollama model
    icon: str
    system: str
    caveat: str = ""
    also: Tuple[str, ...] = ()      # the same job, when `model` isn't installed: best first
    fallback: str = ""              # another subject to hand it to when none of these is installed
    think: Optional[bool] = None    # ask the model to think first (True), not to (False), or leave it
    answer_last: bool = False       # it works the sum out on the page and answers last; shown answer-first


# Downloaded for the owner on 2026-12-11 ("one is math, one is physics, the last one is engineering"):
# the best of each that runs on a 12 GB card, pulled straight from Hugging Face by Ollama.
MATHS_MODEL = "hf.co/bartowski/nvidia_OpenReasoning-Nemotron-14B-GGUF:Q4_K_M"      # NVIDIA, CC-BY-4.0
PHYSICS_MODEL = "hf.co/mradermacher/P1-30B-A3B-GGUF:Q4_K_M"                        # PRIME-RL, Apache-2.0
# Gemma 4, tuned for engineering. Its Hugging Face download has no chat format, so it is
# wrapped in Gemma 4's own: scripts/engineering.Modelfile, made with "ollama create".
ENGINEERING_MODEL = "coe-gemma4-engineering"


_PLAIN = ("Answer in plain text for someone reading it on a phone: no LaTeX, no \\boxed{}, no headings. "
          "Put the answer first.")
# For a model that doesn't think first: an answer stated before the working is a guess
# (it wrote "5 kN·m", then worked out 10). It answers last, and JARVIS moves it up.
_WORKED = ("Answer in plain text for someone reading it on a phone: no LaTeX, no \\boxed{}, no headings. "
           "Work the key calculation out first in a few short lines, then finish with the answer on its own "
           "line, starting \"Answer:\".")

SPECIALISTS: Dict[str, Specialist] = {
    "maths": Specialist(
        "maths", "the maths model", MATHS_MODEL, "🧮",
        "You are a careful mathematician. Work the problem out fully in your thinking, check it, then reply "
        "with the result first and the key steps after it, in a few short lines. " + _PLAIN,
        also=("deepseek-r1",), think=True),
    "physics": Specialist(
        "physics", "the physics model", PHYSICS_MODEL, "⚛️",
        "You are a physicist who explains clearly. Work it through in your thinking and check the units and the "
        "size of the result, then reply with the answer first and the key steps and the physics behind them "
        "after it, in a few short lines. Say plainly where something is uncertain. " + _PLAIN,
        fallback="science", think=True),
    "engineering": Specialist(
        "engineering", "the engineering model", ENGINEERING_MODEL, "📐",
        "You are an experienced practical engineer: mechanical, electrical, civil and 3D-printed parts. Answer "
        "with numbers and units where they matter, say what you assumed, and include a sensible "
        "safety margin. " + _WORKED,
        # Its maker: it loops when left to think, so it answers straight away.
        caveat="(Worked out by a model, not a licensed engineer. For anything structural, wired to the mains, gas, "
               "or that could hurt someone if it failed, have a professional check it before you build it.)",
        think=False, answer_last=True),
    "science": Specialist(
        "science", "the science model", "deepseek-r1", "🔬",
        "You are a scientist who explains clearly. Answer accurately in plain words for a curious adult, in one "
        "or two short paragraphs. Say plainly where the science is uncertain or debated. " + _PLAIN, think=True),
    "coding": Specialist(
        "coding", "the coding model", "qwen2.5-coder:14b", "💻",
        "You are an expert programmer. Answer the question directly and concisely. Put code in fenced code "
        "blocks with the language named. Explain only what isn't obvious from the code."),
    "health": Specialist(
        "health", "the medical model", "medgemma:4b", "🩺",
        "You are a careful medical information assistant. Give clear, general, evidence-based information in "
        "plain words -- not a diagnosis. Say what commonly causes it, what helps, and exactly which signs mean "
        "seeing a doctor soon or getting urgent care. Keep it short. " + _PLAIN,
        caveat="(I'm not a doctor, and this is general information. For anything worrying, or that isn't "
               "getting better, check with one.)"),
}

# The owner can pick another installed model for a subject (Command Center > Models).
SETTING = "specialist_models"


def model_for(subject: str, store: Any = None) -> str:
    """The model a subject goes to: the owner's pick, else the built-in one."""
    chosen = {}
    if store is not None and hasattr(store, "get_cached"):
        chosen = store.get_cached(SETTING, {}) or {}
    return str(chosen.get(subject) or SPECIALISTS[subject].model)


def installed_for(subject: str, installed: List[str], store: Any = None) -> Optional[Tuple[str, str]]:
    """Who answers a question on this subject, as (subject, installed model): the owner's pick, else the
    subject's own models best first, else its fallback subject's. None when none of them is installed."""
    seen = set()
    while subject in SPECIALISTS and subject not in seen:
        seen.add(subject)
        specialist = SPECIALISTS[subject]
        for wanted in (model_for(subject, store), specialist.model, *specialist.also):
            name = pick_installed(installed, wanted)
            if name is not None:
                return subject, name
        subject = specialist.fallback
    return None


# -- which subject -----------------------------------------------------------------------------------
_ARITHMETIC = re.compile(r"\d[\d,.]*\s*(?:[-+*/^×÷x]|\*\*)\s*\(?\s*-?\d")
_MATHS = re.compile(
    r"\b(?:solve|equations?|integral|integrate|derivative|differentiate|calculus|algebra(?:ic)?|geometry|"
    r"trigonometry|trig|sine|cosine|tangent\s+of|logarithm|matrix|matrices|eigen\w*|vector\s+space|probability|"
    r"permutations?|combinations?|how\s+many\s+ways|factori[sz]e|factorial|prime\s+(?:number|factor)s?|"
    r"is\s+\d+\s+(?:a\s+)?prime|simplify|quadratic|polynomial|proof|prove\s+that|theorem|logic\s+puzzle|riddle|"
    r"brain\s*teaser|sequence|arithmetic\s+series|geometric\s+series|expected\s+value|standard\s+deviation|"
    r"variance|median\s+of|mean\s+of|percent(?:age)?\s+of\s+\d+|\d+\s*%\s+of\s+\d+|square\s+root|cube\s+root|"
    r"to\s+the\s+power\s+of|area\s+of\s+a|volume\s+of\s+a|circumference|hypotenuse|pythagor\w*|word\s+problem)\b"
    r"|\b[a-z]\s*\^\s*\d|\b\d*[a-z]\s*[+-]\s*\d+\s*=\s*\d|\bx\s*=|=\s*x\b|\bif\s+a\s+train\b"
    # Word problems and logic puzzles: numbers in it, and a "how many" to work out.
    r"|\ball\s+but\s+\d+\b"
    r"|^(?=.*\d)(?=.*\bhow\s+(?:many|much|long|far|old)\b)(?=.*\b(?:left|remain\w*|in\s+total|altogether|"
    r"each|per|older|younger|faster|apart)\b)"
    r"|\bif\s+(?:a|an|the|i|you|he|she|they|we|\w+)\s+(?:\w+\s+)?(?:has|have|had|buys?|bought|sells?|sold|"
    r"earns?|saves?|spends?|gets?|got|eats?|ate|gives?|gave|takes?|took|walks?|drives?|runs?)\s+\$?\d", re.I)
_SCIENCE = re.compile(
    r"\b(?:physics|chemistry|biology|quantum|relativity|entropy|thermodynamics?|photosynthesis|respiration|"
    r"molecules?|atoms?|atomic|electrons?|protons?|neutrons?|photons?|gravity|gravitational|black\s+holes?|"
    r"dna|rna|genes?|genetic|chromosomes?|enzymes?|evolution|natural\s+selection|chemical\s+reactions?|acids?|"
    r"alkal\w+|ph\s+(?:of|level)|velocity|acceleration|momentum|newton'?s|kinetic\s+energy|potential\s+energy|"
    r"voltage|electric(?:al)?\s+current|resistance(?!\s+(?:bands?|training|workouts?|exercises?|tubes?|loops?))|"
    r"circuits?|magnet(?:ic|ism|s)?|wavelengths?|frequency|"
    r"half-?life|isotopes?|nuclear|fusion|fission|plate\s+tectonics|volcano\w*|earthquakes?|speed\s+of\s+light|"
    r"big\s+bang|galax(?:y|ies)|nebula|supernova|cells?\s+(?:divide|membrane|wall)|mitochondria|bacteria|virus(?:es)?|"
    r"immune\s+system|neurons?|periodic\s+table|elements?\s+(?:in|on)\s+the|oxidation|catalyst|combustion|"
    r"semiconductors?|superconduct\w*|radiation|infrared|ultraviolet|spectrum|refraction|diffraction)\b"
    r"|\bwhy\s+(?:is|are|does|do|can'?t|don'?t)\s+(?:the\s+)?(?:sky|sun|moon|oceans?|sea|water|ice|fire|rainbows?|"
    r"lightning|thunder|stars?|planets?|earth|leaves|metals?|glass|magnets?|clouds?|bubbles?|birds?|cats?|dogs?)\b",
    re.I)
# Physics: the words that are physics rather than chemistry or biology. Checked before maths, so a
# physics problem with numbers in it ("a ball thrown at 20 m/s") still goes to the physics model.
_PHYSICS = re.compile(
    r"\b(?:physics|quantum|relativity|entropy|thermodynamics?|gravity|gravitational|black\s+holes?|photons?|"
    r"velocity|acceleration|accelerat(?:es|ing)\s+(?:at|from)|momentum|newton'?s\s+(?:\w+\s+)?laws?|"
    r"kinetic\s+energy|potential\s+energy|projectiles?|friction|inertia|centripetal|centrifugal|orbit(?:al)?\s+"
    r"(?:speed|velocity|period)|escape\s+velocity|pendulums?|buoyancy|terminal\s+velocity|free\s+fall|"
    r"electric\s+fields?|magnetic\s+fields?|electromagnet\w*|magnetism|ohm'?s\s+law|wavelengths?|"
    r"half-?life|nuclear|fusion|fission|speed\s+of\s+light|big\s+bang|supernova|refraction|diffraction|"
    r"doppler|interference\s+pattern|focal\s+length|specific\s+heat|latent\s+heat|heat\s+transfer|"
    r"superconduct\w*|semiconductors?|air\s+resistance|thrown\s+(?:up|straight\s+up|upwards?|at|from)|"
    r"in\s+(?:joules|newtons|watts|pascals))\b|\d\s*m/s\b", re.I)
# Engineering: designing, sizing and building things -- beams, bolts, wires, circuits, motors, printed parts.
_ENGINEERING = re.compile(
    r"\b(?:engineering\s+(?:question|problem|calculation)|load[-\s]bearing|bending\s+moment|"
    r"shear\s+(?:force|stress|strength)|tensile\s+(?:strength|stress)|yield\s+strength|factor\s+of\s+safety|"
    r"safety\s+factor|deflection|cantilever\w*|truss(?:es)?|i-?beams?|joists?|rafters?|lintels?|"
    r"retaining\s+walls?|rebar|torque|gear\s+ratios?|gearbox(?:es)?|press[-\s]fit|clearance\s+fit|"
    r"interference\s+fit|wire\s+gauge|gauge\s+(?:of\s+)?(?:wire|cable)|awg|voltage\s+drop|"
    r"current[-\s]limiting|mosfets?|op-?amps?|transistors?|pcbs?|buck\s+converters?|boost\s+converters?|"
    r"heat\s*sinks?|hvac|btus?|pipe\s+size|flow\s+rate|pressure\s+drop|stepper\s+motors?|servo\s+torque)\b"
    r"|\bwhat\s+(?:size|gauge|rating)\s+(?:of\s+)?(?:beam|joist|header|wire|cable|breaker|fuse|pipe|bolt|screw|"
    r"motor|resistor|capacitor|heat\s*sink|power\s+supply)s?\b"
    r"|\b(?:what|which)\s+resistors?\b|\bresistors?\s+(?:for|value|do\s+i\s+need|should\s+i\s+use)\b"
    r"|\bhow\s+much\s+(?:weight|load)\s+(?:can|will|could|would)\b"
    r"|\b(?:can|will|could|would)\s+(?:a|an|the|my|this|that|it)\b[^?.!]{0,60}\b(?:hold|support|carry|take)\s+"
    r"(?:up\s+to\s+)?\d+(?:\.\d+)?\s*(?:kg|kilos?|lbs?|pounds|tons?)\b", re.I)
_CODING = re.compile(
    r"```|traceback\s+\(most\s+recent\s+call\s+last\)|\b(?:syntaxerror|typeerror|valueerror|nullpointerexception|"
    r"segmentation\s+fault|undefined\s+is\s+not\s+a\s+function|stack\s+overflow\s+error)\b"
    r"|\b(?:write|give\s+me|show\s+me)\s+(?:a|an|some)\s+(?:\w+\s+)?(?:function|script|snippet|class|regex|"
    r"sql\s+query|one-?liner)\b",
    re.I)
# A language named, and something about code in the same question -- in either order.
_LANGUAGE = re.compile(r"\b(?:python|javascript|typescript|java|c#|c\+\+|golang|rust|sql|regex|regular\s+expression|"
                       r"html|css|bash|powershell|react|node\.?js|kotlin|swift|php|ruby|lua|c\s+language)(?![\w+#])",
                       re.I)
_CODE_WORDS = re.compile(
    r"\b(?:function|code|script|snippet|example|loop|class|method|query|syntax|convert|sort|parse|regex|error|"
    r"bug|fix|exception|compile|import|library|package|module|variable|array|list|dict(?:ionary)?|string|integer|"
    r"object|api|framework|difference|reverse|debug|write|explain|return|async|await|type|null|undefined|"
    r"how\s+(?:do\s+i|to|can\s+i|would\s+i))\b", re.I)
_HEALTH = re.compile(
    r"\b(?:symptoms?|diagnos\w*|medications?|medicines?|dosage|dose|ibuprofen|paracetamol|acetaminophen|tylenol|"
    r"advil|aspirin|antibiotics?|antihistamines?|side\s+effects?|fever|headaches?|migraines?|nause\w*|vomit\w*|"
    r"diarrh\w*|rash(?:es)?|infections?|infected|sprain\w*|fractur\w*|sore\s+throat|coughs?|coughing|"
    r"blood\s+pressure|cholesterol|diabet\w*|insulin|allerg\w*|asthma|vaccines?|pregnan\w*|concussion|dizz\w*|"
    r"chest\s+pain|heart\s+rate|palpitations|insomnia|dehydrat\w*|ulcer|inflammation|swollen|swelling|"
    r"tendonitis|tendinitis|shin\s+splints|strained?\s+(?:muscle|back|neck)|pulled\s+(?:a\s+)?muscle|"
    r"see\s+a\s+doctor|go\s+to\s+(?:the\s+)?(?:doctor|er|a\s+and\s+e|hospital)|"
    r"is\s+it\s+safe\s+to\s+(?:take|mix|eat|drink)|(?:knee|back|neck|shoulder|wrist|ankle|hip|chest|stomach|head)"
    r"\s+(?:hurts?|pain|aches?)|(?:hurts?|pain|aches?)\s+(?:in|on)\s+my)\b", re.I)
# Commands and the owner's own things -- not questions for a specialist.
_NOT_A_QUESTION_FOR_THEM = re.compile(
    r"\b(?:build|make|create|start)\s+(?:me\s+)?(?:a|an|the)?\s*(?:app|website|site|game|project|bot)\b"
    r"|\b(?:my|the)\s+(?:code\s*base|repo(?:sitory)?|project)\b|\bwhat'?s\s+changed\b|\bremind\s+me\b"
    r"|\bworkout\b|\bcalories\b|\bodds\s+(?:of|that)\s+the\b", re.I)
_EMERGENCY = re.compile(
    r"\b(?:chest\s+pain|can'?t\s+breathe|cannot\s+breathe|trouble\s+breathing|overdos\w*|unconscious|"
    r"passed\s+out|stroke|seizure|severe\s+bleeding|bleeding\s+(?:a\s+lot|heavily|won'?t\s+stop)|"
    r"anaphyla\w*|throat\s+(?:is\s+)?(?:closing|swelling))\b", re.I)
_CRISIS = re.compile(
    r"\b(?:suicid\w*|kill\s+myself|end\s+(?:it\s+all|my\s+life)|want\s+to\s+die|don'?t\s+want\s+to\s+(?:live|be\s+alive|"
    r"be\s+here\s+anymore)|self[-\s]?harm\w*|hurt(?:ing)?\s+myself|cut(?:ting)?\s+myself|no\s+reason\s+to\s+live)\b",
    re.I)
CRISIS_LINE = ("If you're thinking about ending your life or hurting yourself, please reach out now: in the US call or "
               "text 988 (the Suicide & Crisis Lifeline), any time. Elsewhere, your local emergency number or a "
               "crisis line can help. You don't have to go through this alone.")
URGENT_LINE = ("If this is happening now and it's serious, call your local emergency number (911 in the US) or get "
               "to an emergency room. Don't wait on me.")
# A sum the owner wants worked out -- not a date, a phone number or "7-9 hours".
_CALC_LEAD = re.compile(r"^\W*(?:what'?s|what\s+is|whats|calculate|compute|work\s+out|how\s+much\s+is|evaluate|"
                        r"solve)\b", re.I)
_NOT_A_SUM = re.compile(r"\b\d{4}-\d{1,2}-\d{1,2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{3}-\d{3,4}(?:-\d{4})?\b|"
                        r"\b\d+\s*-\s*\d+\s*(?:hours?|hrs?|minutes?|mins?|days?|weeks?|months?|years?|reps?|sets?|"
                        r"times|people|degrees|lbs?|kg|miles?|km|percent|%)\b|\b\d+-\d+\s+(?:win|loss|lead|score)", re.I)
_FOLLOW_UP = re.compile(r"^(?:and|but|so|then|what\s+(?:about|if)|how\s+about|why|explain|show|can\s+you|"
                        r"what\s+does|is\s+that|does\s+that|wait)\b", re.I)


def subject_of(question: str) -> Optional[str]:
    """The specialist's subject for this question, or None for the main model."""
    said = " ".join((question or "").replace("’", "'").split())
    if not said or len(said) > 6000:
        return None
    if _CRISIS.search(said):
        return "health"
    if _NOT_A_QUESTION_FOR_THEM.search(said):
        return None
    if _HEALTH.search(said):
        return "health"
    if _CODING.search(said) or (_LANGUAGE.search(said) and _CODE_WORDS.search(said)):
        return "coding"
    if _ENGINEERING.search(said):
        return "engineering"
    if _PHYSICS.search(said):
        return "physics"
    if _MATHS.search(said) or _is_a_sum(said):
        return "maths"
    if _SCIENCE.search(said):
        return "science"
    return None


def _is_a_sum(said: str) -> bool:
    """Plain arithmetic to work out: "what's 347 * 29", "2^10 + 5" -- not "sleep 7-9 hours" or a date."""
    plain = _NOT_A_SUM.sub(" ", said)
    match = _ARITHMETIC.search(plain)
    if match is None:
        return False
    rest = (plain[:match.start()] + " " + plain[match.end():]).split()
    return bool(_CALC_LEAD.search(plain)) or len(rest) <= 3


def crisis_line(question: str) -> str:
    """Where to get help now, when someone says they want to end their life or hurt themselves; "" otherwise."""
    return CRISIS_LINE if _CRISIS.search((question or "").replace("’", "'")) else ""


def urgent_line(question: str) -> str:
    """What to do right now, before any answer -- for a crisis or a medical emergency; "" otherwise."""
    said = (question or "").replace("’", "'")
    if _CRISIS.search(said):
        return CRISIS_LINE
    if _EMERGENCY.search(said):
        return URGENT_LINE
    return ""


def pick_installed(installed: List[str], wanted: str) -> Optional[str]:
    """The installed Ollama name for a model ("deepseek-r1" -> "deepseek-r1:latest"), or None."""
    if not wanted:
        return None
    if wanted in installed:
        return wanted
    same = [name for name in installed if name.lower() == wanted.lower()]     # hf.co/... tags keep their case
    if same:
        return same[0]
    if ":" not in wanted:
        if f"{wanted}:latest" in installed:
            return f"{wanted}:latest"
        tagged = sorted(name for name in installed if name.lower().startswith(wanted.lower() + ":"))
        if tagged:
            return tagged[0]
    return None


def announcement(specialist: Specialist) -> str:
    """What JARVIS says while the specialist works -- the owner asked to be told."""
    return f"{specialist.icon} Thinking this through with {specialist.label}…"


def follows_up(question: str) -> bool:
    """A short follow-up ("and what if it's 3x?") to whatever was just asked."""
    said = " ".join((question or "").split())
    return bool(said) and len(said.split()) <= 14 and bool(_FOLLOW_UP.match(said))


# -- checking a maths answer -----------------------------------------------------------------------------
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.Pow: operator.pow, ast.Mod: operator.mod, ast.USub: operator.neg, ast.UAdd: operator.pos}
_EXPRESSION = re.compile(r"[-+(]?\s*\d[\d,.]*(?:\s*(?:[-+*/^×÷x%]|\*\*)\s*\(?\s*-?\d[\d,.]*\)?)+")


def _evaluate(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow) and (abs(right) > 64 or abs(left) > 10 ** 6):
            raise ValueError("too big to check")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_evaluate(node.operand))
    raise ValueError("not plain arithmetic")


_PERCENT_OF = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:%|percent)\s+of\s+(\d[\d,]*(?:\.\d+)?)", re.I)


def exact_arithmetic(question: str) -> Optional[Tuple[str, float]]:
    """(the expression, its exact value) when the question holds plain arithmetic, else None."""
    percent = _PERCENT_OF.search(question or "")
    if percent:
        rate, base = (float(n.replace(",", "")) for n in percent.groups())
        return percent.group(0), rate * base / 100.0
    match = _EXPRESSION.search(_NOT_A_SUM.sub(" ", (question or "").replace("×", "*").replace("÷", "/")))
    if match is None:
        return None
    shown = match.group(0).strip()
    expression = re.sub(r"(?<=\d),(?=\d{3}\b)", "", shown).replace("^", "**")
    expression = re.sub(r"(?<=\d)\s*x\s*(?=[\d(])", "*", expression)
    try:
        value = _evaluate(ast.parse(expression, mode="eval"))
    except (SyntaxError, ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None
    return shown, float(value)


_WORD_OPERATORS = [(re.compile(r"\s+(?:times|multiplied\s+by)\s+", re.I), " * "),
                   (re.compile(r"\s+(?:divided\s+by|over)\s+", re.I), " / "),
                   (re.compile(r"\s+plus\s+", re.I), " + "), (re.compile(r"\s+minus\s+", re.I), " - "),
                   (re.compile(r"\s+to\s+the\s+power\s+of\s+", re.I), " ^ ")]
_JUST_A_SUM = re.compile(
    r"^[^\w(+-]*(?:(?:hey\s+)?jarvis\W+)?(?:what'?s|whats|what\s+is|calculate|compute|work\s+out|how\s+much\s+is|"
    r"evaluate)?\s*(?P<sum>[-+(\d][^a-wyz]*?|\d[\d,.]*\s*(?:%|percent)\s+of\s+\d[\d,.]*)\s*[=?.!'\"”]*\s*$", re.I)


_ROOT = re.compile(
    r"(?:(?:hey\s+)?jarvis\W+)?(?:what'?s|whats|what\s+is|calculate|work\s+out|find)?\s*(?:the\s+)?(?:"
    r"(?P<root>square|cube|cubed)\s+root\s+of\s+(?P<of>\d[\d,]*(?:\.\d+)?)|(?P<base>\d[\d,]*(?:\.\d+)?)\s+(?P<power>squared|cubed))"
    r"\s*[?.!]*", re.I)


def _root_or_power(found: "re.Match") -> str:
    """"The square root of 144" -> "√144 = 12": it took the maths model 48 seconds to say so."""
    if found.group("base"):
        base, power = float(found.group("base").replace(",", "")), 2 if found.group("power").lower() == "squared" else 3
        return f"{_pretty(base)}{'²' if power == 2 else '³'} = {_pretty(base ** power)}"
    number = float(found.group("of").replace(",", ""))
    cube = found.group("root").lower().startswith("cube")
    root = number ** (1 / 3) if cube else number ** 0.5
    exact = abs(round(root) ** (3 if cube else 2) - number) < 1e-9 * max(1.0, number)
    return f"{'∛' if cube else '√'}{_pretty(number)} {'=' if exact else '≈'} {_pretty(round(root) if exact else round(root, 6))}"


def plain_sum(question: str) -> Optional[str]:
    """ "What's 347 * 29?" -> "347 × 29 = 10,063": worked out exactly, straight away.

    Only when the whole question is the sum -- anything more ("if a train
    leaves at...") is a problem for the maths model to think through."""
    said = " ".join((question or "").replace("’", "'").split())
    root = _ROOT.fullmatch(said)
    if root is not None:
        return _root_or_power(root)
    for pattern, symbol in _WORD_OPERATORS:
        said = pattern.sub(symbol, said)
    match = _JUST_A_SUM.match(said)
    if match is None or _NOT_A_SUM.search(match.group("sum")):
        return None
    body = match.group("sum").strip()
    if not (_PERCENT_OF.fullmatch(body) or _EXPRESSION.fullmatch(body.replace("×", "*").replace("÷", "/"))):
        return None
    exact = exact_arithmetic(body)
    if exact is None:
        return None
    shown, value = exact
    shown = re.sub(r"\s*\*\*\s*", "^", shown)
    shown = re.sub(r"(?<=[\d)])\s*[*x]\s*(?=[\d(-])", " × ", shown)
    shown = re.sub(r"(?<=[\d)])\s*/\s*(?=[\d(-])", " ÷ ", shown)
    return f"{' '.join(shown.split())} = {_pretty(value)}"


def _numbers_in(text: str) -> List[float]:
    found = []
    for raw in re.findall(r"-?\d[\d,]*(?:\.\d+)?", text or ""):
        try:
            found.append(float(raw.replace(",", "")))
        except ValueError:
            pass
    return found


def _pretty(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return f"{int(value):,}"
    return f"{value:,.6g}" if abs(value) >= 1e6 else f"{value:.6g}"


def check_arithmetic(question: str, answer: str) -> str:
    """A line saying the exact result, when the answer doesn't have it; "" when it does (or can't tell)."""
    exact = exact_arithmetic(question)
    if exact is None:
        return ""
    shown, value = exact
    tolerance = max(abs(value) * 1e-6, 1e-9)
    if any(abs(n - value) <= max(tolerance, 0.005 if value != int(value) else 0) for n in _numbers_in(answer)):
        return ""
    return f"Check: worked out exactly, {shown} = {_pretty(value)}. Go by that number."


# -- asking ---------------------------------------------------------------------------------------------
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
# A model without its chat format starts its reply with the format's own words.
_LEAKED = re.compile(r"\A(?:(?:thought|user|model|assistant|---)[ \t]*\n+)+", re.I)
_LATEX = [(re.compile(r"\\boxed\{([^{}]*)\}"), r"\1"), (re.compile(r"\\\(|\\\)|\\\[|\\\]"), ""),
          (re.compile(r"\\(?:times|cdot)"), "×"), (re.compile(r"\\div"), "÷"), (re.compile(r"\\frac\{([^{}]*)\}\{([^{}]*)\}"), r"(\1)/(\2)"),
          (re.compile(r"\\sqrt\{([^{}]*)\}"), r"√(\1)"), (re.compile(r"\\(?:text|mathrm)\{([^{}]*)\}"), r"\1"),
          (re.compile(r"\$\$?"), "")]


_ANSWER_LINE = re.compile(r"^[ \t]*\**[ \t]*(?:final[ \t]+)?answer[ \t]*:[ \t]*\**[ \t]*(?P<it>\S.*?)[ \t]*\**[ \t]*$", re.I | re.M)


def answer_up(text: str) -> str:
    """A reply that worked things out and then answered, with the answer moved to the top."""
    found = list(_ANSWER_LINE.finditer(text))
    if not found:
        return text
    last = found[-1]
    rest = (text[:last.start()] + text[last.end():]).strip()
    rest = re.sub(r"\n{3,}", "\n\n", rest)
    return f"{last.group('it')}\n\n{rest}" if rest else last.group("it")


def tidy(text: str) -> str:
    """The specialist's reply, readable: no leftover thinking, no LaTeX markup."""
    text = _THINK.sub("", text or "")
    if "</think>" in text:
        text = text.split("</think>", 1)[1]
    for pattern, replacement in _LATEX:
        text = pattern.sub(replacement, text)
    return _LEAKED.sub("", text.strip()).strip()


# Commands the understanding step may read a specialist's question as, which only
# work out what they're handed: a word problem read as calculate(17-9) is a guess.
THINK_INSTEAD = frozenset({"calculate"})

Progress = Callable[[float, int], Awaitable[None]]


class _AskAgain(Exception):
    """The model turned down how it was asked; ask once more, the plain way."""


async def _stream(client, specialist: Specialist, request: Dict[str, Any], started: float, text: List[str],
                  progress: Optional[Progress]) -> Tuple[float, int]:
    thought_until, thinking_chars = 0.0, 0
    async with client.stream("POST", "/api/chat", json=request, timeout=TIMEOUT_S) as response:
        if response.status_code != 200:
            body = (await response.aread()).decode("utf-8", "replace")[:200]
            if response.status_code == 400 and "think" in request and "think" in body.lower():
                # A model that can't be told whether to think: asked again without saying.
                request.pop("think")
                raise _AskAgain()
            raise RuntimeError(f"{specialist.model} answered {response.status_code}: {body}")
        last_tick = 0.0
        async for line in response.aiter_lines():
            if not line.strip():
                continue
            chunk = json.loads(line)
            part = chunk.get("message") or {}
            if part.get("thinking"):
                thinking_chars += len(part["thinking"])
            if part.get("content"):
                if not thought_until:
                    thought_until = time.monotonic()
                text.append(part["content"])
            now = time.monotonic()
            if progress is not None and now - last_tick >= 4.0:
                last_tick = now
                await progress(now - started, thinking_chars)
            if chunk.get("done"):
                break
            if now - started > TIMEOUT_S:
                raise TimeoutError(f"{specialist.label} took over {int(TIMEOUT_S)} s")
    return thought_until, thinking_chars


async def ask(host: str, specialist: Specialist, question: str, earlier: List[Tuple[str, str]] = (),
              progress: Optional[Progress] = None, client=None, keep_alive: Any = None) -> Dict[str, Any]:
    """The specialist's answer: {"text", "model", "seconds", "thought_seconds"}. Raises on failure.
    keep_alive: how long Ollama keeps the model afterwards, when it's one held for good (the chat model)."""
    import httpx

    messages: List[Dict[str, str]] = [{"role": "system", "content": specialist.system}]
    for asked, answered in list(earlier)[-2:]:
        messages += [{"role": "user", "content": asked}, {"role": "assistant", "content": answered}]
    messages.append({"role": "user", "content": question})
    request: Dict[str, Any] = {"model": specialist.model, "messages": messages, "stream": True,
                               "keep_alive": KEEP_ALIVE if keep_alive is None else keep_alive,
                               "options": {"num_ctx": NUM_CTX, "temperature": 0.3}}
    if specialist.think is not None:
        request["think"] = specialist.think          # the reasoning comes back apart from the answer
    started = time.monotonic()
    thought_until = 0.0
    text, thinking_chars = [], 0
    owned = client is None
    client = client or httpx.AsyncClient(base_url=host, timeout=TIMEOUT_S)
    try:
        for attempt in range(2):
            try:
                thought_until, thinking_chars = await _stream(client, specialist, request, started, text, progress)
                break
            except _AskAgain:
                if attempt:
                    raise RuntimeError(f"{specialist.model} won't answer with or without thinking")
    finally:
        if owned:
            await client.aclose()
    answer = tidy("".join(text))
    if specialist.answer_last:
        answer = answer_up(answer)
    if not answer:
        raise RuntimeError(f"{specialist.label} gave no answer")
    seconds = time.monotonic() - started
    return {"text": answer, "model": specialist.model, "seconds": round(seconds, 1),
            "thought_seconds": round((thought_until or time.monotonic()) - started, 1)}


def finish(specialist: Specialist, question: str, answer: str) -> str:
    """The reply as the owner sees it: the answer, checked where it can be, with any caveat."""
    lines = [answer]
    if specialist.subject == "maths":
        check = check_arithmetic(question, answer)
        if check:
            lines.append(check)
    urgent = urgent_line(question) if specialist.subject == "health" else ""
    if urgent:
        lines.insert(0, urgent)
    if specialist.caveat:
        lines.append(specialist.caveat)
    return "\n\n".join(lines)

