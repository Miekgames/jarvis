"""The model switcher: which local model talks to you, and which one writes code.

Two jobs, one switch each, because that's how the owner thinks of it ("switch to
qwen", "use devstral for coding"):

  * **Talking to you** is chat, quick answers and reasoning together. The Models
    screen can still split them; the switcher sets all three to one model.
  * **Writing code** is the coding route, the coding specialist and self-edit:
    three settings that used to be changed one by one.

Only installed models can be picked. Speeds shown are measured on this PC: from
real replies (reply_telemetry), or from the owner pressing "Try it", which asks the
model one short question and times it. Nothing here downloads or removes a model.
"""
from __future__ import annotations

import asyncio
import logging
import re
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("jarvis.models")

TALKING = ("conversation", "fast", "reasoning")
ROLES = {"talking": "Talking to you", "coding": "Writing code"}
TRIED = "model_tries"                     # settings key: {model: {tok_s, load_s, at}}
TRY_QUESTION = "In two short sentences: why is the sky blue?"

_MAKERS = (("medgemma", "Google"), ("gemma", "Google"), ("qwen", "Alibaba"), ("deepseek", "DeepSeek"),
           ("gpt-oss", "OpenAI"), ("devstral", "Mistral"), ("codestral", "Mistral"), ("magistral", "Mistral"),
           ("ministral", "Mistral"), ("mistral", "Mistral"), ("llama", "Meta"), ("muse", "Meta"),
           ("phi", "Microsoft"), ("olmo", "Ai2"), ("nemotron", "NVIDIA"), ("glm", "Z.ai"),
           ("granite", "IBM"), ("mimo", "Xiaomi"), ("openreasoning", "NVIDIA"), ("openmath", "NVIDIA"),
           ("p1-", "PRIME-RL"), ("coe-gemma", "JThomas-CoE, from Google's Gemma 4"))
_FOR_CODE = re.compile(r"coder|devstral|codestral|codellama|starcoder", re.I)
_FOR_HEALTH = re.compile(r"medgemma|meditron|medllama", re.I)

# How a model's name comes out of a phone's speech recognition, and what it means.
_SPOKEN = ((r"\b(?:quinn|queen|kwen|quen|q\s+wen)\b", "qwen"), (r"\bjemma\b", "gemma"),
           (r"\bmed\s+gemma\b", "medgemma"), (r"\bdev\s*(?:stral|straw|stroll)\b", "devstral"),
           (r"\bgpt\s+o\s*s\s*s\b|\bgpt\s+oss\b|\bg\s*p\s*t\s+oss\b", "gpt-oss"), (r"\bdeep\s+seek\b", "deepseek"),
           (r"\btwenty[\s-]?six\b", "26"), (r"\btwenty[\s-]?seven\b", "27"), (r"\btwenty[\s-]?four\b", "24"),
           (r"\btwenty\b", "20"), (r"\btwelve\b", "12"), (r"\bfourteen\b", "14"), (r"\bthirty\b", "30"),
           (r"\bpoint\b", "."), (r"\bzero\b", "0"), (r"\bone\b", "1"), (r"\btwo\b", "2"), (r"\bthree\b", "3"),
           (r"\bfour\b", "4"), (r"\bfive\b", "5"), (r"\bsix\b", "6"), (r"\bseven\b", "7"), (r"\beight\b", "8"),
           (r"\bnine\b", "9"))


def maker(name: str) -> str:
    low = short(name).lower()
    return next((who for prefix, who in _MAKERS if low.startswith(prefix)), "")


