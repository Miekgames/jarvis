"""What "done" means for a coding job, said the same way to Claude Code and to the local coder.

The owner (2026-12-25): "if i said make a simulation where an ai has to learn to parallel park ... the local coder
would make that, and the claude code would do that too." A short request leaves a lot unsaid, and the easy way
out -- a car animated into a space and called learning -- looks finished. So ORION spells out what the request
really needs before either coder starts: a definition of done, an approach, and the proof to show.

Also here: what each coder may touch on the owner's computer (`reach`), and the "To delete" list a coder hands
back instead of deleting anything itself -- ORION asks the owner about those, with one card.
"""
from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from .kit import ENGINE, ENGINE_NAME, closest_world, wants_learning

OLLAMA = "http://127.0.0.1:11434"

_SIMULATION = re.compile(r"\b(?:simulat\w*|sim|sims|physics|orbit\w*|gravity|ecosystem|traffic|particles?|"
                         r"cellular\s+automat\w*|game\s+of\s+life|pendulum|predator|flock\w*|boids?)\b", re.I)
_GAME = re.compile(r"\b(?:game|games|platformer|shooter|puzzle|arcade|snake|tetris-?like|runner|rpg)\b", re.I)
_APP = re.compile(r"\b(?:app|apps|tracker|planner|dashboard|tool|website|site|page|calculator|converter|"
                  r"timer|list|manager|editor)\b", re.I)


@dataclass
class Brief:
    kind: str                       # learning | simulation | game | app | general
    done: List[str] = field(default_factory=list)
    approach: str = ""
    proof: str = ""

    def for_claude(self) -> str:
        """The brief as it's appended to the task Claude Code is given."""
        if self.kind == "general":
            return ""
        lines = ["", "", "What ORION needs this to be before it's done:"]
        lines += [f"- {item}" for item in self.done]
        if self.approach:
            lines += ["", self.approach]
        if self.proof:
            lines += ["", "Before you report: " + self.proof]
        return "\n".join(lines)


def brief_for(task: str) -> Brief:
    text = task or ""
    if wants_learning(text):
        name, matched = closest_world(text)
        goal = ("parked inside the space between the two cars, straight, and stopped, without touching either car "
                "or the curb" if name == "parking" and matched else
                "landed gently on the pad, upright, without crashing" if name == "landing" and matched else
                "really doing the task asked for")
        return Brief(
            kind="learning",
            done=[
                "It really learns. A population of agents, each with its own small neural network (or another real "
                "learning method), tries the task; each is scored; the best are bred or trained into the next "
                "generation. Nothing is scripted or faked: what an agent does comes only from what it learned.",
                f"The score is precise: it rewards getting closer to the goal at every step, not only reaching it, "
                f"with a big bonus for {goal} and penalties for crashing or touching things.",
                "On screen: the world, every agent faintly with the best one highlighted, the generation number, "
                "best and average score, how many did it, and a chart of the score by generation.",
                "Controls: start/pause, start over, speed (1x up to about 100x, so learning doesn't take an hour), "
                "and 'watch the best' to replay the best brain so far.",
                "The best brain is kept in localStorage, so learning isn't lost on a reload.",
                "It runs offline from any folder with no server, and fits a phone screen as well as a desktop.",
            ],
            approach=(f"ORION's tested learning engine, which already does all of the above, is in this folder as "
                      f"{ENGINE_NAME}. Read it and write the world for it (see the comment at its top), or build "
                      "your own if you can do better; either way, the result must meet every point."),
            proof=("run it headless (for example in Node, with nothing drawn) for at least 50 generations and put "
                   "the numbers in your report: the average and best score at the start and at the end, and the "
                   "first generation in which an agent really did it. If it doesn't learn, fix the score, the "
                   "inputs and the outputs until it does -- and if it still doesn't, say so plainly."),
        )
    world = _world_brief(text)
    if world is not None:
        return world
    if _SIMULATION.search(text):
        return Brief(
            kind="simulation",
            done=[
                "It's a real simulation: the state moves forward in fixed time steps by real rules (physics or the "
                "system's own rules), not a canned animation.",
                "Controls: start/pause, step, reset, speed, and the main settings as sliders or inputs.",
                "Readouts of the numbers that matter, live on screen.",
                "It runs offline from any folder and fits a phone screen as well as a desktop.",
            ],
            proof="run it and check the numbers behave as the rules say (energy, counts, positions) over time.",
        )
    if _GAME.search(text):
        return Brief(
            kind="game",
            done=[
                "It's playable from start to finish: a goal, a way to win or lose, a score, and restart.",
                "Keyboard and touch controls, start/pause/restart, and the high score kept on the device.",
                "It runs offline from any folder and fits a phone screen as well as a desktop.",
            ],
            proof="play it through at least once (in the browser check) and fix what breaks.",
        )
    if _APP.search(text):
        return Brief(
            kind="app",
            done=[
                "Every feature asked for works for real; nothing is a placeholder or a button that does nothing.",
                "What the owner enters is kept (on the device unless asked otherwise).",
                "It fits a phone screen as well as a desktop.",
            ],
            proof="use it as the owner would, including after a reload, and fix what doesn't work.",
        )
    return Brief(kind="general")


