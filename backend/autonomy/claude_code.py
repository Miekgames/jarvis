"""Big coding jobs go to Claude Code; ORION hands over, watches, reports back.

Everyday questions stay on the local model. A project -- "build me a habit
tracker", "make a Discord bot that...", "work for two hours on my game" --
goes to Claude Code running headless (`claude -p`) in its own folder, for as
long as it takes; with a time given, it keeps testing and improving until the
time is used. When it finishes, its own report comes back to the owner.

What it may do, unattended: read and edit files in the project folder, read
the owner's files in the folders ORION may use (3.0: "it needs to have access
to what is on my computer, even local models"), call the local models in
Ollama, and run ordinary development commands (npm, node, python, pip, git,
tests). Pushing anywhere, deleting, reading secrets and shutting the PC down
are refused -- "deletion still asks for ok": it lists what should go, and
ORION asks the owner.

When Claude Code can't take the job -- not installed, not signed in, out of
usage -- the reason is said plainly and the local coder (away mode, with the
best local coding model) does what it can instead.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence

logger = logging.getLogger("orion.claude_code")

ALLOWED_TOOLS = [
    "Read", "Write", "Edit", "MultiEdit", "Glob", "Grep", "LS", "TodoWrite", "WebSearch", "WebFetch",
    "Bash(npm:*)", "Bash(npx:*)", "Bash(node:*)", "Bash(python:*)", "Bash(py:*)", "Bash(pip:*)",
    "Bash(pytest:*)", "Bash(uv:*)", "Bash(git init:*)", "Bash(git add:*)", "Bash(git commit:*)",
    "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(mkdir:*)", "Bash(ls:*)",
    "Bash(dir:*)", "Bash(cat:*)", "Bash(type:*)", "Bash(echo:*)", "Bash(cargo:*)", "Bash(go:*)",
    "Bash(dotnet:*)", "Bash(java:*)", "Bash(javac:*)",
    # The local models (Ollama) on this PC -- loopback only; every other address is still refused.
    "Bash(curl http://127.0.0.1:*)", "Bash(curl http://localhost:*)",
    "Bash(curl -s http://127.0.0.1:*)", "Bash(curl -s http://localhost:*)",
    # Helper agents: a big project split into parts that are worked on at once.
    "Task", "Agent",
]
DISALLOWED_TOOLS = [
    "Bash(git push:*)", "Bash(rm -rf:*)", "Bash(rmdir:*)", "Bash(del:*)", "Bash(format:*)",
    "Bash(shutdown:*)", "Bash(reg:*)", "Bash(powershell:*)",
    # Deleting is the owner's call (it's listed in the report and ORION asks).
    "Bash(rm:*)", "Bash(rd:*)", "Bash(erase:*)", "Bash(Remove-Item:*)", "Bash(git rm:*)",
    "Bash(git clean:*)", "Bash(git reset --hard:*)",
    # Curl anywhere but this PC. (Loopback is allowed above; a deny would beat it, so none is here.)
    "Bash(curl https:*)", "Bash(curl -s https:*)",
    # Secrets stay unread, wherever they are.
    "Read(**/.env)", "Read(**/.env.*)", "Read(~/.ssh/**)", "Read(~/.aws/**)", "Read(~/AppData/**)",
    "Read(**/*.pem)", "Read(**/*.key)", "Read(**/id_rsa*)", "Read(**/credentials.json)",
    "Edit(**/.env)", "Edit(**/.env.*)", "Edit(~/.ssh/**)", "Edit(~/AppData/**)",
]
SYSTEM = (
    "You are working for ORION, the owner's personal assistant, unattended. The owner is not "
    "watching and can't answer questions: make sensible choices and note them. Work in the "
    "current folder: it's the project's own folder. Build the whole thing asked for, run it and test it as you go, and fix "
    "what fails. Finish with a short report for the owner: what you built, how to run it, what "
    "works, what doesn't yet, and the next steps you'd suggest."
    "\n\nFor a big project, split independent parts (for example the interface, the logic and "
    "the tests) across helper agents with the Agent tool so they're worked on at the same time, "
    "then put the pieces together and test the whole yourself. For a small one, just do it."
    "\n\nKeep the project documented as you go: README.md says what it is, how to run it, what it "
    "does and how the files are laid out; CHANGELOG.md gets a dated entry for each change you make."
    "\n\nUnless the owner asks for something else: a game plays with both keyboard and touch (on-screen "
    "controls on a phone), has start, pause and restart, keeps its high score on the device, and runs "
    "with no server and no network. A web app fits a 390-pixel-wide phone screen as well as a desktop, "
    "uses relative paths (./app.js, not /app.js) so it works from any folder, and needs no server. A "
    "Python desktop app has one entry file, main.py, and finds its files relative to that file, not the "
    "current folder, so it can be packaged as a Windows .exe. Never put a password, token or API key in "
    "the code; read it from an environment variable or a .env file that's left out of the project's files."
)
# A page has to be looked at, not just tested: the first real project passed
# its tests and was cut off on a phone. Claude Code may run Python, not
# browsers, so this is how it looks.
BROWSER_CHECK = Path(__file__).with_name("browser_check.py")
LOOKING = (
    "\n\nTo look at a web page you built, run: python \"{script}\" index.html (add --mobile for a "
    "390-wide phone, or pass a localhost URL). It saves a screenshot under ./screenshots and prints "
    "the page's visible text after its scripts ran. Open the screenshot with Read and look at it. "
    "Check every page at desktop and phone size, and fix anything cut off, overlapping or empty "
    "before you report."
)


def system_prompt(reach: Sequence[Path] = ()) -> str:
    from .brief import computer_text

    return (SYSTEM + (LOOKING.format(script=BROWSER_CHECK) if BROWSER_CHECK.exists() else "")
            + computer_text(reach))
MORE = ("You have about {minutes} minutes left. Review what you built, test it thoroughly as a user "
        "would, fix anything broken, then make it better. Finish with the same kind of report.")
RESUMED = ("You were interrupted part-way through this job: the PC was shut down. Look at what is "
           "already in this folder, finish the job, test it, and end with the same kind of report. "
           "The job was: {task}")
AGAIN = ("Your last run ended part-way, before you finished ({why}). Carry on: look at what is already in "
         "this folder, finish the job, test it, and end with the same kind of report. The job was: {task}")
# 3.0: what the owner added while it worked ("add things while it is working like how i do with you").
ADDED = ("While you were working, the owner added this to the job:\n{added}\nDo it as part of the job: carry on "
         "from what is already in this folder, include it, test it, and end with the same kind of report, saying "
         "what you did about what they added. The whole job is: {task}")
MAX_MINUTES = 8 * 60
# What Claude Code says when it can't take the job at all.
_UNAVAILABLE = re.compile(r"not logged in|please run /login|usage limit|limit reached|"
                          r"rate.?limit|overloaded|credit balance|quota|authentication|"
                          # "You've hit your 5-hour limit · resets 5:40pm" -- the real wording,
                          # which slipped through as a "report" the first time it happened.
                          r"hit your .{0,30}limit|\d+.hour limit|limit\s*[·•-]\s*resets|weekly limit", re.I)


class ClaudeUnavailable(RuntimeError):
    """Claude Code can't take this job: not installed, not signed in, out of usage."""


