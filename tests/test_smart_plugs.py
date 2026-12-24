"""Smart plugs: the owner's Aoycocr (Smart Life / Tuya) plugs, connected with the keys of their own free Tuya cloud
project and switched on and off by name.

Nothing here reaches Tuya or a real plug: the cloud and the http client are stand-ins, and no key is real.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from pathlib import Path

import pytest

from backend.ai.tools.registry import Risk, ToolContext, ToolRegistry

ROOT = Path(__file__).resolve().parent.parent
ID = "abcd1234efgh5678ijkl"                     # made up: the shape of an Access ID
SECRET = "0123456789abcdef0123456789abcdef"     # made up: the shape of an Access Secret


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


class Store:
    def __init__(self, **kept):
        self.kept = dict(kept)

    async def get(self, key, default=None):
        return self.kept.get(key, default)

    async def set(self, key, value, **_):
        self.kept[key] = value


class Asks:
    def __init__(self, answer: bool):
        self.answer, self.asked = answer, []

    async def request(self, **kwargs):
        self.asked.append(kwargs)
        return self.answer


class Audit:
    def __init__(self):
        self.lines = []

    async def record(self, kind, what="", **_):
        self.lines.append((kind, what))


# ===================================================================================================================
# Tuya's signing and the cloud client
# ===================================================================================================================
def test_the_string_to_sign_is_tuyas_new_form():
    from backend.integrations.tuya import EMPTY_SHA256, string_to_sign

    assert EMPTY_SHA256 == hashlib.sha256(b"").hexdigest()
    assert string_to_sign("get", "/v1.0/token", {"grant_type": 1}) == f"GET\n{EMPTY_SHA256}\n\n/v1.0/token?grant_type=1"
    # the query is sorted by name
    assert string_to_sign("GET", "/v1.0/x", {"size": 100, "last_row_key": "k"}).endswith("/v1.0/x?last_row_key=k&size=100")
    body = '{"commands":[{"code":"switch_1","value":true}]}'
    assert string_to_sign("POST", "/v1.0/devices/d/commands", None, body) == (
        f"POST\n{hashlib.sha256(body.encode()).hexdigest()}\n\n/v1.0/devices/d/commands")


def test_the_signature_is_upper_case_hmac_sha256_over_id_token_time_nonce_and_request():
    from backend.integrations.tuya import sign

    expected = hmac.new(SECRET.encode(), (ID + "tok" + "1700000000000" + "n" + "S").encode(), hashlib.sha256).hexdigest().upper()
    assert sign(ID, SECRET, "1700000000000", "n", "S", "tok") == expected
    assert sign(ID, SECRET, "1", "n", "S") != sign(ID, SECRET, "1", "n", "S", "tok")


class Reply:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body


class Http:
    """Answers like Tuya does; remembers every request."""

    def __init__(self, devices=None, status=None, fail_token=None, expire_once=False):
        self.sent = []
        self.devices = devices if devices is not None else [
            {"id": "d1", "name": "Desk Lamp", "category": "cz", "online": True},
            {"id": "d2", "name": "Space Heater", "category": "cz", "online": True},
            {"id": "d3", "name": "Fan", "category": "fs", "online": False},
        ]
        self.status = status or {"d1": [{"code": "switch_1", "value": False}, {"code": "countdown_1", "value": 0}],
                                 "d2": [{"code": "switch_1", "value": False}]}
        self.fail_token = fail_token
        self.expire_once = expire_once
        self.tokens = 0

    async def request(self, method, url, headers=None, content=None):
        self.sent.append((method, url, dict(headers or {}), content))
        if "/v1.0/token" in url:
            self.tokens += 1
            if self.fail_token:
                return Reply({"success": False, **self.fail_token})
            return Reply({"success": True, "result": {"access_token": f"tok{self.tokens}", "expire_time": 7200}})
        if self.expire_once:
            self.expire_once = False
            return Reply({"success": False, "code": 1010, "msg": "token invalid"})
        if "associated-users/devices" in url:
            return Reply({"success": True, "result": {"devices": self.devices, "has_more": False}})
        if url.endswith("/commands"):
            command = json.loads(content)["commands"][0]
            device = url.split("/devices/")[1].split("/")[0]
            for s in self.status[device]:
                if s["code"] == command["code"]:
                    s["value"] = command["value"]
            return Reply({"success": True, "result": True})
        if url.endswith("/status"):
            device = url.split("/devices/")[1].split("/")[0]
            return Reply({"success": True, "result": self.status[device]})
        if url.endswith("/specifications"):
            return Reply({"success": True, "result": {"category": "cz", "status": [
                {"code": "cur_power", "type": "Integer", "values": '{"unit":"W","min":0,"max":99999,"scale":1,"step":1}'},
                {"code": "cur_voltage", "type": "Integer", "values": '{"unit":"V","min":0,"max":5000,"scale":1,"step":1}'},
                {"code": "cur_current", "type": "Integer", "values": '{"unit":"mA","min":0,"max":30000,"scale":0,"step":1}'}]}})
        return Reply({"success": False, "code": 1108, "msg": "uri path invalid"})


def test_the_cloud_signs_in_once_and_then_sends_the_token_with_each_request():
    from backend.integrations.tuya import TuyaCloud

    http = Http()
    cloud = TuyaCloud(ID, SECRET, "us", http=http, clock=lambda: 1700000000.0)
    plugs = _run(cloud.devices())
    assert [p["name"] for p in plugs] == ["Desk Lamp", "Space Heater", "Fan"]
    assert plugs[0]["kind"] == "plug" and plugs[2]["online"] is False
    _run(cloud.status("d1"))
    assert http.tokens == 1                                             # kept, not asked for each time
    first, second = http.sent[0], http.sent[1]
    assert first[1].startswith("https://openapi.tuyaus.com/v1.0/token?grant_type=1")
    assert "access_token" not in first[2] and first[2]["client_id"] == ID and first[2]["sign_method"] == "HMAC-SHA256"
    assert second[2]["access_token"] == "tok1" and len(second[2]["sign"]) == 64
    assert SECRET not in json.dumps([s[2] for s in http.sent]) and SECRET not in "".join(s[1] for s in http.sent)


def test_a_token_that_runs_out_early_is_fetched_again_once():
    from backend.integrations.tuya import TuyaCloud

    http = Http(expire_once=True)
    cloud = TuyaCloud(ID, SECRET, "us", http=http)
    assert _run(cloud.status("d1"))[0]["code"] == "switch_1"
    assert http.tokens == 2


def test_tuyas_errors_come_back_in_words_the_owner_can_act_on():
    from backend.integrations.tuya import TuyaCloud, TuyaError

    for reply, words in (({"code": 1004, "msg": "sign invalid"}, "Access Secret doesn't match"),
                         ({"code": 2009, "msg": "clientId is invalid"}, "data centre"),
                         ({"code": 28841002, "msg": "No permissions. Your subscription to cloud development plan has expired."}, "free plan has run out")):
        cloud = TuyaCloud(ID, SECRET, "us", http=Http(fail_token=reply))
        with pytest.raises(TuyaError) as raised:
            _run(cloud.devices())
        assert words in str(raised.value)


def test_the_switch_is_found_whatever_tuya_calls_it():
    from backend.integrations.tuya import switch_code

    assert switch_code([{"code": "countdown_1", "value": 0}, {"code": "switch_1", "value": True}]) == "switch_1"
    assert switch_code([{"code": "switch", "value": False}]) == "switch"
    assert switch_code([{"code": "switch_led", "value": True}]) == "switch_led"
    assert switch_code([{"code": "switch_usb1", "value": True}]) == "switch_usb1"
    assert switch_code([{"code": "cur_power", "value": 12}]) is None


# ===================================================================================================================
# The plugs service: keys checked then sealed, names, honest switching
# ===================================================================================================================
def _plugs(http=None, **kept):
    from backend.services.smart_plugs import SmartPlugs
    from backend.integrations.tuya import TuyaCloud

    http = http or Http()
    service = SmartPlugs(Store(**kept), Audit(), cloud=lambda i, s, r: TuyaCloud(i, s, r, http=http), wait=0)
    return service, http


def test_keys_that_dont_look_like_keys_are_turned_away_before_asking_tuya():
    from backend.services.smart_plugs import PlugError

    service, http = _plugs()
    for access_id, secret in (("short", SECRET), (ID, "too short"), (ID + "!", SECRET)):
        with pytest.raises(PlugError):
            _run(service.connect(access_id, secret, "us"))
    with pytest.raises(PlugError):
        _run(service.connect(ID, SECRET, "mars"))
    assert http.sent == [] and service.store.kept == {}


def test_keys_tuya_refuses_are_not_kept():
    from backend.services.smart_plugs import PlugError

    service, _ = _plugs(Http(fail_token={"code": 1004, "msg": "sign invalid"}))
    with pytest.raises(PlugError) as raised:
        _run(service.connect(ID, SECRET, "us"))
    assert "Access Secret" in str(raised.value)
    assert service.store.kept == {} and not _run(service.connected())


def test_good_keys_are_sealed_and_the_plugs_kept():
    from backend.core.secrets import unseal
    from backend.services.smart_plugs import SETTING

    service, _ = _plugs()
    done = _run(service.connect(f"  {ID} ", SECRET, "us"))
    assert len(done["plugs"]) == 3
    kept = service.store.kept[SETTING]
    assert unseal(kept["id"]) == ID and unseal(kept["secret"]) == SECRET
    assert _run(service.connected()) and [p["name"] for p in _run(service.known())][0] == "Desk Lamp"
    assert ("smartplugs.connected", "3 devices") in service.audit.lines
    view = _run(service.overview())
    assert "secret" not in json.dumps(view).lower() and SECRET not in json.dumps(view)
    assert [p["on"] for p in view["plugs"]] == [False, False, None]   # the offline fan isn't asked
    _run(service.disconnect())
    assert not _run(service.connected())


@pytest.mark.parametrize("said,names", [
    ("desk lamp", ["Desk Lamp"]),
    ("the Desk Lamp plug", ["Desk Lamp"]),
    ("lamp", ["Desk Lamp", "Bed Lamp"]),
    ("my bedroom lamp", []),
    ("heater", ["Space Heater"]),
    ("christmas mode", []),
])
def test_plugs_are_picked_out_by_the_names_in_the_app(said, names):
    from backend.services.smart_plugs import named

    plugs = [{"id": "1", "name": "Desk Lamp"}, {"id": "2", "name": "Bed Lamp"}, {"id": "3", "name": "Space Heater"}]
    assert [p["name"] for p in named(said, plugs)] == names


def test_a_one_word_plug_name_doesnt_catch_longer_phrases():
    from backend.services.smart_plugs import named

    plugs = [{"id": "1", "name": "Light"}]
    assert named("the desk light", plugs) and named("light", plugs)
    assert named("night light mode", plugs) == []
    only = [{"id": "1", "name": "Smart Plug"}]
    assert named("smart plug", only) == only and named("the plug", only) == only


def test_switching_says_what_the_plug_says_afterwards():
    service, http = _plugs()
    _run(service.connect(ID, SECRET, "us"))
    lamp = _run(service.known())[0]
    done = _run(service.switch(lamp, True))
    assert done == {"plug": "Desk Lamp", "on": True, "wanted": True, "changed": True, "already": False}
    assert http.status["d1"][0]["value"] is True
    assert any(kind == "smartplug.switched" and "Desk Lamp on" in what for kind, what in service.audit.lines)
    again = _run(service.switch(lamp, True))
    assert again["already"] and not again["changed"]
    commands = [s for s in http.sent if s[1].endswith("/commands")]
    assert len(commands) == 1                                           # already on: nothing sent


def test_a_plug_that_doesnt_change_is_said_not_to_have():
    service, http = _plugs()
    _run(service.connect(ID, SECRET, "us"))
    lamp = _run(service.known())[0]

    original = http.request

    async def ignores_commands(method, url, headers=None, content=None):
        if url.endswith("/commands"):
            return Reply({"success": True, "result": True})          # "sent", but the plug never changes
        return await original(method, url, headers=headers, content=content)

    http.request = ignores_commands
    done = _run(service.switch(lamp, True))
    assert done["changed"] is False and done["on"] is False
    assert any("didn't confirm" in what for _, what in service.audit.lines)


# ===================================================================================================================
# The words and the tool
# ===================================================================================================================
def _connected():
    service, http = _plugs()
    _run(service.connect(ID, SECRET, "us"))
    return service, http


def test_the_setup_words_work_before_anything_is_connected():
    from backend.ai.tools.smart_plug_tools import plug_match

    for said in ("connect my smart plugs", "Jarvis, set up my Aoycocr plugs", "connect my aoycoor plugs to jarvis",
                 "link my smart life account"):
        assert _run(plug_match(said, None)) == ("smart_plug", {"action": "setup"}), said
    service, _ = _plugs()
    assert _run(plug_match("turn off the desk lamp", service)) is None   # not connected: left to the rest


@pytest.mark.parametrize("said,route", [
    ("turn off the desk lamp", {"action": "off", "plug": "desk lamp"}),
    ("Jarvis, switch the desk lamp on please", {"action": "on", "plug": "desk lamp"}),
    ("turn on the space heater", {"action": "on", "plug": "space heater"}),
    ("toggle the desk lamp", {"action": "toggle", "plug": "desk lamp"}),
    ("turn off all my plugs", {"action": "off", "plug": "all"}),
    ("turn on the kitchen plug", {"action": "on", "plug": "kitchen plug"}),
    ("is the desk lamp on", {"action": "status", "plug": "desk lamp"}),
    ("list my smart plugs", {"action": "list"}),
])
def test_plug_words_route_to_the_plug_tool(said, route):
    from backend.ai.tools.smart_plug_tools import plug_match

    service, _ = _connected()
    assert _run(plug_match(said, service)) == ("smart_plug", route)


@pytest.mark.parametrize("said", ["turn on christmas mode", "turn off the wake word", "turn on do not disturb",
                                  "turn off the lights", "turn the volume up", "is it going to rain"])
def test_other_on_off_words_are_left_alone(said):
    from backend.ai.tools.smart_plug_tools import plug_match

    service, _ = _connected()
    assert _run(plug_match(said, service)) is None


def _tools(**services):
    from backend.ai.tools import smart_plug_tools

    registry = ToolRegistry(ToolContext(**services))
    smart_plug_tools.register(registry)
    return registry


def test_one_plug_switches_without_a_card_but_all_of_them_or_a_heater_asks_first():
    tool = _tools().get("smart_plug")
    assert tool.permission == "smarthome.control"
    risk = lambda **a: tool.risk_for(None, a) or tool.risk
    assert risk(action="off", plug="desk lamp") == Risk.LOW
    assert risk(action="on", plug="desk lamp") == Risk.LOW
    assert risk(action="on", plug="all") == Risk.MEDIUM and risk(action="off", plug="all") == Risk.MEDIUM
    assert risk(action="on", plug="space heater") == Risk.HIGH and risk(action="toggle", plug="the kettle") == Risk.HIGH
    assert risk(action="off", plug="space heater") == Risk.LOW        # turning a heater off is always fine
    assert "heats up" in tool.confirm_summary({"action": "on", "plug": "space heater"})


def test_the_tool_switches_a_plug_and_says_so_truthfully():
    service, http = _connected()
    registry = _tools(smart_plugs=service)
    result = _run(registry.get("smart_plug").handler(registry.context, action="on", plug="desk lamp"))
    assert result.ok and "Desk Lamp is on" in result.message
    result = _run(registry.get("smart_plug").handler(registry.context, action="on", plug="desk lamp"))
    assert result.ok and "already on" in result.message
    result = _run(registry.get("smart_plug").handler(registry.context, action="off", plug="fan"))
    assert not result.ok and "offline" in result.message
    result = _run(registry.get("smart_plug").handler(registry.context, action="off", plug="garage"))
    assert not result.ok and "Desk Lamp" in result.message            # says which plugs there are


def test_a_plug_named_like_a_heater_asks_even_when_the_words_didnt_say_so():
    service, http = _connected()
    asks = Asks(False)
    registry = _tools(smart_plugs=service, confirmations=asks)
    result = _run(registry.get("smart_plug").handler(registry.context, action="on", plug="space"))
    assert not result.ok and asks.asked and http.status["d2"][0]["value"] is False


def test_not_connected_opens_the_steps_instead_of_pretending():
    service, _ = _plugs()
    registry = _tools(smart_plugs=service)
    result = _run(registry.get("smart_plug").handler(registry.context, action="on", plug="desk lamp"))
    assert result.ok and result.data == {"connected": False} and "iot.tuya.com" in result.message


# ===================================================================================================================
# Wiring, the screen and the keys' safety
# ===================================================================================================================
def test_everything_is_wired_in():
    assert "smart_plug_tools" in _read("backend/ai/tools/__init__.py")
    assert 's["smart_plugs"] = SmartPlugs(' in _read("backend/container.py")
    assert "smart_plug_routes" in _read("backend/app.py")
    assert "plug_match(message" in _read("backend/ai/tools/assist_phrases.py")
    assert "'connect my smart plugs'" in _read("backend/services/help.py")
    assert "case 'smartplugs.changed'" in _read("frontend/src/state/store.ts")
    panels = _read("frontend/src/components/Panels.tsx")
    assert "<SmartPlugs />" in panels and "import { SmartPlugs }" in panels


def test_the_keys_go_in_only_at_the_pc_and_never_come_back_out():
    routes = _read("backend/api/smart_plug_routes.py")
    assert "at_the_pc(request)" in routes and "Depends(current_user)" in routes
    assert "permissions.allowed(\"smarthome.control\")" in routes
    card = _read("frontend/src/components/panels/SmartPlugs.tsx")
    assert 'type="password"' in card and "AT_THE_PC" in card and "localStorage" not in card
    assert "iot.tuya.com" in card and "never signs up" in card
    service = _read("backend/services/smart_plugs.py")
    assert "seal(client_id)" in service and "seal(secret)" in service


# ===================================================================================================================
# Timers, routines, scenes and power (the night's additions)
# ===================================================================================================================
from datetime import datetime, timedelta  # noqa: E402


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class Notes:
    def __init__(self):
        self.sent = []

    async def create(self, title, body="", **_):
        self.sent.append((title, body))


class Permissions:
    def __init__(self, on=True):
        self.on = on

    def allowed(self, name):
        return self.on


def _night(http=None, on=True, now=datetime(2026, 12, 23, 21, 0)):
    from backend.services.smart_plugs import SmartPlugs
    from backend.integrations.tuya import TuyaCloud

    http = http or Http()
    clock = Clock(now)
    service = SmartPlugs(Store(), Audit(), cloud=lambda i, s, r: TuyaCloud(i, s, r, http=http), wait=0,
                         permissions=Permissions(on), notifications=Notes(), clock=clock)
    _run(service.connect(ID, SECRET, "us"))
    return service, http, clock


def test_next_run_is_today_if_ahead_else_tomorrow_and_skips_to_weekdays():
    from backend.services.smart_plugs import next_run

    now = datetime(2026, 12, 25, 21, 0)                       # a Friday evening
    assert next_run(now, "23:00") == datetime(2026, 12, 25, 23, 0)
    assert next_run(now, "07:00") == datetime(2026, 12, 26, 7, 0)
    assert next_run(now, "23:00", "tomorrow") == datetime(2026, 12, 26, 23, 0)
    assert next_run(now, "07:00", "", "weekdays") == datetime(2026, 12, 28, 7, 0)     # Monday
    assert next_run(now, "09:00", "", "weekends") == datetime(2026, 12, 26, 9, 0)     # Saturday


def test_a_timer_is_kept_said_plainly_and_runs_when_its_due():
    service, http, clock = _night()
    job = _run(service.add_timer("desk lamp", True, minutes=30))
    assert job["says"] == "Desk Lamp on at 9:30 PM" and not job["already"]
    assert _run(service.tick()) == []                         # not yet
    clock.now += timedelta(minutes=31)
    said = _run(service.tick())
    assert said == ["🔌 Timer: Desk Lamp is on."] and http.status["d1"][0]["value"] is True
    assert _run(service.timers()) == []                       # a one-off timer is gone once run
    assert service.notifications.sent[-1] == ("Smart plug timer", "🔌 Timer: Desk Lamp is on.")


def test_a_repeating_timer_comes_back_the_next_day_and_isnt_set_twice():
    service, http, clock = _night()
    job = _run(service.add_timer("desk lamp", False, at="23:00", repeat="daily"))
    assert job["says"] == "Desk Lamp off at 11:00 PM every day"
    assert _run(service.add_timer("lamp", False, at="23:00", repeat="daily"))["already"]
    http.status["d1"][0]["value"] = True
    clock.now = datetime(2026, 12, 23, 23, 0, 20)
    assert _run(service.tick()) == ["🔌 Timer: Desk Lamp is off."]
    left = _run(service.timers())
    assert len(left) == 1 and left[0]["at"] == "2026-12-24T23:00:00"


def test_a_timer_thats_hours_late_is_missed_not_run():
    service, http, clock = _night()
    _run(service.add_timer("space heater", True, at="22:00"))
    clock.now = datetime(2026, 12, 24, 6, 0)                  # the PC was off all night
    said = _run(service.tick())
    assert "missed" in said[0] and http.status["d2"][0]["value"] is False
    assert not [s for s in http.sent if s[1].endswith("/commands")]


def test_timers_switch_nothing_while_the_permission_is_off():
    service, http, clock = _night(on=False)
    _run(service.add_timer("desk lamp", True, minutes=5))
    clock.now += timedelta(minutes=6)
    said = _run(service.tick())
    assert "“Control smart home” is off" in said[0] and http.status["d1"][0]["value"] is False


def test_timers_are_cancelled_by_plug_name_or_all():
    service, _, _ = _night()
    _run(service.add_timer("desk lamp", False, minutes=10))
    _run(service.add_timer("space heater", False, minutes=20))
    assert [j["plug"] for j in _run(service.cancel_timers("the lamp timer"))] == ["Desk Lamp"]
    assert len(_run(service.cancel_timers("all"))) == 1 and _run(service.timers()) == []


def test_bad_timers_are_refused_with_the_reason():
    from backend.services.smart_plugs import PlugError

    service, _, _ = _night()
    for kwargs in ({"minutes": 0}, {"minutes": 99999}, {"at": "25:00"}, {"minutes": 5, "repeat": "daily"}):
        with pytest.raises(PlugError):
            _run(service.add_timer("desk lamp", True, **kwargs))
    with pytest.raises(PlugError):
        _run(service.add_timer("garage", True, minutes=5))


def test_routines_switch_their_plugs_and_say_so():
    service, http, _ = _night()
    assert _run(service.run_routine("leaving")) == {"done": [], "said": ""}      # nothing set: nothing said
    assert "I'll turn Desk Lamp off when you leave" in _run(service.set_routine("leaving", "desk lamp", False))
    http.status["d1"][0]["value"] = True
    done = _run(service.run_routine("leaving"))
    assert done["said"] == "smart plugs: Desk Lamp is off" and http.status["d1"][0]["value"] is False
    _run(service.set_routine("leaving", "desk lamp", None))
    assert _run(service.routines())["leaving"] == []


def test_the_wake_alarm_turns_its_plugs_on():
    service, http, _ = _night()
    _run(service.set_routine("wake", "desk lamp", True))
    _run(service._woke(None))
    assert http.status["d1"][0]["value"] is True
    assert service.notifications.sent[-1] == ("Smart plugs", "Smart plugs: Desk Lamp is on.")


def test_routines_dont_switch_without_the_permission():
    service, http, _ = _night(on=False)
    _run(service.set_routine("goodnight", "desk lamp", False))
    http.status["d1"][0]["value"] = True
    assert "is off" in _run(service.run_routine("goodnight"))["said"] and http.status["d1"][0]["value"] is True


def test_leaving_and_goodnight_include_the_plugs_in_what_they_say():
    from backend.services.goodnight import Goodnight
    from backend.services.leaving import Leaving

    class Plugs:
        async def run_routine(self, routine):
            return {"done": ["Desk Lamp is off"], "said": "smart plugs: Desk Lamp is off"}

    async def go():
        leaving = Leaving(Store())
        leaving.smart_plugs = Plugs()
        await leaving.set_options({"secure": False, "upkeep": False, "todo": False, "watch": False})
        done = await leaving.leave()
        await leaving.stop()
        return done

    done = _run(go())
    assert "Smart plugs: Desk Lamp is off." in done["said"]
    text = Goodnight.say({"saved": [], "not_saved": [], "unnamed": [], "office": [], "alarm": "", "shutdown": False,
                          "dimmed": True, "plugs": "smart plugs: Desk Lamp is off"})
    assert "Smart plugs: Desk Lamp is off." in text


def test_scenes_keep_how_the_plugs_are_and_put_them_back():
    from backend.services.smart_plugs import PlugError

    service, http, _ = _night()
    http.status["d1"][0]["value"] = True                      # lamp on, heater off
    scene = _run(service.save_scene("movie time"))
    assert {p["name"]: p["on"] for p in scene["plugs"]} == {"Desk Lamp": True, "Space Heater": False}
    http.status["d1"][0]["value"] = False
    http.status["d2"][0]["value"] = True
    done = _run(service.run_scene("Movie Time scene"))
    assert http.status["d1"][0]["value"] is True and http.status["d2"][0]["value"] is False
    assert "Desk Lamp is on" in done["done"]
    for name in ("goodnight", "Good night", "stop", "a"):
        with pytest.raises(PlugError):
            _run(service.save_scene(name))
    assert _run(service.delete_scene("movie time")) == "movie time" and _run(service.scenes()) == []


def test_power_readings_use_the_plugs_own_scale():
    http = Http()
    http.status["d1"] += [{"code": "cur_power", "value": 425}, {"code": "cur_voltage", "value": 1203},
                          {"code": "cur_current", "value": 350}]
    service, _, _ = _night(http)
    lamp = _run(service.known())[0]
    assert _run(service.readings(lamp)) == {"watts": 42.5, "volts": 120.3, "milliamps": 350.0}
    assert _run(service.readings(_run(service.known())[1])) == {}          # the heater doesn't measure


def test_the_card_and_widget_dont_ask_tuya_every_time():
    service, http, _ = _night()
    _run(service.overview())
    before = len(http.sent)
    view = _run(service.overview())
    assert len(http.sent) == before and len(view["plugs"]) == 3            # kept for a minute
    _run(service.overview(fresh=True))
    assert len(http.sent) > before


NOW = datetime(2026, 12, 23, 21, 0)


@pytest.mark.parametrize("said,route", [
    ("turn off the desk lamp in 30 minutes", ("smart_plug_timer", {"action": "add", "plug": "desk lamp", "switch": "off", "minutes": 30})),
    ("turn the desk lamp off at 11", ("smart_plug_timer", {"action": "add", "plug": "desk lamp", "switch": "off", "at": "23:00"})),
    ("turn on the desk lamp at 7 am tomorrow", ("smart_plug_timer", {"action": "add", "plug": "desk lamp", "switch": "on", "at": "07:00", "day": "tomorrow"})),
    ("turn off the desk lamp every night at 11", ("smart_plug_timer", {"action": "add", "plug": "desk lamp", "switch": "off", "at": "23:00", "repeat": "daily"})),
    ("turn on the desk lamp every weekday at 7", ("smart_plug_timer", {"action": "add", "plug": "desk lamp", "switch": "on", "at": "07:00", "repeat": "weekdays"})),
    ("turn on the desk lamp for an hour", ("smart_plug_timer", {"action": "add", "plug": "desk lamp", "switch": "on", "for_minutes": 60})),
    ("in 10 minutes turn off the desk lamp", ("smart_plug_timer", {"action": "add", "plug": "desk lamp", "switch": "off", "minutes": 10})),
    ("what plug timers are set", ("smart_plug_timer", {"action": "list"})),
    ("cancel my plug timers", ("smart_plug_timer", {"action": "cancel", "plug": "all"})),
    ("turn off the desk lamp when I leave", ("smart_plug_routine", {"action": "set", "plug": "desk lamp", "switch": "off", "routine": "leaving"})),
    ("turn the desk lamp off when I go to bed", ("smart_plug_routine", {"action": "set", "plug": "desk lamp", "switch": "off", "routine": "goodnight"})),
    ("turn on the desk lamp when I wake up", ("smart_plug_routine", {"action": "set", "plug": "desk lamp", "switch": "on", "routine": "wake"})),
    ("stop turning off the desk lamp when I leave", ("smart_plug_routine", {"action": "remove", "plug": "desk lamp", "routine": "leaving"})),
    ("save this as movie time", ("smart_plug_scene", {"action": "save", "name": "movie time"})),
    ("make a scene called reading", ("smart_plug_scene", {"action": "save", "name": "reading"})),
    ("list my scenes", ("smart_plug_scene", {"action": "list"})),
    ("how much power is the space heater using", ("smart_plug", {"action": "power", "plug": "space heater"})),
    ("how many watts is the desk lamp drawing", ("smart_plug", {"action": "power", "plug": "desk lamp"})),
])
def test_the_nights_words_route_to_the_plug_tools(said, route):
    from backend.ai.tools.smart_plug_tools import plug_match

    service, _, _ = _night()
    assert _run(plug_match(said, service, now=NOW)) == route


def test_cancelling_a_plug_timer_by_name_needs_one_to_be_set():
    from backend.ai.tools.smart_plug_tools import plug_match

    service, _, _ = _night()
    assert _run(plug_match("cancel the desk lamp timer", service, now=NOW)) is None
    _run(service.add_timer("desk lamp", False, minutes=10))
    assert _run(plug_match("cancel the desk lamp timer", service, now=NOW)) == (
        "smart_plug_timer", {"action": "cancel", "plug": "desk lamp"})


def test_saved_scenes_run_by_name_and_other_words_are_left_alone():
    from backend.ai.tools.smart_plug_tools import plug_match

    service, _, _ = _night()
    assert _run(plug_match("movie time", service, now=NOW)) is None
    _run(service.save_scene("movie time"))
    for said in ("movie time", "start movie time", "turn on movie time", "movie time scene"):
        assert _run(plug_match(said, service, now=NOW)) == ("smart_plug_scene", {"action": "run", "name": "movie time"}), said
    assert _run(plug_match("delete the movie time scene", service, now=NOW)) == (
        "smart_plug_scene", {"action": "delete", "name": "movie time"})


@pytest.mark.parametrize("said", ["cancel the timer", "set a timer for 10 minutes", "turn on christmas mode at 7",
                                  "remind me to turn off the lamp in 30 minutes", "turn off the lights in 10 minutes",
                                  "turn off all my plugs in 10 minutes", "what timers are set"])
def test_other_timer_words_are_left_alone(said):
    from backend.ai.tools.smart_plug_tools import plug_match

    service, _, _ = _night()
    assert _run(plug_match(said, service, now=NOW)) is None


def test_something_that_heats_asks_before_its_set_to_come_on_by_itself():
    tools = _tools()
    timer, routine = tools.get("smart_plug_timer"), tools.get("smart_plug_routine")
    assert timer.risk_for(None, {"action": "add", "plug": "space heater", "switch": "on", "minutes": 5}) == Risk.HIGH
    assert timer.risk_for(None, {"action": "add", "plug": "space heater", "switch": "off", "for_minutes": 30}) == Risk.HIGH
    assert timer.risk_for(None, {"action": "add", "plug": "space heater", "switch": "off", "minutes": 5}) == Risk.LOW
    assert timer.risk_for(None, {"action": "add", "plug": "desk lamp", "switch": "on", "minutes": 5}) == Risk.LOW
    assert routine.risk_for(None, {"action": "set", "plug": "the heater", "switch": "on", "routine": "wake"}) == Risk.HIGH
    service, http, _ = _night()
    asks = Asks(False)
    registry = _tools(smart_plugs=service, confirmations=asks)
    result = _run(registry.get("smart_plug_timer").handler(registry.context, action="add", plug="space", switch="on", minutes=5))
    assert not result.ok and asks.asked and _run(service.timers()) == []


def test_the_timer_tool_says_what_it_set_and_for_minutes_switches_now_and_back():
    service, http, _ = _night()
    registry = _tools(smart_plugs=service)
    call = lambda **a: _run(registry.get("smart_plug_timer").handler(registry.context, **a))
    result = call(action="add", plug="desk lamp", switch="off", at="23:00", repeat="daily")
    assert result.ok and "Desk Lamp off at 11:00 PM every day" in result.message
    result = call(action="add", plug="desk lamp", switch="on", for_minutes=45)
    assert result.ok and "Desk Lamp is on" in result.message and "goes off in 45 minutes" in result.message
    assert http.status["d1"][0]["value"] is True
    assert any(j["says"] == "Desk Lamp off at 9:45 PM" for j in _run(service.timers()))
    assert "Cancelled" in call(action="cancel", plug="all").message


def test_the_plugs_widget_is_offered_and_drawn():
    assert '"plugs": Kind("Smart plugs"' in _read("backend/services/widgets.py")
    kinds = _read("frontend/src/components/Widgets/kinds/index.ts")
    assert "plugs: PlugsWidget" in kinds
    widget = _read("frontend/src/components/Widgets/kinds/Plugs.tsx")
    assert "/smart-plugs/${plug.id}" in widget and "connect my smart plugs" in widget


def test_the_timers_start_with_jarvis_and_stop_with_it():
    source = _read("backend/container.py")
    assert '"downloads_tidy",\n                          "smart_plugs"):' in source
    assert 'await self.get("smart_plugs").stop()' in source
    assert 's["leaving"].smart_plugs = s["smart_plugs"]' in source


# ===================================================================================================================
# Left on: something that heats is mentioned when you leave or say goodnight, and after a couple of hours
# ===================================================================================================================
def test_leaving_mentions_a_heater_thats_still_on():
    service, http, _ = _night()
    assert _run(service.run_routine("leaving"))["said"] == ""
    http.status["d2"][0]["value"] = True                      # the space heater is on
    said = _run(service.run_routine("leaving"))["said"]
    assert said == "heads up: Space Heater is still on (say “turn off the Space Heater”)"
    assert http.status["d2"][0]["value"] is True              # mentioned, never switched without being asked
    assert _run(service.run_routine("wake"))["said"] == ""   # the alarm doesn't nag about it


def test_a_heater_left_on_for_hours_is_said_once():
    service, http, clock = _night()
    http.status["d2"][0]["value"] = True
    assert _run(service.check_hot()) == []                    # first seen on now
    clock.now += timedelta(hours=1)
    assert _run(service.check_hot()) == []
    clock.now += timedelta(hours=1, minutes=1)
    said = _run(service.check_hot())
    assert said and "Space Heater has been on for at least 2 hours" in said[0]
    assert service.notifications.sent[-1][0] == "Smart plug left on"
    clock.now += timedelta(hours=1)
    assert _run(service.check_hot()) == []                    # once, not every 15 minutes
    http.status["d2"][0]["value"] = False
    _run(service.check_hot())
    http.status["d2"][0]["value"] = True
    clock.now += timedelta(minutes=1)
    assert _run(service.check_hot()) == []                    # a new stretch starts from zero
    assert _run(service.set_hot_hours(0)) == 0
    clock.now += timedelta(hours=5)
    assert _run(service.check_hot()) == []                    # switched off


def test_is_anything_still_on():
    from backend.ai.tools.smart_plug_tools import plug_match

    service, http, _ = _night()
    for said in ("is anything still on", "did I leave anything on", "what's still on", "is anything left on"):
        assert _run(plug_match(said, service, now=NOW)) == ("smart_plug", {"action": "on_now"}), said
    registry = _tools(smart_plugs=service)
    assert _run(registry.get("smart_plug").handler(registry.context, action="on_now")).message == "🔌 All your plugs are off."
    http.status["d1"][0]["value"] = True
    assert "Desk Lamp" in _run(registry.get("smart_plug").handler(registry.context, action="on_now")).message