def _squash(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def find_model(said: str, installed: List[str]) -> Tuple[Optional[str], List[str]]:
    """The installed model a typed or spoken name means: (model, []) when there's one,
    (None, the candidates) when it could be several, (None, []) when it's none."""
    words = " " + (said or "").lower().replace("’", "'") + " "
    for pattern, meaning in _SPOKEN:
        words = re.sub(pattern, meaning, words)
    words = re.sub(r"\b(?:the|model|ai|latest)\b", " ", words)
    key = _squash(words)
    if not key:
        return None, []
    for name in installed:
        if _squash(name) == key or _squash(re.sub(r":latest$", "", name)) == key:
            return name, []
    starts = sorted(name for name in installed if _squash(name).startswith(key))
    if len(starts) == 1:
        return starts[0], []
    if starts:
        return None, starts
    inside = sorted(name for name in installed if key in _squash(name))
    if len(inside) == 1:
        return inside[0], []
    return None, inside


def short(name: str) -> str:
    """How a model is shown: "gemma4:12b"; one pulled from Hugging Face by its own name, without who
    converted it or the file format ("hf.co/mradermacher/P1-30B-A3B-GGUF:Q4_K_M" -> "P1-30B-A3B")."""
    name = re.sub(r":latest$", "", name or "")
    pulled = re.match(r"^hf\.co/[^/]+/(.+?)(?::[^:/]+)?$", name)
    if not pulled:
        return name
    repo = re.sub(r"[-_.](?:i\d[-_.])?gguf$", "", pulled.group(1), flags=re.I)
    repo = re.sub(r"[-_.]q\d(?:_[a-z0-9]+)*$", "", repo, flags=re.I)
    return re.sub(r"^[a-z0-9]+_(?=[A-Z])", "", repo)             # bartowski's "nvidia_OpenReasoning..."


def _same(installed: str, wanted: str) -> bool:
    """The installed "gemma3:latest" is the "gemma3" a setting or .env names."""
    return bool(wanted) and re.sub(r":latest$", "", installed) == re.sub(r":latest$", "", wanted)


def _ollama(services: Dict[str, Any]):
    orchestrator = services.get("orchestrator")
    return getattr(orchestrator, "providers", {}).get("ollama") if orchestrator is not None else None


_CARD: Dict[str, Any] = {}


def _card_gb() -> float:
    """The graphics card's memory, read once from nvidia-smi (0 when there's no NVIDIA card)."""
    if "gb" in _CARD:
        return _CARD["gb"]
    gb = 0.0
    if shutil.which("nvidia-smi"):
        from ..core.proc import run

        try:
            result = run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                         capture_output=True, text=True, timeout=4)
            if result.returncode == 0 and result.stdout.strip():
                gb = round(float(result.stdout.strip().splitlines()[0]) / 1024, 1)
        except Exception:
            logger.debug("couldn't read the graphics card's memory", exc_info=True)
    _CARD["gb"] = gb
    return gb


async def _measured(db) -> Dict[str, Dict[str, Any]]:
    """Speeds from real replies over the last 30 days, per model."""
    if db is None:
        return {}
    from ..core.util import since

    try:
        rows = await db.fetch_all(
            "SELECT model, COUNT(*) AS replies, AVG(tokens_per_sec) AS speed, AVG(ttft_ms) AS ttft"
            " FROM reply_telemetry WHERE provider = 'ollama' AND tokens_per_sec IS NOT NULL AND ts > ?"
            " GROUP BY model", (since(30 * 86400),))
    except Exception:
        logger.debug("couldn't read reply speeds", exc_info=True)
        return {}
    return {row["model"]: {"replies": int(row["replies"] or 0), "tok_s": round(float(row["speed"] or 0), 1),
                           "first_word_s": round(float(row["ttft"] or 0) / 1000, 1) if row.get("ttft") else None}
            for row in rows if row.get("model")}


async def switcher_view(services: Dict[str, Any]) -> Dict[str, Any]:
    """Everything the switcher shows: the model for each job and every installed model."""
    from ..ai import specialists

    ollama = _ollama(services)
    orchestrator = services.get("orchestrator")
    try:
        order = list(orchestrator._provider_order()) if orchestrator is not None else []
    except Exception:
        order = []
    # Who answers first: when it isn't the local runtime, the switcher says so rather than
    # implying the local model it shows is the one talking.
    answering = order[0] if order else ("ollama" if ollama is not None else "")
    empty = {"ollama": ollama is not None, "running": False, "answering": answering, "talking": "", "coding": "",
             "talking_how": "", "coding_how": "", "card_gb": 0.0, "models": []}
    if ollama is None or not await ollama.available():
        return empty
    store = services.get("settings_store")
    details = await ollama.installed_details()
    capabilities = await ollama.capabilities()
    if any(d["name"] not in capabilities for d in details):
        capabilities = await ollama.capabilities(refresh=True)     # pulled since it last looked
    loaded = {m["model"]: m for m in await ollama.loaded()}
    talking = await ollama.resolve_for("conversation") or ""
    coding = await ollama.resolve_for("coding") or ""
    chosen = (await store.get("local_routing", {}) or {}) if store is not None else {}
    tried = (await store.get(TRIED, {}) or {}) if store is not None else {}
    measured = await _measured(services.get("db"))
    card = await asyncio.get_event_loop().run_in_executor(None, _card_gb)
    vision = await ollama.resolve_for("vision") or ""
    # The subjects each model answers: maths, physics, engineering, science, health ("coding" is the job above).
    names = [d["name"] for d in details]
    answers: Dict[str, List[str]] = {}
    for subject in specialists.SPECIALISTS:
        who = specialists.installed_for(subject, names, store) if subject != "coding" else None
        if who is not None and who[0] == subject:
            answers.setdefault(who[1], []).append(subject)

    models = []
    for d in sorted(details, key=lambda d: d["name"]):
        name = d["name"]
        caps = (capabilities.get(name) or {}).get("capabilities") or []
        jobs = []
        if _same(name, talking):
            jobs.append("talking")
        if _same(name, coding):
            jobs.append("coding")
        if _same(name, vision):
            jobs.append("pictures")
        jobs += answers.get(name, [])
        good = []
        if _FOR_CODE.search(name):
            good.append("made for code")
        if _FOR_HEALTH.search(name):
            good.append("medical questions")
        if "vision" in caps:
            good.append("sees pictures")
        if "tools" in caps:
            good.append("uses JARVIS's tools")
        if "thinking" in caps:
            good.append("thinks first")
        models.append({
            "name": name, "short": short(name), "maker": maker(name), "size_gb": d["size_gb"],
            "parameters": d["parameters"], "family": d["family"], "capabilities": caps, "good_at": good,
            # A model a bit smaller than the card still needs room for the conversation itself.
            "fits": bool(card) and d["size_gb"] + 1.0 <= card,
            "tools": "tools" in caps, "jobs": jobs,
            "loaded": name in loaded, "vram_gb": (loaded.get(name) or {}).get("vram_gb"),
            "measured": measured.get(name), "tried": tried.get(name),
        })
    pinned = ollama.overrides() if hasattr(ollama, "overrides") else {}

    def how(purpose: str) -> str:
        return "you chose it" if purpose in chosen else "set in .env" if purpose in pinned else "automatic"

    return {"ollama": True, "running": True, "answering": answering, "talking": talking, "coding": coding,
            "talking_how": how("conversation"), "coding_how": how("coding"),
            "card_gb": card, "models": models, "coder": await _coder(services)}


