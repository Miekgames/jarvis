"""The AI app connector (3.0): an MCP server (Streamable HTTP, JSON answers) behind the connector door, with OAuth.

    /.well-known/oauth-protected-resource      where to sign in (RFC 9728)
    /.well-known/oauth-authorization-server    how (RFC 8414): PKCE S256, public clients
    /register                                  an AI app introduces itself (RFC 7591)
    /authorize                                 a page that waits while JARVIS asks the owner on their own screens
    /authorize/status                          what the owner said (the page asks every 2 seconds)
    /token                                     the code (with its PKCE verifier) or a refresh token -> tokens
    /mcp                                       initialize, tools/list, tools/call, ping -- with a token only

Nothing here trusts where a request comes from: everything through a public link looks local. The owner's yes, on
their screens, is the only way in; services/ai_apps.py keeps the rest.
"""
from __future__ import annotations

import html
import json
import logging
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

logger = logging.getLogger("jarvis.online.connector")

VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
# What an AI app is told when it connects. Claude Duet checks in on its own every so often: these are the plain
# questions JARVIS answers straight away, without its model guessing (3.0, idea 9).
INSTRUCTIONS = ("JARVIS is the owner's personal assistant. Use ask_jarvis to talk to it. To check in on the owner's "
                "day, ask it \"what's on my plate?\", \"what's on my calendar today?\" or \"what's due this week?\".")
