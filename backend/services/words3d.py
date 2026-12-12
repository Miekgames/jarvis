"""Words you can hold (2.0.3): "make me the word LUCKY", "a keychain that says MOM", "a name plate for Alex".

No AI in this: the letters are cut from a font on this PC (shapes3d.py), so it says exactly what was asked, at
once, every time. What comes out is an ordinary 3D model -- change it, resize it, undo, print it.

  * standing  -- letters on a base, one piece (the dot on an "i" is held by a small strut behind);
  * plate     -- raised letters on a rounded plate, as many lines as it takes;
  * keychain  -- a small plate with a hole for the ring, or a heart, star or circle with a ring on top.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from . import shapes3d

MAX_WORD = 60
STANDING_MAX = 16                      # more than this is too long to stand in a row: it goes on a plate
KINDS = ("standing", "plate", "keychain")
TAGS = ("heart", "star", "circle")     # what a keychain can be shaped like, besides a plain one
RAINBOW = ("#e2483d", "#f08a3c", "#f7c548", "#58b368", "#3b82d0", "#8a5fd0", "#ea6fa8")
COLOURS = {
    "red": "#e2483d", "orange": "#f08a3c", "yellow": "#f7c548", "green": "#58b368", "blue": "#3b82d0", "purple": "#8a5fd0",
    "pink": "#ea6fa8", "white": "#f4f4f2", "black": "#23252b", "grey": "#8f959e", "gray": "#8f959e", "silver": "#c0c4cc",
    "gold": "#d4a82a", "golden": "#d4a82a", "brown": "#8a5a3b", "wood": "#b98a5a", "wooden": "#b98a5a", "teal": "#2a9d8f",
    "cyan": "#38c6d9", "navy": "#24346b", "turquoise": "#3cc8b4", "lime": "#9bd13c", "maroon": "#7d2330",
}


class Wanted(NamedTuple):
    text: str
    kind: str = "standing"
    font: str = "bold"
    color: str = ""                    # a colour name, "rainbow", or #rrggbb
    base: str = ""                     # the base or plate's colour
    tag: str = ""                      # heart, star or circle
    cm: float = 0.0                    # how tall (standing) or wide (the others); 0 = the usual
    measure: str = ""


# ======================================================================================
# what they said
# ======================================================================================
_D3 = r"3\s?-?d"
# Without "3D" in the sentence only these mean something to hold: "write the word hello" is about text.
_MAKE = r"(?:(?:make|build|create|design)\s+(?:(?P<me>me|us)\s+)?|" + _D3 + r"[\s-]+print\s+(?:(?P<me2>me|us)\s+)?)"
_MAKE_3D = r"(?:(?:make|build|create|design|generate|print|write|spell(?:\s+out)?|do|give|" + _D3 + r"[\s-]+print)\s+(?:(?P<me>me|us)\s+)?)"
_KIND = (r"(?P<kind>key\s?-?\s?(?:chain|ring|tag|fob)|(?:name|desk|door)\s?-?\s?(?:plate|plaque|sign|tag)|(?:bag|luggage)\s+tag|"
         + r"(?:" + _D3 + r"|raised)\s+(?:sign|plaque|plate|letters|words?|text|lettering|logo)|(?:block\s+|big\s+|standing\s+)?letters)")
_SAYS = r"(?P<says>that\s+(?:says?|spells?|reads?)|which\s+says|saying|says|spelling|reading|with\s+the\s+(?:words?|names?|letters|text|initials?)|with|for|:)"
_THE_WORD = r"(?:(?P<art>a|an|the|some)\s+)?(?:(?P<pre>[a-z ]{1,40}?)\s+)??(?:words?|names?|letters|initials?|text|number|phrase)\s+(?P<text>.+)"
_THING_SAYS = r"(?:(?:a|an|the|some|my)\s+)?(?:(?P<pre>[a-z0-9 -]{1,50}?)\s+)??" + _KIND + r"(?:\s+(?P<mid>[a-z ]{1,40}?))??\s*" + _SAYS + r"\s*(?P<text>.+)"
_MY_THING = (r"(?:(?:a|an|my)\s+)?(?:(?P<pre>[a-z0-9 -]{1,50}?)\s+)?" + _KIND                # "a keychain with my name on it"
             + r"\s+(?:with|of|for|that\s+says)\s+(?:my\s+name|me)(?:\s+on\s+it)?(?P<rest>\s+.+)?")
_MY_NAME = r"my\s+name(?P<rest>\s+.+)?"
_QUOTED = r"[\"“'‘](?P<text>[^\"”]{1,60}?)[\"”'’](?P<rest>\s+.+)"
# "Make the word document shorter", "the words in my essay", "the name tag": not something to spell.
_NOT_A_WORD = re.compile(r"^(?:docs?|documents?|docx|files?|counts?|processors?|lists?|search(?:es)?|games?|puzzles?|clouds?|of|in|on|from|for|to|at|"
                         r"is|are|was|that|which|bold|italic|bigger|smaller|shorter|longer|larger|better|easier|rhyme|stand|match|fit|plural|art|app|"
                         r"template|plan|ideas?|problems?|generator|tags?|plates?|signs?|badges?|crunching|between)\b", re.I)
_NOT_3D = re.compile(r"\b(?:docs?|documents?|docx|pdf|excel|spreadsheet|email|e-mail|song|poem|story|essay|messages?|notes?|reminder|list|website|page|"
                     r"presentation|image|picture|drawing|photo|wallpaper|poster|card|tattoo)\b|\b(?:in|into|to|on|at)\s+(?:my|the|this|that)\b", re.I)

_FONT_WORDS = (
    (r"cursive|script|hand\s?written|handwriting|fancy|joined(?:\s|-)up|signature", "script"), (r"block|chunky|fat|thick|heavy|big\s+block|impact", "block"),
    (r"rounded|round|bubble|soft", "round"), (r"fun|funny|comic|cartoon|kids?|playful|silly", "fun"),
    (r"serif|classic|elegant|old[\s-]fashioned|roman|formal", "serif"), (r"typewriter|pixel|code|computer|robot|mono(?:space)?", "typewriter"),
    (r"bold|plain|simple|normal", "bold"),
)
_COLOUR = r"(?P<{0}>rainbow|multi\s?-?colou?r(?:ed)?|colou?rful|all\s+(?:the\s+)?colou?rs|different\s+colou?rs|" + "|".join(sorted(COLOURS, key=len, reverse=True)) + r")"
_FONTS = "(?P<font>" + "|".join(pattern for pattern, _ in _FONT_WORDS) + ")"
_UNIT = r"(?P<unit>mm|millimet(?:er|re)s?|cm|centimet(?:er|re)s?|in|inch(?:es)?|m|met(?:er|re)s?|\")"
_TAILS = (                                       # taken off the end, one at a time
    ("drop", re.compile(r"[\s,]+(?:please|for\s+me|on\s+it|on\s+the\s+front|to\s+print|to\s+3\s?d\s+print|(?:that|so)\s+i\s+can\s+(?:3\s?-?d\s+)?print(?:\s+it)?)$", re.I)),
    ("threed", re.compile(r"[\s,]+(?:in|as)\s+(?:a\s+)?" + _D3 + r"(?:\s+(?:model|print|letters?|text))?$", re.I)),
    ("size", re.compile(r"[\s,]+(?:that(?:'s|\s+is)\s+|about\s+|and\s+)?(?P<n>\d+(?:\.\d+)?)\s*" + _UNIT + r"\s*(?P<way>tall|high|wide|long|across|big)?$", re.I)),
    ("base", re.compile(r"[\s,]+(?:on|with|and)\s+(?:a\s+|an\s+)?" + _COLOUR.format("colour") + r"\s+(?:base|plate|background|back|stand|plaque|bottom)$", re.I)),
    ("kind", re.compile(r"[\s,]+(?:as|on|into|onto)\s+(?:a\s+|an\s+)?(?P<what>(?:[a-z-]+\s+){0,2}(?:key\s?-?\s?(?:chain|ring|tag|fob)|(?:name\s?|desk\s|door\s)?(?:plate|plaque|sign|tag)|stand|base))$", re.I)),
    ("color", re.compile(r"[\s,]+(?:in|with|and\s+make\s+it|coloured|colored|painted)\s+" + _COLOUR.format("colour")
                         + r"(?:\s+colou?rs?)?(?:\s+(?:and\s+)?" + _FONTS + r")?(?:\s+(?:letters?|lettering|text|writing))?$", re.I)),
    ("font", re.compile(r"[\s,]+(?:in|with|using)\s+(?:a\s+|an\s+)?" + _FONTS + r"(?:\s+" + _COLOUR.format("after") + r")?(?:\s+colou?rs?)?(?:\s+(?:letters?|lettering|font|style|writing|text))?$", re.I)),
    ("case", re.compile(r"[\s,]+in\s+(?P<case>all\s+caps|capitals|capital\s+letters|caps|upper\s?case|lower\s?case|small\s+letters)$", re.I)),
)


def _font_of(words: str) -> str:
    for pattern, font in _FONT_WORDS:
        if re.fullmatch(r"(?:" + pattern + r")", (words or "").strip(), re.I):
            return font
    return ""


def _colour_of(word: str) -> str:
    word = (word or "").lower()
    return "rainbow" if re.match(r"rainbow|multi|colou?rful|all|different", word) else word if word in COLOURS else ""


def _kind_of(word: str) -> str:
    word = re.sub(r"[\s-]+", "", (word or "").lower())
    if re.search(r"key|bagtag|luggagetag", word):
        return "keychain"
    return "plate" if re.search(r"plate|plaque|sign|tag", word) else "standing"


def _before(words: str, found: Dict[str, Any]) -> bool:
    """The describing words in front: "gold cursive", "red heart shaped". False if one of them means nothing here."""
    said = re.sub(r"\b(?:little|small|big|cute|nice|cool|new|custom|personali[sz]ed|printable|simple|shaped|standing|and|with|a|" + _D3 + r")\b", " ", (words or "").lower().replace("-", " "))
    for word in said.split():
        if word in ("heart", "star", "circle", "round") and word != "round" or word == "round" and found.get("kind") == "keychain":
            found["tag"] = "circle" if word == "round" else word
        elif _colour_of(word):                                   # "a red keychain": the keychain is red, not the letters
            on_base = found.get("kind") in ("plate", "keychain") and _colour_of(word) != "rainbow"
            found.setdefault("base" if on_base else "color", _colour_of(word))
        elif _font_of(word):
            found.setdefault("font", _font_of(word))
        else:
            return False
    return True


def wanted(message: str, my_name: str = "", in_3d: bool = False) -> Optional[Wanted]:
    """What to spell, and how, from a sentence; None when it isn't asking for letters to hold.

    `in_3d`: they're already talking about 3D (the 3D models page), so "the word LUCKY in gold" is enough.
    "my name" needs `my_name`; without one the text comes back empty, so the caller can ask."""
    said = " ".join((message or "").replace("’", "'").split()).strip().rstrip(".!?")
    sure = in_3d or bool(re.search(r"\b" + _D3 + r"\b", said, re.I))
    verb = re.match(_MAKE_3D if sure else _MAKE, said, re.I)
    if not verb and not in_3d:
        return None
    me = bool(verb and any(verb.groupdict().values()))
    rest = said[verb.end():] if verb else said
    sure = sure or bool(verb and re.match(_D3, verb.group(0), re.I))

    thing = re.fullmatch(_MY_THING, rest, re.I)
    if thing:
        found: Dict[str, Any] = {"kind": _kind_of(thing.group("kind"))}
        if _before(thing.group("pre") or "", found) and _tails("\0" + (thing.group("rest") or ""), found) == "\0":
            return _finish(my_name, found)
        return None
    for pattern, text in ((_MY_NAME, my_name), (_QUOTED, None)):     # "make my name in 3D", "make “hi” as a keychain"
        hit = re.fullmatch(pattern, rest, re.I)
        if hit:
            found = {}
            left = _tails("\0" + (hit.group("rest") or ""), found)
            if left == "\0" and (sure or found.get("kind")):
                return _finish(text if text is not None else hit.group("text"), found)
            return None
    hit = re.fullmatch(_THING_SAYS, rest, re.I)
    if hit:
        found = {"kind": _kind_of(hit.group("kind"))}
        if _before(hit.group("pre") or "", found) and _before(hit.group("mid") or "", found):
            says, text = hit.group("says").lower(), hit.group("text").strip()
            named = says in ("with", "for", ":")
            if named and not re.match(r"[\"“'‘]", text):
                # "a name plate for Alex" is a name; "a keychain for my mom" and "a keychain with a cat" aren't words to put on it.
                if re.match(r"(?:my|a|an|the|our|his|her|their|your|some|each|every|it|this|that|two|three)\b", text, re.I) or len(text.split()) > 8 \
                        or found["kind"] == "standing":
                    return None
            return _spelled(text, found, True)
    hit = re.fullmatch(_THE_WORD, rest, re.I)
    if hit and not _NOT_A_WORD.match(hit.group("text")):
        found = {}
        art = (hit.group("art") or "").lower()
        if _before(hit.group("pre") or "", found) and (sure or art == "the"):
            return _spelled(hit.group("text"), found, sure, clear=sure or me)
    return None


def _spelled(text: str, found: Dict[str, Any], sure: bool, clear: bool = True) -> Optional[Wanted]:
    quoted = re.match(r"^[\"“‘'](?P<text>.{1,200}?)[\"”’'](?P<rest>(?:[\s,].*)?)$", text.strip())
    if quoted:
        rest = _tails("\0" + quoted.group("rest"), found)
        return _finish(quoted.group("text"), found) if rest == "\0" else None
    plain = len(found)
    text = _tails(text, found)
    if not text or not sure and not found.get("kind") and _NOT_3D.search(text):
        return None
    # "Make the word red" is about a word already there; "make me the word red", "make the word RED" aren't.
    if not clear and not text.isupper() and len(found) == plain:
        return None
    return _finish(text, found)


def _tails(text: str, found: Dict[str, Any]) -> str:
    """Take "in gold", "as a keychain", "10 cm tall"... off the end, into `found`."""
    changed = True
    while changed:
        changed = False
        for what, pattern in _TAILS:
            hit = pattern.search(text)
            if not hit or hit.start() == 0:
                continue
            if what == "threed":
                found["threed"] = True
            elif what == "size":
                unit = hit.group("unit").lower()
                per = 0.1 if unit.startswith(("mm", "mil")) else 2.54 if unit.startswith(("in", '"')) else 100.0 if unit[0] == "m" else 1.0
                found["cm"] = round(float(hit.group("n")) * per, 2)
                found["measure"] = {"tall": "height", "high": "height"}.get((hit.group("way") or "").lower(), "width" if hit.group("way") else "")
            elif what == "kind":
                words = hit.group("what").split()
                end = 2 if len(words) > 1 and re.fullmatch(r"(?:key|name|desk|door)", words[-2], re.I) else 1
                probe = {**found, "kind": _kind_of(" ".join(words[-end:])) if words[-1].lower() not in ("stand", "base") else "standing"}
                if not _before(" ".join(words[:-end]), probe):
                    continue
                found.update(probe)
            elif what == "base":
                found["base"] = _colour_of(hit.group("colour"))
            elif what == "color":
                if hit.group("font") and not _font_of(hit.group("font")):
                    continue
                found["color"] = _colour_of(hit.group("colour"))
                if hit.group("font"):
                    found["font"] = _font_of(hit.group("font"))
            elif what == "font":
                if not _font_of(hit.group("font")):
                    continue
                found["font"] = _font_of(hit.group("font"))
                if hit.group("after"):
                    found["color"] = _colour_of(hit.group("after"))
            elif what == "case":
                found["case"] = "lower" if re.match(r"lower|small", hit.group("case"), re.I) else "upper"
            text = text[:hit.start()]
            changed = True
            break
    return text.strip() if text != "\0" else text


def _finish(text: str, found: Dict[str, Any]) -> Wanted:
    text = re.sub(r"\s+", " ", text).strip(" \"“”")[:MAX_WORD * 4]
    font = found.get("font", "bold")
    if found.get("case") == "upper" or text.islower() and found.get("case") != "lower" and font != "script":
        text = text.upper()                                          # said out loud it comes in small letters: capitals stand better
    elif text.islower() and font == "script" and found.get("case") != "lower":
        text = text.title()
    elif found.get("case") == "lower":
        text = text.lower()
    return Wanted(text=text, kind=found.get("kind", "standing"), font=font, color=found.get("color", ""), base=found.get("base", ""),
                  tag=found.get("tag", "") if found.get("kind") == "keychain" else "", cm=found.get("cm", 0.0), measure=found.get("measure", ""))


_IT = r"(?:it|them|this|that|the\s+(?:word|words|name|text|letters?|lettering|writing))"
_IT_SAYS = re.compile(r"^(?:make|have|let|change|get)\s+(?:it|this|that|the\s+\w+(?:\s+\w+)?)\s+(?:to\s+|so\s+(?:that\s+)?it\s+)?(?:say|spell|read)s?\s+(?P<text>.+)$"
                      r"|^(?:change|switch)\s+the\s+(?:word|words|name|text|letters)\s+to\s+(?P<text2>.+)$", re.I)
_IT_IS = re.compile(r"^(?:make|turn|change|paint|colou?r|put|have)\s+" + _IT + r"(?:\s+(?:to|into|as|in|on))*\s+(?P<how>.+)$", re.I)
_BASE_IS = re.compile(r"^(?:make|turn|change|paint|colou?r)\s+the\s+(?:base|plate|background|back|stand|key\s?chain|heart|star|circle|tag|sign)\s+(?:to\s+)?"
                      + _COLOUR.format("colour") + r"$", re.I)


def changed(want: Wanted, change: str) -> Optional[Wanted]:
    """The same thing with a change that needs no AI: "make it say DAD", "make it gold", "make the base black", "in
    cursive", "make it a heart keychain". None when it's something else ("add a crown on top")."""
    said = re.sub(r"\s+(?:please|instead)$", "", " ".join((change or "").replace("’", "'").split()).strip().rstrip(".!?"), flags=re.I)
    for pattern, to in ((r"^(?:it\s+|they\s+)?(?:says?|spells?|reads?)\s+", "make it say "),        # "change the LUCKY model to say HAPPY"
                        (r"^(?:it's|it\s+is|they're|they\s+are)\s+", "make it "), (r"^(the\s+\w+)\s+(?:is|are)\s+", r"make \1 ")):
        said = re.sub(pattern, to, said, flags=re.I)
    base = _BASE_IS.match(said)
    if base:
        return want._replace(base=_colour_of(base.group("colour"))) if _colour_of(base.group("colour")) != "rainbow" else None
    says = _IT_SAYS.match(said)
    text = (says.group("text") or says.group("text2")).strip() if says else ""
    found: Dict[str, Any] = {}
    if says and not (says.group("text2") and (_colour_of(text) or _font_of(text))):
        quoted = re.match(r"^[\"“‘'](?P<text>.{1,200}?)[\"”’'](?P<rest>(?:[\s,].*)?)$", text)
        left = _tails("\0" + quoted.group("rest"), found) if quoted else _tails(text, found)
        if quoted and left != "\0" or not left:
            return None
        new = _finish(quoted.group("text") if quoted else left, {"font": want.font, **found})
        return want._replace(text=new.text, **{k: found[k] for k in ("kind", "font", "color", "base", "tag") if k in found})
    how = _IT_IS.match(said)
    words = (how.group("how") if how else text or said).strip()
    bare = re.sub(r"^(?:a|an)\s+", "", words, flags=re.I)
    for probe in (f"\0 in {words}", f"\0 as a {bare}", f"\0 {words}"):
        found = {"kind": want.kind} if " in " in probe else {}
        before = dict(found)
        if _tails(probe, found) == "\0" and found != before and "cm" not in found and "threed" not in found:
            if "case" in found:
                return want._replace(text=want.text.upper() if found["case"] == "upper" else want.text.lower())
            if "kind" in found and found["kind"] != want.kind:
                found.setdefault("tag", "")
            return want._replace(**{k: v for k, v in found.items() if k in ("kind", "font", "color", "base", "tag")})
    return None


