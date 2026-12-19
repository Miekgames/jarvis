"""Asking a local model made for the subject: maths, physics, engineering, science, coding, health
(ai/specialists.py).

The chat turn hands these questions over on its own and says so; this tool is
how it does it, so every hand-off goes through the same gate, audit and
Security Guardian as anything else JARVIS runs. Nothing leaves the PC: the
specialists are Ollama models on this machine.
"""
from __future__ import annotations

from dataclasses import replace

from ...core.permissions import Risk
from .. import specialists
from .registry import ToolRegistry, fail, ok


def register(registry: ToolRegistry) -> None:
    @registry.add(
        "ask_specialist",
        "Hand a hard maths, physics, engineering, science, programming or medical question to the local model "
        "made for that subject, and get its answer. subject: maths, physics, engineering, science, coding or "
        "health.",
        {"type": "object", "properties": {
            "subject": {"type": "string", "enum": sorted(specialists.SPECIALISTS)},
            "question": {"type": "string"},
            "earlier_question": {"type": "string", "description": "The question just before, for a follow-up"},
            "earlier_answer": {"type": "string", "description": "What the specialist answered to it"},
        }, "required": ["subject", "question"]},
        risk=Risk.LOW,
        category="specialist expert maths mathematics physics engineering chemistry programming medical doctor",
        timeout=specialists.TIMEOUT_S + 30,
    )
    async def ask_specialist(ctx, subject: str, question: str, earlier_question: str = "",
                             earlier_answer: str = ""):
        chosen = specialists.SPECIALISTS.get(str(subject or "").strip().lower())
        if chosen is None:
            return fail(f"There's no specialist for “{subject}”. There are: "
                        f"{', '.join(sorted(specialists.SPECIALISTS))}.")
        if not str(question or "").strip():
            return fail("There's no question to ask.")
        orchestrator = ctx.get("orchestrator")
        provider = getattr(orchestrator, "providers", {}).get("ollama") if orchestrator is not None else None
        if provider is None:
            return fail("Ollama isn't set up, so there's no specialist model to ask.")
        answering = specialists.installed_for(chosen.subject, await provider.models(), ctx.get("settings_store"))
        if answering is None:
            wanted = specialists.model_for(chosen.subject, ctx.get("settings_store"))
            return fail(f"{chosen.label[0].upper()}{chosen.label[1:]} ({wanted}) isn't installed.")
        # Physics with no physics model goes to the science model -- under the science model's name.
        name = answering[1]
        chosen = replace(specialists.SPECIALISTS[answering[0]], model=name)
        earlier = [(earlier_question, earlier_answer)] if earlier_question and earlier_answer else []
        # Ollama takes keep_alive from every request: the chat model answering here keeps its own hold
        # (for good), or it would leave the graphics card three minutes later.
        keep_alive = None
        if hasattr(provider, "_pinned") and hasattr(provider, "_tagged") and provider._tagged(name) in provider._pinned():
            keep_alive = provider._keep_alive_for(name)
        try:
            answer = await specialists.ask(provider.host, chosen, question, earlier, keep_alive=keep_alive)
        except Exception as exc:  # noqa: BLE001 -- whatever went wrong is said, never hidden
            return fail(f"{chosen.label[0].upper()}{chosen.label[1:]} couldn't answer: {str(exc)[:160] or type(exc).__name__}")
        finally:
            # The next message starts with the chat model, whatever it's about: it comes back now, not then.
            if keep_alive is None and hasattr(provider, "come_back"):
                provider.come_back(after=1.0)
        reply = specialists.finish(chosen, question, answer["text"])
        return ok({"subject": chosen.subject, "model": name, "seconds": answer["seconds"],
                   "thought_seconds": answer["thought_seconds"], "answer": reply}, reply)
