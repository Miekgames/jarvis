"""The phone drop (3.0, the owner's list 34 and 35). Pretend screenshots and pushes, temp folders only: nothing
is taken from the real screen, nothing goes to a real phone, nothing lands in the real Downloads."""
from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.ai.tools.phone_drop_tools import drop_said
from backend.services.phone_drop import PhoneDrop, free_name, safe_name


class PretendPush:
    def __init__(self, devices=1):
        self.count, self.sent = devices, []

    async def devices(self):
        return [{"endpoint": "https://push.example/x"}] * self.count

    async def send(self, title, body="", url="/", urgent=False):
        self.sent.append((title, body, url))
        return {"sent": self.count, "gone": 0, "failed": 0}


class PretendNotes:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", **more):
        self.made.append((title, body, source))
        return {}


class PretendFiles:
    def __init__(self, root: Path):
        self.root = root

    def resolve(self, path):
        from backend.services.files import PathNotAllowed

        resolved = Path(path).resolve()
        try:
            resolved.relative_to(self.root.resolve())
        except ValueError:
            raise PathNotAllowed(f"'{resolved}' is outside the folders I'm allowed to touch.")
        return resolved


async def _pieces(*chunks):
    for chunk in chunks:
        yield chunk


@pytest.fixture()
def setup(tmp_path, settings_store):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    push, notes = PretendPush(), PretendNotes()
    services = {"settings_store": settings_store, "web_push": push, "notifications": notes,
                "files": PretendFiles(allowed)}
    drop = PhoneDrop(services, folder=tmp_path / "drop", received=tmp_path / "Downloads" / "From your phone",
                     shoot=lambda: b"\x89PNG pretend")
    return drop, allowed, push, notes, tmp_path


def test_names_are_made_safe(tmp_path):
    assert safe_name("../../Windows/evil.exe") == "evil.exe"
    assert safe_name('a<b>:c"d|e?.txt') == "a_b__c_d_e_.txt"
    assert safe_name("CON.txt") == "_CON.txt" and safe_name("   ") == "file"
    (tmp_path / "photo.jpg").write_bytes(b"x")
    assert free_name(tmp_path, "photo.jpg").name == "photo (2).jpg"


def test_said_instantly():
    assert drop_said("send a screenshot to my phone") == ("screenshot_to_phone", {})
    assert drop_said("take a screenshot and send it to my phone") == ("screenshot_to_phone", {})
    assert drop_said("send number 2 to my phone") == ("file_to_phone", {"number": 2})
    assert drop_said("send budget.xlsx to my phone") == ("file_to_phone", {"name": "budget.xlsx"})
    assert drop_said("show the phone drop") == ("phone_drop", {})
    # Not files, or not plainly: the model decides.
    for other in ("send that to my phone", "send a text to my phone", "send the link to my phone",
                  "continue this on my phone"):
        assert drop_said(other) is None, other


async def test_a_screenshot_goes_to_the_phone(setup):
    drop, _, push, _, _ = setup
    item = await drop.send_screenshot()
    assert item["pushed"] and push.sent[0][0] == "Screenshot from your PC" and push.sent[0][2] == "/?open=drop"
    assert drop.path_of(item).read_bytes() == b"\x89PNG pretend"
    shelf = await drop.recent()
    assert [i["name"] for i in shelf["to_phone"]] == [item["name"]] and shelf["to_phone"][0]["here"]


async def test_a_file_goes_only_from_allowed_folders(setup):
    drop, allowed, push, _, tmp_path = setup
    (allowed / "budget.xlsx").write_bytes(b"numbers")
    item = await drop.send_file(str(allowed / "budget.xlsx"))
    assert drop.path_of(item).read_bytes() == b"numbers" and item["kind"] == "spreadsheet"
    (tmp_path / "secret.txt").write_text("no")
    from backend.services.files import PathNotAllowed

    with pytest.raises(PathNotAllowed):
        await drop.send_file(str(tmp_path / "secret.txt"))
    removed = await drop.remove(item["id"])
    assert removed == {"removed": "budget.xlsx", "kept_on_pc": False}
    assert (allowed / "budget.xlsx").exists(), "the PC's own file isn't touched"


async def test_no_phone_notifications_is_said_honestly(setup):
    drop, _, push, _, _ = setup
    push.count = 0
    item = await drop.send_screenshot()
    assert item["pushed"] is False and push.sent == []


async def test_a_file_from_the_phone_is_saved_on_the_pc(setup):
    drop, _, _, notes, tmp_path = setup
    item = await drop.receive("../photo.jpg", _pieces(b"abc", b"def"))
    saved = tmp_path / "Downloads" / "From your phone" / "photo.jpg"
    assert saved.read_bytes() == b"abcdef" and item["to"] == "pc" and item["name"] == "photo.jpg"
    again = await drop.receive("photo.jpg", _pieces(b"x"))
    assert again["name"] == "photo (2).jpg"
    assert notes.made[0][0] == "📱 From your phone: photo.jpg" and notes.made[0][2] == "phone_drop"
    with pytest.raises(ValueError, match="empty"):
        await drop.receive("nothing.txt", _pieces())
    assert not list(saved.parent.glob(".*.part")), "no half-files left behind"
    removed = await drop.remove(item["id"])
    assert removed["kept_on_pc"] and saved.exists()


async def test_too_big_is_refused(setup, monkeypatch):
    from backend.services import phone_drop

    drop = setup[0]
    monkeypatch.setattr(phone_drop, "MAX_BYTES", 5)
    with pytest.raises(ValueError, match="wasn't kept"):
        await drop.receive("big.bin", _pieces(b"123", b"456"))


async def test_old_things_leave_after_a_week(setup, settings_store):
    drop = setup[0]
    item = await drop.send_screenshot()
    later = datetime.now().astimezone() + timedelta(days=8)
    assert await drop.tidy(later) == 1
    assert await drop.items() == [] and not (drop.folder() / item["id"]).exists()


async def test_the_tools(setup):
    from backend.ai.tools import phone_drop_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    drop, allowed, _, _, _ = setup
    (allowed / "essay.docx").write_bytes(b"words")
    finder = SimpleNamespace(last=[{"number": 1, "path": str(allowed / "essay.docx"), "name": "essay.docx"}],
                             last_at=0)
    finder.pick = lambda n: finder.last[n - 1] if 1 <= n <= len(finder.last) else None
    registry = ToolRegistry(ToolContext(phone_drop=drop, file_finder=finder))
    phone_drop_tools.register(registry)
    shot = await registry.get("screenshot_to_phone").handler(registry.context)
    assert shot.ok and shot.message == "Sent a screenshot to your phone: tap the notification to see it."
    assert shot.meta["links"][0]["url"].startswith("/api/drop/")
    sent = await registry.get("file_to_phone").handler(registry.context, number=1)
    assert sent.ok and "“essay.docx”" in sent.message
    stale = await registry.get("file_to_phone").handler(registry.context, number=0)
    assert not stale.ok and "Which file" in stale.message, "“send that” long after a search isn't guessed"
    missing = await registry.get("file_to_phone").handler(registry.context, number=4)
    assert not missing.ok
    shelf = await registry.get("phone_drop").handler(registry.context)
    assert shelf.ok and "2 sent to your phone" in shelf.message
