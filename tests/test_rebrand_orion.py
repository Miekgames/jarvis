"""JARVIS is ORION now (3.0): the owner, "we are rebranding jarvis to be named orion ... the wake word will also be
orion ... remove ultron mode", and "including the jarvis settings and jarvis.db, just have it check for those
names instead". A PC that ran JARVIS carries on as ORION with everything it had; ORION reads only its own names."""
from __future__ import annotations

import json
import time

import numpy as np
import pytest

from backend.core import rebrand


# -- .env: JARVIS_ settings become ORION_ ----------------------------------------------------------------------------
def test_jarvis_settings_in_env_are_renamed_once_with_the_old_file_kept(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# my settings\nJARVIS_HOST=0.0.0.0\nexport JARVIS_PORT=8000\nOTHER=1\n"
                   "# JARVIS_PASSWORD is sealed in .env.sealed (Windows DPAPI). Put a value here to replace it.\n"
                   "JARVIS_PASSWORD=\n", encoding="utf-8")
    assert rebrand.migrate_env(env)
    text = env.read_text(encoding="utf-8")
    assert "ORION_HOST=0.0.0.0" in text and "export ORION_PORT=8000" in text and "OTHER=1" in text
    assert "# ORION_PASSWORD is sealed" in text and "ORION_PASSWORD=" in text and "JARVIS_" not in text
    assert "JARVIS_HOST=0.0.0.0" in (tmp_path / rebrand.ENV_BACKUP).read_text(encoding="utf-8")
    assert not rebrand.migrate_env(env), "nothing left to rename: it's done once"


def test_an_orion_setting_already_there_wins_over_the_old_one(tmp_path):
    env = tmp_path / ".env"
    env.write_text("ORION_PORT=9000\nJARVIS_PORT=8000\n", encoding="utf-8")
    rebrand.migrate_env(env)
    text = env.read_text(encoding="utf-8")
    assert text.count("ORION_PORT=") == 1 and "ORION_PORT=9000" in text


def test_names_handed_down_by_an_older_process_are_read_the_new_way(monkeypatch):
    monkeypatch.setenv("JARVIS_SUPERVISED", "1")
    monkeypatch.delenv("ORION_SUPERVISED", raising=False)
    rebrand.migrate_environ()
    import os

    assert os.environ["ORION_SUPERVISED"] == "1"
    assert rebrand.new_name("JARVIS_PASSWORD") == "ORION_PASSWORD" and rebrand.new_name("HOME") == "HOME"


# -- the database and logs ---------------------------------------------------------------------------------------------
def test_jarvis_db_with_its_journal_becomes_orion_db(tmp_path):
    for name in ("jarvis.db", "jarvis.db-wal", "jarvis.db-shm"):
        (tmp_path / name).write_text(name)
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / "jarvis.log").write_text("a")
    (tmp_path / "logs" / "jarvis.log.1").write_text("b")
    moved = rebrand.migrate_data(tmp_path)
    assert (tmp_path / "orion.db").read_text() == "jarvis.db"
    assert (tmp_path / "orion.db-wal").read_text() == "jarvis.db-wal" and (tmp_path / "orion.db-shm").exists()
    assert (tmp_path / "logs" / "orion.log").read_text() == "a" and (tmp_path / "logs" / "orion.log.1").exists()
    assert not list(tmp_path.glob("jarvis.db*")) and "jarvis.db" in moved


def test_an_orion_db_already_there_is_never_overwritten(tmp_path):
    (tmp_path / "jarvis.db").write_text("old")
    (tmp_path / "orion.db").write_text("new")
    rebrand.migrate_data(tmp_path)
    assert (tmp_path / "orion.db").read_text() == "new" and (tmp_path / "jarvis.db").exists()


def test_orion_reads_only_its_own_names():
    from backend.config import Settings

    assert Settings.DB_PATH.name == "orion.db"
    import inspect

    import backend.config as config

    assert 'getenv("JARVIS_' not in inspect.getsource(config)


