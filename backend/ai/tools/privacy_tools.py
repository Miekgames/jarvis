"""The security check-up, the permission report and what JARVIS keeps, by saying it.

"run a security check", "permission report", "who can do what", "what data do you keep",
"keep my chats for a year", "turn on tidying", "remove the keys from my chats", "seal the keys in .env".

Anything that removes records asks first and, from a phone, needs that device's "delete files"
switch. Sealing keys changes .env, so it is only done at the PC.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from .registry import ToolRegistry, fail, ok

_ICON = {"bad": "⛔", "warn": "⚠️", "unknown": "❔", "info": "ℹ️", "ok": "✅"}
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
            "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "eighteen": 18, "thirty": 30, "ninety": 90}
_UNITS = {"day": 1, "week": 7, "month": 30, "year": 365}

_CHECKUP = re.compile(
    r"(?:run|do|start|give\s+me)\s+(?:a\s+|the\s+|my\s+|your\s+)?security\s+(?:check(?:\s*-?\s*up)?|scan|audit|review)"
    r"|security\s+check(?:\s*-?\s*up)?|check\s+(?:my|your|jarvis'?s?)\s+security"
    r"|how\s+secure\s+(?:am\s+i|are\s+you|is\s+(?:jarvis|everything|my\s+(?:pc|setup|data)))"
    r"|(?:is|are)\s+(?:jarvis|you|everything|my\s+data)\s+(?:secure|safe)", re.I)
_REPORT = re.compile(
    r"(?:show\s+(?:me\s+)?|give\s+me\s+|make\s+|run\s+|open\s+)?(?:a\s+|the\s+|my\s+)?permissions?\s+(?:audit\s+)?report"
    r"|who\s+(?:can|may)\s+do\s+what|what\s+(?:can|may)\s+(?:each\s+of\s+)?(?:my\s+)?(?:devices?|agents?)\s+do"
    r"|(?:show\s+(?:me\s+)?)?(?:a\s+|the\s+|my\s+)?permissions?\s+audit", re.I)
_SAVE_REPORT = re.compile(
    r"save\s+(?:a\s+copy\s+of\s+)?(?:the\s+|a\s+|my\s+)?permissions?\s+(?:audit\s+)?report"
    r"(?:\s+(?:as\s+a\s+file|to\s+(?:my\s+)?documents))?", re.I)
_KEPT = re.compile(
    r"what\s+(?:data|records|information|stuff)\s+do\s+you\s+(?:keep|store)"
    r"|how\s+long\s+do\s+you\s+keep\s+(?:my\s+|your\s+|the\s+)?(?:data|things|records|stuff|chats|logs|history)"
    r"|(?:show\s+(?:me\s+)?)?(?:my\s+|the\s+)?data\s+retention(?:\s+settings)?|what\s+does\s+jarvis\s+keep", re.I)
_LIMIT = re.compile(r"keep\s+(?P<what>.+?)\s+(?P<how>for\s+.+|forever|for\s*ever|always|indefinitely)", re.I)
_TIDY = re.compile(
    r"(?:turn|switch)\s+(?P<a>on|off)\s+(?:the\s+)?(?:data\s+|record\s+|automatic\s+)?tidying"
    r"|(?:turn|switch)\s+(?:the\s+)?(?:data\s+|record\s+|automatic\s+)?tidying\s+(?P<b>on|off)"
    r"|(?P<now>tidy\s+(?:up\s+)?(?:the\s+|your\s+|my\s+)?old\s+records)", re.I)
_CLEAR = re.compile(
    r"(?:remove|delete|clear|scrub|wipe)\s+(?:the\s+|any\s+|all\s+)?(?:api\s+)?(?:keys|passwords|tokens|secrets)"
    r"\s+(?:from|in)\s+(?:my\s+|the\s+|our\s+|past\s+)?(?:chats?|conversations?|chat\s+history|messages)", re.I)
_SEAL = re.compile(r"seal\s+(?:the\s+|my\s+)?(?:keys|secrets|passwords|tokens)(?:\s+in\s+(?:the\s+)?\.?env(?:\s+file)?)?"
                   r"|seal\s+(?:the\s+|my\s+)?\.?env(?:\s+file)?", re.I)


_SIGN_OUT = re.compile(
    r"(?:sign|log)\s+(?:me\s+|everyone\s+|every\s?one\s+|every\s+(?:browser|device)\s+)?out\s+"
    r"(?:of\s+jarvis\s+)?(?:everywhere|on\s+every\s+(?:browser|device)|of\s+every\s+(?:browser|session))"
    r"|(?:sign|log)\s+out\s+(?:all|every)\s+(?:browsers?|sessions?)"
    r"|(?:end|revoke|kill|close)\s+(?:all|every)\s+(?:(?:my|the)\s+)?(?:browser\s+)?(?:sessions?|sign[- ]?ins?|logins?)",
    re.I)


def days_said(text: str) -> Optional[int]:
    """'30 days' -> 30, 'a year' -> 365, 'six months' -> 180, 'forever' -> 0; None if it isn't a length."""
    words = " ".join((text or "").lower().replace("-", " ").split())
    words = re.sub(r"^for\s+", "", words)
    if re.fullmatch(r"(?:for\s*)?ever|forever|always|indefinitely|good|as\s+long\s+as\s+possible", words):
        return 0
    m = re.fullmatch(r"(?:the\s+)?(?:last\s+|past\s+)?(\d{1,4}|[a-z]+)\s+(day|week|month|year)s?", words)
    if m is None:
        m2 = re.fullmatch(r"(?:a\s+)?(day|week|month|year)", words)
        return _UNITS[m2.group(1)] if m2 else None
    count = int(m.group(1)) if m.group(1).isdigit() else _NUMBERS.get(m.group(1))
    if not count:
        return None
    return count * _UNITS[m.group(2)]


