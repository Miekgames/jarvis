"""Does this web address look like phishing?

Checked on this PC, from the address alone (plus, from the extension, whether
the page asks for a password and whether the owner has been there before).
Nothing is looked up online: asking a registry how old a domain is would tell
it which sites the owner visits, so "brand-new" means "you've never been here
before" by the owner's own history.

What makes a warning:

  * a look-alike of a well-known site: paypa1.com, g00gle.com, rnicrosoft.com,
    a Cyrillic "а" in apple.com, amazom.com;
  * a well-known name used on someone else's site: paypal.com-verify.net,
    netflix-billing.com;
  * a password asked for over plain http, or on an unusual ending (.zip,
    .top...) or a bare IP number, especially on a first visit.

Levels: "danger" (stop and look), "caution" (worth a glance), "ok".
"""
from __future__ import annotations

import ipaddress
import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

# label -> (name, is an ordinary word). An ordinary word ("apple", "chase") in
# someone else's address is only suspicious when that page wants a password.
BRANDS: Dict[str, Tuple[str, bool]] = {
    "paypal": ("PayPal", False), "google": ("Google", False), "gmail": ("Gmail", False),
    "youtube": ("YouTube", False), "microsoft": ("Microsoft", False), "microsoftonline": ("Microsoft", False),
    "office": ("Microsoft Office", True), "outlook": ("Outlook", True), "live": ("Microsoft", True),
    "apple": ("Apple", True), "icloud": ("iCloud", False), "amazon": ("Amazon", False),
    "netflix": ("Netflix", False), "facebook": ("Facebook", False), "instagram": ("Instagram", False),
    "whatsapp": ("WhatsApp", False), "github": ("GitHub", False), "discord": ("Discord", False),
    "steamcommunity": ("Steam", False), "steampowered": ("Steam", False), "steam": ("Steam", True),
    "chase": ("Chase", True), "wellsfargo": ("Wells Fargo", False), "bankofamerica": ("Bank of America", False),
    "capitalone": ("Capital One", False), "americanexpress": ("American Express", False),
    "dropbox": ("Dropbox", False), "linkedin": ("LinkedIn", False), "twitter": ("Twitter", False),
    "ebay": ("eBay", False), "spotify": ("Spotify", False), "roblox": ("Roblox", False),
    "epicgames": ("Epic Games", False), "coinbase": ("Coinbase", False), "binance": ("Binance", False),
    "venmo": ("Venmo", False), "adobe": ("Adobe", False), "yahoo": ("Yahoo", False), "usps": ("USPS", False),
    "fedex": ("FedEx", False), "docusign": ("DocuSign", False), "openai": ("OpenAI", False),
    "playstation": ("PlayStation", False), "xbox": ("Xbox", False), "nintendo": ("Nintendo", False),
    "twitch": ("Twitch", False), "reddit": ("Reddit", False), "walmart": ("Walmart", False),
    "target": ("Target", True), "costco": ("Costco", False), "bestbuy": ("Best Buy", False),
}

# The brands' own other addresses, that use the name with something added.
ALSO_THEIRS = {
    "paypal-objects.com", "paypal-community.com", "google-analytics.com", "googleusercontent.com",
    "googleapis.com", "googlevideo.com", "googletagmanager.com", "youtube-nocookie.com",
    "microsoftonline.com", "microsoft365.com", "office365.com", "live.net", "amazon-adsystem.com",
    "amazonaws.com", "amazonpay.com", "facebook.net", "github.io", "githubusercontent.com",
    "discordapp.com", "discord.gg", "discordapp.net", "steamstatic.com", "steamcontent.com",
    "netflix.net", "nflxext.com", "spotifycdn.com", "appleid.apple.com", "icloud-content.com",
    "epicgames.dev", "playstation.net", "xboxlive.com", "twitchcdn.net", "redditmedia.com",
    "redditstatic.com", "dropboxusercontent.com", "linkedin-ei.com", "adobelogin.com", "ebaystatic.com",
}