async def _coder(services: Dict[str, Any]) -> Dict[str, Any]:
    """The model set for code, whether it's here, and how its download is going (services/local_ai.py)."""
    from .local_ai import coding_status

    try:
        return await coding_status(services)
    except Exception:
        logger.debug("couldn't look for the coding model", exc_info=True)
        return {}


def _publish(services: Dict[str, Any], data: Dict[str, Any]) -> None:
    try:
        from ..core.events import bus

        bus.publish("models.changed", data, source="models")
    except Exception:
        logger.debug("couldn't announce the model change", exc_info=True)


async def _audit(services: Dict[str, Any], event: str, subject: str, detail: Dict[str, Any]) -> None:
    audit = services.get("audit")
    if audit is None:
        return
    try:
        await audit.record(event, subject=subject, detail=detail)
    except Exception:
        logger.debug("couldn't record %s", event, exc_info=True)


async def _warm(services: Dict[str, Any], model: str) -> None:
    """Load the newly chosen model now, so the next reply doesn't wait for it, then say so."""
    ollama = _ollama(services)
    if ollama is None or not model:
        return
    result = await ollama.warm(model)
    _publish(services, {"model": model, "loaded": bool(result.get("ok")), "detail": result.get("detail", "")})


def _keep(task: "asyncio.Task") -> None:
    _BACKGROUND.add(task)
    task.add_done_callback(_BACKGROUND.discard)


_BACKGROUND: set = set()


async def switch(services: Dict[str, Any], role: str, model: str = "") -> Dict[str, Any]:
    """Point a job at an installed model ("" = back to automatic). Raises ValueError with what to say."""
    from ..ai import specialists
    from ..ai.tools.system_extra_tools import choose_model

    if role not in ROLES:
        raise ValueError("Which job: talking to you, or writing code?")
    ollama = _ollama(services)
    if ollama is None:
        raise ValueError("Local models (Ollama) aren't set up here.")
    if not await ollama.available():
        raise ValueError("Ollama isn't answering, so there's nothing to switch to. Start it from the Start menu.")
    store = services.get("settings_store")
    installed = await ollama.models()
    wanted = (model or "").strip()
    if wanted.lower() in ("default", "auto", "automatic"):
        wanted = ""
    if wanted:
        match, could_be = find_model(wanted, installed)
        if match is None:
            if could_be:
                raise ValueError(f"Which one: {', '.join(short(m) for m in could_be)}?")
            raise ValueError(f"{wanted} isn't installed. Installed: {', '.join(sorted(short(m) for m in installed))}.")
        wanted = match

    if role == "talking":
        before = await ollama.resolve_for("conversation") or ""
        for purpose in TALKING:
            done, message, _ = await choose_model(ollama, store, purpose, wanted)
            if not done:
                raise ValueError(message)
        now = await ollama.resolve_for("conversation") or ""
        if wanted and "tools" not in ((await ollama.capabilities()).get(now) or {}).get("capabilities", []):
            note = (f" {short(now)} can't use JARVIS's tools, so things like the calendar or email "
                    "will be answered from what it knows rather than looked up.")
        else:
            note = ""
        said = (f"Now talking with {short(now)}." if wanted else f"Back to automatic: talking with {short(now)}.") + note
    else:
        before = await ollama.resolve_for("coding") or ""
        done, message, _ = await choose_model(ollama, store, "coding", wanted)
        if not done:
            raise ValueError(message)
        if store is not None:
            picked = dict(await store.get(specialists.SETTING, {}) or {})
            if wanted and "coding" in specialists.SPECIALISTS and wanted != specialists.SPECIALISTS["coding"].model:
                picked["coding"] = wanted
            else:
                picked.pop("coding", None)
            await store.set(specialists.SETTING, picked)
            await store.patch("selfedit", {"model": wanted, "provider": "ollama" if wanted else ""})
        now = await ollama.resolve_for("coding") or ""
        said = (f"Code now goes to {short(now)}: coding questions, the coding specialist and changes to JARVIS itself."
                if wanted else f"Coding is back to automatic: {short(now)}.")

    await _audit(services, "models.switch", ROLES[role], {"role": role, "from": before, "to": now,
                                                             "automatic": not wanted})
    _publish(services, {"role": role, "model": now})
    if role == "talking" and now and now != before:
        _keep(asyncio.ensure_future(_warm(services, now)))
        said += " Loading it onto the graphics card now."
    return {"message": said, "role": role, "model": now, "before": before}