class ClaudeStopped(ClaudeUnavailable):
    """Claude Code ended a run part-way with nothing built -- not signed out or out of usage, so it's
    worth one more try (in the same session, when there is one) before the local coder takes over."""

    def __init__(self, why: str, session: str = ""):
        super().__init__(f"Claude Code stopped before it finished: {why}")
        self.why = why
        self.session = session


class JobStopped(Exception):
    """The owner stopped the job: Claude Code was killed mid-run."""


class Redirected(Exception):
    """The owner added something mid-run: Claude Code was stopped between two steps (never in the middle of
    one), and the same session carries on with it included."""

    def __init__(self, session: str, added: List[str], files: List[str]):
        super().__init__("the owner added to the job")
        self.session, self.added, self.files = session, added, files


def _version_key(name: str) -> List[int]:
    return [int(part) for part in re.findall(r"\d+", name)] or [0]


def find_claude() -> Optional[Path]:
    """`claude` on the PATH, else the newest copy the Claude desktop app ships."""
    on_path = shutil.which("claude")
    if on_path:
        return Path(on_path)
    root = Path(os.environ.get("APPDATA", "")) / "Claude" / "claude-code"
    found = sorted(root.glob("*/*/claude.exe"), key=lambda p: _version_key(p.parent.parent.name),
                   reverse=True) if root.exists() else []
    return found[0] if found else None


def _rule(path: Path) -> str:
    """A path as Claude Code's permission rules spell it: on Windows, M:\\x becomes //m/x."""
    text = str(path).replace("\\", "/")
    drive = re.match(r"^([A-Za-z]):/(.*)$", text)
    return f"//{drive.group(1).lower()}/{drive.group(2)}" if drive else "/" + text