_CODE_SHAPE = re.compile(r"(?<![\w-])[0-9A-Za-z]{5}-[0-9A-Za-z]{5}-[0-9A-Za-z]{5}-[0-9A-Za-z]{5}(?![\w-])")
_RECOVERY = r"(?:a\s+|my\s+|the\s+|a\s+new\s+|another\s+)?recovery\s+(?:code|key)"
_MAKE_CODE = re.compile(rf"(?:make|create|give\s+me|set\s+up|get|generate|show\s+me\s+how\s+to\s+make)\s+(?:me\s+)?"
                        rf"{_RECOVERY}|new\s+recovery\s+code", re.I)
_USE_CODE = re.compile(rf"(?:use|enter|type\s+in|put\s+in)\s+{_RECOVERY}|i\s+(?:have|got)\s+{_RECOVERY}"
                       r"|(?:get|bring)\s+(?:back\s+)?my\s+(?:data|conversations|chats|memories|notes)\s+back"
                       rf"(?:\s+with\s+{_RECOVERY})?|unlock\s+my\s+(?:data|conversations|memories|notes)"
                       rf"(?:\s+with\s+{_RECOVERY})?|restore\s+(?:my\s+)?(?:data|conversations)\s+with\s+{_RECOVERY}", re.I)
_CODE_STATUS = re.compile(rf"(?:do\s+i\s+have|have\s+i\s+made|is\s+there)\s+{_RECOVERY}"
                          rf"|what'?s\s+(?:a|my)\s+recovery\s+code(?:\s+for)?", re.I)


