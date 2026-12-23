"""The song finder (3.0, idea 69). A pretend web search and a pretend Spotify: nothing goes online."""
import asyncio
from pathlib import Path

from backend.services.song_finder import SongFinder, ask_for, guesses, say, song_in

ROOT = Path(__file__).resolve().parent.parent


def _run(coro):
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


PAGES = [
    {"title": "Queen – Bohemian Rhapsody Lyrics | Genius Lyrics", "url": "https://genius.com/x", "snippet": "Is this the real life"},
    {"title": "Queen - Bohemian Rhapsody (Official Video Remastered) - YouTube", "url": "https://www.youtube.com/watch?v=x"},
    {"title": "Bohemian Rhapsody (Remastered 2011) lyrics by Queen - Musixmatch", "url": "https://www.musixmatch.com/x"},
    {"title": "Bohemian Rhapsody - Wikipedia", "url": "https://en.wikipedia.org/wiki/Bohemian_Rhapsody"},
    {"title": "What song goes 'is this the real life'? : r/music", "url": "https://www.reddit.com/x"},
    {"title": "Top 10 songs of the 70s - Rolling Stone", "url": "https://www.rollingstone.com/x"},
    {"title": "Panic! At The Disco - Bohemian Rhapsody Lyrics | AZLyrics.com", "url": "https://www.azlyrics.com/x"},
]


class Web:
    def __init__(self, pages=PAGES, error=None):
        self.pages, self.error, self.asked = pages, error, []

    async def search(self, query, max_results=6):
        self.asked.append((query, max_results))
        if self.error:
            raise RuntimeError(self.error)
        return list(self.pages)


class Spotify:
    def __init__(self, connected=True, tracks=None):
        self.is_connected = connected
        self.tracks = tracks if tracks is not None else [
            {"name": "Bohemian Rhapsody - Remastered 2011", "by": "Queen", "uri": "spotify:track:abc"}]
        self.asked = []

    async def connected(self):
        return self.is_connected

    async def search(self, query, kinds="track"):
        self.asked.append(query)
        return {"track": self.tracks}


def test_songs_in_page_titles():
    assert song_in(PAGES[0]["title"]) == ("Bohemian Rhapsody", "Queen")
    assert song_in(PAGES[1]["title"]) == ("Bohemian Rhapsody", "Queen")
    assert song_in(PAGES[2]["title"]) == ("Bohemian Rhapsody", "Queen")
    assert song_in("The Girl from Ipanema by Stan Getz - Songfacts") == ("The Girl from Ipanema", "Stan Getz")
    assert song_in("Daft Punk: One More Time Lyrics") == ("One More Time", "Daft Punk")
    for title in (PAGES[3]["title"], PAGES[4]["title"], PAGES[5]["title"], "", "Lyrics - Search"):
        assert song_in(title) is None, title
    assert ask_for("“is this the real life”", False) == '"is this the real life" lyrics song'
    assert ask_for("a girl from Ipanema", True) == "song about a girl from Ipanema"
    # Two formats seen on a real search: Shazam's, and SongMeanings' count of meanings.
    assert song_in("Bohemian Rhapsody – Maira Martins: Song Lyrics, Music Videos & Concerts") == \
        ("Bohemian Rhapsody", "Maira Martins")
    assert song_in("Mamma lyrics by Freddie Mercury, 4 meanings. Mamma explained") == ("Mamma", "Freddie Mercury")
    found = guesses(PAGES)
    assert len(found) == 1 and found[0]["song"] == "Bohemian Rhapsody" and found[0]["votes"] == 4
    assert found[0]["artist"] == "Queen" and found[0]["artists"] == ["Queen", "Panic! At The Disco"], "3 of 4 agree"
    assert len(found[0]["pages"]) == 4
    covers = guesses([PAGES[0], PAGES[6], {"title": "G4 - Bohemian Rhapsody Lyrics | Genius Lyrics", "url": "https://g"}])
    assert covers[0]["artist"] == "" and covers[0]["votes"] == 3, "no singer named when the pages disagree"