CHECK_INS = ("what's on my plate?", "what's on my calendar today?", "what's due this week?")
ASK_TOOL = {
    "name": "ask_jarvis",
    "description": ("Say something to JARVIS, the owner's personal assistant on their PC, and get its answer. It can "
                    "look things up and do things on the PC; anything risky asks the owner first. Your message is "
                    "marked as coming from you, an AI app."),
    "inputSchema": {"type": "object", "properties": {"message": {"type": "string", "description": "what to say"}},
                    "required": ["message"]},
}
_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>JARVIS</title><style>body{{font:16px system-ui,sans-serif;background:#05080d;color:#cfe8ff;display:grid;
place-items:center;min-height:100vh;margin:0}}main{{max-width:28rem;padding:2rem;text-align:center}}
p{{color:#8fb3d1}}</style></head><body><main><h1>JARVIS</h1><p id="s">{text}</p></main>{script}</body></html>"""
_POLL = """<script>const id={ask};async function look(){{try{{const r=await fetch('authorize/status?id='+
encodeURIComponent(id));const d=await r.json();if(d.go){{location.replace(d.go);return}}if(d.said){{
document.getElementById('s').textContent=d.said;return}}}}catch(e){{}}setTimeout(look,2000)}}look()</script>"""


async def _base(request: Request, apps) -> str:
    """The public address (what Tailscale gave the link), else the address the request was made to."""
    online = apps.services.get("online")
    saved = ""
    if online is not None:
        try:
            saved = str((await online.saved()).get("url") or "")
        except Exception:
            saved = ""
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or "localhost"
    return (saved or f"https://{host}").rstrip("/")


async def _form(request: Request) -> Dict[str, str]:
    raw = (await request.body())[:20_000].decode("utf-8", errors="replace")
    if "json" in (request.headers.get("content-type") or ""):
        try:
            data = json.loads(raw or "{}")
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except ValueError:
            return {}
    return {k: v[0] for k, v in parse_qs(raw).items() if v}


def _page(text: str, script: str = "", status: int = 200) -> HTMLResponse:
    return HTMLResponse(_PAGE.format(text=html.escape(text), script=script), status_code=status, headers={
        "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                   "connect-src 'self'; frame-ancestors 'none'",
        "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})


def _rpc(id_: Any, result: Any = None, error: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    body: Dict[str, Any] = {"jsonrpc": "2.0", "id": id_}
    body.update({"error": error} if error is not None else {"result": result})
    return body


def attach(app: FastAPI, apps: Any) -> None:
    """Put the connector behind the door."""

    @app.get("/.well-known/oauth-protected-resource")
    @app.get("/.well-known/oauth-protected-resource/mcp")
    async def resource(request: Request):
        base = await _base(request, apps)
        return {"resource": base + "/mcp", "authorization_servers": [base], "bearer_methods_supported": ["header"]}

    @app.get("/.well-known/oauth-authorization-server")
    async def server(request: Request):
        base = await _base(request, apps)
        return {"issuer": base, "authorization_endpoint": base + "/authorize", "token_endpoint": base + "/token",
                "registration_endpoint": base + "/register", "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["none"]}

    @app.post("/register")
    async def register(request: Request):
        try:
            body = json.loads((await request.body())[:20_000] or b"{}")
        except ValueError:
            body = {}
        made, problem = await apps.register(str(body.get("client_name") or ""), body.get("redirect_uris") or [])
        if made is None:
            return JSONResponse({"error": "invalid_client_metadata", "error_description": problem}, status_code=400)
        return JSONResponse(made, status_code=201)

    @app.get("/authorize")
    async def authorize(request: Request):
        q = request.query_params
        if q.get("response_type") != "code" or q.get("code_challenge_method") != "S256" or not q.get("code_challenge"):
            return _page("This sign-in request isn't one JARVIS accepts (it needs a code with PKCE S256).", status=400)
        ask_id, problem = await apps.ask_owner(q.get("client_id", ""), q.get("redirect_uri", ""),
                                               q.get("code_challenge", ""), q.get("state", ""))
        if problem:
            return _page(problem, status=400)
        return _page("JARVIS is asking its owner, on their own screens, whether this AI app may connect. "
                     "Waiting for their answer…", _POLL.format(ask=json.dumps(ask_id)))

    @app.get("/authorize/status")
    async def status(id: str = ""):
        ask = apps.asks.get(id)
        if ask is None:
            return {"said": "This sign-in has expired. Start again from the AI app."}
        if ask["status"] == "refused":
            apps.asks.pop(id, None)
            return {"said": "The owner said no (or didn't answer), so this AI app isn't connected."}
        if ask["status"] == "allowed":
            apps.asks.pop(id, None)
            joiner = "&" if "?" in ask["redirect_uri"] else "?"
            return {"go": ask["redirect_uri"] + joiner + urlencode({"code": ask["code"], "state": ask["state"]})}
        return {"waiting": True}

    @app.post("/token")
    async def token(request: Request):
        form = await _form(request)
        grant = form.get("grant_type", "")
        if grant == "authorization_code":
            made, problem = await apps.exchange(form.get("client_id", ""), form.get("code", ""),
                                                form.get("code_verifier", ""), form.get("redirect_uri", ""))
        elif grant == "refresh_token":
            made, problem = await apps.refresh(form.get("client_id", ""), form.get("refresh_token", ""))
        else:
            made, problem = None, "unsupported_grant_type"
        if made is None:
            return JSONResponse({"error": problem}, status_code=400, headers={"Cache-Control": "no-store"})
        return JSONResponse(made, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})

    @app.get("/mcp")
    async def mcp_get():
        return Response(status_code=405, headers={"Allow": "POST"})

    @app.post("/mcp")
    async def mcp(request: Request):
        base = await _base(request, apps)
        auth = request.headers.get("authorization") or ""
        found = await apps.who(auth[7:].strip() if auth.lower().startswith("bearer ") else "")
        if found is None:
            return JSONResponse({"error": "invalid_token"}, status_code=401, headers={
                "WWW-Authenticate": f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"'})
        client_id, client = found
        try:
            message = json.loads((await request.body())[:200_000] or b"null")
        except ValueError:
            return JSONResponse(_rpc(None, error={"code": -32700, "message": "Parse error"}), status_code=400)
        if isinstance(message, list):
            answers = [a for a in [await _one(apps, client_id, client, m) for m in message[:20]] if a is not None]
            return JSONResponse(answers) if answers else Response(status_code=202)
        answer = await _one(apps, client_id, client, message)
        return JSONResponse(answer) if answer is not None else Response(status_code=202)


async def _one(apps: Any, client_id: str, client: Dict[str, Any], message: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or "method" not in message:
        return _rpc(message.get("id") if isinstance(message, dict) else None,
                    error={"code": -32600, "message": "Invalid Request"})
    method, id_ = str(message["method"]), message.get("id")
    params = message.get("params") or {}
    if "id" not in message:                                   # a notification: nothing to answer
        return None
    if method == "initialize":
        asked = str(params.get("protocolVersion") or "")
        return _rpc(id_, {"protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                          "capabilities": {"tools": {"listChanged": False}},
                          "serverInfo": {"name": "JARVIS", "version": "3.0"},
                          "instructions": INSTRUCTIONS})
    if method == "ping":
        return _rpc(id_, {})
    if not apps.allowed():
        return _rpc(id_, error={"code": -32001, "message": "The AI app connector is off in JARVIS's Permissions."})
    if method == "tools/list":
        return _rpc(id_, {"tools": await tools_for(apps)})
    if method == "tools/call":
        name = str(params.get("name") or "")
        arguments = params.get("arguments") or {}
        if not isinstance(arguments, dict):
            arguments = {}
        text, ok = await call(apps, client_id, client, name, arguments)
        await apps.used(client_id, name, ok)
        return _rpc(id_, {"content": [{"type": "text", "text": text}], "isError": not ok})
    return _rpc(id_, error={"code": -32601, "message": "Method not found"})


def direct_tools(apps: Any) -> List[Any]:
    """JARVIS's own tools an AI app may call itself, when the owner allows it: low-risk only, never one whose risk
    depends on what's asked, never another connector's tools."""
    from ..core.permissions import Risk

    registry = apps.services.get("registry")
    if registry is None:
        return []
    names = [s["name"] for s in registry.schemas()]
    found = []
    for name in names:
        tool = registry.get(name)
        if tool is None or tool.risk != Risk.LOW or tool.risk_for is not None or name.startswith("mcp_") \
                or name in ("ask_jarvis",):
            continue
        found.append(tool)
    return found


async def tools_for(apps: Any) -> List[Dict[str, Any]]:
    listed = [ASK_TOOL]
    if (await apps._state()).get("direct_tools"):
        for tool in direct_tools(apps):
            listed.append({"name": tool.name, "description": tool.description[:500],
                           "inputSchema": tool.input_schema or {"type": "object", "properties": {}}})
    return listed


async def call(apps: Any, client_id: str, client: Dict[str, Any], name: str, arguments: Dict[str, Any]):
    """Run it as a device away from the PC, named for the AI app: every limit on devices applies."""
    from ..security import context as security_context

    who = f"{client.get('name') or 'An AI app'} (AI app)"
    security_context.set_origin(local=False, device=f"connector:{client_id}",
                                authorized={"id": f"connector:{client_id}", "name": who})
    conversation = f"conv_app_{client_id}"[:60]          # its own conversation, never the owner's
    if name == "ask_jarvis":
        said = " ".join(str(arguments.get("message") or "").split())[:4000]
        if not said:
            return "Say something for JARVIS.", False
        orchestrator = apps.services.get("orchestrator")
        if orchestrator is None:
            return "JARVIS's brain isn't running.", False
        final, problem = "", ""
        try:
            async for event in orchestrator.chat(f"[{who}] {said}", conversation_id=conversation, source="connector",
                                                 stream=False):
                if event.get("type") == "final":
                    final = str(event.get("text") or "")
                elif event.get("type") == "error":
                    problem = str(event.get("message") or event.get("text") or "")
        except Exception as exc:
            logger.exception("ask_jarvis failed")
            problem = str(exc)[:200]
        return (final, True) if final else (problem or "JARVIS didn't answer.", False)
    if not (await apps._state()).get("direct_tools") or name not in {t.name for t in direct_tools(apps)}:
        return f"JARVIS doesn't offer “{name}” to AI apps.", False
    registry = apps.services.get("registry")
    result = await registry.dispatch(name, arguments, conversation_id=conversation)
    return (result.message or ("Done." if result.ok else "That didn't work.")), bool(result.ok)


__all__ = ["attach", "tools_for", "call", "direct_tools", "ASK_TOOL", "CHECK_INS", "INSTRUCTIONS", "VERSIONS"]
