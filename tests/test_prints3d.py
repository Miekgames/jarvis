"""3D printing day to day: the print log, the filament on the shelf, a model in only some colours,
and a reminder when a print is done (services/prints3d.py, models3d.py, models3d_tools.py)."""
import io
import zipfile
from datetime import datetime

import pytest

from backend.ai.tools import assist_phrases, models3d_tools
from backend.scheduler import phrases
from backend.services import models3d, prints3d
from backend.services.checklists import Checklists


async def never(*_args, **_kwargs):
    raise AssertionError("no AI here")


@pytest.fixture
def shelf(tmp_path):
    return models3d.Models3D(tmp_path, ask=never)


@pytest.mark.parametrize("said, went", [
    ("it came out great", "good"), ("came out a bit stuck", "stuck"), ("the gears won't turn", "stuck"),
    ("it's wobbly", "loose"), ("the joints fell apart", "loose"), ("it was spaghetti", "failed"),
    ("great but a bit loose", "loose"), ("", ""),
])
def test_how_it_went(said, went):
    assert prints3d.how_it_went(said) == went


@pytest.mark.parametrize("said, tool, args", [
    ("the print will be done in 3h40", "schedule_notification", {"when": "in 3h40"}),
    ("my print finishes at 9:30", "schedule_notification", {"when": "at 9:30"}),
    ("I have black, white and red PLA", "set_filaments", {"colours": ["black", "white", "red"], "material": "PLA", "add": False}),
    ("I bought some blue PETG", "set_filaments", {"colours": ["blue"], "add": True}),
    ("my filaments are black and white", "set_filaments", {"colours": ["black", "white"]}),
    ("I'm out of white PLA", "filament_low", {"colour": "white", "out": True}),
    ("I'm running low on black filament", "filament_low", {"colour": "black", "out": False}),
    ("which filaments do I need for the dragon", "filament_colours", {"model": "dragon"}),
    ("make the dragon only black and white", "only_my_colours", {"model": "dragon", "colours": ["black", "white"]}),
    ("make it in my colours", "only_my_colours", {"model": "", "colours": []}),
    ("use all its colours again", "only_my_colours", {"colours": ["all"]}),
    ("I have a Bambu A1 mini", "set_printer", {}),
    ("I have black shoes", None, {}),
    ("I'm out of milk", None, {}),
    ("make the report only two pages", None, {}),
    ("make the dragon red", None, {}),
])
def test_printing_phrases(said, tool, args):
    found = models3d_tools.model_said(said)
    assert (found[0] if found else None) == tool
    for key, value in args.items():
        assert found[1][key] == value


def test_print_times_are_understood():
    now = datetime(2026, 12, 10, 19, 30)
    assert phrases.parse("in 3h40", now).says == "in 3 hours 40 minutes (at 11:10 PM)"
    assert phrases.parse("in 3 hours and 40 minutes", now).says == "in 3 hours 40 minutes (at 11:10 PM)"
    assert phrases.parse("in 2h", now).says.startswith("in 2 hours")
    assert phrases.parse("in 45m", now).says.startswith("in 45 minutes")
    assert phrases.parse("in 1.5 hours", now).says.startswith("in 1.5 hours")       # as before


@pytest.mark.asyncio
async def test_printed_only_when_its_a_3d_model(shelf):
    await shelf.make("a flexi dragon")
    assert await models3d_tools.print_match("I printed the dragon, it came out a bit stuck", shelf) == \
        ("log_3d_print", {"model": "dragon", "how": "it came out a bit stuck"})
    assert (await models3d_tools.print_match("the dragon came out great", shelf))[0] == "log_3d_print"
    assert await models3d_tools.print_match("I printed my boarding pass", shelf) is None
    assert await models3d_tools.print_match("I printed it", shelf) is None              # paper, as likely as not
    assert (await models3d_tools.print_match("I 3D printed it and it failed", shelf))[1]["model"] == ""
    assert await models3d_tools.print_match("what did I print", shelf) is None          # nothing logged: paper
    assert (await models3d_tools.print_match("show my 3D prints", shelf))[0] == "list_3d_prints"


