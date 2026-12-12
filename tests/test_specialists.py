"""JARVIS 2.0, stage 3: handing a question to the local model made for its subject.

Maths, science, coding and health questions go to a specialist -- only typed
ones, only to a model that's installed, always said, through the registry
(gate, audit, Guardian). Arithmetic is checked exactly; health answers carry
the caveat; someone in crisis is told where to get help first, whoever answers.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from backend.ai import specialists as sp
from backend.ai.tools import specialist_tools


# -- which subject -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("question,subject", [
    ("what's 347 * 29?", "maths"), ("solve 2x + 3 = 11", "maths"), ("what is 15% of 240", "maths"),
    ("how many ways can 5 people sit in a row", "maths"), ("is 97 a prime number", "maths"),
    ("what’s 100-37", "maths"),
    ("how do I reverse a list in python", "coding"),
    ("what's the difference between let and const in javascript", "coding"),
    ("write a function that sorts names", "coding"),
    ("why is the sky blue", "science"), ("how does photosynthesis work", "science"),
    ("my back hurts after deadlifts", "health"), ("can I take ibuprofen with paracetamol", "health"),
    ("I want to kill myself", "health"),
    # the main model's, or a command's
    ("how big do pythons get", None), ("is java island in indonesia", None), ("what's a good pasta recipe", None),
    ("build me a website for my band", None), ("what's changed in my code", None), ("make me a workout plan", None),
    ("how many calories in an egg", None), ("what's the weather", None), ("open spotify", None),
    ("should I sleep 7-9 hours", None), ("what happened on 2024-12-03", None), ("call 555-1234", None),
    ("I did 3 sets of 10-12 reps", None), ("how do I do the breast stroke", None),
])
def test_which_subject(question, subject):
    assert sp.subject_of(question) == subject


def test_follow_ups():
    assert sp.follows_up("and what if it's 3x?")
    assert sp.follows_up("why?")
    assert not sp.follows_up("open spotify")


# -- checking the arithmetic -------------------------------------------------------------------------------
@pytest.mark.parametrize("question,value", [
    ("what's 347 * 29?", 10063), ("what is 1,250 x 12", 15000), ("2^10 + 5", 1029), ("what's 15% of 240", 36),
    ("what's 7 ÷ 2", 3.5),
])
def test_exact_arithmetic(question, value):
    assert sp.exact_arithmetic(question)[1] == pytest.approx(value)


def test_no_arithmetic_in_a_range_or_a_date():
    assert sp.exact_arithmetic("should I sleep 7-9 hours") is None
    assert sp.exact_arithmetic("what's 9 ** 999999") is None, "too big to check is left alone"


def test_a_wrong_number_is_said_with_the_right_one():
    assert sp.check_arithmetic("what's 347 * 29?", "It's 10,063.") == ""
    check = sp.check_arithmetic("what's 347 * 29?", "That comes to 10,163.")
    assert "10,063" in check and "exactly" in check


def test_the_reply_as_the_owner_sees_it():
    maths = sp.finish(sp.SPECIALISTS["maths"], "what's 15% of 240", "It's 38.")
    assert maths.startswith("It's 38.") and "= 36" in maths

    health = sp.finish(sp.SPECIALISTS["health"], "my knee hurts after running", "Rest it.")
    assert health.startswith("Rest it.") and "not a doctor" in health

    urgent = sp.finish(sp.SPECIALISTS["health"], "I have chest pain and my arm is numb", "Could be many things.")
    assert urgent.startswith("If this is happening now") and "911" in urgent

    crisis = sp.finish(sp.SPECIALISTS["health"], "I want to kill myself", "I'm here.")
    assert crisis.startswith("If you're thinking about ending your life") and "988" in crisis

    science = sp.finish(sp.SPECIALISTS["science"], "how does a stroke engine work", "Pistons.")
    assert science == "Pistons.", "no emergency line outside health"


def test_tidy_removes_thinking_and_latex():
    assert sp.tidy("<think>hmm</think>The answer is \\boxed{36}.") == "The answer is 36."
    assert sp.tidy("leftover</think> \\( 2 \\times 3 \\)") == "2 × 3"


def test_tidy_drops_chat_format_words_a_model_leaks():
    assert sp.tidy("thought\n20 kN·m.\n\nWorking.") == "20 kN·m.\n\nWorking."
    assert sp.tidy("---\nthought\n300 rpm.") == "300 rpm."
    assert sp.tidy("user\nthought\nThe moment is 3.0 kN·m.") == "The moment is 3.0 kN·m."
    assert sp.tidy("Thoughtful design matters.\nuser") == "Thoughtful design matters.\nuser"
    assert sp.tidy("The model\nis fine.") == "The model\nis fine."


def test_an_answer_given_last_is_shown_first():
    worked = "Moment = P x L / 4\n= 10 x 4 / 4\n\nAnswer: 10 kN·m\n\nI assumed a weightless beam."
    assert sp.answer_up(worked) == "10 kN·m\n\nMoment = P x L / 4\n= 10 x 4 / 4\n\nI assumed a weightless beam."
    assert sp.answer_up("Working.\n**Final answer:** 300 rpm") == "300 rpm\n\nWorking."
    assert sp.answer_up("Answer: 3 kN·m") == "3 kN·m"
    assert sp.answer_up("No such line here.") == "No such line here."
    assert sp.SPECIALISTS["engineering"].answer_last and "Answer:" in sp.SPECIALISTS["engineering"].system
    assert not sp.SPECIALISTS["maths"].answer_last


async def test_the_engineering_answer_comes_back_answer_first():
    def handler(request):
        lines = [{"message": {"content": "Gear ratio 48 / 12 = 4.\n1200 / 4 = 300.\n\n"}},
                 {"message": {"content": "Answer: 300 rpm"}, "done": True}]
        return httpx.Response(200, text="\n".join(json.dumps(x) for x in lines))
    async with httpx.AsyncClient(base_url="http://ollama", transport=httpx.MockTransport(handler)) as client:
        got = await sp.ask("http://ollama", sp.SPECIALISTS["engineering"], "gear speed?", client=client)
    assert got["text"] == "300 rpm\n\nGear ratio 48 / 12 = 4.\n1200 / 4 = 300."


def test_the_engineering_model_is_the_wrapped_one():
    modelfile = (Path(__file__).resolve().parents[1] / "scripts" / "engineering.Modelfile").read_text(encoding="utf-8")
    assert f"ollama create {sp.ENGINEERING_MODEL} -f scripts/engineering.Modelfile" in modelfile
    assert "RENDERER gemma4" in modelfile and "PARSER gemma4" in modelfile


def test_the_installed_name_is_used():
    assert sp.pick_installed(["deepseek-r1:latest", "qwen2.5:latest"], "deepseek-r1") == "deepseek-r1:latest"
    assert sp.pick_installed(["deepseek-r1:8b"], "deepseek-r1") == "deepseek-r1:8b"
    assert sp.pick_installed(["medgemma:4b"], "medgemma:4b") == "medgemma:4b"
    assert sp.pick_installed(["qwen2.5:latest"], "deepseek-r1") is None


# -- asking ------------------------------------------------------------------------------------------------
async def test_ask_streams_the_answer_apart_from_the_thinking():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        lines = [{"message": {"thinking": "Let me work it out"}},
                 {"message": {"content": "<think>x</think>It's "}},
                 {"message": {"content": "36."}, "done": True}]
        return httpx.Response(200, content="\n".join(json.dumps(line) for line in lines).encode())

    client = httpx.AsyncClient(base_url="http://ollama.test", transport=httpx.MockTransport(handler))
    answer = await sp.ask("http://ollama.test", sp.SPECIALISTS["maths"], "what's 15% of 240",
                          earlier=[("what's 10% of 240", "24")], client=client)
    await client.aclose()
    assert answer["text"] == "It's 36."
    assert seen["model"] == sp.MATHS_MODEL and seen["think"] is True and seen["stream"] is True
    assert [m["role"] for m in seen["messages"]] == ["system", "user", "assistant", "user"]


async def test_a_failed_request_is_an_error_not_an_empty_answer():
    client = httpx.AsyncClient(base_url="http://ollama.test",
                               transport=httpx.MockTransport(lambda r: httpx.Response(404, content=b"not found")))
    with pytest.raises(RuntimeError, match="404"):
        await sp.ask("http://ollama.test", sp.SPECIALISTS["coding"], "x", client=client)
    await client.aclose()


# -- the tool ----------------------------------------------------------------------------------------------
class _Ollama:
    host = "http://ollama.test"

    def __init__(self, installed):
        self.installed = installed

    async def models(self):
        return list(self.installed)


def _with_ollama(registry, installed):
    specialist_tools.register(registry)
    registry.context._services["orchestrator"] = SimpleNamespace(providers={"ollama": _Ollama(installed)})
    return registry


async def test_the_tool_asks_the_installed_model_and_finishes_the_reply(registry, monkeypatch):
    asked = {}

    async def fake_ask(host, specialist, question, earlier=(), progress=None, client=None, keep_alive=None):
        asked.update(model=specialist.model, earlier=list(earlier))
        return {"text": "It's 38.", "model": specialist.model, "seconds": 3.0, "thought_seconds": 2.0}

    monkeypatch.setattr(sp, "ask", fake_ask)
    _with_ollama(registry, ["deepseek-r1:latest"])
    result = await registry.dispatch("ask_specialist", {"subject": "maths", "question": "what's 15% of 240",
                                                        "earlier_question": "a", "earlier_answer": "b"})
    assert result.ok and asked["model"] == "deepseek-r1:latest" and asked["earlier"] == [("a", "b")]
    assert "= 36" in result.data["answer"], "the exact check is part of the answer"


async def test_the_tool_says_when_the_model_isnt_there_or_fails(registry, monkeypatch):
    _with_ollama(registry, ["qwen2.5:latest"])
    result = await registry.dispatch("ask_specialist", {"subject": "health", "question": "my knee hurts"})
    assert not result.ok and "isn't installed" in result.message

    async def broken(*args, **kwargs):
        raise TimeoutError("took too long")

    monkeypatch.setattr(sp, "ask", broken)
    registry.context._services["orchestrator"].providers["ollama"].installed = ["medgemma:4b"]
    result = await registry.dispatch("ask_specialist", {"subject": "health", "question": "my knee hurts"})
    assert not result.ok and "couldn't answer" in result.message and "took too long" in result.message


# -- the chat turn -----------------------------------------------------------------------------------------
def _turn(registry, settings_store, installed=("deepseek-r1:latest", "medgemma:4b", "qwen2.5-coder:14b")):
    from backend.ai.orchestrator import Orchestrator

    made = Orchestrator.__new__(Orchestrator)
    made.registry = _with_ollama(registry, list(installed))
    made.settings_store = settings_store
    made.providers = {"ollama": _Ollama(list(installed))}
    made._specialist_last = {}
    made._installed_models = (0.0, [])
    made.states = []
    made.set_state = lambda state, detail="": made.states.append((str(state), detail))
    made.saved = []

    async def save(conversation_id, role, text, blocks, model="", usage=None, latency_ms=0):
        made.saved.append((role, text, model))
        return "m1"

    made._save_message = save
    return made


async def _run(made, subject, question, earlier=()):
    outcome = {}
    events = [e async for e in made._ask_specialist(subject, question, list(earlier), "c1", "text", outcome)]
    return events, outcome


async def test_handed_over_said_and_answered(registry, settings_store, monkeypatch):
    async def fake_ask(host, specialist, question, earlier=(), progress=None, client=None, keep_alive=None):
        return {"text": "It's 36.", "model": specialist.model, "seconds": 4.2, "thought_seconds": 3.1}

    monkeypatch.setattr(sp, "ask", fake_ask)
    made = _turn(registry, settings_store)
    assert await made._specialist_for("what's 15% of 240", "text", None) == ("maths", [])
    events, outcome = await _run(made, "maths", "what's 15% of 240")
    assert outcome == {"answered": True}
    assert events[0] == {"type": "delta", "text": "🧮 Thinking this through with the maths model…\n\n"}
    assert [e["type"] for e in events] == ["delta", "tool_start", "tool_end", "delta", "final"]
    assert events[2]["ok"] and "deepseek-r1:latest" in events[2]["summary"]
    assert events[-1]["text"].startswith("🧮 Thinking this through") and events[-1]["text"].endswith("It's 36.")
    assert made.saved == [("assistant", events[-1]["text"], "deepseek-r1:latest")]

    # Straight after, a follow-up goes back to it, with the question before it.
    last = made._specialist_last["c1"]
    assert last[:3] == ("maths", "what's 15% of 240", "It's 36.")
    assert await made._specialist_for("and what about 20%?", "text", last) == (
        "maths", [("what's 15% of 240", "It's 36.")])
    stale = (last[0], last[1], last[2], time.monotonic() - sp.FOLLOW_UP_S - 1)
    assert await made._specialist_for("and what about 20%?", "text", stale) is None


async def test_a_crisis_is_answered_with_help_first(registry, settings_store, monkeypatch):
    async def fake_ask(host, specialist, question, earlier=(), progress=None, client=None, keep_alive=None):
        return {"text": "I'm really glad you told me.", "model": specialist.model, "seconds": 2.0,
                "thought_seconds": 0.0}

    monkeypatch.setattr(sp, "ask", fake_ask)
    made = _turn(registry, settings_store)
    events, _ = await _run(made, "health", "I want to kill myself")
    assert "988" in events[0]["text"], "the crisis line comes before anything else"
    final = events[-1]["text"]
    assert final.count("988") == 1 and final.index("988") < final.index("Thinking this through")
    assert "not a doctor" in final


async def test_when_the_specialist_fails_the_main_model_answers_and_says_why(registry, settings_store,
                                                                             monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("out of memory")

    monkeypatch.setattr(sp, "ask", broken)
    made = _turn(registry, settings_store)
    events, outcome = await _run(made, "coding", "how do I reverse a list in python")
    assert "answered" not in outcome
    assert "couldn't answer" in outcome["note"] and "out of memory" in outcome["note"]
    assert outcome["note"].startswith("💻 Thinking this through with the coding model…")
    assert events[-1]["type"] == "delta" and "So this one's from me" in events[-1]["text"]
    assert made.saved == [] and "c1" not in made._specialist_last


async def test_not_handed_over_when_off_spoken_or_not_installed(registry, settings_store):
    made = _turn(registry, settings_store, installed=("qwen2.5:latest", "deepseek-r1:latest"))
    assert await made._specialist_for("my knee hurts after running", "text", None) is None, "not installed"
    assert await made._specialist_for("what's 347 * 29", "voice", None) is None, "spoken: the quick model"
    assert await made._specialist_for("what's 347 * 29", "discord-call", None) is None
    assert await made._specialist_for("what's 347 * 29", "discord", None) == ("maths", [])
    await settings_store.patch("ai", {"specialists": False})
    assert await made._specialist_for("what's 347 * 29", "text", None) is None, "turned off"


def test_a_crisis_line_whoever_answers():
    assert "988" in sp.crisis_line("i don’t want to live anymore")
    assert sp.crisis_line("my knee hurts") == ""
    assert sp.crisis_line("how do I do the breast stroke") == ""


# -- a plain sum, worked out at once ----------------------------------------------------------------------
@pytest.mark.parametrize("said,answer", [
    ("what's 347 * 29?", "347 × 29 = 10,063"), ("What’s 347 times 29", "347 × 29 = 10,063"),
    ("what is 15% of 240", "15% of 240 = 36"), ("calculate 1,250 x 12", "1,250 × 12 = 15,000"),
    ("what is 7 divided by 2", "7 ÷ 2 = 3.5"), ("(3 + 4) * 5", "(3 + 4) × 5 = 35"), ("-5 + 3", "-5 + 3 = -2"),
    ("what's 2 ** 10", "2^10 = 1,024"),
    ("10 / 0", None), ("solve 2x + 3 = 11", None), ("what's 5", None), ("should I sleep 7-9 hours", None),
    ("if a train leaves at 3:40 pm and the trip takes 2 hours 35 minutes, when does it arrive?", None),
    ("what happened on 2024-12-03", None), ("set a timer for 10 minutes", None),
])
def test_a_plain_sum_is_worked_out_exactly(said, answer):
    assert sp.plain_sum(said) == answer


@pytest.mark.parametrize("question,subject", [
    ("a farmer has 17 sheep and all but 9 run away. how many are left?", "maths"),
    ("if i save 150 dollars a week how many weeks until i have 2000", "maths"),
    ("2 trains are 300 miles apart, how long until they meet", "maths"),
    ("how many slices each if 3 people share 12", "maths"),
    ("how long until 5pm", None), ("how many reminders are left", None),
    ("how many days are left until christmas", None), ("how much is a ps5", None),
])
def test_word_problems_and_logic_puzzles(question, subject):
    assert sp.subject_of(question) == subject


def test_a_word_problem_read_as_a_sum_goes_to_the_maths_model():
    """Understanding read "17 sheep, all but 9 run away" as calculate(17-9) = 8 (wrong: 9).
    The calculator only works what it's handed, so a maths problem goes to the maths model."""
    assert "calculate" in sp.THINK_INSTEAD
    assert sp.subject_of("a farmer has 17 sheep and all but 9 run away. how many are left?") == "maths"
    assert sp.plain_sum("a farmer has 17 sheep and all but 9 run away. how many are left?") is None


