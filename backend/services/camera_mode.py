"""Camera mode (2.2): JARVIS looks through the camera with you, and asks about what it sees.

From the owner: a new mode, like sleep mode -- "activate camera mode" and the live
camera feed takes over the screen (the particles move to a corner), JARVIS sees it
too, and when it's curious about something it asks ("what's that rectangle in the
middle?" for a keyboard). It can pull live info and videos about a thing to tell
you more.

How it works:

* **On and off.** "Activate camera mode" / "stop camera mode", or the close button.
  The `camera.view` permission gates it (off in the public edition until chosen).
  The browser holds the camera; turning the mode off releases it.
* **Seeing.** The screen sends one small still (640 px JPEG) every few seconds while
  the mode is on -- never video. Each is looked at by the vision model in memory and
  dropped: nothing is written to disk. The local model is used unless the owner lets
  a cloud model see the camera (Settings, off by default; never in privacy mode).
* **Curious, not chatty.** Something new in view earns one question, said out loud
  and put in the conversation; never twice about the same thing, and at least
  ASK_GAP_S apart. Everyday things (people, walls, the ceiling) aren't asked about.
  Something it recognises by name ("a Logitech MX Master 3") gets "is that a ...?
  I can look it up" instead.
* **Learning more.** When the owner says what something is ("it's my Keychron K2")
  or asks to look it up, a web search finds what it is and videos about it
  (YouTube links from the search results), shown beside the feed.
* **Highlighting.** What it asks about gets an outline on the feed, and "highlight it" /
  "highlight the keyboard" (or a tap on the feed) points something out. The box comes
  from the vision model when it gives one, else a rough region from where it said the
  thing is (`rough`), and follows the thing as new stills come in.
* **Never left on by accident.** No still for STALE_S while on: the mode ends.
"""
from __future__ import annotations

import base64
import logging
import re
import time
from contextvars import ContextVar
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

from ..core.events import bus
from ..core.util import truncate

logger = logging.getLogger("jarvis.camera")
# Set while JARVIS checks its own phrases (ai/phrasebook.py): what they mean with the camera off, on or not.
ASIDE: ContextVar[bool] = ContextVar("camera_aside", default=False)

SETTING = "camera"                  # {"cloud": False}
LOOK_EVERY_S = 5                    # how often the screen sends a still
MIN_LOOK_GAP_S = 2.5                # a still sooner than this is skipped (the model is still looking)
ASK_GAP_S = 40                      # at least this long between questions
STALE_S = 120                       # no still for this long: the mode ends
MAX_FRAME_BYTES = 1_500_000
MAX_SEEN = 60
HIGHLIGHT_S = 8                     # an outline on the feed fades after this long (it follows the thing meanwhile)

BORING = {"person", "people", "man", "woman", "boy", "girl", "child", "face", "hand", "hands", "arm", "head",
          "hair", "wall", "walls", "ceiling", "floor", "room", "background", "shadow", "light", "lights",
          "window", "door", "curtain", "curtains", "carpet", "rug", "nothing", "darkness", "blur", "image",
          "picture", "camera", "photo", "scene", "corner", "surface"}

PROMPT = (
    "List the main things you can see in this camera picture, up to five, most noticeable first. "
    "One per line, exactly like this:\n"
    "name | where in the picture | colour and shape in two or three plain words | box\n"
    "The box is where the thing is, as four whole-number percentages of the picture: left,top,right,bottom "
    "(0,0 is the top left corner and 100,100 the bottom right).\n"
    "Example:\nkeyboard | middle | flat black rectangle | 25,45,75,70\nmug | bottom left | white round cup | 5,70,22,95\n"
    "If you can read a brand and model, put it in the name (\"Logitech MX Master 3 mouse\"). "
    "Nothing else -- no sentences, no numbering."
)
POINT_PROMPT = ("What is the main thing in the middle of this picture? Answer with just its name in two or three "
                "words, like \"coffee mug\" or \"Logitech mouse\". Nothing else.")
_THIS = {"", "it", "that", "this", "them", "those", "these", "the thing", "that thing", "this thing", "one",
         "that one", "this one"}

_LINE = re.compile(r"^\s*(?:[-*•]\s*|\d+[.)]\s*)?(?P<name>[^|]{2,60}?)\s*\|\s*(?P<where>[^|]{0,40}?)\s*"
                   r"(?:\|\s*(?P<looks>[^|]{0,60}?))?\s*(?:\|\s*(?P<box>[^|]{0,60}?))?\s*$")
