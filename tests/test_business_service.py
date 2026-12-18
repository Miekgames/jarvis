"""The image maker end to end, and the boundary it must not cross (2.2).

The wallpaper-pack maker was removed; its image maker stays. The single most important test in
this file is the last one: that nothing in the image modules can publish, upload or post.
"""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from backend.business.service import BusinessService, guess, size_name


class _Settings:
    def __init__(self, tmp_path):
        self.DATA_DIR = tmp_path


@pytest.fixture
def service(tmp_path):
    return BusinessService(_Settings(tmp_path))


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


# ---------------------------------------------------------------- catalogue
def test_the_catalogue_lists_what_can_actually_be_made(service):
    catalogue = service.catalogue()
    from backend.business.wallpapers import RESOLUTIONS, STYLES

    assert set(catalogue["styles"]) == set(STYLES)
    assert set(catalogue["sizes"]) == set(RESOLUTIONS)
    assert len(catalogue["palettes"]) >= 10
    for palette in catalogue["palettes"]:
        assert set(palette) >= {"slug", "name", "mood", "dark", "colors"}


def test_nothing_made_yet_is_an_empty_list_not_a_failure(service):
    assert service.images() == []
    assert service.path_of("anything.png") is None


def test_the_pack_maker_is_gone():
    """The owner asked for the wallpaper maker to go and its image maker to stay."""
    import importlib.util

    assert importlib.util.find_spec("backend.business.packs") is None
    root = Path(__file__).resolve().parents[1]
    assert not (root / "scripts" / "build_pack.py").exists()
    assert not (root / "frontend/src/components/panels/WorkshopPanel.tsx").exists()
    from backend.ai.tools import build_registry

    registry = build_registry({})
    names = {tool.name for tool in registry.all()}
    assert {"make_images", "my_images", "image_options", "send_images_to_phone"} <= names
    assert not names & {"wallpaper_pack_create", "wallpaper_estimate", "wallpaper_packs", "wallpaper_options",
                        "send_wallpapers_to_phone"}


# ---------------------------------------------------------------- making
def test_making_images_saves_them_and_lists_them_newest_first(service, tmp_path):
    made = _run(service.make("ember", "mesh", count=2, size="phone", seed=42))
    assert len(made["images"]) == 2 and made["palette"] == "Ember" and made["size"] == "phone"
    assert made["picked"] == []
    files = sorted((tmp_path / "images").glob("*.png"))
    assert len(files) == 2 and all(f.stat().st_size > 1000 for f in files)
    from PIL import Image

    with Image.open(files[0]) as picture:
        assert picture.size == (1290, 2796)
    listed = service.images()
    assert {i["name"] for i in listed} == {f.name for f in files}
    assert listed[0]["title"].startswith("Ember")
    assert service.path_of(listed[0]["name"]) is not None


def test_what_wasnt_said_is_picked_and_said(service):
    made = _run(service.make(count=1, seed=7))
    assert made["palette"] == "Nebula" and made["size"] == "desktop-1080p"
    assert made["picked"] == ["palette", "size"]


def test_at_most_six_at_once(service):
    made = _run(service.make("monochrome", "dunes", count=50, size="desktop", seed=3))
    assert len(made["images"]) == 6


@pytest.mark.parametrize("bad", [{"palette": "plaid"}, {"style": "cubist"}, {"size": "billboard"}])
def test_unknown_choices_say_what_there_is(service, bad):
    arguments = {"palette": "ember", "style": None, "size": None, **bad}
    with pytest.raises(KeyError) as caught:
        _run(service.make(arguments["palette"], arguments["style"], 1, arguments["size"]))
    assert "Available" in str(caught.value) or "Try" in str(caught.value)


def test_only_images_in_its_own_folder_are_handed_out(service, tmp_path):
    (tmp_path / "secret.png").write_bytes(b"x")
    (tmp_path / "images").mkdir()
    for sneaky in ("../secret.png", "..\\secret.png", str(tmp_path / "secret.png"), "notes.txt", ""):
        assert service.path_of(sneaky) is None


@pytest.mark.parametrize("said, palette, style, size", [
    ("make me an image of the ocean", "midnight-harbour", None, None),
    ("make me a purple aurora wallpaper for my phone", "nebula", "aurora", "phone"),
    ("make me 3 pictures of mountains in 4K", None, "dunes", "desktop-4k"),
    ("make me a black and white background", "monochrome", None, None),
    ("make an image with the Deep Forest colours", "deep-forest", None, None),
    ("make me a sunset picture for my ipad", "copper-dusk", None, "tablet"),
])
def test_what_was_asked_for_is_understood(said, palette, style, size):
    assert guess(said) == {"palette": palette, "style": style, "size": size}


