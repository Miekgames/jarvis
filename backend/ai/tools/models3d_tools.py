"""3D models (2.0.2) -- tools and phrases.

  "make me a 3D model of a rocket", "make me a toy dinosaur", "make me the word LUCKY in gold", "make me a heart
  keychain that says MOM", "make my name in 3D", "show my 3D models",
  "change the rocket 3D model so the fins are red", "undo the last change to the rocket model",
  "save the rocket model as an STL", "delete the rocket 3D model" (asks first).

The design is JARVIS's own AI's, from simple shapes only; the mesh and the files (STL for 3D
printing, OBJ and GLB for games and Blender) are plain code: services/models3d.py. Words, name plates and
keychains are plain code all the way: services/words3d.py.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from ...services import models3d, prints3d, words3d, works3d
from .registry import ToolRegistry, fail, ok

_THREE_D = r"3\s?-?d"
_MAKE = re.compile(
    r"(?:make|build|create|design|generate|model)\s+(?:me\s+)?(?:a|an)\s+(?:(?:new|simple|quick|little)\s+)?"
    r"(?:(?:" + _THREE_D + r"|low[\s-]?poly)\s+)+(?:model\s+|version\s+)?(?:of\s+)?(?P<what>.{2,})"
    r"|(?:make|build|create|design|generate)\s+(?:me\s+)?(?P<what2>.{2,80}?)\s+(?:as|in)\s+(?:a\s+)?"
    + _THREE_D + r"(?:\s+model)?",
    re.I)
# Toys and the like are things to hold even without "3D" in the sentence ("make me a toy dinosaur")...
_TOY = re.compile(
    r"(?:make|build|create|design)\s+(?:me\s+|us\s+|my\s+[\w'-]+\s+)?(?:a|an|another)\s+(?P<what>(?:[\w',-]+\s+){0,6}?"
    r"(?:toy|figurine|action\s+figure|bobble\s?head|teddy\s+bear|rubber\s+duck|chess\s+piece|key\s?chain|key\s?ring|fidget\s+(?:toy|spinner|cube)|"
    r"spinning\s+top|christmas\s+ornament)(?:\s+.+)?)", re.I)
# ... and so is anything to 3D print.
_PRINT = re.compile(
    _THREE_D + r"[\s-]+print\s+(?:me\s+|us\s+)?(?P<what>(?:a|an|some|another)\s+.{2,})"
    r"|(?:make|build|create|design)\s+(?:me\s+|us\s+)?(?P<what2>(?:a|an|some|another)\s+.{2,80}?)\s+(?:that\s+i\s+can|i\s+can|for\s+me\s+to|to)\s+"
    + _THREE_D + r"[\s-]+print", re.I)
# Things with parts that move once printed ("make me a fidget board with gears", "3D print me a flexi dragon").
_WORKS = re.compile(r"(?:make|build|create|design|" + _THREE_D + r"[\s-]+print|print)\s+(?:me\s+|us\s+|my\s+[\w'-]+\s+)?(?P<what>(?:a|an|another|some)\s+.{3,160})", re.I)
_MOVING = re.compile(r"\b(?:fidget\w*|flexi(?:e|es)?|flexible|articulated|wiggl(?:y|ing)|jointed|print[\s-]in[\s-]place|gyro\w*|(?:fit|gap|tolerance|clearance)\s+test|(?:sensory|busy)\s+board"
                     r"|(?:phone|tablet|ipad)\s+(?:stand|holder|dock)|stand\s+for|(?:cable|cord|wire|charger|lead)\s+(?:clip|holder|organi[sz]er|tid(?:y|ies)|keeper|guide)"
                     r"|nut\s+and\s+(?:a\s+)?(?:bolt|screw)|(?:bolt|screw)\s+and\s+(?:a\s+)?nut|lid|(?:hinged?|trinket|storage|pill|jewel(?:le)?ry|keepsake|treasure)\s+box|box\s+with\s+(?:a\s+)?hinge)\w*\b", re.I)
_GAP = re.compile(r"(?:my\s+(?:3\s?-?d\s+)?printer(?:'s|’s)?\s+(?:gap\s+is|needs(?:\s+a)?(?:\s+gap\s+of)?|(?:can\s+do|does|likes|works\s+(?:best\s+)?with)(?:\s+a)?)\s+(?P<a>\d*\.?\d+)\s*(?:mm)?(?:\s+gaps?)?"
                  r"|(?:use|set|leave)\s+(?:a\s+|the\s+)?(?P<b>\d*\.\d+)\s*(?:mm\s+)?gaps?\s+(?:for|on|in)\s+(?:my\s+)?(?:3\s?-?d\s+)?(?:prints?|printing|printer|models?))", re.I)
# "My printer is a Bambu A1 mini", "I have an Ender 3", "my print bed is 220 by 220" (not "my bed is…": that's furniture).
_MY_PRINTER = re.compile(r"(?:my\s+(?:3\s?-?d\s+)?(?P<printer>printer)\s+(?:is|'s)|my\s+(?:3\s?-?d\s+)?(?P<bed>print(?:er(?:'s)?)?\s+bed)\s+is|"
                         r"i\s+(?:have|got|use|own|bought|just\s+got)|i'?ve\s+got)\s+(?:an?\s+|the\s+)?(?P<what>.{2,60}?)(?:\s+(?:3\s?-?d\s+)?printer)?", re.I)
# "Will the dragon fit my printer?", "check the fidget board model before I print it", "how much filament does it need?"
_FITS = re.compile(r"(?:will|would|does|can)\s+(?:the\s+|my\s+|that\s+|this\s+)?(?P<which>[\w' -]{0,40}?)\s*(?:" + _THREE_D + r"\s+)?(?:model\s+)?"
                   r"(?:fit|go)\s+(?:on\s+|in\s+)?(?:my|the)\s+(?:3\s?-?d\s+)?(?:printer|print(?:er(?:'s)?)?\s+bed)"
                   r"|check\s+(?:the\s+|my\s+|that\s+|this\s+)?(?P<which2>[\w' -]{0,40}?)\s*(?:" + _THREE_D + r"\s+)?model\s+(?:before\s+i\s+print(?:\s+it)?|for\s+printing)"
                   r"|how\s+much\s+filament\s+(?:does|will)\s+(?:the\s+|my\s+)?(?P<which3>[\w' -]{0,40}?)\s*(?:" + _THREE_D + r"\s+)?(?:model\s+)?(?:need|take|use)", re.I)
# "Split the dragon to fit my printer", "cut it into pieces that fit my printer", "it's too big, split it up".
_SPLIT = re.compile(r"(?:split|cut|chop|slice|break)\s+(?:up\s+)?(?:the\s+|my\s+|that\s+|this\s+)?(?P<which>[\w' -]{0,40}?)\s*(?:" + _THREE_D + r"\s+)?(?:model\s+)?"
                    r"(?:up\s+)?(?:in(?:to)?\s+(?:\d+\s+|two\s+|three\s+|four\s+)?(?:pieces|parts|bits|sections)\s*)?(?:so\s+(?:that\s+)?(?:it|they)\s+)?"
                    r"(?:(?:to|that|which)\s+)?fits?\s+(?:on\s+|in\s+)?(?:my|the)\s+(?:3\s?-?d\s+)?(?:printer|print(?:er(?:'s)?)?\s+bed)", re.I)
# -- printing it (prints3d.py) ----------------------------------------------------------------------------
_IT = r"(?:the\s+|my\s+|that\s+|this\s+|a\s+|an\s+)?(?P<what>[\w' -]{1,40}?)(?:\s+(?:3\s?-?d\s+)?model)?"
# "I printed the dragon, it came out a bit stuck", "the fidget board came out great" (only if there's a model by that name).
_PRINTED = re.compile(r"i\s+(?:just\s+|finally\s+|have\s+|'ve\s+)?(?:3\s?-?d\s+)?printed\s+(?:out\s+)?" + _IT
                      + r"(?:\s*(?:,|and|but|-|–|—|\.)\s*(?P<how>.*))?", re.I)
_CAME_OUT = re.compile(r"(?:the|my)\s+(?P<what>[\w' -]{2,40}?)(?:\s+(?:3\s?-?d\s+)?(?:model|print))?\s+(?P<how>(?:came\s+out|turned\s+out|printed"
                       r"|(?:is|was|are|were)\s+(?:all\s+)?(?:stuck|fused|loose|wobbly))\b.*)", re.I)
_PRINTS = re.compile(r"what\s+(?:have|did)\s+i\s+(?:3\s?-?d\s+)?print(?:ed)?(?P<when>\s+(?:today|this\s+week|this\s+month|this\s+year|lately|recently|so\s+far))?"
                     r"|(?:show|list)\s+(?:me\s+)?(?:my\s+)?(?:3\s?-?d\s+)?print(?:s|\s+log|\s+history)|my\s+(?:3\s?-?d\s+)?print\s+(?:log|history)", re.I)
# "The print will be done in 3h40", "my print finishes at 9:30", "the print takes 2 hours".
_PRINT_DONE = re.compile(r"(?:the\s+|my\s+)?(?:3\s?-?d\s+)?print(?:er)?\s+(?:will\s+be|'ll\s+be|is|should\s+be|'s)\s+(?:done|finished|ready)\s+(?P<when>(?:in|at)\s+.+)"
                         r"|(?:the\s+|my\s+)?(?:3\s?-?d\s+)?print\s+(?:finishes|ends|is\s+done)\s+(?P<when2>(?:in|at)\s+.+)"
                         r"|(?:the\s+|my\s+)?(?:3\s?-?d\s+)?print\s+(?:takes|will\s+take|has)\s+(?P<when3>.+?)(?:\s+(?:left|to\s+go))?", re.I)
# "I have black, white and red PLA", "I bought some blue PETG", "my filaments are black and white".
_HAVE_FILAMENT = re.compile(r"(?:(?P<replace>i\s+(?:have|own|use)|my\s+filaments?\s+(?:are|is)|the\s+filaments?\s+i\s+have\s+(?:are|is))"
                            r"|(?P<add>i\s+(?:got|bought|just\s+got|just\s+bought|picked\s+up|ordered)|i'?ve\s+(?:got|bought)))\s+(?:some\s+|more\s+|new\s+|a\s+)?(?P<what>.{2,80})", re.I)
# "I'm out of white PLA", "running low on black filament", "I need more red PETG".
_LOW_FILAMENT = re.compile(r"(?:i'?m|i\s+am|we'?re)\s+(?:running\s+|getting\s+|almost\s+|nearly\s+|all\s+)?(?P<how>out\s+of|low\s+on|short\s+on|running\s+out\s+of)\s+(?P<what>.{2,40})"
                           r"|i\s+(?:need|have\s+to\s+(?:get|buy)|should\s+(?:get|buy))\s+(?:some\s+)?(?:more|new)\s+(?P<what2>.{2,40})"
                           r"|(?:the\s+|my\s+)?(?P<what3>.{2,30}?)\s+(?:ran\s+out|is\s+(?:running\s+)?(?:out|low|almost\s+gone))", re.I)
# "Which filaments do I need for the dragon?", "what colours does the fidget board use?"
_NEEDS = re.compile(r"(?:which|what)\s+(?:filaments?|colou?rs?)(?:\s+of\s+filament)?\s+(?:do|will|would)\s+i\s+need(?:\s+for\s+" + _IT + r")?"
                    r"|(?:which|what)\s+(?:filaments?|colou?rs?)\s+(?:does|will|is)\s+" + _IT.replace("what>", "what2>") + r"\s+(?:need|use|take|made\s+of|in)", re.I)
# "Make the dragon only black and white", "make it in my colours", "use all its colours again".
_ONLY = re.compile(r"(?:make|print|do|redo|colou?r)\s+" + _IT + r"\s+(?:(?:only|just)\s+(?:in\s+|using\s+|with\s+)?(?P<cols>[a-z ,]+?)"
                   r"|in\s+(?:only\s+)?(?P<mine>my)\s+(?:own\s+)?(?:colou?rs|filaments?))", re.I)
_ALL_AGAIN = re.compile(r"(?:use|put\s+back|give\s+(?:it|" + r"(?:the|my)\s+[\w' -]{1,40}?)\s+back)\s+(?:all\s+)?(?:of\s+)?(?:its|the|their)\s+(?:own\s+)?colou?rs(?:\s+back)?(?:\s+again)?"
                        r"(?:\s+(?:on|for)\s+" + _IT + r")?", re.I)
# "Make a birthday present for Sam", "make my sister something for her birthday", "3D print a gift for my dog".
_GIFT = re.compile(r"(?:make|" + _THREE_D + r"[\s-]+print|print|design|create)\s+(?:me\s+)?(?:a\s+|an\s+|some\s+)?(?:(?:little|small|birthday|christmas|"
                   + _THREE_D + r"|printed)\s+)*(?P<what>gift|present|something)\s+for\s+(?P<who>(?:my|our)\s+[a-z][a-z ]{1,20}?|[\w'-]{2,20})"
                   r"(?P<bday>(?:'s)?\s+birthday|\s+for\s+(?:her|his|their|its)\s+birthday)?"
                   r"|(?:make|" + _THREE_D + r"[\s-]+print)\s+(?P<who2>(?:my|our)\s+[a-z][a-z ]{1,20}?|[\w'-]{2,20})\s+(?:a\s+)?(?P<what2>gift|present|something)"
                   r"(?P<bday2>\s+for\s+(?:her|his|their|its)\s+birthday)?", re.I)
# "Make me a toy story quiz", "a toy shopping list": about toys, not one.
_NOT_A_TOY = re.compile(r"\b(?:story|stories|lists?|stores?|shops?|shopping|budget|website|site|app|game|ideas?|docs?|documents?|pages?|quiz|recipe|"
                        r"posters?|pictures?|images?|drawings?|photos?|videos?|songs?|reminders?|reviews?|plans?|spreadsheets?|ads?|adverts?|names?\s+for|"
                        r"automation|business|company|brand|logo|tracker|calendar|note|email)\b", re.I)
_LIST = re.compile(
    r"(?:show|list|open)\s+(?:me\s+)?(?:all\s+)?(?:my|the)\s+" + _THREE_D + r"\s+models"
    r"|what\s+" + _THREE_D + r"\s+models\s+(?:do\s+i\s+have|have\s+you\s+made)"
    r"|(?:open\s+)?" + _THREE_D + r"\s+models", re.I)
_WHICH = r"(?:the|my|that|this)\s+(?P<which>[\w' -]{0,40}?)\s*(?:" + _THREE_D + r"\s+)?model"
_CHANGE = re.compile(
    r"(?:change|edit|update|fix)\s+" + _WHICH + r"\s*(?:so\s+(?:that\s+)?|to\s+|:|,|-)\s*(?P<change>.{2,})", re.I)
_UNDO = re.compile(r"undo\s+(?:the\s+)?(?:last\s+)?(?:change\s+(?:to|on)\s+)?" + _WHICH
                   + r"(?:\s+change)?|undo\s+(?:the\s+)?(?:last\s+)?" + _THREE_D + r"\s+(?:model\s+)?change", re.I)
_SAVE_AS = re.compile(r"(?:save|export)\s+(?:it|that|this|" + _WHICH + r")\s+(?:as|to)\s+(?:an?\s+)?"
                      r"(?P<fmt>stl|3mf|obj|glb)(?:\s+files?)?", re.I)
_SAVE = re.compile(r"(?:save|export)\s+" + _WHICH + r"(?:\s+(?:to|in)\s+(?:my\s+)?documents)?", re.I)
_UNIT = r"(?P<unit>mm|millimet(?:er|re)s?|cm|centimet(?:er|re)s?|m|met(?:er|re)s?|in|inch(?:es)?|\")"
_RESIZE = re.compile(r"(?:make|resize|scale|size)\s+(?:" + _WHICH + r"|(?:the|my|that|this)\s+" + _THREE_D
                     + r"\s+(?P<which2>[\w' -]{1,40}?))\s+(?:to\s+)?(?:be\s+)?(?:exactly\s+)?"
                     r"(?P<n>\d+(?:\.\d+)?)\s*" + _UNIT + r"(?:\s+(?P<measure>tall|high|wide|across|deep|long|big))?",
                     re.I)
_NUMBER = r"\d+(?:\.\d+)?|two|three|four|five|ten"
_SCALE = re.compile(r"(?:make|scale|resize)\s+(?:" + _WHICH + r"|(?:the|my|that|this)\s+" + _THREE_D
                    + r"\s+(?P<which2>[\w' -]{1,40}?))\s+(?:"
                    r"(?P<twice>twice|double)\s+(?:as\s+(?:big|large|tall)|the\s+size|its\s+size)"
                    r"|(?P<times>" + _NUMBER + r")\s*(?:x|times)\s+(?:as\s+(?:big|large|tall)|bigger|larger|the\s+size)"
                    r"|(?P<half>half)\s+(?:the\s+size|as\s+(?:big|large|tall)|its\s+size)"
                    r"|(?P<pct>\d+(?:\.\d+)?)\s*(?:%|percent)\s+(?P<way>bigger|larger|smaller)"
                    r"|(?:up\s+|down\s+)?by\s+(?:a\s+factor\s+of\s+)?(?P<by>\d+(?:\.\d+)?)\s*x?)", re.I)
_WORDS = {"two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0, "ten": 10.0}


def _factor(found) -> float:
    """"twice as big" 2, "half the size" 0.5, "3 times bigger" 3, "50% bigger" 1.5, "20% smaller" 0.8."""
    if found.group("twice"):
        return 2.0
    if found.group("half"):
        return 0.5
    if found.group("times"):
        word = found.group("times").lower()
        return _WORDS.get(word) or float(word)
    if found.group("pct"):
        pct = float(found.group("pct")) / 100
        return round(1 - pct if found.group("way").lower() == "smaller" else 1 + pct, 4)
    return float(found.group("by"))


_UNIT_NAMES = {"mm": "mm", "cm": "cm", "m": "m", "in": "in", '"': "in"}
_MEASURE_NAMES = {"tall": "height", "high": "height", "wide": "width", "across": "width", "deep": "depth"}


def _unit(word: str) -> str:
    word = word.lower()
    for start, unit in (("milli", "mm"), ("centi", "cm"), ("met", "m"), ("inch", "in")):
        if word.startswith(start):
            return unit
    return _UNIT_NAMES.get(word, "cm")


_COPY = re.compile(r"(?:make\s+(?:me\s+)?a\s+copy\s+of|copy|duplicate)\s+" + _WHICH
                   + r"(?:\s+(?:as|called|named)\s+(?P<title>.{1,80}))?", re.I)
_RENAME = re.compile(r"(?:rename|call)\s+" + _WHICH + r"\s+(?:to\s+|as\s+)?(?P<title>.{1,80})", re.I)
_DELETE = re.compile(r"(?:delete|remove|get\s+rid\s+of)\s+(?:the|my)\s+(?P<which>[\w' -]{0,40}?)\s*"
                     + _THREE_D + r"\s+model", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|will\s+you\s+)", "", said, flags=re.I)
    return re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)


_ME = "\x01Me"                                   # stands in for "my name" until the tool looks it up


_AN_IDEA = {"animal": "it has wings and a crown", "creature": "it has a party hat", "person": "they have a cape and a sword",
            "vehicle": "it’s blue with big wheels", "swimmer": "it has stripes"}


def _works_about(choices: Dict[str, Any]) -> str:
    if choices["thing"] != "fidget board":
        return ""
    return f"It has {works3d.on_it(choices['items'])}. " + works3d.left_over(choices)


async def owner_name(services) -> str:
    """What the owner goes by, or "" when all JARVIS has is "sir". `services` has .get(name)."""
    store, name = services.get("settings_store"), ""
    if store is not None:
        name = ((await store.get("personality", {}) or {}).get("address_user_as") or "").strip()
    name = name or str(getattr(services.get("settings"), "OWNER_NAME", "") or "").strip()
    return "" if name.lower() in ("", "sir", "ma'am", "madam", "boss", "chief", "owner", "the owner", "user", "you", "friend") else name


def _three_d(found) -> bool:
    return bool(re.search(_THREE_D, found.group(0), re.I))


def model_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """3D-model phrases that can't mean anything else: they say "3D", or a 3D file type."""
    said = _said(message)
    if _LIST.fullmatch(said):
        return "my_3d_models", {}
    found = _DELETE.fullmatch(said)
    if found:
        return "delete_3d_model", {"model": found.group("which").strip()}
    found = _SAVE_AS.fullmatch(said)
    if found:
        return "save_3d_model", {"model": (found.group("which") or "").strip(), "format": found.group("fmt").lower()}
    found = _GAP.fullmatch(said)
    if found:
        return "set_printer_gap", {"gap_mm": float(found.group("a") or found.group("b"))}
    found = filament_said(said)
    if found is not None:
        return found
    found = _MY_PRINTER.fullmatch(said)
    if found and models3d.printer_said(found.group("what")) and (found.group("bed") or found.group("printer")
                                                                  or not models3d._BED.search(found.group("what"))):
        return "set_printer", {"printer": found.group("what").strip()}
    found = _SPLIT.fullmatch(said)
    if found:
        which = re.sub(r"^" + _THREE_D + r"\s+", "", (found.group("which") or "").strip(), flags=re.I)
        return "split_3d_model", {"model": "" if which.lower() in ("it", "that", "this", "") else which}
    found = _FITS.fullmatch(said)
    if found:
        which = (found.group("which") or found.group("which2") or found.group("which3") or "").strip()
        return "check_3d_print", {"model": "" if which.lower() in ("it", "that", "this") else which}
    found = _WORKS.fullmatch(said)
    if found and _MOVING.search(found.group("what")) and not _NOT_A_TOY.search(found.group("what")) and _works(found.group("what")):
        return "make_3d_model", {"description": found.group("what").strip(), **({"to_print": True} if re.search(r"\bprint", said, re.I) else {})}
    word = words3d.wanted(said, _ME)
    if word is not None:
        mine = word.text.lower() == _ME.lower()
        args: Dict[str, Any] = {"text": "" if mine else word.text, "kind": word.kind}
        if mine:
            args["my_name"] = True
        for key, value in (("font", word.font if word.font != "bold" else ""), ("color", word.color), ("base_color", word.base),
                           ("shape", word.tag), ("size_cm", word.cm), ("measure", word.measure)):
            if value:
                args[key] = value
        return "make_3d_word", args
    found = _PRINT.fullmatch(said)
    if found:
        return "make_3d_model", {"description": (found.group("what") or found.group("what2")).strip(), "to_print": True}
    found = _TOY.fullmatch(said)
    if found and not _NOT_A_TOY.search(found.group("what")):
        return "make_3d_model", {"description": found.group("what").strip()}
    found = _MAKE.fullmatch(said)
    if found:
        what = (found.group("what") or found.group("what2") or "").strip()
        return "make_3d_model", {"description": what}
    named = _named(said)
    if named is not None and _three_d(named[2]):
        return named[0], named[1]
    return None


