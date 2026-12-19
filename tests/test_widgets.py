"""Widgets on the main screen (2.4): keeping them, arranging them, asking for them, and the timers they show."""
from __future__ import annotations

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools.widget_tools import countdown_to, names_a_widget, widget_match
from backend.ai.understand import asked_for
from backend.services import last_action, timers
from backend.services import widgets as w
from backend.services.checklists import Checklists
from backend.services.countdowns import Countdowns
from backend.services.custom_pages import CustomPages


class _Model:
    """Stands in for the AI: gives back one design."""
    def __init__(self, reply='{"title": "Reading", "parts": [{"kind": "log", "label": "Books", "fields": [{"name": "Title"}]}]}'):
        self.reply, self.asked = reply, []

    async def ask(self, prompt, **_kw):
        self.asked.append(prompt)
        return self.reply


@pytest.fixture
async def jarvis(db, settings_store, scheduler):
    last_action.reset()
    services = {"db": db, "settings_store": settings_store, "widgets": w.Widgets(db), "custom_pages": CustomPages(db),
                "checklists": Checklists(db), "countdowns": Countdowns(db), "scheduler": scheduler, "orchestrator": _Model()}
    yield build_registry(services), services
    last_action.reset()


async def _say(jarvis, words):
    """What saying it does: matched without the model, then run."""
    registry, _services = jarvis
    found = await widget_match(words, registry.context)
    assert found is not None, f"“{words}” wasn't taken as a widget command"
    return await registry.dispatch(*found)


# -- the grid --------------------------------------------------------------------------------------------------
def test_a_fresh_jarvis_has_no_widgets_and_every_kind_fits():
    for name, kind in w.KINDS.items():
        assert w.fits(name, kind.w, kind.h) == (kind.w, kind.h)
        assert w.fits(name, 0, 0) == (kind.min_w, kind.min_h)
        wide, high = w.fits(name, 99, 99)
        assert wide <= w.MAX_W and wide * high <= w.MAX_CELLS


def test_new_ones_fill_the_sides_and_never_the_core():
    taken = []
    while True:
        spot = w.free_spot(taken, 3, 2)
        if spot is None:
            break
        assert not w.on_core(spot[0], 3)
        taken.append({"x": spot[0], "y": spot[1], "w": 3, "h": 2})
    assert len(taken) == 8                                       # four down each side
    assert not any(w.overlap(a, b) for i, a in enumerate(taken) for b in taken[i + 1:])
    assert taken[0]["x"] == 9 and taken[4]["x"] == 0             # the right side first, then the left


def test_a_tall_screen_has_more_places():
    full = [{"x": x, "y": y, "w": 4, "h": 4} for x in (0, 8) for y in (0, 4)]
    assert w.free_spot(full, 3, 2) is None
    assert w.free_spot(full, 3, 2, rows=16) == (9, 8)
    assert w.free_spot([], 3, 2, w.corner("bottom left", 3, 2, rows=16), 16) == (0, 14)
    assert w.where_words(0, 6, 3, 2) == "on the left, near the bottom" and w.where_words(0, 6, 3, 2, 16) == "on the left"


@pytest.mark.parametrize("where, spot", [("top left", (0, 0)), ("bottom right", (9, 6)), ("left", (0, 0)), ("right", (9, 0))])
def test_asking_for_a_corner(where, spot):
    assert w.free_spot([], 3, 2, w.corner(where, 3, 2)) == spot


@pytest.mark.parametrize("words, kind", [
    ("weather", "weather"), ("my timers", "timers"), ("the clock", "clock"), ("countdown", "countdowns"), ("to-do list", "checklist"),
    ("next appointment", "event"), ("calendar", "event"), ("spotify", "music"), ("sticky note", "note"), ("system stats", "stats"),
    ("cpu", "stats"), ("tally counter", "counter"), ("pushups", None), ("", None), ("game", None),
])
def test_the_names_people_use(words, kind):
    assert w.kind_of(words) == kind


# -- kept --------------------------------------------------------------------------------------------------------
async def test_they_are_kept_and_sealed(db):
    shelf = w.Widgets(db)
    assert await shelf.all() == []
    made = await shelf.add("note", title="Locker", settings={"text": "the code is 1234"})
    again = await w.Widgets(db).get(made["id"])                  # as after a restart
    assert again["title"] == "Locker" and again["settings"] == {"text": "the code is 1234"}
    raw = (await db.fetch_all_raw("SELECT title, settings FROM widgets"))[0]
    from backend.security import vault

    if vault.reveal(raw["settings"]) != raw["settings"]:         # this machine can seal them
        assert "1234" not in raw["settings"] and "Locker" not in raw["title"]


