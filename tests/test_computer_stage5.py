"""Stage 5, universal computer control.

The owner's choices this follows (2026-12-04):
* terminal commands that only look run straight away; anything that changes something waits
  for their OK, texted to them on Discord -- and the Guardian, not the model, decides which;
* software updates: checked weekly, installed only when they say, never a restart;
* sound output, Bluetooth, displays and printers;
* troubleshooting finds the cause and asks before fixing.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.ai.tools import build_registry
from backend.security import rules
from backend.security.commands import reads_only
from backend.services import peripherals, terminal, troubleshoot, updates, winsettings


# -- which commands only look --------------------------------------------------------------------------
@pytest.mark.parametrize("command", [
    "ipconfig", "ipconfig /all", r"dir C:\Users", "systeminfo", "whoami", "tasklist /v", "git status",
    "git log --oneline -5", "git diff", "git config --get user.name", "Get-Process | Sort-Object CPU -Descending | "
    "Select-Object -First 5", "winget list", "winget upgrade", "netsh wlan show profiles", "ping 8.8.8.8 -n 2",
    "Get-WinEvent -LogName Application -MaxEvents 5", "nvidia-smi", "ollama list", "python --version",
])
def test_these_only_look(command):
    assert reads_only(command) == (True, "")


@pytest.mark.parametrize("command", [
    "ipconfig /flushdns", "git branch -D old", "git config user.name x", "git tag v1", "winget upgrade --all",
    "winget upgrade Google.Chrome", "winget install x", "Remove-Item x", "Stop-Process -Name chrome", "del notes.txt",
    "Get-ChildItem > list.txt", "echo $(whoami)", "Get-Item (Remove-Item x)", "Get-Process | ForEach-Object { $_.Kill() }",
    "& C:/tools/x.exe", "netsh wlan set hostednetwork", "nvidia-smi -pl 100", "ollama rm gemma", "pip install x",
    "Get-Content .env", "Get-Clipboard", "[IO.File]::Delete('x')", "npm test", "notepad", "",
])
def test_these_change_something(command):
    fine, why = reads_only(command)
    assert not fine and why


def test_the_guardian_decides_not_the_model():
    assert rules.check("run_command", {"command": "ipconfig"}, "shell.execute", "low").action == "allow"
    asked = rules.check("run_command", {"command": "Stop-Process -Name chrome"}, "shell.execute", "high")
    assert asked.action == "ask" and asked.rule == "commands" and "change something" in asked.why
    assert rules.check("run_command", {"command": "format c:"}, "shell.execute", "low").action == "block"
    # Only run_command gets the look-only pass: any other tool with a command still asks.
    assert rules.check("some_plugin_tool", {"command": "ipconfig"}).action == "ask"


# -- through the tool runner ---------------------------------------------------------------------------
class _Asked:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def request(self, tool, summary, detail=None, risk="medium", conversation_id=None, task_id=None,
                      timeout=0, always=False, source=""):
        self.asked.append({"tool": tool, "summary": summary, "detail": detail or {}, "timeout": timeout,
                           "always": always, "risk": risk})
        return self.answer


class _Guardian:
    async def check(self, tool, arguments, permission="", risk="low", conversation_id=None, task_id=None):
        return rules.check(tool, arguments, permission, risk)


class _Audit:
    def __init__(self):
        self.records = []

    async def record(self, action, subject="", detail=None, result="ok"):
        self.records.append((action, subject, detail, result))


@pytest.mark.windows                    # runs PowerShell
async def test_a_command_that_only_looks_runs_without_asking():
    asked, audit = _Asked(False), _Audit()
    registry = build_registry({"guardian": _Guardian(), "confirmations": asked, "audit": audit})
    result = await registry.dispatch("run_command", {"command": "Write-Output jarvis-was-here"})
    assert result.ok, result.message
    assert "jarvis-was-here" in result.message and "exit code 0" in result.message
    assert asked.asked == []
    assert audit.records[-1][0] == "terminal.command" and audit.records[-1][2]["look_only"]


async def test_a_command_that_changes_something_is_texted_for_approval_and_waits():
    asked = _Asked(False)
    registry = build_registry({"guardian": _Guardian(), "confirmations": asked})
    result = await registry.dispatch("run_command", {"command": "New-Item -ItemType File x.txt"})
    assert not result.ok and "did not approve" in result.message
    request = asked.asked[0]
    assert request["always"] and request["risk"] == "high"
    assert request["detail"]["approve_on"] == "discord"
    assert request["timeout"] >= 600, "time for the text to reach the phone"
    assert "New-Item" in request["summary"]
    assert "Discord isn't connected" in request["summary"], "says so when it couldn't text"


async def test_with_discord_connected_it_says_nothing_about_it():
    asked = _Asked(False)

    class Bridge:
        async def can_dm(self):
            return True

    registry = build_registry({"guardian": _Guardian(), "confirmations": asked, "discord": Bridge()})
    await registry.dispatch("run_command", {"command": "Stop-Process -Name notepad"})
    assert "Discord isn't connected" not in asked.asked[0]["summary"]


@pytest.mark.windows
async def test_a_failing_command_reports_its_exit_code():
    registry = build_registry({"guardian": _Guardian(), "confirmations": _Asked(True)})
    result = await registry.dispatch("run_command", {"command": "Get-Item C:/no/such/place/at/all"})
    assert not result.ok and "exit code 1" in result.message


@pytest.mark.windows
async def test_a_command_that_runs_too_long_is_stopped(tmp_path):
    result = await terminal.run("Start-Sleep -Seconds 20", folder=str(tmp_path), timeout_s=2)
    assert result["timed_out"] and result["exit_code"] is None and result["seconds"] < 15
    with pytest.raises(FileNotFoundError):
        await terminal.run("dir", folder=str(tmp_path / "missing"))


# -- the approval on Discord ---------------------------------------------------------------------------
class _Channel:
    def __init__(self, cid):
        self.id, self.sent = cid, []

    async def send(self, text):
        self.sent.append(text)


async def test_the_approval_is_texted_to_the_owner_and_their_yes_answers_it(settings_store):
    from backend.integrations.discord_bridge import DiscordBridge

    class Confirmations:
        def __init__(self):
            self.resolved = []

        async def resolve(self, cid, approved, actor="user"):
            self.resolved.append((cid, approved, actor))

    dm = _Channel(77)
    owner = SimpleNamespace(id=42, dm_channel=dm)
    bridge = DiscordBridge(settings_store, SimpleNamespace(), SimpleNamespace(allowed=lambda k: True), Confirmations())
    bridge.client = SimpleNamespace(user=SimpleNamespace(id=1), is_closed=lambda: False, guilds=[],
                                    get_user=lambda uid: owner if uid == 42 else None)
    await settings_store.patch("discord", {"owners": [{"id": "42", "name": "owner"}]})
    assert await bridge.can_dm()

    asked_in_app = SimpleNamespace(data={"id": "cfm_1", "tool": "run_command", "summary": "Run `Stop-Process`",
                                         "source": "text", "timeout": 600, "detail": {"approve_on": "discord"}})
    await bridge._on_confirmation(asked_in_app)
    assert dm.sent and "Stop-Process" in dm.sent[0] and "yes" in dm.sent[0] and "10 minutes" in dm.sent[0]
    assert bridge._waiting[77] == "cfm_1"

    reply = SimpleNamespace(content="yes", author=SimpleNamespace(id=42, bot=False, name="owner"),
                            channel=dm, guild=None, mentions=[], attachments=[])
    reactions = []

    async def add_reaction(emoji):
        reactions.append(emoji)

    reply.add_reaction = add_reaction
    await bridge.handle(reply)
    assert bridge.confirmations.resolved == [("cfm_1", True, "discord:42")]

    # Something that isn't for Discord approval stays in the app.
    dm.sent.clear()
    await bridge._on_confirmation(SimpleNamespace(data={"id": "cfm_2", "source": "text", "detail": {}}))
    assert dm.sent == []


# -- software updates ----------------------------------------------------------------------------------
WINGET = ("   - \r   \\ \r"
          "Name                Id                  Version   Available Source\n"
          "--------------------------------------------------------------------\n"
          "Spotify             Spotify.Spotify     1.3.6     1.3.12    winget\n"
          "Ollama version 0.40 Ollama.Ollama       0.40.18   0.40.21   winget\n"
          "Python 3.13.4       Python.Python.3.13  3.13.4    3.13.17   winget\n"
          "Zed                 ZedIndustries.Zed   0.224.11  1.31.0    winget\n"
          "4 upgrades available.\n")


def test_winget_s_table_is_read():
    rows = updates.parse(WINGET)
    assert [r["id"] for r in rows] == ["Spotify.Spotify", "Ollama.Ollama", "Python.Python.3.13", "ZedIndustries.Zed"]
    assert rows[0]["available"] == "1.3.12" and rows[1]["name"] == "Ollama version 0.40"


def test_update_all_leaves_out_what_jarvis_runs_on():
    service = updates.Updates()
    rows = [{**r, "careful": bool(updates.CAREFUL.match(r["id"]))} for r in updates.parse(WINGET)]
    everything, _ = service.pick(rows, ["all"])
    assert [r["id"] for r in everything] == ["Spotify.Spotify", "ZedIndustries.Zed"]
    named, missing = service.pick(rows, ["ollama", "photoshop"])
    assert [r["id"] for r in named] == ["Ollama.Ollama"] and missing == ["photoshop"]


async def test_an_update_counts_only_when_winget_no_longer_lists_it(monkeypatch):
    service = updates.Updates()
    calls = []

    async def winget(*args, timeout=180):
        calls.append(args)
        if args[0] == "upgrade" and "--id" in args:
            return 0, "Successfully installed"
        return 0, WINGET.replace("Spotify             Spotify.Spotify     1.3.6     1.3.12    winget\n", "")

    monkeypatch.setattr(service, "_winget", winget)
    results = await service.install(["Spotify.Spotify", "ZedIndustries.Zed"])
    assert {r["id"]: r["updated"] for r in results} == {"Spotify.Spotify": True, "ZedIndustries.Zed": False}
    install = next(a for a in calls if "--id" in a)
    assert "--silent" in install and "--exact" in install
    assert not any("restart" in a.lower() for c in calls for a in c)


async def test_the_sunday_review_lists_updates(monkeypatch):
    service = updates.Updates()

    async def available(fresh=False):
        return [{**r, "careful": bool(updates.CAREFUL.match(r["id"]))} for r in updates.parse(WINGET)]

    monkeypatch.setattr(service, "available", available)
    line = await service.weekly_line()
    assert line.startswith("⬆️ 4 apps can update: Spotify, Zed")
    assert "update them" in line and "only when named" in line


async def test_install_updates_asks_with_the_list_and_never_includes_the_careful_ones(monkeypatch):
    service = updates.Updates()

    async def available(fresh=False):
        return [{**r, "careful": bool(updates.CAREFUL.match(r["id"]))} for r in updates.parse(WINGET)]

    monkeypatch.setattr(service, "available", available)
    asked = _Asked(False)
    registry = build_registry({"guardian": _Guardian(), "confirmations": asked, "updates": service})
    result = await registry.dispatch("install_updates", {"apps": ["all"]})
    assert not result.ok
    summary = asked.asked[0]["summary"]
    assert "Spotify" in summary and "Zed" in summary and "Ollama" not in summary and "Python" not in summary
    assert asked.asked[0]["detail"]["approve_on"] == "discord"


# -- devices -------------------------------------------------------------------------------------------
NIGHT_OFF = bytes.fromhex("434201000a0201002a06ecf1abc2062a2b0e1343420100d00a02c614dcc3bbecffee99ed0100000000")


def test_night_light_state_is_switched_and_back():
    assert not peripherals.night_light_state(NIGHT_OFF)
    on = peripherals.night_light_blob(NIGHT_OFF, True)
    assert peripherals.night_light_state(on) and len(on) == len(NIGHT_OFF) + 2 and on[23:25] == b"\x02\x01"
    assert on[10:15] != NIGHT_OFF[10:15], "the change stamp moves on, or Windows ignores it"
    off = peripherals.night_light_blob(on, False)
    assert not peripherals.night_light_state(off) and len(off) == len(NIGHT_OFF)
    assert off[:10] == NIGHT_OFF[:10] and off[15:] == NIGHT_OFF[15:]
    assert peripherals.night_light_blob(NIGHT_OFF, False) == NIGHT_OFF
    with pytest.raises(ValueError):
        peripherals.night_light_blob(b"not the right shape at all, nope", True)


def test_the_right_device_is_picked_from_what_was_said():
    names = ["Speakers (Steam Streaming Speakers)", "Sceptre O34 (NVIDIA High Definition Audio)",
             "Headphones (Beats Solo 4)"]
    assert peripherals.best_match("beats", names) == "Headphones (Beats Solo 4)"
    assert peripherals.best_match("the monitor sceptre", names) == "Sceptre O34 (NVIDIA High Definition Audio)"
    assert peripherals.best_match("my headphones", names) == "Headphones (Beats Solo 4)"
    assert peripherals.best_match("toaster", names) is None


def test_display_modes():
    assert peripherals.DISPLAY_MODES["extend"] == "/extend"
    assert peripherals.DISPLAY_MODES["duplicate"] == "/clone"
    assert peripherals.DISPLAY_MODES["main only"] == "/internal"


@pytest.mark.windows                    # connects through Windows' own Bluetooth
async def test_bluetooth_says_honestly_what_it_cant_connect(monkeypatch):
    async def devices():
        return [{"name": "Xbox Wireless Controller", "connected": False}]

    monkeypatch.setattr(peripherals, "bluetooth_devices", devices)
    monkeypatch.setattr(peripherals, "bt_audio_names", lambda name: [])
    registry = build_registry({"guardian": _Guardian(), "confirmations": _Asked(True)})
    result = await registry.dispatch("bluetooth", {"action": "connect", "device": "xbox"})
    assert not result.ok and "connects from its own side" in result.message


async def test_switching_sound_checks_it_really_switched(monkeypatch):
    async def switched(name, flow="output"):
        return {"device": "Headphones (Beats Solo 4)", "switched": False, "flow": flow}

    monkeypatch.setattr(peripherals, "set_sound_device", switched)
    registry = build_registry({"guardian": _Guardian(), "confirmations": _Asked(True)})
    result = await registry.dispatch("sound_output", {"device": "beats"})
    assert not result.ok and "still on the old one" in result.message


# -- troubleshooting ----------------------------------------------------------------------------------
async def test_troubleshooting_reads_and_offers_never_fixes(monkeypatch):
    async def health(name):
        return {"app": name, "running": True, "crashes": [{"when": "2026-12-04T16:59:14", "app": "discord.exe",
                                                           "kind": "stopped responding"}],
                "processes": [{"pid": 1, "cpu": 0.0, "memory_mb": 300, "responding": False}],
                "not_responding": [{"pid": 1}]}

    monkeypatch.setattr(troubleshoot, "app_health", health)
    killed = []
    monkeypatch.setattr(troubleshoot, "restart_app", lambda name: killed.append(name))
    asked = _Asked(False)
    registry = build_registry({"guardian": _Guardian(), "confirmations": asked})
    result = await registry.dispatch("troubleshoot", {"app": "discord"})
    assert result.ok and "NOT responding" in result.message and "stopped responding" in result.message
    assert killed == [] and asked.asked == []

    fixed = await registry.dispatch("restart_app", {"app": "discord"})
    assert not fixed.ok and killed == [], "closing an app always asks first"
    assert "unsaved" in asked.asked[0]["summary"]


async def test_turning_off_a_startup_app_asks_first():
    asked = _Asked(False)
    registry = build_registry({"guardian": _Guardian(), "confirmations": asked})
    result = await registry.dispatch("startup_apps", {"app": "Spotify", "start_with_windows": False})
    assert not result.ok and "Stop Spotify starting with Windows?" in asked.asked[0]["summary"]


def test_startup_on_and_off_are_written_as_task_manager_does():
    assert troubleshoot.approved_value(True) == bytes([2]) + bytes(11)
    off = troubleshoot.approved_value(False)
    assert off[0] == 3 and len(off) == 12


@pytest.mark.windows            # reads Windows' own tools (tasklist) and drives
async def test_the_pc_checkup_finds_real_numbers():
    report = await troubleshoot.checkup()
    assert 0 <= report["memory_percent"] <= 100 and report["disk_free_gb"] > 0
    assert isinstance(report["not_responding"], list) and report["top_memory"]


# -- Chrome tabs, Downloads, Settings ----------------------------------------------------------------
async def test_closing_lots_of_tabs_asks_first():
    class Extension:
        def __init__(self):
            self.closed = []

        async def ask(self, op, **args):
            if op == "tabs":
                return {"tabs": [{"id": i, "title": f"YouTube video {i}", "url": "https://youtube.com"} for i in range(5)]
                        + [{"id": 9, "title": "Docs", "url": "https://docs.example"}]}
            if op == "close":
                self.closed.extend(args["tabs"])
                return {"closed": len(args["tabs"])}

    extension, asked = Extension(), _Asked(False)
    registry = build_registry({"guardian": _Guardian(), "confirmations": asked, "browser_extension": extension})
    result = await registry.dispatch("chrome_close_tabs", {"match": "youtube"})
    assert not result.ok and extension.closed == [] and "Close 5 Chrome tabs" in asked.asked[0]["summary"]
    asked.answer = True
    result = await registry.dispatch("chrome_close_tabs", {"match": "youtube"})
    assert result.ok and extension.closed == [0, 1, 2, 3, 4], "the Docs tab stays"


def test_settings_pages():
    assert winsettings.page_for("bluetooth") == "bluetooth"
    assert winsettings.page_for("Display settings") == "display"
    assert winsettings.page_for("windows update") == "windowsupdate"
    with pytest.raises(LookupError):
        winsettings.page_for("flux capacitor")


def test_every_new_tool_is_registered_with_a_permission():
    registry = build_registry({})
    for name in ("run_command", "check_updates", "install_updates", "sound_output", "bluetooth", "display_mode",
                 "printers", "troubleshoot", "restart_app", "startup_apps", "chrome_switch_tab",
                 "chrome_close_tabs", "downloads", "windows_settings"):
        tool = registry.get(name)
        assert tool is not None, name
        assert tool.permission, name
        assert "computer" in tool.category or name.startswith("chrome"), name