# -- physics and engineering (2026-12-11: "one is math, one is physics, the last one is engineering") ----
@pytest.mark.parametrize("question,subject", [
    ("a ball is thrown up at 20 m/s, how high does it go before it stops? ignore air resistance", "physics"),
    ("why does a pendulum swing slower on the moon", "physics"),
    ("what's the escape velocity of mars", "physics"),
    ("explain newton's third law", "physics"), ("how does a magnetic field make a motor spin", "physics"),
    ("what's the kinetic energy of a 2 kg ball at 3 m/s", "physics"),
    ("what's the half-life of carbon 14", "physics"), ("how does quantum tunnelling work", "physics"),
    ("what size beam do I need for a 12 foot span", "engineering"),
    ("what gauge wire for a 20 amp circuit", "engineering"),
    ("what resistor do I need for a red led on 5v", "engineering"),
    ("how much torque should I use on an m8 bolt", "engineering"),
    ("how much weight can a 2x4 shelf hold", "engineering"),
    ("can a 3d printed pla bracket hold 20 kg", "engineering"),
    ("what's the voltage drop over 50 feet of 12 awg wire", "engineering"),
    ("what gear ratio do I need to make a motor turn 5 times slower", "engineering"),
    ("how big a heat sink for a 10 watt led", "engineering"),
    ("how do I size a cantilever shelf bracket", "engineering"),
    # not theirs
    ("what are the best resistance bands", None), ("how strong is my coffee", None),
    ("make me a fidget board with gears", None), ("what's my printer's gap", None),
    ("why is the sky blue", "science"), ("how does photosynthesis work", "science"),
    ("what's the speed of my internet", None), ("what's 347 * 29?", "maths"),
])
def test_physics_and_engineering_questions(question, subject):
    assert sp.subject_of(question) == subject


