"""When a project's tests or build fail: fix, retest, keep only what passes.

The owner's choice (2026-12-05): up to three fixes, the tests re-run after
each, only a version that passes is kept, then a report of what was done or
couldn't be.

How "passes" is decided matters more than how the fix is made. A model asked
to make failing tests pass can do it by deleting them, skipping them or
loosening what they check. So a fix is measured, not believed:

  * the project's own tests (or build) are run again by the program;
  * an attempt that runs fewer tests than before, or skips more, is
    rejected however green it is;
  * a web page with no test suite is opened in a real browser, offline,
    and every button pressed -- the same check the away-mode builder uses.

Every attempt is snapshotted before it's undone, so nothing is lost: the
report says which snapshot holds it if the owner wants it anyway.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional

from ..core.util import truncate

logger = logging.getLogger("orion.autofix")

ATTEMPTS = 3
RUN_TIMEOUT_S = 900
_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0

FIX_PROMPT = (
    "This project's {what} {verb}. The output:\n```\n{output}\n```\n"
    "Find the real cause and fix it in the code. Don't delete, skip or loosen any test to make it pass, "
    "and don't change what the app does beyond the fix. {earlier}When it's fixed, stop and say in two or "
    "three sentences what the cause was and what you changed.")

Fixer = Callable[[Path, str, int], Awaitable[str]]
_TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec)/|(^|/)test_[^/]*$|_test\.[a-z]+$|\.(test|spec)\.[a-z]+$", re.I)
# The owner said stop: not a failed fix, the end of fixing.
_STOPS = {"JobStopped", "TaskCancelled", "TaskPaused", "CancelledError"}


async def _run(command: List[str], folder: Path, timeout: float = RUN_TIMEOUT_S) -> Dict[str, Any]:
    exe = shutil.which(command[0])
    if not exe:
        return {"ok": False, "code": -1, "output": f"'{command[0]}' isn't installed or isn't on PATH."}
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        exe, *command[1:], cwd=str(folder), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT, creationflags=_NO_WINDOW)
    try:
        out, _ = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        process.kill()
        return {"ok": False, "code": None, "output": f"Still running after {int(timeout)} s, so it was stopped."}
    return {"ok": process.returncode == 0, "code": process.returncode,
            "output": out.decode("utf-8", errors="replace"), "seconds": round(time.monotonic() - started, 1)}


def _page(folder: Path) -> Optional[Path]:
    for name in ("index.html", "dist/index.html", "public/index.html"):
        if (folder / name).is_file():
            return folder / name
    pages = sorted(folder.glob("*.html"))
    return pages[0] if pages else None


async def check(folder: Path) -> Dict[str, Any]:
    """Run the project's own check. {checkable, ok, what, command, output, passed, failed, skipped}."""
    from ..intelligence.devtools import discover, parse_test_output

    folder = Path(folder)
    found = discover(folder)
    for what, command in (("tests", found.get("test")), ("build", found.get("build"))):
        if not command:
            continue
        ran = await _run(list(command), folder)
        counts = parse_test_output(ran["output"]) if what == "tests" else {}
        # pytest exits 5 when it finds no tests at all: nothing to check, not a failure. Not only when it
        # says so: a project inside ORION's own folder picks up ORION's pytest.ini, whose -q on top of
        # this -q leaves pytest saying nothing at all -- and a blank "failure" sent a coder off to fix it.
        if what == "tests" and ran.get("code") == 5 and any("pytest" in part for part in command):
            continue
        if not ran["ok"] and not ran["output"].strip():
            ran["output"] = f"`{' '.join(command)}` printed nothing and exited with code {ran.get('code')}."
        return {"checkable": True, "what": what, "command": " ".join(command), "ok": ran["ok"],
                "output": ran["output"][-12000:], "passed": counts.get("passed", 0),
                "failed": counts.get("failed", 0), "skipped": counts.get("skipped", 0),
                "failures": counts.get("failures", [])[:10]}
    page = _page(folder)
    if page is not None:
        from ..autonomy.builder import smoke_test

        smoke = await smoke_test(page)
        if smoke.tested:
            return {"checkable": True, "what": "page", "command": f"open {page.name} in a browser and press "
                    "every button", "ok": smoke.ok, "output": "\n".join(smoke.errors) or smoke.detail,
                    "passed": 0, "failed": len(smoke.errors), "skipped": 0, "failures": []}
        return {"checkable": False, "why": f"the browser check couldn't run ({smoke.detail})"}
    return {"checkable": False, "why": "it has no tests, no build and no web page to open"}


