"""Workout mode, by voice.

"Jarvis, it's time to work out" starts a workout: it calls the owner on
Discord (they're at the gym with their phone), starts their workout playlist
on the phone's Spotify, and says the first exercise on the Workout checklist.
Then, said in the call or anywhere:

  "did 10 at 50" / "chest press 3 sets of 10 at 50"   logged; ticked off the list;
                                                      compared with last time
  "what's next?"                                      the next exercise, and last time's numbers
  "skip this song" / "pause the music"                the phone's Spotify
  "done working out"                                  a summary of what was done

Spotify is optional: "connect Spotify" walks through setting it up once.
"""
from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_START = re.compile(r"(?:it'?s\s+|its\s+)?time\s+(?:to|for)\s+(?:a\s+|my\s+)?(?:work\s*out|workout|lift|hit\s+the\s+gym|"
                    r"the\s+gym|gym|train(?:ing)?|exercise)"
                    r"|(?:start|begin)\s+(?:my\s+|a\s+|the\s+)?(?:work\s*out|workout|gym\s+session|training|lifting)"
                    r"|(?:work\s*out|workout|gym)\s+time|let'?s\s+(?:work\s*out|lift|train|hit\s+the\s+gym)"
                    r"|i'?m\s+at\s+the\s+gym", re.I)
# "Split my workout into leg day, arm day, chest and back (and add some more)".
_SPLIT = re.compile(r"(?:split|divide|break|separate|organi[sz]e|sort)\s+(?:up\s+)?(?:my\s+|the\s+)?(?:existing\s+|current\s+)?"
                    r"(?:workout|routine|gym\s+routine|exercises|lifts|training)(?:\s+(?:list|plan|routine))?\s+(?:up\s+)?"
                    r"(?:into|in\s+to)\s+(?P<days>.+)", re.I)
# "It's leg day", "start chest day", "today is back day".
_DAY = re.compile(r"(?:it'?s|its|today\s+is|today'?s|start|begin|let'?s\s+do|time\s+for)\s+(?:my\s+|a\s+)?"
                  r"(?P<day>legs?|arms?|chest|back|shoulders?|push|pull|upper(?:\s+body)?|lower(?:\s+body)?|core|abs|"
                  r"glutes?)\s+day", re.I)
_END = re.compile(r"(?:i'?m\s+|i\s+am\s+)?(?:done|finished)\s+(?:working\s+out|lifting|training|at\s+the\s+gym|"
                  r"with\s+(?:my\s+|the\s+)?(?:workout|gym))"
                  r"|(?:end|stop|finish)\s+(?:my\s+|the\s+)?(?:workout|gym\s+session|training)"
                  r"|(?:workout|gym\s+session)\s+(?:is\s+)?(?:done|over|finished)", re.I)
_NEXT = re.compile(r"(?:what'?s|what\s+is)\s+next|next\s+(?:exercise|one|up|machine)|next"
                   r"|what\s+(?:do\s+i\s+do|exercise|should\s+i\s+do)\s+next|moving\s+on", re.I)
_HISTORY = re.compile(r"what\s+did\s+i\s+(?:do|lift|get|hit)\s+(?:last\s+time\s+)?(?:on|for|at)\s+(?:the\s+)?(?P<ex>.+?)"
                      r"(?:\s+last\s+time)?"
                      r"|how\s+did\s+my\s+last\s+workout\s+go|(?:show\s+me|what\s+was|tell\s+me\s+about)\s+my\s+last\s+workout",
                      re.I)
_PLAYLIST = re.compile(r"(?:my\s+)?workout\s+(?:playlist|music)\s+is\s+(?P<name>.+)"
                       r"|use\s+(?P<name2>.+?)\s+(?:as|for)\s+my\s+workout\s+(?:playlist|music)", re.I)
_CONNECT = re.compile(r"(?:connect|set\s+up|link|hook\s+up)\s+(?:my\s+)?spotify(?:\s+account)?", re.I)
_CLIENT_ID = re.compile(r"(?:my\s+)?spotify\s+(?:app\s+)?client\s*id\s+is\s+(?P<id>[A-Za-z0-9]{16,64})", re.I)
_PLAY = re.compile(r"play\s+my\s+workout\s+(?:playlist|music)(?:\s+on\s+spotify)?"
                   r"|play\s+(?:my\s+|the\s+)?(?P<name>.+?)\s+(?:playlist\s+)?on\s+spotify"
                   # "Play my Spotify playlist, called IDK.", "turn on my … playlist" (the owner, 2026-12-20/23)
                   r"|(?:play|put\s+on|turn\s+on|start)\s+(?:my\s+|the\s+)?(?:spotify\s+)?playlist,?\s+(?:called|named|titled)\s+"
                   r"(?P<name2>.+?)(?:\s+on\s+spotify)?"
                   r"|(?:play|put\s+on|turn\s+on|start)\s+my\s+(?P<name3>(?!spotify\b)[\w'&-]+(?:\s+[\w'&-]+){0,4}?)\s+playlist"
                   r"(?:\s+on\s+spotify)?", re.I)
