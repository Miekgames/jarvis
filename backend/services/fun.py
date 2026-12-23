"""Fun mode (3.0, the owner's list 50): "fun mode on", "play rock paper scissors", "ask me a trivia question".

Fun mode turns the humour up and the emojis on (the personality settings), and "fun mode off" puts back exactly what
they were. The games are small and local: rock paper scissors (JARVIS's pick is random, from `secrets`, and never
depends on the owner's move) and trivia from JARVIS's own question list, nothing fetched. Coins and dice are
quickfacts' (flip_coin_roll_dice).

A game waits a short while for the answer: within a minute "rock" (or within two, "B" or "Canberra") is that
game's answer; after that the words mean what they normally would.
"""
from __future__ import annotations

import re
import secrets
import time
from typing import Any, Callable, Dict, List, Optional, Sequence

SETTING = "fun_mode"                      # {"on": bool, "before": {humour, emojis}}
RPS_WAIT_S = 60
TRIVIA_WAIT_S = 120
MOVES = ("rock", "paper", "scissors")
_BEATS = {"rock": "scissors", "paper": "rock", "scissors": "paper"}
_HOW = {("rock", "scissors"): "rock blunts scissors", ("paper", "rock"): "paper covers rock",
        ("scissors", "paper"): "scissors cut paper"}

# (question, right answer, three wrong ones). Kept to facts that don't change.
TRIVIA: Sequence[tuple] = (
    ("What's the largest planet in our solar system?", "Jupiter", "Saturn", "Neptune", "Earth"),
    ("How many continents are there?", "7", "5", "6", "8"),
    ("What's the chemical symbol for gold?", "Au", "Ag", "Gd", "Go"),
    ("Which planet is known as the Red Planet?", "Mars", "Venus", "Jupiter", "Mercury"),
    ("What's the hardest natural substance?", "Diamond", "Quartz", "Granite", "Iron"),
    ("How many legs does a spider have?", "8", "6", "10", "12"),
    ("What's the capital of Australia?", "Canberra", "Sydney", "Melbourne", "Perth"),
    ("Who painted the Mona Lisa?", "Leonardo da Vinci", "Michelangelo", "Raphael", "Vincent van Gogh"),
    ("What gas do plants take in from the air to make their food?", "Carbon dioxide", "Oxygen", "Nitrogen", "Hydrogen"),
    ("How many sides does a hexagon have?", "6", "5", "7", "8"),
    ("What's the smallest prime number?", "2", "1", "3", "0"),
    ("In what year did people first land on the Moon?", "1969", "1965", "1972", "1959"),
    ("What's the largest ocean on Earth?", "Pacific", "Atlantic", "Indian", "Arctic"),
    ("Which element has the atomic number 1?", "Hydrogen", "Helium", "Oxygen", "Carbon"),
    ("At sea level, water boils at how many degrees Celsius?", "100", "90", "110", "212"),
    ("What's the largest mammal?", "Blue whale", "African elephant", "Giraffe", "Sperm whale"),
    ("How many minutes are in a day?", "1,440", "1,240", "1,400", "1,600"),
    ("What's the capital of Canada?", "Ottawa", "Toronto", "Vancouver", "Montreal"),
    ("Who wrote Romeo and Juliet?", "William Shakespeare", "Charles Dickens", "Jane Austen", "Mark Twain"),
    ("Water freezes at how many degrees Fahrenheit?", "32", "0", "10", "50"),
    ("What's the tallest mountain above sea level?", "Mount Everest", "K2", "Kilimanjaro", "Denali"),
    ("How many bones are in an adult human body?", "206", "186", "216", "306"),
    ("What's the main ingredient in guacamole?", "Avocado", "Tomato", "Lime", "Pepper"),
    ("What's the square root of 144?", "12", "11", "14", "16"),
    ("Which language has the most native speakers?", "Mandarin Chinese", "English", "Spanish", "Hindi"),
    ("What's the fastest land animal?", "Cheetah", "Lion", "Pronghorn", "Greyhound"),
    ("Which organ pumps blood around the body?", "The heart", "The lungs", "The liver", "The kidneys"),
    ("What colour do you get by mixing blue and yellow?", "Green", "Purple", "Orange", "Brown"),
    ("How many players does a soccer team have on the field?", "11", "9", "10", "12"),
    ("What's the capital of Japan?", "Tokyo", "Kyoto", "Osaka", "Hiroshima"),
    ("Which metal is liquid at room temperature?", "Mercury", "Lead", "Tin", "Aluminium"),
    ("Who came up with the theory of relativity?", "Albert Einstein", "Isaac Newton", "Niels Bohr", "Galileo Galilei"),
    ("Which is the only US state made up entirely of islands?", "Hawaii", "Alaska", "Florida", "Rhode Island"),
    ("How many strings does a standard guitar have?", "6", "4", "5", "7"),
    ("What's the capital of Italy?", "Rome", "Milan", "Venice", "Florence"),
    ("What do bees make?", "Honey", "Syrup", "Jam", "Butter"),
    ("Which planet is closest to the Sun?", "Mercury", "Venus", "Earth", "Mars"),
    ("How many degrees are in a right angle?", "90", "45", "180", "100"),
    ("What's the largest country by area?", "Russia", "Canada", "China", "United States"),
    ("What's the largest desert in the world, counting cold ones?", "Antarctica", "The Sahara", "The Gobi", "The Arabian"),
    ("How many hearts does an octopus have?", "3", "1", "2", "8"),
    ("What's the longest river in South America?", "The Amazon", "The Paraná", "The Orinoco", "The Magdalena"),
    ("How many days are in a leap year?", "366", "365", "364", "367"),
    ("Which country gave the Statue of Liberty to the United States?", "France", "England", "Spain", "Italy"),
    ("What's the freezing point of water in Celsius?", "0", "32", "-10", "4"),
)
LETTERS = "ABCD"