async def test_one_clock_is_enough_but_notes_can_be_many(db):
    shelf = w.Widgets(db)
    await shelf.add("clock")
    with pytest.raises(w.WidgetError, match="already on your screen"):
        await shelf.add("clock")
    assert (await shelf.add("note"))["id"] != (await shelf.add("note"))["id"]
    with pytest.raises(w.WidgetError):
        await shelf.add("rocket")


async def test_moving_one_onto_another_makes_room(db):
    shelf = w.Widgets(db)
    first, second = await shelf.add("clock"), await shelf.add("weather")
    moved = await shelf.settle(second["id"], first["x"], first["y"], 3, 2)
    assert (moved["x"], moved["y"]) == (first["x"], first["y"])
    other = await shelf.get(first["id"])
    assert not w.overlap(moved, other) and not w.on_core(other["x"], other["w"])


async def test_too_big_or_off_the_edge_is_put_right(db):
    shelf = w.Widgets(db)
    made = await shelf.add("clock")
    big = await shelf.settle(made["id"], 50, 99, 40, 40)
    assert big["w"] <= w.MAX_W and big["x"] + big["w"] <= w.COLUMNS and big["w"] * big["h"] <= w.MAX_CELLS
    small = await shelf.settle(made["id"], -5, -5, 0, 0)
    assert (small["x"], small["y"], small["w"], small["h"]) == (0, 0, 2, 1)


async def test_a_phone_has_its_own_places(db):
    shelf = w.Widgets(db)
    made = await shelf.add("weather")
    await shelf.arrange([{"id": made["id"], "x": 2, "y": 5, "w": 9, "h": 2}], small=True)
    after = await shelf.get(made["id"])
    assert after["small"] == {"x": 0, "y": 5, "w": 4, "h": 2}
    assert (after["x"], after["y"], after["w"]) == (made["x"], made["y"], made["w"])    # the computer's stays
    await shelf.update(made["id"], settings={"place": "Chicago"})
    assert (await shelf.get(made["id"]))["small"] is not None


async def test_removing_keeps_everything_and_bringing_back_finds_room(db):
    shelf = w.Widgets(db)
    note = await shelf.add("note", settings={"text": "hello"})
    await shelf.remove(note["id"])
    assert await shelf.all() == []
    other = await shelf.add("checklist")                         # in the note's old spot
    back = await shelf.bring_back(note["id"])
    assert back["settings"] == {"text": "hello"} and not w.overlap(back, other)


async def test_a_full_screen_says_so(db):
    shelf = w.Widgets(db)
    with pytest.raises(w.WidgetError, match="no room|already"):
        for _ in range(40):
            await shelf.add("note")
    shown = await shelf.all()
    assert not any(w.overlap(a, b) for i, a in enumerate(shown) for b in shown[i + 1:])
    assert not any(w.on_core(s["x"], s["w"]) for s in shown)


# -- by asking ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("words, tool, arguments", [
    ("add a weather widget", "add_widget", {"what": "weather"}),
    ("Jarvis, can you add a clock widget please?", "add_widget", {"what": "clock"}),
    ("put my timers on the screen", "add_widget", {"what": "timers"}),
    ("put a clock on my main screen in the top left", "add_widget", {"what": "clock", "where": "top left"}),
    ("add a weather widget to my screen on the left side", "add_widget", {"what": "weather", "where": "left"}),
    ("make me a widget that counts my pushups today", "add_widget", {"what": "that counts my pushups today"}),
    ("make me a widget for my water", "add_widget", {"what": "my water"}),
    ("days till Christmas widget", "add_widget", {"what": "days until Christmas"}),
    ("add a days until christmas widget", "add_widget", {"what": "days until christmas"}),
    ("bring back my pushup widget", "add_widget", {"what": "pushup", "back": True}),
    ("bring my widgets back", "add_widget", {"what": "", "back": True}),
    ("remove the weather widget", "remove_widget", {"widget": "weather"}),
    ("get rid of the clock widget", "remove_widget", {"widget": "clock"}),
    ("reset my widgets", "remove_widget", {"all": True}), ("remove all my widgets", "remove_widget", {"all": True}),
    ("make the timer widget bigger", "change_widget", {"widget": "timer", "size": "bigger"}),
    ("make the clock widget a lot bigger", "change_widget", {"widget": "clock", "size": "much bigger"}),
    ("make the clock widget as big as possible", "change_widget", {"widget": "clock", "size": "huge"}),
    ("shrink the note widget", "change_widget", {"widget": "note", "size": "smaller"}),
    ("move the clock widget to the left", "change_widget", {"widget": "clock", "move": "left"}),
    ("move the weather widget to the bottom right corner", "change_widget", {"widget": "weather", "move": "bottom right"}),
    ("rename the note widget to locker codes", "change_widget", {"widget": "note", "title": "Locker codes"}),
    ("edit my widgets", "my_widgets", {"edit": True}), ("done editing widgets", "my_widgets", {"edit": False}),
    ("what widgets do I have?", "my_widgets", {}), ("what widgets can I add", "my_widgets", {}),
    ("save my widgets as school day", "widget_preset", {"action": "save", "name": "school day"}),
    ("what widget presets do I have", "widget_preset", {"action": "list"}),
])
async def test_the_words(jarvis, words, tool, arguments):
    registry, _services = jarvis
    assert await widget_match(words, registry.context) == (tool, arguments)