# Endings that cost next to nothing or look like file names: used far more by
# throwaway phishing sites than by anyone the owner would sign in to.
ODD_ENDINGS = {
    "zip", "mov", "xyz", "top", "click", "icu", "buzz", "rest", "cam", "tk", "ml", "ga", "cf", "gq", "work",
    "support", "country", "kim", "loan", "men", "gdn", "cyou", "sbs", "cfd", "monster", "quest", "bond",
    "beauty", "hair", "skin", "makeup", "lol", "mom", "autos", "boats", "homes", "motorcycles", "yachts",
}

# Two-part endings, so "paypal.co.uk" is PayPal's and not a site called "co".
_TWO_PART = {
    "co.uk", "org.uk", "ac.uk", "gov.uk", "me.uk", "ltd.uk", "plc.uk", "net.uk", "com.au", "net.au", "org.au",
    "co.nz", "org.nz", "co.jp", "ne.jp", "or.jp", "com.br", "com.mx", "com.ar", "co.in", "net.in", "org.in",
    "co.za", "com.sg", "com.hk", "com.tw", "com.tr", "co.kr", "com.cn", "com.my", "co.id", "com.ph", "com.vn",
    "co.il", "com.sa", "com.eg", "com.ng", "co.ke", "com.pk", "com.ua", "com.pl", "com.co", "com.pe",
}

_CONFUSABLE = str.maketrans({
    # Cyrillic and Greek letters that look Latin
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i", "ј": "j", "ԁ": "d",
    "ӏ": "l", "ѕ": "s", "һ": "h", "ԛ": "q", "ԝ": "w", "ɡ": "g", "ο": "o", "α": "a", "ν": "v", "ρ": "p",
    "τ": "t", "ι": "i", "κ": "k", "υ": "u", "ε": "e", "ɩ": "l", "ı": "i",
    # digits and signs standing in for letters
    "0": "o", "1": "l", "3": "e", "4": "a", "5": "s", "7": "t", "9": "g", "$": "s", "@": "a",
    "|": "l",
})

# Real words one letter away from a brand: not look-alikes.
NOT_LOOKALIKES = {"finance", "discard", "goggle", "goggles", "googly", "openal", "twitcher"}