def _works(what: str) -> bool:
    if re.search(r"\b(?:for|of|about)\b", re.split(r"\b(?:with|that\s+says?)\b", what, flags=re.I)[0], re.I) and not re.search(_THREE_D + r"|\bprint|\bfidget|\bflexi|\bphone|\btablet|\bipad|\bcables?\b|\bcords?\b", what, re.I):
        return False                               # "a fit test for my new job", "a busy board of tasks"
    try:
        return works3d.wanted(what) is not None
    except works3d.WorksError:                     # "a flexi cat": the tool says which animals there are
        return not re.search(r"\bflexible\b", what, re.I)          # "a flexible schedule"


def _named(said: str):
    for tool, pattern in (("undo_3d_model", _UNDO), ("save_3d_model", _SAVE), ("resize_3d_model", _RESIZE),
                          ("resize_3d_model", _SCALE), ("copy_3d_model", _COPY), ("rename_3d_model", _RENAME),
                          ("change_3d_model", _CHANGE)):
        found = pattern.fullmatch(said)
        if found:
            name = (found.group("which") or found.groupdict().get("which2") or "").strip()
            out: Dict[str, Any] = {"model": re.sub(r"^" + _THREE_D + r"\s+", "", name, flags=re.I)}
            if tool == "change_3d_model":
                out["change"] = found.group("change").strip()
            if tool in ("copy_3d_model", "rename_3d_model") and found.group("title"):
                out["title"] = found.group("title").strip()
            if pattern is _SCALE:
                out["times"] = _factor(found)
            elif tool == "resize_3d_model":
                out["size"] = float(found.group("n"))
                out["unit"] = _unit(found.group("unit"))
                out["measure"] = _MEASURE_NAMES.get((found.group("measure") or "").lower(), "longest")
            return tool, out, found
    return None


