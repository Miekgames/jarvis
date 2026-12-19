"""2.4, part 1: everyday words JARVIS's own rules used to stop, "undo that", and a screen that survives a restart."""
from __future__ import annotations

import asyncio
import time

import pytest

from backend.ai.tools import stage_tools
from backend.ai.tools.about_tools import about_said
from backend.ai.tools.registry import ToolContext, ToolRegistry, fail, ok
from backend.ai.understand import asked_for, carries_on, is_about
from backend.services import last_action, stage_board
from backend.services.web import _stem, on_topic


@pytest.fixture(autouse=True)
def _fresh():
    def wipe():
        last_action.reset()
        stage_board._last = stage_board._cleared = stage_board._db = stage_board._saving = None
        stage_board._shown_at = stage_board._cleared_at = 0.0
    wipe()
    yield
    wipe()


BOARD = {"id": "b1", "title": "Results", "panels": [{"kind": "text", "title": "One", "text": "x"}]}


# -- what the owner may ask for, in everyday words --------------------------------------------------------------
@pytest.mark.parametrize("tool, said", [
    ("screen_view", "put that away"), ("screen_view", "get rid of that"), ("screen_view", "bring that back"),
    ("jarvis_mood", "stop being so sleepy"), ("jarvis_mood", "act like it's morning"), ("jarvis_mood", "be sleepy"),
    ("jarvis_mood", "night mode"),
    ("summarise_inbox", "anything new from Sam?"), ("summarise_inbox", "did anyone write to me today?"),
    ("my_images", "show me what you drew"), ("navigation_view", "how far is Chicago"),
    ("about_me", "what's my favorite color"), ("tell_about_me", "my favorite color is green, remember that"),
    ("tell_about_me", "is my birthday march 3? remember that"),
    ("create_document", "write me a story and put it on my desktop"), ("make_page", "make me a habit app"),
    ("jarvis_update_alerts", "stop telling me about new jarvis stuff"),
])
def test_everyday_words_get_through(tool, said):
    assert asked_for(tool, said)
    assert asked_for(tool, said.replace("'", "’"))                 # the phone's curly quotes


@pytest.mark.parametrize("tool, said", [
    ("summarise_inbox", "what's the capital of France"), ("navigation_view", "how far is the moon"),
    ("navigation_view", "how far along is the download"), ("make_page", "what's a good habit to have"),
    ("my_images", "what colour is the sky"), ("create_document", "tell me a story"),
    ("about_me", "what's a good colour for a kitchen"), ("jarvis_update_alerts", "what's new in the news"),
])
def test_other_words_still_dont(tool, said):
    assert not asked_for(tool, said)


@pytest.mark.parametrize("tool, said, last, through", [
    ("screen_view", "and that one too", "screen_view", True), ("timer", "make it 10 more", "timer", True),
    ("screen_view", "and that one too", "weather", False),                   # the last thing was something else
    ("send_email", "send that again", "send_email", False),                  # never for something sent
    ("timer", "that was the best film I have seen in years and years", "timer", False),
    ("timer", "", "timer", False), ("timer", "that", "", False),
])
def test_a_short_follow_up_carries_on(tool, said, last, through):
    assert carries_on(tool, said, last) is through


@pytest.mark.parametrize("tool, said", [
    ("volume_control", "it's too loud"), ("volume_control", "I can't hear you"), ("volume_control", "I can’t hear you"),
    ("smart_home_control", "it's too dark in here"), ("smart_home_control", "I'm cold"),
    ("smart_home_control", "it's freezing in here"),
])
def test_what_a_complaint_is_about(tool, said):
    class Tool:
        name, description, category = tool, "", ""
    assert is_about(Tool(), said)


# -- the screen: "that" is the board only while it's the latest thing -------------------------------------------
@pytest.mark.parametrize("said", ["close the results", "hide the board", "put the results away", "hide the results please"])
def test_the_board_by_name(said):
    assert stage_tools.stage_said(said) == ("screen_view", {"action": "clear"})


@pytest.mark.parametrize("said, action", [("put that away", "clear"), ("get rid of that", "clear"), ("tidy up", "tidy"),
                                          ("take that off the screen", "clear"), ("close it", "clear")])