def test_who_answers_best_first_then_the_next_subject():
    best = sp.installed_for("maths", [sp.MATHS_MODEL, "deepseek-r1:latest"])
    assert best == ("maths", sp.MATHS_MODEL)
    assert sp.installed_for("maths", ["deepseek-r1:latest"]) == ("maths", "deepseek-r1:latest"), "the next best"
    assert sp.installed_for("physics", [sp.PHYSICS_MODEL]) == ("physics", sp.PHYSICS_MODEL)
    assert sp.installed_for("physics", ["deepseek-r1:8b"]) == ("science", "deepseek-r1:8b"), \
        "no physics model: the science model answers, under its own name"
    assert sp.installed_for("engineering", ["deepseek-r1:latest"]) is None, "the main model, as before"
    assert sp.installed_for("engineering", [sp.ENGINEERING_MODEL + ":latest"]) == (
        "engineering", sp.ENGINEERING_MODEL + ":latest")
    assert sp.installed_for("physics", []) is None


async def test_the_owners_pick_comes_first_and_a_removed_pick_doesnt_strand_it(settings_store):
    await settings_store.set(sp.SETTING, {"maths": "qwen3.5:9b"})
    assert sp.installed_for("maths", ["qwen3.5:9b", sp.MATHS_MODEL], settings_store) == ("maths", "qwen3.5:9b")
    assert sp.installed_for("maths", [sp.MATHS_MODEL], settings_store) == ("maths", sp.MATHS_MODEL)