# ======================================================================================
# building it
# ======================================================================================
def _lines(text: str, most: int) -> List[str]:
    """The words on as few lines as fit `most` letters each, evenly."""
    words, best = text.split(), [text]
    for count in range(1, len(words) + 1):
        lines, target = [], max(len(text) / count, 1)
        line = ""
        for word in words:
            if line and len(lines) < count - 1 and len(line) + 1 + len(word) / 2 > target:
                lines.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        best = [*lines, line]
        if max(map(len, best)) <= most:
            break
    return best


def _colour(name: str, usual: str) -> str:
    return COLOURS.get(name, name if re.fullmatch(r"#[0-9a-fA-F]{6}", name or "") else usual)


def _dark(colour: str) -> bool:
    r, g, b = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
    return 0.3 * r + 0.59 * g + 0.11 * b < 140


def _letter_parts(line: str, font: str, colours: List[str], scale: float, left: float, baseline: float, z: float, depth: float) -> List[Dict[str, Any]]:
    """One line of letters, in place: one part, or one for each letter when the colours change."""
    letters = shapes3d.letters(line, font)
    groups = [letters] if len(colours) == 1 else [(letter,) for letter in letters]
    parts, start = [], min(letter.left for letter in letters)
    for i, group in enumerate(groups):
        points = [p for letter in group for outer, _ in letter.islands for p in outer]
        low = (min(p[0] for p in points), min(p[1] for p in points))
        high = (max(p[0] for p in points), max(p[1] for p in points))
        text = line if len(groups) == 1 else group[0].char
        parts.append({"name": f"“{text}”" if len(groups) == 1 else f"letter {text}", "shape": "text", "text": text, "font": font,
                      "size": [(high[0] - low[0]) * scale, (high[1] - low[1]) * scale, depth],
                      "at": [left + ((low[0] + high[0]) / 2 - start) * scale, baseline + (low[1] + high[1]) / 2 * scale, z],
                      "color": colours[i % len(colours)]})
    return parts


