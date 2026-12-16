"""2.1 item 27: a recovery code brings back the encrypted conversations, memories and notes after a Windows reset."""
from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from backend.security import vault

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="the data key is sealed with Windows DPAPI")


class _Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value):
        self.values[key] = json.loads(json.dumps(value))     # stored as JSON, like the real settings


@pytest.fixture(autouse=True)
def _fresh_vault():
    """Each test starts with no open vault and leaves none behind."""
    before, locked = vault._active, dict(vault._locked)
    vault.activate(None)
    vault._locked.clear()
    vault._wrong.update(count=0, until=0.0)
    yield
    vault._active = before
    vault._locked.clear()
    vault._locked.update(locked)


def _run(coro):
    """Run one coroutine on a loop of its own (asyncio.run would leave no current loop for later tests)."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# -- the code ---------------------------------------------------------------------------------------------
def test_a_code_is_four_fives_of_unmistakable_characters():
    code = vault.make_code()
    assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{5}(?:-[0-9A-HJKMNP-TV-Z]{5}){3}", code)
    assert vault.make_code() != code


def test_the_code_is_read_however_it_is_typed():
    assert vault.tidy_code("abcde-12345-fghjk-67890") == "ABCDE12345FGHJK67890"
    assert vault.tidy_code(" ABCDE 12345 FGHJK 67890 ") == "ABCDE12345FGHJK67890"
    assert vault.tidy_code("ABCDO-12345-FGHJK-6789I") == "ABCD012345FGHJK67891"     # O read as 0, I as 1
    assert vault.tidy_code("too short") == "" and vault.tidy_code("ABCDE-12345-FGHJK-6789U") == ""


def test_the_key_comes_back_only_with_the_right_code_and_the_code_is_not_kept():
    key = b"k" * 32
    code = vault.make_code()
    kept = vault.lock_with_code(key, code)
    assert vault.open_with_code(kept, code.lower()) == key
    assert vault.tidy_code(code) not in json.dumps(kept) and code not in json.dumps(kept)
    other = vault.make_code()
    with pytest.raises(ValueError, match="doesn't open"):
        vault.open_with_code(kept, other)
    with pytest.raises(ValueError, match="isn't a recovery code"):
        vault.open_with_code(kept, "hello")


# -- a Windows reset, and back ------------------------------------------------------------------------------
@windows_only
def test_after_a_windows_reset_the_code_brings_everything_back():
    store = _Store()

    async def scenario():
        vault.activate(await vault.open_vault(store))           # first start: a data key, sealed for this account
        assert vault.active()
        note = vault.protect("my private note")
        assert note.startswith(vault.PREFIX)
        code = await vault.make_recovery(store)
        status = await vault.recovery_status(store)
        assert status["has_code"] and not status["locked"] and code not in json.dumps(store.values)

        # Windows is reset: the sealed key can't be opened by the new account.
        stored = dict(await store.get("vault"))
        stored["key"] = "dpapi:" + base64.b64encode(b"sealed by an account that's gone").decode()
        await store.set("vault", stored)
        vault.activate(None)
        assert await vault.open_vault(store) is None
        assert vault.locked() == {"recoverable": True}
        assert vault.reveal(note) == note                       # still unreadable
        assert (await vault.recovery_status(store))["locked"]

        with pytest.raises(ValueError):
            await vault.recover(store, None, vault.make_code())    # a wrong code changes nothing
        assert not vault.active()

        done = await vault.recover(store, None, code)
        assert done["already"] is False and vault.active() and vault.locked() == {}
        assert vault.reveal(note) == "my private note"

        # Sealed for this account now: the next start opens it without the code.
        vault.activate(None)
        reopened = await vault.open_vault(store)
        assert reopened is not None and reopened.decrypt(note) == "my private note"
        assert (await vault.recovery_status(store))["has_code"], "the same code still works later"

    _run(scenario())


@windows_only
def test_no_code_made_means_locked_for_good_and_said_so():
    store = _Store()

    async def scenario():
        await vault.open_vault(store)
        stored = dict(await store.get("vault"))
        stored["key"] = "dpapi:" + base64.b64encode(b"gone").decode()
        await store.set("vault", stored)
        assert await vault.open_vault(store) is None
        assert vault.locked() == {"recoverable": False}
        with pytest.raises(ValueError, match="no recovery code"):
            await vault.recover(store, None, vault.make_code())

    _run(scenario())


def test_wrong_codes_in_a_row_bring_a_pause():
    store = _Store()

    async def scenario():
        await store.set("vault", {"key": "x", "recovery": vault.lock_with_code(b"k" * 32, vault.make_code())})
        for _ in range(vault.TRIES):
            with pytest.raises(ValueError, match="doesn't open"):
                await vault.recover(store, None, vault.make_code())
        with pytest.raises(ValueError, match="Too many wrong codes"):
            await vault.recover(store, None, vault.make_code())

    _run(scenario())


def test_no_code_can_be_made_while_locked():
    vault._locked.update({"recoverable": True})
    with pytest.raises(RuntimeError, match="recovery code first"):
        _run(vault.make_recovery(_Store()))


# -- never in the chat ---------------------------------------------------------------------------------------
def test_what_is_said_reaches_the_recovery_tool():
    from backend.ai.tools.privacy_tools import recovery_said

    assert recovery_said("make a recovery code") == ("recovery_code", {"action": "make"})
    assert recovery_said("Jarvis, give me a new recovery code") == ("recovery_code", {"action": "make"})
    assert recovery_said("use my recovery code") == ("recovery_code", {"action": "use"})
    assert recovery_said("get my conversations back") == ("recovery_code", {"action": "use"})
    assert recovery_said("do I have a recovery code?") == ("recovery_code", {"action": "status"})
    assert recovery_said("my recovery code is ABCDE-12345-FGHJK-67890") == (
        "recovery_code", {"action": "use", "typed": True})
    assert recovery_said("bring the laundry back in") is None


def test_a_code_typed_in_the_chat_is_pointed_elsewhere_and_never_repeated():
    from backend.ai.tools import privacy_tools
    from backend.ai.tools import registry as reg

    store = _Store()
    registry = reg.ToolRegistry(reg.ToolContext(settings_store=store))
    privacy_tools.register(registry)
    vault._locked.update({"recoverable": True})
    result = _run(registry.get("recovery_code").handler(registry.context, action="use", typed=True))
    assert result.ok and "don't type the recovery code in the chat" in result.message
    assert not re.search(r"[0-9A-Z]{5}-[0-9A-Z]{5}", result.message)


def test_a_code_never_reaches_a_model_or_the_log():
    from backend.core.screening import screener

    cleaned, counts = screener.strip_credentials("here it is: ABCDE-12345-FGHJK-67890 thanks")
    assert "ABCDE" not in cleaned and counts == {"recovery_code": 1}
    assert screener.strip_credentials("a well-known sort-of thing")[1] == {}


def test_making_and_using_a_code_only_happen_at_the_pc():
    source = (ROOT / "backend" / "api" / "security_routes.py").read_text(encoding="utf-8")
    make = source.split("async def recovery_make(", 1)[1].split("@router", 1)[0]
    use = source.split("async def recovery_use(", 1)[1].split("@router", 1)[0]
    assert make.index('_at_pc_only(request, "Making a recovery code")') < make.index("make_recovery(")
    assert use.index('_at_pc_only(request, "Using the recovery code")') < use.index("vault.recover(")


def test_the_chat_box_keeps_a_pasted_code_out_of_the_chat():
    bar = (FRONTEND / "src" / "components" / "CommandBar.tsx").read_text(encoding="utf-8")
    submit = bar.split("const submit = useCallback(", 1)[1]
    assert submit.index("recoveryCodeIn(trimmed)") < submit.index("void send(trimmed, source)")
    section = (FRONTEND / "src" / "components" / "panels" / "SecurityExtras.tsx").read_text(encoding="utf-8")
    assert "export function RecoverySection" in section and "takeRecoveryCode()" in section


@pytest.mark.skipif(shutil.which("node") is None or not (FRONTEND / "node_modules").exists(),
                    reason="needs node and an installed frontend (npm install --prefix frontend)")
def test_the_page_spots_a_code_like_the_pc(tmp_path):
    built = subprocess.run(
        ["npx", "esbuild", "src/lib/recovery.ts", "--bundle", "--format=cjs", "--platform=node",
         f"--outfile={tmp_path / 'recovery.cjs'}"],
        cwd=FRONTEND, capture_output=True, text=True, shell=(shutil.which("npx.cmd") is not None))
    assert built.returncode == 0, built.stdout + built.stderr
    cases = ["abcde-12345-fghjk-67890", "my code: ABCDE-12345-FGHJK-67890.", "call me at 555-1234", "x-ABCDE-12345-FGHJK-67890"]
    script = tmp_path / "check.cjs"
    script.write_text(f"const r = require({str(tmp_path / 'recovery.cjs')!r});\n"
                      f"console.log(JSON.stringify({cases!r}.map((c) => r.recoveryCodeIn(c))));\n", encoding="utf-8")
    ran = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert ran.returncode == 0, ran.stdout + ran.stderr
    assert json.loads(ran.stdout.strip().splitlines()[-1]) == [
        "ABCDE-12345-FGHJK-67890", "ABCDE-12345-FGHJK-67890", "", ""]


def test_setup_offers_a_recovery_code_once_its_encrypted():
    """2.1 (second list): the first setup offers the code before it closes -- encrypted, none made yet, at the PC."""
    setup = Path(__file__).resolve().parents[1] / "frontend" / "src" / "components" / "SetupScreen.tsx"
    if not setup.exists():
        pytest.skip("this copy has no setup screen")
    text = setup.read_text(encoding="utf-8")
    assert "<RecoverySection />" in text and "'/security/recovery'" in text
    assert "recovery.encrypted && !recovery.has_code && !recovery.locked && recovery.at_pc" in text