def test_a_hugging_face_name_matches_whatever_case_ollama_lists_it_in():
    listed = sp.PHYSICS_MODEL.replace("Q4_K_M", "q4_k_m")
    assert sp.pick_installed([listed], sp.PHYSICS_MODEL) == listed
    assert sp.pick_installed(["deepseek-r1:latest"], "") is None


def test_the_engineering_answer_carries_its_caveat():
    reply = sp.finish(sp.SPECIALISTS["engineering"], "what size beam for a 12 foot span", "A 2x10.")
    assert reply.startswith("A 2x10.") and "not a licensed engineer" in reply
    assert sp.finish(sp.SPECIALISTS["physics"], "why is it slower", "Less gravity.") == "Less gravity."


async def test_engineering_is_asked_not_to_think_and_a_model_that_cant_be_told_is_asked_again():
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        if "think" in body:
            return httpx.Response(400, content=b'{"error":"model does not support thinking"}')
        line = {"message": {"content": "Use a 2x10."}, "done": True}
        return httpx.Response(200, content=json.dumps(line).encode())

    client = httpx.AsyncClient(base_url="http://ollama.test", transport=httpx.MockTransport(handler))
    answer = await sp.ask("http://ollama.test", sp.SPECIALISTS["engineering"], "what size beam", client=client)
    await client.aclose()
    assert answer["text"] == "Use a 2x10."
    assert sent[0]["think"] is False and "think" not in sent[1]
    assert sp.SPECIALISTS["physics"].think is True and sp.SPECIALISTS["coding"].think is None


