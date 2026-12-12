"""Everyday things (everyday3d.py), checked layer by layer the way a printer sees them: the nut screws on and
can't be pulled off, the lid slides in and can't lift out, a cable clicks into each channel, a phone fits the stand."""
import math

import numpy as np
import pytest
from PIL import Image, ImageDraw

from backend.services import everyday3d, works3d
from backend.services.works3d import WorksError, changed, clean, wanted

from .test_works3d import frame, grown, hits, layer, moved, touch


def built(text, gap=0.4):
    return {p.name: p.solids for p in works3d.pieces({**clean(wanted(text)[0]), "gap": gap})}


@pytest.mark.parametrize("gap", [0.3, 0.4, 0.6])
def test_the_nut_screws_on_with_the_gap_all_round(gap):
    parts = built("nut and bolt", gap)
    bolt, t = parts["bolt"], everyday3d.THREAD
    for turns in (1, 4, 6):
        on = moved(parts["nut"], dx=-everyday3d.nut_apart(), dz=t["head"] + turns * t["pitch"])
        zs = [t["head"] + turns * t["pitch"] + z for z in np.arange(0.2, t["nut"] - 0.1, 0.35)]
        assert not hits(on, bolt, zs, by=gap * 0.85), turns
        up = moved(on, dz=t["pitch"] / 2)                    # pulled straight up, without turning: the threads catch
        assert hits(up, bolt, [z + t["pitch"] / 2 for z in zs])


def test_a_bigger_nut_and_bolt_keep_the_same_gap():
    o = {**clean(wanted("nut and bolt")[0]), "scale": 1.5, "gap": 0.4}
    parts = {p.name: p.solids for p in works3d.pieces(o)}
    t = everyday3d.THREAD
    on = moved(parts["nut"], dx=-everyday3d.nut_apart() * 1.5, dz=(t["head"] + 3 * t["pitch"]) * 1.5)
    zs = [(t["head"] + 3 * t["pitch"]) * 1.5 + z for z in np.arange(0.3, t["nut"] * 1.5 - 0.2, 0.5)]
    assert not hits(on, parts["bolt"], zs, by=0.4 * 0.85)


@pytest.mark.parametrize("gap", [0.3, 0.4, 0.6])
def test_the_lid_slides_in_and_stays_on(gap):
    parts = built("box with a sliding lid", gap)
    s = everyday3d.box_sizes(gap)
    shut = moved(parts["lid"], dx=-everyday3d.box_apart(), dz=s["tall"] - s["lid"])
    zs = list(np.arange(s["tall"] - s["lid"] + 0.05, s["tall"] - 0.02, 0.15))
    assert not hits(shut, parts["box"], zs, by=gap * 0.85)
    for out in (8.0, 25.0, 50.0):                            # slides out of the open end
        assert not hits(moved(shut, dy=-out), parts["box"], zs, by=gap * 0.5)
    assert hits(moved(shut, dz=1.0), parts["box"], [z + 1.0 for z in zs])          # can't lift out
    assert hits(moved(shut, dz=-1.0), parts["box"], [z - 1.0 for z in zs])         # or fall in
    assert hits(moved(shut, dy=1.5), parts["box"], zs)                             # or go through the far end


@pytest.mark.parametrize("text, cables, thick", [("cable clip", 3, 5.0), ("cable clip for 1 thick cable", 1, 8.0),
                                                 ("cable clip for 6 cables of 3 mm", 6, 3.0)])