@pytest.mark.parametrize("said, size", [("", "desktop-1080p"), ("phone", "phone"), ("4K", "desktop-4k"),
                                        ("desktop-1440p", "desktop-1440p"), ("my ultrawide", "ultrawide")])
def test_sizes_by_name(said, size):
    assert size_name(said) == size


@pytest.mark.parametrize("said, tool, arguments", [
    ("make me an image", "make_images", {"count": 1}),
    ("Jarvis, make me three blue wallpapers for my phone", "make_images",
     {"count": 3, "palette": "midnight-harbour", "size": "phone"}),
    ("can you generate some abstract art", "make_images", {"count": 3}),
    ("make me 2 aurora pictures", "make_images", {"count": 2, "style": "aurora"}),
    ("show my images", "my_images", {}),
    ("what images have you made?", "my_images", {}),
    ("send those images to my phone", "send_images_to_phone", {"device": "phone"}),
])
def test_asking_for_images_plainly(said, tool, arguments):
    from backend.ai.tools.business_tools import image_said

    assert image_said(said) == (tool, arguments)


@pytest.mark.parametrize("said", [
    "make me a 3D model of a dragon", "send me a screenshot", "make an image of my screen",
    "show me the photo of my dog", "make me a sandwich", "send me the picture of the receipt",
    "make me a checklist of art supplies", "make a page with pictures of my dog", "make me a poster image",
])
def test_other_requests_are_not_the_image_maker(said):
    from backend.ai.tools.business_tools import image_said

    assert image_said(said) is None


def test_making_by_asking_says_what_it_did_and_what_it_picked(tmp_path):
    from backend.ai.tools import build_registry

    registry = build_registry({"business": BusinessService(_Settings(tmp_path))})
    result = _run(registry.get("make_images").handler(registry.context, count=1))
    assert result.ok
    assert "Made 1 Nebula image" in result.message and "I picked" in result.message
    told = _run(registry.get("make_images").handler(registry.context, palette="ember", size="phone", count=2))
    assert "Made 2 Ember images" in told.message and "phone size" in told.message
    assert "I picked" not in told.message
    listed = _run(registry.get("my_images").handler(registry.context))
    assert "3 images so far" in listed.message


def test_the_image_maker_has_its_own_place_in_the_menu():
    import re

    root = Path(__file__).resolve().parents[1]
    sidebar = (root / "frontend/src/components/Sidebar.tsx").read_text(encoding="utf-8")
    assert "key: 'images', label: 'Image maker'" in sidebar
    assert "workshop" not in sidebar.lower() and "wallpaper pack" not in sidebar.lower()
    from backend.ai.tools.ui_tools import which_panel

    for said in ("open the image maker", "open my images", "open the workshop"):
        assert which_panel(said) == "images", said
    assert re.search(r"images: <ImagesPanel />", (root / "frontend/src/components/Panels.tsx").read_text(encoding="utf-8"))


def test_the_generation_modules_cannot_reach_the_network():
    """The design rests on the two halves being genuinely separate.

    Generating wallpapers and drafting copy are safe to run unattended from
    a phone precisely because there is no code path from them to a live
    product or a posted message. That is a property of the source, so it is
    checked against the source -- an import added in a hurry would otherwise
    quietly turn a safe subsystem into one that can spend money and post
    under someone's name.

    The selling layer that once sat beside this was removed rather than
    disabled, so there is no longer any exception to carve out: the whole
    package must be unable to reach a network.
    """
    import backend.business as package

    root = Path(package.__file__).parent
    forbidden = ("requests", "httpx", "urllib.request", "aiohttp",
                 "playwright", "smtplib", "praw")

    offenders = []
    for path in sorted(root.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        # Strip comments and docstrings: these modules discuss Pinterest and
        # these services at length in prose, and prose is not a call.
        import ast
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                for bad in forbidden:
                    if name == bad or name.startswith(bad + "."):
                        offenders.append(f"{path.name} imports {name}")

    assert not offenders, (
        "the business modules must not be able to reach the network: "
        + "; ".join(offenders))


