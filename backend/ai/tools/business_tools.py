"""The image maker, and getting files onto your own devices.

2.2: the wallpaper-pack maker was removed (packs, sizes in bulk, a price, a
licence). Its image maker stays: "make me an image", "make me 3 blue aurora
pictures for my phone", "show my images", "send those images to my phone".
Plus sending files to the owner's own machines over Tailscale. Nothing here
publishes, uploads to a storefront or posts anywhere.

Making images is a second or two of CPU and a few MB in JARVIS's own folder,
so it doesn't ask first. Sending to a device does.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.permissions import Risk
from .registry import ToolRegistry, fail, ok

_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "a couple of": 2, "three": 3, "a few": 3, "four": 4,
            "five": 5, "six": 6, "some": 3}
_THING = r"(?:abstract\s+|new\s+|original\s+|cool\s+|nice\s+)*(?:images?|pictures?|wallpapers?|backgrounds?|art(?:works?)?)"
_COUNT = r"(?P<count>an?|one|two|three|four|five|six|some|a\s+couple\s+of|a\s+few|\d{1,2})"
_MAKE = re.compile(rf"(?:make|create|generate|design|render|paint)\s+(?:me\s+)?{_COUNT}?\s*(?:[\w'-]+\s+){{0,4}}?{_THING}(?P<rest>(?:\s+.*)?)", re.I)
_MINE = re.compile(rf"(?:show|list)\s+(?:me\s+)?(?:my|the|your)\s+{_THING}(?:\s+you(?:'ve|\s+have)?\s+made)?"
                   rf"|what\s+{_THING}\s+have\s+you\s+made|open\s+(?:the\s+)?image\s+maker", re.I)
_SEND = re.compile(rf"send\s+(?:me\s+)?(?:the|those|these|my|that|this|an?|one|two|three|\d)?\s*(?:of\s+)?(?:the\s+|those\s+|my\s+)?"
                   rf"{_THING}(?:\s+you\s+made)?\s+to\s+my\s+(?P<device>phone|iphone|ipad|tablet|laptop)", re.I)


def image_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"make me an image of the ocean", "make 3 wallpapers for my phone", "show my images",
    "send those images to my phone". Not 3D, not a photo of something real, not a screenshot."""
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|would\s+you\s+)", "", said, flags=re.I)
    if re.search(r"\b3\s*d\b|\bmodel\b|\bprint\b|\bscreen\s*shot|\bmy\s+screen\b", said, re.I):
        return None
    # Something else that mentions pictures: "a checklist of art supplies", "a page with pictures".
    if re.search(r"\b(?:check)?lists?\b|\bnotes?\b|\breminders?\b|\bdoc(?:ument)?s?\b|\bpages?\b|\bslides?\b"
                 r"|\bpresentations?\b|\bapps?\b|\bgames?\b|\b(?:web)?sites?\b|\bposters?\b|\bcards?\b"
                 r"|\bessays?\b|\breports?\b|\bplaylists?\b|\bcollage\b|\bslideshow\b|\bgallery\b", said, re.I):
        return None
    if _MINE.fullmatch(said):
        return "my_images", {}
    send = _SEND.fullmatch(said)
    if send:
        return "send_images_to_phone", {"device": send.group("device").lower()}
    make = _MAKE.fullmatch(said)
    if make:
        from ...business.service import guess

        said_count = (make.group("count") or "a").lower()
        count = int(said_count) if said_count.isdigit() else _NUMBERS.get(" ".join(said_count.split()), 1)
        arguments: Dict[str, Any] = {"count": max(1, min(count, 6))}
        found = guess(said)
        for key in ("palette", "style", "size"):
            if found.get(key):
                arguments[key] = found[key]
        return "make_images", arguments
    return None