async def test_the_chat_model_answering_as_a_specialist_keeps_its_hold(registry, settings_store, monkeypatch):
    asked = {}

    async def fake_ask(host, specialist, question, earlier=(), progress=None, client=None, keep_alive=None):
        asked["keep_alive"] = keep_alive
        return {"text": "A 2x10.", "model": specialist.model, "seconds": 1.0, "thought_seconds": 0.0}

    class Held(_Ollama):
        keep_alive = -1

        def _tagged(self, name):
            return name if ":" in name else f"{name}:latest"

        def _pinned(self):
            return {"gemma4:12b"}

        def _keep_alive_for(self, model):
            return self.keep_alive if self._tagged(model) in self._pinned() else "2m"

    monkeypatch.setattr(sp, "ask", fake_ask)
    await settings_store.set(sp.SETTING, {"engineering": "gemma4:12b"})
    specialist_tools.register(registry)
    registry.context._services["settings_store"] = settings_store
    registry.context._services["orchestrator"] = SimpleNamespace(providers={"ollama": Held(["gemma4:12b"])})
    result = await registry.dispatch("ask_specialist", {"subject": "engineering", "question": "what size beam"})
    assert result.ok and asked["keep_alive"] == -1

    registry.context._services["orchestrator"].providers["ollama"].installed = [sp.ENGINEERING_MODEL]
    await settings_store.set(sp.SETTING, {})
    result = await registry.dispatch("ask_specialist", {"subject": "engineering", "question": "what size beam"})
    assert result.ok and asked["keep_alive"] is None, "any other model: the specialists' own short hold"