@pytest.mark.asyncio
async def test_the_print_log_and_what_to_try_next(shelf, registry, everything_granted):
    models3d_tools.register(registry)
    registry.context._services.update({"models3d": shelf})
    await shelf.make("a flexi dragon")
    stuck = await registry.dispatch("log_3d_print", {"model": "dragon", "how": "came out a bit stuck"})
    assert stuck.ok and "Logged" in stuck.message and "my printer's gap is 0.5" in stuck.message
    assert shelf.gap() == 0.4                                              # only ever suggested
    loose = await registry.dispatch("log_3d_print", {"model": "dragon", "how": "the joints fall apart"})
    assert "2 times now" in loose.message and "my printer's gap is 0.3" in loose.message
    listed = await registry.dispatch("list_3d_prints", {"when": "this month"})
    assert listed.ok and "2 prints this month" in listed.message and "Flexi dragon" in listed.message
    assert (await registry.dispatch("list_3d_prints", {"when": "today"})).data["prints"]
    assert (await shelf.list())[0]["printed"] == 2


@pytest.mark.asyncio
async def test_filament_and_the_shopping_list(shelf, registry, everything_granted, db):
    models3d_tools.register(registry)
    lists = Checklists(db)
    registry.context._services.update({"models3d": shelf, "checklists": lists})
    kept = await registry.dispatch("set_filaments", {"colours": ["black", "white", "red"], "material": "PLA"})
    assert kept.ok and "black, white and red PLA" in kept.message
    low = await registry.dispatch("filament_low", {"colour": "white", "material": "PLA", "out": True})
    assert low.ok and "out of white PLA" in low.message and "started a Shopping list" in low.message
    again = await registry.dispatch("filament_low", {"colour": "white", "material": "PLA"})
    assert "already" in again.message
    shopping = await lists.get((await lists.find("shopping"))["id"])
    assert [i["text"] for i in shopping["items"]] == ["white PLA"]
    assert {f["colour"]: f["low"] for f in shelf.filaments()} == {"black": False, "white": True, "red": False}
    await registry.dispatch("set_filaments", {"colours": ["white"], "material": "PLA", "add": True})       # bought more
    assert {f["colour"]: f["low"] for f in shelf.filaments()} == {"black": False, "white": False, "red": False}
    shelf.set_gap(0.3)
    assert shelf.printer()["gap_mm"] == 0.3 and len(shelf.filaments()) == 3                                # kept side by side


@pytest.mark.asyncio
async def test_a_model_in_only_my_colours(shelf, registry, everything_granted):
    models3d_tools.register(registry)
    registry.context._services.update({"models3d": shelf})
    dragon = await shelf.make("a green flexi dragon")
    own = {p["color"] for p in (await shelf.get(dragon["id"]))["spec"]["parts"]}
    needs = await registry.dispatch("filament_colours", {"model": "dragon"})
    assert needs.ok and "mostly green" in needs.message and "Tell me what you have" in needs.message
    shelf.set_filaments(["black", "white"], "PLA")
    needs = await registry.dispatch("filament_colours", {"model": "dragon"})
    assert "You don't have green" in needs.message
    mine = await registry.dispatch("only_my_colours", {"model": "dragon"})
    assert mine.ok and "now only black and white" in mine.message and "green →" in mine.message
    shown = await shelf.get(dragon["id"])
    assert {p["color"] for p in shown["spec"]["parts"]} <= {models3d._COLOURS["black"], models3d._COLOURS["white"]}
    data, _, _ = await shelf.export(dragon["id"], "3mf")
    model = zipfile.ZipFile(io.BytesIO(data)).read("3D/3dmodel.model").decode("utf-8")
    assert "#3FA34D" not in model.upper()                                  # no green left in the file
    assert (await registry.dispatch("filament_colours", {"model": "dragon"})).data["missing"] == []
    back = await registry.dispatch("only_my_colours", {"model": "dragon", "colours": ["all"]})
    assert back.ok and {p["color"] for p in (await shelf.get(dragon["id"]))["spec"]["parts"]} == own
    assert not (await registry.dispatch("only_my_colours", {"model": "dragon", "colours": ["sparkly"]})).ok


