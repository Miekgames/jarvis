"""Christmas mode: a Santa hat on JARVIS, snow falling across the screen, and Christmas music.

From the owner (2026-12-20): "add a christmas mode for a bit, when you activate it, it plays iheart
christmas or spotify christmas songs (both are fine) and it gives jarvis a santa hat, and a snow falling
animation".

* **On:** the hat and the snow (and fireworks on New Year's Eve) are the screen's (components/Christmas.tsx,
  HudCore.tsx), following the
  `christmas` setting below, so they come back after a restart. Then JARVIS asks "Want some Christmas
  music?" (the owner, 2026-12-23: it should ask) and plays only on a yes in the next two minutes ("yes",
  "sure", "with iHeart"; "no thanks" closes it). Said with the music ("Christmas mode with Spotify", "with
  iHeart", "with no music"), it doesn't ask. Music never starts again by itself after a restart.
* **Music, in this order** (unless "with Spotify", "with iHeart" or "with no music" was said): Spotify --
  the owner's own playlist with a Christmas word in its name, else Spotify's "christmas hits" playlists,
  else Christmas albums (integrations/spotify.py, play_christmas) -- and, when Spotify isn't connected or
  can't play, iHeart's Christmas Pop station in the browser.
* **Permissions:** Spotify needs "Control media" and opening iHeart needs "Launch applications". Without
  them it says so, and the hat and snow still come.
* **The Santa tracker:** from 1 December to 6 January, turning it on also puts Google's Santa Tracker on the
  screen as a widget (services/widgets.py), back where it was if it's been up before; off takes it down again.
* **Off:** the hat and snow go. If the mode started Spotify and Christmas music is still what's on, it's
  paused (something else the owner put on since is left alone). If it opened iHeart, JARVIS says to close
  that tab: it can't close a browser tab.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

logger = logging.getLogger("jarvis.christmas")

SETTING = "christmas"          # {"on", "music", "playing", "context", "since", "offered"}
IHEART = "https://www.iheart.com/live/iheartchristmas-pop-10050/"
MUSIC = ("ask", "auto", "spotify", "iheart", "none")    # ask: turn on, then ask about music; auto: Spotify, else iHeart
OFFER_S = 120                  # how long "yes" answers "Want some Christmas music?"
DEFAULT: Dict[str, Any] = {"on": False, "music": "auto", "playing": "", "context": "", "since": "", "offered": ""}

OpenPage = Callable[[str], Awaitable[Tuple[bool, str]]]


def in_season(today: Optional[dt.date] = None) -> bool:
    """1 December to 6 January: when the "Christmas" button shows in the top bar even with the mode off."""
    today = today or dt.date.today()
    return today.month == 12 or (today.month == 1 and today.day <= 6)


def state(settings_store: Any) -> Dict[str, Any]:
    try:
        data = settings_store.get_cached(SETTING, {}) if settings_store is not None else {}
    except Exception:
        data = {}
    return {**DEFAULT, **(data if isinstance(data, dict) else {})}


def is_on(settings_store: Any) -> bool:
    return bool(state(settings_store)["on"])


def offer_open(settings_store: Any, now: Optional[dt.datetime] = None) -> bool:
    """Whether "Want some Christmas music?" was just asked, so "yes" / "no thanks" answer it."""
    kept = state(settings_store)
    if not kept["on"] or kept["playing"] or not kept["offered"]:
        return False
    try:
        asked = dt.datetime.fromisoformat(kept["offered"])
    except ValueError:
        return False
    return 0 <= ((now or dt.datetime.now()) - asked).total_seconds() <= OFFER_S


def _allowed(permissions: Any, key: str) -> bool:
    return permissions is None or bool(permissions.allowed(key))


async def _spotify_music(services: Dict[str, Any]) -> Tuple[str, str, str]:
    """(played, context, what to say). played is "spotify" when music started, else ""."""
    spotify, permissions = services.get("spotify"), services.get("permissions")
    if spotify is None or not await spotify.connected():
        return "", "", "Spotify isn't connected."
    if not _allowed(permissions, "media.control"):
        return "", "", "Music control is off in Permissions (“Control media”), so Spotify can't play."
    try:
        played = await spotify.play_christmas()
    except Exception as exc:                      # SpotifyError says what stopped it, in words
        return "", "", f"Spotify didn't play: {str(exc) or type(exc).__name__}"
    what = {"yours": f"your playlist **{played['name']}**", "playlist": f"the playlist **{played['name']}**",
            "album": f"the album **{played['name']}**" + (f" by {played['by']}" if played.get("by") else "")}
    device = f" on {played['device']}" if played.get("device") else ""
    return "spotify", played.get("uri", ""), f"Playing {what.get(played.get('from'), played['name'])}{device}."


async def _iheart_music(services: Dict[str, Any], open_page: Optional[OpenPage]) -> Tuple[str, str]:
    """(played, what to say). played is "iheart" when the station was opened, else ""."""
    if not _allowed(services.get("permissions"), "apps.launch"):
        return "", "Opening apps and sites is off in Permissions (“Launch applications”), so I can't open iHeart."
    if open_page is None:
        return "", "I can't open a browser here."
    opened, said = await open_page(IHEART)
    if not opened:
        return "", f"iHeart didn't open: {said}"
    return "iheart", "Opened iHeart's Christmas Pop station in your browser (press play there if it doesn't start)."


async def start_music(services: Dict[str, Any], music: str, open_page: Optional[OpenPage]) -> Tuple[str, str, str]:
    """Christmas music as asked: (playing, Spotify context, what to say)."""
    if music == "none":
        return "", "", "No music, as you asked."
    if music == "iheart":
        played, said = await _iheart_music(services, open_page)
        return played, "", said
    played, context, said = await _spotify_music(services)
    if played or music == "spotify":
        return played, context, said if played else f"{said} Say “Christmas mode with iHeart” to use iHeart instead."
    fallback, fallback_said = await _iheart_music(services, open_page)
    return fallback, "", f"{said} {fallback_said}".strip()


async def _stop_music(services: Dict[str, Any], was: Dict[str, Any]) -> str:
    if was.get("playing") == "iheart":
        return "Close the iHeart tab in your browser to stop the music: I can't close browser tabs."
    if was.get("playing") != "spotify":
        return ""
    spotify, permissions = services.get("spotify"), services.get("permissions")
    if spotify is None or not await spotify.connected():
        return ""
    if not _allowed(permissions, "media.control"):
        return "Music control is off in Permissions, so I left Spotify playing."
    try:
        now = await spotify.now_playing()
        if now is None or not now.get("playing"):
            return ""
        context = was.get("context") or ""
        if context and now.get("context") and now["context"] != context:
            return ""                             # the owner put something else on since: theirs to stop
        await spotify.control("pause")
    except Exception as exc:
        return f"Spotify didn't pause: {str(exc) or type(exc).__name__}"
    return "Paused the Christmas music."


async def _santa(services: Dict[str, Any], up: bool) -> str:
    """The Santa tracker widget comes with Christmas mode (at Christmas) and goes with it: ", Santa tracker up",
    why it didn't go up, or nothing."""
    shelf = services.get("widgets")
    if shelf is None:
        return ""
    from . import widgets as w

    try:
        shown = [s for s in await shelf.all() if s["kind"] == "santa"]
        if not up:
            for widget in shown:
                await shelf.remove(widget["id"])
            return ", Santa tracker down" if shown else ""
        if shown or not w.in_season("santa"):
            return ""
        before = [s for s in await shelf.all(hidden=True) if s["kind"] == "santa"]
        if before:
            await shelf.bring_back(before[-1]["id"])
        else:
            await shelf.add("santa")
        return ", Santa tracker up"
    except w.WidgetError as exc:
        why = str(exc)
        return ". No Santa tracker: " + why[:1].lower() + why[1:].rstrip(".")
    except Exception:                                    # the hat and snow still come
        logger.exception("the Santa tracker widget")
        return ""