def size_change(text: str) -> Optional[Dict[str, Any]]:
    """A change that is only a size -- "twice as big", "make it 10 cm tall", "20% smaller" -- as resize
    arguments ({"times": 2} or {"size", "unit", "measure"}), so it's done exactly by arithmetic, not
    redesigned by the AI. The same wording as saying it with the model's name. None for anything else."""
    said = _said(text)
    said = re.sub(r"^(?:make|scale|resize|size)\s+(?:it|this|that|the\s+(?:whole\s+)?(?:model|thing))\s*", "", said,
                  flags=re.I)
    named = _named("make the model " + said) if said else None
    if named is None or named[0] != "resize_3d_model":
        return None
    return {k: v for k, v in named[1].items() if k != "model"}


def model_named_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"Change the rocket model so …", "save the rocket model": without "3D", only taken when a 3D model has
    that name (the caller checks) -- "change the chat model to qwen" is about AI models."""
    named = _named(_said(message))
    if named is None or _three_d(named[2]) or not named[1]["model"]:
        return None
    return named[0], named[1]


def _pronoun(what: str) -> bool:
    return (what or "").strip().lower() in ("it", "that", "this", "them", "one", "")


def filament_said(said: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Filament, colours, gifts and print reminders: plain words, no model needed to tell."""
    found = _GIFT.fullmatch(said)
    if found:
        what, birthday = found.group("what") or found.group("what2"), found.group("bday") or found.group("bday2")
        who = (found.group("who") or found.group("who2") or "").strip()
        # "make something for dinner" isn't a gift: "something" needs a birthday, or 3D, to be one.
        if who.lower() not in ("me", "us", "you", "dinner", "lunch", "breakfast", "tea") and \
                (what.lower() != "something" or birthday or re.search(_THREE_D, said, re.I)):
            return "make_3d_gift", {"who": who}
    found = _PRINT_DONE.fullmatch(said)
    if found:
        when = (found.group("when") or found.group("when2") or found.group("when3") or "").strip()
        if not re.match(r"(?:in|at)\s", when, re.I):
            when = "in " + when
        if re.search(r"\d|\b(?:an?|one|two|three|half)\b", when, re.I):
            return "schedule_notification", {"message": "Your 3D print should be done: time to take it off the bed.", "when": when}
    found = _HAVE_FILAMENT.fullmatch(said)
    if found and (prints3d.FILAMENT.search(found.group("what")) or "filament" in (found.group("replace") or "").lower()) \
            and prints3d.colours_in(found.group("what")):
        return "set_filaments", {"colours": prints3d.colours_in(found.group("what")), "material": prints3d.material_in(found.group("what")),
                                 "add": bool(found.group("add"))}
    found = _LOW_FILAMENT.fullmatch(said)
    if found:
        what = found.group("what") or found.group("what2") or found.group("what3") or ""
        colours = prints3d.colours_in(what)
        if prints3d.FILAMENT.search(what) and len(colours) == 1:
            return "filament_low", {"colour": colours[0], "material": prints3d.material_in(what),
                                    "out": bool(re.search(r"(?<!running )(?<!almost )(?<!nearly )\bout\s+of\b|\bran\s+out\b|\bis\s+out\b",
                                                          said, re.I))}
    found = _NEEDS.fullmatch(said)
    if found:
        what = found.group("what") or found.group("what2") or ""
        return "filament_colours", {"model": "" if _pronoun(what) else what.strip()}
    found = _ONLY.fullmatch(said)
    if found and (found.group("mine") or prints3d.only_colours(found.group("cols") or "")):
        what = found.group("what") or ""
        colours = [] if found.group("mine") else prints3d.colours_in(found.group("cols"))
        return "only_my_colours", {"model": "" if _pronoun(what) else what.strip(), "colours": colours}
    found = _ALL_AGAIN.fullmatch(said)
    if found:
        what = found.group("what") or ""
        return "only_my_colours", {"model": "" if _pronoun(what) else what.strip(), "colours": ["all"]}
    return None