def weakened(before: Dict[str, Any], after: Dict[str, Any]) -> str:
    """Why a green result doesn't count: fewer tests run, or more skipped."""
    if before.get("what") != "tests" or after.get("what") != "tests":
        return ""
    ran_before = before.get("passed", 0) + before.get("failed", 0)
    ran_after = after.get("passed", 0) + after.get("failed", 0)
    if ran_after < ran_before:
        return f"it runs {ran_before - ran_after} fewer test{'s' if ran_before - ran_after != 1 else ''} than before"
    if after.get("skipped", 0) > before.get("skipped", 0):
        return "it skips tests that ran before"
    return ""


class AutoFix:
    def __init__(self, snapshots, audit=None):
        self.snapshots = snapshots
        self.audit = audit

    async def run(self, folder: Path, fixer: Fixer, attempts: int = ATTEMPTS,
                  log: Optional[Callable[[str], Awaitable[None]]] = None,
                  first: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Check; if it fails, up to `attempts` fixes. Returns what really happened."""
        folder = Path(folder)

        async def say(line: str) -> None:
            if log is not None:
                await log(line)

        start = first or await check(folder)
        if not start.get("checkable"):
            return {"status": "uncheckable", "why": start.get("why"), "attempts": []}
        if start["ok"]:
            return {"status": "passing", "check": start, "attempts": []}
        original = await self.snapshots.take(folder, f"before auto-fix: {start['what']} failing")
        await say(f"The {start['what']} fail{'s' if start['what'] != 'tests' else ''}; trying to fix it "
                  f"(snapshot #{original['number']} holds it as it was).")
        tried: List[Dict[str, Any]] = []
        try:
            return await self._attempts(folder, fixer, attempts, say, start, original, tried)
        except BaseException:
            # Stopped (or broken) mid-attempt: whatever it left is snapshotted by the restore, and the
            # project goes back to how it was -- only a version that passed is ever kept.
            if not any(t.get("kept") for t in tried):
                try:
                    await self.snapshots.restore(folder, str(original["number"]))
                except Exception:
                    logger.warning("couldn't put %s back after a stopped auto-fix", folder, exc_info=True)
                await self._audit(folder, "stopped", tried)
            raise

    async def _attempts(self, folder: Path, fixer: Fixer, attempts: int, say, start: Dict[str, Any],
                        original: Dict[str, Any], tried: List[Dict[str, Any]]) -> Dict[str, Any]:
        current = start
        for number in range(1, attempts + 1):
            earlier = ("Earlier tries didn't work: " + " / ".join(
                truncate(t.get("why_not") or "", 160) for t in tried) + ". ") if tried else ""
            prompt = FIX_PROMPT.format(what=current["what"], verb="fail" if current["what"] == "tests" else "fails",
                                       output=truncate(current["output"], 6000), earlier=earlier)
            try:
                said = await fixer(folder, prompt, number)
            except Exception as exc:
                if type(exc).__name__ in _STOPS:
                    raise
                tried.append({"attempt": number, "kept": False, "why_not": f"the fixer stopped: {exc}"})
                await self.snapshots.restore(folder, str(original["number"]))
                await say(f"Fix {number}: the fixer stopped ({exc}).")
                break
            after = await check(folder)
            snap = await self.snapshots.take(folder, f"auto-fix attempt {number}")
            entry = {"attempt": number, "snapshot": snap["number"], "said": truncate(said, 600),
                     "failed": after.get("failed", 0), "passed": after.get("passed", 0)}
            why_not = weakened(start, after)
            if after.get("ok") and not why_not:
                entry["kept"] = True
                touched = await self._tests_touched(folder, original["number"], snap["number"])
                if touched:
                    entry["tests_changed"] = touched
                tried.append(entry)
                await say(f"Fix {number} worked: the {after['what']} pass now.")
                await self._audit(folder, "fixed", tried)
                return {"status": "fixed", "check": after, "before": start, "attempts": tried,
                        "kept_snapshot": snap["number"], "original_snapshot": original["number"]}
            entry["kept"] = False
            entry["why_not"] = why_not or (f"still failing: {truncate(after.get('output', ''), 300)}"
                                           if after.get("checkable") else after.get("why", "couldn't be checked"))
            tried.append(entry)
            await say(f"Fix {number} didn't do it ({truncate(entry['why_not'], 160)}); undoing it.")
            await self.snapshots.restore(folder, str(original["number"]))
            current = after if after.get("checkable") and not why_not and after.get("output") else start
        await self._audit(folder, "not fixed", tried)
        return {"status": "not_fixed", "check": start, "attempts": tried, "original_snapshot": original["number"]}

    async def _tests_touched(self, folder: Path, before: int, after: int) -> List[str]:
        """Test files a kept fix changed: said in the report, so a loosened test can't slip by unseen."""
        try:
            stat = await self.snapshots.changes(folder, f"#{before}", f"#{after}")
        except Exception:
            return []
        names = [line.split("|")[0].strip() for line in stat.splitlines() if "|" in line]
        return [n for n in names if _TEST_FILE.search(n.replace("\\", "/"))][:10]

    async def _audit(self, folder: Path, outcome: str, tried: List[Dict[str, Any]]) -> None:
        if self.audit is None:
            return
        try:
            await self.audit.record("project.autofix", subject=str(folder),
                                    detail={"outcome": outcome, "attempts": len(tried)})
        except Exception:
            logger.debug("audit failed", exc_info=True)


def report(name: str, result: Dict[str, Any]) -> str:
    """The owner's account of an auto-fix, from what happened rather than what was said."""
    status = result.get("status")
    if status == "uncheckable":
        return f"I couldn't check {name}: {result.get('why')}."
    if status == "passing":
        check_ = result["check"]
        return f"✅ {name}: the {check_['what']} already pass ({check_['command']})."
    lines = []
    for t in result.get("attempts", []):
        mark = "✅" if t.get("kept") else "↩️"
        lines.append(f"{mark} Fix {t['attempt']}" + (f" (snapshot #{t['snapshot']})" if t.get("snapshot") else "")
                     + (f": {t['said']}" if t.get("kept") and t.get("said") else
                        f": undone, {t.get('why_not')}" if not t.get("kept") else ""))
        if t.get("tests_changed"):
            lines.append("⚠️ It also changed test files (" + ", ".join(t["tests_changed"])
                         + "): check those changes are right, not just easier to pass.")
    if status == "fixed":
        after, before = result["check"], result["before"]
        counts = (f" — {after['passed']} passing, none failing (was {before['failed']} failing)"
                  if after.get("what") == "tests" else "")
        return f"🔧 Fixed {name}: the {after['what']} pass now{counts}.\n" + "\n".join(lines)
    return (f"❌ I couldn't fix {name} in {len(result.get('attempts', []))} tries, so it's back as it was "
            f"(snapshot #{result.get('original_snapshot')}). What failed:\n"
            f"{truncate(result['check'].get('output', ''), 600)}\n" + "\n".join(lines)
            + "\nEach try is kept as a snapshot if you want to look at one.")


async def _quiet(_line: str) -> None:
    return None


def claude_fixer(cancelled: Callable[[], bool] = lambda: False,
                 log: Optional[Callable[[str], Awaitable[None]]] = None) -> Optional[Fixer]:
    """Claude Code makes the fix, when it's installed."""
    from ..autonomy import claude_code

    exe = claude_code.find_claude()
    if exe is None:
        return None

    async def fix(folder: Path, prompt: str, attempt: int) -> str:
        done = await claude_code.run_pass(exe, prompt, Path(folder), log or _quiet, cancelled)
        return done.result or ""

    return fix


def agent_fixer(hub, timeout_s: float = 1500) -> Optional[Fixer]:
    """The Developer agent makes the fix: inside its own permissions, the Guardian watching."""
    if hub is None:
        return None

    async def fix(folder: Path, prompt: str, attempt: int) -> str:
        started = await hub.dispatch(f"In the project folder {folder}: {prompt}", agent="developer", kind="fix")
        record = await hub.wait(started["run_id"], timeout=timeout_s)
        if record.get("status") != "completed":
            raise RuntimeError(record.get("error") or record.get("status") or "it didn't finish")
        return ((record.get("result") or {}).get("text") or "").strip()

    return fix


def best_fixer(hub=None, cancelled: Callable[[], bool] = lambda: False,
               log: Optional[Callable[[str], Awaitable[None]]] = None) -> Optional[Fixer]:
    return claude_fixer(cancelled, log) or agent_fixer(hub)
