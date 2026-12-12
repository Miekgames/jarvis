"""Getting to know the owner (2.0.3): reading answers, the interview in a conversation, what each answer sets up,
the follow-ups, the card, who is told about it, and the tools, phrases and first-time-today event."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from backend.ai.tools import about_tools
from backend.ai.tools.about_tools import about_said
from backend.core.events import bus
from backend.services import about_you as ay
from backend.services.about_you import AboutError, AboutYou, QUESTIONS


class Launcher:
    """Discord and Spotify are installed; nothing is really opened."""

    def __init__(self):
        self.opened = []

    def knows(self, name):
        return {"discord": "Discord", "spotify": "Spotify", "chrome": "Google Chrome", "notepad": "notepad"}.get(name.lower())

    def open_site(self, url):
        self.opened.append(url)
        return {"ok": True, "message": f"Opened {url}."}

    def launch(self, name):
        self.opened.append(name)
        return {"ok": True, "message": f"Launched {name}."}


class Brain:
    def __init__(self, on=True):
        self.item = {"on": on, "at": "08:00"}

    async def rhythm(self):
        return {"morning": dict(self.item)}

    async def set_rhythm(self, which, on=None, at=""):
        assert which == "morning"
        self.item["at"] = at or self.item["at"]
        return dict(self.item)

    async def morning(self):
        return "☀️ Good morning."


class Web:
    def __init__(self, fail=False):
        self.asked, self.fail = [], fail

    async def news(self, query, count):
        self.asked.append(query)
        if self.fail:
            raise RuntimeError("no network")
        return [{"title": f"Big {query} story", "url": "https://news.example/a", "source": "Paper", "snippet": ""},
                {"title": "Something unrelated", "url": "https://news.example/b", "source": "Paper", "snippet": ""},
                {"title": f"Another {query} story", "url": "http://plain.example/c", "source": "Paper", "snippet": ""},
                {"title": f"Third {query} story", "url": "https://news.example/d", "source": "Other", "snippet": ""}]


@pytest.fixture
def about(settings_store, activity, audit, automations):
    made = AboutYou(settings_store, None, activity, audit, {"brain": Brain(), "automations": automations, "web": Web()},
                    launcher=Launcher(), today=lambda: date(2026, 12, 10))
    return made


class Talk:
    """A conversation: what JARVIS said last is what `said` is shown."""

    def __init__(self, about, name="conv"):
        self.about, self.name, self.last = about, name, ""

    async def say(self, text):
        async def last():
            return self.last

        reply = await self.about.said(text, self.name, last) if self.about.might_be(text, self.name) else None
        self.last = reply if reply is not None else "Something else entirely."
        return reply


# -- reading answers ------------------------------------------------------------------------------
@pytest.mark.parametrize("said,name", [("Sam", "Sam"), ("you can call me sam", "Sam"), ("my name’s Sam.", "Sam"), ("just Sam is fine", "Sam"),
                                       ("I go by Dr. Who", "Dr. Who")])
def test_names(said, name):
    assert ay.name_in(said) == name


@pytest.mark.parametrize("said", ["", "!!", "well it depends on how I feel that day", "x" * 60])
def test_not_names(said):
    with pytest.raises(AboutError):
        ay.name_in(said)


@pytest.mark.parametrize("said,things", [
    ("I like gaming, 3D printing and F1, oh and cooking", ["gaming", "3D printing", "F1", "cooking"]),
    ("I play a lot of Valorant and watch anime", ["Valorant", "anime"]),
    ("I usually open chrome first, then discord", ["chrome", "discord"]),
    ("not much", []),
])
def test_separate_things(said, things):
    assert ay.things_in(said) == things


@pytest.mark.parametrize("said,clock", [("7", "07:00"), ("6:45am", "06:45"), ("half past 7", "07:30"), ("quarter to 8", "07:45"), ("eight thirty", "08:30"),
                                        ("noon", "12:00"), ("2", "14:00"), ("2am", "02:00"), ("10pm", "22:00"), ("it depends", ""), ("25:00", "")])
def test_times(said, clock):
    assert ay.clock_in(said) == clock


@pytest.mark.parametrize("said,when", [("the first time each day", "first"), ("every morning at 9", "09:00"), ("only when I say start my day", "asked"),
                                       ("when I log in", "first"), ("first", "first"), ("asked", "asked")])
def test_when_to_open(said, when):
    assert ay.when_in(said) == when


def test_birthdays():
    found = ay.birthdays_in("Sam is my sister, birthday May 4; my mum's birthday is 12 June and Tom's birthday is March 3rd; Rex is my dog; "
                            "Al's birthday is Feb 31")
    assert found == [{"who": "Sam", "month": 5, "day": 4}, {"who": "your mum", "month": 6, "day": 12}, {"who": "Tom", "month": 3, "day": 3}]


def test_only_real_https_sites():
    assert ay.site_in("YouTube") == "https://youtube.com"
    assert ay.site_in("http://example.com/a") == "https://example.com/a"
    for bad in ("javascript:alert(1)", "file:///c:/x", "notepad.exe", "router.lan", "localhost", "a b.com", "https://x.com/?q=a&b", "\\\\server\\share"):
        assert ay.site_in(bad) == ""


# -- the interview ------------------------------------------------------------------------------------
async def test_the_whole_interview_sets_everything_up(about, settings_store, automations):
    talk = Talk(about)
    first = await talk.say("Hey Jarvis, get to know me")
    assert "What should I call you?" in first and "skip" in first and "stay on this PC" in first
    assert "Nice to meet you, Sam." in await talk.say("call me sam")
    assert (await settings_store.get("personality"))["address_user_as"] == "Sam"
    assert "normal day" in await talk.say("gaming, cooking and space")
    assert "open first" in await talk.say("work 9 to 5, gym after")
    reply = await talk.say("Discord, spotify, youtube.com and FrobnicatorX")
    assert "couldn't find “FrobnicatorX”" in reply and "When should I open them" in reply
    reply = await talk.say("the first time I'm on each day")
    assert "From tomorrow" in reply and "What time does your day" in reply
    [made] = await automations.list()
    assert made["trigger"] == {"kind": "event", "event": "awareness.first_today"}
    assert [a.get("name") or a["arguments"]["address"] for a in made["actions"]] == ["Discord", "Spotify", "https://youtube.com"]
    assert "ready at 07:30" in await talk.say("around half past 7")
    assert about.services["brain"].item["at"] == "07:30"
    assert "gaming, cooking and space" in await talk.say("my interests")
    assert "Any food" in await talk.say("no")                              # no teams
    assert "Who should I know" in await talk.say("love Thai, allergic to peanuts")
    assert "Sam's birthday (May 4)" in await talk.say("Sam is my sister, birthday May 4")
    assert "Do you have a 3D printer" in await talk.say("learning Spanish")
    assert "How do you like your answers" in await talk.say("a Bambu A1 mini")
    assert "Last one" in await talk.say("short please")
    done = await talk.say("never call me sir")
    assert "That's everything" in done and "You page" in done
    assert about.pending("conv") is None and not (await about.overview())["left"]
    block = await about.context_block()
    assert "allergic to peanuts" in block and "learning Spanish" in block and "never call me sir" in block
    told = await about.told()                                                # read back to them: "you", not "they"
    assert told[0].startswith("You like to be called: ") and not any("They" in t or "Their" in t for t in told)
    assert await talk.say("thanks") is None


async def test_skip_stop_back_why_and_carrying_on_later(about):
    talk = Talk(about)
    await talk.say("get to know me")
    assert "The name I use for you" in await talk.say("why do you ask?")
    assert "What are you into" in await talk.say("skip")
    assert "What should I call you?" in await talk.say("go back")
    assert "What are you into" in await talk.say("Alex")
    assert "carry on where we stopped" in await talk.say("that's enough for now")
    assert await talk.say("cooking") is None                               # nothing is waiting any more
    later = Talk(about, "another")
    assert "Where were we" in await later.say("get to know me better")
    assert "What are you into" in later.last


async def test_an_order_or_a_question_in_the_middle_is_not_an_answer(about):
    talk = Talk(about)
    await talk.say("get to know me")
    await talk.say("Sam")
    for other in ("what's the weather?", "set a timer for 5 minutes", "remind me to call mum at 5"):
        talk.about._ask_next("conv", "interests", ay.BY_KEY["interests"].ask)
        talk.last = ay.BY_KEY["interests"].ask
        assert await talk.say(other) is None
        assert about.pending("conv") is None
    assert "interests" not in (await about._load())["answers"]


async def test_the_conversation_moved_on(about):
    talk = Talk(about)
    await talk.say("get to know me")
    talk.last = "It's 7 degrees and raining."
    assert await talk.say("Sam") is None
    assert (await about.overview())["answered"] == 0


async def test_an_answer_that_cannot_be_used_is_asked_again(about):
    talk = Talk(about)
    for key in ("name", "interests", "days"):
        await about.skip(key)
    await talk.say("get to know me")
    reply = await talk.say("FrobnicatorX")
    assert "couldn't find" in reply and "youtube.com" in reply
    assert "When should I open them" in await talk.say("Discord")
    reply = await talk.say("hmm whatever you think")
    assert "start my day" in reply
    assert "Say “start my day”" in await talk.say("only when I ask")


# -- what each answer sets up, and undoing it -------------------------------------------------------------
async def test_deleting_an_answer_undoes_what_it_set_up(about, settings_store, automations):
    await settings_store.patch("personality", {"address_user_as": "Boss", "response_length": "balanced"})
    await about.answer("name", "Sam")
    await about.answer("name", "Alex")
    await about.answer("style", "detailed")
    await about.answer("start", "6:30")
    await about.answer("opens", "discord")
    await about.answer("opens_when", "8:15")
    [made] = await automations.list()
    assert made["trigger"] == {"kind": "schedule", "cron": "15 8 * * *"}
    assert "put back" in await about.forget("name")
    assert "put back" in await about.forget("style")
    personality = await settings_store.get("personality")
    assert personality["address_user_as"] == "Boss" and personality["response_length"] == "balanced"
    assert "08:00" in await about.forget("start") and about.services["brain"].item["at"] == "08:00"
    assert "automation with it" in await about.forget("opens")
    assert await automations.list() == [] and await about.usuals() == []
    with pytest.raises(AboutError):
        await about.forget("opens")
    assert "name" not in (await about.overview())["left"]                  # deleted on purpose: not asked again


async def test_a_setting_changed_since_is_left_alone(about, settings_store):
    await about.answer("name", "Sam")
    await settings_store.patch("personality", {"address_user_as": "Captain"})
    await about.forget("name")
    assert (await settings_store.get("personality"))["address_user_as"] == "Captain"


async def test_changing_what_opens_remakes_the_one_automation(about, automations):
    await about.answer("opens", "Discord")
    await about.answer("opens_when", "first")
    await about.answer("opens", "Spotify and gmail")
    [made] = await automations.list()
    assert "Spotify" in made["name"] and "Discord" not in json.dumps(made)
    await about.answer("opens_when", "asked")
    assert await automations.list() == []
    assert [i["name"] for i in await about.usuals()] == ["Spotify", "Gmail"]
    await about.answer("opens", "nothing")
    assert await about.usuals() == []


async def test_a_brief_that_is_off_stays_off(about):
    about.services["brain"] = Brain(on=False)
    assert "brief is off" in (await about.answer("start", "7"))["says"]
    assert about.services["brain"].item["on"] is False


async def test_awareness_off_is_said(about):
    async def off():
        return False

    about.services["awareness"] = SimpleNamespace(enabled=off)
    await about.answer("opens", "Discord")
    assert "off in Settings" in (await about.answer("opens_when", "first"))["says"]


async def test_kept_encrypted_and_forgotten_whole(about, settings_store, db, monkeypatch):
    monkeypatch.setattr(ay, "protect", lambda text: "enc:" + text[::-1])
    monkeypatch.setattr(ay, "reveal", lambda text: text[4:][::-1] if str(text).startswith("enc:") else text)
    await about.answer("food", "allergic to peanuts")
    row = await db.fetch_one("SELECT value FROM settings WHERE key = 'about_you'")
    assert "peanuts" not in row["value"] and "food" not in row["value"]
    assert "peanuts" in await about.context_block()
    await about.forget_all()
    overview = await about.overview()
    assert await about.context_block() == "" and overview["answered"] == 0 and not overview["started"]


# -- follow-ups -------------------------------------------------------------------------------------------
async def test_a_follow_up_from_the_model_must_be_a_decent_question(about):
    replies = ["How much money do you make?", "I think you are great.", "\"What are you cooking this week?\"\nJust curious."]
    prompts = []

    async def ask(prompt, system="", **_):
        prompts.append(prompt)
        return replies.pop(0)

    about.ask = ask
    await about.answer("interests", "cooking")
    assert await about.think_of_one() in ay.MORE                            # prying: not asked
    assert await about.think_of_one() in ay.MORE                            # not a question
    assert await about.more() == "What are you cooking this week?"
    assert await about.more() == "What are you cooking this week?"          # kept, not thought of twice
    assert "Into: cooking" in prompts[0]
    assert await about.answer_more("What are you cooking this week?", "ramen") == "Good to know."
    assert "ramen" in await about.context_block()
    [more] = (await about.overview())["more"]
    await about.change_more(more["id"], "pho")
    assert "pho" in await about.context_block()
    await about.change_more(more["id"], "")
    assert (await about.overview())["more"] == []


async def test_an_online_model_is_not_told_without_a_yes(about):
    called = []

    async def ask(prompt, system="", **_):
        called.append(prompt)
        return "What are you cooking?"

    about.ask, about.online = ask, lambda: True
    await about.answer("interests", "cooking")
    assert await about.more() in ay.MORE and not called
    assert not await about.allowed_online()
    await about.configure(share_online=True)
    assert await about.allowed_online()
    assert await about.more(fresh=True) == "What are you cooking?" and called


async def test_one_follow_up_after_interests_then_on_with_the_questions(about):
    async def ask(prompt, system="", **_):
        return "Which games are you playing at the moment?"

    about.ask = ask
    talk = Talk(about)
    await talk.say("get to know me")
    await talk.say("Sam")
    assert "Which games are you playing" in await talk.say("gaming")
    assert "normal day" in await talk.say("mostly Hades")
    assert "mostly Hades" in await about.context_block()


async def test_ask_me_something(about):
    talk = Talk(about)
    question = await talk.say("ask me something")
    assert question in ay.MORE
    assert "ask me another" in await talk.say("jazz")
    second = await talk.say("ask me another")
    assert second in ay.MORE and second != question
    assert await talk.say("skip") == "No problem."
    assert await talk.say("ask me something else") not in (question, second)


# -- the card -----------------------------------------------------------------------------------------------
async def test_the_card_offers_then_waits_then_asks_one_a_day(about):
    assert (await about.card())["kind"] == "start"
    await about.answer_card("later")
    assert (await about.card())["kind"] == ""
    about.today = lambda: date(2026, 12, 13)
    assert (await about.card())["kind"] == "start"
    await about.answer("name", "Sam")
    assert (await about.card())["kind"] == ""                               # they've only just been at it
    about.today = lambda: date(2026, 12, 14)
    assert (await about.card())["kind"] == "continue"
    for question in QUESTIONS:
        await about.skip(question.key)
    assert (await about.card())["kind"] == ""
    about.today = lambda: date(2026, 12, 15)
    assert (await about.card())["kind"] == ""                               # thinking of one
    await about._thinking
    card = await about.card()
    assert card["kind"] == "question" and card["title"] in ay.MORE
    await about.pass_more(card["title"])
    assert (await about.card())["kind"] == ""                               # one a day
    about.today = lambda: date(2026, 12, 16)
    await about.configure(now_and_then=False)
    assert (await about.card())["kind"] == "" and about._thinking.done()


async def test_no_means_no(about):
    await about.answer_card("no")
    about.today = lambda: date(2027, 12, 10)
    assert (await about.card())["kind"] == ""
    with pytest.raises(AboutError):
        await about.answer_card("maybe")


# -- the morning ------------------------------------------------------------------------------------------------
async def test_birthdays_in_the_brief(about):
    await about.answer("people", "Sam is my sister, birthday December 13; Jess's birthday is Dec 10; Kim's birthday is Dec 15; my birthday is Dec 11")
    [line] = await about.morning_lines()
    assert "Sam's birthday is in 3 days (Sunday)." in line and "Jess's birthday is today." in line and "Kim" not in line
    assert "Your birthday is tomorrow." in line


async def test_headlines_only_when_asked_for(about):
    web = about.services["web"]
    await about.answer("interests", "space and cooking")
    assert await about.morning_lines() == [] and not web.asked
    await about.answer("news", "my interests")
    [line] = await about.morning_lines()
    assert "Space: Big space story (Paper)" in line and "Cooking:" in line and web.asked == ["space", "cooking"]
    await about.answer("news", "none")
    assert await about.morning_lines() == [] and await about.topics() == ["space", "cooking"]
    await about.answer("news", "electric cars and F1")
    assert await about.topics(brief=True) == ["electric cars", "F1"]


async def test_headlines_fit_the_topic_and_open_safely(about):
    [found] = await about.headlines(["space"])
    assert [i["title"] for i in found["items"]] == ["Big space story", "Third space story"]


# -- apps they use, to pick from ------------------------------------------------------------------------------------
async def test_suggestions_are_apps_they_really_use(about):
    async def usage(hours, limit):
        return [{"app": "Discord.exe", "category": "communication"}, {"app": "explorer.exe", "category": "system"},
                {"app": "python.exe", "category": "other"}, {"app": "chrome.exe", "category": "browser"}, {"app": "game.exe", "category": "gaming"}]

    about.services["awareness"] = SimpleNamespace(usage=usage)
    assert await about.often_open() == ["Discord", "Google Chrome"]


# -- tools and phrases ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,tool", [
    ("start my day", "start_my_day"), ("Jarvis, let's start my day", "start_my_day"), ("open my usual things", "start_my_day"),
    ("what's new for me?", "new_for_me"), ("anything interesting today?", "new_for_me"), ("show me my news", "new_for_me"),
    ("what do you know about me?", "about_me"), ("when I first get on my PC, open Discord and Spotify", "tell_about_me"),
    ("open Discord when I first use my computer each day", "tell_about_me"),
])
def test_phrases(said, tool):
    assert about_said(said)[0] == tool


@pytest.mark.parametrize("said", ["start my day planner", "what's new?", "open discord", "when I get home, open the garage", "tell me about mitosis",
                                  "what do you know about Mercury", "start the dishwasher"])
def test_not_phrases(said):
    assert about_said(said) is None


async def test_the_tools(about, registry, everything_granted, monkeypatch):
    from backend.systemmon import apps

    about_tools.register(registry)
    launcher = about._launcher
    monkeypatch.setattr(apps, "shared_launcher", lambda: launcher)
    about.services["registry"] = registry
    registry.context._services.update(about_you=about, brain=about.services["brain"])
    result = await registry.dispatch("start_my_day", {"brief": False})
    assert not result.ok and "don't know what you open first" in result.message
    result = await registry.dispatch("tell_about_me", {"topic": "opens", "text": "gmail", "when": "first", "replace": True})
    assert result.ok and "From tomorrow" in result.message
    result = await registry.dispatch("start_my_day", {})
    assert result.ok and launcher.opened == ["https://mail.google.com"] and "Opened Gmail" in result.message and "Good morning" in result.message
    await registry.dispatch("tell_about_me", {"topic": "interests", "text": "space"})
    await registry.dispatch("tell_about_me", {"topic": "interests", "text": "chess"})
    assert await about.topics() == ["space", "chess"]
    news = await registry.dispatch("new_for_me", {})
    assert "**Space**" in news.message and len(news.meta["links"]) == 2
    assert not (await registry.dispatch("open_site", {"address": "file:///c:/windows"})).ok
    assert "What should I call you" in (await registry.dispatch("get_to_know_me", {})).message


def test_every_new_tool_is_really_registered():
    """The document tools were written, tested on their own, and never switched on in the app."""
    from backend.ai.tools import build_registry

    registry = build_registry({})
    for name in ("create_document", "change_document", "my_documents", "get_to_know_me", "tell_about_me", "forget_about_me", "open_site",
                 "start_my_day", "new_for_me", "team_scores", "follow_team", "score_alerts"):
        assert registry.get(name) is not None, name


# -- through the orchestrator ---------------------------------------------------------------------------------------------
def test_might_be_costs_nothing_for_everything_else(about):
    assert about.might_be("get to know me", None) and about.might_be("ask me another question", "c")
    assert not about.might_be("what's the weather", "c") and not about.might_be("get to know me the weather", "c")


# -- the first time at the PC each day --------------------------------------------------------------------------------------
async def test_first_time_today_is_told_once(db, settings, settings_store, activity):
    from backend.intelligence.awareness import AwarenessService

    service = AwarenessService(db, settings, settings_store, activity)
    heard = []
    bus.subscribe("awareness.first_today", lambda event: heard.append(event.data["day"]))
    morning = datetime(2026, 12, 10, 8, 0)
    assert not await service._first_today(morning)                          # the very first day: unknown
    assert not await service._first_today(morning + timedelta(hours=5))
    assert not await service._first_today(datetime(2026, 12, 11, 2, 30))      # up late: still the 10th
    assert await service._first_today(datetime(2026, 12, 11, 7, 0))
    again = AwarenessService(db, settings, settings_store, activity)        # JARVIS restarted
    assert not await again._first_today(datetime(2026, 12, 11, 9, 0))


async def test_coming_back_counts_only_after_a_long_time_away(db, settings, settings_store, activity, monkeypatch):
    from backend.intelligence import awareness

    service = awareness.AwarenessService(db, settings, settings_store, activity)
    clock, state, firsts = [1_000_000.0], {"idle": 0.0, "app": "LockApp.exe"}, []

    async def first(now=None):
        firsts.append(clock[0])
        return True

    async def quiet(*_a, **_k):
        return None

    monkeypatch.setattr(awareness.time, "time", lambda: clock[0])
    monkeypatch.setattr(awareness, "idle_seconds", lambda: state["idle"])
    monkeypatch.setattr(awareness, "foreground_window", lambda: {"app": state["app"], "title": "", "pid": 0})
    service._first_today = first

    async def look(idle, app, after=0):
        clock[0] += after
        state.update(idle=idle, app=app)
        await service._tick()

    await look(0, "LockApp.exe")
    assert not firsts                                       # at the lock screen isn't at the PC yet
    await look(0, "code.exe", 3)
    assert len(firsts) == 1                                 # signed in: JARVIS had just started
    await look(200, "code.exe", 600)
    await look(0, "code.exe", 60)
    assert len(firsts) == 1                                 # a few minutes' break
    await look(200, "code.exe", 600)
    await look(0, "code.exe", 8 * 3600)
    assert len(firsts) == 2                                 # a night away


def test_said_when_building_an_automation():
    from backend.automations.builder import trigger_of

    assert trigger_of("I first use my PC each day")["trigger"]["event"] == "awareness.first_today"


async def test_your_3d_printer(settings_store, activity, audit, automations, tmp_path):
    from backend.services.models3d import Models3D

    shelf = Models3D(tmp_path)
    shelf.set_gap(0.3)
    about = AboutYou(settings_store, None, activity, audit,
                     {"brain": Brain(), "automations": automations, "web": Web(), "models3d": shelf},
                     launcher=Launcher(), today=lambda: date(2026, 12, 10))
    done = await about.answer("printer", "a Bambu A1 mini")
    assert "180 × 180 × 180 mm" in done["says"]
    assert shelf.printer() == {"gap_mm": 0.3, "name": "Bambu Lab A1 mini", "bed_mm": [180, 180, 180]}
    with pytest.raises(AboutError):
        await about.answer("printer", "a fancy new one")
    assert (await about.answer("printer", "nah, I've got an Ender 3"))["answer"] != "none"
    assert shelf.printer()["bed_mm"] == [220, 220, 250]
    assert "printer" in "\n".join(about._facts(await about._load(), to_them=True)).lower()
    assert "Deleted" in await about.forget("printer")
    assert shelf.printer() == {"gap_mm": 0.3}                        # the bed goes, the fit test's gap stays
    assert (await about.answer("printer", "I don't have one"))["answer"] == "none"
    assert shelf.printer() == {"gap_mm": 0.3}
