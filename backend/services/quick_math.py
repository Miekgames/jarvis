"""Quick math and conversions by voice (3.0, the owner's list 79): "what's the square root of 144", "20% tip on
45 dollars", "how many km in 5 miles", "convert 20 dollars to euros" -- answered at once, without waiting for the AI.

Plain sums ("what's 17 times 23") were already answered on the spot (ai/specialists.py). This adds the other
everyday kinds. Every number is worked out here, never guessed by a model; units go through the converter in
services/quickfacts.py and money through its exchange rates (European Central Bank reference rates). A question
this doesn't recognise is left for the AI, as before.
"""
from __future__ import annotations

import math
import re
from typing import Any, Dict, Optional, Tuple

from . import quickfacts as qf

_NUMBER = r"-?\d[\d,]*(?:\.\d+)?"
_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:quick(?:\s+question)?[,:]?\s+)?"
                   r"(?:please\s+|(?:can|could|would)\s+you\s+(?:please\s+)?(?:tell\s+me\s+)?)?"
                   r"(?:what(?:'s|\s+is|\s+are|\s+would\s+be)\s+|how\s+much\s+is\s+|calculate\s+|work\s+out\s+|"
                   r"figure\s+out\s+)?", re.I)
_TAIL = re.compile(r"(?:\s+(?:please|for\s+me|jarvis|exactly|roughly|approximately))+$", re.I)
_WORDS = {"a": 1.0, "an": 1.0, "one": 1.0, "two": 2.0, "three": 3.0, "four": 4.0, "five": 5.0, "six": 6.0,
          "seven": 7.0, "eight": 8.0, "nine": 9.0, "ten": 10.0, "twelve": 12.0, "twenty": 20.0, "hundred": 100.0,
          "a hundred": 100.0, "a thousand": 1000.0, "a dozen": 12.0, "half a": 0.5}
_AMOUNT = r"(?P<amount>" + _NUMBER + r"|a\s+hundred|a\s+thousand|a\s+dozen|half\s+a|a|an|one|two|three|four|five|" \
          r"six|seven|eight|nine|ten|twelve|twenty|hundred)"
_UNIT = r"(?P<{}>[a-z°$€£¥'\"][a-z°²/. ']{{0,28}}?)"
_SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY"}
# Three-letter codes said on their own are only taken when they're real ones (so "the" isn't a currency).
_CODES = {"usd", "eur", "gbp", "jpy", "cny", "inr", "cad", "aud", "nzd", "chf", "sek", "nok", "dkk", "pln", "czk",
          "huf", "ron", "bgn", "try", "brl", "mxn", "zar", "krw", "sgd", "hkd", "thb", "idr", "myr", "php", "ils",
          "isk"}

_CONVERT = [
    # "convert 20 dollars to euros", "change 5 miles into km"
    re.compile(r"(?:convert|change|turn)\s+" + _AMOUNT + r"\s*" + _UNIT.format("src") + r"\s+(?:to|into|in)\s+"
               + _UNIT.format("dst"), re.I),
    # "how many km in 5 miles", "how many cups are in a gallon", "how many feet is 3 meters"
    re.compile(r"how\s+(?:many|much)\s+" + _UNIT.format("dst") + r"\s+(?:are\s+(?:there\s+)?in|is|are|in|make(?:s)?|"
               r"(?:are\s+)?there\s+in|to)\s+(?:a\s+|an\s+)?" + _AMOUNT.replace("|a|an|", "|") + r"?\s*"
               + _UNIT.format("src"), re.I),
    # "5 miles in km", "70 degrees fahrenheit in celsius", "20 dollars in euros"
    re.compile(_AMOUNT + r"\s*" + _UNIT.format("src") + r"\s+(?:in|to|into|as)\s+" + _UNIT.format("dst"), re.I),
]
_MONEY_FIRST = re.compile(r"(?P<sym>[$€£¥])\s*(?P<amount>" + _NUMBER + r")\s+(?:in|to|into|as)\s+"
                          + _UNIT.format("dst"), re.I)

_ROOT = re.compile(r"(?:the\s+)?(?P<kind>square|cube)\s+root\s+of\s+(?P<n>" + _NUMBER + r")", re.I)
_POWER = re.compile(r"(?P<n>" + _NUMBER + r")\s+(?P<kind>squared|cubed)", re.I)
_TIP = re.compile(r"(?:an?\s+|the\s+)?(?P<rate>" + _NUMBER + r")\s*(?:%|percent)\s+tip\s+(?:on|for)\s+(?:a\s+)?"
                  r"[$€£¥]?(?P<n>" + _NUMBER + r")(?:\s*(?:dollars?|euros?|pounds?|bucks))?(?:\s+(?:bill|meal|check|tab))?",
                  re.I)
_OFF = re.compile(r"[$€£¥]?(?P<n>" + _NUMBER + r")(?:\s*(?:dollars?|euros?|pounds?|bucks))?\s+(?:with\s+|at\s+)?"
                  r"(?P<rate>" + _NUMBER + r")\s*(?:%|percent)\s+off"
                  r"|(?P<rate2>" + _NUMBER + r")\s*(?:%|percent)\s+off\s+(?:of\s+)?[$€£¥]?(?P<n2>" + _NUMBER + r")"
                  r"(?:\s*(?:dollars?|euros?|pounds?|bucks))?", re.I)