_PROGRESS = re.compile(r"how'?s\s+my\s+(?P<ex>.+?)\s+(?:going|coming\s+along|progressing|looking)"
                       r"|(?:show\s+me\s+|what'?s\s+)?my\s+(?P<ex2>.+?)\s+progress"
                       r"|how\s+(?:am\s+i|have\s+i\s+been)\s+doing\s+(?:on|with)\s+(?:the\s+|my\s+)?(?P<ex3>.+)", re.I)
_COUNT = re.compile(r"how\s+(?:many\s+times|often)\s+(?:did|have)\s+i\s+(?:been\s+to\s+the\s+gym|gone\s+to\s+the\s+gym|"
                    r"work(?:ed)?\s*out|lift(?:ed)?|trained|been\s+working\s+out)(?:\s+.*)?", re.I)
_SKIP = re.compile(r"skip\s+(?:this\s+(?:one|exercise|machine)|(?:the\s+)?(?P<ex>(?!(?:this|the|that)\s+(?:song|track))"
                   r"(?!.*\b(?:song|track|music)\b).+?))(?:\s+(?:today|for\s+now))?", re.I)
_REST = re.compile(r"(?:start\s+(?:a\s+)?)?(?:rest(?:ing)?|break)(?:\s+timer)?(?:\s+for)?\s+(?P<n>\d+)\s*"
                   r"(?P<u>s|secs?|seconds?|m|mins?|minutes?)?"
                   r"|(?:start\s+)?(?:a\s+)?(?P<n2>\d+)\s*(?P<u2>s|secs?|seconds?|m|mins?|minutes?)\s+(?:rest|break)(?:\s+timer)?"
                   r"|(?:start\s+(?:a|the)\s+)?rest(?:\s+timer)?", re.I)


def _seconds(number: Optional[str], unit: Optional[str]) -> int:
    if not number:
        return 90
    value = int(number)
    return value * 60 if (unit or "").lower().startswith("m") or (not unit and value <= 5) else value


_MUSIC = [("next", re.compile(r"skip(?:\s+(?:this|the|that))?(?:\s+(?:song|track))?|next\s+(?:song|track)", re.I)),
          ("previous", re.compile(r"(?:previous|last)\s+(?:song|track)|go\s+back\s+a\s+(?:song|track)", re.I)),
          ("pause", re.compile(r"pause(?:\s+(?:the|my))?(?:\s+(?:music|song|spotify))?|stop\s+the\s+music", re.I)),
          ("resume", re.compile(r"(?:resume|unpause|play)(?:\s+(?:the|my))?\s+(?:music|song|spotify)|resume", re.I))]