def register(registry: ToolRegistry) -> None:
    register_taildrop(registry)

    @registry.add(
        "image_options",
        "List the image maker's styles, colour palettes and sizes. Use when asked 'what palettes do you have', "
        "'what kinds of images can you make'.",
        {"type": "object", "properties": {}},
        permission="files.read",
        category="images",
    )
    async def image_options(ctx):
        service = ctx.get("business")
        if service is None:
            return fail("The image maker isn't available.")
        data = service.catalogue()
        styles = ", ".join(data["styles"])
        names = ", ".join(p["name"] for p in data["palettes"])
        return ok(data, f"Styles: {styles}. Palettes: {names}. Sizes: desktop, 4K, ultrawide, phone, tablet.")

    @registry.add(
        "my_images",
        "List the images JARVIS has made, newest first, and open the image maker. Use for 'show my images', "
        "'what images have you made'.",
        {"type": "object", "properties": {}},
        permission="files.read",
        category="images",
    )
    async def my_images(ctx):
        service = ctx.get("business")
        if service is None:
            return fail("The image maker isn't available.")
        from ...core.events import bus

        bus.publish("ui.open_panel", {"panel": "images"}, source="ui")
        made = service.images()
        if not made:
            return ok({"images": []}, "No images yet. Say “make me an image of the ocean” to make one.")
        newest = made[0]
        return ok({"images": made},
                  f"{len(made)} image{'s' if len(made) != 1 else ''} so far; the newest is {newest['title']}. "
                  "They're on screen in the image maker.")

    @registry.add(
        "make_images",
        "Make original abstract images (1-6) from a colour palette and a style, saved on this PC. Use for "
        "'make me an image', 'make me a wallpaper of the ocean', 'make 3 purple pictures for my phone'. "
        "Leave out anything not said: it picks and says what it picked.",
        {"type": "object", "properties": {
            "palette": {"type": "string", "description": "Palette, e.g. 'nebula', 'ember', 'midnight-harbour'"},
            "style": {"type": "string", "description": "mesh, aurora, flow, topographic or dunes; leave out for a mix"},
            "count": {"type": "integer", "description": "How many (1-6, default 1)"},
            "size": {"type": "string", "description": "desktop (default), 4K, ultrawide, phone or tablet"},
        }},
        permission="files.write",
        category="images",
    )
    async def make_images(ctx, palette: str = "", style: str = "", count: int = 1, size: str = ""):
        service = ctx.get("business")
        if service is None:
            return fail("The image maker isn't available.")
        try:
            made = await service.make(palette or None, style or None, count, size or None)
        except (KeyError, ValueError) as exc:
            return fail(str(exc).strip("'\""))
        except OSError as exc:
            return fail(f"Couldn't save the images: {exc}")
        from ...core.events import bus

        bus.publish("ui.open_panel", {"panel": "images"}, source="ui")
        bus.publish("images.made", {"images": made["images"]}, source="images")
        number = len(made["images"])
        what = f"{number} {made['palette']} image{'s' if number != 1 else ''}"
        size_words = {"desktop-1080p": "desktop size", "phone": "phone size", "phone-android": "phone size",
                      "tablet": "tablet size", "ultrawide": "ultrawide", "desktop-4k": "4K",
                      "desktop-1440p": "1440p"}.get(made["size"], made["size"])
        line = f"🎨 Made {what} ({', '.join(made['styles'])}, {size_words}). They're on screen."
        if made["picked"]:
            choices = " and ".join(
                {"palette": f"the {made['palette']} colours", "size": "desktop size"}[k] for k in made["picked"])
            line += f" I picked {choices}; say a colour or “for my phone” to change it."
        return ok(made, line)