# -- settings saved under JARVIS's names, the blue theme, Ultron ----------------------------------------------------
async def test_saved_settings_move_to_orion_names_and_the_blue_theme_turns_red(db):
    from backend.db.settings_store import SettingsStore, dumps

    now = "2026-12-01T00:00:00"
    await db.execute_many("INSERT INTO settings (key, value, updated_at) VALUES (?,?,?)", [
        ("jarvis_mood", dumps({"on": False}), now),
        ("ultron", dumps({"on": True}), now),
        ("theme", dumps({"preset": "arc_reactor", "accent": "#5ad2ff", "density": "compact"}), now),
    ])
    store = SettingsStore(db)
    await store.bootstrap()
    assert await store.get("orion_mood") == {"on": False}
    keys = await store.keys() if hasattr(store, "keys") else []
    rows = {r["key"] for r in await db.fetch_all("SELECT key FROM settings")}
    assert "jarvis_mood" not in rows and "ultron" not in rows
    theme = await store.get("theme")
    assert theme["preset"] == "orion" and theme["accent"] == "#ff3b30" and theme["density"] == "compact"
    del keys


async def test_a_colour_the_owner_picked_stays_theirs(db):
    from backend.db.settings_store import SettingsStore, dumps

    await db.execute("INSERT INTO settings (key, value, updated_at) VALUES (?,?,?)",
                     ("theme", dumps({"preset": "verdant", "accent": "#4fe0a8"}), "2026-12-01T00:00:00"))
    store = SettingsStore(db)
    await store.bootstrap()
    assert (await store.get("theme"))["preset"] == "verdant"


def test_the_default_theme_is_red_and_blue_can_still_be_asked_for():
    from backend.services import themes

    assert themes.DEFAULT_THEME == "orion" and themes.get("orion")["accent"] == "#ff3b30"
    assert themes.get("arc_reactor")["accent"] == "#ff3b30", "a theme saved as JARVIS's is ORION's red"
    assert themes.ALIASES["red"] == "orion" and themes.ALIASES["blue"] == "abyss"


def test_ultron_mode_is_gone():
    from backend.ai.tools import build_registry

    names = build_registry({}).names()
    assert not [n for n in names if "ultron" in n]
    import importlib.util

    assert importlib.util.find_spec("backend.services.ultron") is None


# -- signed in, paired and routines from before -----------------------------------------------------------------------
def test_a_phone_paired_as_jarvis_is_still_recognised():
    from backend.remote.devices import token_of

    class Request:
        def __init__(self, headers=None, cookies=None):
            self.headers, self.cookies = headers or {}, cookies or {}

    assert token_of(Request(headers={"x-jarvis-device": "k1"})) == "k1"
    assert token_of(Request(cookies={"jarvis_device": "k2"})) == "k2"
    assert token_of(Request(headers={"x-orion-device": "k3"}, cookies={"jarvis_device": "k2"})) == "k3"
    assert token_of(Request()) == ""


def test_a_routine_saved_with_jarvis_tool_names_still_runs(registry):
    from backend.ai.tools import build_registry

    full = build_registry({})
    assert full.get("check_jarvis_update") is full.get("check_orion_update") is not None


# -- the Startup shortcut ---------------------------------------------------------------------------------------------
def test_the_startup_shortcut_is_renamed_never_doubled(tmp_path, monkeypatch):
    import scripts.autostart as autostart

    monkeypatch.setattr(autostart, "startup_dir", lambda: tmp_path)
    (tmp_path / "JARVIS.lnk").write_text("shortcut")
    assert autostart.rename_old_shortcut()
    assert (tmp_path / "ORION.lnk").read_text() == "shortcut" and not (tmp_path / "JARVIS.lnk").exists()
    (tmp_path / "JARVIS.lnk").write_text("again")
    assert autostart.rename_old_shortcut()
    assert (tmp_path / "ORION.lnk").read_text() == "shortcut" and not (tmp_path / "JARVIS.lnk").exists()
    assert not autostart.rename_old_shortcut()


# -- "Orion", the wake word -------------------------------------------------------------------------------------------
QUIET = np.zeros(1280, dtype=np.int16) + 5
LOUD = (np.sin(np.arange(1280) / 3) * 3000).astype(np.int16)


def _speak(spotter, frames, settle=0.4):
    scores = []
    for frame in frames:
        scores.append(spotter.predict(frame)["orion"])
        time.sleep(0.004)
    end = time.time() + settle
    while time.time() < end:
        scores.append(spotter.predict(QUIET)["orion"])
        time.sleep(0.01)
    return scores


