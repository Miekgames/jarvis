"""3D models (2.0.2) -- tools and phrases.

  "make me a 3D model of a rocket", "make a low-poly treasure chest", "show my 3D models",
  "change the rocket 3D model so the fins are red", "undo the last change to the rocket model",
  "save the rocket model as an STL", "delete the rocket 3D model" (asks first).

The design is JARVIS's own AI's, from simple shapes only; the mesh and the files (STL for 3D
printing, OBJ and GLB for games and Blender) are plain code: services/models3d.py.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple

from ...core.events import bus
from ...services import models3d
from .registry import ToolRegistry, fail, ok

_THREE_D = r"3\s?-?d"
_MAKE = re.compile(
    r"(?:make|build|create|design|generate|model)\s+(?:me\s+)?(?:a|an)\s+(?:(?:new|simple|quick|little)\s+)?"
    r"(?:(?:" + _THREE_D + r"|low[\s-]?poly)\s+)+(?:model\s+|version\s+)?(?:of\s+)?(?P<what>.{2,})"
    r"|(?:make|build|create|design|generate)\s+(?:me\s+)?(?P<what2>.{2,80}?)\s+(?:as|in)\s+(?:a\s+)?"
    + _THREE_D + r"(?:\s+model)?",
    re.I)
_LIST = re.compile(
    r"(?:show|list|open)\s+(?:me\s+)?(?:all\s+)?(?:my|the)\s+" + _THREE_D + r"\s+models"
    r"|what\s+" + _THREE_D + r"\s+models\s+(?:do\s+i\s+have|have\s+you\s+made)"
    r"|(?:open\s+)?" + _THREE_D + r"\s+models", re.I)
_WHICH = r"(?:the|my|that|this)\s+(?P<which>[\w' -]{0,40}?)\s*(?:" + _THREE_D + r"\s+)?model"
_CHANGE = re.compile(
    r"(?:change|edit|update|fix)\s+" + _WHICH + r"\s*(?:so\s+(?:that\s+)?|to\s+|:|,|-)\s*(?P<change>.{2,})", re.I)
_UNDO = re.compile(r"undo\s+(?:the\s+)?(?:last\s+)?(?:change\s+(?:to|on)\s+)?" + _WHICH
                   + r"(?:\s+change)?|undo\s+(?:the\s+)?(?:last\s+)?" + _THREE_D + r"\s+(?:model\s+)?change", re.I)
_SAVE_AS = re.compile(r"(?:save|export)\s+(?:it|that|this|" + _WHICH + r")\s+(?:as|to)\s+(?:an?\s+)?"
                      r"(?P<fmt>stl|obj|glb)(?:\s+files?)?", re.I)
_SAVE = re.compile(r"(?:save|export)\s+" + _WHICH + r"(?:\s+(?:to|in)\s+(?:my\s+)?documents)?", re.I)
_UNIT = r"(?P<unit>mm|millimet(?:er|re)s?|cm|centimet(?:er|re)s?|m|met(?:er|re)s?|in|inch(?:es)?|\")"
_RESIZE = re.compile(r"(?:make|resize|scale|size)\s+(?:" + _WHICH + r"|(?:the|my|that|this)\s+" + _THREE_D
                     + r"\s+(?P<which2>[\w' -]{1,40}?))\s+(?:to\s+)?(?:be\s+)?(?:exactly\s+)?"
                     r"(?P<n>\d+(?:\.\d+)?)\s*" + _UNIT + r"(?:\s+(?P<measure>tall|high|wide|across|deep|long|big))?",
                     re.I)
_UNIT_NAMES = {"mm": "mm", "cm": "cm", "m": "m", "in": "in", '"': "in"}
_MEASURE_NAMES = {"tall": "height", "high": "height", "wide": "width", "across": "width", "deep": "depth"}


def _unit(word: str) -> str:
    word = word.lower()
    for start, unit in (("milli", "mm"), ("centi", "cm"), ("met", "m"), ("inch", "in")):
        if word.startswith(start):
            return unit
    return _UNIT_NAMES.get(word, "cm")


_COPY = re.compile(r"(?:make\s+(?:me\s+)?a\s+copy\s+of|copy|duplicate)\s+" + _WHICH
                   + r"(?:\s+(?:as|called|named)\s+(?P<title>.{1,80}))?", re.I)
_RENAME = re.compile(r"(?:rename|call)\s+" + _WHICH + r"\s+(?:to\s+|as\s+)?(?P<title>.{1,80})", re.I)
_DELETE = re.compile(r"(?:delete|remove|get\s+rid\s+of)\s+(?:the|my)\s+(?P<which>[\w' -]{0,40}?)\s*"
                     + _THREE_D + r"\s+model", re.I)


def _said(message: str) -> str:
    said = " ".join((message or "").strip().rstrip("?!.").replace("’", "'").split())
    said = re.sub(r"^(?:hey\s+)?jarvis[,:]?\s+", "", said, flags=re.I)
    said = re.sub(r"^(?:please\s+|can\s+you\s+|could\s+you\s+|will\s+you\s+)", "", said, flags=re.I)
    return re.sub(r"\s+(?:please|for\s+me)$", "", said, flags=re.I)


def _three_d(found) -> bool:
    return bool(re.search(_THREE_D, found.group(0), re.I))


def model_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """3D-model phrases that can't mean anything else: they say "3D", or a 3D file type."""
    said = _said(message)
    if _LIST.fullmatch(said):
        return "my_3d_models", {}
    found = _DELETE.fullmatch(said)
    if found:
        return "delete_3d_model", {"model": found.group("which").strip()}
    found = _SAVE_AS.fullmatch(said)
    if found:
        return "save_3d_model", {"model": (found.group("which") or "").strip(), "format": found.group("fmt").lower()}
    found = _MAKE.fullmatch(said)
    if found:
        what = (found.group("what") or found.group("what2") or "").strip()
        return "make_3d_model", {"description": what}
    named = _named(said)
    if named is not None and _three_d(named[2]):
        return named[0], named[1]
    return None