@pytest.mark.parametrize("words", [
    "move the clock to the left", "make the clock bigger", "take the clock off my screen",
])
async def test_without_the_word_widget_only_when_there_is_one(jarvis, words):
    registry, services = jarvis
    assert await widget_match(words, registry.context) is None
    await services["widgets"].add("clock")
    assert (await widget_match(words, registry.context))[0] in ("change_widget", "remove_widget")


@pytest.mark.parametrize("words", [
    "put the game on my screen", "what's on my screen", "make the dragon bigger", "move the file to the left folder",
    "show my weather", "what's the weather", "set a timer for 5 minutes", "use my gaming widgets", "delete my school day layout",
    "add milk to my list", "what is a widget factory", "turn the volume down", "remove the background",
])
async def test_words_that_mean_something_else(jarvis, words):
    registry, _services = jarvis
    assert await widget_match(words, registry.context) is None


@pytest.mark.parametrize("tool, words, through", [
    ("add_widget", "could you stick a little weather card on my main screen", True), ("add_widget", "what's the weather", False),
    ("remove_widget", "I don't want that card any more", True), ("remove_widget", "I'm done with my homework", False),
    ("change_widget", "the clock card is too small", True), ("my_widgets", "tell me a joke", False),
])
def test_the_model_only_runs_them_when_asked(tool, words, through):
    assert asked_for(tool, words) is through


async def test_adding_says_where_it_went(jarvis):
    done = await _say(jarvis, "add a clock widget")
    assert done.ok and "on the right" in done.message and "edit my widgets" in done.message
    left = await _say(jarvis, "add a weather widget on the left")
    assert left.ok and "on the left" in left.message


async def test_counting_pushups_needs_no_model(jarvis):
    _registry, services = jarvis
    done = await _say(jarvis, "make me a widget that counts my pushups today")
    assert done.ok and "Pushups" in done.message and services["orchestrator"].asked == []
    widget = (await services["widgets"].all())[0]
    assert widget["kind"] == "counter", "a small card to tap, not a whole page"
    page = await services["custom_pages"].get(widget["settings"]["page_id"])
    assert page["parts"][0]["kind"] == "counter" and page["parts"][0]["daily"] is True


async def test_anything_else_is_designed_from_the_safe_parts(jarvis):
    _registry, services = jarvis
    done = await _say(jarvis, "make me a widget for the books I finish")
    assert done.ok and len(services["orchestrator"].asked) == 1
    widget = (await services["widgets"].all())[0]
    assert widget["kind"] == "page" and widget["title"] == "Reading"


async def test_a_design_that_cant_be_used_adds_nothing(jarvis):
    _registry, services = jarvis
    services["orchestrator"].reply = "I can't do that"
    done = await _say(jarvis, "make me a widget for the books I finish")
    assert not done.ok and await services["widgets"].all() == [] and await services["custom_pages"].all() == []


async def test_no_room_leaves_no_page_behind(jarvis):
    _registry, services = jarvis
    while True:
        try:
            await services["widgets"].add("note")
        except w.WidgetError:
            break
    done = await _say(jarvis, "make me a widget that counts my laps")
    assert not done.ok and await services["custom_pages"].all() == []


