"""v3 idea 20: "This JARVIS is an older version -- want to update?" when JARVIS opens (JarvisUpdate.at_start,
/self/jarvis-update/at-start, components/UpdatePrompt.tsx)."""
from __future__ import annotations

import asyncio
from pathlib import Path

from backend.services import jarvis_update as ju

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class _Store:
    def __init__(self, values=None):
        self.values = dict(values or {})

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value):
        self.values[key] = value


def _release(version):
    tag = f"v{version}"
    return {"tag_name": tag, "draft": False, "prerelease": False, "body": "## New\n- Morning card",
            "html_url": f"https://github.com/{ju.REPO}/releases/tag/{tag}", "published_at": "2026-12-23T10:00:00Z",
            "assets": [{"name": f"JARVIS-{tag}-windows.zip", "size": 1000, "digest": "sha256:" + "a" * 64,
                        "browser_download_url": f"{ju.DOWNLOADS}{tag}/JARVIS-{tag}-windows.zip"}]}


def _service(tmp_path, latest, current="2.5.1", downloaded=False, store=None):
    asked = []

    async def fetch(url):
        asked.append(url)
        return _release(latest)

    if downloaded:
        (tmp_path / ju.MARKER).write_text('{"version": "%s"}' % current, encoding="utf-8")
    return ju.JarvisUpdate(tmp_path, store or _Store(), current=current, fetch=fetch), asked


def test_an_older_copy_is_told_and_can_update(tmp_path):
    service, asked = _service(tmp_path, "3.0.0", downloaded=True)
    shown = _run(service.at_start())
    assert shown["show"] is True and shown["latest"] == "3.0.0" and shown["current"] == "2.5.1"
    assert shown["can_install"] == "" and "Morning card" in shown["notes"] and shown["page"].endswith("/v3.0.0")
    assert asked == [ju.LATEST]


def test_a_git_copy_is_told_too_with_how_its_updated_instead(tmp_path):
    shown = _run(_service(tmp_path, "3.0.0")[0].at_start())
    assert shown["show"] is True and "git" in shown["can_install"]


def test_nothing_when_its_the_newest_or_newer(tmp_path):
    assert _run(_service(tmp_path, "2.5.1")[0].at_start())["show"] is False
    assert _run(_service(tmp_path, "2.5.0")[0].at_start())["show"] is False


def test_nothing_while_the_owner_said_not_to_tell_them(tmp_path):
    store = _Store({ju.SETTING: {"tell_me": False}})
    service, asked = _service(tmp_path, "3.0.0", store=store)
    assert _run(service.at_start())["show"] is False and asked == []      # GitHub isn't even asked


def test_opening_often_asks_github_once(tmp_path):
    service, asked = _service(tmp_path, "3.0.0")

    async def twice():
        await service.at_start()
        await service.at_start()
    _run(twice())
    assert len(asked) == 1


def test_the_route_says_nothing_when_github_cant_be_reached(monkeypatch, tmp_path):
    from backend.api import self_routes
    from backend.container import container

    async def offline(url):
        raise OSError("no network")
    service = ju.JarvisUpdate(tmp_path, _Store(), current="2.5.1", fetch=offline)
    monkeypatch.setitem(container.services, "jarvis_update", service)
    shown = _run(self_routes.jarvis_update_at_start(user={}))
    assert shown["show"] is False and "couldn't be reached" in shown["problem"]
    (tmp_path / "newer").mkdir()
    service2, _ = _service(tmp_path / "newer", "3.0.0")
    monkeypatch.setitem(container.services, "jarvis_update", service2)
    assert _run(self_routes.jarvis_update_at_start(user={}))["show"] is True


def test_the_card_asks_first_and_later_lasts_this_opening():
    card = (ROOT / "frontend" / "src" / "components" / "UpdatePrompt.tsx").read_text(encoding="utf-8")
    assert "This JARVIS is an older version" in card and "/self/jarvis-update/at-start" in card
    assert "/self/jarvis-update/install" in card                 # the same as "update JARVIS": a card asks first
    assert "sessionStorage" in card and "'jarvis.update-later'" in card
    assert "self_release.said" in card and "Okay, not now. Nothing was changed" in card
    app = (ROOT / "frontend" / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "<UpdatePrompt />" in app