def _struts(line: str, font: str, scale: float, left: float, baseline: float, z: float, depth: float, colours: List[str]) -> List[Dict[str, Any]]:
    """A small bar behind each piece of a letter that would hang in the air: the dot on an "i", an accent, a quote mark."""
    letters, out = shapes3d.letters(line, font), []
    start = min(letter.left for letter in letters)
    for index, letter in enumerate(letters):
        for outer, _ in letter.islands:
            lowest = min(p[1] for p in outer)
            if lowest < 0.03:
                continue                                             # stands on the base
            foot = [p[0] for p in outer if p[1] < lowest + 0.03]
            x = (min(foot) + max(foot)) / 2
            under = [0.0]                                            # what's below it, or the base
            for other in letters:
                for ring, _ in other.islands:
                    if ring is outer:
                        continue
                    for a, b in zip(ring, ring[1:] + ring[:1]):
                        if (a[0] > x) != (b[0] > x):
                            y = a[1] + (x - a[0]) * (b[1] - a[1]) / (b[0] - a[0])
                            if y < lowest:
                                under.append(y)
            bottom, top = max(under) - 0.06, lowest + 0.06
            out.append({"name": f"strut behind the {letter.char}", "shape": "box", "size": [0.09 * scale, (top - bottom) * scale, depth * 0.45],
                        "at": [left + (x - start) * scale, baseline + (top + bottom) / 2 * scale, z - depth * 0.25], "color": colours[index % len(colours)]})
    return out