def test_the_name_at_the_start_of_what_is_said_wakes_it_and_keeps_the_command():
    from backend.voice.name_spotter import NameSpotter

    looked = []
    spotter = NameSpotter(lambda samples: looked.append(len(samples)) or "Orion, what time is it?")
    scores = _speak(spotter, [QUIET] * 8 + [LOUD] * 12 + [QUIET] * 6)
    assert max(scores) == 1.0 and sum(1 for s in scores if s) >= 2, "enough frames to fire the loop"
    assert spotter.after == "what time is it" and len(spotter.heard) >= 12
    assert len(looked) == 1 and looked[0] <= 16000 * 2.0, "only the opening is looked at"


@pytest.mark.parametrize("said", ["I told Orion about it", "what time is it", "", "the orientation is wrong"])
def test_talk_about_it_or_other_talk_does_not(said):
    from backend.voice.name_spotter import NameSpotter

    spotter = NameSpotter(lambda samples: said)
    assert max(_speak(spotter, [QUIET] * 8 + [LOUD] * 12 + [QUIET] * 6)) == 0.0


def test_a_knock_is_not_looked_at():
    from backend.voice.name_spotter import NameSpotter

    looked = []
    spotter = NameSpotter(lambda samples: looked.append(1) or "Orion")
    _speak(spotter, [QUIET] * 8 + [LOUD] + [QUIET] * 10)
    assert looked == []


def test_wake_up_orion_opens_it_instead_of_waiting_for_a_command():
    from backend.voice.name_spotter import NameSpotter

    opened = []
    spotter = NameSpotter(lambda samples: "Wake up, Orion.", on_phrase=lambda: opened.append(1))
    scores = _speak(spotter, [QUIET] * 8 + [LOUD] * 10 + [QUIET] * 6)
    assert opened == [1] and max(scores) == 0.0


def test_while_closed_something_short_said_gets_a_closer_look():
    from backend.voice.name_spotter import SpeechEnds

    ends = SpeechEnds()
    short = [ends.predict(f)["orion"] for f in [QUIET] * 8 + [LOUD] * 10 + [QUIET] * 6]
    assert max(short) == SpeechEnds.SCORE and short.count(SpeechEnds.SCORE) == 1
    talk = [ends.predict(f)["orion"] for f in [QUIET] * 8 + [LOUD] * 60 + [QUIET] * 6]
    assert max(talk) == 0.0, "a long stretch of talk isn't 'wake up, Orion'"


def test_the_wake_word_is_orion_and_jarvis_settings_become_it():
    from backend.voice import hotword, wake_phrase

    assert hotword.MODELS["orion"] is None and "hey_jarvis" not in hotword.MODELS
    assert hotword.OLD_MODELS["hey_jarvis"] == "orion"
    assert wake_phrase.called("Orion, play some music") == "play some music"
    assert wake_phrase.called("Hey O'Ryan, lights off") == "lights off"
    assert wake_phrase.is_wake_phrase("Wake up, Orion")


def test_orion_is_said_as_a_word_not_spelt_out():
    from backend.services.shortcut_keys import speakable

    assert "ORION" not in speakable("ORION is ready.") and "Orion" in speakable("ORION is ready.")


def test_the_pages_carry_over_what_a_screen_kept_as_jarvis():
    from pathlib import Path

    main = Path("frontend/src/main.tsx").read_text(encoding="utf-8")
    assert main.splitlines()[0].startswith("import './lib/rebrand'"), "first, before anything reads storage"
    shim = Path("frontend/src/lib/rebrand.ts").read_text(encoding="utf-8")
    assert "JarvisNative" in shim and "localStorage" in shim
    data = json.loads(Path("frontend/public/manifest.webmanifest").read_text(encoding="utf-8"))
    assert data["name"] == "ORION"


# -- what must keep JARVIS's name: data already sealed with it ------------------------------------------------------
def test_the_keys_of_what_is_already_encrypted_are_unchanged():
    """Renamed, these would lock ORION out of every sealed key, token, recovery code and stored fingerprint."""
    from pathlib import Path

    assert 'entropy = b"jarvis-local-secret"' in Path("backend/core/secrets.py").read_text(encoding="utf-8")
    vault = Path("backend/security/vault.py").read_text(encoding="utf-8")
    assert '_RECOVERY_AAD = b"jarvis recovery v1"' in vault and 'b"jarvis fingerprint v1"' in vault