def test_nearest_colour():
    palette = [models3d._COLOURS["black"], models3d._COLOURS["white"], models3d._COLOURS["red"]]
    assert models3d.nearest(models3d._COLOURS["orange"], palette) == models3d._COLOURS["red"]
    assert models3d.nearest(models3d._COLOURS["silver"], palette) == models3d._COLOURS["white"]
    assert models3d.nearest(models3d._COLOURS["navy"], palette) == models3d._COLOURS["black"]


@pytest.mark.asyncio
async def test_the_phrases_reach_the_tools(shelf):
    await shelf.make("a flexi dragon")
    context = {"models3d": shelf}
    assert (await assist_phrases.assist_said("I printed the dragon, it came out great", context))[0] == "log_3d_print"
    assert (await assist_phrases.assist_said("I'm out of white PLA", context))[0] == "filament_low"
    assert await assist_phrases.assist_said("I printed my boarding pass", context) is None


@pytest.mark.asyncio
async def test_the_screens_buttons(shelf, audit, monkeypatch):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from backend.api import models3d_routes
    from backend.api.deps import current_user

    services = {"models3d": shelf, "audit": audit}
    monkeypatch.setattr(models3d_routes.container, "get", lambda name: services.get(name))
    app = FastAPI()
    app.include_router(models3d_routes.router, prefix="/api")
    app.dependency_overrides[current_user] = lambda: {"id": "owner"}
    dragon = await shelf.make("a green flexi dragon")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post(f"/api/models3d/{dragon['id']}/palette", json={"colours": []})).status_code == 400
        shelf.set_filaments(["black", "white"], "PLA")
        assert (await client.get("/api/models3d")).json()["works"]["filaments"][0]["colour"] == "black"
        painted = (await client.post(f"/api/models3d/{dragon['id']}/palette", json={"colours": []})).json()
        assert painted["palette"] and {p["color"] for p in painted["spec"]["parts"]} <= set(painted["palette"])
        assert painted["updated"] != dragon["updated"]                 # so the screen draws it again
        back = (await client.post(f"/api/models3d/{dragon['id']}/palette", json={"colours": ["all"]})).json()
        assert back["palette"] == []
        logged = (await client.post(f"/api/models3d/{dragon['id']}/printed", json={"how": "stuck"})).json()
        assert logged["printed"] == 1 and "my printer's gap is 0.5" in logged["message"]
        shelf.set_bed("Bambu Lab A1 mini", [180, 180, 180])
        whole = (await client.get(f"/api/models3d/{dragon['id']}")).json()
        assert whole["fits"] == "no" and 15 < whole["fit_cm"] < 18.3
        fitted = (await client.post(f"/api/models3d/{dragon['id']}/resize", json={"cm": whole["fit_cm"], "measure": "longest"})).json()
        assert fitted["fits"] in ("straight", "corner")


def test_people_by_name_or_who_they_are():
    from backend.services.about_you import person_in

    said = "Sam is my sister, birthday May 4; Rex is my dog; my mum's birthday is 12 June; my best friend Alex"
    assert person_in(said, "Sam") == {"name": "Sam", "relation": "sister", "pet": False, "month": 5, "day": 4}
    assert person_in(said, "my sister")["name"] == "Sam"
    assert person_in(said, "my dog") == {"name": "Rex", "relation": "dog", "pet": True}
    assert person_in(said, "my mom") == {"name": "", "relation": "mum", "pet": False, "month": 6, "day": 12}
    assert person_in(said, "my best friend")["name"] == "Alex"
    assert person_in(said, "my brother") is None and person_in(said, "Bob") is None


@pytest.mark.parametrize("said, who", [
    ("make a birthday present for Sam", "Sam"), ("make my sister something for her birthday", "my sister"),
    ("3D print a gift for my dog", "my dog"), ("make Sam a present", "Sam"),
    ("make something for dinner", None), ("make something for Sam", None), ("make a present for me", None),
])
def test_gift_phrases(said, who):
    found = models3d_tools.model_said(said)
    assert (found[1]["who"] if found and found[0] == "make_3d_gift" else None) == who