# ORION's own secrets, wherever the owner's folders reach: its settings, its database, its sign-ins.
_ORION = Path(__file__).resolve().parents[2]
OWN_SECRETS = [f"Read({_rule(_ORION)}/{name})" for name in
               (".env", ".env.*", "backups/**", "data/*.db*", "data/*.json", "data/browser-profile/**")]


def command(exe: Path, prompt: str, resume: str = "", reach: Sequence[Path] = ()) -> List[str]:
    """`claude -p` with what it may and may not do, and JSON events to follow.

    `reach`: the owner's folders it may also read (ORION's own file roots), one `--add-dir` each."""
    args = [str(exe), "-p", prompt, "--output-format", "stream-json", "--verbose",
            "--permission-mode", "acceptEdits",
            "--allowedTools", ",".join(ALLOWED_TOOLS),
            "--disallowedTools", ",".join(DISALLOWED_TOOLS + OWN_SECRETS),
            "--append-system-prompt", system_prompt(reach)]
    for folder in reach:
        args += ["--add-dir", str(folder)]
    if resume:
        args += ["--resume", resume]
    return args


def describe(event: Dict[str, Any]) -> str:
    """One line for the task log: what Claude Code is doing right now."""
    if event.get("type") != "assistant":
        return ""
    lines = []
    for block in (event.get("message") or {}).get("content") or []:
        if block.get("type") == "tool_use":
            name, args = block.get("name", ""), block.get("input") or {}
            target = args.get("file_path") or args.get("path") or args.get("command") or args.get("pattern") or ""
            if name in ("Task", "Agent"):
                helper = args.get("description") or args.get("subagent_type") or "a part of the job"
                lines.append(f"Helper agent working on: {str(helper)[:110]}")
                continue
            verb = {"Write": "Writing", "Edit": "Editing", "MultiEdit": "Editing", "Read": "Reading",
                    "Bash": "Running", "Grep": "Searching for", "Glob": "Looking for",
                    "WebSearch": "Searching the web for", "WebFetch": "Reading"}.get(name, name)
            lines.append(f"{verb} {str(target)[:120]}".strip())
        elif block.get("type") == "text" and block.get("text", "").strip():
            lines.append(block["text"].strip().split("\n")[0][:160])
    return " · ".join(lines)[:300]


@dataclass
class Pass:
    result: str = ""
    session: str = ""
    is_error: bool = False
    turns: int = 0
    files: List[str] = field(default_factory=list)
    subtype: str = ""                                    # "success", "error_during_execution", ...
    errors: List[str] = field(default_factory=list)      # the reason an error result gives (it has no text)
    plain: List[str] = field(default_factory=list)       # the last lines it printed that weren't events
    added: List[str] = field(default_factory=list)       # what the owner added that this run ended before taking

    def why(self) -> str:
        """What it said about how it ended: its report, its errors, or the last thing it printed."""
        return (self.result.strip() or "; ".join(e for e in self.errors if e.strip())
                or (self.plain[-1] if self.plain else ""))


Spawn = Callable[..., Awaitable[Any]]


def _decode(line: bytes) -> str:
    """UTF-8, or -- as Claude Code sometimes writes on Windows -- the system's code page."""
    try:
        return line.decode("utf-8")
    except UnicodeDecodeError:
        import locale

        try:
            return line.decode(locale.getpreferredencoding(False))
        except (UnicodeDecodeError, LookupError):
            return line.decode("utf-8", "replace")