def test_a_build_started_as_jarvis_keeps_its_hidden_folder(tmp_path):
    from backend.autonomy.session import adopt_hidden

    (tmp_path / ".jarvis").mkdir()
    (tmp_path / ".jarvis" / "run.json").write_text("{}")
    hidden = adopt_hidden(tmp_path)
    assert hidden.name == ".orion" and (hidden / "run.json").exists() and not (tmp_path / ".jarvis").exists()
    assert adopt_hidden(tmp_path) == hidden


async def test_snapshots_taken_as_jarvis_are_still_listed(tmp_path):
    import subprocess

    from backend.services import snapshots

    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    run = lambda *a: subprocess.run(["git", *a], cwd=repo_dir, capture_output=True, text=True, check=True).stdout.strip()
    run("init", "-q")
    (repo_dir / "a.txt").write_text("x")
    run("add", "a.txt")
    tree = run("write-tree")
    commit = run("-c", "user.name=t", "-c", "user.email=t@t", "commit-tree", tree, "-m", "[.]: before")
    run("update-ref", "refs/jarvis/snapshots/0003", commit)

    class Repo:
        top = repo_dir

    await snapshots._adopt_old_refs(Repo())
    assert run("for-each-ref", "--format=%(refname)", "refs/orion/snapshots/") == "refs/orion/snapshots/0003"
    assert run("for-each-ref", "--format=%(refname)", "refs/jarvis/snapshots/") == ""


def test_an_automation_saved_on_a_jarvis_event_still_fires():
    from types import SimpleNamespace

    from backend.automations.engine import AutomationEngine

    engine = AutomationEngine.__new__(AutomationEngine)
    event = SimpleNamespace(type="orion.speaking.start", data={})
    assert engine._trigger_matches({"kind": "event", "event": "jarvis.speaking.start"}, event)
    assert engine._trigger_matches({"kind": "event", "event": "jarvis.*"}, event)
    assert not engine._trigger_matches({"kind": "event", "event": "jarvis.sleep"}, event)


def test_a_database_that_cant_be_moved_is_still_the_one_used(tmp_path, monkeypatch):
    """Something still had jarvis.db open: nothing moves, and ORION opens jarvis.db, not a new empty orion.db."""
    import os

    from backend.core import rebrand

    for name in ("jarvis.db", "jarvis.db-wal", "jarvis.db-shm"):
        (tmp_path / name).write_text(name)
    real = os.replace

    def locked(old, new):
        if str(old).endswith("jarvis.db"):
            raise PermissionError("in use")
        return real(old, new)

    monkeypatch.setattr(rebrand.os, "replace", locked)
    assert rebrand.migrate_data(tmp_path) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["jarvis.db", "jarvis.db-shm", "jarvis.db-wal"]
    assert rebrand.db_file(tmp_path).name == "jarvis.db"
    monkeypatch.setattr(rebrand.os, "replace", real)
    assert sorted(rebrand.migrate_data(tmp_path)) == ["jarvis.db", "jarvis.db-shm", "jarvis.db-wal"]
    assert (tmp_path / "orion.db-wal").read_text() == "jarvis.db-wal" and rebrand.db_file(tmp_path).name == "orion.db"


def test_a_fresh_install_gets_orion_db(tmp_path):
    from backend.core import rebrand

    assert rebrand.migrate_data(tmp_path) == [] and rebrand.db_file(tmp_path).name == "orion.db"


def test_the_wake_up_shortcut_made_as_jarvis_is_adopted_or_removed(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from backend.services import wake_up

    made = []
    monkeypatch.setattr(wake_up, "startup_folder", lambda: tmp_path)
    monkeypatch.setattr(wake_up, "make_shortcut", lambda target, args, link: made.append(link.name) or True)
    service = wake_up.WakeUp.__new__(wake_up.WakeUp)
    service._command = lambda: ["pythonw.exe", "-m", "backend.voice.wake_listener"]
    (tmp_path / "JARVIS wake-up.lnk").write_text("old")
    service._shortcut(False)
    assert not (tmp_path / "JARVIS wake-up.lnk").exists() and not (tmp_path / "ORION wake-up.lnk").exists()
    (tmp_path / "JARVIS wake-up.lnk").write_text("old")
    service._shortcut(True)
    assert not (tmp_path / "JARVIS wake-up.lnk").exists() and made == ["ORION wake-up.lnk"]
