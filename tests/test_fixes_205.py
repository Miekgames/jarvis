"""The 2.1 fixes that aren't about times or lists (those are in test_phrases_table.py):

1. "go through my email and check for X" is one request; later steps know what came before
2. the 3D tools only for requests about 3D
3. an email search sent as keywords, not a sentence
4. Pillow 13: no mode= to Image.fromarray
7. tests that broke on newer libraries (see test_cloud.py and test_browser_section.py)
17. more commands that undo things need the owner's own words
20. "how's my day looking" isn't workout progress
23. upper limits on the libraries that broke
24. "...and show me before sending" sends nothing
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pytest

from backend.ai import understand as u
from backend.ai.steps import (DRAFT_ONLY, SENDING_TOOLS, holds_back, split_steps, with_context,
                              without_sending)
from backend.ai.tools.assist_phrases import assist_said
from backend.ai.tools.email_tools import email_search_said
from backend.ai.tools.registry import ok
from backend.integrations.mail_query import imap_criteria, mail_query

ROOT = Path(__file__).resolve().parents[1]


# -- 1. one request, not two --------------------------------------------------------------------------------
@pytest.mark.parametrize("said", [
    "go through my email, and check for any purchase failures from apple or icloud",
    "look through my inbox and find anything from apple about a failed payment",
    "check my email and tell me if anything is urgent",
    "check my calendar for tomorrow and tell me when i'm free",
    "check if my 3d print is done and tell me how long is left",
    "go to youtube and search for lofi beats",
    "open notepad and write hello world",
    "draft an email to my boss saying i'll be late and show me before sending",
])
def test_where_to_look_and_what_for_is_one_request(said):
    steps = split_steps(said)
    assert len(steps) == 1 and steps[0].replace(",", "") == said.replace(",", "")


@pytest.mark.parametrize("said, steps", [
    ("what's the weather tomorrow and what's on my calendar", ["what's the weather tomorrow", "what's on my calendar tomorrow"]),   # 2.1.1: takes the day
    ("open spotify and play my liked songs", ["open spotify", "play my liked songs"]),
    ("check the weather and email it to sam", ["check the weather", "email it to sam"]),
])
def test_two_jobs_are_still_two_steps(said, steps):
    assert split_steps(said) == steps


@pytest.mark.parametrize("said, query", [
    ("go through my email, and check for any purchase failures from apple or icloud",
     "any purchase failures from apple or icloud"),
    ("look through my inbox and find anything from apple about a failed payment",
     "anything from apple about a failed payment"),
    ("search my email for invoices", "invoices"),
])
async def test_a_mail_search_said_plainly_is_a_search(said, query, registry):
    assert email_search_said(said) == ("search_email", {"query": query})
    assert await assist_said(said, registry.context) == ("search_email", {"query": query})


def test_a_question_about_the_mail_is_left_to_the_model():
    assert email_search_said("check my email and tell me if anything is urgent") is None
    assert email_search_said("check my email") is None


def test_a_later_step_knows_what_the_earlier_one_opened():
    assert with_context("write hello world", [("open notepad", "Opened Notepad.")]) == "write hello world in notepad"
    assert with_context("search for lofi beats", [("go to youtube", "Opened.")]) == "search for lofi beats on youtube"
    assert with_context("write hello world in word", [("open notepad", "x")]) == "write hello world in word"
    assert with_context("write hello world", []) == "write hello world"
    assert with_context("what's on my calendar", [("open notepad", "x")]) == "what's on my calendar"


# -- 24. "show me before sending" ----------------------------------------------------------------------------
def test_show_me_first_holds_the_sending_back():
    said = "draft an email to my boss saying i'll be late and show me before sending"
    assert holds_back(said) and len(split_steps(said)) == 1
    assert holds_back("write to sam about friday but don't send it")
    assert not holds_back("email sam the notes and send it now")
    offered = [{"name": "send_email"}, {"name": "draft_message"}, {"name": "send_mail_reply"}, {"name": "weather"}]
    assert [t["name"] for t in without_sending(offered)] == ["draft_message", "weather"]
    assert "send_email" in SENDING_TOOLS and "draft_message" not in SENDING_TOOLS
    assert "draft" in DRAFT_ONLY and "never say it was sent" in DRAFT_ONLY


def test_the_orchestrator_takes_the_sending_tools_away():
    """The request runs with nothing that sends: no plain phrase, no command worked out, no sending tool."""
    code = (ROOT / "backend/ai/orchestrator.py").read_text(encoding="utf-8")
    assert "held = answer is None and holds_back(plain)" in code
    assert "tools = without_sending(tools)" in code
    assert "understood[1] in SENDING_TOOLS and holds_back(step)" in code


# -- 2. the 3D tools ------------------------------------------------------------------------------------------
def _three_d(registry):
    ran = []

    def tool(name):
        @registry.add(name, f"The {name} command.", {"type": "object", "properties": {"question": {"type": "string"}}})
        async def run(ctx, **args):
            ran.append(name)
            return ok(args, f"ran {name}")

    for name in ("check_3d_print", "fits_my_printer", "make_3d_model", "media_control"):
        tool(name)
    return ran


def _asking(reply):
    async def ask(prompt, system):
        return reply
    return ask


async def test_the_3d_tools_only_for_3d(registry):
    _three_d(registry)
    reply = json.dumps({"tool": "check_3d_print", "say": "will it fit my printer?"})
    assert await u.understand(_asking(reply), registry, "check for any purchase failures from apple or icloud") is None
    found = await u.understand(_asking(reply), registry, "is my 3d print nearly done")
    assert found is not None and found[1] == "check_3d_print"


# -- 3. email search as keywords ----------------------------------------------------------------------------
def test_a_sentence_becomes_keywords():
    words = mail_query("any purchase failures from apple or icloud")
    assert not words["raw"] and words["senders"] == ["apple", "icloud"]
    gmail = words["gmail"]
    assert "(from:apple OR from:icloud)" in gmail
    assert re.search(r"\(payment OR purchase OR [^)]*\)", gmail) and re.search(r"\(failed OR failure OR [^)]*\)", gmail)
    assert "any" not in gmail.split() and "or icloud" not in gmail
    # A search already written as one stays as it is.
    for already in ("invoice", "from:shop.example newer_than:7d", '"exact words"'):
        assert mail_query(already)["raw"] and mail_query(already)["gmail"] == already


def test_other_providers_get_imap_keywords():
    criteria = imap_criteria(mail_query("purchase failures from apple"), lambda w: f'"{w}"')
    assert criteria is not None and '"apple"' in criteria and "FROM" in criteria
    assert '"failed"' in criteria and '"purchase"' in criteria
    assert imap_criteria(mail_query("invoice"), lambda w: f'"{w}"') is None


async def test_the_search_sent_and_what_it_says_back(tmp_path):
    from tests.test_email import _connected

    account, imap, *_ = await _connected(tmp_path)
    result = await account.search("purchase failures from apple")
    search = next(c for c in imap.commands if c[:2] == ("UID", "SEARCH"))
    assert search[2] == "X-GM-RAW" and "from:apple" in search[3] and "purchase" in search[3]
    assert result["asked"] == "purchase failures from apple" and "from:apple" in result["query"]

    account, imap, *_ = await _connected(tmp_path / "other", gmail=False)
    await account.search("purchase failures from apple")
    search = next(c for c in imap.commands if c[:2] == ("UID", "SEARCH"))
    assert "FROM" in search and '"apple"' in search and "TEXT" in search


async def test_no_match_says_what_was_searched(registry, everything_granted):
    from backend.ai.tools import email_tools

    class Account:
        connected = True

        async def search(self, query, limit=10):
            return {"messages": [], "query": "from:apple (failed OR declined)", "asked": query}

    email_tools.register(registry)
    registry.context._services["email"] = Account()
    result = await registry.dispatch("search_email", {"query": "purchase failures from apple"})
    assert "No email matched" in result.message and "from:apple (failed OR declined)" in result.message


def test_search_email_asks_the_model_for_keywords(registry):
    from backend.ai.tools import email_tools

    email_tools.register(registry)
    tool = registry.get("search_email")          # (schemas() leaves it out while email is switched off)
    assert "keyword" in (tool.description + json.dumps(tool.input_schema)).lower()


# -- 4. Pillow 13 ---------------------------------------------------------------------------------------------
def test_no_mode_is_passed_to_fromarray(monkeypatch):
    from PIL import Image

    from backend.business import render, wallpapers

    real = Image.fromarray

    def strict(array, *args, **kwargs):
        if args or "mode" in kwargs:
            raise ValueError("Invalid mode for data type")       # what Pillow 13 says
        return real(array)
    monkeypatch.setattr(Image, "fromarray", strict)
    rng = np.random.default_rng(1)
    assert render.value_noise((30, 40), 4, rng).shape == (30, 40)
    assert render.to_image(np.zeros((8, 8, 3), dtype=np.float32), rng).mode == "RGB"
    assert wallpapers._upsample(np.zeros((4, 5), dtype=np.float32), 20, 16).shape == (16, 20)


# -- 17. undoing needs the owner's words ------------------------------------------------------------------------
@pytest.mark.parametrize("tool, said", [
    ("delete_page", "I'm done with my lego page for now"),
    ("forget_place", "I don't go to that gym anymore"),
    ("unblock_site", "reddit is fine to look at now"),
    ("delete_3d_model", "that model was fun"),
    ("forget_about_me", "you don't need to know about my job"),
    ("forget_lesson", "that's not how I'd say it"),
    ("leaving_remove", "I don't own a stove"),
    ("remove_bookmark", "that site is old"),
])
def test_losing_something_needs_the_owner_to_say_so(tool, said):
    assert tool in u.UNDOING_TOOLS and not u.allowed(tool, said)


@pytest.mark.parametrize("tool, said", [
    ("delete_page", "delete my lego page"), ("forget_place", "forget the gym"), ("unblock_site", "unblock reddit"),
    ("delete_3d_model", "get rid of that model"), ("forget_about_me", "forget where I work"),
    ("forget_lesson", "forget that lesson"), ("leaving_remove", "take the stove off my leaving list"),
    ("remove_bookmark", "remove that bookmark"), ("cancel_reminder", "don't remind me"),
])
def test_said_plainly_it_still_runs(tool, said):
    assert u.allowed(tool, said)


# -- 20. a day isn't an exercise ------------------------------------------------------------------------------
async def test_a_day_question_isnt_workout_progress(db):
    from backend.services.checklists import Checklists
    from backend.services.workouts import Workouts

    lists = Checklists(db)
    await lists.create("Workout", ["Bench press", "Leg day stretches", "Morning run"])
    workouts = Workouts(db, lists)
    assert await workouts.known("bench press") and await workouts.known("Bench-Press")
    for not_one in ("day", "morning", "stretches", ""):
        assert not await workouts.known(not_one), not_one


# -- 7 and 23. libraries ----------------------------------------------------------------------------------------
def test_the_libraries_that_broke_have_an_upper_limit():
    wanted = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^Pillow>=10\.0,<14\b", wanted, re.M)
    assert re.search(r"^anthropic>=0\.40\.0,<3\b", wanted, re.M)


def test_no_test_asks_for_an_event_loop_that_isnt_there():
    for path in (ROOT / "tests").glob("test_*.py"):
        if path.name != Path(__file__).name:
            assert "get_event_loop().run_until_complete" not in path.read_text(encoding="utf-8"), path.name