def _plain(text: str) -> str:
    return re.sub(r"^(?:the|a|an)\s+", "", re.sub(r"[^\w\s.-]", "", (text or "").lower()).strip()).replace(",", "")


class Fun:
    def __init__(self, services: Dict[str, Any], pick: Callable[[Sequence], Any] = secrets.choice,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.services = services
        self._pick = pick
        self._clock = clock
        self.waiting: Optional[Dict[str, Any]] = None
        self.recent: Optional[Dict[str, Any]] = None          # the game just played, for "another one" / "again"
        self.score = {"rps": [0, 0, 0], "trivia": [0, 0]}       # rps: won, lost, tied (the owner's); trivia: right, asked
        self._asked: List[int] = []

    # -- fun mode ------------------------------------------------------------------------------------------
    async def mode(self, on: bool) -> str:
        store = self.services["settings_store"]
        kept = dict(await store.get(SETTING, {}) or {})
        personality = dict(await store.get("personality", {}) or {})
        if on:
            if kept.get("on"):
                return "Fun mode is already on. 🎉 Try “play rock paper scissors” or “ask me a trivia question”."
            before = {"humour": personality.get("humour", 0.2), "emojis": personality.get("emojis", True)}
            await store.set(SETTING, {"on": True, "before": before}, actor="owner")
            await store.patch("personality", {"humour": 0.9, "emojis": True})
            return ("Fun mode on! 🎉 More jokes from me until you say “fun mode off”. Want a game? “Rock paper "
                    "scissors”, “ask me a trivia question”, “flip a coin” or “roll a d20”.")
        if not kept.get("on"):
            return "Fun mode isn't on."
        await store.patch("personality", dict(kept.get("before") or {"humour": 0.2, "emojis": True}))
        await store.set(SETTING, {"on": False}, actor="owner")
        return "Fun mode off: back to my usual amount of humour."

    # -- rock paper scissors -------------------------------------------------------------------------------
    def rps_start(self) -> str:
        self.waiting = {"game": "rps", "until": self._clock() + RPS_WAIT_S}
        return "Rock, paper or scissors? Say yours."

    def rps(self, move: str) -> str:
        move = (move or "").strip().lower()
        if move not in MOVES:
            return self.rps_start()
        self.waiting = None
        mine = self._pick(MOVES)
        if mine == move:
            self.score["rps"][2] += 1
            result = f"I picked {mine} too: a tie."
        elif _BEATS[move] == mine:
            self.score["rps"][0] += 1
            result = f"I picked {mine}. You win: {_HOW[(move, mine)]}."
        else:
            self.score["rps"][1] += 1
            result = f"I picked {mine}. I win: {_HOW[(mine, move)]}."
        won, lost, tied = self.score["rps"]
        self._played("rps")
        return f"{result} Score: you {won}, me {lost}" + (f", {tied} tied" if tied else "") + ". Again?"

    # -- trivia --------------------------------------------------------------------------------------------
    def trivia_question(self) -> str:
        fresh = [i for i in range(len(TRIVIA)) if i not in self._asked] or list(range(len(TRIVIA)))
        if len(fresh) == len(TRIVIA):
            self._asked = []
        index = self._pick(fresh)
        self._asked.append(index)
        question, right, *wrong = TRIVIA[index]
        order = list(range(4))
        shuffled = []
        while order:                                       # shuffled with the same randomness as the picks
            slot = self._pick(order)
            order.remove(slot)
            shuffled.append(slot)
        choices = [([right] + wrong)[slot] for slot in shuffled]
        self.waiting = {"game": "trivia", "until": self._clock() + TRIVIA_WAIT_S, "question": question,
                        "choices": choices, "right": choices.index(right)}
        self.score["trivia"][1] += 1
        return question + "\n" + "\n".join(f"{LETTERS[i]}) {c}" for i, c in enumerate(choices))

    def trivia_answer(self, said: str) -> str:
        game = self.waiting if self.waiting and self.waiting.get("game") == "trivia" else None
        if game is None:
            return "There's no trivia question waiting. Say “ask me a trivia question”."
        right = game["choices"][game["right"]]
        shown = f"{LETTERS[game['right']]}) {right}"
        if re.fullmatch(r"\s*(?:give\s+up|i\s+give\s+up|i\s+don'?t\s+know|no\s+idea|pass|tell\s+me|what(?:'s|\s+is)\s+"
                        r"the\s+answer)\s*", said or "", re.I):
            self.waiting = None
            self._played("trivia")
            return f"It's {shown}. Another one?"
        chosen = self.choice_said(said, game["choices"])
        if chosen is None:
            return f"Say A, B, C or D (or the answer). The question: {game['question']}"
        self.waiting = None
        self._played("trivia")
        if chosen == game["right"]:
            self.score["trivia"][0] += 1
            got, asked = self.score["trivia"]
            return f"Right! It's {shown}. ✅ That's {got} of {asked}. Another one?"
        got, asked = self.score["trivia"]
        return f"Not quite: it's {shown}. That's {got} of {asked}. Another one?"

    @staticmethod
    def choice_said(said: str, choices: List[str]) -> Optional[int]:
        plain = _plain(re.sub(r"^(?:is\s+it|it'?s|i\s+think|i\s+say|i'?ll\s+go\s+with|answer|my\s+answer\s+is)\s+", "",
                              (said or "").strip(), flags=re.I))
        letter = re.fullmatch(r"(?:option\s+|letter\s+)?([abcd])\)?", plain)
        if letter:
            return LETTERS.index(letter.group(1).upper())
        for i, choice in enumerate(choices):
            if plain and plain == _plain(choice):
                return i
        return None

    # -- what's waiting --------------------------------------------------------------------------------------
    def _played(self, game: str) -> None:
        self.recent = {"game": game, "until": self._clock() + TRIVIA_WAIT_S}

    def follow_up(self, message: str) -> Optional[Dict[str, Any]]:
        """{"game", "move"/"answer"/"again"} when the message answers the game that's waiting, or asks for another."""
        said = " ".join((message or "").strip().rstrip("!.?").split())
        game = self.waiting
        if game is not None and self._clock() > game["until"]:
            game = self.waiting = None
        if game is None:
            recent = self.recent
            if recent and self._clock() <= recent["until"] and re.fullmatch(
                    r"(?:(?:ask\s+me\s+)?another(?:\s+one|\s+question)?|again|one\s+more|play\s+again|go\s+again|"
                    r"next(?:\s+question)?|let'?s\s+go\s+again)(?:\s+please)?", said, re.I):
                return {"game": recent["game"], "again": True}
            return None
        if game["game"] == "rps":
            move = re.fullmatch(r"(?:i\s+(?:pick|choose|go\s+with|say)\s+)?(rock|paper|scissors?)", said, re.I)
            if move:
                word = move.group(1).lower()
                return {"game": "rps", "move": "scissors" if word.startswith("scissor") else word}
            return None
        if self.choice_said(said, game["choices"]) is not None or re.fullmatch(
                r"give\s+up|i\s+give\s+up|i\s+don'?t\s+know|no\s+idea|pass|what(?:'s|\s+is)\s+the\s+answer", said, re.I):
            return {"game": "trivia", "answer": said}
        return None