def _width(line: str, font: str) -> float:
    letters = shapes3d.letters(line, font)
    return max(x.right for x in letters) - min(x.left for x in letters)


def _reach(line: str, font: str) -> Tuple[float, float]:
    ys = [p[1] for letter in shapes3d.letters(line, font) for outer, _ in letter.islands for p in outer]
    return min(ys), max(ys)


def spec(want: Wanted) -> Tuple[Dict[str, Any], str]:
    """(the design, anything that had to be left out). "flat": it's printed lying on its back."""
    text, missing = shapes3d.can_write(want.text[:MAX_WORD], want.font)
    if not text:
        raise shapes3d.ShapeError("Say what it should spell, e.g. “make me the word LUCKY”." if not want.text.strip()
                                  else f"I can't make “{want.text[:30]}” in letters; I have no outlines for those characters.")
    kind = _kind_for(want, text)
    note = f" I left out {' '.join(missing)}, which this font doesn't have." if missing else ""
    if len(want.text) > MAX_WORD:
        note += f" I stopped at {MAX_WORD} letters."
    if kind == "standing":
        parts = _standing(text, want)
    elif kind == "keychain" and want.tag in TAGS:
        parts = _tag(text, want)
    else:
        parts = _plate(text, want, ring=kind == "keychain")
    return {"title": title(want), "parts": parts, **({} if kind == "standing" else {"flat": True})}, note