def test_found_and_ready_to_play():
    web, spotify = Web(), Spotify()
    view = _run(SongFinder(web, spotify).find("is this the real life"))
    assert web.asked == [('"is this the real life" lyrics song', 10)]
    assert view["best"]["song"] == "Bohemian Rhapsody" and view["spotify"]["uri"] == "spotify:track:abc"
    assert spotify.asked == ["Bohemian Rhapsody Queen"]
    said = say(view)
    assert said.startswith("That sounds like Bohemian Rhapsody by Queen (4 pages name it).") and "press Play" in said
    assert "real life" not in str(view["best"]) and "snippet" not in str(view), "no lyrics are kept or shown"


def test_honest_when_unsure_or_offline():
    covers = _run(SongFinder(Web([PAGES[0], PAGES[6]]), Spotify()).find("is this the real life"))
    assert covers["best"]["song"] == "Bohemian Rhapsody" and covers["best"]["artist"] == ""
    assert "different singers (Queen, Panic! At The Disco)" in say(covers) and "Spotify has it by Queen" in say(covers)
    unsure = _run(SongFinder(Web([PAGES[0], {"title": "Adele - Hello Lyrics", "url": "https://h"}]), Spotify())
                  .find("is this the real life"))
    assert unsure["best"] is None and len(unsure["others"]) == 2 and "don't agree" in say(unsure)
    nothing = _run(SongFinder(Web([PAGES[3], PAGES[4]]), None).find("la la la la"))
    assert nothing["best"] is None and "couldn't work out" in say(nothing) and nothing["results"]
    alone = _run(SongFinder(Web([PAGES[0]]), Spotify(connected=False)).find("is this the real life"))
    assert alone["best"]["song"] == "Bohemian Rhapsody" and alone["spotify"] is None
    assert "Connect Spotify" in say(alone)
    missing = _run(SongFinder(Web(), Spotify(tracks=[{"name": "Something Else", "by": "X", "uri": "spotify:track:z"}]))
                   .find("is this the real life"))
    assert missing["spotify"] is None and "isn't on Spotify" in say(missing)
    for words, error in (("hi", None), ("is this the real life", "Search is off")):
        try:
            _run(SongFinder(Web(error=error), None).find(words))
            raise AssertionError("should have said why")
        except ValueError as exc:
            assert str(exc)


def test_said_and_shown(monkeypatch):
    from backend.ai.tools import song_finder_tools
    from backend.ai.tools.registry import ToolContext, ToolRegistry
    from backend.ai.tools.song_finder_tools import song_said
    from backend.core.events import bus

    assert song_said("what's the song that goes 'is this the real life'") == \
        ("find_song", {"words": "is this the real life", "about": False})
    assert song_said("Jarvis, what song has the lyrics “hello from the other side”?") == \
        ("find_song", {"words": "hello from the other side", "about": False})
    assert song_said("find the song about a girl from Ipanema") == \
        ("find_song", {"words": "a girl from Ipanema", "about": True})
    assert song_said("which song is about a yellow submarine") == \
        ("find_song", {"words": "a yellow submarine", "about": True})
    assert song_said("what song is playing") is None and song_said("play a song") is None

    published = []
    monkeypatch.setattr(bus, "publish", lambda kind, data=None, source="": published.append(kind))
    registry = ToolRegistry(ToolContext(song_finder=SongFinder(Web(), Spotify())))
    song_finder_tools.register(registry)
    done = _run(registry.get("find_song").handler(registry.context, words="is this the real life"))
    assert done.ok and "Bohemian Rhapsody" in done.message and published == ["song.found"]
    assert registry.get("find_song").permission == "web.search"

    from backend.ai.tools.assist_phrases import assist_said

    assert _run(assist_said("what's the song that goes is this the real life", None)) == \
        ("find_song", {"words": "is this the real life", "about": False})


def test_the_card_and_play_button():
    card = (ROOT / "frontend/src/components/SongCard.tsx").read_text(encoding="utf-8")
    assert "Play on Spotify" in card and "found.spotify &&" in card and "/songs/play" in card
    assert "No lyrics are shown" in card and "snippet" not in card
    routes = (ROOT / "backend/api/song_routes.py").read_text(encoding="utf-8")
    assert 'startswith("spotify:track:")' in routes and "connected()" in routes
    store = (ROOT / "frontend/src/state/store.ts").read_text(encoding="utf-8")
    assert "case 'song.found'" in store
    assert "<SongCard />" in (ROOT / "frontend/src/App.tsx").read_text(encoding="utf-8")
    assert "song_routes" in (ROOT / "backend/app.py").read_text(encoding="utf-8")