_YOUTUBE = re.compile(r"^(?:www\.|m\.)?(?:youtube\.com|youtu\.be)$", re.I)

CURRENT: Optional["CameraMode"] = None       # the running service, for the prompt's live context


def parse_things(text: str) -> List[Dict[str, Any]]:
    """The vision model's lines -> [{"name", "key", "where", "looks", "box", "rough"}], tidied; else ignored.

    `box` is [left, top, right, bottom] in percent of the picture: the model's own when it gave a sensible
    one, else a rough region from where it said the thing is (`rough` True)."""
    things: List[Dict[str, Any]] = []
    for line in (text or "").splitlines():
        found = _LINE.match(line.replace("**", ""))
        if not found:
            continue
        name = " ".join(found.group("name").strip(" .:\"'").split())
        if not name or name.lower() in ("name", "thing", "object"):
            continue
        where = " ".join((found.group("where") or "").strip(" .").lower().split())
        box = box_from_text(found.group("box") or "")
        things.append({"name": name, "key": key_of(name), "where": where,
                       "looks": " ".join((found.group("looks") or "").strip(" .").lower().split()),
                       "box": box or box_from_where(where), "rough": box is None})
    return things[:5]


def box_from_text(text: str) -> Optional[List[float]]:
    """"25,45,75,70" -> [25, 45, 75, 70]. Fractions (0-1) and the 0-1000 scale some models use are
    accepted; anything that isn't a sensible box is None."""
    numbers = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", text or "")]
    if len(numbers) != 4:
        return None
    if all(n <= 1.0 for n in numbers) and any(n != int(n) for n in numbers):
        numbers = [n * 100 for n in numbers]
    elif max(numbers) > 100 and max(numbers) <= 1000:
        numbers = [n / 10 for n in numbers]
    left, top, right, bottom = (max(0.0, min(100.0, n)) for n in numbers)
    if right - left < 2 or bottom - top < 2:
        return None
    return [round(left, 1), round(top, 1), round(right, 1), round(bottom, 1)]


def box_from_where(where: str) -> List[float]:
    """A rough region from "bottom left", "middle", "top right" ...: a box over that part of the picture."""
    words = set(re.findall(r"[a-z]+", (where or "").lower()))
    left, right = (0, 42) if "left" in words else (58, 100) if "right" in words else (28, 72)
    top, bottom = (0, 42) if words & {"top", "upper", "above"} else \
        (58, 100) if words & {"bottom", "lower", "below", "front"} else (28, 72)
    return [float(left), float(top), float(right), float(bottom)]