def workout_said(message: str, active: bool = False, music: bool = False,
                 spotify: bool = False, dj: bool = False) -> Optional[Tuple[str, Dict[str, Any]]]:
    """(tool, arguments) for a plainly worded workout request, else None.

    `active`: a workout is going on, so "next", "did 12" and "15 reps" mean it.
    `music`: Spotify is connected and the workout's on, so "skip this song" is the phone's.
    `spotify`: Spotify is connected, so "play Yellow by Coldplay" and "what's playing" are its (2.1)."""
    from ...services.workouts import digits, set_said

    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:ok(?:ay)?|alright|so|right)[,\s]+|^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    said = re.sub(r",?\s+(?:please|jarvis)$", "", said, flags=re.I)
    # The address Spotify sent them back to, pasted in (signing in on the phone).
    landing = re.search(r"https?://(?:127\.0\.0\.1|localhost)(?::\d+)?/api/spotify/callback\?\S+", message or "")
    if landing:
        return "connect_spotify", {"landing": landing.group(0)}
    if _START.fullmatch(said):
        return "start_workout", {}
    m = _DAY.fullmatch(said)
    if m:
        return "start_workout", {"day": m.group("day")}
    m = _SPLIT.fullmatch(said)
    if m:
        from ...services.workout_split import days_named, wants_more

        if len(days_named(said)) >= 2:
            return "split_workout", {"days": m.group("days"), "add": wants_more(said)}
    if _END.fullmatch(said):
        return "end_workout", {}
    m = _CLIENT_ID.fullmatch(said)
    if m:
        return "connect_spotify", {"client_id": m.group("id")}
    if _CONNECT.fullmatch(said):
        return "connect_spotify", {}
    m = _PLAYLIST.fullmatch(said)
    if m:
        return "set_workout_playlist", {"playlist": (m.group("name") or m.group("name2") or "").strip()}
    if spotify:
        from .music_tools import music_said

        found = music_said(said, dj=dj)
        if found is not None:
            return found
    m = _PLAY.fullmatch(said)
    if m:
        return "spotify_play", {"playlist": (m.group("name") or m.group("name2") or m.group("name3") or "").strip(" ,'\"“”")}
    m = _HISTORY.fullmatch(said)
    if m:
        return "workout_history", {"exercise": (m.group("ex") or "").strip()}
    if _COUNT.fullmatch(said):
        return "workout_history", {}
    m = _PROGRESS.fullmatch(said)
    if m:
        # Only for an exercise JARVIS knows (checked before it runs): not "how's my savings goal going".
        return "exercise_progress", {"exercise": (m.group("ex") or m.group("ex2") or m.group("ex3") or "").strip()}
    if active and _NEXT.fullmatch(said):
        return "next_exercise", {}
    if music:
        for action, pattern in _MUSIC:
            if pattern.fullmatch(said):
                return "spotify_control", {"action": action}
    if active:
        m = _SKIP.fullmatch(said)
        if m:
            return "skip_exercise", {"exercise": (m.group("ex") or "").strip()}
        m = _REST.fullmatch(digits(said))
        if m:
            return "rest_timer", {"seconds": _seconds(m.group("n") or m.group("n2"), m.group("u") or m.group("u2"))}
    logged = set_said(said)
    if logged is not None and (active or logged["clear"]):
        return "log_set", {k: logged[k] for k in ("exercise", "reps", "weight", "unit", "sets")}
    return None


# The rest timer running now, if any (logging the next set cancels it).
_RESTS: Dict[str, "asyncio.Future"] = {}


def _cancel_rest() -> None:
    running = _RESTS.pop("now", None)
    if running is not None and not running.done():
        running.cancel()


async def _rest_then_say(ctx, seconds: int, exercise: str) -> None:
    await asyncio.sleep(seconds)
    text = "Rest's up." + (f" Next set of {exercise}." if exercise else " Next set.")
    bridge = ctx.get("discord")
    calls = getattr(bridge, "calls", None) if bridge is not None else None
    if calls is not None and getattr(calls, "active", False):
        try:
            if await calls.speak(text):
                return
        except Exception:
            pass
    notifications = ctx.get("notifications")
    if notifications is not None:
        await notifications.create("Rest's up", text, "high", source="workout")


