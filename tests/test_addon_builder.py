"""Self-upgrade (3.0, idea 67): Claude Code builds an add-on, JARVIS tests and checks it, and only the owner's yes installs it.

A pretend Claude Code stands in for the real one (which never runs here): it writes a small add-on into the folder
it's given and reports the way `claude -p --output-format stream-json` does. JARVIS's own checks are real: it runs
the add-on's tests and starts it to see its tools."""
import asyncio
import json
import shutil
import time
from pathlib import Path

import pytest

from backend.services import addon_builder as ab
from backend.services.addon_builder import AddonBuilder, STEPS, brief, command, name_for
from backend.services.plugins import EXAMPLES, fingerprint

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


TESTS = """import unittest

import server


class Dice(unittest.TestCase):
    def test_roll(self):
        self.assertIn(server.roll("1d6"), [str(n) for n in range(1, 7)])

    def test_flip(self):
        self.assertIn(server.flip(), ["Heads", "Tails"])
"""
BROKEN = TESTS.replace('["Heads", "Tails"]', '["Edge"]')


class Lines:
    def __init__(self, lines, hang=False):
        self.lines, self.hang = list(lines), hang

    async def readline(self):
        if self.lines:
            await asyncio.sleep(0)
            return self.lines.pop(0)
        if self.hang:
            await asyncio.sleep(3600)
        return b""


class Process:
    def __init__(self, lines, hang=False):
        self.stdout = Lines(lines, hang)
        self.returncode = None
        self.killed = False

    def kill(self):
        self.killed = True
        self.returncode = -9
        self.stdout.lines, self.stdout.hang = [], False

    async def wait(self):
        self.returncode = 0 if self.returncode is None else self.returncode
        return self.returncode