def test_that_is_the_board_while_one_is_up(said, action):
    assert stage_tools.stage_said(said) is None                    # nothing up: the words mean something else
    stage_board.show(dict(BOARD))
    assert stage_tools.stage_said(said) == ("screen_view", {"action": action})
    last_action.note(last_action.Action("set_reminder", "Reminder set", added=True, at=time.monotonic() + 1))
    assert stage_tools.stage_said(said) is None                    # something newer was done: "that" is that


def test_bring_that_back_after_clearing():
    assert stage_tools.stage_said("bring that back") is None
    stage_board.show(dict(BOARD))
    stage_board.clear()
    assert stage_tools.stage_said("bring that back") == ("screen_view", {"action": "back"})


@pytest.mark.parametrize("said, mode", [("stop being so sleepy", "day"), ("act like it's morning", "morning"),
                                        ("be sleepy", "night"), ("act like it’s morning", "morning")])
def test_moods_in_other_words(said, mode):
    assert stage_tools.stage_said(said) == ("jarvis_mood", {"mode": mode})


@pytest.mark.parametrize("said", ["be there at 5", "act on that email", "stop being late", "be a doll and get the lights"])
def test_not_every_be_is_a_mood(said):
    assert stage_tools.stage_said(said) is None


def test_a_favourite_with_remember_that():
    assert about_said("my favorite color is green, remember that") == (
        "tell_about_me", {"topic": "anything", "text": "my favorite color is green"})
    assert about_said("remember that") is None


# -- words with the same root -----------------------------------------------------------------------------------
@pytest.mark.parametrize("words", [("leaky", "leaking", "leaks", "leaked"), ("fixed", "fixing", "fixes"),
                                   ("running", "runs"), ("batteries", "battery")])
def test_one_root(words):
    assert len({_stem(w) for w in words}) == 1


@pytest.mark.parametrize("asked, title, kept", [
    ("leaky faucet", "How to fix a leaking tap", True), ("leaky sink", "How to fix a leaking sink", True),
    ("leaky sink", "The history of jazz piano", False),
])
def test_the_leaky_faucet(asked, title, kept):
    found = on_topic(asked, [{"title": title, "snippet": "", "url": "https://example.com"}])
    assert bool(found) is kept


# -- the board, kept ------------------------------------------------------------------------------------------
async def test_the_board_survives_a_restart(db):
    await stage_board.load(db)
    stage_board.show(dict(BOARD))
    await stage_board.saved()
    raw = await db.fetch_all_raw("SELECT value FROM saved_state")
    assert raw and (raw[0]["value"].startswith("enc") or "Results" in raw[0]["value"])
    stage_board._last = None                                       # the restart
    await stage_board.load(db)
    assert stage_board.last()["title"] == "Results"
    stage_board.clear()
    await stage_board.saved()
    stage_board._last = stage_board._cleared = None
    await stage_board.load(db)
    assert stage_board.last() is None                              # cleared stays cleared
    assert stage_board.bring_back() and stage_board.last()["title"] == "Results"
    await stage_board.saved()


async def test_the_last_change_to_the_board_is_the_one_kept(db):
    await stage_board.load(db)
    for n in range(6):
        stage_board.show({**BOARD, "id": f"b{n}", "title": f"Board {n}"})
    await stage_board.saved()
    stage_board._last = None
    await stage_board.load(db)
    assert stage_board.last()["title"] == "Board 5"


async def test_a_broken_saved_board_is_no_board(db):
    await db.execute("INSERT INTO saved_state (key, value, updated_at) VALUES ('stage_board', 'not json', '')")
    await stage_board.load(db)
    assert stage_board.last() is None


# -- undo that ------------------------------------------------------------------------------------------------
def _registry(**services):
    from backend.ai.tools import build_registry

    return build_registry(services)


@pytest.fixture
async def jarvis(db, settings_store):
    from backend.services.checklists import Checklists
    from backend.services.countdowns import Countdowns

    services = {"db": db, "settings_store": settings_store, "checklists": Checklists(db), "countdowns": Countdowns(db)}
    return ToolContext(**services), services


async def _do(context, tool, arguments, work, message):
    """One command, the way registry.dispatch runs it."""
    held = await last_action.before(tool, arguments, context)
    data = await work()
    await last_action.done(tool, arguments, ok(data, message), held, context)