_FRACTION = re.compile(r"(?P<part>half|a\s+half|a\s+third|a\s+quarter|two\s+thirds|three\s+quarters|double|twice|"
                       r"triple)\s+(?:of\s+)?(?P<n>" + _NUMBER + r")", re.I)
_PARTS = {"half": 0.5, "a half": 0.5, "a third": 1 / 3, "a quarter": 0.25, "two thirds": 2 / 3,
          "three quarters": 0.75, "double": 2.0, "twice": 2.0, "triple": 3.0}


def _clean(message: str) -> str:
    said = " ".join((message or "").replace("’", "'").replace("“", '"').replace("”", '"').split()).strip()
    said = said.rstrip("?!. ").strip()
    said = _LEAD.sub("", said, count=1)
    return _TAIL.sub("", said).strip(" ,")


def _number(text: str) -> float:
    text = (text or "").strip().lower()
    text = re.sub(r"\s+", " ", text)
    if text in _WORDS:
        return _WORDS[text]
    return float(text.replace(",", ""))


def _unit_kind(text: str) -> str:
    """"unit", "money" or "" for something said where a unit goes."""
    key = re.sub(r"\s+", " ", (text or "").strip().lower().rstrip("."))
    key = re.sub(r"^(?:degrees?\s+)(?=[cfk]$|celsius|fahrenheit|centigrade|kelvin)", "degrees ", key)
    if key in qf._TEMPERATURES or qf._unit_key(key) in qf._UNITS:
        return "unit"
    if key in qf._CURRENCY_NAMES or key in _CODES:
        return "money"
    return ""


def _unit_name(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().rstrip("."))


def conversion(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """("convert_units" | "convert_currency", arguments) for a conversion said out loud, else None."""
    said = _clean(message)
    if not said:
        return None
    money = _MONEY_FIRST.fullmatch(said)
    if money and _unit_kind(money.group("dst")) == "money":
        return "convert_currency", {"amount": _number(money.group("amount")), "from_currency": _SYMBOL[money.group("sym")],
                                    "to_currency": _unit_name(money.group("dst"))}
    for pattern in _CONVERT:
        found = pattern.fullmatch(said)
        if not found:
            continue
        src, dst = _unit_name(found.group("src")), _unit_name(found.group("dst"))
        kinds = (_unit_kind(src), _unit_kind(dst))
        if "" in kinds or kinds[0] != kinds[1]:
            continue
        amount = found.groupdict().get("amount")
        value = _number(amount) if amount else 1.0
        if kinds[0] == "money":
            return "convert_currency", {"amount": value, "from_currency": src, "to_currency": dst}
        return "convert_units", {"amount": value, "from_unit": src, "to_unit": dst}
    return None


def _pretty(value: float) -> str:
    if math.isfinite(value) and abs(value - round(value)) < 1e-9 and abs(value) < 1e15:
        return f"{int(round(value)):,}"
    return qf._pretty(value)


def _money(value: float) -> str:
    return f"{value:,.2f}"


def answer(message: str) -> Optional[Dict[str, Any]]:
    """{"question", "answer", "value"} for the quick math kinds above, else None. Never guesses."""
    said = _clean(message)
    if not said:
        return None
    found = _ROOT.fullmatch(said)
    if found:
        n = _number(found.group("n"))
        if found.group("kind").lower() == "square":
            if n < 0:
                return {"question": said, "value": None,
                        "answer": f"{_pretty(n)} has no real square root (it's negative)."}
            value = math.sqrt(n)
        else:
            value = math.copysign(abs(n) ** (1 / 3), n)
            if abs(round(value) ** 3 - n) < 1e-9:
                value = float(round(value))
        return {"question": said, "value": value,
                "answer": f"The {found.group('kind').lower()} root of {_pretty(n)} is {_pretty(value)}."}
    found = _POWER.fullmatch(said)
    if found:
        n = _number(found.group("n"))
        if abs(n) > 1e100:
            return None
        power = 2 if found.group("kind").lower() == "squared" else 3
        value = n ** power
        return {"question": said, "value": value, "answer": f"{_pretty(n)} {found.group('kind').lower()} is {_pretty(value)}."}
    found = _TIP.fullmatch(said)
    if found:
        rate, n = _number(found.group("rate")), _number(found.group("n"))
        tip = n * rate / 100
        return {"question": said, "value": tip,
                "answer": f"A {_pretty(rate)}% tip on {_money(n)} is {_money(tip)}, so {_money(n + tip)} in all."}
    found = _OFF.fullmatch(said)
    if found:
        rate = _number(found.group("rate") or found.group("rate2"))
        n = _number(found.group("n") or found.group("n2"))
        off = n * rate / 100
        return {"question": said, "value": n - off,
                "answer": f"{_pretty(rate)}% off {_money(n)} is {_money(n - off)} (you save {_money(off)})."}
    found = _FRACTION.fullmatch(said)
    if found:
        part = re.sub(r"\s+", " ", found.group("part").lower())
        n = _number(found.group("n"))
        value = n * _PARTS[part]
        return {"question": said, "value": value, "answer": f"{part.capitalize()} {'of ' if _PARTS[part] < 1 else ''}"
                f"{_pretty(n)} is {_pretty(value)}."}
    return None


__all__ = ["answer", "conversion"]