async def run_pass(exe: Path, prompt: str, folder: Path, log: Callable[[str], Awaitable[None]],
                   cancelled: Callable[[], bool], resume: str = "",
                   spawn: Optional[Spawn] = None,
                   on_session: Optional[Callable[[str], Awaitable[None]]] = None,
                   reach: Sequence[Path] = (),
                   incoming: Optional[Callable[[], List[str]]] = None) -> Pass:
    """One `claude -p` run, followed event by event until its result.

    `incoming`: what the owner adds while it runs. Once something is added, the run is stopped at the next
    point between steps -- a tool's result just came back, or it only said something -- and Redirected
    carries it, so the same session can carry on with it included."""
    spawn = spawn or asyncio.create_subprocess_exec
    try:
        process = await spawn(*command(exe, prompt, resume, reach), cwd=str(folder),
                              stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                              stderr=asyncio.subprocess.STDOUT, limit=16 * 1024 * 1024)
    except (OSError, ValueError) as exc:
        raise ClaudeUnavailable(f"Claude Code wouldn't start: {exc}")
    done = Pass()
    last_said = ""
    added: List[str] = []
    try:
        while True:
            if cancelled():
                process.kill()
                raise JobStopped()
            if incoming is not None:
                new = incoming()
                if new:
                    added += new
                    await log("You added: " + "; ".join(new) + ". Claude Code gets it as soon as the step "
                              "it's on is finished.")
            try:
                line = await asyncio.wait_for(process.stdout.readline(), timeout=2.0)
            except asyncio.TimeoutError:
                continue
            if not line:
                break
            try:
                event = json.loads(_decode(line))
            except ValueError:                            # a warning line, not an event: kept, in case it's why
                text = _decode(line).strip()
                if text:
                    done.plain = (done.plain + [text[:300]])[-5:]
                continue
            if not isinstance(event, dict):
                continue
            if event.get("type") == "system" and event.get("subtype") == "permission_denied":
                said = f"Not allowed: {str(event.get('message') or event.get('tool_name') or '')[:200]}"
                if said != last_said:                    # shown, so a refusal is never silent
                    last_said = said
                    await log(said)
                continue
            if event.get("type") == "system" and event.get("subtype") == "init":
                done.session = event.get("session_id", "") or done.session
                if on_session is not None and done.session:
                    await on_session(done.session)       # kept, so a shutdown can't lose the job
            if event.get("type") == "assistant":
                for block in (event.get("message") or {}).get("content") or []:
                    path = (block.get("input") or {}).get("file_path") if block.get("type") == "tool_use" \
                        and block.get("name") in ("Write", "Edit", "MultiEdit") else None
                    if path and path not in done.files:
                        done.files.append(path)
                said = describe(event)
                if said and said != last_said:           # every step, but not the same line twice
                    last_said = said
                    await log(said)
            # Between two steps -- a tool's result is back, or it only spoke -- is where an addition goes in.
            between = (event.get("type") == "user" or (event.get("type") == "assistant" and not any(
                block.get("type") == "tool_use" for block in (event.get("message") or {}).get("content") or [])))
            if added and done.session and between:
                process.kill()
                raise Redirected(done.session, added, list(done.files))
            if event.get("type") == "result":
                done.result = str(event.get("result") or "")
                done.session = event.get("session_id", "") or done.session
                done.is_error = bool(event.get("is_error"))
                done.turns = int(event.get("num_turns") or 0)
                done.subtype = str(event.get("subtype") or "")
                done.errors = [str(e)[:300] for e in (event.get("errors") or []) if e]
                done.added = added                       # added too late for this run: the next one has it
    finally:
        if process.returncode is None:
            try:
                await asyncio.wait_for(process.wait(), timeout=10)
            except asyncio.TimeoutError:
                process.kill()
    # Refused outright -- flagged as an error, or a "limit" message with nothing
    # built -- is not a report. (A real report may mention a rate limit in
    # passing; it will have changed files.)
    # An error result carries its reason in "errors", not "result": both are read, so the owner is told why.
    why = done.why()
    if _UNAVAILABLE.search(why) and (done.is_error or not done.files):
        raise ClaudeUnavailable(why or "Claude Code refused the job.")
    if not done.result and not done.files:
        raise ClaudeStopped(why or "it ended with nothing done" + (f" ({done.subtype})" if done.subtype else ""),
                            done.session)
    if done.is_error and not done.files:
        # An error with nothing built (a resumed session that's gone, say) isn't a report either.
        raise ClaudeStopped(why or "it ended with an error", done.session)
    return done


