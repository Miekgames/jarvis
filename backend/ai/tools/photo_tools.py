"""Photos both ways.

From the owner: a photo sent in the app or on Discord, with a question --
"what plant is this?", "read me this receipt" -- looked at by the local
vision model ("look at the photo again: what colour is the car?").

To the owner: "send me a screenshot", "show me my screen", "show me your
browser" (what JARVIS's own browser has open), "send me the photo of my dog
on the beach" (from the pictures it has described). In the app the picture
appears under the reply; on Discord it arrives as an attachment, and "...on
Discord" sends it there from the app.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_DISCORD = r"(?:\s+(?:on|to|through|in|over)\s+(?:my\s+)?discord(?:\s+dms?)?)?"
_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    ("screenshot", re.compile(rf"(?:send|show|give)\s+me\s+(?:a\s+)?(?:screenshot|screen\s*shot|picture\s+of\s+my\s+screen|my\s+screen)(?P<discord>{_DISCORD})", re.I)),
    ("browser", re.compile(rf"(?:show|send)\s+me\s+(?:a\s+screenshot\s+of\s+)?(?:your|jarvis'?s?)\s+(?:own\s+)?browser|"
                           rf"(?:show|send)\s+me\s+(?:the|that)\s+page(?:\s+(?:in|from)\s+your\s+browser)?(?P<discord>{_DISCORD})", re.I)),
    ("photo", re.compile(rf"(?:send|show)\s+me\s+(?:the|that|a|my)\s+(?:photo|picture|pic|image|screenshot)\s+(?:of|with|from|where|showing)\s+"
                         rf"(?P<what>.+?)(?P<discord>{_DISCORD})", re.I)),
    ("again", re.compile(r"(?:look\s+at|check)\s+(?:the|that|my)\s+(?:photo|picture|pic|image)\s+again[,:]?\s*(?P<question>.*)", re.I)),
]


def photo_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = {k: (v or "").strip() for k, v in m.groupdict().items()}
        to_discord = bool(g.get("discord"))
        if action == "screenshot":
            return "send_screenshot", {"to_discord": to_discord}
        if action == "browser":
            return "show_browser_page", {"to_discord": to_discord}
        if action == "photo":
            return "send_photo", {"description": g["what"], "to_discord": to_discord}
        if action == "again":
            return "look_at_photo", {"question": g.get("question") or "Describe it in more detail."}
    return None


async def _deliver(ctx, photos: List[Dict[str, Any]], said: str, to_discord: bool):
    """Shown under the reply; or, when asked for on Discord from the app, sent there."""
    if to_discord:
        bridge = ctx.get("discord")
        shelf = ctx.get("photos")
        if bridge is None or shelf is None:
            return fail("Discord isn't set up, so I can't send it there.")
        try:
            sent = await bridge.send_files(await shelf.paths(photos), said)
        except RuntimeError as exc:
            return fail(str(exc))
        return ok({"photos": photos}, sent)
    return ok({"photos": photos}, said, photos=photos)


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "look_at_photo",
        "Look at a photo the owner sent (the latest one if no id is given) and answer a question about "
        "it with the local vision model: 'what plant is this?', 'read the receipt', 'what colour is the car?'.",
        {"type": "object", "properties": {
            "question": {"type": "string"},
            "photo_id": {"type": "string"},
        }},
        category="photo picture image look see what is this identify read receipt describe sent",
        timeout=240.0,
    )
    async def look_at_photo(ctx, question: str = "", photo_id: str = ""):
        shelf, vision = ctx.get("photos"), ctx.get("vision")
        if shelf is None or vision is None:
            return fail("Looking at photos isn't available here.")
        photo = await shelf.get(photo_id) if photo_id else await shelf.latest_from_owner(ctx.get("conversation_id") or "")
        if not photo:
            return fail("Which photo? Send me one first (the camera button, or a picture in a Discord DM).")
        path = await shelf.path_of(photo["id"])
        if path is None:
            return fail("That photo isn't on this PC any more.")
        ask = (question or "").strip() or "What's in this picture? Describe it, and read any text in it."
        prompt = f"The owner sent this photo and asks: {ask}\nAnswer from what you can see. If you can't tell, say so."
        try:
            answer = await vision.describe_locally(prompt, path=path, max_edge=1280, max_tokens=700)
        except RuntimeError as local_problem:
            # No local vision model: a photo the owner sent on purpose may go to the
            # AI they chose (privacy mode still keeps it on this PC, and says so).
            try:
                answer = await vision._ask_image([path], prompt, "vision")
            except Exception:
                return fail(str(local_problem))
        return ok({"photo": photo, "answer": answer}, answer or "I couldn't make anything out in that photo.")

    @registry.add(
        "send_screenshot",
        "Take a screenshot of the owner's screen and show it to them (or send it to their Discord): "
        "'send me a screenshot', 'show me my screen', 'send me a screenshot on Discord'.",
        {"type": "object", "properties": {"to_discord": {"type": "boolean"}}},
        permission="system.screenshot",
        category="screenshot screen picture send show photo capture",
        timeout=60.0,
    )
    async def send_screenshot(ctx, to_discord: bool = False):
        import asyncio

        from ...systemmon import control

        shelf = ctx.get("photos")
        settings = ctx.get("settings")
        if shelf is None:
            return fail("Photos aren't available here.")
        folder = Path(getattr(settings, "DATA_DIR", ".")) / "photos"
        shot = await asyncio.get_event_loop().run_in_executor(None, control.screenshot, folder)
        if not shot.get("ok"):
            return fail(shot.get("message") or "The screenshot failed.")
        photo = await shelf.add(Path(shot["path"]), "Your screen", "screenshot", ctx.get("conversation_id") or "")
        return await _deliver(ctx, [photo], "📸 Your screen, just now.", to_discord)

    @registry.add(
        "show_browser_page",
        "Show the owner what JARVIS's own browser has open, as a picture: 'show me your browser', "
        "'show me the page'.",
        {"type": "object", "properties": {"to_discord": {"type": "boolean"}}},
        permission="browser.own",
        category="browser page show screenshot picture own",
        timeout=60.0,
    )
    async def show_browser_page(ctx, to_discord: bool = False):
        from ...core.util import new_id

        browser, shelf, settings = ctx.get("own_browser"), ctx.get("photos"), ctx.get("settings")
        if browser is None or shelf is None or not browser.is_open:
            return fail("My browser isn't open. Say “open <a website> in your browser”.")
        folder = Path(getattr(settings, "DATA_DIR", ".")) / "photos"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{new_id('page')}.png"
        await browser.screenshot(path)
        view = await browser.read()
        photo = await shelf.add(path, view.get("title") or "My browser", "browser", ctx.get("conversation_id") or "")
        return await _deliver(ctx, [photo], f"🌐 {view.get('title') or 'The page'} ({view.get('url')})", to_discord)

    @registry.add(
        "send_photo",
        "Find one of the owner's own pictures by what's in it and show it to them (or send it to their "
        "Discord): 'send me the photo of my dog on the beach', 'show me the screenshot with the error'.",
        {"type": "object", "properties": {
            "description": {"type": "string"}, "to_discord": {"type": "boolean"},
        }, "required": ["description"]},
        permission="files.read",
        category="photo picture send show find my pictures image",
    )
    async def send_photo(ctx, description: str, to_discord: bool = False):
        index, shelf = ctx.get("pictures"), ctx.get("photos")
        if index is None or shelf is None:
            return fail("Pictures aren't available here.")
        found = await index.search(description, limit=3)
        if not found:
            status = await index.status()
            if not status["described"]:
                return fail("I haven't looked through your pictures yet. Say “index my pictures” first.")
            return fail(f"None of the pictures I've described look like “{description}”.")
        photos = [await shelf.add(Path(r["path"]), r["caption"][:120], "pictures", ctx.get("conversation_id") or "")
                  for r in found[:1 if to_discord else 3]]
        lines = "\n".join(f"- `{Path(r['path']).name}`: {r['caption'][:140]}" for r in found[:len(photos)])
        return await _deliver(ctx, photos, f"🖼️ “{description}”:\n{lines}", to_discord)