def _kind_for(want: Wanted, text: str) -> str:
    kind = want.kind if want.kind in KINDS else "standing"
    return "plate" if kind == "standing" and len(text) > STANDING_MAX else kind


def title(want: Wanted) -> str:
    text, _ = shapes3d.can_write(want.text[:MAX_WORD], want.font)
    return (text + {"plate": " plate", "keychain": " keychain"}.get(_kind_for(want, text), ""))[:80].strip()


def _colours_for(want: Wanted, usual: str) -> List[str]:
    return list(RAINBOW) if want.color == "rainbow" else [_colour(want.color, usual)]


def _standing(text: str, want: Wanted) -> List[Dict[str, Any]]:
    cap = _reach("H", want.font)[1]
    scale = 5.0 / cap                                                # capitals 5 cm tall
    colours = _colours_for(want, COLOURS["blue"])
    depth, sink = 1.6, 0.02 * scale
    width, low = _width(text, want.font) * scale, _reach(text, want.font)[0] * scale
    tails = low < -0.06 * scale
    base = max(1.0, -low + 0.35)
    usual = COLOURS["white"] if want.color == "rainbow" or _dark(colours[0]) else "#3a4150"
    # The tail of a "y" has to show or it reads as a "v": the letters then stand a little out of the front of the base.
    deep, back = (depth + 1.2, -0.9) if tails else (depth + 1.8, 0.0)
    return [{"name": "base", "shape": "roundbox", "round": 0.25 if tails else 0.4, "size": [width + 1.6, base, deep], "at": [0, base / 2, back],
             "color": _colour(want.base, usual)},
            *_letter_parts(text, want.font, colours, scale, -width / 2, base - sink, 0, depth),
            *_struts(text, want.font, scale, -width / 2, base - sink, 0, depth, colours)]


