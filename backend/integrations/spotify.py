"""Spotify: play a playlist on the owner's phone, skip, pause, resume.

For workout mode: "Jarvis, it's time to work out" starts the workout playlist
on the phone's Spotify at the gym, and "skip this song" moves it on.

Set up once, by the owner (JARVIS never signs in for them):
  1. Make a free app at developer.spotify.com/dashboard, with the Web API, and
     add the redirect URI JARVIS shows ("connect spotify" says it).
  2. Tell JARVIS the app's Client ID (not a secret).
  3. Open the sign-in link JARVIS gives, on this PC, and allow it.
Sign-in uses PKCE, so there is no client secret anywhere. The refresh token is
sealed with Windows' own encryption before it's stored.

Spotify only lets apps start or skip music for Premium accounts, and only on a
device where Spotify is open (the phone's app counts). Both are said plainly
when they're the problem.

Spotify's rules for apps like this one changed in 2026 (its "February 2026" Web
API changes, for apps in Development Mode): a playlist's song count is now under
`items` instead of `tracks` (and only for playlists the owner made or shares),
search gives at most 10 results, an app works only for its owner and up to five
people they add to the app's user list, and each app has a usage allowance. Each
of those is said plainly when it's what stopped something (`problem()`).
"""
from __future__ import annotations

import base64
import difflib
import asyncio
import hashlib
import logging
import re
import secrets
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

from ..core.events import bus

logger = logging.getLogger("jarvis.spotify")

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = ("user-read-playback-state user-modify-playback-state playlist-read-private playlist-read-collaborative "
          "user-library-modify")                       # 2.1.1: "like this song" saves to Liked Songs
LIBRARY_SCOPE = "user-library-modify"
NEEDS_LIBRARY = ("Saving songs needs a Spotify permission JARVIS didn't ask for when you connected it. Say “connect "
                 "Spotify” to connect again -- it asks for that too -- then say it again.")
HOLD_KEY = "held"                                       # 2.1.1: Spotify's "not now", kept across a restart
DASHBOARD = "https://developer.spotify.com/dashboard"
SEARCH_LIMIT = 5          # Development Mode: at most 10 results a type (Feb 2026)
# How long a sign-in link stays good.
PENDING_S = 30 * 60
CHRISTMAS_WORDS = re.compile(r"christmas|x-?mas|\bnoel\b|santa|jingle|yule|festive", re.I)
# Spotify's busy signal (429): waited out and tried again when it's short, at most this many times.
RETRY_429 = 3
RETRY_WAIT_MAX_S = 5.0
NOT_ON_LIST = ("Spotify won't let JARVIS in for this account: it isn't on your Spotify app's user list. "
               "Apps like JARVIS's work only for the person who made the app and up to 5 people they add. "
               f"Open {DASHBOARD}, choose the app, then User Management, and add the name and email of "
               "the Spotify account you sign in with. Then ask again.")


def song_count(playlist: Dict[str, Any]) -> Optional[int]:
    """How many songs a playlist has. Spotify's 2026 rules moved it from `tracks` to `items`, and give it
    only for playlists the owner made or shares -- None when it isn't given."""
    for key in ("items", "tracks"):
        block = playlist.get(key)
        if isinstance(block, dict) and isinstance(block.get("total"), int):
            return block["total"]
    return None


def _wait_words(seconds: float) -> str:
    seconds = max(1, int(round(seconds)))
    if seconds < 90:
        return f"{seconds} seconds"
    minutes = round(seconds / 60)
    if minutes < 90:
        return f"{minutes} minutes"
    return f"{round(minutes / 60)} hours"


