"""v1.9: requests of several steps, wishes, and doing a job in another app.

From the owner's own use: "look at Best Buy PCs ... once you are done email the
results to ..." -- the search ran, the email never did, and nothing said so.
"""
import asyncio

import pytest

from backend.ai.orchestrator import claims_action
from backend.ai.steps import (drop_false_claims, expected_tools, not_done_note, plan_context, refers_back,
                              split_steps, wish_options, wish_said)
from backend.ai.understand import asked_for

INCIDENT = ("look at best buy pcs, find the best ones, the budget is 2,000. once you are done "
            "email the results to sam.example@example.com")


def run(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(asyncio.new_event_loop())


# -- splitting ----------------------------------------------------------------------------
@pytest.mark.parametrize("said,steps", [
    (INCIDENT, ["look at best buy pcs, find the best ones, the budget is 2,000",
                "email the results to sam.example@example.com"]),
    ("research Switch 2 emulators for Android and then email me the findings",
     ["research Switch 2 emulators for Android", "email me the findings"]),
    ("open spotify and play my workout playlist", ["open spotify", "play my workout playlist"]),
    ("click Save in Notepad and then close Notepad", ["click Save in Notepad", "close Notepad"]),
    ("add apples to my test list and then remind me in 2 hours to buy bananas",
     ["add apples to my test list", "remind me in 2 hours to buy bananas"]),
    ("summarise my unread emails. Also add milk to my grocery list.",
     ["summarise my unread emails", "add milk to my grocery list"]),
])
def test_requests_of_several_jobs_are_split_in_order(said, steps):
    assert split_steps(said) == steps


@pytest.mark.parametrize("said", [
    "remind me to call Mum and email Dad",                 # one reminder
    "make a grocery list: eggs, milk and bread",           # one list
    "add butter and eggs to my grocery list",
    "add bread and play dough to my list",                 # "play" is an item here
    "if it rains tomorrow then remind me to bring an umbrella",   # one condition
    "I need to email the landlord tomorrow at 3 and call the bank",
    "what's 15% of 240",
    "check off eggs and milk",
    "copy the selection from Chrome into Word",
    "in the JARVIS Test Pad, put Ada in the Name box and press Say hello",   # one job in one app
    "use the JARVIS Test Pad to say hello to Ada",
])
def test_one_job_stays_one(said):
    assert len(split_steps(said)) == 1


def test_which_steps_can_be_checked_off():
    assert expected_tools("email the results to sam.example@example.com") >= {"send_email"}
    assert "volume_control" in expected_tools("turn the volume to 30%")
    assert "log_set" not in expected_tools("turn the volume to 30%")
    assert expected_tools("find the best ones, the budget is 2,000") == set()     # the model's to judge
    assert expected_tools("send it to my phone") >= {"send_file_to_device"}
    assert "launch_app" in expected_tools("open spotify")


def test_a_step_that_uses_what_came_before():
    assert refers_back("email the results to Sam")
    assert refers_back("send it to my phone")
    assert not refers_back("it's time to work out")
    assert not refers_back("play my workout playlist")


def test_the_model_is_given_one_step_at_a_time():
    said = plan_context(["look up PCs", "email the results to Sam"], [], "look up PCs")
    assert "1. look up PCs" in said and "2. email the results to Sam" in said
    assert "Do ONLY this step now: “look up PCs”" in said


# -- never claimed --------------------------------------------------------------------------
def test_claims_about_a_step_that_never_ran_are_taken_out():
    reply = ("Here are the best PCs:\n\n1. [A](https://a.example)\n\nI've also sent the details to "
             "sam.example@example.com. Let me know if you need more!\n\nYou should receive the email shortly.\n\n"
             "I will now send the results to sam.example@example.com.")
    cleaned = drop_false_claims(reply, ["email the results to sam.example@example.com"], claims_action)
    assert "sent" not in cleaned and "receive" not in cleaned and "will now send" not in cleaned
    assert "[A](https://a.example)" in cleaned and "Let me know if you need more!" in cleaned


def test_the_not_done_note_says_why():
    note = not_done_note([("email the results to Sam", "Email isn't connected yet.")])
    assert "Not done: “email the results to Sam” — Email isn't connected yet." in note
    assert not_done_note([]) == ""


def test_the_email_step_is_allowed_to_send():
    """The guard refused send_email: 'email' only counted at the very start."""
    assert asked_for("send_email", INCIDENT)
    assert not asked_for("send_email", "help me write an email to my boss")


# -- wishes -------------------------------------------------------------------------------------
@pytest.mark.parametrize("said,wish", [
    ("It's getting annoying having to open Discord every time", True),
    ("I keep forgetting to drink water", True),
    ("i wish you could tell me when my game finishes downloading", True),
    ("I'm tired of typing the same email every morning", True),
    ("open discord", False),
    ("what's the weather", False),
])
def test_wishes_are_told_apart_from_orders(said, wish):
    assert wish_said(said) is wish


def test_a_wish_is_offered_only_what_jarvis_can_really_set_up():
    from backend.ai.tools import build_registry

    options = wish_options(build_registry({}))
    assert "send my notifications to Discord" in options and "remind me to drink water every hour" in options


# -- understanding --------------------------------------------------------------------------------
def test_advice_is_not_a_wikipedia_lookup():
    """'what should I pack for Chicago?' went to Wikipedia, which had no article."""
    assert not asked_for("wikipedia_lookup", "what should I pack for a weekend in Chicago in December?")
    assert asked_for("wikipedia_lookup", "tell me about the Eiffel Tower")
    assert asked_for("wikipedia_lookup", "how tall is Mount Everest")


def test_working_an_app_takes_words_that_ask_for_it():
    assert asked_for("use_app", "in the JARVIS Test Pad, put Ada in the Name box and press Say hello")
    assert asked_for("use_app", "use the JARVIS Test Pad to say hello to Ada")
    assert not asked_for("use_app", "what's the weather tomorrow")


# -- use_app: look, act, check -----------------------------------------------------------------------
class _Window:
    def __init__(self, title="JARVIS Test Pad", process="testpad.exe"):
        self.title, self.process = title, process

    def describe(self):
        return {"title": self.title, "process": self.process}


class _Pad:
    """A fake test pad: a Name field, Say hello, Delete everything."""

    def __init__(self):
        self.name, self.status, self.window = "", "nothing pressed yet", _Window()

    def available(self):
        return {"ok": True}

    async def find_window(self, wanted):
        return self.window

    async def windows(self):
        return [self.window]

    async def read(self, window):
        return {"fields": [{"field": "Name", "value": self.name}], "can_press": ["Say hello (button)",
                "Delete everything (button)"], "text": ["Name", self.status]}


class _Registry:
    """Runs app_type / app_click on the fake pad, and records every call."""

    def __init__(self, pad, refuse=()):
        self.pad, self.calls, self.refuse = pad, [], set(refuse)

    async def dispatch(self, tool, arguments, conversation_id=None, **_):
        from backend.ai.tools.registry import ToolResult

        self.calls.append((tool, dict(arguments)))
        if tool in self.refuse:
            return ToolResult(False, None, "You didn't approve it, so I didn't press it.")
        if tool == "app_type":
            self.pad.name = arguments["text"]
        elif tool == "app_click" and arguments["target"] == "Say hello":
            self.pad.status = "hello pressed: " + self.pad.name
        elif tool == "app_click" and arguments["target"] == "Delete everything":
            self.pad.status = "DELETE pressed"
        return ToolResult(True, None, "ok")


class _Brain:
    """The model, scripted: plans in order, and answers 'is it met?' as told."""

    def __init__(self, registry, plans, met=lambda prompt: False):
        self.registry, self.plans, self.met, self.prompts = registry, list(plans), met, []

    async def ask(self, prompt, system="", **_):
        self.prompts.append(prompt)
        if prompt.startswith("Goal:") and "Has EVERY part of the goal been done?" in prompt:
            return '{"met": true, "proof": "hello pressed: Ada"}' if self.met(prompt) else '{"met": false}'
        return self.plans.pop(0) if self.plans else '{"do": "stuck", "why": "no plan"}'


def _use_app(brain, pad, goal):
    from backend.ai.tools import build_registry

    registry = build_registry({"apps_ui": pad, "orchestrator": brain})
    return run(registry.get("use_app").handler(registry.context, app="JARVIS Test Pad", goal=goal))


TYPE_ADA = '{"do": "type", "text": "Ada", "field": "Name", "replace": true, "expect": "Name shows Ada"}'
PRESS_HELLO = '{"do": "click", "target": "Say hello", "expect": "status changes"}'


def test_it_does_the_steps_and_checks_the_window():
    pad = _Pad()
    registry = _Registry(pad)
    brain = _Brain(registry, [TYPE_ADA, PRESS_HELLO], met=lambda prompt: "hello pressed: Ada" in prompt)
    result = _use_app(brain, pad, "put Ada in the Name box and press Say hello")
    assert result.ok and result.data["outcome"] == "done"
    assert [tool for tool, _ in registry.calls] == ["app_type", "app_click"]
    assert "typed “Ada” into Name — the window changed" in result.message
    assert "hello pressed: Ada" in result.message                  # what the window really shows


def test_a_button_the_goal_names_has_to_have_been_pressed():
    """The model said 'met' once Ada was typed; Say hello hadn't been pressed."""
    pad = _Pad()
    registry = _Registry(pad)
    brain = _Brain(registry, [TYPE_ADA, PRESS_HELLO], met=lambda prompt: True)      # says yes too early
    result = _use_app(brain, pad, "put Ada in the Name box and press Say hello")
    assert [tool for tool, _ in registry.calls] == ["app_type", "app_click"]
    assert pad.status == "hello pressed: Ada" and result.data["outcome"] == "done"


def test_repeating_a_step_that_changes_nothing_stops_and_says_it_cant_confirm():
    pad = _Pad()
    registry = _Registry(pad)
    brain = _Brain(registry, [TYPE_ADA, PRESS_HELLO, PRESS_HELLO, PRESS_HELLO])
    result = _use_app(brain, pad, "say hello to Ada")
    assert result.data["outcome"] == "unsure" and "can't confirm" in result.message
    assert len(registry.calls) == 3                                 # stopped at the first pointless repeat
    assert result.message.count("pressed “Say hello”") == 2        # the repeat really happened: listed


def test_a_refused_step_is_reported_not_claimed():
    pad = _Pad()
    registry = _Registry(pad, refuse={"app_click"})
    plans = ['{"do": "click", "target": "Delete everything"}', '{"do": "click", "target": "Delete everything"}']
    result = _use_app(_Brain(registry, plans), pad, "press Delete everything")
    assert not result.ok and "needed your approval" in result.message
    assert "didn't work: You didn't approve it" in result.message and pad.status == "nothing pressed yet"
    assert len(registry.calls) == 1                                # not asked a second time


def test_every_step_goes_through_the_ordinary_app_tools():
    """So permissions, 'ask before deleting', the password refusal and the audit all apply."""
    pad = _Pad()
    registry = _Registry(pad)
    _use_app(_Brain(registry, [TYPE_ADA, PRESS_HELLO], met=lambda p: "hello pressed" in p), pad, "say hello to Ada")
    assert {tool for tool, _ in registry.calls} <= {"app_type", "app_click", "app_keys"}


# -- a made-up report is caught -------------------------------------------------------------------
def test_a_copied_app_report_with_nothing_run_counts_as_a_claim():
    """With no tool run, the model wrote 'Done in JARVIS Test Pad: Deleted everything 1. pressed
    “Delete everything” — the window changed', copying the format of a real report before it."""
    assert claims_action("Done in JARVIS Test Pad: Deleted everything 1. pressed “Delete everything” "
                         "— the window changed")
    assert not claims_action("Done! Here's your summary of the article.")
    assert not claims_action("The Save button is pressed when you click it.")


def test_in_the_app_then_the_action_also_asks_for_it():
    assert asked_for("use_app", "in the JARVIS Test Pad, press Delete everything")
    assert not asked_for("use_app", "in my spare time I like to read")


# -- self-review ----------------------------------------------------------------------------------------
class _History:
    def __init__(self, rows):
        self.rows = rows

    async def fetch_all(self, sql, params=()):
        return self.rows


def _row(conversation, role, text="", blocks=None, at="2099-01-01T00:00:00"):
    import json

    return {"conversation_id": conversation, "role": role, "text": text, "created_at": at,
            "blocks": json.dumps(blocks or [{"type": "text", "text": text}])}


def test_what_went_wrong_finds_failures_corrections_and_claims():
    from backend.intelligence.self_review import report, review

    rows = [
        _row("c1", "user", "email the plan to sam@example.com please"),
        _row("c1", "assistant", "", [{"type": "tool_use", "id": "t1", "name": "send_email", "input": {}}]),
        _row("c1", "user", "", [{"type": "tool_result", "tool_use_id": "t1", "is_error": True,
                                 "content": "ERROR: Email isn't connected yet."}]),
        _row("c1", "assistant", "I couldn't send it.\n\n⚠️ Not done: “email the plan to sam@example.com” — not connected"),
        _row("c1", "user", "no, I meant the other plan"),
        _row("c2", "user", "scratch pull ups off my workout"),
        _row("c2", "assistant", "I didn't actually do that: no action ran, so nothing changed."),
        _row("c3", "user", "edit yourself so the clock is bigger"),
        _row("c3", "assistant", "Which file should change? 1. a.py; 2. b.py"),
        _row("c3", "user", "1"),
        _row("c3", "assistant", "The code model declined: The request is unclear."),
    ]
    found = run(review(_History(rows), 7))
    assert found["tools"][0]["tool"] == "send_email" and "Settings -> Integrations" in found["tools"][0]["fix"]
    assert found["corrections"][0]["said"] == "no, I meant the other plan"
    assert found["faked"][0]["asked"] == "scratch pull ups off my workout"
    assert found["not_done"] and found["declined"][0]["asked"] == "edit yourself so the clock is bigger"
    said = report(found)
    assert "Tools that failed" in said and "Times you corrected me" in said and "never ran" in said


def test_a_quiet_week_says_so():
    from backend.intelligence.self_review import report, review

    found = run(review(_History([_row("c1", "user", "what's the weather"), _row("c1", "assistant", "Sunny.")]), 7))
    assert "Nothing went wrong" in report(found)


@pytest.mark.parametrize("tool,said,asks", [
    ("start_workout", "give me a quick 20 minute upper body workout with dumbbells", False),
    ("start_workout", "it's time to work out", True),
    ("set_workout_playlist", "whats a good playlist vibe for the gym", False),
    ("set_workout_playlist", "my workout playlist is Gym Hype", True),
    ("rest_timer", "how long should i rest between sets", False),
    ("rest_timer", "rest 90 seconds", True),
    ("what_went_wrong", "how was your day", False),
    ("what_went_wrong", "how do i fix a squeaky door", False),
    ("what_went_wrong", "what went wrong lately?", True),
    ("spotify_control", "skip this song", False),
])
def test_questions_about_a_thing_dont_start_it(tool, said, asks):
    """From the 'general' evaluation: advice questions started a workout, a rest timer..."""
    assert asked_for(tool, said) is asks


# -- link buttons: only from a tool's own result, only https -------------------------------------------
def test_only_safe_https_links_become_buttons():
    from backend.ai.orchestrator import safe_links

    kept = safe_links([{"label": "Sign in to Spotify", "url": "https://accounts.spotify.com/authorize?a_b=c_d"},
                       {"label": "x", "url": "http://plain.example"},
                       {"label": "y", "url": "javascript:alert(1)"},
                       {"label": "", "url": "https://no-label.example"},
                       {"label": "quote", "url": "https://bad.example/\"onclick"},
                       "not a link"])
    assert kept == [{"label": "Sign in to Spotify", "url": "https://accounts.spotify.com/authorize?a_b=c_d"}]
    assert len(safe_links([{"label": str(n), "url": f"https://e.example/{n}"} for n in range(9)])) == 3


def test_the_spotify_sign_in_comes_with_a_button():
    from backend.ai.tools import build_registry

    class _Spotify:
        redirect_uri = "http://127.0.0.1:8000/api/spotify/callback"

        async def connected(self):
            return False

        async def config(self):
            return {"client_id": "a" * 32}

        async def sign_in_link(self):
            return "https://accounts.spotify.com/authorize?client_id=x&response_type=code&redirect_uri=y"

    registry = build_registry({"spotify": _Spotify()})
    result = run(registry.get("connect_spotify").handler(registry.context))
    assert result.ok and result.meta["links"] == [
        {"label": "Sign in to Spotify",
         "url": "https://accounts.spotify.com/authorize?client_id=x&response_type=code&redirect_uri=y"}]


@pytest.mark.parametrize("said,app", [
    ("kill spotify", "spotify"), ("close Chrome", "Chrome"), ("quit discord please", "discord"),
    ("exit visual studio code", "visual studio code"),
])
def test_closing_an_app_is_said_plainly(said, app):
    from backend.ai.orchestrator import _CLOSE_APP

    assert _CLOSE_APP.match(said).group("app") == app


@pytest.mark.parametrize("said", ["shut down the computer", "close that", "kill it", "close my workout list",
                                  "close your browser"])
def test_these_are_not_closing_an_app(said):
    from backend.ai.orchestrator import _CLOSE_APP, _NOT_AN_APP

    found = _CLOSE_APP.match(said)
    assert found is None or found.group("app").lower() in _NOT_AN_APP or " list" in found.group("app")