async def test_days_until(jarvis):
    _registry, services = jarvis
    assert (await _say(jarvis, "days till Christmas widget")).ok
    assert (await _say(jarvis, "add a days until the trip on June 12 widget")).ok
    christmas, trip = await services["widgets"].all()
    assert christmas["title"] == "Christmas" and christmas["settings"]["until"].endswith("-12-25")
    assert trip["title"] == "Trip" and trip["settings"]["until"].endswith("-06-12")
    unknown = await _say(jarvis, "add a days until the splurgefest widget")
    assert not unknown.ok and "what day" in unknown.message


async def test_their_own_lists_and_pages_by_name(jarvis):
    _registry, services = jarvis
    groceries = await services["checklists"].create("Groceries", ["milk"])
    await _say(jarvis, "add a groceries widget")
    assert (await services["widgets"].all())[0]["settings"] == {"checklist_id": groceries["id"]}


async def test_removed_and_asked_for_again_is_the_same_one(jarvis):
    _registry, services = jarvis
    await _say(jarvis, "make me a widget that counts my pushups")
    widget = (await services["widgets"].all())[0]
    await services["custom_pages"].act(widget["settings"]["page_id"], "p1", "set", 40)
    await _say(jarvis, "remove the pushups widget")
    for words in ("bring back my pushup widget", "add a pushups widget"):
        if not await services["widgets"].all():
            done = await _say(jarvis, words)
            assert done.ok and "back" in done.message
        assert [s["id"] for s in await services["widgets"].all()] == [widget["id"]]
        await services["widgets"].remove(widget["id"])
    assert (await services["custom_pages"].get(widget["settings"]["page_id"]))["parts"][0]["value"] == 40


async def test_bigger_and_moved(jarvis):
    _registry, services = jarvis
    await _say(jarvis, "add a clock widget")
    assert "bigger" in (await _say(jarvis, "make the clock bigger")).message
    clock = (await services["widgets"].all())[0]
    assert (clock["w"], clock["h"]) == (4, 3) and not w.on_core(clock["x"], clock["w"])
    assert "on the left" in (await _say(jarvis, "move the clock to the left")).message
    for _ in range(9):
        last = await _say(jarvis, "make the clock bigger")
    clock = (await services["widgets"].all())[0]
    assert "already as big" in last.message and not w.on_core(clock["x"], clock["w"])
    assert (await _say(jarvis, "make the clock widget tiny")).ok
    clock = (await services["widgets"].all())[0]
    assert (clock["w"], clock["h"]) == (2, 1)


# -- by name alone, when there is one by that name (2.5) --------------------------------------------------------------
@pytest.mark.parametrize("words, tool, arguments", [
    ("remove the clock", "remove_widget", {"widget": "clock"}), ("hide the weather", "remove_widget", {"widget": "weather"}),
    ("get rid of the clock", "remove_widget", {"widget": "clock"}), ("lose the clock", "remove_widget", {"widget": "clock"}),
    ("Jarvis, hide the clock please", "remove_widget", {"widget": "clock"}),
    ("take the clock off my screen", "remove_widget", {"widget": "clock"}),
    ("shrink the clock", "change_widget", {"widget": "clock", "size": "smaller"}),
    ("make the weather one bigger", "change_widget", {"widget": "weather one", "size": "bigger"}),
    ("make the clock bigger", "change_widget", {"widget": "clock", "size": "bigger"}),
    ("move the clock to the top left", "change_widget", {"widget": "clock", "move": "top left"}),
    ("hide the timers", "remove_widget", {"widget": "timers"}),
    ("bring back the pc stats", "add_widget", {"what": "pc stats", "back": True}),
    ("bring the pc stats back", "add_widget", {"what": "pc stats", "back": True}),
])
async def test_by_name_alone(jarvis, words, tool, arguments):
    registry, services = jarvis
    assert await widget_match(words, registry.context) is None or "off" in words, "nothing by that name is there yet"
    for kind in ("clock", "weather", "timers"):
        await services["widgets"].add(kind)
    await services["widgets"].remove((await services["widgets"].add("stats"))["id"])
    assert await widget_match(words, registry.context) == (tool, arguments)
    done = await registry.dispatch(tool, arguments)
    assert done.ok, done.message


async def test_out_and_back_by_name(jarvis):
    _registry, services = jarvis
    clock = await services["widgets"].add("clock")
    for out, back in (("remove the clock", "bring back the clock"), ("hide the clock", "bring the clock back"),
                      ("get rid of the clock", "put the clock back on my screen")):
        assert (await _say(jarvis, out)).ok and await services["widgets"].all() == []
        assert (await _say(jarvis, back)).ok and [s["id"] for s in await services["widgets"].all()] == [clock["id"]]