def _plate(text: str, want: Wanted, ring: bool) -> List[Dict[str, Any]]:
    """Raised letters on a plate standing up, its back flat for printing."""
    lines = _lines(text, 12 if ring else 14)
    cap = _reach("H", want.font)[1]
    height, gap, thick, rise = (1.1, 0.45, 0.3, 0.2) if ring else (2.4, 1.0, 0.6, 0.5)
    scale, margin = height / cap, height * 0.55
    widths = [_width(line, want.font) * scale for line in lines]
    low = min(0.0, _reach(lines[-1], want.font)[0] * scale)
    high = max(height, _reach(lines[0], want.font)[1] * scale)
    tall = high - low + (len(lines) - 1) * (height + gap) + 2 * margin
    hole = tall * 0.42 if ring and len(lines) == 1 else 0.0          # room for the hole beside one line, above several
    above = min(tall, max(widths) + 2 * margin) * 0.40 if ring and not hole else 0.0
    wide, tall = max(widths) + 2 * margin + hole, tall + above
    colours = _colours_for(want, COLOURS["white"])
    usual = COLOURS["blue"] if want.color != "rainbow" and not _dark(colours[0]) else COLOURS["white"] if want.color != "rainbow" else COLOURS["navy"]
    plate = {"name": "plate", "shape": "plate", "round": 0.5, "size": [wide, tall, thick], "at": [0, tall / 2, 0], "color": _colour(want.base, usual)}
    if ring:
        plate["ring"] = "left" if hole else "top"
    parts, baseline = [plate], tall - above - margin - high
    for line, width in zip(lines, widths):
        parts += _letter_parts(line, want.font, colours, scale, -width / 2 + hole / 2, baseline, thick / 2 + rise / 2 - 0.02, rise + 0.04)
        baseline -= height + gap
    return parts