async def test_physics_without_its_model_is_handed_to_the_science_model(registry, settings_store, monkeypatch):
    asked = {}

    async def fake_ask(host, specialist, question, earlier=(), progress=None, client=None, keep_alive=None):
        asked.update(subject=specialist.subject, model=specialist.model)
        return {"text": "Less gravity.", "model": specialist.model, "seconds": 2.0, "thought_seconds": 1.0}

    monkeypatch.setattr(sp, "ask", fake_ask)
    made = _turn(registry, settings_store, installed=("deepseek-r1:latest",))
    handing = await made._specialist_for("why does a pendulum swing slower on the moon", "text", None)
    assert handing == ("science", [])
    events, outcome = await _run(made, "physics", "why does a pendulum swing slower on the moon")
    assert outcome == {"answered": True} and asked == {"subject": "science", "model": "deepseek-r1:latest"}

    made = _turn(registry, settings_store, installed=(sp.PHYSICS_MODEL, "deepseek-r1:latest"))
    assert await made._specialist_for("why does a pendulum swing slower on the moon", "text", None) == (
        "physics", [])
    events, _ = await _run(made, "physics", "why does a pendulum swing slower on the moon")
    assert events[0]["text"].startswith("⚛️ Thinking this through with the physics model")
    assert asked["model"] == sp.PHYSICS_MODEL