@pytest.mark.parametrize("words", [
    "remove the timer", "get rid of my list", "remove the note", "lose the music", "remove the memory", "hide that", "bring that back",
    "bring back the tabs", "remove the dragon", "hide the file", "shrink the picture", "get rid of the date",
])
async def test_the_thing_itself_isnt_the_widget(jarvis, words):
    """"Remove the timer" stops the timer, and nothing else on the PC is mistaken for a widget."""
    registry, services = jarvis
    for kind in ("clock", "weather", "timers", "note", "checklist", "music", "stats"):
        await services["widgets"].add(kind)
    assert await widget_match(words, registry.context) is None


async def test_the_gate_knows_whats_on_the_screen(jarvis):
    registry, services = jarvis
    assert await names_a_widget("the clock is way too big", registry.context) == []
    await services["widgets"].add("clock")
    assert await names_a_widget("the clock is way too big", registry.context) == ["change_widget"]
    assert await names_a_widget("I don't want the clock there", registry.context) == ["remove_widget"]
    assert await names_a_widget("what time is it on the clock", registry.context) == []
    assert await names_a_widget("move the couch to the left", registry.context) == []
    await services["widgets"].remove((await services["widgets"].all())[0]["id"])
    assert await names_a_widget("can I have my clock back", registry.context) == ["add_widget"]
    assert await names_a_widget("the clock is way too big", registry.context) == []
    assert await names_a_widget("anything", None) == []


# -- a countdown in any words is a countdown (2.5) -------------------------------------------------------------------------
@pytest.mark.parametrize("words, day", [
    ("add a christmas countdown widget", "-12-25"), ("add a countdown to christmas widget", "-12-25"),
    ("add a widget that counts days till christmas", "-12-25"), ("make me a widget that counts the days until christmas", "-12-25"),
    ("make me a widget that counts down to christmas", "-12-25"), ("add a widget that shows how many days till christmas", "-12-25"),
    ("make a widget for how many days until christmas", "-12-25"), ("add a countdown widget for christmas", "-12-25"),
    ("put a christmas countdown on my screen", "-12-25"), ("add a widget that counts days till june 12", "-06-12"),
    ("add a countdown to the trip on June 12 widget", "-06-12"), ("add a widget that tells me how long until christmas", "-12-25"),
])
async def test_a_countdown_in_any_words(jarvis, words, day):
    _registry, services = jarvis
    done = await _say(jarvis, words)
    assert done.ok, done.message
    assert [s["kind"] for s in await services["widgets"].all()] == ["countdowns"]
    assert (await services["widgets"].all())[0]["settings"]["until"].endswith(day)
    assert services["orchestrator"].asked == [] and await services["custom_pages"].all() == []


async def test_a_day_it_doesnt_know_is_asked_for(jarvis):
    _registry, services = jarvis
    done = await _say(jarvis, "add a widget that counts days till my birthday")
    assert not done.ok and "what day" in done.message and await services["widgets"].all() == []


@pytest.mark.parametrize("words", ["countdown", "my countdown", "10 minute countdown", "ten minute countdown", "that counts my pushups",
                                   "that counts the days I exercise", "the days I ran", "timer countdown", "that counts my laps"])
def test_not_a_day_to_count_to(words):
    assert countdown_to(words) == ""


async def test_undo_that_for_widgets(jarvis):
    registry, services = jarvis
    await _say(jarvis, "add a clock widget")
    await _say(jarvis, "remove the clock widget")
    assert last_action.undo_said("bring that back") == {}
    assert (await registry.dispatch("undo_that", {})).ok and len(await services["widgets"].all()) == 1
    assert (await registry.dispatch("undo_that", {})).ok and await services["widgets"].all() == []


async def test_reset_and_back(jarvis):
    _registry, services = jarvis
    await _say(jarvis, "add a clock widget")
    await _say(jarvis, "add a weather widget")
    assert "all 2 widgets" in (await _say(jarvis, "reset my widgets")).message
    assert await services["widgets"].all() == []
    assert (await _say(jarvis, "bring my widgets back")).ok and len(await services["widgets"].all()) == 2