async def test_undo_takes_back_what_was_added(jarvis):
    context, services = jarvis
    lists = services["checklists"]
    groceries = await lists.create("Groceries", ["milk"])
    await _do(context, "add_to_checklist", {}, lambda: lists.add(groceries["id"], ["eggs", "bread"]), "Added eggs and bread to Groceries.")
    assert last_action.undo_said("undo that") == {}
    assert last_action.undo_said("get rid of that") == {}          # something was added: it can go
    done, said = await last_action.undo()
    assert done and "Added eggs and bread to Groceries" in said
    assert [i["text"] for i in (await lists.get(groceries["id"]))["items"]] == ["milk"]


async def test_undo_one_thing_on_a_list_that_has_moved_on(jarvis):
    """Ticking milk off by hand doesn't stop "undo that" from taking the eggs off again."""
    context, services = jarvis
    lists = services["checklists"]
    made = await lists.create("Groceries", ["milk"])
    await _do(context, "add_to_checklist", {}, lambda: lists.add(made["id"], ["eggs"]), "Added eggs to Groceries.")
    await lists.set_done(made["id"], made["items"][0]["id"], True)
    assert (await last_action.undo())[0]
    assert [(i["text"], bool(i["done"])) for i in (await lists.get(made["id"]))["items"]] == [("milk", True)]


async def test_undo_through_the_real_commands(db, settings_store):
    """Dispatched and undone the way a chat does it, from the database up."""
    from backend.services.checklists import Checklists

    registry = _registry(db=db, settings_store=settings_store, checklists=Checklists(db))
    made = await registry.dispatch("make_checklist", {"title": "Party", "items": ["cake", "candles"]})
    assert made.ok, made.message
    undone = await registry.dispatch("undo_that", {})
    assert undone.ok and await Checklists(db).all() == []
    nothing = await registry.dispatch("undo_that", {})
    assert not nothing.ok and "nothing to undo" in nothing.message


async def test_background_work_is_never_the_that(db, settings_store):
    from backend.services.checklists import Checklists

    registry = _registry(db=db, settings_store=settings_store, checklists=Checklists(db))
    assert (await registry.dispatch("make_checklist", {"title": "Auto", "items": ["x"]}, task_id="t1")).ok
    assert last_action.latest() is None


async def test_undo_brings_back_what_was_removed_with_everything_in_it(jarvis):
    context, services = jarvis
    lists = services["checklists"]
    made = await lists.create("Packing", ["socks", "charger"])
    await lists.set_done(made["id"], made["items"][0]["id"], True)
    await _do(context, "delete_checklist", {}, lambda: lists.delete(made["id"]), "Deleted the Packing list.")
    assert last_action.undo_said("bring that back") == {} and last_action.undo_said("get rid of that") is None
    done, _said = await last_action.undo()
    back = await lists.get(made["id"])
    assert done and [(i["text"], bool(i["done"])) for i in back["items"]] == [("socks", True), ("charger", False)]


async def test_undo_leaves_alone_what_has_changed_since(jarvis):
    context, services = jarvis
    lists = services["checklists"]
    made = await lists.create("Trip", ["tickets"])
    item = made["items"][0]["id"]
    await _do(context, "check_off", {}, lambda: lists.set_done(made["id"], item, True), "Ticked off tickets.")
    await lists.edit_item(made["id"], item, "plane tickets")
    done, said = await last_action.undo()
    assert not done and "changed again since" in said
    assert (await lists.get(made["id"]))["items"][0]["text"] == "plane tickets"


async def test_undo_twice_goes_back_two_steps(jarvis):
    context, services = jarvis
    lists = services["checklists"]
    for title in ("One", "Two"):
        await _do(context, "make_checklist", {}, lambda t=title: lists.create(t, ["x"]), f"Made {title}.")
    assert (await last_action.undo())[0] and [c["title"] for c in await lists.all()] == ["One"]
    assert (await last_action.undo())[0] and await lists.all() == []
    done, said = await last_action.undo()
    assert not done and "nothing to undo" in said


async def test_undo_a_setting(jarvis):
    context, services = jarvis
    store = services["settings_store"]
    before = await store.get("mood", {})
    await _do(context, "jarvis_mood", {"mode": "night"}, lambda: store.set("mood", {"mode": "night"}), "Night mood.")
    assert (await last_action.undo())[0]
    assert (await store.get("mood", {})) == (before or {})


