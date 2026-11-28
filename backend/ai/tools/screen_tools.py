"""Watching the screen, and finding pictures by what they look like.

"Watch my screen" / "stop watching my screen", "what just happened on my
screen?", "what was that error?", "what was I reading ten minutes ago?";
"index my pictures", "find the screenshot with the blue error box",
"find the photo of my dog on the beach".
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_SAID: List[Tuple[str, "re.Pattern[str]"]] = [
    ("watch_on", re.compile(r"(?:start\s+)?(?:watch|keep\s+(?:an\s+)?eye\s+on|monitor)(?:ing)?\s+(?:my|the)\s+screen", re.I)),
    ("watch_off", re.compile(r"(?:stop|quit|don'?t\s+keep|turn\s+off)\s+(?:watching|monitoring)(?:\s+(?:my|the)\s+screen)?|"
                             r"turn\s+off\s+screen\s+watching|stop\s+looking\s+at\s+my\s+screen", re.I)),
    ("recap", re.compile(r"what\s+(?:just\s+)?(?:happened|changed|was\s+(?:on|that))\s+(?:on\s+)?(?:my\s+)?screen.*|"
                         r"what\s+was\s+that\s+(?:error|message|popup|pop-up|warning|dialog).*|"
                         r"what\s+was\s+i\s+(?:reading|looking\s+at|doing|working\s+on)(?P<when>.*)", re.I)),
    ("unindex", re.compile(r"stop\s+(?:indexing|describing|scanning|going\s+through)\s+(?:my\s+)?(?:pictures|photos|screenshots|images)", re.I)),
    ("index", re.compile(r"(?:index|scan|go\s+through|look\s+through|describe)\s+(?:all\s+)?(?:of\s+)?(?:my\s+)?"
                         r"(?:pictures|photos|screenshots|images)(?:\s+(?:in|from)\s+(?P<folder>.+))?", re.I)),
    ("find", re.compile(r"(?:find|show\s+me|where'?s|where\s+is|look\s+for|search\s+for)\s+(?:the\s+|a\s+|my\s+|that\s+)?"
                        r"(?P<what>(?:picture|photo|screenshot|image|pic|meme|scan)s?\s+(?:of|with|where|showing|that|from|about)\s+.+)", re.I)),
]


def screen_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    for action, pattern in _SAID:
        m = pattern.fullmatch(said)
        if m is None:
            continue
        g = {k: (v or "").strip() for k, v in m.groupdict().items()}
        if action == "watch_on":
            return "watch_screen", {"on": True}
        if action == "watch_off":
            return "watch_screen", {"on": False}
        if action == "recap":
            minutes = _minutes(g.get("when") or said) or 15
            return "screen_recap", {"question": said, "minutes": minutes}
        if action == "unindex":
            return "index_pictures", {"stop": True}
        if action == "index":
            return "index_pictures", {"folder": g.get("folder", "")}
        if action == "find":
            return "find_picture", {"description": g["what"]}
    return None


def _minutes(text: str) -> Optional[int]:
    m = re.search(r"(\d+|an?|half\s+an)\s*(minute|min|hour|hr)s?\s+ago", text or "", re.I)
    if not m:
        return None
    n = {"a": 1, "an": 1, "half an": 0.5}.get(m.group(1).lower(), None)
    n = float(m.group(1)) if n is None else n
    return int(n * (60 if m.group(2).lower().startswith("h") else 1)) + 5


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "watch_screen",
        "Switch screen watching on or off. While on, JARVIS notes what changes on screen (window "
        "text, and now and then a local picture description) so it can say what just happened. "
        "'watch my screen', 'stop watching my screen'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        permission="screen.watch",
        category="screen watch monitor live changes keep an eye",
    )
    async def watch_screen(ctx, on: bool):
        watcher = ctx.get("screen_watch")
        if watcher is None:
            return fail("Screen watching isn't available here.")
        if on and ctx.get("apps_ui") is None:
            return fail("Screen watching needs Windows UI Automation, which isn't available here.")
        await watcher.switch(bool(on))
        if on:
            return ok({"on": True}, "👁️ Watching your screen. I note what changes, so you can ask "
                      "“what just happened?” or “what was that error?”. Password managers, private "
                      "windows and games are skipped, it all stays on this PC for two hours, and "
                      "“stop watching my screen” turns it off.")
        return ok({"on": False}, "Stopped watching your screen, and deleted what I'd noted.")

    @registry.add(
        "screen_recap",
        "What happened on the owner's screen recently, from screen watching: 'what just happened "
        "on my screen?', 'what was that error?', 'what was I reading 10 minutes ago?'.",
        {"type": "object", "properties": {
            "question": {"type": "string"},
            "minutes": {"type": "integer", "description": "How far back to look (default 15)"},
        }},
        permission="screen.watch",
        category="screen what happened just now error popup recap reading earlier",
    )
    async def screen_recap(ctx, question: str = "", minutes: int = 15):
        from ...intelligence.screenwatch import describe_moments

        watcher = ctx.get("screen_watch")
        if watcher is None:
            return fail("Screen watching isn't available here.")
        if not await watcher.is_on():
            return fail("I'm not watching your screen, so I don't know. Say “watch my screen” and "
                        "I'll keep track from now on (or “what am I looking at?” for right now).")
        moments = await watcher.recent(max(1, min(int(minutes or 15), 120)))
        if re.search(r"error|warning|popup|pop-up|dialog|message", question or "", re.I):
            errors = [m for m in moments if m["kind"] == "error"]
            moments = errors[-6:] or moments
        if not moments:
            return ok({"moments": []}, f"Nothing changed on your screen in the last {minutes} minutes.")
        notes = describe_moments(moments[-40:])
        orchestrator = ctx.get("orchestrator")
        answer = ""
        if orchestrator is not None and question:
            try:
                answer = await orchestrator.ask(
                    "These are notes of what was on the owner's screen, oldest first (window text that "
                    "appeared, and short descriptions). Answer their question from the notes only, in "
                    "two or three sentences, naming the app and the time. If the notes don't say, "
                    f"say so.\n\nQuestion: {question}\n\nNotes:\n{notes}", purpose="fast")
            except Exception:
                answer = ""
        return ok({"moments": moments[-40:]}, answer.strip() or ("From your screen:\n" + notes[-2500:]))

    @registry.add(
        "index_pictures",
        "Start describing the owner's pictures with the local vision model, so they can be found by "
        "what they look like. 'index my pictures', 'index the pictures in D:\\Photos'. Runs in the "
        "background, a few seconds per picture.",
        {"type": "object", "properties": {
            "folder": {"type": "string", "description": "A folder to add (default: Pictures, Desktop, Downloads)"},
            "stop": {"type": "boolean"},
        }},
        permission="files.read",
        category="pictures photos screenshots index describe images visual search",
    )
    async def index_pictures(ctx, folder: str = "", stop: bool = False):
        index = ctx.get("pictures")
        if index is None:
            return fail("The picture index isn't available here.")
        if stop:
            await index.stop()
            return ok({"running": False}, "Stopped describing pictures. What's done stays searchable.")
        if folder:
            try:
                await index.add_folder(folder.strip().strip('"'))
            except ValueError as exc:
                return fail(str(exc))
        try:
            started = await index.start()
        except RuntimeError as exc:
            return fail(str(exc))
        status = await index.status()
        folders = ", ".join(Path(f).name for f in started["folders"])
        hours = started["todo"] * 5 / 3600
        how_long = (f"about {hours:.0f} hours" if hours >= 1.5 else
                    f"about {max(1, round(hours * 60))} minutes")
        return ok({**started, **status},
                  f"🖼️ Describing your pictures in the background with {started['model']} ({folders}): "
                  f"{started['todo']} to go, {status['described']} done already, {how_long} at a few "
                  "seconds each. It pauses while you play games. Ask “find the picture of …” any time; "
                  "it finds the ones described so far.")

    @registry.add(
        "find_picture",
        "Find pictures and screenshots by what they look like or what's in them: 'find the "
        "screenshot with the blue error box', 'the photo of my dog on the beach', 'the receipt "
        "from Walmart'. Searches pictures the local vision model has described.",
        {"type": "object", "properties": {"description": {"type": "string"}}, "required": ["description"]},
        permission="files.read",
        category="find picture photo screenshot image looks like visual search",
    )
    async def find_picture(ctx, description: str):
        index = ctx.get("pictures")
        if index is None:
            return fail("The picture index isn't available here.")
        status = await index.status()
        found = await index.search(description)
        if not found:
            if not status["described"]:
                return fail("I haven't looked at your pictures yet. Say “index my pictures” and I'll "
                            "describe them in the background (a few seconds each).")
            extra = (f" I'm still going through them ({status.get('todo', 0)} left)." if status["running"] else "")
            return ok({"pictures": []}, f"None of the {status['described']} pictures I've described match "
                                        f"“{description}”.{extra}")
        rows = [f"- `{r['path']}`: {r['caption'][:160]}" for r in found]
        note = f" (still describing: {status.get('todo', 0)} left)" if status["running"] else ""
        photos = []
        shelf = ctx.get("photos")
        if shelf is not None:
            for r in found[:4]:
                try:
                    photos.append(await shelf.add(Path(r["path"]), r["caption"][:120], "pictures",
                                                  ctx.get("conversation_id") or ""))
                except ValueError:
                    pass
        return ok({"pictures": found}, f"Pictures that look like “{description}”{note}:\n" + "\n".join(rows),
                  photos=photos)
