"""Web search, page reading and weather."""
from __future__ import annotations

from typing import List, Optional

from .registry import ToolRegistry, fail, ok


def register(registry: ToolRegistry) -> None:

    @registry.add(
        "web_search",
        "Search the web. Returns titles, URLs and snippets. For anything needing more than a quick "
        "look-up, queue a 'research' background task instead.",
        {"type": "object", "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer"},
        }, "required": ["query"]},
        permission="web.search",
        category="web",
        timeout=45.0,
    )
    async def web_search(ctx, query: str, max_results: int = 6):
        web = ctx.get("web")
        try:
            # Small models ask for one result and then answer from it; one
            # result is how a question gets answered by the wrong page.
            results = await web.search(query, max(6, min(int(max_results or 6), 12)))
        except RuntimeError as exc:
            return fail(str(exc))
        if not results:
            return ok({"results": []}, f"No results for '{query}'.")
        return ok({"query": query, "results": results}, f"{len(results)} result(s).")

    # ==================================================================
    @registry.add(
        "live_lookup",
        "Look up today's facts and read the articles: who is favoured or projected to win a "
        "game, the odds, a score, the latest news on something, a price. Returns the "
        "sentences that answer the question, with their source and date.",
        {"type": "object", "properties": {
            "question": {"type": "string", "description": "The question, in the user's words"},
        }, "required": ["question"]},
        permission="web.search",
        category="web",
        timeout=60.0,
    )
    async def live_lookup(ctx, question: str):
        from ...services.live_lookup import as_context, look_up

        found = await look_up(ctx.get("web"), question)
        if not found["pages"] and not found["results"]:
            return fail(f"Nothing came up for '{found['query']}'.")
        read = len(found["pages"])
        sources = ", ".join(page["source"] for page in found["pages"]) or "headlines only"
        # Plain text, not JSON: a small model reads sentences far better than
        # escaped strings, and screening still wraps anything a page tried.
        from datetime import datetime
        today = datetime.now().strftime("%A %d %B %Y")       # so "an earlier day" means something
        # The articles read, for the screen to list under the answer as
        # links -- so an answer can be checked, not just believed.
        read_pages = [{"title": page["title"], "url": page["url"], "source": page["source"]}
                      for page in found["pages"] if str(page["url"]).startswith(("https://", "http://"))]
        return ok(as_context(found, today), f"Read {read} article(s) for '{found['query']}': {sources}.",
                  sources=read_pages)

    # ==================================================================
    def _loosens(wanted: Optional[str]) -> bool:
        """A level below the one in force (strict -> light)."""
        from ...services import web_safety

        chosen = web_safety.level_named(wanted or "")
        if chosen is None:
            return False
        current = web_safety.level()
        rank = {name: n for n, name in enumerate(web_safety.LEVEL_ORDER)}
        if current == "custom":
            return not set(web_safety.enabled()) <= set(web_safety.LEVELS[chosen])
        return rank[chosen] < rank[current]

    async def _filter_save(ctx, names) -> List[str]:
        from ...services import web_safety

        now_on = web_safety.set_enabled(names)
        store = ctx.get("settings_store")
        if store is not None:
            await store.set("web_filter", {"on": now_on, "level": web_safety.level()})
        return now_on

    def _filter_said(now_on: List[str]) -> str:
        from ...services import web_safety

        off = [name for name in web_safety.CATEGORIES if name not in now_on]
        level = web_safety.level()
        return ((f"My web filter is on {level.title()}. " if level != "custom" else "")
                + "It blocks: " + "; ".join(f"{name} ({web_safety.CATEGORIES[name]})" for name in now_on)
                + "." + (f" Not blocked: {', '.join(off)}." if off else "")
                + " It covers web searches, pages I read, research sources and my own browser.")

    def _categories(words: str) -> List[str]:
        from ...services import web_safety

        low = (words or "").lower()
        aliases = {"adult": ("adult", "sex", "porn", "nud", "explicit", "nsfw"),
                   "weapons": ("weapon", "gun", "firearm", "ammo"),
                   "gore": ("gore", "violen", "shock", "graphic"),
                   "gambling": ("gambl", "bet", "casino", "odds")}
        return [name for name in web_safety.CATEGORIES if any(a in low for a in aliases[name])]

    @registry.add(
        "content_filter",
        "Show what JARVIS's web content filter blocks, set how strict it is (light: adult sites; standard: "
        "also gore and weapons shops; strict: also gambling), or turn a category ON. 'what does your filter "
        "block?', 'make the filter strict', 'turn on the gambling filter'. Lowering the level asks first.",
        {"type": "object", "properties": {
            "turn_on": {"type": "string", "description": "Category to start blocking, if any"},
            "level": {"type": "string", "enum": ["", "light", "standard", "strict"]},
        }},
        permission="web.search",
        category="filter block blocked content safe search inappropriate web strict light standard level",
        # Stricter is safe; looser takes away a protection, so it asks.
        risk_for=lambda ctx, a: "high" if _loosens(a.get("level")) else "low",
    )
    async def content_filter(ctx, turn_on: str = "", level: str = ""):
        from ...services import web_safety

        chosen = web_safety.level_named(level) if level else None
        if level and chosen is None:
            return fail("The filter levels are light, standard and strict.")
        if chosen:
            now_on = await _filter_save(ctx, list(web_safety.LEVELS[chosen]))
            return ok({"on": now_on, "level": chosen}, _filter_said(now_on))
        if turn_on:
            wanted = _categories(turn_on)
            if not wanted:
                return fail(f"I don't have a “{turn_on}” filter. I can block: "
                            + ", ".join(web_safety.CATEGORIES) + ".")
            now_on = await _filter_save(ctx, web_safety.enabled() + wanted)
            return ok({"on": now_on}, f"Now blocking {', '.join(wanted)}. " + _filter_said(now_on))
        return ok({"on": web_safety.enabled()}, _filter_said(web_safety.enabled()))

    @registry.add(
        "content_filter_off",
        "Stop blocking one category in JARVIS's web content filter (weapons, gore or gambling). "
        "The adult filter always stays on. Asks the owner first.",
        {"type": "object", "properties": {
            "category": {"type": "string", "description": "weapons, gore or gambling"},
        }, "required": ["category"]},
        permission="web.search",
        risk="high",                         # takes away a protection: asks, as it says
        confirm_summary=lambda args: f"Stop filtering {args.get('category', '?')} out of web results and pages?",
        category="filter unblock allow content web",
    )
    async def content_filter_off(ctx, category: str):
        from ...services import web_safety

        wanted = _categories(category)
        if not wanted:
            return fail(f"I don't have a “{category}” filter. The ones that can be turned off: "
                        + ", ".join(n for n in web_safety.CATEGORIES if n != web_safety.ALWAYS_ON) + ".")
        if web_safety.ALWAYS_ON in wanted:
            return fail("The adult and 'nudify' filter always stays on.")
        now_on = await _filter_save(ctx, [name for name in web_safety.enabled() if name not in wanted])
        return ok({"on": now_on}, f"Stopped blocking {', '.join(wanted)}. " + _filter_said(now_on))

    # ==================================================================
    @registry.add(
        "news_search",
        "Search recent news articles on a topic.",
        {"type": "object", "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer"},
        }, "required": ["query"]},
        permission="web.search",
        category="web",
        timeout=45.0,
    )
    async def news_search(ctx, query: str, max_results: int = 8):
        try:
            results = await ctx.get("web").news(query, min(max_results, 15))
        except RuntimeError as exc:
            return fail(str(exc))
        return ok({"query": query, "articles": results}, f"{len(results)} article(s).")

    # ==================================================================
    @registry.add(
        "read_webpage",
        "Fetch a web page and return its readable text. Use after web_search to actually read a source.",
        {"type": "object", "properties": {
            "url": {"type": "string"},
            "max_chars": {"type": "integer"},
        }, "required": ["url"]},
        permission="web.fetch",
        category="web",
        timeout=60.0,
    )
    async def read_webpage(ctx, url: str, max_chars: int = 8000):
        result = await ctx.get("web").fetch(url, min(max_chars, 20000))
        if not result.get("ok"):
            return fail(f"Couldn't read {url}: {result.get('error')}")
        return ok(
            {"url": result["url"], "title": result["title"], "text": result["text"],
             "truncated": result["truncated"]},
            f"Read '{result['title']}' ({result['chars']} characters).",
        )

    # ==================================================================
    @registry.add(
        "weather",
        "Current conditions and a five-day forecast for any location. Works with no account.",
        {"type": "object", "properties": {
            "location": {"type": "string", "description": "City name; omit to use the configured default"},
            "include_forecast": {"type": "boolean"},
        }},
        permission="web.fetch",
        category="information",
        timeout=30.0,
    )
    async def weather(ctx, location: str = "", include_forecast: bool = False):
        service = ctx.get("weather")
        if service is None:
            return fail("Weather service unavailable.")
        result = await service.current(location or None)
        if not result.get("ok"):
            return fail(result.get("message", "Weather unavailable."))
        payload = {
            "location": result["location"],
            "conditions": result["conditions"],
            "temperature": result["temperature"],
            "feels_like": result["feels_like"],
            "humidity": result["humidity"],
            "wind_speed": result["wind_speed"],
            "unit": result["unit"],
        }
        if include_forecast:
            payload["forecast"] = result["forecast"]
            payload["sunrise"] = result["sunrise"]
            payload["sunset"] = result["sunset"]
        summary = result["summary"]
        alerts = ctx.get("weather_alerts")
        if alerts is not None and not location:
            warned = alerts.brief()                  # 3.0: a warning that's out, from the last check
            if warned:
                payload["alerts"] = warned
                summary = f"{summary}. {warned}"
        return ok(payload, summary)

    # ==================================================================
    @registry.add(
        "calculate",
        "Evaluate a mathematical expression precisely. Use this instead of doing arithmetic in your head.",
        {"type": "object", "properties": {
            "expression": {"type": "string", "description": "e.g. '(1920*1080)/1e6' or 'sqrt(2)*17'"}
        }, "required": ["expression"]},
        category="information",
    )
    async def calculate(ctx, expression: str):
        import ast
        import math
        import operator

        operators = {
            ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
            ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
            ast.FloorDiv: operator.floordiv, ast.USub: operator.neg, ast.UAdd: operator.pos,
        }
        functions = {
            name: getattr(math, name)
            for name in ("sqrt", "sin", "cos", "tan", "log", "log10", "log2", "exp", "floor",
                         "ceil", "fabs", "degrees", "radians", "atan", "asin", "acos")
        }
        functions.update({"abs": abs, "round": round, "min": min, "max": max, "sum": sum})
        constants = {"pi": math.pi, "e": math.e, "tau": math.tau}

        def evaluate(node):
            if isinstance(node, ast.Expression):
                return evaluate(node.body)
            if isinstance(node, ast.Constant):
                if isinstance(node.value, (int, float)):
                    return node.value
                raise ValueError("Only numbers are allowed.")
            if isinstance(node, ast.BinOp) and type(node.op) in operators:
                left, right = evaluate(node.left), evaluate(node.right)
                if isinstance(node.op, ast.Pow) and isinstance(right, (int, float)) and abs(right) > 1000:
                    raise ValueError("that power is too big to work out")     # 9**9**9 would hang JARVIS
                return operators[type(node.op)](left, right)
            if isinstance(node, ast.UnaryOp) and type(node.op) in operators:
                return operators[type(node.op)](evaluate(node.operand))
            if isinstance(node, ast.Name) and node.id in constants:
                return constants[node.id]
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                function = functions.get(node.func.id)
                if function is None:
                    raise ValueError(f"Unknown function '{node.func.id}'.")
                return function(*[evaluate(a) for a in node.args])
            if isinstance(node, (ast.Tuple, ast.List)):
                return [evaluate(e) for e in node.elts]
            raise ValueError("Unsupported expression.")

        try:
            tree = ast.parse(expression, mode="eval")
            value = evaluate(tree)
        except (SyntaxError, ValueError, TypeError, ZeroDivisionError, OverflowError) as exc:
            return fail(f"Couldn't evaluate that: {exc}")
        return ok({"expression": expression, "result": value}, f"{expression} = {value}")
