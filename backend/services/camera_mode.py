"""Camera mode (2.2): JARVIS looks through the camera with you.

From the owner: a new mode, like sleep mode -- "activate camera mode" and the live
camera feed takes over the screen (the particles move to a corner) and JARVIS sees it
too. It can pull live info and videos about a thing to tell you more.

How it works:

* **On and off.** "Activate camera mode" / "stop camera mode", or the close button.
  The `camera.view` permission gates it (off in the public edition until chosen).
  The browser holds the camera; turning the mode off releases it.
* **Seeing.** The screen sends one small still (640 px JPEG) every few seconds while
  the mode is on -- never video. Each is looked at by the vision model in memory and
  dropped: nothing is written to disk. The local model is used unless the owner lets
  a cloud model see the camera (Settings, off by default; never in privacy mode).
* **Quiet.** It never asks about what it sees (2.5.1: it used to, and the owner didn't
  want that). It only speaks when something is tapped, named or asked about.
* **Learning more.** When the owner says what something is ("it's my Keychron K2")
  or asks to look it up, a web search finds what it is and videos about it
  (YouTube links from the search results), shown beside the feed.
* **Highlighting.** "Highlight it" / "highlight the keyboard" (or a tap on the feed)
  points something out with an outline on the feed. The box comes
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
ASK_S = 120.0          # how long "yes" / "no, it's a stapler" still answers the question about what was pointed at


def place_of(box: List[float]) -> str:
    """Where a box (percent of the picture) is, as said out loud: "in the middle", "on the left", "at the top right".
    The feed isn't mirrored, so the picture's left is the screen's left."""
    x = (box[0] + box[2]) / 2
    y = (box[1] + box[3]) / 2
    side = "left" if x < 36 else "right" if x > 64 else ""
    level = "top" if y < 33 else "bottom" if y > 67 else ""
    if side and level:
        return f"at the {level} {side}"
    if side:
        return f"on the {side}"
    if level:
        return f"at the {level}"
    return "in the middle"


def asking_about(name: str, where: str) -> str:
    """3.0 (the owner's words): "Is that a mug in the middle? If so, I can look it up." -- only ever about something
    the owner pointed at or tapped: camera mode still never asks about what it sees by itself (2.5.1)."""
    if re.match(r"(?:my|your|our|the|this|that|some|a|an)\s", name, re.I):
        return f"Is that {name} {where}? If so, I can look it up."
    if re.search(r"[^su]s$", name, re.I) and not re.search(r"(?:ss|us|is|ics)$", name, re.I):
        return f"Are those {name} {where}? If so, I can look them up."
    article = "an" if re.match(r"[aeiou]", name, re.I) else "a"
    return f"Is that {article} {name} {where}? If so, I can look it up."

SETTING = "camera"                  # {"cloud": False}
LOOK_EVERY_S = 5                    # how often the screen sends a still
MIN_LOOK_GAP_S = 2.5                # a still sooner than this is skipped (the model is still looking)
STALE_S = 120                       # no still for this long: the mode ends
STILL_FRESH_S = 20                  # a question is answered from a still at most this old
# 3.0: a question the owner asks about what's in front of the camera ("what kind of laptop am I holding up?"),
# answered by the vision model from the newest still. The chat model only has the list of names, so it guessed --
# or, after a model swap, said nothing (the live log, 2026-12-23).
ASK_PROMPT = ("This is a picture from the owner's camera. Answer their question about it in one or two short "
              "sentences, plainly, as if you can see it. If you can't tell, say what you can see instead. "
              "Don't describe the rest of the picture.\nTheir question: {question}")
