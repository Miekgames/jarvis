"""The API hub: any web service the owner adds, usable by asking.

Add one in the API hub panel -- a name, its address, how it wants its key
(a bearer token, a header, or a query parameter) and the key itself -- and
JARVIS can call it: "ask my Home Lab API for /status", "get today's forecast
from Pirate Weather", "post a note to my Notion API" (writes ask first).

Kept honest and safe:

  * Keys are entered in the panel only (never in chat, where they'd sit in
    the conversation), sealed with Windows DPAPI, and never shown again or
    sent to the AI model: the request is built here and only the response
    goes back.
  * Reading (GET) just happens; anything else -- POST, PUT, PATCH, DELETE --
    asks the owner first, showing exactly what will be sent.
  * Only the API's own address is ever called: a path can't point elsewhere.
  * Responses are size-limited and screened like any other tool result.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlsplit

from ..core import secrets
from ..core.util import now_iso, truncate

logger = logging.getLogger("jarvis.api_hub")

AUTH_KINDS = ("none", "bearer", "header", "query")
MAX_RESPONSE = 200_000
_NAME = re.compile(r"^[\w .'-]{2,40}$")


def safe_url(base: str, path: str) -> str:
    """The base address joined with a path -- never somewhere else."""
    base = base.rstrip("/") + "/"
    path = (path or "").strip()
    if re.match(r"^[a-z][a-z0-9+.-]*:", path, re.I) or path.startswith("//"):
        raise ValueError("Give a path on the API (like /status), not a different address.")
    url = urljoin(base, path.lstrip("/"))
    a, b = urlsplit(base), urlsplit(url)
    if (a.scheme, a.netloc) != (b.scheme, b.netloc) or not b.path.startswith(a.path):
        raise ValueError("That path leads outside the API's address.")
    return url


class ApiHub:
    def __init__(self, data_dir: Path, audit=None):
        self.path = Path(data_dir) / "apis.json"
        self.audit = audit

    # -- the list --------------------------------------------------------
    def _load(self) -> List[Dict[str, Any]]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("apis", [])
        except (OSError, ValueError):
            return []

    def _save(self, apis: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"apis": apis}, indent=2), encoding="utf-8")

    def public(self, api: Dict[str, Any]) -> Dict[str, Any]:
        """What may be shown: everything but the key."""
        return {k: v for k, v in api.items() if k != "secret"} | {"has_key": bool(api.get("secret"))}

    def all(self) -> List[Dict[str, Any]]:
        return [self.public(a) for a in self._load()]

    def get(self, name: str) -> Optional[Dict[str, Any]]:
        from ..services.checklists import _best

        apis = self._load()
        wanted = " ".join((name or "").lower().split())
        wanted = re.sub(r"^(?:my|the)\s+|\s+api$", "", wanted)
        return _best(apis, wanted, lambda a: a["name"], partial_both_ways=True)

    def add(self, name: str, base_url: str, auth: str = "none", key: str = "", key_name: str = "",
            description: str = "", replace: bool = False) -> Dict[str, Any]:
        name = " ".join((name or "").split())
        if not _NAME.match(name):
            raise ValueError("Give the API a short name (letters, numbers, spaces).")
        parts = urlsplit((base_url or "").strip())
        if parts.scheme not in ("https", "http") or not parts.netloc:
            raise ValueError("The address should start with https://")
        if parts.scheme == "http" and key and parts.hostname not in ("localhost", "127.0.0.1") \
                and not (parts.hostname or "").endswith((".local", ".lan")):
            raise ValueError("A key would travel unencrypted over http://. Use the https:// address.")
        auth = auth if auth in AUTH_KINDS else "none"
        if auth != "none" and not key and not replace:
            raise ValueError("That kind of sign-in needs a key.")
        if auth in ("header", "query") and not key_name:
            raise ValueError("Say what the header or query parameter is called (e.g. X-API-Key).")
        apis = self._load()
        existing = next((a for a in apis if a["name"].lower() == name.lower()), None)
        if existing and not replace:
            raise ValueError(f"There's already an API called {name}.")
        record = {"name": name, "base_url": base_url.strip().rstrip("/"), "auth": auth,
                  "key_name": key_name.strip(), "description": description.strip()[:300],
                  "secret": secrets.seal(key) if key else (existing or {}).get("secret", ""),
                  "added_at": (existing or {}).get("added_at") or now_iso()}
        apis = [a for a in apis if a is not existing] + [record]
        self._save(apis)
        return self.public(record)

    def remove(self, name: str) -> bool:
        apis = self._load()
        kept = [a for a in apis if a["name"].lower() != (name or "").lower()]
        self._save(kept)
        return len(kept) != len(apis)

    # -- calling ---------------------------------------------------------
    def build(self, api: Dict[str, Any], path: str, method: str = "GET",
              params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The request, key included (never returned to the model)."""
        url = safe_url(api["base_url"], path)
        headers = {"Accept": "application/json, text/plain;q=0.9, */*;q=0.5", "User-Agent": "JARVIS-API-hub"}
        query = dict(params or {})
        key = secrets.unseal(api["secret"]) if api.get("secret") else ""
        if api["auth"] == "bearer" and key:
            headers["Authorization"] = f"Bearer {key}"
        elif api["auth"] == "header" and key:
            headers[api["key_name"]] = key
        elif api["auth"] == "query" and key:
            query[api["key_name"]] = key
        return {"method": method.upper(), "url": url, "headers": headers, "params": query}

    async def call(self, name: str, path: str = "/", method: str = "GET",
                   params: Optional[Dict[str, Any]] = None, body: Any = None) -> Dict[str, Any]:
        import httpx

        api = self.get(name)
        if api is None:
            raise LookupError(f"There's no API called {name} in the hub.")
        method = (method or "GET").upper()
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            raise ValueError(f"{method} isn't a method I'll send.")
        request = self.build(api, path, method, params)
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            response = await client.request(request["method"], request["url"], headers=request["headers"],
                                            params=request["params"],
                                            json=body if body not in (None, "") and not isinstance(body, str) else None,
                                            content=body if isinstance(body, str) and body else None)
        text = response.text[:MAX_RESPONSE]
        try:
            data: Any = response.json()
        except ValueError:
            data = None
        if self.audit is not None:
            try:
                await self.audit.record("api.call", subject=f"{api['name']} {method} {path}",
                                        detail={"status": response.status_code})
            except Exception:
                pass
        return {"api": api["name"], "method": method, "path": path, "status": response.status_code,
                "ok": response.is_success, "json": data, "text": "" if data is not None else truncate(text, 20000)}


def short(result: Dict[str, Any], limit: int = 3500) -> str:
    """A response, readable."""
    head = f"{result['api']} {result['method']} {result['path']} → {result['status']}"
    if result.get("json") is not None:
        body = json.dumps(result["json"], indent=1, ensure_ascii=False)
    else:
        body = result.get("text") or ""
    return f"{head}\n```\n{truncate(body, limit)}\n```"