def test_each_cable_clicks_in_and_stays(text, cables, thick):
    o = clean(wanted(text)[0])
    assert (o["cables"], o["thick"]) == (cables, thick)
    clip = works3d.pieces(o)[0].solids
    s = everyday3d.clip_sizes(o)
    box = frame(clip)
    here = layer(clip, everyday3d.CLIP_TALL / 2, box)
    assert s["opening"] < thick                              # narrower than the cable: it clicks in
    for i in range(cables):
        x = -s["wide"] / 2 + 1.5 + (i + 0.5) * s["pitch"]
        cable = Image.new("L", here.size)
        r, (cx, cy) = thick / 2 * 12, ((x - box[0][0]) * 12, (s["centre"] - box[0][1]) * 12)
        ImageDraw.Draw(cable).ellipse((cx - r, cy - r, cx + r, cy + r), fill=255)
        assert not touch(here, cable), i                     # the cable fits in its channel
        assert touch(here, grown(cable, 0.5)), i             # snugly
    assert s["deep"] > s["centre"] + 0.2 and s["centre"] - s["room"] >= 2.9      # a wall behind each cable


@pytest.mark.parametrize("text, thick", [("phone stand", 12), ("tablet stand", 16)])
def test_a_phone_fits_the_stand(text, thick):
    o = clean(wanted(text)[0])
    s = everyday3d.stand_sizes(o)
    stand = works3d.pieces(o)[0].solids
    lean = math.radians(everyday3d.LEAN)
    assert thick / math.sin(lean) < s["slot"]                # a phone this thick, leaning back, fits between the lip and the rest
    box = frame(stand)
    above = layer(stand, s["seat"] + 2, box)
    phone = Image.new("L", above.size)
    y0, y1 = -thick / math.sin(lean), -0.2                   # the bottom of a phone leaning on the rest
    ImageDraw.Draw(phone).rectangle(((-30 - box[0][0]) * 12, (y0 - box[0][1]) * 12, (30 - box[0][0]) * 12, (y1 - box[0][1]) * 12), fill=255)
    assert not touch(above, phone)
    seat = layer(stand, s["seat"] - 0.5, box)
    assert touch(seat, phone)                                # it stands on the ledge
    plug = Image.new("L", seat.size)                         # a charging plug, 12 × 6 mm, goes down the slot
    ImageDraw.Draw(plug).rectangle(((-6 - box[0][0]) * 12, (-s["slot"] / 2 - 3 - box[0][1]) * 12, (6 - box[0][0]) * 12, (-s["slot"] / 2 + 3 - box[0][1]) * 12), fill=255)
    assert not any(touch(layer(stand, z, box), plug) for z in np.arange(0.5, s["seat"], 2.0))


def test_what_they_ask_for():
    assert clean(wanted("a stand for my ipad")[0])["tablet"] is True
    assert wanted("make me a hinged box")[1].startswith("A printed hinge needs pins lying on their side")
    for text in ("make me a box", "a toy box", "phone case", "a stand"):
        assert wanted(text) is None, text


def test_what_can_change():
    clip = clean(wanted("cable clip")[0])
    assert changed(clip, "for 5 cables")["cables"] == 5 and changed(clip, "for 8 mm cables")["thick"] == 8.0
    assert changed(clip, "add a cable")["cables"] == 4 and changed(clip, "too tight")["thick"] == 5.5
    stand = clean(wanted("phone stand")[0])
    assert changed(stand, "for a tablet")["tablet"] is True and changed(stand, "make it black")["color"] == "black"
    for thing, change in ((clip, "make it bigger"), (stand, "make it bigger"), (stand, "looser")):
        with pytest.raises(WorksError):
            changed(thing, change)
    assert changed(clean(wanted("nut and bolt")[0]), "make them blue")["color"] == "blue"
    assert changed(clean(wanted("box with a sliding lid")[0]), "make it bigger")["scale"] == 1.25


@pytest.mark.parametrize("said", ["make me a phone stand", "make me a tablet stand", "make me a cable clip for 4 cables",
                                  "make me a cable clip for 3 cables, 6 mm", "make me a nut and bolt",
                                  "make me a box with a sliding lid", "make me a box with a hinge", "make me a hinged box"])
def test_typed_requests_reach_the_builder(said):
    from backend.ai.tools import models3d_tools
    assert models3d_tools.model_said(said) == ("make_3d_model", {"description": said[len("make me "):]})
    assert wanted(said) is not None