def _tag(text: str, want: Wanted) -> List[Dict[str, Any]]:
    """A heart with a hole for the ring, or a star or a circle with a ring on top, and the words on it."""
    shape, size = want.tag, 5.0
    wide, tall, up = {"heart": (0.54, 0.25, -0.05), "star": (0.46, 0.24, 0.0), "circle": (0.74, 0.42, 0.0)}[shape]
    lines = _lines(text, 8)
    cap = _reach("H", want.font)[1]
    span = max(_width(line, want.font) for line in lines)
    rows = len(lines) + (len(lines) - 1) * 0.35
    scale = min(size * wide / span, size * tall / (rows * cap))
    thick, rise = 0.35, 0.2
    colours = _colours_for(want, COLOURS["white"])
    usual = COLOURS["red"] if want.color != "red" and (want.color == "rainbow" or not _dark(colours[0])) else COLOURS["white"]
    body = _colour(want.base, "#23252b" if want.color == "rainbow" else usual)
    middle = size / 2
    parts = [{"name": shape, "shape": "cylinder" if shape == "circle" else shape, "size": [size, size, thick], "at": [0, middle, 0], "color": body,
              **({"axis": "z"} if shape == "circle" else {"ring": "top"} if shape == "heart" else {})}]
    if shape != "heart":
        parts.append({"name": "ring", "shape": "torus", "axis": "z", "hole": 0.55, "size": [1.2, 1.2, thick], "color": body,
                      "at": [0, middle + size * 0.5 + (0.32 if shape == "circle" else 0.2), 0]})
    height = cap * scale
    baseline = middle + up * size + (rows * height) / 2 - height
    for line in lines:
        parts += _letter_parts(line, want.font, colours, scale, -_width(line, want.font) * scale / 2, baseline, thick / 2 + rise / 2 - 0.02, rise + 0.04)
        baseline -= height * 1.35
    return parts