async def print_match(message: str, shelf) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"I printed the dragon, it came out stuck": only when there's a 3D model by that name ("I printed my
    boarding pass" is paper). "What have I printed?": only once a print has been logged, or with "3D"."""
    if shelf is None:
        return None
    said = _said(message)
    found = _PRINTS.fullmatch(said)
    if found and (re.search(_THREE_D, said, re.I) or await shelf.prints()):
        return "list_3d_prints", {"when": (found.group("when") or "").strip()}
    found = _PRINTED.fullmatch(said) or _CAME_OUT.fullmatch(said)
    if found is None:
        return None
    what, how = (found.group("what") or "").strip(), (found.group("how") or "").strip()
    if _pronoun(what) and not re.search(_THREE_D, said, re.I):
        return None
    if await shelf.find("" if _pronoun(what) else what) is None:
        return None
    return "log_3d_print", {"model": "" if _pronoun(what) else what, "how": how}


def _and(items) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def _spools(have) -> str:
    """"black, white and red PLA, and grey PETG (low)"."""
    groups: Dict[str, list] = {}
    for spool in have:
        groups.setdefault(spool.get("material") or "", []).append(spool["colour"] + (" (low)" if spool.get("low") else ""))
    return _and([_and(colours) + (f" {material}" if material else "") for material, colours in groups.items()])