async def test_an_email_cant_be_undone_and_says_so(jarvis):
    context, services = jarvis
    lists = services["checklists"]
    await _do(context, "make_checklist", {}, lambda: lists.create("Later", ["x"]), "Made the Later list.")

    async def sent():
        return {}
    await _do(context, "send_email", {}, sent, "Sent it to Sam.")
    done, said = await last_action.undo()
    assert not done and "can't be called back" in said and "Made the Later list" in said
    assert len(await lists.all()) == 1                             # it never quietly undid something older
    assert last_action.undo_said("undo the one before") == {"before": True}
    done, _said = await last_action.undo(skip_stuck=True)
    assert done and await lists.all() == []


async def test_looking_something_up_isnt_something_to_undo(jarvis):
    context, _services = jarvis

    async def look():
        return {}
    await _do(context, "weather", {}, look, "It's raining.")
    assert last_action.latest() is None
    assert last_action.undo_said("undo that") is None              # falls through to the settings' own undo


async def test_a_command_that_failed_isnt_something_to_undo(jarvis):
    context, _services = jarvis
    held = await last_action.before("set_reminder", {}, context)
    await last_action.done("set_reminder", {}, fail("No time given."), held, context)
    assert last_action.latest() is None


async def test_undo_is_about_the_last_hour(jarvis, monkeypatch):
    last_action.note(last_action.Action("set_reminder", "Reminder set", added=True, at=time.monotonic() - 3700))
    assert last_action.latest() is None and last_action.undo_said("undo that") is None


async def test_lights_go_back_to_how_they_were():
    class Home:
        async def states(self, _domain=None):
            return [{"entity_id": "light.desk", "state": "on", "attributes": {"brightness": 120}}]

    class Integrations:
        def get(self, _key):
            return Home()
    ran = []

    class Registry:
        async def dispatch(self, tool, arguments):
            ran.append((tool, arguments))
            return ok({}, "sent")
    context = ToolContext(integrations=Integrations())
    arguments = {"entity_id": "light.desk", "action": "turn_off"}
    held = await last_action.before("smart_home_control", arguments, context)
    await last_action.done("smart_home_control", arguments, ok({}, "light.desk: turn off sent."), held, context, Registry())
    done, said = await last_action.undo()
    assert done and "back on" in said
    assert ran == [("smart_home_control", {"entity_id": "light.desk", "action": "turn_on", "brightness": 120})]


async def test_a_deleted_file_goes_back_where_it_was(tmp_path, settings):
    from backend.services.files import FileService

    service = FileService(settings)
    folder = tmp_path / "notes"
    folder.mkdir()
    note = folder / "plan.txt"
    note.write_text("the plan", encoding="utf-8")
    gone = await service.delete(str(note))
    assert not note.exists()
    note.write_text("a new plan", encoding="utf-8")
    with pytest.raises(FileExistsError):
        await service.restore(gone["recoverable_at"], to=str(note))       # never over the file there now
    assert note.read_text(encoding="utf-8") == "a new plan"
    note.unlink()
    await service.restore(gone["recoverable_at"], to=str(note))
    assert note.read_text(encoding="utf-8") == "the plan"


@pytest.mark.parametrize("said, meant", [
    ("undo that", True), ("Undo", True), ("oops, undo that", True), ("take that back", True), ("put it back", True),
    ("can you undo that please", True), ("undo the last thing you did", True), ("turn it back", True),
    ("undo that edit", False), ("undo the last change to the landlord letter", False), ("undo the last update", False),
    ("undo the restore", False), ("undo the settings restore", False), ("put that book back on the shelf", False),
])
def test_the_words_for_undo(said, meant):
    last_action.note(last_action.Action("change_setting", "The theme is blue"))
    assert (last_action.undo_said(said) is not None) is meant


def test_every_command_named_for_undo_exists():
    registry = _registry()
    names = {tool.name for tool in registry.all()}
    named = set(last_action.TABLES) | last_action.SETTINGS | set(last_action.CANT) | last_action.DOES | set(last_action._SPECIAL)
    # A copy without "edit yourself" has none of its commands, so those two can't have run there either.
    assert named - names == (set() if "edit_yourself" in names else {"apply_edit", "undo_edit"})


def test_every_table_named_for_undo_exists_and_has_its_key(tmp_path):
    from backend.db.database import Database

    database = Database(tmp_path / "t.db")
    database.connect_sync()
    for table in sorted({t for tables in last_action.TABLES.values() for t in tables}):
        columns = {c["name"] for c in database.fetch_all_sync(f"PRAGMA table_info({table})")}
        assert last_action._key(table) in columns, table
    asyncio.run(database.close())