def _skeleton(label: str) -> str:
    """What a label looks like at a glance: 'paypa1' and 'paypal' look the same."""
    text = unicodedata.normalize("NFKD", label.lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.translate(_CONFUSABLE).replace("-", "")
    for pair, single in (("rn", "m"), ("vv", "w"), ("cl", "d")):
        text = text.replace(pair, single)
    return text


def _one_slip(a: str, b: str) -> bool:
    """One letter off: changed, dropped, doubled or two swapped -- 'amazom', 'gogle', 'paypall'."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    for i in range(len(long_)):
        if long_[:i] + long_[i + 1:] == short:
            return True
    return False


def _decoded(host: str) -> str:
    parts = []
    for part in host.split("."):
        if part.startswith("xn--"):
            try:
                part = part.encode("ascii").decode("idna")
            except (UnicodeError, ValueError):
                pass
        parts.append(part)
    return ".".join(parts)


def split_host(host: str) -> Tuple[str, str, str]:
    """'login.paypal.co.uk' -> ('login', 'paypal', 'co.uk')."""
    labels = [l for l in host.lower().strip(".").split(".") if l]
    if len(labels) < 2:
        return "", (labels[0] if labels else ""), ""
    ending = ".".join(labels[-2:]) if ".".join(labels[-2:]) in _TWO_PART and len(labels) >= 3 else labels[-1]
    rest = labels[: len(labels) - len(ending.split("."))]
    return ".".join(rest[:-1]), rest[-1], ending


def _local(host: str) -> bool:
    if host in ("localhost",) or host.endswith((".localhost", ".local", ".lan", ".home.arpa", ".test")):
        return True
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return address.is_private or address.is_loopback or address.is_link_local


def check(url: str, password: bool = False, first_visit: bool = False) -> Dict[str, Any]:
    """{'level', 'reasons', 'host', 'like'} for one address."""
    parts = urlsplit(url if "://" in (url or "") else "https://" + (url or ""))
    host = (parts.hostname or "").lower()
    verdict: Dict[str, Any] = {"level": "ok", "reasons": [], "host": host, "like": ""}
    if not host or parts.scheme not in ("http", "https") or _local(host):
        return verdict
    danger: List[str] = []
    caution: List[str] = []

    if parts.username:
        danger.append(f"the address hides where it really goes: everything before “@” is ignored, so it's {host}")

    try:
        ipaddress.ip_address(host.strip("[]"))
        bare_ip = True
    except ValueError:
        bare_ip = False

    shown = _decoded(host)
    sub, label, ending = ("", host, "") if bare_ip else split_host(shown)
    registrable = f"{label}.{ending}" if ending else label
    foreign = shown != host and any(ord(c) > 127 for c in shown)

    if not bare_ip and registrable not in ALSO_THEIRS:
        for brand, (name, word) in BRANDS.items():
            if label == brand:
                if ending.split(".")[-1] in ODD_ENDINGS:
                    danger.append(f"it uses {name}'s name on an unusual ending (.{ending}); {name} doesn't use that")
                    verdict["like"] = f"{brand}.com"
                break
            if _skeleton(label) == _skeleton(brand):
                why = "with letters from another alphabet" if foreign else "but isn't"
                danger.append(f"“{shown}” looks like {name}'s address {why}")
                verdict["like"] = f"{brand}.com"
                break
            if (len(brand) >= 6 and _one_slip(label, brand) and label not in NOT_LOOKALIKES
                    and label not in (brand + "s", brand + "es")):
                (danger if password else caution).append(f"“{shown}” is one letter off {name}'s address")
                verdict["like"] = f"{brand}.com"
                break
        else:
            # The name somewhere else in the address: paypal.com-verify.net, netflix-billing.com.
            pieces = [p for p in re.split(r"[.\-]", f"{sub}.{label}") if p]
            for brand, (name, word) in BRANDS.items():
                disguised = any(p != brand and len(p) >= 4 and _skeleton(p) == _skeleton(brand) for p in pieces)
                if not disguised and brand not in pieces:
                    continue
                if word and not password:
                    continue
                said = (f"it has {name}'s name in it, but the site is really {registrable}"
                        + (" and it wants a password" if password else ""))
                strong = password or disguised or re.search(rf"(?:^|\.){brand}\.(?:com|net|org)[.\-]", shown)
                (danger if strong else caution).append(said)
                verdict["like"] = f"{brand}.com"
                break

    if foreign and not danger:
        if password:
            caution.append("the address uses letters from another alphabet, which can imitate a familiar site")

    if password:
        if parts.scheme == "http":
            danger.append("it asks for a password over an unencrypted connection (http, not https)")
        odd = bare_ip or ending.split(".")[-1] in ODD_ENDINGS
        if odd:
            where = "a bare IP number instead of a name" if bare_ip else f"an unusual ending (.{ending})"
            (danger if first_visit else caution).append(
                f"it asks for a password on {where}" + (" and you've never been here before" if first_visit else ""))
        elif first_visit and (sub.count(".") >= 2 or label.count("-") >= 2 or re.search(r"\d{3,}", label)):
            caution.append(f"it asks for a password, you've never been here before, and {registrable} is an odd address")

    if danger:
        verdict.update(level="danger", reasons=danger + caution)
    elif caution:
        verdict.update(level="caution", reasons=caution)
    return verdict


def said(verdict: Dict[str, Any]) -> str:
    """One sentence for the owner, or ''."""
    if verdict.get("level") not in ("danger", "caution"):
        return ""
    head = "⚠️ This might be a fake site" if verdict["level"] == "danger" else "⚠️ Worth a second look"
    return f"{head}: " + "; ".join(verdict.get("reasons") or []) + "."