async def santa_at_start(services: Dict[str, Any]) -> None:
    """Christmas mode on as JARVIS starts, and never a Santa tracker yet (it was turned on before there was one):
    it goes up, once. One the owner took down stays down."""
    shelf = services.get("widgets")
    if shelf is None or not is_on(services.get("settings_store")):
        return
    try:
        if any(s["kind"] == "santa" for s in await shelf.all() + await shelf.all(hidden=True)):
            return
    except Exception:
        logger.exception("looking for the Santa tracker")
        return
    await _santa(services, True)


async def switch(services: Dict[str, Any], on: bool, music: str = "ask",
                 open_page: Optional[OpenPage] = None, now: Optional[dt.datetime] = None) -> Dict[str, Any]:
    """Turn Christmas mode on (asking about music, or with the music asked for) or off."""
    store = services.get("settings_store")
    was = state(store)
    music = music if music in MUSIC else "ask"
    now = now or dt.datetime.now()
    if on and music == "ask":
        if was["on"] and was["playing"]:
            return {"ok": True, "on": True, "playing": was["playing"], "asked": False,
                    "message": "Christmas mode is already on, with the Christmas music going."}
        since = was["since"] if was["on"] else now.isoformat(timespec="seconds")
        await store.set(SETTING, {**was, "on": True, "since": since, "offered": now.isoformat(timespec="seconds")},
                        actor="christmas")
        santa = await _santa(services, True)                 # said again while on: back up if it isn't
        lead = (f"Christmas mode is on: Santa hat on, lights up, snow falling{santa}." if not was["on"]
                else f"Christmas mode is already on{santa}.")
        return {"ok": True, "on": True, "playing": "", "asked": True, "message": f"{lead} Want some Christmas music?"}
    if on:
        playing, context, said = await start_music(services, music, open_page)
        since = was["since"] if was["on"] else now.isoformat(timespec="seconds")
        if was["on"] and not playing:             # asked for music again and it didn't start: keep what's on
            playing, context = was["playing"], was["context"]
        await store.set(SETTING, {"on": True, "music": music, "playing": playing, "context": context,
                                  "since": since, "offered": ""}, actor="christmas")
        santa = await _santa(services, True) if not was["on"] else ""
        lead = f"Christmas mode is on: Santa hat on, lights up, snow falling{santa}." if not was["on"] else "Christmas music:"
        return {"ok": True, "on": True, "playing": playing, "message": f"{lead} {said}".strip()}
    if not was["on"]:
        return {"ok": True, "on": False, "playing": "", "message": "Christmas mode wasn't on."}
    stopped = await _stop_music(services, was)
    santa = await _santa(services, False)
    await store.set(SETTING, {**DEFAULT, "music": was.get("music", "auto")}, actor="christmas")
    return {"ok": True, "on": False, "playing": "",
            "message": f"Christmas mode is off: hat off, lights down, snow gone{santa}. {stopped}".strip()}


async def answer(services: Dict[str, Any], play: bool, music: str = "auto",
                 open_page: Optional[OpenPage] = None) -> Dict[str, Any]:
    """The answer to "Want some Christmas music?": yes plays it (Spotify, else iHeart, or the one named), no doesn't."""
    store = services.get("settings_store")
    was = state(store)
    if not was["on"]:
        return {"ok": False, "on": False, "playing": "", "message": "Christmas mode isn't on. Say “Christmas mode” first."}
    if not play:
        await store.set(SETTING, {**was, "offered": ""}, actor="christmas")
        return {"ok": True, "on": True, "playing": was["playing"],
                "message": "Okay, no music. Say “Christmas mode with Spotify” or “with iHeart” if you change your mind."}
    return await switch(services, True, music if music in ("auto", "spotify", "iheart") else "auto", open_page)