def _named(said: str):
    for tool, pattern in (("undo_3d_model", _UNDO), ("save_3d_model", _SAVE), ("resize_3d_model", _RESIZE),
                          ("copy_3d_model", _COPY), ("rename_3d_model", _RENAME), ("change_3d_model", _CHANGE)):
        found = pattern.fullmatch(said)
        if found:
            name = (found.group("which") or found.groupdict().get("which2") or "").strip()
            out: Dict[str, Any] = {"model": re.sub(r"^" + _THREE_D + r"\s+", "", name, flags=re.I)}
            if tool == "change_3d_model":
                out["change"] = found.group("change").strip()
            if tool in ("copy_3d_model", "rename_3d_model") and found.group("title"):
                out["title"] = found.group("title").strip()
            if tool == "resize_3d_model":
                out["size"] = float(found.group("n"))
                out["unit"] = _unit(found.group("unit"))
                out["measure"] = _MEASURE_NAMES.get((found.group("measure") or "").lower(), "longest")
            return tool, out, found
    return None


def model_named_said(message: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """"Change the rocket model so …", "save the rocket model": without "3D", only taken when a 3D model has
    that name (the caller checks) -- "change the chat model to qwen" is about AI models."""
    named = _named(_said(message))
    if named is None or _three_d(named[2]) or not named[1]["model"]:
        return None
    return named[0], named[1]


def _show_on_screen(model_id: str = "") -> None:
    """Open 3D models on any JARVIS screen, at this model (or the list)."""
    bus.publish("ui.open_panel", {"panel": "models3d"}, source="ui")
    bus.publish("models3d.show", {"id": model_id}, source="models3d")


def _size(model: Dict[str, Any]) -> str:
    width, height, depth = model["size_cm"]
    return f"{width:g} × {height:g} × {depth:g} cm (wide × tall × deep)"


def _floating_note(model: Dict[str, Any]) -> str:
    loose = model.get("floating") or []
    if not loose:
        return ""
    one = len(loose) == 1
    return (f" {', '.join(loose[:4])} {'doesn’t' if one else 'don’t'} touch the rest, so a 3D printer would "
            f"print {'it' if one else 'them'} loose; say “change the model so …” to fix that.")


async def _find(ctx, words: str):
    shelf = ctx.get("models3d")
    if shelf is None:
        return None, None, fail("3D models aren't available here.")
    found = await shelf.find(words)
    if found is None:
        listed = await shelf.list()
        if not listed:
            return shelf, None, fail("There are no 3D models yet. Say “make me a 3D model of …”.")
        return shelf, None, fail(f"There's no 3D model called “{words}”. There's "
                                 + ", ".join(m["title"] for m in listed[:8]) + ".")
    return shelf, found, None


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "make_3d_model",
        "Design and make a simple 3D model from a description, built from basic shapes (boxes, balls, "
        "cylinders, cones, rings, wedges...) in colour: low-poly props, toys and printable things ('make me a "
        "3D model of a rocket'). It opens in 3D models, where it can be spun and downloaded as STL (3D "
        "printing), OBJ or GLB (games, Blender). Not realistic faces or animals.",
        {"type": "object", "properties": {
            "description": {"type": "string", "description": "What to model, in the owner's words"},
        }, "required": ["description"]},
        permission="tasks.create",
        category="3d model make design shapes stl obj glb print blender low poly",
        timeout=300.0,
    )
    async def make_3d_model(ctx, description: str):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        try:
            model = await shelf.make(description)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(model["id"])
        return ok({"model": {k: v for k, v in model.items() if k != "spec"}},
                  f"Made “{model['title']}”: {model['parts']} parts, {_size(model)}. It's open in 3D models, "
                  "where you can spin it and download it as STL (3D printing), OBJ or GLB (games, Blender). "
                  "Say what to change, e.g. “change the "
                  f"{model['title'].lower()} model so it's taller”." + _floating_note(model))

    @registry.add(
        "my_3d_models",
        "The 3D models JARVIS has made: list them, or with `model`, what one is made of.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name. Empty = list them all."},
        }},
        category="3d models list show",
    )
    async def my_3d_models(ctx, model: str = ""):
        shelf = ctx.get("models3d")
        if shelf is None:
            return fail("3D models aren't available here.")
        if model:
            shelf, found, problem = await _find(ctx, model)
            if problem:
                return problem
            whole = await shelf.get(found["id"])
            _show_on_screen(whole["id"])
            parts = ", ".join(f"{p['name']} ({p['shape']})" for p in whole["spec"]["parts"][:30])
            return ok({"model": whole}, f"“{whole['title']}”: {whole['parts']} parts, {_size(whole)}: {parts}."
                      + _floating_note(whole))
        listed = await shelf.list()
        _show_on_screen()
        if not listed:
            return ok({"models": []}, "There are no 3D models yet. Say “make me a 3D model of …”.")
        return ok({"models": listed}, "Your 3D models: " + ", ".join(m["title"] for m in listed[:20]) + ".")

    @registry.add(
        "change_3d_model",
        "Change one of the 3D models JARVIS made, in words ('make the fins red', 'make it taller', 'add a "
        "window'). The last versions are kept, so a change can be undone.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "change": {"type": "string", "description": "The change, in the owner's words"},
        }, "required": ["change"]},
        permission="tasks.create",
        category="3d model change edit colour bigger",
        timeout=300.0,
    )
    async def change_3d_model(ctx, change: str, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            changed = await shelf.change(found["id"], change)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(changed["id"])
        return ok({"model": {k: v for k, v in changed.items() if k != "spec"}},
                  f"Changed “{changed['title']}”: now {changed['parts']} parts, {_size(changed)}. "
                  "Say “undo the last change to the model” to go back." + _floating_note(changed))

    @registry.add(
        "resize_3d_model",
        "Make one of the 3D models an exact size, e.g. for 3D printing ('make the rocket model 10 cm tall', "
        "'scale my 3D chair to 4 inches wide'). Scales the whole model evenly; can be undone.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "size": {"type": "number", "description": "The size it should be"},
            "unit": {"type": "string", "enum": ["mm", "cm", "m", "in"]},
            "measure": {"type": "string", "enum": ["height", "width", "depth", "longest"],
                        "description": "Which way the size is measured; longest side if not said"},
        }, "required": ["size"]},
        permission="tasks.create",
        category="3d model size resize scale print cm mm inches tall",
    )
    async def resize_3d_model(ctx, size: float, model: str = "", unit: str = "cm", measure: str = "longest"):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            cm = float(size) * models3d.UNITS_CM.get((unit or "cm").lower(), 1.0)
            changed = await shelf.resize(found["id"], cm, measure if measure in models3d.MEASURES else "longest")
        except (TypeError, ValueError):
            return fail("Say the size as a number, e.g. “make it 10 cm tall”.")
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(changed["id"])
        return ok({"model": {k: v for k, v in changed.items() if k != "spec"}},
                  f"“{changed['title']}” is now {_size(changed)}. The STL is in millimetres, so a slicer opens it "
                  "at that size. Say “undo the last change to the model” to go back.")

    @registry.add(
        "copy_3d_model",
        "Make a separate copy of one of the 3D models, to try changes on while the original stays as it is "
        "('make a copy of the rocket model', 'duplicate the chair model as Kitchen chair').",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "title": {"type": "string", "description": "A name for the copy, if they said one"},
        }},
        permission="tasks.create",
        category="3d model copy duplicate",
    )
    async def copy_3d_model(ctx, model: str = "", title: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            made = await shelf.copy(found["id"], title)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(made["id"])
        return ok({"model": {k: v for k, v in made.items() if k != "spec"}},
                  f"Made a copy: “{made['title']}”. Changes to it leave “{found['title']}” as it is.")

    @registry.add(
        "rename_3d_model",
        "Rename one of the 3D models ('rename the rocket model to Saturn V').",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "title": {"type": "string", "description": "The new name"},
        }, "required": ["title"]},
        permission="tasks.create",
        category="3d model rename name call",
    )
    async def rename_3d_model(ctx, title: str, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            named = await shelf.rename(found["id"], title)
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(named["id"])
        return ok({"model": {k: v for k, v in named.items() if k != "spec"}},
                  f"Renamed “{named['was']}” to “{named['title']}”.")

    @registry.add(
        "undo_3d_model",
        "Undo the last change to one of the 3D models.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
        }},
        permission="tasks.create",
        category="3d model undo back",
    )
    async def undo_3d_model(ctx, model: str = ""):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        try:
            back = await shelf.undo(found["id"])
        except models3d.ModelError as exc:
            return fail(str(exc))
        _show_on_screen(back["id"])
        return ok({"model": {k: v for k, v in back.items() if k != "spec"}},
                  f"Undid “{back['undone']}” on “{back['title']}”." if back.get("undone")
                  else f"Went back a version of “{back['title']}”.")

    @registry.add(
        "save_3d_model",
        "Save one of the 3D models as files on this PC, in Documents\\JARVIS 3D Models: STL (3D printing), "
        "OBJ (with colours) and GLB, or just the one format asked for.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name; empty = the latest"},
            "format": {"type": "string", "enum": ["all", "stl", "obj", "glb"]},
        }},
        permission="files.write",
        risk="low",                          # new files in its own folder in Documents
        category="3d model save export stl obj glb file print",
    )
    async def save_3d_model(ctx, model: str = "", format: str = "all"):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        formats = None if (format or "all") == "all" else [format]
        try:
            saved = await shelf.save(found["id"], formats)
        except models3d.ModelError as exc:
            return fail(str(exc))
        names = ", ".join(path.rsplit("\\", 1)[-1].rsplit("/", 1)[-1] for path in saved["files"])
        return ok(saved, f"Saved “{found['title']}” to {saved['folder']}: {names}.")

    @registry.add(
        "delete_3d_model",
        "Delete one of the 3D models JARVIS made (and its earlier versions). Asks first.",
        {"type": "object", "properties": {
            "model": {"type": "string", "description": "Which model, by name"},
        }, "required": ["model"]},
        permission="tasks.create",
        risk="high",
        confirm_summary=lambda a: f"Delete the 3D model “{a.get('model') or 'the latest one'}” and its earlier versions?",
        category="3d model delete remove",
    )
    async def delete_3d_model(ctx, model: str):
        shelf, found, problem = await _find(ctx, model)
        if problem:
            return problem
        gone = await shelf.delete(found["id"])
        audit = ctx.get("audit")
        if audit is not None:
            await audit.record("models3d.deleted", subject=gone["title"], detail={"id": gone["id"]})
        return ok(gone, f"Deleted the 3D model “{gone['title']}”.")