MAX_FRAME_BYTES = 1_500_000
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
        self.busy = False
        self.in_view: List[Dict[str, str]] = []
        self.pending: Optional[Dict[str, Any]] = None      # what a tap pointed out: "look it up", "it's a …"
        self.learned: List[Dict[str, Any]] = []
        self.problem = ""
        self.talked_about = ""              # the thing last tapped, named or looked up: "highlight it"
        self.screen = ""                    # 3.0: the one screen camera mode is on
        self._still = b""                   # the newest still, in memory only, for a question about it
        self._still_at = 0.0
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
    def _asked_from(self, screen: str = "") -> str:
        from ..security import context as security_context

        return screen or security_context.screen()

    def _which_screen(self, asked: str) -> str:
        """3.0 (the owner: "only on the screen that asked"): camera mode opens on one screen, not on every JARVIS
        screen at once -- the one the request came from, or for the wake word the newest one on this PC."""
        pick = getattr(self.services.get("hub"), "pick_screen", None)
        return (pick(asked) or "") if callable(pick) else asked

    async def start(self, conversation_id: Optional[str] = None, screen: str = "") -> Dict[str, Any]:
        if not self.allowed():
            return {"ok": False, "message": "Camera mode is off in Permissions (“Camera mode”). Turn it on there "
                                            "if you want me to use the camera."}
        vision = self.services.get("vision")
        if vision is None:
            return {"ok": False, "message": "Camera mode needs the vision service, and it isn't running."}
        asked = self._asked_from(screen)
        if self.on:                         # said twice: keep what was already pointed out
            self._conversation = conversation_id or self._conversation
            if asked and asked != self.screen:      # asked on another screen: it moves there
                self.screen = asked
                bus.publish("camera.mode", {"on": True, "look_every_s": LOOK_EVERY_S, "screen": asked},
                            source="camera")
                return {"ok": True, "on": True, "message": "Camera mode is on this screen now."}
            return {"ok": True, "on": True, "message": "Camera mode is already on."}
        self.on, self.started_at, self.last_frame_at = True, time.monotonic(), 0.0
        self.in_view, self.pending, self.learned, self.problem = [], None, [], ""
        self.talked_about = ""
        self._conversation = conversation_id
        self.screen = self._which_screen(asked)
        bus.publish("camera.mode", {"on": True, "look_every_s": LOOK_EVERY_S, "screen": self.screen},
                    source="camera")
        await self._note("Camera mode on.", "camera.start")
        return {"ok": True, "on": True, "message": "Camera mode on. Tap something to hear what it is. Say "
                "“stop camera mode” when you're done."}

    async def stop(self, why: str = "") -> Dict[str, Any]:
        was_on = self.on
        self.on = False
        self.in_view, self.pending, self.busy, self.problem = [], None, False, ""
        self.talked_about = ""
        self._still, self._still_at = b"", 0.0
        bus.publish("camera.mode", {"on": False, "why": why, "screen": self.screen}, source="camera")
        self.screen = ""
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
                "allowed": self.allowed(), "problem": self.problem, "screen": self.screen}

    # -- seeing ------------------------------------------------------------------------------------------
    async def look(self, frame: bytes) -> Dict[str, Any]:
        """One still from the screen: what's in view. It's kept for when the owner asks; nothing is said about it."""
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
        self._still, self._still_at = frame, now           # kept (in memory) even when this one isn't looked at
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
        # 3.0 (81): room memory keeps a still now and then, on this PC, when the owner has it on.
        room = self.services.get("room_memory")
        if room is not None:
            try:
                room.seen(frame, things)
            except Exception:
                logger.exception("room memory couldn't take the still")
        return {"ok": True, "on": True, "in_view": things}

    async def ask(self, question: str) -> Dict[str, Any]:
        """3.0: the owner asks about what's in front of the camera ("what am I holding?", "what am I pointing at?").
        The vision model answers from the newest still. Only ever when asked -- JARVIS never brings up what it sees."""
        if not self.on:
            return {"ok": False, "message": "Camera mode isn't on. Say “activate camera mode”, then ask me again."}
        if not self.allowed():
            await self.stop("the Camera mode permission was turned off")
            return {"ok": False, "message": "The Camera mode permission is off."}
        if not self._still or time.monotonic() - self._still_at > STILL_FRESH_S:
            return {"ok": False, "message": "I haven't had a picture from the camera in the last few seconds. Give it "
                                            "a moment and ask again."}
        still = self._still
        try:
            text = await self.services["vision"].describe_frame(
                still, ASK_PROMPT.format(question=" ".join((question or "").split())[:300]),
                allow_cloud=bool(self._settings().get("cloud")),
                media_type="image/png" if still[:4] == b"\x89PNG" else "image/jpeg", max_tokens=160)
        except Exception as exc:
            logger.info("camera question failed: %s", exc)
            return {"ok": False, "message": f"I couldn't look just now: {truncate(str(exc), 160)}"}
        answer = " ".join((text or "").split())
        if not answer:
            return {"ok": False, "message": "I looked, but couldn't make it out. Try holding it a little closer to "
                                            "the camera."}
        return {"ok": True, "message": truncate(answer, 400)}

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
            item = self._highlight(guess, guess["name"])
            self.talked_about = guess["name"]
            return {"ok": True, "items": [item], "guess": True, "message": f"My best guess is this one. It looks like a {guess['name']}."}
        thing = self._find(target)
        if thing is None and not self.in_view:          # nothing made out (no vision model, say): not "I don't see a ..."
            return {"ok": False, "message": (f"I can't make anything out right now: {self.problem}" if self.problem
                                              else "I can't make anything out yet -- give me a second.")}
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
        where = place_of(region)
        thing = {"name": name, "where": where, "looks": "", "box": region, "rough": False}
        item = self._highlight(thing, name)
        self.talked_about = name
        said = asking_about(name, where)
        self.pending = {"name": name, "said": said, "at": time.time(), "asked": time.time()}
        await self._say(said, answer=True)
        return {"ok": True, "on": True, "name": name, "items": [item], "message": said}

    def question_waiting(self) -> bool:
        """Whether JARVIS just asked about something pointed at, and "yes" / "no, it's a ..." would answer it."""
        asked = (self.pending or {}).get("what_at") or (self.pending or {}).get("asked")
        return bool(self.on and asked and time.time() - asked < ASK_S)

    def answered(self, how: str) -> None:
        """"no thanks": the question is closed. "no": JARVIS asks what it is, and the next few words are the answer."""
        if how == "what" and self.pending:
            self.pending = {**self.pending, "asked": 0, "what_at": time.time()}
        else:
            self.pending = None

    async def _say(self, text: str, answer: bool = False) -> None:
        """What a tap pointed out: out loud on the screen that has the camera, and in the conversation. `answer`: it
        asks something, so the place that says it listens for the answer afterwards (voice/follow_up.py)."""
        orchestrator = self.services.get("orchestrator")
        conversation_id = getattr(orchestrator, "active_conversation_id", None) or getattr(self, "_conversation", None)
        if orchestrator is not None and conversation_id:
            try:
                await orchestrator._save_message(conversation_id, "assistant", text, [{"type": "text", "text": text}])
            except Exception:
                logger.debug("couldn't keep what was pointed out in the conversation", exc_info=True)
        if answer:
            from ..voice.follow_up import ask_for_answer

            ask_for_answer(text)
        bus.publish("conversation.message", {"conversation_id": conversation_id, "role": "assistant", "text": text,
                                             "source": "camera", "late": True, "speak": True, "answer": answer},
                    source="camera")

    # -- learning more -----------------------------------------------------------------------------------
    async def learn_more(self, thing: str) -> Dict[str, Any]:
        """What it is and videos about it, from a web search -- shown beside the feed."""
        thing = " ".join((thing or "").strip(" .!?\"'").split())[:80]
        if not thing:
            thing = (self.pending or {}).get("name", "")
        if not thing:
            return {"ok": False, "message": "What should I look up? Point at it and hold still, tap it, or say what it is."}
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
        before = (self.pending or {}).get("name", "") or self.talked_about
        self.pending = None
        self.talked_about = thing
        shown = self._find(thing) or (self._find(before) if before else None)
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
        names = "; ".join(", ".join(w for w in (t["name"], t.get("looks"), t.get("where")) if w)
                          for t in self.in_view[:5]) or "nothing clear yet"
        line = (f"- Camera mode is on: you can see through the owner's camera. In view now: {names}. Don't ask about "
                "those things or remark on them unless they bring it up.")
        if self.pending and time.time() - self.pending.get("at", 0) < 300:
            line += (f" They just tapped something and you said “{self.pending['said']}” If they tell you what it really "
                     "is, or want to know more, reply in one short sentence and call camera_learn_more with what it is.")
        line += (" To point something out on the feed, call camera_highlight with what it is. To answer a question they "
                 "ask about what's in front of the camera (what they're holding, pointing at, wearing), call camera_ask.")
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
