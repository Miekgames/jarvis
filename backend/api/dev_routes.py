"""Developer workspace and code-intelligence routes."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel

from .device_guard import device_may
from ..container import container
from .deps import current_user

router = APIRouter()


def _gate(permission: str, label: str) -> None:
    if not container.get("permissions").allowed(permission):
        raise HTTPException(
            status_code=403,
            detail=f"The '{label}' permission is off. Enable it in Settings -> Permissions.",
        )


async def _workspace(reference: str) -> Dict[str, Any]:
    try:
        return await container.get("code").resolve_workspace(reference)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ===========================================================================
# workspaces
# ===========================================================================
class WorkspaceRequest(BaseModel):
    path: str
    name: str = ""


@router.get("/dev", tags=["developer"])
async def dev_summary(workspace: str = "", user: Dict[str, Any] = Depends(current_user)):
    """Everything the developer panel needs, in one call."""
    _gate("dev.workspace", "Read your code")
    return await container.get("devtools").summary(workspace)


@router.get("/dev/workspaces", tags=["developer"])
async def dev_workspaces(user: Dict[str, Any] = Depends(current_user)):
    return {
        **await container.get("code").stats(),
        "permissions": {
            "read": container.get("permissions").allowed("dev.workspace"),
            "execute": container.get("permissions").allowed("dev.execute"),
            "git_write": container.get("permissions").allowed("dev.git_write"),
        },
    }


@router.post("/dev/workspaces", tags=["developer"])
async def add_workspace(payload: WorkspaceRequest,
                        user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    try:
        return await container.get("code").add_workspace(payload.path, payload.name)
    except (PermissionError, NotADirectoryError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/dev/workspaces/{workspace_id}/index", tags=["developer"])
async def index_workspace(workspace_id: str, user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    try:
        return await container.get("code").index(workspace_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.delete("/dev/workspaces/{workspace_id}", tags=["developer"])
async def remove_workspace(workspace_id: str, user: Dict[str, Any] = Depends(current_user)):
    return {"removed": await container.get("code").remove_workspace(workspace_id)}


@router.get("/dev/overview", tags=["developer"])
async def dev_overview(workspace: str = "", user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    record = await _workspace(workspace)
    return await container.get("code").overview(record["id"])


# ===========================================================================
# git
# ===========================================================================
class CommitRequest(BaseModel):
    message: str
    paths: Optional[List[str]] = None
    workspace: str = ""


@router.get("/dev/git/status", tags=["developer"])
async def git_status(workspace: str = "", user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    try:
        return await container.get("devtools").status(workspace)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/dev/git/diff", tags=["developer"])
async def git_diff(workspace: str = "", path: str = "", staged: bool = False,
                   user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    try:
        return await container.get("devtools").diff(workspace, path, staged)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.get("/dev/git/log", tags=["developer"])
async def git_log(workspace: str = "", limit: int = 20, path: str = "",
                  user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    try:
        return {"commits": await container.get("devtools").log(workspace, limit, path)}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


@router.post("/dev/git/review", tags=["developer"])
async def review_diff(workspace: str = "", staged: bool = False,
                      user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    return await container.get("devtools").review_diff(workspace, staged)


@router.post("/dev/git/commit-message", tags=["developer"])
async def commit_message(workspace: str = "", staged_only: bool = True,
                         user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    return await container.get("devtools").commit_message(workspace, staged_only)


@router.post("/dev/git/commit", tags=["developer"], dependencies=[device_may("coding")])
async def git_commit(payload: CommitRequest, user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.git_write", "Write to git")
    dev = container.get("devtools")
    if payload.paths:
        staged = await dev.stage(payload.paths, payload.workspace)
        if not staged.get("ok"):
            raise HTTPException(status_code=400, detail=staged.get("error", "Staging failed."))
    result = await dev.commit(payload.message, payload.workspace)
    if not result.get("ok"):
        raise HTTPException(status_code=400,
                            detail=result.get("error") or result.get("message"))
    return result


# ===========================================================================
# tests, builds, CI
# ===========================================================================
@router.post("/dev/tests", tags=["developer"], dependencies=[device_may("coding")])
async def run_tests(workspace: str = "", pattern: str = "", analyse: bool = False,
                    user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.execute", "Run builds and tests")
    dev = container.get("devtools")
    return await (dev.analyse_failures(workspace) if analyse
                  else dev.run_tests(workspace, pattern))


@router.post("/dev/build", tags=["developer"], dependencies=[device_may("coding")])
async def run_build(workspace: str = "", user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.execute", "Run builds and tests")
    return await container.get("devtools").run_build(workspace)


@router.get("/dev/ci", tags=["developer"])
async def ci_status(repo: str, user: Dict[str, Any] = Depends(current_user)):
    return await container.get("devtools").ci_status(repo)


@router.get("/dev/timeline", tags=["developer"])
async def dev_timeline(workspace: str = "", hours: int = 72,
                       user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    return {"events": await container.get("devtools").timeline(workspace, hours)}


class DebugRequest(BaseModel):
    problem: str
    workspace: str = ""


@router.post("/dev/debug-plan", tags=["developer"])
async def debug_plan(payload: DebugRequest, user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    try:
        return await container.get("devtools").debug_plan(payload.problem, payload.workspace)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


# ===========================================================================
# code intelligence
# ===========================================================================
@router.get("/code/find", tags=["developer"])
async def code_find(name: str, mode: str = "definition", workspace: str = "",
                    user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    code = container.get("code")
    record = await _workspace(workspace)
    if mode == "references":
        return {"references": await code.find_references(name, record["id"])}
    return {"symbols": await code.find_symbol(name, record["id"])}


@router.get("/code/outline", tags=["developer"])
async def code_outline(path: str, workspace: str = "",
                       user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    record = await _workspace(workspace)
    try:
        return await container.get("code").outline(path, record["id"])
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))


class AskRequest(BaseModel):
    question: str
    workspace: str = ""


@router.post("/code/ask", tags=["developer"])
async def code_ask(payload: AskRequest, user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    record = await _workspace(payload.workspace)
    return await container.get("code").ask_about_codebase(payload.question, record["id"])


class ErrorRequest(BaseModel):
    error: str
    workspace: str = ""


@router.post("/code/explain-error", tags=["developer"])
async def code_explain_error(payload: ErrorRequest,
                             user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    record = await _workspace(payload.workspace)
    return await container.get("code").explain_error(payload.error, record["id"])


class ReviewRequest(BaseModel):
    path: str
    focus: str = "bugs"
    workspace: str = ""


@router.post("/code/review", tags=["developer"])
async def code_review(payload: ReviewRequest, user: Dict[str, Any] = Depends(current_user)):
    _gate("dev.workspace", "Read your code")
    record = await _workspace(payload.workspace)
    try:
        return await container.get("code").review_file(payload.path, record["id"], payload.focus)
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ===========================================================================
# GitHub token: added by the owner, at the PC, kept sealed
# ===========================================================================
class GitHubTokenRequest(BaseModel):
    token: str


def _github():
    registry = container.get("integrations")
    github = registry.get("github") if registry is not None else None
    if github is None:
        raise HTTPException(status_code=503, detail="The GitHub connector isn't available.")
    return registry, github


@router.get("/dev/github", tags=["developer"])
async def github_token_status(request: Request, user: Dict[str, Any] = Depends(current_user)):
    """Whether JARVIS has a GitHub token and whose -- never the token itself."""
    from .security_routes import at_the_pc

    registry, github = _github()
    status = registry.status_of("github")
    return {"source": github.token_source(), "connected": registry.is_connected("github"),
            "account": status.get("account", ""), "message": status.get("message", ""),
            "at_the_pc": at_the_pc(request)}


@router.post("/dev/github/token", tags=["developer"])
async def github_token_save(payload: GitHubTokenRequest, request: Request,
                            user: Dict[str, Any] = Depends(current_user)):
    from .security_routes import at_the_pc

    if not at_the_pc(request):
        raise HTTPException(status_code=403, detail="A GitHub token can only be added at the PC itself.")
    registry, github = _github()
    if github.token_source() == "env":
        raise HTTPException(status_code=409, detail="GITHUB_TOKEN is set in .env, which wins. Change it there.")
    try:
        saved = await github.save_token(payload.token)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Couldn't check it with GitHub: {type(exc).__name__}")
    await registry.refresh("github")
    audit = container.get("audit")
    if audit is not None:
        await audit.record("github.token_saved", subject=saved.get("login", ""),
                           detail={"scopes": saved.get("scopes"), "fine_grained": saved.get("fine_grained")},
                           ip=request.client.host if request.client else "")
    return saved


@router.delete("/dev/github/token", tags=["developer"])
async def github_token_remove(request: Request, user: Dict[str, Any] = Depends(current_user)):
    """Taking access away works from anywhere, at once."""
    registry, github = _github()
    removed = await github.forget()
    await registry.refresh("github")
    audit = container.get("audit")
    if audit is not None:
        await audit.record("github.token_removed", detail={"removed": removed},
                           ip=request.client.host if request.client else "")
    return {"removed": removed, "source": github.token_source()}


# ===========================================================================
# the owner's apps: what's really there (stage 7)
# ===========================================================================
@router.get("/dev/projects", tags=["developer"])
async def dev_projects(user: Dict[str, Any] = Depends(current_user)):
    """Each project JARVIS knows, with its snapshots, its packaged .exe, whether it's installable and where
    it was published -- read from the files and git, never from memory."""
    from pathlib import Path

    from ..ai.tools.dev_tools import known_projects
    from ..intelligence.devtools import discover
    from ..services.packaging import python_entry
    from ..services.pages import Pages, site_root

    orchestrator = container.get("orchestrator")
    snapshots = container.get("snapshots")
    if orchestrator is None:
        raise HTTPException(status_code=503, detail="JARVIS isn't ready yet.")
    out = []
    for project in (await known_projects(orchestrator.registry.context))[:20]:
        folder = Path(project["folder"])
        listing = await snapshots.list(folder, limit=50) if snapshots is not None else []
        exes = sorted((folder / "release").glob("*.exe"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if (folder / "release").is_dir() else []
        static = folder / "public" if (folder / "public" / "sw.js").is_file() else folder
        found = discover(folder)
        out.append({
            "name": project["name"], "folder": str(folder), "short": folder.name,
            "kind": "web" if site_root(folder) is not None else ("python" if python_entry(folder) else "other"),
            "checks": "tests" if found.get("test") else ("build" if found.get("build") else ""),
            "snapshots": len(listing),
            "latest_snapshot": ({k: listing[0][k] for k in ("number", "label", "when")} if listing else None),
            "exe": ({"name": exes[0].name, "path": str(exes[0]), "size_mb": round(exes[0].stat().st_size / 1048576, 1)}
                    if exes else None),
            "installable": (static / "sw.js").is_file() and any((static / n).is_file() for n in
                                                                 ("manifest.webmanifest", "manifest.json")),
            "published": Pages.record(folder) or None,
        })
    return {"projects": out}