def recovery_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"make a recovery code", "use my recovery code" -- and a code typed into the chat, which is pointed to
    the right place instead (the code itself is never passed on)."""
    if _CODE_SHAPE.search(message or "") and re.search(r"recovery|code|unlock", message or "", re.I):
        return "recovery_code", {"action": "use", "typed": True}
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|i\s+want\s+to\s+|i'?d\s+like\s+to\s+)", "", said, flags=re.I)
    if not re.search(r"recovery|back|unlock", said, re.I):
        return None
    if _MAKE_CODE.fullmatch(said):
        return "recovery_code", {"action": "make"}
    if _USE_CODE.fullmatch(said):
        return "recovery_code", {"action": "use"}
    if _CODE_STATUS.fullmatch(said):
        return "recovery_code", {"action": "status"}
    return None


def privacy_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    from ...security.retention import kind_called

    found = recovery_said(message)
    if found is not None:
        return found
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+)", "", said, flags=re.I)
    if _SAVE_REPORT.fullmatch(said):
        return "permission_report", {"save": True}
    if _CHECKUP.fullmatch(said):
        return "security_checkup", {}
    if _REPORT.fullmatch(said):
        return "permission_report", {}
    if _KEPT.fullmatch(said):
        return "data_kept", {}
    tidy = _TIDY.fullmatch(said)
    if tidy:
        return "data_tidying", {"on": bool(tidy.group("now")) or (tidy.group("a") or tidy.group("b")).lower() == "on"}
    if _CLEAR.fullmatch(said):
        return "clear_chat_secrets", {}
    if _SEAL.fullmatch(said):
        return "seal_env_secrets", {}
    if _SIGN_OUT.fullmatch(said):
        return "sign_out_everywhere", {}
    limit = _LIMIT.fullmatch(said)
    if limit:
        kind = kind_called(limit.group("what"))
        days = days_said(limit.group("how"))
        if kind is not None and days is not None:
            return "set_data_limit", {"what": kind.key, "days": days}
    return None


# ----------------------------------------------------------------------
def checkup_text(result: Dict[str, Any]) -> str:
    from ...security.checkup import ORDER

    checks = sorted(result.get("checks") or [], key=lambda c: ORDER.get(c["status"], 9))
    lines = [f"🛡️ **Security check-up: {result.get('summary', '')}.**"]
    fine = []
    for c in checks:
        if c["status"] == "ok":
            fine.append(c["title"])
            continue
        line = f"- {_ICON.get(c['status'], '•')} **{c['title']}**: {c['detail']}"
        if c.get("fix") and c["status"] in ("bad", "warn"):
            line += f" {c['fix']}"
        lines.append(line)
    if fine:
        lines.append("- ✅ Fine: " + ", ".join(fine) + ".")
    if any(c.get("action") for c in checks):
        lines.append("\nThe Security Center has buttons for the fixes.")
    return "\n".join(lines)


def kept_text(view: Dict[str, Any]) -> str:
    lines = [("🧹 Tidying is **on**: past their limits, JARVIS's own records are removed each day, after the "
              "backup." if view["on"] else "🧹 Tidying is **off**: JARVIS keeps all its records for ever.")
             + (f" {view['would_remove']} are past their limits." if not view["on"] and view["would_remove"] else "")]
    for k in view["kinds"]:
        past = f", {k['past_limit']} past it" if k["past_limit"] else ""
        lines.append(f"- {k['label']}: {k['said']} ({k['rows']} now{past})")
    lines.append("Kept for a fixed time: " + "; ".join(f"{f['label'][:1].lower()}{f['label'][1:]}, {f['said']}"
                                                   for f in view.get("fixed") or []) + ".")
    if not view["on"]:
        lines.append("Say “turn on tidying” to have old records removed (it asks first), or “keep the activity "
                     "log for 30 days” to change a limit.")
    return "\n".join(lines)


async def _device_may_delete(ctx) -> Optional[Any]:
    """From a phone or Discord, removing records needs that device's "delete files" switch."""
    from ...security import context as security_context
    from ...security import device_permissions as dp

    device = security_context.device_key()
    if device is None:
        return None
    store = ctx.get("settings_store")
    stored = (await store.get(dp.SETTING, {}) or {}) if store is not None else {}
    if dp.allowed_for(stored, device).get("delete"):
        return None
    origin = security_context.origin()
    name = ((origin.get("authorized") or {}).get("name")
            or {"discord": "Discord", "unpaired": "a device that isn't paired"}.get(device) or "that device")
    return fail(dp.refusal(dp.BY_KEY["delete"], name))