def problem(response) -> str:
    """What stopped a Spotify request, in words; "" when it worked."""
    status = response.status_code
    if status in (200, 201, 202, 204):
        return ""
    text, reason, message = "", "", ""
    try:
        text = response.text or ""
    except Exception:
        pass
    try:
        error = (response.json() or {}).get("error") or {}
        if isinstance(error, dict):
            reason, message = str(error.get("reason") or ""), str(error.get("message") or "")
        else:
            message = str(error)
    except Exception:
        pass
    said = f"{text} {message}".lower()
    if status == 403 and re.search(r"not\s+(?:be\s+)?registered|developer\.spotify\.com/dashboard|developer\s+dashboard"
                                   r"|user\s+management", said):
        return NOT_ON_LIST
    if status == 429:
        wait = _wait_words(float(response.headers.get("Retry-After") or 30))
        if reason == "QUOTA_EXCEEDED" or "quota" in said:
            return (f"Your Spotify app has used up its Spotify allowance for now, so Spotify isn't taking requests "
                    f"from it. Try again in about {wait}.")
        return f"Spotify asked JARVIS to slow down for a moment. Try again in about {wait}."
    if status == 403 or reason == "PREMIUM_REQUIRED":
        return "Spotify only lets apps control music on Premium accounts."
    if status == 404 or reason == "NO_ACTIVE_DEVICE":
        return "Spotify doesn't see a device to play on. Open the Spotify app on your phone, then ask again."
    return f"Spotify said no ({status}{': ' + reason if reason else ''})."


def from_landing_page(address: str) -> Dict[str, str]:
    """The code and state in the address Spotify sent the owner back to.

    Signing in on the phone, Spotify sends it to 127.0.0.1 -- this PC, which the
    phone can't open -- so that page fails. Its address still carries the
    one-time code; pasted into JARVIS, it finishes the sign-in."""
    from urllib.parse import parse_qs, urlparse

    query = parse_qs(urlparse((address or "").strip()).query)
    return {key: (query.get(key) or [""])[0] for key in ("code", "state", "error")}


def _short(moment: time.struct_time) -> str:
    """A local time in replies, as the clock setting says: "2:30 PM" or "14:30" (2.1.1)."""
    from ..core.util import clock_hm

    return clock_hm(moment.tm_hour, moment.tm_min)


class SpotifyError(Exception):
    pass


class NoSuchPlaylist(SpotifyError):
    """None of the owner's playlists has that name."""