_HOW = {"good": "came out well", "stuck": "stuck", "loose": "loose", "failed": "failed"}


def _day(at: str) -> str:
    from datetime import datetime

    try:
        when = datetime.fromisoformat(at).astimezone()
    except ValueError:
        return ""
    return when.strftime("%b ") + str(when.day)


async def _on_shopping_list(ctx, item: str) -> str:
    lists = ctx.get("checklists")
    if lists is None:
        return ""
    found = await lists.find("shopping")
    if found is None:
        await lists.create("Shopping list", [item])
        return f"I started a Shopping list with “{item}” on it."
    before = await lists.get(found["id"])
    after = await lists.add(found["id"], [item])
    if len(after["items"]) == len(before["items"]):
        return f"It's on your {found['title']} already."
    return f"I put “{item}” on your {found['title']}."


def _show_on_screen(model_id: str = "") -> None:
    """Open 3D models on any JARVIS screen, at this model (or the list)."""
    bus.publish("ui.open_panel", {"panel": "models3d"}, source="ui")
    bus.publish("models3d.show", {"id": model_id}, source="models3d")


def _size(model: Dict[str, Any]) -> str:
    width, height, depth = model["size_cm"]
    return f"{width:g} × {height:g} × {depth:g} cm (wide × tall × deep)"


def _floating_note(model: Dict[str, Any]) -> str:
    loose = model.get("floating") or []
    if not loose:
        return ""
    one = len(loose) == 1
    return (f" {', '.join(loose[:4])} {'doesn’t' if one else 'don’t'} touch the rest, so a 3D printer would "
            f"print {'it' if one else 'them'} loose; say “change the model so …” to fix that.")