def let_back_in(settings) -> str:
    """Who gets in again without the password after a sign-out, as the settings have it."""
    if settings is None or getattr(settings, "AUTH_MODE", "local") != "local":
        return ""
    if getattr(settings, "TRUST_TAILNET", False):
        return "This PC and your own Tailscale devices are let straight back in without the password (your setting)."
    return "This PC is let straight back in without the password."


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "recovery_code",
        "The recovery code for JARVIS's encrypted data (conversations, memories, notes): whether there is one, "
        "making one, or using one after Windows was reset. The code is only ever shown and typed on the Security "
        "screen at the PC -- never in the chat -- so this opens that screen and says what to do there.",
        {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["status", "make", "use"]},
        }},
        permission="system.info",
        category="security recovery code encryption reset windows data back",
    )
    async def recovery_code(ctx, action: str = "status", typed: bool = False):
        from ...core.events import bus
        from ...security import vault

        store = ctx.get("settings_store")
        if store is None:
            return fail("JARVIS's settings aren't available.")
        status = await vault.recovery_status(store)
        bus.publish("ui.open_panel", {"panel": "security"}, source="ui")
        where = "Security → Recovery code (I've opened it), at the PC itself"
        if typed:
            return ok(status, "Please don't type the recovery code in the chat -- chats are kept. Enter it under "
                              f"{where}, where it's used and never kept. To take this message out of the chat, "
                              "say “clear keys from my chats”.")
        if status["locked"]:
            if not status["recoverable"]:
                return ok(status, "This Windows account can't open your conversations, memories and notes (usually "
                                  "after Windows was reset), and no recovery code was made for them, so they can't "
                                  "be read here.")
            return ok(status, f"Your conversations, memories and notes are locked on this Windows account. Enter your "
                              f"recovery code under {where} to get them back.")
        if not status["encrypted"]:
            return ok(status, "Your personal text isn't encrypted on this PC (Windows' own encryption isn't "
                              "available), so there's nothing for a recovery code to open.")
        if action == "make" or (action == "status" and not status["has_code"]):
            lead = ("Making a new code stops the old one working. " if status["has_code"] else
                    "You don't have one yet. " if action == "status" else "")
            return ok(status, f"{lead}Make it under {where}: press Make a recovery code. It's shown once -- write "
                              "it down or keep it in a password manager. If Windows is ever reset, it's the only way "
                              "to read your conversations, memories and notes again.")
        if action == "use":
            return ok(status, "Your data opens fine on this Windows account, so the recovery code isn't needed. "
                              "Keep it safe for if Windows is ever reset.")
        made = status["made"][:10] if status["made"] else "earlier"
        return ok(status, f"You have a recovery code (made {made}). It isn't kept anywhere by JARVIS, so it's wherever "
                          f"you saved it. You can make a new one under {where} (the old one then stops working).")

    @registry.add(
        "sign_out_everywhere",
        "Sign out every browser signed in to JARVIS's page, this one included (session revocation). Paired "
        "phones and Discord are separate: 'disconnect all devices' does those. 'sign out everywhere', "
        "'end all sessions'.",
        {"type": "object", "properties": {}},
        category="security sign out log out everywhere sessions revoke browsers",
    )
    async def sign_out_everywhere(ctx):
        auth = ctx.get("auth")
        if auth is None or not hasattr(auth, "logout_all"):
            return fail("Signing in isn't running here.")
        owner_id = await auth._owner_id() if hasattr(auth, "_owner_id") else 1
        count = await auth.logout_all(owner_id)
        back = let_back_in(ctx.get("settings"))
        return ok({"signed_out": count},
                  f"Signed out {count} browser session{'s' if count != 1 else ''}. Anywhere else, the page asks for "
                  "the password again. " + (back + " " if back else "")
                  + "Paired phones and Discord aren't affected: “disconnect all devices” does those.")

    @registry.add(
        "security_checkup",
        "Run JARVIS's security check-up: personal text encrypted, keys sealed (in .env and its files), no keys "
        "left in chats, who can get in, paired devices and what they may do, remote control, the browser "
        "extension, Discord, the Guardian, permissions, the web filter, backups, the audit log, record tidying "
        "and Windows' antivirus. 'run a security check', 'how secure am I?'.",
        {"type": "object", "properties": {}},
        category="security check-up checkup diagnostics scan secure safe audit",
        timeout=90.0,
    )
    async def security_checkup(ctx):
        checkup = ctx.get("checkup")
        if checkup is None:
            return fail("The security check-up isn't running.")
        result = await checkup.run()
        return ok(result, checkup_text(result))

    @registry.add(
        "permission_report",
        "The permission report: what JARVIS may do at all, what each paired device and each agent may do, what "
        "is connected, what risky actions and approvals happened in the last 30 days, and every change to who "
        "may do what. save=true also writes it to Documents\\JARVIS Reports. 'permission report', "
        "'who can do what'.",
        {"type": "object", "properties": {"save": {"type": "boolean"}, "days": {"type": "integer"}}},
        category="security permissions report audit devices agents who can do what",
    )
    async def permission_report(ctx, save: bool = False, days: int = 30):
        import asyncio

        from ...security import permission_report as pr

        builder = ctx.get("permission_report")
        if builder is None:
            return fail("The permission report isn't available.")
        report = await builder.build(max(1, min(int(days or 30), 365)))
        body = pr.text(report)
        if save:
            path = await asyncio.get_event_loop().run_in_executor(None, pr.save, report)
            return ok({"path": str(path)}, f"Saved to {path}.\n\n{body}")
        return ok(report, body)

    @registry.add(
        "data_kept",
        "What JARVIS keeps and for how long: each kind of its own records (activity log, finished tasks, read "
        "notifications, approvals, agent and automation runs, remote sessions, usage, timings, Guardian events, "
        "audit log, conversations), how many there are, and whether old ones are tidied away. "
        "'what data do you keep', 'how long do you keep my data'.",
        {"type": "object", "properties": {}},
        category="privacy data retention keep records how long tidy",
    )
    async def data_kept(ctx):
        retention = ctx.get("retention")
        if retention is None:
            return fail("Record keeping isn't available.")
        view = await retention.view()
        return ok(view, kept_text(view))

    async def _limit_prepare(ctx, arguments):
        from ...security.retention import BY_KEY, kind_called

        retention = ctx.get("retention")
        if retention is None:
            return fail("Record keeping isn't available.")
        what = str(arguments.get("what") or "")
        kind = BY_KEY.get(what) or kind_called(what)
        if kind is None:
            return fail("Which records? For example the activity log, finished tasks, notifications, "
                        "approvals, agent runs, the audit log or conversations.")
        try:
            retention.check_limit(kind.key, arguments.get("days", 0))
        except ValueError as exc:
            return fail(str(exc))
        removes = 0
        if await retention.is_on():
            removes = (await retention.preview({kind.key: int(arguments.get("days") or 0)})).get(kind.key, 0)
        if removes:
            refused = await _device_may_delete(ctx)
            if refused is not None:
                return refused
        return {**arguments, "what": kind.key, "_removes": removes}

    def _limit_summary(arguments):
        from ...security.retention import BY_KEY, describe_days

        kind = BY_KEY[arguments["what"]]
        return (f"Keep the {kind.label.lower()} for {describe_days(int(arguments.get('days') or 0))}? That removes "
                f"{arguments.get('_removes', 0)} older ones now. They stay in JARVIS's backups for 14 days.")

    @registry.add(
        "set_data_limit",
        "How long JARVIS keeps one kind of its records: what = activity, tasks, notifications, approvals, "
        "agents, automation_runs, remote, usage, timings, guardian, audit or chats; days = how long (0 = for "
        "ever). The audit log and Guardian events are kept 90 days at least. Asks first when it would remove "
        "records now. 'keep the activity log for 30 days', 'keep my chats for a year'.",
        {"type": "object", "properties": {"what": {"type": "string"}, "days": {"type": "integer"}},
         "required": ["what", "days"]},
        category="privacy data retention keep records how long limit",
        prepare=_limit_prepare,
        risk_for=lambda ctx, a: "high" if a.get("_removes") else "low",
        confirm_summary=_limit_summary,
    )
    async def set_data_limit(ctx, what: str, days: int, _removes: int = 0):
        retention = ctx.get("retention")
        changed = await retention.set_limit(what, int(days))
        removed = (await retention.run(only=what)).get(what, 0) if _removes else 0
        said = f"The {changed['label'].lower()} is now kept for {changed['said']}."
        if removed:
            said += f" Removed {removed} older ones."
        elif not changed["on"]:
            said += " Tidying is off, so nothing is removed until you turn it on (“turn on tidying”)."
        return ok({**changed, "removed": removed}, said)

    async def _tidy_prepare(ctx, arguments):
        retention = ctx.get("retention")
        if retention is None:
            return fail("Record keeping isn't available.")
        waiting = await retention.preview() if arguments.get("on") else {}
        if waiting:
            refused = await _device_may_delete(ctx)
            if refused is not None:
                return refused
        return {**arguments, "_waiting": waiting}

    def _tidy_summary(arguments):
        from ...security.retention import removal_line

        return ("Turn on tidying? Past their limits, JARVIS's own records are removed each day, after the "
                f"backup. Right now that removes: {removal_line(arguments.get('_waiting') or {})}. They stay in "
                "JARVIS's backups for 14 days. Your chats are kept for ever unless you set a limit.")

    @registry.add(
        "data_tidying",
        "Turn tidying of JARVIS's own old records on or off. On: each day, after the backup, records past their "
        "limits are removed (asks first when that removes some now). 'turn on tidying', 'tidy old records'.",
        {"type": "object", "properties": {"on": {"type": "boolean"}}, "required": ["on"]},
        category="privacy data retention tidy records clean up old",
        prepare=_tidy_prepare,
        risk_for=lambda ctx, a: "high" if a.get("_waiting") else "low",
        confirm_summary=_tidy_summary,
    )
    async def data_tidying(ctx, on: bool, _waiting: Optional[Dict[str, int]] = None):
        from ...security.retention import removal_line

        retention = ctx.get("retention")
        if not on:
            await retention.switch(False)
            return ok({"on": False}, "Tidying is off: JARVIS keeps all its records until you turn it on again.")
        await retention.switch(True)
        removed = await retention.run()
        said = "Tidying is on: old records are removed each day after the backup."
        said += f" Removed now: {removal_line(removed)}." if removed else " Nothing was past its limit."
        return ok({"on": True, "removed": removed}, said)

    async def _clear_prepare(ctx, arguments):
        from ...security.checkup import find_secrets_in_chats

        found = await find_secrets_in_chats(ctx.get("db"))
        if not found["messages"]:
            return fail("There are no keys or tokens in your past chats.")
        refused = await _device_may_delete(ctx)
        if refused is not None:
            return refused
        return {**arguments, "_messages": found["messages"]}

    @registry.add(
        "clear_chat_secrets",
        "Remove the keys, tokens and passwords sitting in past chats: each is replaced with a note saying a key "
        "was removed. Asks first. 'remove the keys from my chats'.",
        {"type": "object", "properties": {}},
        category="security privacy keys tokens secrets chats remove",
        risk="high",
        prepare=_clear_prepare,
        confirm_summary=lambda a: (f"Remove the keys and tokens from {a.get('_messages', 0)} past "
                                   f"message{'s' if a.get('_messages', 0) != 1 else ''}? Each is replaced with "
                                   "“[a key was removed here]”. This can't be undone (backups keep the old "
                                   "copy for 14 days)."),
    )
    async def clear_chat_secrets(ctx, _messages: int = 0):
        from ...security.checkup import clear_secrets_in_chats

        changed = await clear_secrets_in_chats(ctx.get("db"), ctx.get("audit"))
        return ok({"changed": changed}, f"Removed the keys from {changed} message{'s' if changed != 1 else ''}.")

    async def _seal_prepare(ctx, arguments):
        import asyncio
        from pathlib import Path

        from ...security import sealed_env
        from ...security.context import is_local

        if not is_local():
            return fail("Sealing keys changes .env on the PC, so it's only done at the PC itself.")
        settings = ctx.get("settings")
        root = Path(getattr(settings, "ROOT", ".")) if settings is not None else Path(".")
        loop = asyncio.get_event_loop()
        names = await loop.run_in_executor(None, sealed_env.plain_secrets, root / ".env")
        copies = await loop.run_in_executor(None, sealed_env.env_copies, root)
        if not names and not copies:
            return fail("Nothing in .env or its old copies is kept in plain text.")
        return {**arguments, "_names": names, "_copies": list(copies), "_env": str(root / ".env")}

    @registry.add(
        "seal_env_secrets",
        "Move keys kept in plain text in .env (…_KEY, …_TOKEN, …_SECRET, …PASSWORD) into .env.sealed, "
        "encrypted for this Windows account; JARVIS reads them from there. At the PC only; asks first. "
        "'seal the keys in .env'.",
        {"type": "object", "properties": {}},
        category="security keys secrets env seal encrypt plain text",
        risk="medium",
        prepare=_seal_prepare,
        confirm_summary=lambda a: ((f"Move {', '.join(a.get('_names') or [])} out of .env into sealed storage? "
                                    "The lines in .env are left empty with a note; typing a value there again "
                                    "always wins." if a.get("_names") else "")
                                   + (f"{' ' if a.get('_names') else ''}Clean the old copies of .env "
                                      f"({', '.join(a.get('_copies') or [])})? A key that's the same as the one "
                                      "in use is taken out; a different one is sealed in a file beside the copy, "
                                      "so nothing is lost." if a.get("_copies") else "")),
    )
    async def seal_env_secrets(ctx, _names=None, _env: str = "", _copies=None):
        import asyncio
        from pathlib import Path

        from ...security import sealed_env

        env = Path(_env)
        loop = asyncio.get_event_loop()
        cleaned = {}
        try:
            moved = await loop.run_in_executor(None, sealed_env.seal, env, list(_names or [])) if _names else []
            for name in _copies or []:
                cleaned[name] = await loop.run_in_executor(None, sealed_env.seal_copy, env.with_name(name), env)
        except RuntimeError as exc:
            return fail(str(exc))
        audit = ctx.get("audit")
        if audit is not None:
            await audit.record("secrets.sealed", subject=".env", detail={"names": moved, "copies": cleaned})
        said = (f"Sealed {', '.join(moved)}: .env no longer holds {'it' if len(moved) == 1 else 'them'} "
                "in plain text." if moved else "")
        copies = sealed_env.copies_said(cleaned)
        return ok({"sealed": moved, "copies": cleaned}, " ".join(p for p in (said, copies) if p) or "Nothing needed sealing.")