def register(registry: ToolRegistry) -> None:
    from ...integrations.spotify import DASHBOARD, NoSuchPlaylist, SpotifyError
    from ...services.workouts import describe_set, suggestion

    def services(ctx):
        return ctx.get("workouts"), ctx.get("spotify")

    async def _up_next(workouts, exercise: str, session_id: str) -> str:
        """"**Chest Press** (last time 10 at 50 lb: try 55 lb today)."""
        last = await workouts.last_time(exercise, session_id)
        if last is None:
            return f"**{exercise}**."
        aim = suggestion(last)
        return f"**{exercise}** (last time {describe_set(last)}{': ' + aim if aim else ''})."

    async def _goal_update(ctx, exercise: str, weight: float, unit: str) -> str:
        """A new best on a lift with a goal about it ("bench 100 pounds by March") moves the goal."""
        goals = ctx.get("life_goals")
        if goals is None:
            return ""
        try:
            goal = await goals.find(exercise)
        except Exception:
            return ""
        words = [w for w in re.findall(r"[a-z]+", exercise.lower()) if len(w) > 2]
        if (not goal or goal.get("target_value") is None or goal.get("status") != "active"
                or not words or not all(w.rstrip("s") in goal["title"].lower() for w in words)):
            return ""
        try:
            after = await goals.check_in(goal["id"], f"I'm at {weight:g} {unit}")
        except Exception:
            return ""
        return f" 🎯 {goal['title']}: {after.get('percent', 0)}% there."

    async def _music_line(ctx) -> str:
        spotify = ctx.get("spotify")
        if spotify is None:
            return ""
        if not await spotify.connected():
            return "🎵 Spotify isn't connected yet; say “connect Spotify” so your playlist starts too."
        try:
            played = await spotify.play_playlist((await spotify.config()).get("playlist", ""))
        except SpotifyError as exc:
            return f"🎵 {exc}"
        except Exception as exc:
            return f"🎵 Spotify didn't start: {type(exc).__name__}."
        return f"🎵 Playing **{played['playlist']}** on {played['device'] or 'your phone'}."

    async def _call_line(ctx, first: str) -> str:
        bridge, permissions = ctx.get("discord"), ctx.get("permissions")
        if bridge is None or getattr(bridge, "calls", None) is None:
            return ""
        if permissions is not None and not permissions.allowed("discord.chat"):
            return "📞 Discord is switched off in Permissions, so I'm not calling."
        if getattr(bridge.calls, "active", False):
            return "📞 We're already on a call."
        greet = ("Workout time. " + (f"First up, {first}. " if first else "")
                 + "Tell me what you did after each set, like ten at fifty.")
        try:
            return "📞 " + await bridge.calls.call(say=greet)
        except RuntimeError as exc:
            return f"📞 {exc}"

    async def _todays_list(ctx, workouts, day: str = "") -> Tuple[str, str]:
        """(the list to work through, a line saying which and why). With the workout
        split into days, the day named -- or the next one in turn after last time."""
        lists, store = ctx.get("checklists"), ctx.get("settings_store")
        split = (await store.get("workout_split", {}) or {}) if store is not None else {}
        titles = {c["title"] for c in (await lists.all() if lists is not None else [])}
        days = [d for d in split.get("days") or [] if d in titles]
        if day and lists is not None:
            named = day.strip()
            found = await lists.find(named if re.search(r"\bday\b", named, re.I) else f"{named} day")
            if found is not None:
                return found["title"], ""
            return "Workout", f"(There's no {named.title()} Day list, so it's your Workout list.)"
        if not days:
            return "Workout", ""
        last = await workouts.db.fetch_one(
            "SELECT checklist FROM workout_sessions WHERE checklist IN (%s) ORDER BY started_at DESC LIMIT 1"
            % ",".join("?" * len(days)), tuple(days))
        if last is None:
            return days[0], f"Today: **{days[0]}**. (Say “it's {days[-1].lower()}” to do another.)"
        upcoming = days[(days.index(last["checklist"]) + 1) % len(days)]
        return upcoming, (f"Today: **{upcoming}** — {last['checklist']} was last time. "
                          f"(Say “it's {days[0].lower()}” to do another.)")

    @registry.add(
        "start_workout",
        "Start a workout: 'it's time to work out', 'start my workout', 'it's leg day'. Calls the owner on "
        "Discord, starts their workout playlist on their phone's Spotify, and says the first exercise. With "
        "the workout split into days, works through the day named, or the next one in turn.",
        {"type": "object", "properties": {
            "day": {"type": "string", "description": "The day named, like 'leg' or 'chest day'; empty for the next in turn"},
        }},
        category="workout gym lift train exercise start time to work out leg arm chest back day",
    )
    async def start_workout(ctx, day: str = ""):
        workouts, _ = services(ctx)
        if workouts is None:
            return fail("Workouts aren't available here.")
        running = await workouts.current()
        resuming = running is not None
        checklist, which = await _todays_list(ctx, workouts, day)
        if running is not None and day and checklist != (running.get("checklist") or "Workout"):
            await workouts.switch(running["id"], checklist)       # "actually, it's chest day"
            which = which or f"Switched to **{checklist}**."
        session = await workouts.start(checklist)
        first = workouts.in_hand(session["id"]) or await workouts.next_for(session)
        if first:
            workouts.choose(session["id"], first)
        lines = ([which] if which else []) + [
            ("💪 Let's go. First up: " + await _up_next(workouts, first, session["id"])) if first
            else "💪 Workout started. Tell me what you did, like “chest press 10 at 50”."]
        if not resuming:
            # Not reset this morning (not a gym day?): say so rather than start half way down.
            title = session.get("checklist") or "Workout"
            listed = await workouts._checklist(title)
            stale = [i for i in (listed or {}).get("items", []) if i["done"]]
            if stale:
                lines.append(f"({len(stale)} on your {title} list are still ticked from before: say “reset my "
                             f"{title.lower()} list” to start it fresh.)")
        lines += [line for line in (await _music_line(ctx), await _call_line(ctx, first or "")) if line]
        lines.append("Log sets like “10 at 50”, ask “what's next?”, and say “done working out” at the end.")
        return ok({"session": session["id"], "first": first}, "\n".join(lines))

    @registry.add(
        "log_set",
        "Log a set during a workout: 'did 10 at 50', 'chest press 3 sets of 10 at 50 pounds', 'did 12 pull ups'. "
        "Ticks the exercise off the Workout list and compares it with last time.",
        {"type": "object", "properties": {
            "exercise": {"type": "string", "description": "Empty for the exercise in hand"},
            "reps": {"type": "integer"}, "weight": {"type": "number"},
            "unit": {"type": "string", "enum": ["", "lb", "kg"]}, "sets": {"type": "integer"},
        }},
        category="workout log set reps weight lift did pounds kg gym",
    )
    async def log_set(ctx, exercise: str = "", reps: Optional[int] = None, weight: Optional[float] = None,
                      unit: str = "", sets: int = 1):
        workouts, _ = services(ctx)
        if workouts is None:
            return fail("Workouts aren't available here.")
        if reps is None and weight is None:
            return fail("How many, and at what weight? Like “10 at 50”.")
        try:
            done = await workouts.log(exercise, reps, weight, unit, sets or 1)
        except ValueError as exc:
            return fail(str(exc))
        _cancel_rest()                                   # back at it before the timer: no "rest's up"
        row, previous = done["set"], done["previous"]
        text = f"✅ {row['exercise']}: {describe_set(row)}."
        best = await workouts.best_before(row["exercise"], row["id"]) if row.get("weight") is not None else None
        if best is not None and float(row["weight"]) > float(best["weight"]):
            text += f" 🏆 New best on {row['exercise']}, up from {describe_set({**best, 'sets': 1})}!"
            text += await _goal_update(ctx, row["exercise"], float(row["weight"]), row.get("unit") or "lb")
        elif previous is not None and previous.get("weight") is not None and row.get("weight") is not None:
            change = round(float(row["weight"]) - float(previous["weight"]), 1)
            if change > 0:
                text += f" That's {change:g} more than last time ({describe_set(previous)}). 💪"
            elif change < 0:
                text += f" Last time you did {describe_set(previous)}."
            else:
                text += " Same weight as last time."
        elif previous is not None:
            text += f" Last time: {describe_set(previous)}."
        if done["ticked"]:
            following = await workouts.next_for(done["session"])
            text += (f" Next on the list: {following} (say “next” when you move on)." if following
                     else " That's everything on the list. Say “done working out” to finish.")
        return ok(done, text)

    @registry.add(
        "next_exercise",
        "During a workout, move on to the next exercise on the Workout list: 'what's next?', 'next exercise'.",
        {"type": "object", "properties": {}},
        category="workout next exercise gym",
    )
    async def next_exercise(ctx):
        workouts, _ = services(ctx)
        if workouts is None:
            return fail("Workouts aren't available here.")
        session = await workouts.current()
        if session is None:
            return fail("There's no workout going. Say “it's time to work out” to start one.")
        following = await workouts.next_for(session)
        if not following:
            return ok({}, "That's everything on the list. 🎉 Say “done working out” to finish.")
        workouts.choose(session["id"], following)
        return ok({"exercise": following}, "Next up: " + await _up_next(workouts, following, session["id"]))

    @registry.add(
        "skip_exercise",
        "During a workout, skip an exercise for today without ticking it: 'skip leg curl', 'skip this one'.",
        {"type": "object", "properties": {"exercise": {"type": "string", "description": "Empty for the one in hand"}}},
        category="workout skip exercise gym today",
    )
    async def skip_exercise(ctx, exercise: str = ""):
        workouts, _ = services(ctx)
        if workouts is None:
            return fail("Workouts aren't available here.")
        session = await workouts.current()
        if session is None:
            return fail("There's no workout going.")
        name = await workouts.canonical(exercise) if exercise else workouts.in_hand(session["id"])
        if not name:
            return fail("Which exercise should I skip?")
        workouts.skip(session["id"], name)
        if workouts.in_hand(session["id"]) == name:
            workouts.choose(session["id"], "")
        following = await workouts.next_for(session)
        if following:
            workouts.choose(session["id"], following)
        return ok({"skipped": name}, f"Skipping {name} today."
                  + (" Next up: " + await _up_next(workouts, following, session["id"]) if following
                     else " That's the rest of the list done."))

    @registry.add(
        "rest_timer",
        "Time a rest between sets: 'rest 90 seconds', 'start a 2 minute rest'. Says “rest's up” on the call "
        "(or as a notification).",
        {"type": "object", "properties": {"seconds": {"type": "integer"}}, "required": ["seconds"]},
        category="workout rest timer seconds minutes between sets gym",
    )
    async def rest_timer(ctx, seconds: int):
        workouts, _ = services(ctx)
        seconds = max(10, min(int(seconds or 90), 900))
        session = await workouts.current() if workouts is not None else None
        exercise = workouts.in_hand(session["id"]) if session else ""
        _cancel_rest()
        _RESTS["now"] = asyncio.ensure_future(_rest_then_say(ctx, seconds, exercise))
        shown = f"{seconds // 60} min{'' if seconds % 60 == 0 else f' {seconds % 60} s'}" if seconds >= 60 else f"{seconds} s"
        return ok({"seconds": seconds}, f"⏱️ Resting {shown}. I'll tell you when it's up.")

    @registry.add(
        "exercise_progress",
        "How an exercise has gone over time: 'how's my chest press going?', 'show my bench press progress'.",
        {"type": "object", "properties": {"exercise": {"type": "string"}}, "required": ["exercise"]},
        category="workout progress exercise trend over time lift gym",
    )
    async def exercise_progress(ctx, exercise: str):
        workouts, _ = services(ctx)
        if workouts is None:
            return fail("Workouts aren't available here.")
        name = await workouts.canonical(exercise)
        rows = await workouts.progress(name)
        if not rows:
            return ok({}, f"I haven't logged any {name} yet.")
        lines = [f"**{name}**, best set each time:"]
        lines += [f"- {r['created_at'][:10]}: {describe_set({**r, 'sets': 1})}" for r in rows]
        weights = [r["weight"] for r in rows if r.get("weight") is not None]
        if len(weights) >= 2:
            change = weights[-1] - weights[0]
            unit = rows[-1].get("unit") or "lb"
            if change > 0:
                lines.append(f"Up {change:g} {unit} over {len(rows)} workouts.")
            elif change < 0:
                lines.append(f"Down {-change:g} {unit} over {len(rows)} workouts.")
            else:
                lines.append(f"Level over {len(rows)} workouts.")
        return ok({"sets": rows}, "\n".join(lines))

    @registry.add(
        "split_workout",
        "Split the workout list into days: 'split my workout into leg day, arm day, chest and back', "
        "'...into push, pull and legs'. Each exercise goes on the day for its muscle group; with 'add some "
        "more', a few standard exercises are added to each day. The original list is kept, and the days "
        "get the same morning reset.",
        {"type": "object", "properties": {
            "days": {"type": "string", "description": "The days, in the owner's words: 'leg day, arm day, chest and back'"},
            "add": {"type": "integer", "description": "New exercises to add to each day (0 for none, 2 for 'some')"},
            "source": {"type": "string", "description": "The list to split; empty for the workout list"},
        }, "required": ["days"]},
        category="workout split days leg arm chest back push pull legs routine gym checklist separate",
    )
    async def split_workout(ctx, days: str, add: int = 0, source: str = ""):
        from ...services.workout_split import day_key, days_named, plan_split, same_exercise

        lists = ctx.get("checklists")
        if lists is None:
            return fail("Checklists aren't available here.")
        titles = days_named(days if re.search(r"\binto\b", days or "", re.I) else f"into {days}")
        if len(titles) < 2:
            return fail("Which days? Like “split my workout into leg day, arm day, chest and back”, or "
                        "“…into push, pull and legs”.")
        everything = await lists.all()
        found = await lists.find(source) if source else None
        found = found or next((c for c in everything if "workout" in c["title"].lower()), None)
        if found is None:
            return fail("I couldn't find a workout list to split. Make one first, like “make a workout list: "
                        "squats, bench press, rows”.")
        original = await lists.get(found["id"])
        exercises = [item["text"] for item in original["items"]]
        if not exercises:
            return fail(f"**{original['title']}** is empty, so there's nothing to split yet.")
        plan = plan_split(exercises, titles, max(0, min(int(add or 0), 5)))
        lines = [f"Split **{original['title']}** into {len(titles)} days:"]
        for title in titles:
            wanted = plan["days"][title] + plan["added"][title]
            existing = next((c for c in everything if c["title"].lower() == title.lower()), None)
            if existing is not None:
                current = await lists.get(existing["id"])
                missing = [w for w in wanted if not any(same_exercise(w, i["text"]) for i in current["items"])]
                if missing:
                    await lists.add(existing["id"], missing)
            else:
                await lists.create(title, wanted)
            lines.append(f"- **{title}**: " + (", ".join(plan["days"][title]) or "nothing from your list")
                         + (f" + new: {', '.join(plan['added'][title])}" if plan["added"][title] else ""))
        if plan["notes"]:
            lines.append("Placed by judgement: " + "; ".join(plan["notes"]) + ".")
        # The same mornings as the list they came from.
        scheduler = ctx.get("scheduler")
        if scheduler is not None:
            schedules = await scheduler.list()
            reset = next((s for s in schedules if s.get("name") == f"Checklist reset: {original['title']}"), None)
            if reset is not None and reset.get("cron"):
                for title in titles:
                    for old in [s for s in schedules if s.get("name") == f"Checklist reset: {title}"]:
                        await scheduler.delete(old["id"])
                    await scheduler.create(
                        name=f"Checklist reset: {title}", kind="cron", cron=reset["cron"],
                        action={"kind": "run_tool", "tool": "reset_checklist",
                                "arguments": {"checklist": title, "mode": "uncheck"}})
                lines.append(f"Each day unticks itself on the same mornings as {original['title']}.")
        store = ctx.get("settings_store")
        if store is not None:
            await store.set("workout_split", {"days": titles, "source": original["title"]})
        lines.append(f"Your **{original['title']}** list is still there; say “delete my "
                     f"{original['title'].lower()} list” if you don't need it any more.")
        lines.append(f"Say “it's {day_key(titles[0])} day” to start one, or “it's time to work out” and I'll "
                     "pick the next day in turn.")
        return ok({"days": titles, "plan": plan, "source": original["title"]}, "\n".join(lines))

    @registry.add(
        "end_workout",
        "Finish the workout and sum it up: 'done working out', 'end my workout'.",
        {"type": "object", "properties": {}},
        category="workout end finish done gym summary",
    )
    async def end_workout(ctx):
        workouts, _ = services(ctx)
        if workouts is None:
            return fail("Workouts aren't available here.")
        summary = await workouts.end()
        if summary is None:
            return ok({}, "There's no workout going.")
        return ok(summary, _summary_text("🏁 Workout done", summary))

    @registry.add(
        "workout_history",
        "What was done in past workouts: 'what did I do on chest press last time?', 'how did my last workout go?'.",
        {"type": "object", "properties": {"exercise": {"type": "string"}}},
        category="workout history last time progress gym lifted",
    )
    async def workout_history(ctx, exercise: str = ""):
        workouts, _ = services(ctx)
        if workouts is None:
            return fail("Workouts aren't available here.")
        if exercise:
            name = await workouts.canonical(exercise)
            last = await workouts.last_time(name, "")
            if last is None:
                return ok({}, f"I haven't logged any {name} yet.")
            return ok(last, f"Last time on {name} ({last['created_at'][:10]}): best set {describe_set(last)}.")
        summary = await workouts.last_session()
        if summary is None:
            return ok({}, "I haven't logged a workout yet. Say “it's time to work out” to start one.")
        week, month = await workouts.count_since(7), await workouts.count_since(30)
        counts = f"\n{week} workout(s) in the last 7 days, {month} in the last 30."
        return ok({**summary, "week": week, "month": month},
                  _summary_text("Your last workout (" + summary["session"]["started_at"][:10] + ")", summary) + counts)

    def _summary_text(title: str, summary: Dict[str, Any]) -> str:
        sets = summary["sets"]
        if not sets:
            return f"{title}: nothing was logged."
        by: Dict[str, list] = {}
        for row in sets:
            by.setdefault(row["exercise"], []).append(row)
        total = sum(int(r.get("sets") or 1) for r in sets)
        lines = [f"{title}: {summary['minutes']} minutes, {len(by)} exercise(s), {total} set(s)."]
        for name, rows in by.items():
            best = max(rows, key=lambda r: ((r["weight"] or 0), (r["reps"] or 0)))
            count = sum(int(r.get("sets") or 1) for r in rows)
            lines.append(f"- {name}: {count} set(s), best {describe_set({**best, 'sets': 1})}")
        return "\n".join(lines)

    # -- Spotify ---------------------------------------------------------------------
    @registry.add(
        "connect_spotify",
        "Set up Spotify so JARVIS can play the workout playlist on the owner's phone: 'connect Spotify', "
        "'my Spotify client id is …', or the address of the page Spotify sent them back to.",
        {"type": "object", "properties": {"client_id": {"type": "string"},
                                          "landing": {"type": "string",
                                                      "description": "The pasted address Spotify sent them back to"}}},
        category="spotify connect setup music playlist sign in",
    )
    async def connect_spotify(ctx, client_id: str = "", landing: str = ""):
        from ...integrations.spotify import from_landing_page

        _, spotify = services(ctx)
        if spotify is None:
            return fail("Spotify isn't available here.")
        if landing:
            got = from_landing_page(landing)
            if got["error"]:
                return fail(f"Spotify said “{got['error']}”, so nothing was connected. Say “connect Spotify” "
                            f"for a fresh link.")
            try:
                await spotify.finish(got["code"], got["state"])
            except SpotifyError as exc:
                return fail(str(exc))
            return ok({"connected": True}, "✅ Spotify is connected. Say “play my workout playlist” to check it "
                                           "(with Spotify open on your phone).")
        try:
            if client_id:
                await spotify.set_client_id(client_id)
            if not (await spotify.config()).get("client_id"):
                return ok({}, "To connect Spotify (once):\n"
                              f"1. Go to {DASHBOARD}, sign in, and **Create app** (any name). Tick **Web API**, and add "
                              f"this Redirect URI: `{spotify.redirect_uri}`\n"
                              "2. Copy the app's **Client ID** and tell me: “my Spotify client id is …”.\n"
                              "It's free; playing music from JARVIS needs Spotify Premium.",
                          links=[{"label": "Open the Spotify dashboard", "url": DASHBOARD}])
            link = await spotify.sign_in_link()
        except Exception as exc:
            return fail(str(exc))
        return ok({"link": link}, f"Last step: open this and allow JARVIS (you sign in, not me):\n\n"
                                  f"{link}\n\n"
                                  "- **On this PC:** that's it, the page will say Spotify is connected.\n"
                                  "- **On your phone:** after you allow it, the last page won't load (it's looking "
                                  "for this PC). That's expected: copy that page's address and paste it here, and "
                                  "I'll finish.\nThe link is good for 30 minutes.",
                  # A button to tap, on the phone especially: made here, from Spotify's own address.
                  links=[{"label": "Sign in to Spotify", "url": link}])

    @registry.add(
        "set_workout_playlist",
        "Choose the Spotify playlist workouts start: 'my workout playlist is Gym Hype'.",
        {"type": "object", "properties": {"playlist": {"type": "string"}}, "required": ["playlist"]},
        category="spotify workout playlist music gym choose",
    )
    async def set_workout_playlist(ctx, playlist: str):
        _, spotify = services(ctx)
        if spotify is None:
            return fail("Spotify isn't available here.")
        if await spotify.connected():
            try:
                found = await spotify.find_playlist(playlist)
            except SpotifyError as exc:
                return fail(str(exc))
            if found is None:
                return fail(f"I couldn't find a playlist called “{playlist}” in your Spotify.")
            playlist = found["name"]
        config = await spotify.config()
        config["playlist"] = playlist
        await spotify.store.set("spotify", config)
        return ok({"playlist": playlist}, f"Workouts will start **{playlist}**.")

    @registry.add(
        "spotify_play",
        "Play a Spotify playlist on the owner's phone: 'play my workout playlist', 'play Chill Mix on Spotify'.",
        {"type": "object", "properties": {"playlist": {"type": "string"}}},
        permission="media.control",
        category="spotify play playlist music phone song",
    )
    async def spotify_play(ctx, playlist: str = ""):
        _, spotify = services(ctx)
        if spotify is None:
            return fail("Spotify isn't available here.")
        try:
            played = await spotify.play_playlist(playlist or (await spotify.config()).get("playlist", ""))
        except NoSuchPlaylist as exc:
            if not playlist.strip():
                return fail(str(exc))
            # "Play Bohemian Rhapsody on Spotify": not one of their playlists, so a song, artist or album (2.1).
            try:
                found = await spotify.play_named(playlist)
            except SpotifyError:
                return fail(str(exc))
            by = f" by {found['by']}" if found.get("by") and found["kind"] != "artist" else ""
            return ok(found, f"🎵 None of your playlists is called that, so I'm playing **{found['name']}**{by} "
                             f"on {found['device'] or 'Spotify'}.")
        except SpotifyError as exc:
            return fail(str(exc))
        songs = played.get("songs")
        count = f" ({songs} song{'' if songs == 1 else 's'})" if isinstance(songs, int) else ""
        return ok(played, f"🎵 Playing **{played['playlist']}**{count} on {played['device'] or 'your phone'}.")

    @registry.add(
        "spotify_control",
        "Skip, go back, pause or resume Spotify on the owner's phone (during a workout): 'skip this song'.",
        {"type": "object", "properties": {"action": {"type": "string", "enum": ["next", "previous", "pause", "resume"]}},
         "required": ["action"]},
        permission="media.control",
        category="spotify skip next song pause resume music phone",
    )
    async def spotify_control(ctx, action: str):
        _, spotify = services(ctx)
        if spotify is None:
            return fail("Spotify isn't available here.")
        try:
            return ok({"action": action}, await spotify.control(action))
        except SpotifyError as exc:
            return fail(str(exc))
