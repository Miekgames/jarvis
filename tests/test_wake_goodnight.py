"""3.0, the owner's list 74 (the wake-up alarm) and 75 (the goodnight routine). A pretend clock, speaker, Spotify,
weather, calendar and windows: nothing rings for real, no key is pressed, nothing is shut down."""
import asyncio
from datetime import datetime, timedelta, timezone

from backend.ai.tools import routine_tools
from backend.ai.tools.registry import ToolContext, ToolRegistry
from backend.core.events import bus
from backend.security import context as security_context
from backend.services.goodnight import Goodnight, unsaved
from backend.services.wake_routine import WakeRoutine, describe, next_ring, parse_days, parse_time
import pytest

@pytest.fixture(autouse=True)
def _fresh_security_context():
    """These tests set who is asking (backend/security/context.py) outside any task; put it back afterwards, so a
    later file doesn't inherit a phone's or Discord's request."""
    request = security_context._REQUEST.set(None)
    origin = security_context._ORIGIN.set({})
    yield
    security_context._REQUEST.reset(request)
    security_context._ORIGIN.reset(origin)

TZ = timezone(timedelta(hours=-5))


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


class Store:
    def __init__(self):
        self.values = {}

    async def get(self, key, default=None):
        return self.values.get(key, default)

    async def set(self, key, value, actor=""):
        self.values[key] = value
        return value


class Clock:
    def __init__(self, when):
        self.now = when

    def __call__(self):
        return self.now


class Speaker:
    enabled = True

    def __init__(self):
        self.said = []

    async def say(self, text):
        self.said.append(text)
        return True


class Presence:
    def __init__(self):
        self.calls = []

    async def wake(self, reason="", greeting=True):
        self.calls.append(("wake", reason))

    async def sleep(self, reason="", greeting=True):
        self.calls.append(("sleep", reason))


class Weather:
    async def current(self):
        return {"ok": True, "temperature": 41.2, "unit": "°F", "conditions": "clear",
                "forecast": [{"high": 50.4}]}


class Calendar:
    async def today(self):
        return [{"title": "Dentist"}, {"title": "Gym"}]


class Spotify:
    def __init__(self, connected=True):
        self.on, self.played = connected, []

    async def connected(self):
        return self.on

    async def search(self, query, kind):
        return {"track": [{"uri": "spotify:track:abc", "name": query}]}

    async def play_uris(self, uris):
        self.played.extend(uris)


def _services(**extra):
    base = {"pc_speaker": Speaker(), "presence": Presence(), "weather": Weather(), "calendar": Calendar(),
            "spotify": Spotify()}
    base.update(extra)
    return base


# -- 74: the alarm ------------------------------------------------------------------------------------------------
def test_times_and_days_are_read_the_way_people_say_them():
    assert parse_time("7") == "07:00" and parse_time("7am") == "07:00" and parse_time("6:30") == "06:30"
    assert parse_time("6.45 pm") == "18:45" and parse_time("noon") == "12:00" and parse_time("half past six") == "06:30"
    assert parse_time("12am") == "00:00" and parse_time("25") is None
    assert parse_days("on weekdays") == [0, 1, 2, 3, 4] and parse_days("every day") == list(range(7))
    assert parse_days("mondays and thursdays") == [0, 3] and parse_days("tomorrow") is None


def test_next_ring_skips_days_it_isnt_set_for():
    friday_night = datetime(2026, 12, 25, 22, 0, tzinfo=TZ)          # a Friday
    alarm = {"on": True, "time": "07:00", "days": [0, 1, 2, 3, 4]}
    assert next_ring(alarm, friday_night) == datetime(2026, 12, 28, 7, 0, tzinfo=TZ)   # Monday
    assert next_ring({**alarm, "on": False}, friday_night) is None
    assert "weekdays" in describe(alarm, friday_night)


def test_the_alarm_rings_once_with_the_weather_the_day_and_the_song():
    async def go():
        clock = Clock(datetime(2026, 12, 23, 21, 0, tzinfo=TZ))
        services = _services()
        wake = WakeRoutine(Store(), services, clock=clock)
        await wake.set("07:00", song="Here Comes the Sun")
        events = []
        unsubscribe = bus.subscribe("wake.ring", lambda e: events.append(e.data))
        early = await wake.tick()
        clock.now = datetime(2026, 12, 24, 7, 0, 20, tzinfo=TZ)
        rang = await wake.tick()
        again = await wake.tick()                                   # still ringing: not twice
        await asyncio.sleep(0)
        if callable(unsubscribe):
            unsubscribe()
        return wake, services, early, rang, again, events
    wake, services, early, rang, again, events = _run(go())
    assert not early and rang and not again
    said = services["pc_speaker"].said[0]
    assert "Good morning" in said and "41°F" in said and "clear" in said and "Dentist" in said
    assert services["spotify"].played == ["spotify:track:abc"]
    assert services["presence"].calls == [("wake", "alarm")], "the screen comes back on"
    assert wake.ringing is not None


