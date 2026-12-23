"""Game launcher (3.0, the owner's list 46). Pretend Steam and Epic folders and a pretend launcher only: the real
game folders are never read and no game is ever started."""
from __future__ import annotations

import json

from backend.ai.tools.game_tools import games_said
from backend.services.game_library import GameLibrary, best


def _acf(appid, name, flags=4):
    return f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n\t"StateFlags"\t\t"{flags}"\n}}\n'


def _library(tmp_path):
    steam, other, epic = tmp_path / "Steam", tmp_path / "Games2", tmp_path / "Manifests"
    for folder in (steam / "steamapps", other / "steamapps", epic):
        folder.mkdir(parents=True)
    (steam / "steamapps" / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n}\n'
        % (str(steam).replace("\\", "\\\\"), str(other).replace("\\", "\\\\")), encoding="utf-8")
    (steam / "steamapps" / "appmanifest_1245620.acf").write_text(_acf(1245620, "ELDEN RING"), encoding="utf-8")
    (steam / "steamapps" / "appmanifest_228980.acf").write_text(_acf(228980, "Steamworks Common Redistributables"),
                                                               encoding="utf-8")
    (other / "steamapps" / "appmanifest_730.acf").write_text(_acf(730, "Counter-Strike 2"), encoding="utf-8")
    (other / "steamapps" / "appmanifest_292030.acf").write_text(_acf(292030, "The Witcher 3: Wild Hunt"), encoding="utf-8")
    (other / "steamapps" / "appmanifest_1.acf").write_text(_acf(1, "Half Downloaded", flags=1026), encoding="utf-8")
    (epic / "A.item").write_text(json.dumps({"DisplayName": "Rocket League®", "AppName": "Sugar",
                                             "AppCategories": ["public", "games", "applications"]}), encoding="utf-8")
    (epic / "B.item").write_text(json.dumps({"DisplayName": "Unreal Editor", "AppName": "UE_5",
                                             "AppCategories": ["engines"]}), encoding="utf-8")
    (epic / "C.item").write_text(json.dumps({"DisplayName": "Jazz Jackrabbit 2", "AppName": "Jazz",
                                             "AppCategories": ["games"]}), encoding="utf-8")
    started = []
    return GameLibrary(steam=steam, epic=epic, start=lambda url: started.append(url) or True, look=False), started


def test_reading_the_launchers_own_lists(tmp_path):
    library, _ = _library(tmp_path)
    names = [g["name"] for g in library.games()]
    assert names == ["Counter-Strike 2", "ELDEN RING", "Jazz Jackrabbit 2", "Rocket League®", "The Witcher 3: Wild Hunt"]
    elden = library.find("elden ring")
    assert elden == {"name": "ELDEN RING", "store": "Steam", "id": "1245620", "url": "steam://rungameid/1245620"}
    assert library.find("rocket league")["url"] == "com.epicgames.launcher://apps/Sugar?action=launch&silent=true"
    assert library.find("cs2")["name"] == "Counter-Strike 2" and library.find("witcher 3")["id"] == "292030"
    assert library.find("half downloaded") is None, "not finished installing"
    assert library.find("unreal editor") is None, "not a game"
    assert best("eldn ring", library.games())["name"] == "ELDEN RING", "a slip of the tongue"
    assert best("ring", library.games()) is None and best("the", library.games()) is None


def test_play_is_claimed_only_for_a_game(tmp_path):
    library, _ = _library(tmp_path)
    assert games_said("play Elden Ring", library) == ("play_game", {"name": "ELDEN RING"})
    assert games_said("Jarvis, launch Rocket League for me.", library) == ("play_game", {"name": "Rocket League®"})
    assert games_said("play counter strike", library) == ("play_game", {"name": "Counter-Strike 2"})
    assert games_said("play some jazz", library) is None and games_said("play jazz", library) is None
    assert games_said("open the witcher 3", library) == ("play_game", {"name": "The Witcher 3: Wild Hunt"})
    assert games_said("play some music", library) is None and games_said("open spotify", library) is None
    assert games_said("what games do I have?", library) == ("list_games", {})
    assert games_said("play Elden Ring", None) is None


async def test_the_tools(tmp_path):
    from backend.ai.tools import game_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry

    library, started = _library(tmp_path)
    registry = ToolRegistry(ToolContext(game_library=library))
    game_tools.register(registry)
    played = await registry.get("play_game").handler(registry.context, name="elden ring")
    assert played.ok and played.message == "Starting ELDEN RING through Steam." and started == ["steam://rungameid/1245620"]
    missing = await registry.get("play_game").handler(registry.context, name="Minecraft")
    assert not missing.ok and "Minecraft" in missing.message and started == ["steam://rungameid/1245620"]
    listed = await registry.get("list_games").handler(registry.context)
    assert listed.message.startswith("You have 5 games installed:\nSteam (3): Counter-Strike 2, ELDEN RING, The Witcher 3")
    assert "Epic (2): Jazz Jackrabbit 2, Rocket League®" in listed.message


async def test_said_to_jarvis_instantly(tmp_path):
    from backend.ai.tools.assist_phrases import assist_said
    from backend.ai.tools.registry import ToolContext

    library, started = _library(tmp_path)
    assert await assist_said("play Elden Ring", ToolContext(game_library=library)) == ("play_game", {"name": "ELDEN RING"})
    assert await assist_said("play Elden Ring", ToolContext()) is None, "no library: the model decides"
    assert await assist_said("what games do I have?", ToolContext()) == ("list_games", {})
    assert started == [], "said is not started: the tool does that"
