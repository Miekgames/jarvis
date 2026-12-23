"""MCP plug-ins: add, list, switch on and off, trust, remove."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..container import container
from .deps import current_user

router = APIRouter()


def _manager():
    manager = container.get("mcp")
    if manager is None:
        raise HTTPException(status_code=503, detail="Plug-ins are not available.")
    return manager


class NewServer(BaseModel):
    name: str
    command: str = ""
    args: List[str] = []
    env: Dict[str, str] = {}
    url: str = ""
    token: str = ""


class Paste(BaseModel):
    text: str


class Change(BaseModel):
    enabled: Optional[bool] = None
    trusted: Optional[bool] = None


@router.get("/mcp", tags=["plugins"])
async def list_servers(user: Dict[str, Any] = Depends(current_user)):
    return {"servers": _manager().status()}


@router.post("/mcp", tags=["plugins"])
async def add_server(payload: NewServer, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _manager().add(payload.name, payload.dict())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/mcp/import", tags=["plugins"])
async def import_servers(payload: Paste, user: Dict[str, Any] = Depends(current_user)):
    """Paste the JSON a server's README gives (Claude Desktop format works)."""
    try:
        return {"servers": await _manager().import_text(payload.text)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.patch("/mcp/{name}", tags=["plugins"])
async def change_server(name: str, payload: Change,
                        user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _manager().update(name, payload.enabled, payload.trusted)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No plug-in called '{name}'.")


@router.post("/mcp/{name}/reconnect", tags=["plugins"])
async def reconnect_server(name: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _manager().connect(name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No plug-in called '{name}'.")


# ---------------------------------------------------------------------------
# Plugins (3.0): folders in the data folder's plugins folder, each off until looked at.
# ---------------------------------------------------------------------------
def _plugins():
    plugins = container.get("plugins")
    if plugins is None:
        raise HTTPException(status_code=503, detail="Plugins are not available.")
    return plugins


class TurnOn(BaseModel):
    fingerprint: str = ""            # what the owner looked at: refused if it has changed since


class Asking(BaseModel):
    ask: bool


class NewPlugin(BaseModel):
    name: str
    title: str = ""


@router.get("/plugin-folders", tags=["plugins"])
async def list_plugin_folders(user: Dict[str, Any] = Depends(current_user)):
    from ..services.plugins import EXAMPLES

    plugins = _plugins()
    await plugins.check()
    return {"folder": str(plugins.root), "plugins": plugins.scan(),
            "examples": sorted(p.name for p in EXAMPLES.iterdir() if p.is_dir())}


@router.post("/plugin-folders/{name}/on", tags=["plugins"])
async def plugin_folder_on(name: str, payload: TurnOn, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _plugins().turn_on(name, payload.fingerprint)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No plugin called '{name}'.")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.post("/plugin-folders/{name}/off", tags=["plugins"])
async def plugin_folder_off(name: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _plugins().turn_off(name)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No plugin called '{name}'.")


@router.patch("/plugin-folders/{name}", tags=["plugins"])
async def plugin_folder_asking(name: str, payload: Asking, user: Dict[str, Any] = Depends(current_user)):
    try:
        return await _plugins().set_ask(name, payload.ask)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No plugin called '{name}'.")


@router.post("/plugin-folders/new", tags=["plugins"])
async def plugin_folder_new(payload: NewPlugin, user: Dict[str, Any] = Depends(current_user)):
    try:
        return _plugins().make(payload.name, payload.title)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/plugin-folders/examples/{example}", tags=["plugins"])
async def plugin_folder_example(example: str, user: Dict[str, Any] = Depends(current_user)):
    try:
        return _plugins().add_example(example)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No example called '{example}'.")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@router.delete("/mcp/{name}", tags=["plugins"])
async def remove_server(name: str, user: Dict[str, Any] = Depends(current_user)):
    if not await _manager().remove(name):
        raise HTTPException(status_code=404, detail=f"No plug-in called '{name}'.")
    return {"removed": name}