class Spotify:
    def __init__(self, settings_store: Any, port: int = 8000, http: Any = None):
        self.store = settings_store
        self.redirect_uri = f"http://127.0.0.1:{int(port or 8000)}/api/spotify/callback"
        self._http = http
        self._pending: Dict[str, str] = {}          # sign-in state -> PKCE verifier
        self._access = ("", 0.0)                    # token, when it runs out
        self._held: Optional[Dict[str, Any]] = None  # Spotify's "not now" (429): until when (2.1)

    # -- settings ---------------------------------------------------------------------
    async def config(self) -> Dict[str, Any]:
        return dict(await self.store.get("spotify", {}) or {})

    async def _save(self, **changes: Any) -> None:
        config = await self.config()
        config.update(changes)
        await self.store.set("spotify", config)

    async def connected(self) -> bool:
        return bool((await self.config()).get("refresh"))

    async def set_client_id(self, client_id: str) -> None:
        client_id = (client_id or "").strip()
        if not (16 <= len(client_id) <= 64 and client_id.isalnum()):
            raise SpotifyError("That doesn't look like a Spotify Client ID: it's 32 letters and numbers, "
                               f"on your app's page at {DASHBOARD}.")
        await self._save(client_id=client_id)

    # -- signing in -------------------------------------------------------------------
    async def sign_in_link(self) -> str:
        from ..core.secrets import seal

        client_id = (await self.config()).get("client_id")
        if not client_id:
            raise SpotifyError("no client id")
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(16)
        self._pending = {state: verifier}           # only the latest link works
        # Kept (sealed) too, so the sign-in can still be finished after a restart.
        await self._save(pending={"state": state, "verifier": seal(verifier), "made": time.time()})
        return AUTH_URL + "?" + urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": self.redirect_uri,
            "code_challenge_method": "S256", "code_challenge": challenge, "state": state, "scope": SCOPES})

    async def finish(self, code: str, state: str) -> None:
        """Spotify sent the owner back with a code: trade it for tokens."""
        from ..core.secrets import unseal

        verifier = self._pending.pop(state or "", None)
        if verifier is None and state:
            kept = (await self.config()).get("pending") or {}
            if kept.get("state") == state and time.time() - float(kept.get("made") or 0) < PENDING_S:
                verifier = unseal(kept.get("verifier", ""))
        if not verifier or not code:
            raise SpotifyError("That sign-in link has expired or didn't come from JARVIS. Say “connect "
                               "Spotify” for a fresh one.")
        await self._save(pending={})
        client_id = (await self.config()).get("client_id", "")
        tokens = await self._token_request({"grant_type": "authorization_code", "code": code,
                                            "redirect_uri": self.redirect_uri, "client_id": client_id,
                                            "code_verifier": verifier})
        await self._keep(tokens)

    async def disconnect(self) -> None:
        await self._save(refresh="")
        self._access = ("", 0.0)

    # -- tokens -----------------------------------------------------------------------
    def _client(self):
        if self._http is None:
            import httpx

            self._http = httpx.AsyncClient(timeout=15.0)
        return self._http

    async def _token_request(self, form: Dict[str, str]) -> Dict[str, Any]:
        response = await self._client().post(TOKEN_URL, data=form)
        if response.status_code in (403, 429) and problem(response).startswith(("Spotify won't", "Your Spotify app",
                                                                               "Spotify asked")):
            raise SpotifyError(problem(response))
        if response.status_code != 200:
            detail = ""
            try:
                detail = response.json().get("error_description") or response.json().get("error") or ""
            except Exception:
                pass
            raise SpotifyError(f"Spotify refused the sign-in ({response.status_code}{': ' + detail if detail else ''}).")
        return response.json()

    async def _keep(self, tokens: Dict[str, Any]) -> None:
        from ..core.secrets import seal

        self._access = (tokens.get("access_token", ""), time.monotonic() + int(tokens.get("expires_in", 3600)) - 60)
        if tokens.get("refresh_token"):
            await self._save(refresh=seal(tokens["refresh_token"]))
        if tokens.get("scope"):                         # what the owner allowed (2.1.1: saving songs needs more)
            await self._save(scope=str(tokens["scope"]))

    async def _token(self) -> str:
        token, until = self._access
        if token and time.monotonic() < until:
            return token
        from ..core.secrets import unseal

        config = await self.config()
        if not config.get("refresh"):
            raise SpotifyError("Spotify isn't connected. Say “connect Spotify” to set it up.")
        tokens = await self._token_request({"grant_type": "refresh_token", "client_id": config.get("client_id", ""),
                                            "refresh_token": unseal(config["refresh"])})
        await self._keep(tokens)
        return self._access[0]

    def limited(self) -> Optional[Dict[str, Any]]:
        """While Spotify isn't taking requests from JARVIS's app (its 429, 2.1): until when, and why.
        None once that time has passed."""
        held = self._held
        if held is None or time.time() >= held["until"]:
            self._held = None
            return None
        return {**held, "wait": _wait_words(held["until"] - time.time())}

    async def restore_hold(self) -> None:
        """At start: Spotify's "not until …" from before a restart, while it still holds (2.1.1). Asking sooner
        only makes Spotify's wait longer."""
        try:
            held = (await self.config()).get(HOLD_KEY) or {}
            until = float(held.get("until") or 0)
        except (TypeError, ValueError, AttributeError):
            return
        if until > time.time():
            self._held = {"until": until, "used_up": bool(held.get("used_up")),
                          "since": float(held.get("since") or until)}

    async def _keep_hold(self) -> None:
        try:
            await self._save(**{HOLD_KEY: dict(self._held) if self._held else {}})
        except Exception:
            logger.debug("couldn't keep Spotify's wait", exc_info=True)

    def _note_limit(self, response) -> None:
        try:
            wait = max(1.0, float(response.headers.get("Retry-After") or 30))
        except ValueError:
            wait = 30.0
        try:
            used_up = ((response.json() or {}).get("error") or {}).get("reason") == "QUOTA_EXCEEDED"
        except Exception:
            used_up = False
        self._held = {"until": time.time() + wait, "used_up": used_up or "quota" in (response.text or "").lower(),
                      "since": time.time()}

    async def _api(self, method: str, path: str, **kwargs: Any):
        held = self.limited()
        if held is not None:
            # Spotify said when it would take requests again: asking sooner only extends the wait (its rules).
            raise SpotifyError(
                ("Your Spotify app has used up its Spotify allowance for now" if held["used_up"]
                 else "Spotify asked JARVIS to slow down") + f", so JARVIS isn't asking it again until "
                f"{_short(time.localtime(held['until']))} (about {held['wait']}).")
        refreshed, busy = False, 0
        while True:
            response = await self._client().request(
                method, API + path, headers={"Authorization": f"Bearer {await self._token()}"}, **kwargs)
            if response.status_code == 401 and not refreshed:
                self._access = ("", 0.0)                # expired early: once more with a fresh one
                refreshed = True
                continue
            if response.status_code == 429 and busy < RETRY_429:
                # A short "slow down" is waited out; a used-up allowance (QUOTA_EXCEEDED) isn't retried.
                try:
                    wait = float(response.headers.get("Retry-After") or 1)
                except ValueError:
                    wait = 1.0
                try:
                    used_up = ((response.json() or {}).get("error") or {}).get("reason") == "QUOTA_EXCEEDED"
                except Exception:
                    used_up = False
                if not used_up and wait <= RETRY_WAIT_MAX_S:
                    busy += 1
                    await asyncio.sleep(max(wait, 0.0))
                    continue
            if response.status_code == 429:
                self._note_limit(response)
                await self._keep_hold()
            if method != "GET" and response.status_code < 300 and re.match(r"/me/player/(?:play|pause|next|previous)\b", path):
                bus.publish("music.changed", {}, source="spotify")      # a Now playing widget asks again
            return response

    # -- music ------------------------------------------------------------------------
    async def playlists(self) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        offset = 0
        while offset < 300:
            response = await self._api("GET", f"/me/playlists?limit=50&offset={offset}")
            if response.status_code != 200:
                raise SpotifyError(problem(response) if response.status_code in (403, 429)
                                   else f"Spotify wouldn't list your playlists ({response.status_code}).")
            page = response.json()
            found += [{"name": p.get("name", ""), "uri": p.get("uri", ""), "songs": song_count(p),
                       "tracks": song_count(p)} for p in page.get("items") or [] if p]
            if not page.get("next"):
                break
            offset += 50
        return found

    async def find_playlist(self, name: str) -> Optional[Dict[str, Any]]:
        lists = await self.playlists()
        if not lists:
            return None
        wanted = (name or "").lower().strip()
        if not wanted:
            for word in ("workout", "gym", "lift", "pump", "training", "run"):
                hit = next((p for p in lists if word in p["name"].lower()), None)
                if hit:
                    return hit
            return None
        exact = next((p for p in lists if p["name"].lower() == wanted), None)
        if exact:
            return exact
        inside = [p for p in lists if wanted in p["name"].lower() or p["name"].lower() in wanted]
        if inside:
            return inside[0]
        close = difflib.get_close_matches(wanted, [p["name"].lower() for p in lists], n=1, cutoff=0.6)
        return next((p for p in lists if p["name"].lower() == close[0]), None) if close else None

    async def devices(self) -> List[Dict[str, Any]]:
        response = await self._api("GET", "/me/player/devices")
        if response.status_code in (403, 429):
            raise SpotifyError(problem(response))       # not "no device": say what really stopped it
        if response.status_code != 200:
            return []
        return response.json().get("devices") or []

    @staticmethod
    def _pick(devices: List[Dict[str, Any]], prefer: str = "phone") -> Optional[Dict[str, Any]]:
        """The phone's Spotify (at the gym), else whatever is playing, else the first."""
        phones = [d for d in devices if (d.get("type") or "").lower() == "smartphone"]
        active = [d for d in devices if d.get("is_active")]
        if prefer == "phone" and phones:
            return next((d for d in phones if d.get("is_active")), phones[0])
        return (active or phones or devices or [None])[0]

    async def play_playlist(self, name: str = "", prefer: str = "phone") -> Dict[str, Any]:
        """Raises NoSuchPlaylist when none of theirs is called that (then it may be a song or an artist)."""
        playlist = await self.find_playlist(name)
        if playlist is None:
            names = ", ".join(p["name"] for p in (await self.playlists())[:8])
            raise NoSuchPlaylist(f"I couldn't find a playlist called “{name or 'workout'}”."
                               + (f" Yours include: {names}." if names else ""))
        device = self._pick(await self.devices(), prefer)
        if device is None:
            raise SpotifyError("Spotify doesn't see a device to play on. Open the Spotify app on your phone, "
                               "then ask again.")
        response = await self._api("PUT", f"/me/player/play?device_id={device['id']}",
                                   json={"context_uri": playlist["uri"]})
        self._explain(response)
        return {"playlist": playlist["name"], "device": device.get("name", ""), "type": device.get("type", ""),
                "songs": playlist.get("songs")}

    async def control(self, action: str) -> str:
        paths = {"next": ("POST", "/me/player/next", "Skipped."), "previous": ("POST", "/me/player/previous", "Back one."),
                 "pause": ("PUT", "/me/player/pause", "Paused."), "resume": ("PUT", "/me/player/play", "Playing.")}
        if action not in paths:
            raise SpotifyError("Next, previous, pause or resume?")
        method, path, said = paths[action]
        self._explain(await self._api(method, path))
        return said

    async def playing_elsewhere(self) -> bool:
        """Music is playing through Spotify on a device that isn't this PC (the phone at the gym)."""
        try:
            response = await self._api("GET", "/me/player")
        except Exception:
            return False
        if response.status_code != 200:
            return False
        player = response.json() or {}
        return bool(player.get("is_playing")) and ((player.get("device") or {}).get("type") or "").lower() != "computer"

    # -- more music (2.1): by name, what's on, volume, shuffle -------------------------
    # Only the permissions JARVIS already asked for (SCOPES): searching needs none, and the player ones
    # are user-read-playback-state / user-modify-playback-state -- nobody signs in to Spotify again.
    async def search(self, query: str, kinds: str = "track") -> Dict[str, List[Dict[str, Any]]]:
        """Spotify's best matches, in its own order: {"track": [...], "artist": [...], "album": [...]}.

        Development Mode apps get at most 10 results a type (5 unless asked), so 5 are asked for."""
        query = " ".join((query or "").split())[:200]
        if not query:
            return {}
        response = await self._api("GET", "/search?" + urlencode({"q": query, "type": kinds, "limit": SEARCH_LIMIT}))
        if response.status_code != 200:
            raise SpotifyError(problem(response) if response.status_code in (403, 429)
                               else f"Spotify's search didn't answer ({response.status_code}).")
        page = response.json() or {}
        found: Dict[str, List[Dict[str, Any]]] = {}
        for kind in kinds.split(","):
            items = ((page.get(kind + "s") or {}).get("items") or [])
            found[kind] = [{"name": i.get("name", ""), "uri": i.get("uri", ""), "kind": kind,
                            "by": ", ".join(a.get("name", "") for a in i.get("artists") or [] if a)}
                           for i in items if i and i.get("uri")]
        return found

    @staticmethod
    def _closest(wanted: str, items: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        """Spotify's order, unless one of the first few is named exactly what was asked for."""
        if not items:
            return None
        key = re.sub(r"[^a-z0-9]+", " ", (wanted or "").lower()).strip()
        for item in items[:5]:
            if re.sub(r"[^a-z0-9]+", " ", item["name"].lower()).strip() == key:
                return item
        return items[0]

    async def play_named(self, name: str, kind: str = "", artist: str = "", prefer: str = "active") -> Dict[str, Any]:
        """Play a song, an artist or an album by name. kind: "track", "artist", "album" or "" (best guess)."""
        name, artist = " ".join((name or "").split()), " ".join((artist or "").split())
        if not name and not artist:
            raise SpotifyError("What should I play?")
        if kind == "artist" or (not name and artist):
            found = self._closest(name or artist, (await self.search(name or artist, "artist")).get("artist") or [])
        elif kind in ("track", "album"):
            query = (f'{"track" if kind == "track" else "album"}:{name} artist:{artist}' if artist else name)
            results = (await self.search(query, kind)).get(kind) or []
            if not results and artist:              # "Stand by Me" isn't "Stand" by Me: the words as said
                results = (await self.search(f"{name} by {artist}", kind)).get(kind) or []
            found = self._closest(name, results)
        else:
            results = await self.search(name, "track,artist,album")
            artists, tracks, albums = results.get("artist") or [], results.get("track") or [], results.get("album") or []
            key = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
            named = lambda items: next((i for i in items[:3]
                                        if re.sub(r"[^a-z0-9]+", " ", i["name"].lower()).strip() == key), None)
            found = named(artists) or named(tracks) or named(albums) or (tracks or artists or albums or [None])[0]
        if found is None:
            what = {"artist": "an artist", "album": "an album", "track": "a song"}.get(kind, "anything")
            raise SpotifyError(f"Spotify didn't find {what} called “{name or artist}”"
                               + (f" by {artist}" if artist and name else "") + ".")
        device = self._pick(await self.devices(), prefer)
        if device is None:
            raise SpotifyError("Spotify doesn't see a device to play on. Open the Spotify app on your phone or "
                               "PC, then ask again.")
        body = {"uris": [found["uri"]]} if found["kind"] == "track" else {"context_uri": found["uri"]}
        response = await self._api("PUT", f"/me/player/play?device_id={device['id']}", json=body)
        self._explain(response)
        return {**found, "device": device.get("name", ""), "type": device.get("type", "")}

    async def play_christmas(self, prefer: str = "active") -> Dict[str, Any]:
        """Christmas music (Christmas mode): the owner's own playlist with a Christmas word in its name, else
        Spotify's "christmas hits" playlists, else Christmas albums. Spotify keeps some of its own playlists from
        apps in Development Mode, so one it won't play is passed over for the next. Returns what played:
        {"from": "yours" | "playlist" | "album", "name", "by", "uri", "device"}."""
        device = self._pick(await self.devices(), prefer)
        if device is None:
            raise SpotifyError("Spotify doesn't see a device to play on. Open the Spotify app on your phone or "
                               "PC, then ask again.")
        choices: List[Dict[str, Any]] = []
        try:
            mine = [p for p in await self.playlists() if CHRISTMAS_WORDS.search(p["name"])]
        except SpotifyError:
            mine = []
        choices += [{"from": "yours", "name": p["name"], "by": "", "uri": p["uri"]} for p in mine[:2]]
        for query, kind in (("christmas hits", "playlist"), ("christmas", "album")):
            if len(choices) >= 6:
                break
            try:
                found = (await self.search(query, kind)).get(kind) or []
            except SpotifyError:
                found = []
            choices += [{"from": kind, "name": f["name"], "by": f.get("by", ""), "uri": f["uri"]} for f in found[:3]]
        if not choices:
            raise SpotifyError("Spotify didn't find any Christmas music for JARVIS to play.")
        said = ""
        for choice in choices:
            response = await self._api("PUT", f"/me/player/play?device_id={device['id']}",
                                       json={"context_uri": choice["uri"]})
            said = problem(response)
            if not said:
                return {**choice, "device": device.get("name", "")}
            if response.status_code not in (400, 404):
                break                                     # Premium, the allowance, the user list: the same for all
        raise SpotifyError(said or "Spotify wouldn't play any of the Christmas music it found.")

    async def queue_named(self, name: str, artist: str = "") -> Dict[str, Any]:
        """Add a song to play next, after the one that's on (POST /me/player/queue; the permission to control
        playback JARVIS already has)."""
        name, artist = " ".join((name or "").split()), " ".join((artist or "").split())
        if not name:
            raise SpotifyError("Which song should play next?")
        query = f"track:{name} artist:{artist}" if artist else name
        results = (await self.search(query, "track")).get("track") or []
        if not results and artist:
            results = (await self.search(f"{name} by {artist}", "track")).get("track") or []
        found = self._closest(name, results)
        if found is None:
            raise SpotifyError(f"Spotify didn't find a song called “{name}”" + (f" by {artist}" if artist else "") + ".")
        response = await self._api("POST", "/me/player/queue?" + urlencode({"uri": found["uri"]}))
        if response.status_code == 404:
            raise SpotifyError("Nothing is playing on Spotify, so there's no queue to add to. Play something first, "
                               "or say “play " + name + "”.")
        self._explain(response)
        return found

    async def now_playing(self) -> Optional[Dict[str, Any]]:
        """What Spotify is playing (or paused on) and where; None when nothing is."""
        response = await self._api("GET", "/me/player?additional_types=episode")
        if response.status_code == 204:
            return None
        if response.status_code != 200:
            raise SpotifyError(problem(response) or f"Spotify didn't say what's playing ({response.status_code}).")
        player = response.json() or {}
        item = player.get("item") or {}
        if not item:
            return None
        device = player.get("device") or {}
        by = ", ".join(a.get("name", "") for a in item.get("artists") or [] if a) or (item.get("show") or {}).get("name", "")
        return {"name": item.get("name", ""), "by": by, "album": (item.get("album") or {}).get("name", ""),
                "kind": item.get("type", "track"), "uri": item.get("uri", ""), "playing": bool(player.get("is_playing")),
                "context": (player.get("context") or {}).get("uri", ""),
                "device": device.get("name", ""), "volume": device.get("volume_percent"),
                "can_change_volume": device.get("supports_volume", True) is not False,
                "shuffle": bool(player.get("shuffle_state")),
                "at": int(player.get("progress_ms") or 0) // 1000, "length": int(item.get("duration_ms") or 0) // 1000}

    async def like_playing(self, on: bool = True) -> Dict[str, Any]:
        """Save what's playing to the owner's Liked Songs, or take it out of them (2.1.1): PUT / DELETE /me/library
        with its URI -- Spotify's library endpoints since February 2026 (the /me/tracks ones were removed). They
        need the user-library-modify permission, which a connection made before 2.1.1 didn't ask for."""
        scope = (await self.config()).get("scope")
        if scope is not None and LIBRARY_SCOPE not in str(scope).split():
            raise SpotifyError(NEEDS_LIBRARY)
        now = await self.now_playing()
        if now is None or not now.get("uri"):
            raise SpotifyError("Nothing is playing on Spotify, so there's no song to "
                               + ("save." if on else "take out of your Liked Songs."))
        response = await self._api("PUT" if on else "DELETE", "/me/library?" + urlencode({"uris": now["uri"]}))
        if response.status_code == 403 and re.search(r"scope", response.text or "", re.I):
            raise SpotifyError(NEEDS_LIBRARY)
        self._explain(response)
        return {**now, "liked": bool(on)}

    async def _player(self) -> Dict[str, Any]:
        response = await self._api("GET", "/me/player")
        if response.status_code == 204:
            raise SpotifyError("Nothing is playing on Spotify right now.")
        if response.status_code != 200:
            raise SpotifyError(problem(response) or f"Spotify didn't answer ({response.status_code}).")
        return response.json() or {}

    async def set_volume(self, level: Optional[int] = None, change: int = 0) -> Dict[str, Any]:
        """Volume on the device that's playing: a level 0-100, or up/down by `change`."""
        device = (await self._player()).get("device") or {}
        name = device.get("name") or "that device"
        if device.get("supports_volume") is False:
            raise SpotifyError(f"Spotify can't change the volume on {name} -- use its own buttons.")
        now = device.get("volume_percent")
        if level is None:
            level = int(now if now is not None else 50) + int(change)
        level = max(0, min(100, int(level)))
        response = await self._api("PUT", "/me/player/volume?" + urlencode(
            {"volume_percent": level, **({"device_id": device["id"]} if device.get("id") else {})}))
        if response.status_code == 403 and "VOLUME_CONTROL_DISALLOW" in (response.text or ""):
            raise SpotifyError(f"Spotify can't change the volume on {name} -- use its own buttons.")
        self._explain(response)
        return {"volume": level, "was": now, "device": name}

    async def play_uris(self, uris: List[str], prefer: str = "active") -> Dict[str, Any]:
        """Play these songs in this order (3.0: the DJ's set), on the device that's playing, else the phone."""
        uris = [u for u in uris if isinstance(u, str) and u.startswith("spotify:track:")][:100]
        if not uris:
            raise SpotifyError("There's nothing to play.")
        device = self._pick(await self.devices(), prefer)
        if device is None:
            raise SpotifyError("Spotify doesn't see a device to play on. Open the Spotify app on your phone or "
                               "PC, then ask again.")
        response = await self._api("PUT", f"/me/player/play?device_id={device['id']}", json={"uris": uris})
        self._explain(response)
        return {"device": device.get("name", ""), "type": device.get("type", ""), "count": len(uris)}

    async def set_shuffle(self, on: bool) -> Dict[str, Any]:
        device = (await self._player()).get("device") or {}
        response = await self._api("PUT", "/me/player/shuffle?" + urlencode(
            {"state": "true" if on else "false", **({"device_id": device["id"]} if device.get("id") else {})}))
        self._explain(response)
        return {"shuffle": bool(on), "device": device.get("name", "")}

    @staticmethod
    def _explain(response) -> None:
        said = problem(response)
        if said:
            raise SpotifyError(said)