def _world_brief(text: str) -> "Brief | None":
    """3D worlds and driving (3.0): "a realistic racing simulator" is judged by what the owner can see and how it
    drives, not by sliders and a step button."""
    from .studio import KITS, criteria_for, kits_for

    kits = kits_for(text)
    if "scene3d" not in kits:
        return None
    seen = [name for name, _, _ in criteria_for(text)]
    done = ["It's a real 3D world drawn with WebGL -- lit and shaded, with a sky and fog -- not flat shapes or a 2D "
            "canvas pretending to be 3D."]
    if "vehicle" in kits:
        done.append("The driving feels real: speed builds through the gears, braking takes distance, the tyres grip "
                    "up to a limit and then slide, and the car leans, understeers and can spin. Arrow keys and WASD, "
                    "and touch buttons on a phone; the camera follows the car.")
    if seen:
        done.append("Everything the owner asked to see is really in the scene and visible while playing: "
                    + "; ".join(seen) + ".")
    if re.search(r"\bra(?:ce|cing|cer)\b", text, re.I):
        done.append("It's a real race, not a car on its own: rival cars driven by the computer, a starting grid and "
                    "a light countdown, laps, positions, lap times and a results screen at the end.")
    done += ["A polished HUD with what matters (for a race: a speedometer, gear, lap, position, lap time and a "
             "minimap) and start/pause/restart; more than one camera view.",
             "It runs offline from any folder (no CDN, no server) and fits a phone screen as well as a desktop."]
    files = " and ".join(f"lib/{KITS[k]['file']}" for k in kits)
    return Brief(
        kind="3d",
        done=done,
        approach=(f"ORION's tested 3D kit is in this folder: {files} -- WebGL2 lights with visible beams, smoke, "
                  "fire, reflecting water, rocks, buildings with lit windows, a real car model and roads"
                  + (", plus realistic car physics" if "vehicle" in kits else "")
                  + ". See the comment at the top of each. Use it, or build your own if you can do better; either "
                  "way, the result must meet every point."),
        proof=("open it in a real browser, play it, take screenshots from the player's view, and check that each "
               "thing the owner asked to see is visible in them. Say in your report what you checked, and say "
               "plainly if anything is missing."),
    )


# ---------------------------------------------------------------------------
# the owner's computer
# ---------------------------------------------------------------------------
def reach_for(roots: Iterable[Path], folder: Path) -> List[Path]:
    """The folders a coder may read: ORION's own file roots (the ones the owner allowed), not the project
    folder itself (it's already the working folder), each once, and only ones that exist."""
    out: List[Path] = []
    here = Path(folder).resolve() if str(folder) else None
    for root in roots or []:
        try:
            path = Path(root).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if path == here or not path.is_dir() or path in out:
            continue
        out.append(path)
    return out[:12]


COMPUTER = (
    "\n\nThe owner's computer: you may read the owner's files in these folders when the job needs them (their "
    "pictures, data, earlier projects): {reach}. Change files only inside the project folder, or in a folder "
    "the owner named in the request. Never read passwords, keys, tokens, .env files, browser data or anything "
    "under AppData. Local AI models run on this PC in Ollama at " + OLLAMA + " (curl " + OLLAMA + "/api/tags "
    "lists them; /api/chat and /api/generate answer): an app may use them if the job needs AI, and you may "
    "call them with curl to test."
    "\n\nNever delete anything yourself, not even your own files: no rm, del, Remove-Item, git clean or "
    "scripts that delete. If something should go, list it at the very end of your report, exactly like this, "
    "and ORION will ask the owner:\nTo delete (needs the owner's OK):\n- <full path> — why"
)


def computer_text(reach: Sequence[Path]) -> str:
    shown = "; ".join(str(p) for p in reach) or "none besides the project folder"
    return COMPUTER.format(reach=shown)


_DELETE_HEAD = re.compile(r"^\W*to delete\b.*(?:owner|ok)\b.*$", re.I | re.M)
_DELETE_ITEM = re.compile(r"^\s*[-*•]\s*`?(?P<path>(?:[A-Za-z]:[\\/]|/|\.{1,2}[\\/]|~[\\/])[^`\n]*?)`?"
                          r"(?:\s+(?:—|–|--?)\s+(?P<why>.*))?\s*$")


@dataclass
class ToDelete:
    path: Path
    why: str = ""


def deletions(report: str, folder: Optional[Path] = None, limit: int = 30) -> List[ToDelete]:
    """The "To delete (needs the owner's OK):" list at the end of a coder's report, as paths."""
    found = _DELETE_HEAD.search(report or "")
    if not found:
        return []
    out: List[ToDelete] = []
    for line in report[found.end():].splitlines():
        if not line.strip():
            if out:
                break
            continue
        item = _DELETE_ITEM.match(line)
        if not item:
            break
        raw = item.group("path").strip().rstrip(".,;")
        path = Path(raw).expanduser()
        if not path.is_absolute() and folder is not None:
            path = Path(folder) / path
        if all(path != d.path for d in out):
            out.append(ToDelete(path=path, why=(item.group("why") or "").strip()))
        if len(out) >= limit:
            break
    return out