def test_a_one_off_alarm_turns_itself_off_after_ringing():
    async def go():
        clock = Clock(datetime(2026, 12, 23, 21, 0, tzinfo=TZ))
        store = Store()
        wake = WakeRoutine(store, _services(), clock=clock)
        await wake.set("07:00")
        clock.now = datetime(2026, 12, 24, 7, 0, 5, tzinfo=TZ)
        await wake.tick()
        return store.values["wake_alarm"]
    assert _run(go())["on"] is False


def test_snooze_rings_again_nine_minutes_later_and_im_up_stops_it():
    async def go():
        clock = Clock(datetime(2026, 12, 24, 7, 0, tzinfo=TZ))
        services = _services()
        wake = WakeRoutine(Store(), services, clock=clock)
        await wake.ring()
        until = await wake.snooze()
        clock.now += timedelta(minutes=8)
        early = await wake.tick()
        clock.now += timedelta(minutes=1, seconds=5)
        again = await wake.tick()
        stopped = await wake.stop()
        return until, early, again, stopped, wake, services
    until, early, again, stopped, wake, services = _run(go())
    assert until == datetime(2026, 12, 24, 7, 9, tzinfo=TZ)
    assert not early and again and stopped and wake.ringing is None
    assert len(services["pc_speaker"].said) == 2


def test_without_spotify_a_chime_and_the_honest_reason():
    async def go():
        wake = WakeRoutine(Store(), _services(spotify=Spotify(connected=False)),
                           clock=Clock(datetime(2026, 12, 24, 7, 0, tzinfo=TZ)))
        await wake.set_song("Here Comes the Sun")
        return await wake.ring()
    ringing = _run(go())
    assert not ringing["song"]["playing"] and "Spotify isn't connected" in ringing["song"]["why"]


def test_alarm_phrases():
    said = routine_tools.routine_said
    assert said("wake me up at 7") == ("wake_alarm", {"action": "set", "time": "07:00"})
    assert said("wake me up at 6:30 on weekdays")[1]["days"] == [0, 1, 2, 3, 4]
    assert said("set my alarm for 7am")[1]["time"] == "07:00"
    assert said("wake me up at 7 every day with Mr Blue Sky")[1]["song"] == "Mr Blue Sky"
    assert said("wake me up with Here Comes the Sun") == ("wake_alarm", {"action": "song", "song": "Here Comes the Sun"})
    assert said("what time's my alarm") == ("wake_alarm", {"action": "status"})
    assert said("turn off my alarm") == ("wake_alarm", {"action": "off"})
    for other in ("wake me up when it's over", "wake me up in 20 minutes", "snooze", "stop", "wrap up my day"):
        assert said(other) is None, other


def test_while_it_rings_snooze_and_im_up_reach_it():
    class Ringing:
        ringing = {"since": 0}
        snoozed_until = None
    for words, tool in (("snooze", "snooze_alarm"), ("five more minutes", "snooze_alarm"), ("I'm up", "stop_alarm"),
                        ("stop", "stop_alarm"), ("good morning", "stop_alarm"), ("turn off the alarm", "stop_alarm")):
        assert routine_tools.routine_said(words, Ringing()) == (tool, {}), words


def test_setting_the_alarm_by_tool_says_when_and_that_the_pc_stays_on():
    async def go():
        wake = WakeRoutine(Store(), _services(), clock=Clock(datetime(2026, 12, 23, 21, 0, tzinfo=TZ)))
        registry = ToolRegistry(ToolContext(wake_routine=wake))
        routine_tools.register(registry)
        return await registry.get("wake_alarm").handler(registry.context, action="set", time="07:00")
    done = _run(go())
    assert done.ok and "7:00 AM tomorrow" in done.message and "stay on" in done.message


# -- 75: goodnight ------------------------------------------------------------------------------------------------
class Window:
    def __init__(self, handle, title, process):
        self.handle, self.title, self.process = handle, title, process


class Apps:
    def __init__(self, windows):
        self.list, self.keys_pressed = windows, []

    def available(self):
        return {"ok": True}

    async def windows(self):
        return self.list

    async def keys(self, window, keys):
        self.keys_pressed.append((window.title, keys))
        window.title = window.title.lstrip("*● ").replace(" ● ", " ")      # the editor marks it saved


