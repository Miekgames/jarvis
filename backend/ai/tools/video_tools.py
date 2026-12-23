"""Video breakdown by chat (3.0, idea 70): services/video_breakdown.py.

"break down this video https://youtu.be/…", "summarise this video", "what's this video about <link>",
"break down this transcript: 0:00 …"."""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_LEAD = re.compile(r"^(?:(?:hey|ok(?:ay)?)[,\s]+)?(?:jarvis[,:]?\s+)?(?:please\s+|(?:can|could|would)\s+you\s+"
                   r"(?:please\s+)?)?", re.I)
_VIDEO = re.compile(r"(?:break\s+down|summari[sz]e|sum\s+up|give\s+me\s+(?:a\s+)?(?:breakdown|summary)\s+of|"
                    r"what(?:'s|\s+is)(?:\s+in)?)\s+(?:this|that|the|a)\s+(?:youtube\s+)?(?:video|clip)"
                    r"(?:\s+about)?(?:\s*[:,]?\s*(?P<url>https?://\S+))?", re.I)
_TRANSCRIPT = re.compile(r"(?:break\s+down|summari[sz]e)\s+(?:this|the)\s+(?:video\s+)?(?:transcript|subtitles|captions)"
                         r"\s*[:,]?\s*(?P<text>.+)", re.I | re.S)


def video_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    said = (message or "").replace("\u2019", "'").strip()
    found = _TRANSCRIPT.fullmatch(_LEAD.sub("", said))
    if found and len(found.group("text").strip()) >= 20:
        return "break_down_video", {"transcript": found.group("text").strip()}
    said = " ".join(said.split()).rstrip("?!.").strip()
    found = _VIDEO.fullmatch(_LEAD.sub("", said).strip(" ,"))
    if found:
        return "break_down_video", {"url": (found.group("url") or "").strip()}
    return None


def register(registry: ToolRegistry) -> None:
    from ...core.events import bus
    from ...services.video_breakdown import say, youtube_id

    @registry.add(
        "break_down_video",
        "Break a video down part by part, with the time each part starts. transcript: the video's transcript or "
        "subtitles, if the owner pasted them. url: the video's link. JARVIS can't fetch YouTube captions itself "
        "(YouTube doesn't allow it): with only a link it opens the card, which says how to paste the transcript "
        "(or pick a subtitle or video file).",
        {"type": "object", "properties": {"url": {"type": "string"}, "transcript": {"type": "string"}}},
        category="video youtube breakdown summary summarise transcript subtitles captions chapters timestamps",
        timeout=180.0,
    )
    async def break_down_video(ctx, url: str = "", transcript: str = ""):
        videos = ctx.get("video_breakdown")
        if videos is None:
            return fail("Video breakdowns aren't available here.")
        if transcript.strip():
            try:
                view = await videos.from_text(transcript, url)
            except ValueError as exc:
                return fail(str(exc))
            return ok({"parts": len(view["parts"])}, say(view))
        video = await videos.about(url) if url else {"url": "", "id": "", "title": "", "channel": ""}
        bus.publish("video.open", {"video": video}, source="video_breakdown")
        named = f"“{video['title']}”" if video.get("title") else "that video"
        if url and not youtube_id(url):
            where = "Paste its transcript or subtitles on the card, or pick the video file if it's on this PC."
        else:
            where = ("YouTube doesn't let other programs read its captions, so paste the transcript: under the video, "
                     "press …more, then Show transcript, copy it, and paste it on the card.")
        return ok({"video": video}, f"The video card is open for {named}. {where}")


__all__ = ["register", "video_said"]