@pytest.mark.asyncio
async def test_a_gift_for_someone_they_know(shelf, registry, everything_granted):
    from datetime import date, timedelta

    class About:
        async def person(self, who):
            from backend.services.about_you import person_in
            soon = date.today() + timedelta(days=10)
            return person_in(f"Sam is my sister, birthday {soon.strftime('%B')} {soon.day}; Rex is my dog", who)

    models3d_tools.register(registry)
    registry.context._services.update({"models3d": shelf, "about_you": About()})
    gift = await registry.dispatch("make_3d_gift", {"who": "my sister"})
    assert gift.ok and "heart keychain that says “Sam”" in gift.message and "in 10 days" in gift.message
    assert "Nothing is printed or sent" in gift.message
    made = await shelf.get(gift.data["model"])
    assert made["spec"]["words"]["text"] == "Sam" and made["spec"]["words"]["kind"] == "keychain"
    tag = await registry.dispatch("make_3d_gift", {"who": "my dog"})
    assert "round pet tag that says “Rex”" in tag.message
    unknown = await registry.dispatch("make_3d_gift", {"who": "my brother"})
    assert not unknown.ok and "your brother's name" in unknown.message
    assert (await registry.dispatch("make_3d_gift", {"who": "Jo"})).ok          # a name they just said


def test_supports_only_where_something_hangs_over_air():
    def box(name, at, size):
        return {"name": name, "shape": "box", "at": at, "size": size, "color": "#ffffff", "turn": [0, 0, 0]}

    tower = {"title": "Tower", "parts": [box("base", [0, 1, 0], [4, 2, 4]), box("top", [0, 3, 0], [2, 2, 2])]}
    assert models3d.hanging(tower) == []
    assert "without supports" in models3d.how_to_print(tower)
    tee = {"title": "Tee", "parts": [box("post", [0, 1.5, 0], [1, 3, 1]), box("bar", [0, 3.5, 0], [6, 1, 1])]}
    assert models3d.hanging(tee) == ["bar"]
    assert "Turn supports on in your printer's app: bar hangs out over air" in models3d.how_to_print(tee)
    tiny = {"title": "Tiny", "parts": [box("post", [0, 1.5, 0], [1, 3, 1]), box("nub", [0.6, 2.5, 0], [0.4, 0.2, 0.4])]}
    assert models3d.hanging(tiny) == []                     # 0.08 cm² under it: it bridges


def test_floating_looks_at_the_real_shapes_not_their_boxes():
    def part(name, shape, at, size):
        return {"name": name, "shape": shape, "at": list(at), "size": list(size), "color": "#ffffff", "turn": [0, 0, 0]}

    head = part("head", "sphere", (0, 5, 0), (10, 10, 10))
    # Inside the head's box but off the round head: it would print loose.
    assert models3d.floating({"title": "h", "parts": [head, part("eye", "sphere", (4, 9, 4), (1, 1, 1))]}) == ["eye"]
    assert models3d.floating({"title": "h", "parts": [head, part("eye", "sphere", (0, 8, 4), (1.4, 1.4, 1.4))]}) == []
    bars = [part("a", "box", (0, 0.5, 0), (10, 1, 1)), part("b", "box", (0, 0.5, 0), (1, 1, 10))]
    assert models3d.floating({"title": "plus", "parts": bars}) == []                     # crossing, no corner inside
    inner = [part("a", "box", (0, 2, 0), (4, 4, 4)), part("b", "sphere", (0, 2, 0), (1, 1, 1))]
    assert models3d.floating({"title": "in", "parts": inner}) == []                      # wholly inside
    ring = [part("ring", "torus", (0, 0.5, 0), (10, 1, 10)), part("ball", "sphere", (0, 0.5, 0), (2, 2, 2))]
    assert models3d.floating({"title": "ring", "parts": ring}) == ["ball"]               # in the hole, touching nothing