def register_taildrop(registry: ToolRegistry) -> None:
    """Sending files to the owner's own devices over Tailscale."""

    @registry.add(
        "list_my_devices",
        "List the devices on the user's Tailscale network that files can be "
        "sent to. Use for 'what devices can you send to', or before sending.",
        {"type": "object", "properties": {}},
        permission="files.read",
        category="images",
    )
    async def list_my_devices(ctx):
        service = ctx.get("taildrop")
        if service is None:
            return fail("Tailscale sending isn't available.")
        ready = service.availability()
        if not ready.get("available"):
            return fail(ready.get("detail", "Tailscale is not installed."))
        devices = [d.as_dict() for d in await service.devices()]
        others = [d for d in devices if not d["is_self"]]
        return ok({"devices": devices},
                  f"{len(others)} other device(s) online: "
                  + (", ".join(f"{d['name']} ({d['os']})" for d in others)
                     or "none"))

    @registry.add(
        "send_images_to_phone",
        "Send the newest images JARVIS made to the user's phone over Tailscale. Use for 'send those images to "
        "my phone', 'put that picture on my phone'.",
        {"type": "object", "properties": {
            "count": {"type": "integer", "description": "How many of the newest to send (default: the last batch, max 6)"},
            "device": {"type": "string", "description": "Which device; defaults to the phone"},
            "name": {"type": "string", "description": "One image's file name, to send just that one"},
        }},
        permission="files.read",
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: (
            f"Send {a.get('name') or 'the newest images'} to {a.get('device') or 'your phone'}?"),
        category="images",
    )
    async def send_images_to_phone(ctx, count: int = 0, device: str = "phone", name: str = ""):
        business = ctx.get("business")
        taildrop = ctx.get("taildrop")
        if business is None or taildrop is None:
            return fail("Sending images isn't available.")
        from pathlib import Path

        if name:
            path = business.path_of(name)
            if path is None:
                return fail(f"There's no image called {name!r}.")
            chosen = [path]
        else:
            made = business.images()
            if not made:
                return fail("No images yet. Say “make me an image” first.")
            if count:
                wanted = max(1, min(int(count), 6))
            else:
                # "Those images": the last batch -- everything made within a minute of the newest.
                from ...core.util import parse_iso

                newest = parse_iso(made[0]["made_at"])
                wanted = sum(1 for m in made[:6]
                             if newest is None or abs((newest - parse_iso(m["made_at"])).total_seconds()) < 60)
            chosen = [Path(m["path"]) for m in made[:max(1, wanted)]]

        result = await taildrop.send_many(chosen, device or "phone")
        if not result.get("sent"):
            first = (result.get("results") or [{}])[0]
            return fail(first.get("detail", "Nothing could be sent."))
        from ...business.service import describe_name

        where = (result["results"][0].get("device") or {}).get("name", device)
        return ok(result,
                  f"Sent {result['sent']} of {result['total']} image(s) to {where}: "
                  f"{', '.join(describe_name(c.name) for c in chosen)}. Open Tailscale on the phone to save them.")

    @registry.add(
        "send_file_to_device",
        "Send a file from this computer to one of the user's own devices over "
        "Tailscale. Use for 'send that to my phone'.",
        {"type": "object", "properties": {
            "path": {"type": "string", "description": "The file to send"},
            "device": {"type": "string", "description": "Device name or 'phone'"},
        }, "required": ["path"]},
        permission="files.read",
        risk=Risk.MEDIUM,
        confirm_summary=lambda a: (
            f"Send {a.get('path')} to {a.get('device') or 'your phone'}?"),
        category="images",
    )
    async def send_file_to_device(ctx, path: str, device: str = "phone"):
        service = ctx.get("taildrop")
        files = ctx.get("files")
        if service is None:
            return fail("Tailscale sending isn't available.")

        from pathlib import Path

        target = Path(path)
        # Confine it to the folders JARVIS is allowed to read, so "send a
        # file to my phone" cannot be turned into exfiltrating anything on
        # the machine.
        if files is not None:
            try:
                target = files.resolve(str(target))
            except Exception as exc:
                return fail(str(exc))

        result = await service.send(target, device)
        if not result.get("ok"):
            return fail(result.get("detail", "The send failed."))
        return ok(result, result["detail"])