async def test_none_called_that(jarvis):
    nothing = await _say(jarvis, "remove the weather widget")
    assert not nothing.ok and "no widgets on your screen" in nothing.message
    await _say(jarvis, "add a clock widget")
    assert "There's Clock" in (await _say(jarvis, "remove the weather widget")).message


# -- sets of widgets ---------------------------------------------------------------------------------------------
async def test_sets_of_widgets(jarvis):
    registry, services = jarvis
    await _say(jarvis, "add a clock widget")
    await _say(jarvis, "add a weather widget")
    assert "School day" in (await _say(jarvis, "save my widgets as school day")).message
    await _say(jarvis, "remove the weather widget")
    await _say(jarvis, "save these widgets as my gaming widgets")
    assert (await _say(jarvis, "use my school day widgets")).ok
    assert sorted(s["kind"] for s in await services["widgets"].all()) == ["clock", "weather"]
    assert (await _say(jarvis, "switch to my gaming widgets")).ok
    assert [s["kind"] for s in await services["widgets"].all()] == ["clock"]
    assert "at night" in (await _say(jarvis, "use my gaming widgets at night")).message
    assert (await services["widgets"].preset("gaming"))["moods"] == ["night"]
    assert "at night" in (await _say(jarvis, "use my school day widgets at night")).message      # one set for a time of day
    assert (await services["widgets"].preset("gaming"))["moods"] == []
    assert (await _say(jarvis, "stop using my school day widgets at night")).ok
    assert (await _say(jarvis, "delete my gaming preset")).ok and await widget_match("use my gaming widgets", registry.context) is None


async def test_nothing_to_save(jarvis):
    done = await _say(jarvis, "save my widgets as empty")
    assert not done.ok and "no widgets" in done.message


# -- timers --------------------------------------------------------------------------------------------------------
async def test_pausing_a_timer_takes_its_alarm_too(db, scheduler):
    made = await timers.start(db, scheduler, 600, "pasta")
    assert len(await scheduler.list(enabled_only=True)) == 1
    held = await timers.pause(db, scheduler, made["timer_id"])
    assert held["paused"] and 598 <= held["seconds"] <= 600 and held["label"] == "Pasta timer"
    assert await scheduler.list(enabled_only=True) == []           # or it would go off while paused
    again = await timers.carry_on(db, scheduler, made["timer_id"])
    assert not again["paused"] and 597 <= again["seconds"] <= 600
    assert len(await scheduler.list(enabled_only=True)) == 1
    await timers.stop(db, scheduler, made["timer_id"])
    assert await timers.running(db) == [] and await scheduler.list(enabled_only=True) == []
    with pytest.raises(KeyError):
        await timers.pause(db, scheduler, made["timer_id"])


async def test_pausing_a_stopwatch(db, scheduler):
    made = await timers.stopwatch(db)
    held = await timers.pause(db, scheduler, made["timer_id"])
    assert held["paused"] and held["kind"] == "stopwatch"
    assert not (await timers.carry_on(db, scheduler, made["timer_id"]))["paused"]


async def test_pause_the_timer_by_asking(jarvis):
    from backend.ai.tools.personal_tools import timer_said

    registry, services = jarvis
    assert timer_said("pause the pasta timer") == ("timer", {"action": "pause", "label": "pasta"})
    assert timer_said("resume the timer") == ("timer", {"action": "resume", "label": ""})
    assert timer_said("pause the music") is None
    await registry.dispatch("timer", {"action": "start", "minutes": 10, "label": "pasta"})
    await registry.dispatch("timer", {"action": "start", "minutes": 5, "label": "tea"})
    assert (await registry.dispatch(*timer_said("pause the pasta timer"))).message == "Pasta timer paused."
    assert "(paused)" in (await registry.dispatch("timer", {"action": "list"})).message
    assert (await registry.dispatch(*timer_said("resume the timer"))).message == "Pasta timer going again."
    assert (await registry.dispatch(*timer_said("resume the timer"))).message == "Nothing is paused."


async def test_undoing_a_stopped_timer_sets_its_alarm_again(jarvis):
    registry, services = jarvis
    await registry.dispatch("timer", {"action": "start", "minutes": 10, "label": "pasta"})
    await registry.dispatch("timer", {"action": "stop"})
    assert await timers.running(services["db"]) == []
    assert (await registry.dispatch("undo_that", {})).ok
    assert [t["label"] for t in await timers.running(services["db"])] == ["Pasta timer"]
    assert len(await services["scheduler"].list(enabled_only=True)) == 1