async def try_model(services: Dict[str, Any], model: str) -> Dict[str, Any]:
    """Ask a model one short question and time it on this PC. Then hand the graphics card
    back to the model that talks to you. Raises ValueError with what to say."""
    from ..core.util import now_iso

    ollama = _ollama(services)
    if ollama is None or not await ollama.available():
        raise ValueError("Ollama isn't answering. Start it from the Start menu.")
    match, could_be = find_model(model, await ollama.models())
    if match is None:
        raise ValueError(f"Which one: {', '.join(short(m) for m in could_be)}?" if could_be
                         else f"{model} isn't installed.")
    # Ollama takes keep_alive from every request: the model that talks to you keeps its own (held
    # for good), or trying it would let it go a minute later.
    keep = ollama._keep_alive_for(match) if hasattr(ollama, "_keep_alive_for") else "2m"
    payload: Dict[str, Any] = {"model": match, "stream": False, "keep_alive": keep,
                               "messages": [{"role": "user", "content": TRY_QUESTION}],
                               "options": ollama._options(0.2, 300)}
    if await ollama._thinks(match):
        payload["think"] = "low" if match.startswith("gpt-oss") else False
    started = time.monotonic()
    try:
        response = await ollama._http().post("/api/chat", json=payload, timeout=900.0)
        response.raise_for_status()
        data = response.json()
    except Exception as exc:
        raise ValueError(f"{short(match)} didn't answer: {str(exc)[:160]}")
    seconds = time.monotonic() - started
    tokens = int(data.get("eval_count") or 0)
    eval_s = (data.get("eval_duration") or 0) / 1e9
    result = {"model": match, "answer": ((data.get("message") or {}).get("content") or "").strip()[:600],
              "tok_s": round(tokens / eval_s, 1) if eval_s > 0 and tokens else None,
              "load_s": round((data.get("load_duration") or 0) / 1e9, 1),
              "seconds": round(seconds, 1), "at": now_iso()}
    store = services.get("settings_store")
    if store is not None:
        tried = dict(await store.get(TRIED, {}) or {})
        tried[match] = {k: result[k] for k in ("tok_s", "load_s", "seconds", "at")}
        await store.set(TRIED, tried)
    talking = await ollama.resolve_for("conversation") or ""
    if talking and talking != match:
        await ollama.unload(match)
        _keep(asyncio.ensure_future(_warm(services, talking)))
    _publish(services, {"tried": match})
    return result


async def describe(services: Dict[str, Any]) -> str:
    """"What model are you using?" in a few lines."""
    view = await switcher_view(services)
    if not view["ollama"]:
        return "Local models (Ollama) aren't set up here."
    if not view["running"]:
        return "Ollama isn't answering, so no local model is running. Start it from the Start menu."
    by_name = {m["name"]: m for m in view["models"]}

    def about(name: str) -> str:
        m = by_name.get(name)
        if m is None:
            return short(name) or "nothing"
        bits = [m["maker"]] if m["maker"] else []
        speed = (m.get("measured") or {}).get("tok_s") or (m.get("tried") or {}).get("tok_s")
        if speed:
            bits.append(f"about {speed:g} tokens a second here")
        return short(name) + (f" ({', '.join(bits)})" if bits else "")

    others = [short(m["name"]) for m in view["models"] if not m["jobs"]]
    lines = [f"Talking to you: {about(view['talking'])}, {view['talking_how']}.",
             f"Writing code: {about(view['coding'])}, {view['coding_how']}."]
    if others:
        lines.append(f"Also installed: {', '.join(others)}.")
    lines.append('Say "switch to …" or "use … for coding" to change them, or open the model switcher.')
    return "\n".join(lines)