def _desk():
    return [Window(1, "*notes.txt - Notepad", "notepad"), Window(2, "● main.py - jarvis - Visual Studio Code", "Code"),
            Window(3, "*Untitled - Notepad", "notepad"), Window(4, "report.docx - Word", "WINWORD"),
            Window(5, "YouTube - Google Chrome", "chrome"), Window(6, "readme.md - Notepad", "notepad")]


def test_unsaved_work_is_found_by_the_editors_own_marks():
    found = unsaved(_desk())
    assert [w.handle for w in found["save"]] == [1, 2]
    assert [w.handle for w in found["unnamed"]] == [3] and [w.handle for w in found["office"]] == [4]


def test_goodnight_saves_dims_and_doesnt_shut_down_unless_asked():
    class Yes:
        def __init__(self):
            self.asked = []

        async def request(self, tool, summary, **kw):
            self.asked.append((summary, kw.get("risk")))
            return True

    async def go():
        security_context.set_origin(local=True)
        security_context.begin("goodnight", source="text")
        apps = Apps(_desk())
        services = _services(apps_ui=apps)
        powered = []
        services["goodnight"] = Goodnight(services, power=lambda what, delay: powered.append((what, delay)) or {"ok": True},
                                          settle_s=0)
        services["wake_routine"] = WakeRoutine(Store(), services, clock=Clock(datetime(2026, 12, 23, 23, 0, tzinfo=TZ)))
        yes = Yes()
        registry = ToolRegistry(ToolContext(**services, confirmations=yes))
        routine_tools.register(registry)
        done = await registry.get("goodnight").handler(registry.context, **routine_tools.routine_said("goodnight, wake me at 7")[1])
        return apps, services, powered, yes, done
    apps, services, powered, yes, done = _run(go())
    assert done.ok, done.message
    assert [k for _, k in apps.keys_pressed] == [["ctrl", "s"], ["ctrl", "s"]]
    assert powered == [] and ("sleep", "goodnight") in services["presence"].calls
    assert "Saved notes.txt" in done.message and "Untitled" in done.message and "Word" in done.message
    assert "7:00 AM" in done.message
    assert "save notes.txt" in yes.asked[0][0], "the plan is shown before anything is pressed"


def test_goodnight_shut_down_warns_the_alarm_cant_ring_and_asks_first():
    class No:
        async def request(self, tool, summary, **kw):
            self.summary, self.risk = summary, kw.get("risk")
            return False

    async def go():
        security_context.set_origin(local=True)
        security_context.begin("goodnight, shut down", source="text")
        services = _services(apps_ui=Apps([]))
        powered = []
        services["goodnight"] = Goodnight(services, power=lambda what, delay: powered.append(what) or {"ok": True})
        wake = WakeRoutine(Store(), services, clock=Clock(datetime(2026, 12, 23, 23, 0, tzinfo=TZ)))
        await wake.set("07:00")
        services["wake_routine"] = wake
        no = No()
        registry = ToolRegistry(ToolContext(**services, confirmations=no))
        routine_tools.register(registry)
        done = await registry.get("goodnight").handler(registry.context, shutdown=True)
        return powered, no, done
    powered, no, done = _run(go())
    assert not done.ok and powered == []
    assert "shut the PC down" in no.summary and "alarm can't ring" in no.summary and no.risk == "critical"


def test_goodnight_from_a_text_message_does_nothing():
    async def go():
        security_context.set_origin(local=True)
        security_context.begin("goodnight", source="texts")
        services = _services(apps_ui=Apps(_desk()))
        services["goodnight"] = Goodnight(services)
        registry = ToolRegistry(ToolContext(**services))
        routine_tools.register(registry)
        return await registry.get("goodnight").handler(registry.context)
    assert not _run(go()).ok


def test_goodnight_phrases_and_the_recap_keeps_wrap_up_my_day():
    from backend.ai.tools.brain_tools import brain_said

    said = routine_tools.routine_said
    assert said("goodnight") == ("goodnight", {"shutdown": False, "alarm_time": ""})
    assert said("good night jarvis")[0] == "goodnight"
    assert said("goodnight, shut down")[1]["shutdown"] is True
    assert said("goodnight, wake me up at 6:30 and shut down") == ("goodnight", {"shutdown": True, "alarm_time": "06:30"})
    assert brain_said("wrap up my day") is not None
    assert brain_said("good night") is None