def outside(files: Iterable[str], folder: Path) -> List[str]:
    """Files a coder changed outside the project folder -- said in the report, never hidden."""
    try:
        home = Path(folder).resolve()
    except (OSError, RuntimeError):
        return []
    out = []
    for name in files or []:
        path = Path(name)
        try:
            (path if path.is_absolute() else home / path).resolve().relative_to(home)
        except ValueError:
            out.append(str(name))
        except (OSError, RuntimeError):
            continue
    return out


# ---------------------------------------------------------------------------
# files the owner names, for the local coder
# ---------------------------------------------------------------------------
_NAMED = re.compile(r"[\"“']([A-Za-z]:[\\/][^\"”'\n]+)[\"”']|(?<![\w\"“'])([A-Za-z]:[\\/][^\s,;\"“”']+)")
TEXT = {".txt", ".md", ".csv", ".json", ".js", ".ts", ".py", ".html", ".css", ".xml", ".yaml", ".yml", ".ini",
        ".log", ".tsv"}
ASSETS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".bmp", ".mp3", ".wav", ".ogg", ".m4a", ".mp4", ".webm"}
_SECRET = re.compile(r"(?:^|[\\/])(?:\.env(?:\.[^\\/]*)?|id_rsa[^\\/]*|credentials\.json|[^\\/]*\.(?:pem|key|kdbx)|"
                     r"[^\\/]*passwords?[^\\/]*)$|[\\/](?:AppData|\.ssh|\.aws)[\\/]", re.I)
MAX_TEXT_CHARS = 6000
MAX_ASSETS = 20
MAX_ASSET_BYTES = 8 * 1024 * 1024
MAX_ALL_ASSETS = 40 * 1024 * 1024


def _inside(path: Path, reach: Sequence[Path]) -> bool:
    for root in reach:
        try:
            path.relative_to(Path(root).resolve())
            return True
        except ValueError:
            continue
    return False


def named_files(prompt: str, reach: Sequence[Path], workspace: Path) -> str:
    """Files and folders the owner named in the request, from the folders ORION may use.

    Small text files are read in for the model; pictures, sounds and videos are copied beside the app as
    assets/<name> (and beside the hidden copy that's checked, so they load there too). Nothing outside the
    owner's folders, and no secrets. Returns the lines for the model's prompt ("" when nothing was named)."""
    named: List[Path] = []
    for quoted, bare in _NAMED.findall(prompt or ""):
        raw = (quoted or bare).strip().rstrip(".,;:!?)")
        try:
            path = Path(raw).expanduser().resolve()
        except (OSError, RuntimeError):
            continue
        if path not in named:
            named.append(path)
    if not named:
        return ""

    lines: List[str] = []
    skipped: List[str] = []
    text_left, copied, copied_bytes = MAX_TEXT_CHARS, 0, 0
    places = [Path(workspace) / "assets", Path(workspace) / ".orion" / "assets", Path(workspace) / ".jarvis" / "assets"]

    def copy(source: Path) -> Optional[str]:
        nonlocal copied, copied_bytes
        size = source.stat().st_size
        if copied >= MAX_ASSETS or size > MAX_ASSET_BYTES or copied_bytes + size > MAX_ALL_ASSETS:
            skipped.append(f"{source.name} (too big, or too many files)")
            return None
        for place in places:
            place.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, place / source.name)
        copied += 1
        copied_bytes += size
        return f"assets/{source.name}"

    for path in named[:10]:
        if not path.exists():
            skipped.append(f"{path} (not there)")
            continue
        if not _inside(path, reach):
            skipped.append(f"{path} (outside the folders I may use)")
            continue
        if _SECRET.search(str(path)):
            skipped.append(f"{path.name} (private: passwords and keys stay out)")
            continue
        files = ([path] if path.is_file() else
                 sorted(p for p in path.iterdir() if p.is_file() and not _SECRET.search(str(p)))[:40])
        for file in files:
            suffix = file.suffix.lower()
            if suffix in ASSETS:
                where = copy(file)
                if where:
                    lines.append(f"- {where}: {file.name} from {file.parent}, copied beside the app. Use it as "
                                 f"\"{where}\" (a relative path).")
            elif suffix in TEXT and text_left > 200:
                try:
                    body = file.read_text(encoding="utf-8", errors="replace")[:text_left]
                except OSError:
                    continue
                text_left -= len(body)
                lines.append(f"- {file} (its contents):\n```\n{body}\n```")
    if not lines and not skipped:
        return ""
    out = ["Files the owner named, from their computer:"] + lines
    if skipped:
        out.append("Not brought in: " + "; ".join(skipped[:8]) + ".")
    return "\n".join(out)
