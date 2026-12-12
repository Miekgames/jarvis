"""A screen that broke on the phone is written to the log (ErrorBoundary.tsx -> /api/client-error)."""
from __future__ import annotations

import logging


def make_client():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import core_routes
    from backend.api.deps import current_user

    core_routes._client_errors.clear()
    app = FastAPI()
    app.include_router(core_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    return TestClient(app)


def test_a_broken_screen_is_logged_once_a_minute(caplog):
    client = make_client()
    report = {"where": "The map", "message": "Failed to fetch dynamically imported module: /assets/NavMap-x.js",
              "stack": "TypeError: Failed\n    at Lazy\n    at Suspense\n", "page": "index-abc.js"}
    with caplog.at_level(logging.WARNING, logger="jarvis.client"):
        assert client.post("/api/client-error", json=report).json() == {"ok": True}
        assert client.post("/api/client-error", json=report).json() == {"ok": True}
        client.post("/api/client-error", json={**report, "where": "Remote control"})
    lines = [r.getMessage() for r in caplog.records if r.name == "jarvis.client"]
    assert len(lines) == 2, "the same error twice in a minute is one line"
    assert lines[0].startswith("a screen broke: The map: Failed to fetch dynamically imported module")
    assert "(page index-abc.js" in lines[0] and "at Lazy | at Suspense" in lines[0]
    assert lines[1].startswith("a screen broke: Remote control:")


def test_one_line_whatever_is_sent(caplog):
    client = make_client()
    with caplog.at_level(logging.WARNING, logger="jarvis.client"):
        client.post("/api/client-error", json={"where": "X\nforged line", "message": "boom\r\nWARNING fake"})
    line = [r.getMessage() for r in caplog.records if r.name == "jarvis.client"][0]
    assert "\n" not in line and "\r" not in line and "X forged line: boom WARNING fake" in line


def test_it_needs_a_signed_in_screen():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api import core_routes

    app = FastAPI()
    app.include_router(core_routes.router, prefix="/api")
    assert TestClient(app).post("/api/client-error", json={"where": "x"}).status_code in (401, 403, 503), "refused"