async def run_job(task: str, folder: Path, minutes: int, log: Callable[[str], Awaitable[None]],
                  cancelled: Callable[[], bool], exe: Optional[Path] = None,
                  spawn: Optional[Spawn] = None, clock: Callable[[], float] = time.monotonic,
                  resume: str = "", used_minutes: float = 0,
                  on_session: Optional[Callable[[str], Awaitable[None]]] = None,
                  reach: Sequence[Path] = (),
                  incoming: Optional[Callable[[], List[str]]] = None) -> Dict[str, Any]:
    """The whole job: the build, then -- with time given -- passes that test and improve.

    `incoming`: what the owner adds while it works. Each addition is given to the same session between
    steps (or after its pass), and the job doesn't end while one is waiting.

    `resume`: the Claude Code session of a job a shutdown interrupted. It carries on in that
    session (Claude Code keeps it on this PC), told it was interrupted; if the session is gone,
    a fresh run is told the same and works from what's in the folder."""
    exe = exe or find_claude()
    if exe is None:
        raise ClaudeUnavailable("Claude Code isn't installed on this PC.")
    folder.mkdir(parents=True, exist_ok=True)
    started = clock() - max(0.0, float(used_minutes or 0)) * 60
    budget = min(int(minutes or 0), MAX_MINUTES) * 60
    touched: List[str] = []                            # files changed in runs an addition stopped
    given: List[str] = []                              # every addition Claude Code was given

    async def _pass(exe, prompt, folder, log, cancelled, resume="", spawn=None, on_session=None,
                    reach=()):
        """A pass that takes the owner's additions: stopped between steps, carried on in the same session."""
        while True:
            try:
                done = await run_pass(exe, prompt, folder, log, cancelled, resume=resume, spawn=spawn,
                                       on_session=on_session, reach=reach, incoming=incoming)
            except Redirected as turn:
                touched.extend(f for f in turn.files if f not in touched)
                given.extend(turn.added)
                await log("Gave Claude Code what you added; it carries on with it included.")
                prompt, resume = ADDED.format(added=_bullets(turn.added), task=task), turn.session
                continue
            done.files = touched + [f for f in done.files if f not in touched]
            return done

    if resume:
        await log("Carrying on where it stopped when the PC shut down.")
        try:
            first = await _pass(exe, RESUMED.format(task=task), folder, log, cancelled, resume=resume,
                                   spawn=spawn, on_session=on_session, reach=reach)
        except ClaudeUnavailable as exc:
            if _UNAVAILABLE.search(str(exc)):
                raise                                  # out of usage or signed out: a new session won't help
            await log("Its session was gone, so a new one carries on from what's in the folder.")
            first = await _pass(exe, RESUMED.format(task=task), folder, log, cancelled, spawn=spawn,
                                   on_session=on_session, reach=reach)
    else:
        try:
            first = await _pass(exe, task, folder, log, cancelled, spawn=spawn, on_session=on_session,
                                   reach=reach)
        except ClaudeStopped as exc:
            # One hiccup isn't a reason to give the job to the weaker coder: one more try, in the same
            # session when there is one. A second stop goes to the local coder as before.
            await log(f"Claude Code stopped part-way ({exc.why[:160]}). Trying once more"
                      + (" in the same session." if exc.session else "."))
            first = await _pass(exe, AGAIN.format(why=exc.why[:200], task=task) if exc.session else task,
                                   folder, log, cancelled, resume=exc.session, spawn=spawn,
                                   on_session=on_session, reach=reach)
    passes, files, report, session = 1, list(first.files), first.result, first.session
    # "Work on it for two hours": keep going while there's time worth using.
    while budget and clock() - started < budget - 10 * 60 and session:
        left = int((budget - (clock() - started)) // 60)
        await log(f"Another pass: about {left} minutes left to test and improve.")
        try:
            more = await _pass(exe, MORE.format(minutes=left), folder, log, cancelled,
                                  resume=session, spawn=spawn, on_session=on_session, reach=reach)
        except ClaudeUnavailable as exc:
            await log(f"Stopped early: {exc}")
            break
        passes += 1
        files += [f for f in more.files if f not in files]
        report, session = more.result or report, more.session or session
    # Added after its last run had ended (or as it ended): one more run each time, until none is waiting.
    late = list(first.added) if passes == 1 else []
    for _ in range(10):
        late += (incoming() if incoming is not None else [])
        if not late or not session:
            break
        await log("You added: " + "; ".join(late) + ". Claude Code carries on with it now.")
        given.extend(late)
        try:
            more = await _pass(exe, ADDED.format(added=_bullets(late), task=task), folder, log, cancelled,
                                  resume=session, spawn=spawn, on_session=on_session, reach=reach)
        except ClaudeUnavailable as exc:
            await log(f"Couldn't give it what you added: {exc}")
            break
        late = list(more.added)
        passes += 1
        files += [f for f in more.files if f not in files]
        report, session = more.result or report, more.session or session
    return {"engine": "claude-code", "report": report.strip(), "folder": str(folder), "files": files,
            "passes": passes, "minutes": round((clock() - started) / 60, 1), "added": given}


def _bullets(items: Sequence[str]) -> str:
    return "\n".join(f"- {item}" for item in items)