async def _find(ctx, words: str):
    shelf = ctx.get("models3d")
    if shelf is None:
        return None, None, fail("3D models aren't available here.")
    found = await shelf.find(words)
    if found is None:
        listed = await shelf.list()
        if not listed:
            return shelf, None, fail("There are no 3D models yet. Say “make me a 3D model of …”.")
        return shelf, None, fail(f"There's no 3D model called “{words}”. There's "
                                 + ", ".join(m["title"] for m in listed[:8]) + ".")
    return shelf, found, None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "make_3d_model",
        "Design and make a 3D model from a description, in colour: toys (a toy dinosaur, a robot, a race car, an "
        "action figure), props and printable things ('make me a 3D model of a rocket', 'make me a toy dragon', "
        "'3D print me a chess piece'). It opens in 3D models, where it can be spun and downloaded as STL (3D "
        "printing), OBJ or GLB (games, Blender). Also things with parts that really move once 3D printed: a fidget board "
        "with gears, sliders, a joystick, dials and buttons, a fidget spinner, a gyro keychain, flexi (wiggly) animals, "
        "and a fit test for the printer; and everyday things measured to work: a phone or tablet stand, a cable clip "
        "(say how many cables and how thick), a nut and bolt, a box with a sliding lid. Not realistic faces or animals. For a word, a name, a name plate "
        "or a keychain with words on it use make_3d_word.",
        {"type": "object", "properties": {
            "description": {"type": "string", "description": "What to model, in the owner's words"},
            "to_print": {"type": "boolean", "description": "They asked to 3D print it"},
        }, "required": ["description"]},
        permission="tasks.create",
        category="3d model make design shapes stl obj glb print blender low poly toy figurine robot dinosaur car fidget board spinner flexi articulated gyro",
        timeout=300.0,
    )
    async def make_3d_model(ctx, description: str, to_print: bool = False):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        if re.search(r"\bmy\s+name\b", description or "", re.I):
            name = await owner_name(ctx)
            if not name:
                return fail("I don't know your name yet. Say “call me …”, or say the name to put on it.")
            description = re.sub(r"\bmy\s+name\b", lambda _: f"the name “{name}”", description, flags=re.I)
        try:
            model = await shelf.make(description)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(model["id"])
        works = model["spec"].get("works")
        printing = " I can't start a 3D printer myself: download the STL and open it in your printer's app." if to_print else ""
        if works:
            return ok({"model": {k: v for k, v in model.items() if k != "spec"}},
                      f"Made “{model['title']}”, {_size(model)}. {model['note'] + ' ' if model.get('note') else ''}{_works_about(works)}It's open in "
                      f"3D models, with the STL to download and how to print it.{printing} "
                      + ("The smallest number that turns freely is your printer's gap: tell me, e.g. “my printer's gap is 0.3”." if works["thing"] == "fit test" else
                         "The moving parts come off the printer already in place." if works.get("bearing") is not True else "It needs a 608 skate bearing pressed in.")
                      + ("" if shelf.knows_printer or works["thing"] == "fit test" or works.get("bearing") else
                         " First time? Say “make me a fit test” and print that first: it shows what gap your printer needs."))
        if to_print:
            printing += " " + model["printing"]
        return ok({"model": {k: v for k, v in model.items() if k != "spec"}},
                  f"Made “{model['title']}”: {model['parts']} parts, {_size(model)}. "
                  f"{model['note'] + ' ' if model.get('note') else ''}It's open in 3D models, "
                  "where you can spin it and download it as STL or 3MF (3D printing), OBJ or GLB (games, Blender)."
                  f"{printing} Say what to change, e.g. “change the {model['title'].lower()} model so "
                  f"{_AN_IDEA.get((model['spec'].get('kit') or {}).get('kit'), 'it’s taller')}”." + _floating_note(model))

    @registry.add(
        "set_printer",
        "Remember the owner's 3D printer, by name or bed size ('my printer is a Bambu A1 mini', 'my print bed is "
        "220 by 220'), so every 3D model says whether it fits.",
        {"type": "object", "properties": {"printer": {"type": "string", "description": "The printer's name, or the bed size in mm"}},
         "required": ["printer"]},
        permission="tasks.create",
        category="3d printer bed size fits",
    )
    async def set_printer(ctx, printer: str):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        found = models3d.printer_said(printer)
        if found is None:
            names = ", ".join(name for name, _ in models3d.PRINTERS.values())
            return fail(f"I don't know that printer's bed. Say its size, e.g. “my print bed is 220 by 220”. Ones I know by name: {names}.")
        try:
            kept = shelf.set_bed(found["name"], found["bed_mm"])
        except models3d.ModelError as exc:
            return fail(str(exc))
        bed = " × ".join(str(x) for x in kept["bed_mm"] if x)
        return ok({"printer": kept}, f"Got it: {kept['name'] + ', ' if kept['name'] else ''}a {bed} mm bed. Every 3D model now says whether it fits.")

    @registry.add(
        "check_3d_print",
        "Before printing one of the 3D models: does it fit the owner's printer, roughly how much filament, and how to "
        "print it ('will the dragon fit my printer?', 'how much filament does the fidget board need?').",
        {"type": "object", "properties": {"model": {"type": "string", "description": "Which model, by name; empty = the latest"}}},
        permission="tasks.create",
        category="3d model print check fit bed filament",
    )
    async def check_3d_print(ctx, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        whole = await shelf.get(found["id"])
        _show_on_screen(found["id"])
        known = shelf.printer().get("bed_mm")
        return ok({"model": found["id"], "printing": whole["printing"]},
                  f"“{whole['title']}”, {_size(whole)}. {whole['printing']}"
                  + ("" if known else " Tell me your printer (“my printer is a Bambu A1 mini”) and I'll say whether it fits."))

    @registry.add(
        "split_3d_model",
        "One of the 3D models is too big for the owner's printer: cut it into pieces that each fit, to print one by one "
        "and glue together ('split the dragon to fit my printer'). Flat cuts, each closed, nothing turned; never for "
        "things with moving parts. The pieces download from the 3D models screen; nothing is printed.",
        {"type": "object", "properties": {"model": {"type": "string", "description": "Which model, by name; empty = the latest"}}},
        permission="tasks.create",
        category="3d model split cut pieces fit printer bed too big",
    )
    async def split_3d_model(ctx, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            cut = await shelf.pieces(found["id"])
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(found["id"])
        called = shelf.printer().get("name") or "your printer"
        if len(cut) == 1:
            return ok({"model": found["id"], "pieces": 1}, f"“{found['title']}” fits {called} as it is: no need to cut it.")
        return ok({"model": found["id"], "pieces": len(cut)},
                  f"Cut “{found['title']}” into {len(cut)} pieces that each fit {called}. The cuts are flat, so glue them together "
                  "after printing (superglue works for PLA). Download them on the 3D models screen: “in pieces” under Printing it "
                  "(3MF keeps the colours, and each piece is its own object for your printer's app to put on plates).")

    @registry.add(
        "make_3d_gift",
        "Make a 3D printable gift for someone the owner knows ('make a birthday present for Sam', 'make my sister "
        "something for her birthday'): a keychain with their name (a round tag for a pet), using who they are from "
        "get to know me. A model to look at and change; nothing is printed or sent.",
        {"type": "object", "properties": {"who": {"type": "string", "description": "Their name, or who they are: 'my sister'"}},
         "required": ["who"]},
        permission="tasks.create",
        category="3d gift present birthday keychain name someone",
    )
    async def make_3d_gift(ctx, who: str):
        shelf, about = ctx.get("models3d"), ctx.get("about_you")
        if shelf is None:
            return fail("3D models aren't available here.")
        wanted = " ".join((who or "").split()).strip(" ,.?!")
        person = await about.person(wanted) if about is not None and wanted else None
        mine = re.match(r"(?:my|our)\s+", wanted, re.I)
        name = (person or {}).get("name") or ("" if mine else wanted)
        if not name:
            them = re.sub(r"^(?:my|our)\s+", "your ", wanted, flags=re.I)
            return fail(f"What's {them}'s name? Say “make a gift for Sam”, or tell me about them in get to know me.")
        name = name[:1].upper() + name[1:]
        if len(name) > 14 or not re.fullmatch(r"[^\W\d_][\w' -]*", name):
            return fail("Say their name, e.g. “make a birthday present for Sam”.")
        pet = bool((person or {}).get("pet"))
        try:
            model = await shelf.make_words(words3d.Wanted(text=name, kind="keychain", tag="circle" if pet else "heart"),
                                           f"a gift for {wanted}")
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(model["id"])
        when = ""
        if person and person.get("month"):
            from datetime import date

            today = date.today()
            for year in (today.year, today.year + 1):
                try:
                    day = date(year, person["month"], person["day"])
                except ValueError:
                    day = date(year, 2, 28)
                if day >= today:
                    gap = (day - today).days
                    when = (" Their birthday is today!" if gap == 0 else
                            f" Their birthday is {day.strftime('%B')} {day.day}, " + ("tomorrow." if gap == 1 else f"in {gap} days."))
                    break
        return ok({"model": model["id"], "name": name},
                  f"Made a {'round pet tag' if pet else 'heart keychain'} that says “{name}”." + when
                  + " It's on the 3D models screen: change it in words (“make it purple”, “a star tag”), or make them "
                    "something else (“make me a flexi dragon”). Nothing is printed or sent.")

    @registry.add(
        "log_3d_print",
        "The owner 3D printed one of the models: log it, with how it came out ('I printed the dragon, it came out a bit "
        "stuck', 'the fidget board came out great'). Stuck or loose moving parts get the gap to try next.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "how": {"type": "string", "description": "How it came out, in their words"}}},
        permission="tasks.create",
        category="3d print printed log came out stuck loose failed",
    )
    async def log_3d_print(ctx, model: str = "", how: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        went = prints3d.how_it_went(how)
        logged = await shelf.log_print(found["id"], went, how)
        times = logged["printed"]
        say = f"Logged: you printed “{logged['title']}”" + (f", {times} times now" if times > 1 else "") + "."
        say += " " + prints3d.after_print((await shelf.get(found["id"]))["spec"], went, shelf.gap())
        return ok({"model": found["id"], "how": went, "printed": times}, say.strip())

    @registry.add(
        "list_3d_prints",
        "What the owner has 3D printed, from the prints they told JARVIS about: 'what have I printed this month?'.",
        {"type": "object", "properties": {"when": {"type": "string", "description": "today, this week, this month, this year, or empty for all"}}},
        permission="tasks.create",
        category="3d print printed log history list",
    )
    async def list_3d_prints(ctx, when: str = ""):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        done = await shelf.prints(prints3d.since(when))
        span = " ".join(when.split()) or "so far"
        if not done:
            return ok({"prints": []}, f"Nothing logged {span}. Tell me when you print one: “I printed the dragon, it came out great”.")
        lines = [f"{d['title']}, {_day(d['at'])}" + (f" ({_HOW[d['how']]})" if d.get("how") in _HOW else "") for d in done[:15]]
        return ok({"prints": done[:50]}, f"{len(done)} print{'s' if len(done) != 1 else ''} {span}: " + "; ".join(lines) + ".")

    @registry.add(
        "set_filaments",
        "Remember the 3D printing filament the owner has, by colour ('I have black, white and red PLA'; add=true for "
        "'I bought some blue PETG'). 'Make it in my colours' then uses only those.",
        {"type": "object", "properties": {
            "colours": {"type": "array", "items": {"type": "string"}},
            "material": {"type": "string", "description": "PLA, PETG, ... if said"},
            "add": {"type": "boolean", "description": "As well as what they had, rather than instead"}}, "required": ["colours"]},
        permission="tasks.create",
        category="3d printer filament colours spools pla petg have",
    )
    async def set_filaments(ctx, colours, material: str = "", add: bool = False):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        try:
            have = shelf.set_filaments(prints3d.colours_in(" ".join(str(c) for c in colours or [])),
                                       prints3d.material_in(material) or material.strip()[:12], bool(add))
        except models3d.ModelError as exc:
            return fail(str(exc))
        return ok({"filaments": have}, f"Got it: you have {_spools(have)}. “Make it in my colours” uses only those, "
                                       "and “I'm out of white PLA” puts it on your shopping list.")

    @registry.add(
        "filament_low",
        "The owner is low on or out of a 3D printing filament ('I'm out of white PLA', 'running low on black filament'): "
        "noted, and put on their shopping list.",
        {"type": "object", "properties": {
            "colour": {"type": "string"}, "material": {"type": "string"},
            "out": {"type": "boolean", "description": "Out of it, rather than low"}}, "required": ["colour"]},
        permission="tasks.create",
        category="3d printer filament low out shopping list buy",
    )
    async def filament_low(ctx, colour: str, material: str = "", out: bool = False):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        names = prints3d.colours_in(colour)
        if not names:
            return fail("Which colour? E.g. “I'm out of white PLA”.")
        material = prints3d.material_in(material) or material.strip()[:12]
        shelf.mark_filament(names[0], material)
        item = f"{names[0]} {material or 'filament'}"
        listed = await _on_shopping_list(ctx, item)
        return ok({"colour": names[0], "material": material, "out": bool(out)},
                  f"Noted: {'out of' if out else 'low on'} {item}." + (f" {listed}" if listed else ""))

    @registry.add(
        "filament_colours",
        "Which filament colours one of the 3D models needs, and which of those the owner has: 'which filaments do I "
        "need for the dragon?', 'what colours does the fidget board use?'.",
        {"type": "object", "properties": {"model": {"type": "string", "description": "Which model, by name; empty = the latest"}}},
        permission="tasks.create",
        category="3d model colours filament need multi colour",
    )
    async def filament_colours(ctx, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        record = shelf._read(found["id"])
        colours = prints3d.used(shelf._shown(record))
        names = list(dict.fromkeys(c["name"] for c in colours))
        first = colours[0]
        say = (f"“{found['title']}” is all {first['name']}." if len(names) == 1 else
               f"“{found['title']}” is mostly {first['name']} ({round(first['share'] * 100)}%), then {_and(names[1:])}.")
        have = {f["colour"] for f in shelf.filaments()}
        if have:
            missing = [n for n in names if n not in have]
            say += (" You have all of them." if not missing else
                    f" You don't have {_and(missing)}: “make it in my colours” uses only yours.")
        else:
            say += " Tell me what you have (“I have black, white and red PLA”) and I'll say what's missing."
        if len(names) > 1:
            say += (" The 3MF keeps each colour as its own part, for a multi-colour printer or to paint by part in your "
                    "printer's app; with one colour, print it in any.")
        return ok({"model": found["id"], "colours": colours, "missing": [n for n in names if have and n not in have]}, say)

    @registry.add(
        "only_my_colours",
        "Show, save and print one of the 3D models in only some colours: the owner's filaments ('make it in my colours'), "
        "named ones ('make the dragon only black and white'), or its own colours again (colours ['all']).",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "colours": {"type": "array", "items": {"type": "string"}, "description": "Empty = the owner's filaments; ['all'] = its own colours"}}},
        permission="tasks.create",
        category="3d model colours filament only my recolour palette",
    )
    async def only_my_colours(ctx, model: str = "", colours=None):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        wanted = [str(c).lower() for c in colours or []]
        if "all" in wanted:
            whole = await shelf.set_palette(found["id"], [])
            _show_on_screen(found["id"])
            return ok({"model": found["id"]}, f"“{whole['title']}” has all its own colours again.")
        names = prints3d.palette_for(wanted, shelf.filaments())
        if not names:
            return fail("Which colours? Tell me what you have (“I have black, white and red PLA”) or name them "
                        "(“make it only black and white”).")
        changes = prints3d.mapping(shelf._read(found["id"])["spec"], [models3d._colour(n) for n in names])
        whole = await shelf.set_palette(found["id"], names)
        _show_on_screen(found["id"])
        return ok({"model": found["id"], "palette": names, "changes": changes},
                  f"“{whole['title']}” is now only {_and(names)}" + (": " + ", ".join(changes) if changes else ", as it already was")
                  + ". The files use these colours too; “use all its colours again” goes back.")

    @registry.add(
        "set_printer_gap",
        "Remember how big a gap the owner's 3D printer needs between moving parts, from the fit test ('my printer's gap "
        "is 0.3'). Fidget boards, spinners and flexi animals made from then on use it.",
        {"type": "object", "properties": {"gap_mm": {"type": "number", "description": "Millimetres, usually 0.2 to 0.5"}}, "required": ["gap_mm"]},
        permission="tasks.create",
        category="3d printer gap fit tolerance clearance fidget",
    )
    async def set_printer_gap(ctx, gap_mm: float):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        try:
            gap = shelf.set_gap(float(gap_mm))
        except (models3d.ModelError, TypeError, ValueError) as exc:
            return fail(str(exc))
        return ok({"gap_mm": gap}, f"Got it: {gap:g} mm between moving parts, in everything I make from now on. Ones you already have stay as they are; "
                                   "say “change the fidget board model so the gap is " + f"{gap:g}” to rebuild one.")

    @registry.add(
        "make_3d_word",
        "Make a word, a name or a number as a 3D thing to hold: letters standing on a base, a name plate or desk "
        "sign, or a keychain ('make me the word LUCKY in gold', 'make my name in 3D', 'make me a heart keychain that "
        "says MOM'). Cut from real letters, exactly as spelled; it opens in 3D models to spin and download for 3D "
        "printing. Not for text documents, pictures or posters.",
        {"type": "object", "properties": {
            "text": {"type": "string", "description": "What it says, spelled exactly (up to 60 letters)"},
            "my_name": {"type": "boolean", "description": "Use the owner's own name as the text"},
            "kind": {"type": "string", "enum": list(words3d.KINDS),
                     "description": "standing = letters on a base (usual); plate = a name plate or sign; keychain"},
            "font": {"type": "string", "enum": list(words3d.shapes3d.FONTS),
                     "description": "script is cursive; block is extra thick"},
            "color": {"type": "string", "description": "The letters: a colour name, or rainbow"},
            "base_color": {"type": "string", "description": "The base, plate or keychain: a colour name"},
            "shape": {"type": "string", "enum": ["", *words3d.TAGS], "description": "A keychain's shape; empty = a plain tag"},
            "size_cm": {"type": "number", "description": "Only if they said a size"},
            "measure": {"type": "string", "enum": ["height", "width", "longest"]},
        }},
        permission="tasks.create",
        category="3d word name letters keychain name plate sign text spell print lettering",
        timeout=60.0,
    )
    async def make_3d_word(ctx, text: str = "", my_name: bool = False, kind: str = "standing", font: str = "bold", color: str = "",
                           base_color: str = "", shape: str = "", size_cm: float = 0, measure: str = ""):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        if my_name or not (text or "").strip():
            text = await owner_name(ctx) if my_name else ""
            if not text:
                return fail("I don't know your name yet. Say “make the name … in 3D”, or “call me …” first." if my_name
                            else "Say what it should spell, e.g. “make me the word LUCKY”.")
        unknown = [c for c in (color, base_color) if c and c.lower() != "rainbow" and c.lower() not in words3d.COLOURS
                   and not re.fullmatch(r"#[0-9a-fA-F]{6}", c)]
        try:
            want = words3d.Wanted(text=text.strip(), kind=kind if kind in words3d.KINDS else "standing",
                                  font=font if font in words3d.shapes3d.FONTS else "bold", color=(color or "").lower(),
                                  base=(base_color or "").lower(), tag=shape if shape in words3d.TAGS and kind == "keychain" else "",
                                  cm=max(float(size_cm or 0), 0.0), measure=measure if measure in models3d.MEASURES else "")
            model = await shelf.make_words(want)
        except (TypeError, ValueError):
            return fail("Say the size as a number, e.g. “10 cm tall”.")
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(model["id"])
        what = {"keychain": "a keychain", "plate": "a name plate"}.get("plate" if model["title"].endswith(" plate") else want.kind,
                                                                       "letters on a base")
        odd = f" I don't have the colour {' or '.join(unknown)}, so I used my usual." if unknown else ""
        return ok({"model": {k: v for k, v in model.items() if k != "spec"}},
                  f"Made “{want.text[:words3d.MAX_WORD]}” as {what}, {_size(model)}.{odd}"
                  f"{' ' + model['note'] if model.get('note') else ''} It's open in 3D models: spin it, or download the STL to "
                  "3D print it. Say “change the "
                  f"{model['title']} model so it’s gold”, or cursive, or says something else.")

    @registry.add(
        "my_3d_models",
        "The 3D models JARVIS has made: list them, or with `model`, what one is made of.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name. Empty = list them all."},
        }},
        category="3d models list show",
    )
    async def my_3d_models(ctx, model: str = ""):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        if model:
            shelf, found, problem = await _find(ctx, model)
            if problem:
                return problem
            whole = await shelf.get(found["id"])
            _show_on_screen(whole["id"])
            parts = ", ".join(f"{p['name']} ({p['shape']})" for p in whole["spec"]["parts"][:30])
            return ok({"model": whole}, f"“{whole['title']}”: {whole['parts']} parts, {_size(whole)}: {parts}."
                      + _floating_note(whole))
        listed = await shelf.list()
        _show_on_screen()
        if not listed:
            return ok({"models": []}, "There are no 3D models yet. Say “make me a 3D model of …”.")
        return ok({"models": listed}, "Your 3D models: " + ", ".join(m["title"] for m in listed[:20]) + ".")

    @registry.add(
        "change_3d_model",
        "Change one of the 3D models JARVIS made, in words ('make the fins red', 'make it taller', 'add a "
        "window'). The last versions are kept, so a change can be undone.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "change": {"type": "string", "description": "The change, in the owner's words"},
        }, "required": ["change"]},
        permission="tasks.create",
        category="3d model change edit colour bigger",
        timeout=300.0,
    )
    async def change_3d_model(ctx, change: str, model: str = ""):
        sized = size_change(change)
        if sized:                                   # "make it twice as big": exact, no AI
            return await resize_3d_model(ctx, model=model, **sized)
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            changed = await shelf.change(found["id"], change)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(changed["id"])
        return ok({"model": {k: v for k, v in changed.items() if k != "spec"}},
                  f"Changed “{changed['title']}”: now {changed['parts']} parts, {_size(changed)}. "
                  f"{changed['note'] + ' ' if changed.get('note') else ''}"
                  "Say “undo the last change to the model” to go back." + _floating_note(changed))

    @registry.add(
        "resize_3d_model",
        "Make one of the 3D models an exact size, e.g. for 3D printing ('make the rocket model 10 cm tall', "
        "'scale my 3D chair to 4 inches wide'), or a number of times the size it is ('make the rocket model "
        "twice as big': times 2; 'half the size': 0.5; '20% smaller': 0.8). Scales the whole model evenly; "
        "can be undone.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "size": {"type": "number", "description": "The size it should be (or give times instead)"},
            "times": {"type": "number", "description": "How many times its current size, e.g. 2 or 0.5"},
            "unit": {"type": "string", "enum": ["mm", "cm", "m", "in"]},
            "measure": {"type": "string", "enum": ["height", "width", "depth", "longest"],
                        "description": "Which way the size is measured; longest side if not said"},
        }},
        permission="tasks.create",
        category="3d model size resize scale print cm mm inches tall bigger smaller twice half",
    )
    async def resize_3d_model(ctx, size: float = 0, model: str = "", unit: str = "cm", measure: str = "longest",
                              times: float = 0):
        if not size and not times:
            return fail("Say a size (“make it 10 cm tall”) or how much bigger (“make it twice as big”).")
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            if times:
                changed = await shelf.resize(found["id"], 0, "longest", factor=float(times))
            else:
                cm = float(size) * models3d.UNITS_CM.get((unit or "cm").lower(), 1.0)
                changed = await shelf.resize(found["id"], cm, measure if measure in models3d.MEASURES else "longest")
        except (TypeError, ValueError):
            return fail("Say the size as a number, e.g. “make it 10 cm tall”.")
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(changed["id"])
        how = f"{float(times):g}× the size it was: " if times else ""
        return ok({"model": {k: v for k, v in changed.items() if k != "spec"}},
                  f"“{changed['title']}” is now {how}{_size(changed)}. The STL is in millimetres, so a slicer opens it "
                  "at that size. Say “undo the last change to the model” to go back.")

    @registry.add(
        "copy_3d_model",
        "Make a separate copy of one of the 3D models, to try changes on while the original stays as it is "
        "('make a copy of the rocket model', 'duplicate the chair model as Kitchen chair').",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "title": {"type": "string", "description": "A name for the copy, if they said one"},
        }},
        permission="tasks.create",
        category="3d model copy duplicate",
    )
    async def copy_3d_model(ctx, model: str = "", title: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            made = await shelf.copy(found["id"], title)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(made["id"])
        return ok({"model": {k: v for k, v in made.items() if k != "spec"}},
                  f"Made a copy: “{made['title']}”. Changes to it leave “{found['title']}” as it is.")

    @registry.add(
        "rename_3d_model",
        "Rename one of the 3D models ('rename the rocket model to Saturn V').",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "title": {"type": "string", "description": "The new name"},
        }, "required": ["title"]},
        permission="tasks.create",
        category="3d model rename name call",
    )
    async def rename_3d_model(ctx, title: str, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            named = await shelf.rename(found["id"], title)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(named["id"])
        return ok({"model": {k: v for k, v in named.items() if k != "spec"}},
                  f"Renamed “{named['was']}” to “{named['title']}”.")

    @registry.add(
        "undo_3d_model",
        "Undo the last change to one of the 3D models.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
        }},
        permission="tasks.create",
        category="3d model undo back",
    )
    async def undo_3d_model(ctx, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            back = await shelf.undo(found["id"])
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(back["id"])
        return ok({"model": {k: v for k, v in back.items() if k != "spec"}},
                  f"Undid “{back['undone']}” on “{back['title']}”." if back.get("undone")
                  else f"Went back a version of “{back['title']}”.")

    @registry.add(
        "save_3d_model",
        "Save one of the 3D models as files on this PC, in Documents\\JARVIS 3D Models: STL (3D printing), "
        "3MF (3D printing in colour), OBJ (with colours) and GLB, or just the one format asked for.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "format": {"type": "string", "enum": ["all", "stl", "3mf", "obj", "glb"]},
        }},
        permission="files.write",
        risk="low",                          # new files in its own folder in Documents
        category="3d model save export stl 3mf obj glb file print",
    )
    async def save_3d_model(ctx, model: str = "", format: str = "all"):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        formats = None if (format or "all") == "all" else [format]
        try:
            saved = await shelf.save(found["id"], formats)
        except models3d.ModelError as exc:
            return fail(str(exc))
        names = ", ".join(path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for path in saved["files"])
        return ok(saved, f"Saved “{found['title']}” to {saved['folder']}: {names}.")

    @registry.add(
        "delete_3d_model",
        "Delete one of the 3D models JARVIS made (and its earlier versions). Asks first.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name"},
        }, "required": ["model"]},
        permission="tasks.create",
        risk="high",
        confirm_summary=lambda a: f"Delete the 3D model “{a.get('model') or 'the latest one'}” and its earlier versions?",
        category="3d model delete remove",
    )
    async def delete_3d_model(ctx, model: str):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        gone = await shelf.delete(found["id"])
        audit = ctx.get("audit")
        if audit is not None:
            await audit.record("models3d.deleted", subject=gone["title"], detail={"id": gone["id"]})
        return ok(gone, f"Deleted the 3D model “{gone['title']}”.")