class PretendClaude:
    """Writes a dice add-on where it's started, the way Claude Code would, and says so in stream-json."""

    def __init__(self, tests=TESTS, outside=None, hang=False, words=None):
        self.tests, self.outside, self.hang, self.words = tests, outside, hang, words
        self.calls, self.process = [], None

    async def __call__(self, *args, cwd=None, **kw):
        self.calls.append(list(args))
        folder = Path(cwd)
        manifest = json.loads((EXAMPLES / "dice" / "plugin.json").read_text(encoding="utf-8"))
        manifest["author"] = "Built by Claude Code for JARVIS"
        if self.words is not None:
            manifest["says"] = self.words
        (folder / "PLAN.md").write_text("Dice: roll and flip.\n", encoding="utf-8")
        (folder / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
        shutil.copy(EXAMPLES / "dice" / "server.py", folder / "server.py")
        (folder / "test_addon.py").write_text(self.tests, encoding="utf-8")
        wrote = lambda path: {"type": "assistant", "message": {"content": [          # noqa: E731
            {"type": "tool_use", "name": "Write", "input": {"file_path": str(path)}}]}}
        events = [{"type": "system", "subtype": "init", "claude_code_version": "2.1.9", "model": "claude-sonnet-5-6"},
                  wrote(folder / "PLAN.md"), wrote(folder / "plugin.json"), wrote(folder / "server.py"),
                  wrote(folder / "test_addon.py"),
                  {"type": "assistant", "message": {"content": [
                      {"type": "tool_use", "name": "Bash", "input": {"command": "python -m unittest test_addon.py"}}]}}]
        if self.outside is not None:
            events.append(wrote(self.outside))
        if not self.hang:
            events.append({"type": "result", "result": "Built a dice add-on.", "total_cost_usd": 0.4231,
                           "is_error": False, "num_turns": 9})
        self.process = Process([json.dumps(e).encode("utf-8") + b"\n" for e in events], hang=self.hang)
        return self.process


class Plugins:
    def __init__(self, root):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.on, self.off = [], []
        self.answers = None

    def scan(self):
        pass

    async def turn_on(self, name, fingerprint_seen=""):
        assert fingerprint(self.root / name) == fingerprint_seen, "turned on with the fingerprint that was shown"
        self.on.append(name)
        return {"name": name, "state": "on"}

    async def turn_off(self, name):
        self.off.append(name)
        return {"name": name, "state": "off"}

    def said(self, words):
        return self.answers


class Audit:
    def __init__(self):
        self.events = []

    async def record(self, event, subject="", detail=None, **kw):
        self.events.append(event)


def _builder(tmp_path, claude=None, said=None, found=Path("C:/pretend/claude.exe")):
    published = []
    audit = Audit()
    builder = AddonBuilder(tmp_path / "data", Plugins(tmp_path / "data" / "plugins"), said=said, audit=audit,
                           publish=lambda kind, data: published.append((kind, json.loads(json.dumps(data)))),
                           find_claude=lambda: found, spawn=claude or PretendClaude())
    return builder, published, audit


async def _finish(builder, most=60.0):
    start = time.monotonic()
    while builder.busy() and time.monotonic() - start < most:
        await asyncio.sleep(0.05)
    return builder.view()["job"]


def test_the_brief_and_what_claude_code_may_do():
    assert name_for("tells me the moon phase") == "moon-phase"
    assert name_for("an add-on that converts recipes to metric") == "recipes-metric"      # no verb (alpha1 test)
    assert name_for("!!!") == "my-add-on"
    said = brief("tells me the moon phase")
    for words in ("moon phase", "standard library", "plugin.json", "test_addon.py", "PLAN.md", "stay in this folder",
                  "install nothing", "never read or write jarvis"):
        assert words.lower() in said.lower(), words
    args = command(Path("C:/pretend/claude.exe"), "x")
    allowed = args[args.index("--allowedTools") + 1].split(",")
    refused = args[args.index("--disallowedTools") + 1].split(",")
    assert "WebFetch" not in allowed and "Bash(pip:*)" not in allowed and "Agent" not in allowed
    for no in ("Bash(pip:*)", "Bash(curl:*)", "Bash(git push:*)", "WebFetch"):
        assert no in refused
    assert args[args.index("--output-format") + 1] == "stream-json"
    assert len(STEPS) == 8 and STEPS[0] == "Look for an existing way" and STEPS[6] == "Your approval" and STEPS[7] == "Install"


def test_built_tested_and_waiting_for_a_yes(tmp_path):
    async def go():
        claude = PretendClaude()
        builder, published, audit = _builder(tmp_path, claude)
        await builder.build("rolls dice for me")
        job = await _finish(builder)
        return builder, claude, published, audit, job

    builder, claude, published, audit, job = _run(go())
    assert job["status"] == "ready", job["message"]
    assert job["message"] == "Built and tested. Not installed yet."
    assert [s["status"] for s in job["steps"]] == ["done"] * 6 + ["doing", "waiting"]
    assert job["written"] == ["PLAN.md", "plugin.json", "server.py", "test_addon.py"]
    assert job["claude"] == {"version": "2.1.9", "model": "claude-sonnet-5-6", "cost_usd": 0.4231}
    folder = Path(job["folder"])
    assert folder.parent == tmp_path / "data" / "addon_builds", "built in a folder of its own, not in plugins"
    assert claude.calls and claude.calls[0][1] == "-p"
    card = job["card"]
    assert card["tests"] == "2 tests passed", "JARVIS ran its tests itself"
    assert {t["name"] for t in card["preview"]} == {"roll", "flip"}, "it was started and asked for its tools"
    assert card["grid"]["internet"] == "No" and card["grid"]["can_write"] == "Nothing on this PC"
    assert "Not touched" in card["grid"]["my_code"]
    assert "roll a die" in card["grid"]["you_can_say"]
    assert card["fingerprint"] == fingerprint(folder)
    assert builder.plugins.on == [] and not any((tmp_path / "data" / "plugins").iterdir()), "nothing installed yet"
    assert "addon.ready" in audit.events and "addon.installed" not in audit.events
    assert published and all(kind == "addon.progress" for kind, _ in published)
    steps_seen = {tuple(s["status"] for s in data["job"]["steps"]) for _, data in published if data["job"]}
    assert len(steps_seen) >= 6, "the window moved step by step"


def test_install_only_what_was_checked(tmp_path):
    async def go():
        builder, published, audit = _builder(tmp_path)
        await builder.build("rolls dice for me")
        job = await _finish(builder)
        seen = job["card"]["fingerprint"]
        await builder.install("not-what-was-shown")
        return builder, audit, seen

    builder, audit, seen = _run(go())
    job = builder.view()["job"]
    assert job["status"] == "failed" and "changed" in job["message"]
    assert builder.plugins.on == []

    async def again():
        builder2, _, audit2 = _builder(tmp_path / "two")
        await builder2.build("rolls dice for me")
        job2 = await _finish(builder2)
        Path(job2["folder"], "server.py").write_text("print('changed')\n", encoding="utf-8")   # changed after the check
        view = await builder2.install(job2["card"]["fingerprint"])
        return builder2, view

    builder2, view = _run(again())
    assert view["job"]["status"] == "failed" and builder2.plugins.on == []

    async def yes():
        builder3, _, audit3 = _builder(tmp_path / "three")
        await builder3.build("rolls dice for me")
        job3 = await _finish(builder3)
        view = await builder3.install(job3["card"]["fingerprint"])
        return builder3, view, audit3

    builder3, view, audit3 = _run(yes())
    assert view["job"]["status"] == "installed" and builder3.plugins.on == ["rolls-dice"]
    assert (tmp_path / "three" / "data" / "plugins" / "rolls-dice" / "server.py").is_file()
    assert [s["status"] for s in view["job"]["steps"]] == ["done"] * 8
    assert "addon.installed" in audit3.events


def test_not_now_keeps_it(tmp_path):
    async def go():
        builder, _, audit = _builder(tmp_path)
        await builder.build("rolls dice for me")
        await _finish(builder)
        kept = await builder.not_now()
        later = await builder.install_kept()
        return builder, kept, later

    builder, kept, later = _run(go())
    assert kept["job"]["status"] == "kept" and "later" in kept["job"]["message"]
    assert later["job"]["status"] == "installed"


def test_stop_ends_it_and_nothing_is_installed(tmp_path):
    async def go():
        claude = PretendClaude(hang=True)
        builder, _, audit = _builder(tmp_path, claude)
        await builder.build("rolls dice for me")
        for _ in range(100):
            await asyncio.sleep(0.02)
            if builder.view()["job"]["written"]:
                break
        builder.stop()
        job = await _finish(builder, 10)
        return builder, claude, job, audit

    builder, claude, job, audit = _run(go())
    assert job["status"] == "stopped" and "Nothing was installed" in job["message"]
    assert claude.process.killed, "Claude Code was stopped"
    assert any(s["status"] == "stopped" for s in job["steps"])
    assert builder.plugins.on == [] and "addon.stopped" in audit.events


def test_what_fails_is_said_and_never_offered(tmp_path):
    async def failing():
        builder, _, _ = _builder(tmp_path / "a", PretendClaude(tests=BROKEN))
        await builder.build("rolls dice for me")
        return await _finish(builder)

    job = _run(failing())
    assert job["status"] == "failed" and "tests didn't pass" in job["message"] and job["card"] is None
    assert job["steps"][4]["status"] == "failed"

    async def outside():
        builder, _, _ = _builder(tmp_path / "b", PretendClaude(outside=tmp_path / "elsewhere.py"))
        await builder.build("rolls dice for me")
        return await _finish(builder)

    job = _run(outside())
    assert job["status"] == "failed" and "outside the add-on's folder" in job["message"]

    async def wrong_words():
        words = [{"words": "spin the wheel", "tool": "spin"}]
        builder, _, _ = _builder(tmp_path / "c", PretendClaude(words=words))
        await builder.build("rolls dice for me")
        return await _finish(builder)

    job = _run(wrong_words())
    assert job["status"] == "failed" and "tools it doesn't have" in job["message"]

    async def no_claude():
        builder, _, _ = _builder(tmp_path / "d", found=None)
        await builder.build("rolls dice for me")
        return await _finish(builder)

    job = _run(no_claude())
    assert job["status"] == "failed" and "isn't installed" in job["message"]


def test_an_existing_way_comes_first(tmp_path):
    async def said(words):
        return ("timer", {}) if words == "tell me the time" else None

    async def go():
        claude = PretendClaude()
        builder, _, _ = _builder(tmp_path, claude, said=said)
        await builder.build("tells me the time")
        job = await _finish(builder)
        return builder, claude, job

    builder, claude, job = _run(go())
    assert job["status"] == "existing" and "tell me the time" in job["message"] and "anyway" in job["message"]
    assert claude.calls == [], "Claude Code wasn't started"

    from backend.ai.tools.addon_tools import addon_said

    assert addon_said("build it anyway", builder) == ("build_addon", {"ask": "tells me the time", "anyway": True})


def test_said_words(tmp_path):
    from backend.ai.tools.addon_tools import _spend, addon_said

    builder, _, _ = _builder(tmp_path)
    assert addon_said("build an add-on that tells me the moon phase", builder) == \
        ("build_addon", {"ask": "tells me the moon phase"})
    assert addon_said("Jarvis, teach yourself to convert recipes to metric", builder) == \
        ("build_addon", {"ask": "convert recipes to metric"})
    assert addon_said("stop the add-on", builder) == ("stop_addon", {})
    assert addon_said("remove the moon phase add-on", builder) == ("remove_addon", {"name": "moon-phase"})
    assert addon_said("change the moon-phase add-on so it shows tomorrow too", builder) == \
        ("change_addon", {"name": "moon-phase", "ask": "shows tomorrow too"})
    assert addon_said("yep", builder) is None, "a yes means nothing with no add-on waiting"
    assert addon_said("not now", builder) is None
    builder.job = {"status": "ready", "ready_at": time.time(), "ask": "x"}
    tool, args = addon_said("yep", builder)
    assert tool == "install_addon" and _spend(args["ticket"]) and not _spend(args["ticket"]), "a ticket works once"
    assert addon_said("Yes, install it", builder)[0] == "install_addon"
    assert addon_said("not now", builder) == ("addon_not_now", {})
    builder.job["ready_at"] = time.time() - 31 * 60
    assert addon_said("yep", builder) is None, "half an hour later, yes is about something else"


def test_tools_ask_first_and_only_the_owner_installs(tmp_path):
    from backend.ai.tools import addon_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    class Asked:
        def __init__(self, answer):
            self.answer, self.asked = answer, []

        async def request(self, tool, summary, **kw):
            self.asked.append((tool, kw.get("always")))
            return self.answer

    async def go():
        builder, _, _ = _builder(tmp_path)
        no = Asked(False)
        registry = ToolRegistry(ToolContext(addon_builder=builder, confirmations=no))
        addon_tools.register(registry)
        declined = await registry.get("build_addon").handler(registry.context, ask="rolls dice for me")
        nothing = builder.job
        yes = Asked(True)
        registry = ToolRegistry(ToolContext(addon_builder=builder, confirmations=yes))
        addon_tools.register(registry)
        started = await registry.get("build_addon").handler(registry.context, ask="rolls dice for me")
        await _finish(builder)
        by_model = await registry.get("install_addon").handler(registry.context, ticket="")
        guessed = await registry.get("install_addon").handler(registry.context, ticket="0" * 24)
        still = builder.view()["job"]["status"]
        _, args = addon_tools.addon_said("yep", builder)
        installed = await registry.get("install_addon").handler(registry.context, **args)
        return no, declined, nothing, yes, started, by_model, guessed, still, installed, registry

    no, declined, nothing, yes, started, by_model, guessed, still, installed, registry = _run(go())
    assert not declined.ok and nothing is None and no.asked == [("build_addon", True)]
    assert started.ok and yes.asked == [("build_addon", True)]
    assert not by_model.ok and not guessed.ok and "say “yep”" in by_model.message and still == "ready"
    assert installed.ok and "installed and on" in installed.message and "roll a die" in installed.message
    assert registry.get("build_addon").permission == "code.delegate"
    assert registry.get("change_addon").permission == "code.delegate"


def test_remove_keeps_it_aside(tmp_path):
    async def go():
        builder, _, audit = _builder(tmp_path)
        folder = Path(builder.plugins.root) / "dice"
        shutil.copytree(EXAMPLES / "dice", folder)
        done = await builder.remove("dice")
        with pytest.raises(KeyError):
            await builder.remove("../data")
        return builder, done, folder, audit

    builder, done, folder, audit = _run(go())
    assert not folder.exists() and Path(done["kept_in"]).is_dir()
    assert Path(done["kept_in"]).parent == tmp_path / "data" / "addons_removed"
    assert builder.plugins.off == ["dice"] and "addon.removed" in audit.events


def test_screen_and_wiring():
    window = (ROOT / "frontend/src/components/AddonBuilder.tsx").read_text(encoding="utf-8")
    for words in ("Built and tested. Not installed yet.", "Written so far", "Stop", "Install", "Not now",
                  "Can read", "Can write", "Internet", "My code", "You can say", "Live preview", "/addons/build/"):
        assert words in window, words
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'addon.progress'" in store and "jarvis:addon" in store
    assert "<AddonBuilder />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    app = (ROOT / "backend/app.py").read_text(encoding="utf-8")
    assert app.count("addon_routes") == 2
    routes = (ROOT / "backend/api/addon_routes.py").read_text(encoding="utf-8")
    for path in ("/addons/build\"", "/addons/build/stop", "/addons/build/install", "/addons/build/not-now",
                 "/addons/{name}/remove"):
        assert path in routes, path
    assert "addon_builder" in (ROOT / "backend/container.py").read_text(encoding="utf-8")
    assert "addon_said" in (ROOT / "backend/ai/tools/assist_phrases.py").read_text(encoding="utf-8")


def test_said_through_jarvis():
    from backend.ai.tools.assist_phrases import assist_said

    assert _run(assist_said("build an add-on that tells me the moon phase", None)) == \
        ("build_addon", {"ask": "tells me the moon phase"})
    assert _run(assist_said("stop the add-on", None)) == ("stop_addon", {})