def key_of(name: str) -> str:
    """One key per kind of thing: "Keyboards", "a black keyboard" -> "keyboard"."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    words = [w for w in words if w not in ("a", "an", "the", "some", "my", "black", "white", "grey", "gray",
                                            "red", "blue", "green", "small", "large", "big", "little")]
    if not words:
        return ""
    last = words[-1]
    if len(last) > 3 and last.endswith("s") and not last.endswith("ss"):
        last = last[:-1]
    return " ".join(words[:-1] + [last])


def is_product(name: str) -> bool:
    """A thing it recognises by name: a model number, or a brand-like capitalised word."""
    if re.search(r"\d", name) and len(name.split()) >= 2:
        return True
    capitalised = [w for w in name.split()[:-1] if w[:1].isupper() and w.lower() not in ("a", "an", "the")]
    return bool(capitalised)


def _where_words(where: str) -> str:
    where = (where or "").lower().strip()
    if not where:
        return ""
    if where in ("middle", "center", "centre", "the middle", "the center", "the centre"):
        return "in the middle"
    if where.startswith(("in ", "on ", "at ", "near ", "by ", "behind ", "under ", "above ")):
        return where
    if where in ("left", "right", "the left", "the right"):
        return "on the " + where.replace("the ", "")
    return "at the " + where.replace("the ", "", 1) if " " in where or where in ("top", "bottom", "back", "front") \
        else "on the " + where


def question_for(thing: Dict[str, str]) -> str:
    """What JARVIS asks: about how it looks, like you would ("what's that black rectangle in the middle?")."""
    where = _where_words(thing.get("where", ""))
    if is_product(thing["name"]):
        return f"Is that a {thing['name']}{' ' + where if where else ''}? I can look it up if you like."
    looks = thing.get("looks") or ""
    looks = " ".join(looks.split()[:4]) or "thing"
    return f"What's that {looks}{' ' + where if where else ''}?"


def youtube_id(url: str) -> str:
    """The video id of a YouTube watch / youtu.be / shorts link, else ""."""
    try:
        parts = urlparse(url)
    except ValueError:
        return ""
    if not _YOUTUBE.match(parts.netloc or ""):
        return ""
    if parts.netloc.lower().endswith("youtu.be"):
        video = parts.path.strip("/").split("/")[0]
    elif parts.path.startswith("/shorts/"):
        video = parts.path.split("/")[2] if len(parts.path.split("/")) > 2 else ""
    else:
        video = (parse_qs(parts.query).get("v") or [""])[0]
    return video if re.fullmatch(r"[\w-]{11}", video or "") else ""


class CameraMode:
    def __init__(self, services: Dict[str, Any]):
        global CURRENT
        self.services = services
        self.on = False
        self.started_at = 0.0
        self.last_frame_at = 0.0
        self.last_ask_at = 0.0
        self.busy = False
        self.seen: Dict[str, Dict[str, Any]] = {}
        self.in_view: List[Dict[str, str]] = []
        self.pending: Optional[Dict[str, Any]] = None
        self.learned: List[Dict[str, Any]] = []
        self.problem = ""
        self.talked_about = ""              # the thing last asked about, named or looked up: "highlight it"
        CURRENT = self

    # -- settings and permission ---------------------------------------------------------------------------
    def _settings(self) -> Dict[str, Any]:
        store = self.services.get("settings_store")
        data = store.get_cached(SETTING, {}) if store is not None else {}
        return data if isinstance(data, dict) else {}

    def allowed(self) -> bool:
        permissions = self.services.get("permissions")
        return permissions is None or permissions.allowed("camera.view")

    # -- on and off --------------------------------------------------------------------------------------
    async def start(self, conversation_id: Optional[str] = None) -> Dict[str, Any]:
        if not self.allowed():
            return {"ok": False, "message": "Camera mode is off in Permissions (“Camera mode”). Turn it on there "
                                            "if you want me to use the camera."}
        vision = self.services.get("vision")
        if vision is None:
            return {"ok": False, "message": "Camera mode needs the vision service, and it isn't running."}
        if self.on:                         # said twice: keep what it has already seen and asked about
            self._conversation = conversation_id or self._conversation
            return {"ok": True, "on": True, "message": "Camera mode is already on."}
        self.on, self.started_at, self.last_frame_at = True, time.monotonic(), 0.0
        self.seen, self.in_view, self.pending, self.learned, self.problem = {}, [], None, [], ""
        self.talked_about = ""
        self.last_ask_at = time.monotonic() - ASK_GAP_S + 8      # the first question after a few seconds
        self._conversation = conversation_id
        bus.publish("camera.mode", {"on": True, "look_every_s": LOOK_EVERY_S}, source="camera")
        await self._note("Camera mode on.", "camera.start")
        return {"ok": True, "on": True, "message": "Camera mode on. I'll ask if something catches my eye -- say "
                "“stop camera mode” when you're done."}

    async def stop(self, why: str = "") -> Dict[str, Any]:
        was_on = self.on
        self.on = False
        self.seen, self.in_view, self.pending, self.busy, self.problem = {}, [], None, False, ""
        self.talked_about = ""
        bus.publish("camera.mode", {"on": False, "why": why}, source="camera")
        if was_on:
            await self._note("Camera mode off." + (f" ({why})" if why else ""), "camera.stop")
        return {"ok": True, "on": False, "message": "Camera mode off -- the camera's released." if was_on
                else "Camera mode wasn't on."}

    def stale(self) -> bool:
        last = self.last_frame_at or self.started_at
        return self.on and time.monotonic() - last > STALE_S

    async def status(self) -> Dict[str, Any]:
        if self.stale():
            await self.stop("nothing came from the camera for two minutes")
        return {"on": self.on, "in_view": self.in_view, "pending": self.pending, "learned": self.learned[-5:],
                "look_every_s": LOOK_EVERY_S, "cloud": bool(self._settings().get("cloud")),
                "allowed": self.allowed(), "problem": self.problem}

    # -- seeing ------------------------------------------------------------------------------------------
    async def look(self, frame: bytes) -> Dict[str, Any]:
        """One still from the screen: what's in view, and a question if something new is worth one."""
        if not self.on:
            return {"ok": False, "on": False, "message": "Camera mode isn't on."}
        if not self.allowed():
            await self.stop("the Camera mode permission was turned off")
            return {"ok": False, "on": False, "message": "The Camera mode permission is off."}
        if not frame or len(frame) > MAX_FRAME_BYTES or not (frame[:3] == b"\xff\xd8\xff"
                                                             or frame[:8] == b"\x89PNG\r\n\x1a\n"):
            return {"ok": False, "on": True, "message": "That wasn't a camera picture."}
        now = time.monotonic()
        self.last_frame_at = now
        if self.busy or now - getattr(self, "_last_look", 0.0) < MIN_LOOK_GAP_S:
            return {"ok": True, "on": True, "skipped": True, "in_view": self.in_view}
        self.busy, self._last_look = True, now
        try:
            text = await self.services["vision"].describe_frame(
                frame, PROMPT, allow_cloud=bool(self._settings().get("cloud")),
                media_type="image/png" if frame[:4] == b"\x89PNG" else "image/jpeg")
            self.problem = ""
        except Exception as exc:                          # no vision model, Ollama busy: say so, keep going
            self.problem = truncate(str(exc), 200)
            logger.info("camera look failed: %s", exc)
            return {"ok": False, "on": True, "message": self.problem, "in_view": self.in_view}
        finally:
            self.busy = False
        if not self.on:                                    # stopped while it was looking
            return {"ok": True, "on": False, "in_view": []}
        things = parse_things(text)
        self.in_view = things
        asked = ""
        thing = self._curious_about(things, now)
        if thing is not None:
            asked = question_for(thing)
            self.last_ask_at = now
            self.pending = {"name": thing["name"], "question": asked, "product": is_product(thing["name"]),
                            "at": time.time()}
            self.talked_about = thing["name"]
            self._highlight(thing, "?")             # an outline round what it's asking about
            await self._say(asked)
        for one in things:
            key = key_of(one["name"])
            if key and key not in self.seen and len(self.seen) < MAX_SEEN:
                self.seen[key] = {"name": one["name"], "asked": False}
        if thing is not None:
            self.seen[key_of(thing["name"])] = {"name": thing["name"], "asked": True}
        return {"ok": True, "on": True, "in_view": things, "asked": asked}

    # -- highlighting ------------------------------------------------------------------------------------
    def _highlight(self, thing: Dict[str, Any], label: str) -> Dict[str, Any]:
        """An outline round `thing` on the feed, labelled; it follows the thing and fades after HIGHLIGHT_S."""
        item = {"key": key_of(thing.get("name", "")) or thing.get("name", ""), "label": label,
                "box": list(thing.get("box") or box_from_where(thing.get("where", ""))),
                "rough": bool(thing.get("rough", "box" not in thing))}
        bus.publish("camera.highlight", {"items": [item], "ttl_s": HIGHLIGHT_S}, source="camera")
        return item

    def _find(self, target: str) -> Optional[Dict[str, Any]]:
        """The thing in view that `target` names ("the keyboard", "my Keychron K2"), else None."""
        want = key_of(target)
        if not want:
            return None
        for thing in self.in_view:
            have = key_of(thing["name"])
            if have and (have == want or have.split()[-1] == want.split()[-1] or want in have or have in want):
                return thing
        return None

    async def highlight(self, target: str = "") -> Dict[str, Any]:
        """"highlight the keyboard", or "highlight it": what was just talked about, else its best guess."""
        if not self.on:
            return {"ok": False, "message": "Camera mode isn't on."}
        said = " ".join(re.sub(r"^(?:the|my|our|a|an|that|this)\s+", "", (target or "").strip(" .!?").lower()).split())
        if said in _THIS or (target or "").strip(" .!?").lower() in _THIS:
            if not self.in_view:
                return {"ok": False, "message": self.problem or "I can't make anything out yet -- give me a second."}
            thing = self._find(self.talked_about) if self.talked_about else None
            if thing is not None:
                item = self._highlight(thing, thing["name"])
                return {"ok": True, "items": [item], "message": f"There -- the {thing['name']}."}
            guess = next((t for t in self.in_view if key_of(t["name"]).split()[-1:] != []
                          and key_of(t["name"]).split()[-1] not in BORING), self.in_view[0])
            item = self._highlight(guess, guess["name"] + "?")
            self.talked_about = guess["name"]
            return {"ok": True, "items": [item], "guess": True, "message": f"This one? It looks like a {guess['name']}."}
        thing = self._find(target)
        if thing is None:
            seen = ", ".join(t["name"] for t in self.in_view[:4])
            return {"ok": False, "message": f"I don't see a {said or target} right now"
                    + (f" -- I can see {seen}." if seen else ".")}
        self.talked_about = thing["name"]
        item = self._highlight(thing, thing["name"])
        return {"ok": True, "items": [item], "message": f"There -- the {thing['name']}."}

    async def point(self, crop: bytes, box: List[float]) -> Dict[str, Any]:
        """A tap on the feed: what's there, outlined and said."""
        if not self.on:
            return {"ok": False, "on": False, "message": "Camera mode isn't on."}
        if not self.allowed():
            await self.stop("the Camera mode permission was turned off")
            return {"ok": False, "on": False, "message": "The Camera mode permission is off."}
        if not crop or len(crop) > MAX_FRAME_BYTES or not (crop[:3] == b"\xff\xd8\xff"
                                                           or crop[:8] == b"\x89PNG\r\n\x1a\n"):
            return {"ok": False, "on": True, "message": "That wasn't a camera picture."}
        region = box_from_text(",".join(str(n) for n in (box or [])[:4])) or [35.0, 35.0, 65.0, 65.0]
        self.last_frame_at = time.monotonic()
        try:
            text = await self.services["vision"].describe_frame(
                crop, POINT_PROMPT, allow_cloud=bool(self._settings().get("cloud")),
                media_type="image/png" if crop[:4] == b"\x89PNG" else "image/jpeg", max_tokens=30)
        except Exception as exc:
            self.problem = truncate(str(exc), 200)
            return {"ok": False, "on": True, "message": self.problem}
        name = " ".join(re.sub(r"[^\w' +-]", " ", (text or "").splitlines()[0] if text else "").split()[:5])
        name = re.sub(r"^(?:it'?s|this is|that'?s|a|an|the)\s+", "", name, flags=re.I).strip()
        if not name:
            return {"ok": False, "on": True, "message": "I can't tell what that is."}
        thing = {"name": name, "where": "", "looks": "", "box": region, "rough": False}
        item = self._highlight(thing, name)
        self.talked_about = name
        said = f"That's a {name}." + (" Want me to look it up?" if is_product(name) else "")
        self.pending = {"name": name, "question": said, "product": True, "at": time.time()}
        await self._say(said)
        return {"ok": True, "on": True, "name": name, "items": [item], "message": said}

    def _curious_about(self, things: List[Dict[str, str]], now: float) -> Optional[Dict[str, str]]:
        if now - self.last_ask_at < ASK_GAP_S:
            return None
        for thing in things:
            key = key_of(thing["name"])
            if not key or self.seen.get(key, {}).get("asked") or key.split()[-1] in BORING or key in BORING:
                continue
            return thing
        return None

    async def _say(self, text: str) -> None:
        """Out loud on the screen that has the camera, and in the conversation so it can be answered."""
        orchestrator = self.services.get("orchestrator")
        conversation_id = getattr(orchestrator, "active_conversation_id", None) or getattr(self, "_conversation", None)
        if orchestrator is not None and conversation_id:
            try:
                await orchestrator._save_message(conversation_id, "assistant", text, [{"type": "text", "text": text}])
            except Exception:
                logger.debug("couldn't keep the camera question in the conversation", exc_info=True)
        bus.publish("conversation.message", {"conversation_id": conversation_id, "role": "assistant", "text": text,
                                             "source": "camera", "late": True, "speak": True}, source="camera")

    # -- learning more -----------------------------------------------------------------------------------
    async def learn_more(self, thing: str) -> Dict[str, Any]:
        """What it is and videos about it, from a web search -- shown beside the feed."""
        thing = " ".join((thing or "").strip(" .!?\"'").split())[:80]
        if not thing:
            thing = (self.pending or {}).get("name", "")
        if not thing:
            return {"ok": False, "message": "What should I look up?"}
        web = self.services.get("web")
        if web is None:
            return {"ok": False, "message": "Web search isn't available, so I can't look it up."}
        try:
            results = await web.search(thing, 6)
        except Exception as exc:
            return {"ok": False, "message": f"I couldn't search for {thing}: {truncate(str(exc), 120)}"}
        found_videos: List[Dict[str, Any]] = []
        if callable(getattr(web, "videos", None)):      # a video search first...
            try:
                found_videos = list(await web.videos(thing, 10))
            except Exception:                           # (it's often empty or turned away)
                found_videos = []
        if not any(youtube_id(str(item.get("url") or "")) for item in found_videos):
            try:                                        # ...then the same search, kept to YouTube
                found_videos += list(await web.search(f"{thing} site:youtube.com", 8))
            except Exception:
                pass
        videos, ids = [], set()
        for item in list(found_videos) + list(results):
            video = youtube_id(str(item.get("url") or ""))
            if video and video not in ids:
                ids.add(video)
                videos.append({"id": video, "title": truncate(str(item.get("title") or thing), 90),
                               "url": f"https://www.youtube.com/watch?v={video}",
                               "thumb": f"https://i.ytimg.com/vi/{video}/mqdefault.jpg"})
        pages = [{"title": truncate(str(r.get("title") or ""), 90), "url": str(r.get("url") or ""),
                  "snippet": truncate(str(r.get("snippet") or ""), 220)}
                 for r in results if r.get("url") and not youtube_id(str(r.get("url")))][:4]
        info = {"thing": thing, "pages": pages, "videos": videos[:4]}
        self.learned.append({"thing": thing, "at": time.time()})
        asked_about = (self.pending or {}).get("name", "")
        self.pending = None
        key = key_of(thing)
        if key:
            self.seen[key] = {"name": thing, "asked": True}
        self.talked_about = thing
        shown = self._find(thing) or (self._find(asked_about) if asked_about else None)
        if shown is not None:
            self._highlight(shown, thing)                # what it's telling you about, outlined
        bus.publish("camera.info", info, source="camera")
        await self._note(f"Camera mode: looked up {thing}.", "camera.learn_more")
        if not pages and not videos:
            return {"ok": True, **info, "message": f"I couldn't find anything about {thing}."}
        first = pages[0] if pages else None
        lead = ""
        if first and first["snippet"]:
            sentence = re.split(r"(?<=[.!?])\s", first["snippet"])[0]
            site = urlparse(first["url"]).netloc.replace("www.", "")
            lead = f" From {site}: {sentence}"
        count = (f"{len(videos[:4])} video{'s' if len(videos[:4]) != 1 else ''}" if videos else "")
        tail = " I put what I found" + (f" and {count}" if count else "") + " beside the camera."
        return {"ok": True, **info, "message": f"A {thing} -- nice.{lead}{tail}"}

    # -- the model's view ----------------------------------------------------------------------------------
    def context_line(self) -> str:
        if not self.on:
            return ""
        names = ", ".join(t["name"] for t in self.in_view[:5]) or "nothing clear yet"
        line = (f"- Camera mode is on: you can see through the owner's camera. In view now: {names}.")
        if self.pending and time.time() - self.pending.get("at", 0) < 300:
            line += (f" You just asked “{self.pending['question']}” (the camera model's guess: "
                     f"{self.pending['name']}). If they tell you what it is, or say yes to looking it up, reply "
                     "in one short, interested sentence and call camera_learn_more with what it is.")
        line += " To point something out on the feed, call camera_highlight with what it is."
        return line

    async def _note(self, message: str, event: str) -> None:
        activity, audit = self.services.get("activity"), self.services.get("audit")
        try:
            if activity is not None:
                await activity.record(message, source="camera")
            if audit is not None:
                await audit.record(event, "camera")
        except Exception:
            logger.debug("couldn't record %s", event, exc_info=True)


def decode_frame(data: str) -> bytes:
    """A still from the screen: base64, with or without the data: prefix."""
    text = (data or "").split(",", 1)[1] if (data or "").startswith("data:") else (data or "")
    try:
        return base64.b64decode(text, validate=True)
    except Exception:
        return b""


def context_line() -> str:
    return CURRENT.context_line() if CURRENT is not None else ""
