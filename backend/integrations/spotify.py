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
"""
from __future__ import annotations

import base64
import difflib
import hashlib
import logging
import secrets
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode

logger = logging.getLogger("jarvis.spotify")

AUTH_URL = "https://accounts.spotify.com/authorize"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API = "https://api.spotify.com/v1"
SCOPES = "user-read-playback-state user-modify-playback-state playlist-read-private playlist-read-collaborative"
DASHBOARD = "https://developer.spotify.com/dashboard"
# How long a sign-in link stays good.
PENDING_S = 30 * 60


def from_landing_page(address: str) -> Dict[str, str]:
    """The code and state in the address Spotify sent the owner back to.

    Signing in on the phone, Spotify sends it to 127.0.0.1 -- this PC, which the
    phone can't open -- so that page fails. Its address still carries the
    one-time code; pasted into JARVIS, it finishes the sign-in."""
    from urllib.parse import parse_qs, urlparse

    query = parse_qs(urlparse((address or "").strip()).query)
    return {key: (query.get(key) or [""])[0] for key in ("code", "state", "error")}


class SpotifyError(Exception):
    pass


class Spotify:
    def __init__(self, settings_store: Any, port: int = 8000, http: Any = None):
        self.store = settings_store
        self.redirect_uri = f"http://127.0.0.1:{int(port or 8000)}/api/spotify/callback"
        self._http = http
        self._pending: Dict[str, str] = {}          # sign-in state -> PKCE verifier
        self._access = ("", 0.0)                    # token, when it runs out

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

    async def _api(self, method: str, path: str, **kwargs: Any):
        for attempt in (1, 2):
            response = await self._client().request(
                method, API + path, headers={"Authorization": f"Bearer {await self._token()}"}, **kwargs)
            if response.status_code == 401 and attempt == 1:
                self._access = ("", 0.0)                # expired early: once more with a fresh one
                continue
            return response
        return response

    # -- music ------------------------------------------------------------------------
    async def playlists(self) -> List[Dict[str, Any]]:
        found: List[Dict[str, Any]] = []
        offset = 0
        while offset < 300:
            response = await self._api("GET", f"/me/playlists?limit=50&offset={offset}")
            if response.status_code != 200:
                raise SpotifyError(f"Spotify wouldn't list your playlists ({response.status_code}).")
            page = response.json()
            found += [{"name": p.get("name", ""), "uri": p.get("uri", ""),
                       "tracks": (p.get("tracks") or {}).get("total")} for p in page.get("items") or [] if p]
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
        playlist = await self.find_playlist(name)
        if playlist is None:
            names = ", ".join(p["name"] for p in (await self.playlists())[:8])
            raise SpotifyError(f"I couldn't find a playlist called “{name or 'workout'}”."
                               + (f" Yours include: {names}." if names else ""))
        device = self._pick(await self.devices(), prefer)
        if device is None:
            raise SpotifyError("Spotify doesn't see a device to play on. Open the Spotify app on your phone, "
                               "then ask again.")
        response = await self._api("PUT", f"/me/player/play?device_id={device['id']}",
                                   json={"context_uri": playlist["uri"]})
        self._explain(response)
        return {"playlist": playlist["name"], "device": device.get("name", ""), "type": device.get("type", "")}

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

    @staticmethod
    def _explain(response) -> None:
        if response.status_code in (200, 202, 204):
            return
        reason = ""
        try:
            reason = ((response.json() or {}).get("error") or {}).get("reason", "")
        except Exception:
            pass
        if response.status_code == 403 or reason == "PREMIUM_REQUIRED":
            raise SpotifyError("Spotify only lets apps control music on Premium accounts.")
        if response.status_code == 404 or reason == "NO_ACTIVE_DEVICE":
            raise SpotifyError("Spotify doesn't see a device to play on. Open the Spotify app on your phone, "
                               "then ask again.")
        raise SpotifyError(f"Spotify said no ({response.status_code}{': ' + reason if reason else ''}).")
