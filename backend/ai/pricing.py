"""What each AI costs, so spending is counted for every provider (2.1).

Before this only Claude was priced; every other provider was written down as $0. Now each reply is
priced from the provider's published list price per million tokens (input and output), looked up by
the longest matching model-name prefix. Local models (Ollama, a local server) cost nothing.

TABLE holds the prices read on the providers' own pricing pages on PRICES_CHECKED. OLDER holds the
last list prices of models those pages no longer show (retired, renamed or "contact sales"): still
used, but marked as estimates. All are list prices without caching discounts, batch or off-peak prices
or free tiers, so the provider's own bill is the real figure. The owner can give their own price for any
model (settings "spending" -> "prices"), which wins over the table -- that's also how a custom
OpenAI-compatible server gets a price, since nothing here can know it. JARVIS says when the table is
more than STALE_AFTER_DAYS old (ai/spending.py).
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, Mapping, Optional, Tuple

PRICES_CHECKED = date(2026, 12, 16)          # the day TABLE was read from the providers' pricing pages
PRICES_AS_OF = f"{PRICES_CHECKED:%B} {PRICES_CHECKED.day}, {PRICES_CHECKED.year}"
STALE_AFTER_DAYS = 90
LOCAL = frozenset({"ollama", "local_server", "local"})

Price = Tuple[float, float]

# provider -> {model-name prefix: (USD per million input tokens, per million output tokens)}.
# The longest prefix that matches (in TABLE or OLDER) wins, so "claude-opus-4-5" beats "claude-opus-4".
TABLE: Dict[str, Dict[str, Price]] = {
    # platform.claude.com/docs/en/about-claude/pricing
    "anthropic": {
        "claude-fable-5": (10.00, 50.00), "claude-fable-5-1": (10.00, 50.00), "claude-fable-5-2": (8.00, 40.00),
        "claude-mythos-5": (10.00, 50.00), "claude-mythos-5-1": (10.00, 50.00), "claude-mythos-5-2": (8.00, 40.00),
        "claude-opus-5": (5.00, 25.00), "claude-opus-5-5": (4.00, 20.00),
        "claude-opus-4": (15.00, 75.00), "claude-opus-4-5": (5.00, 25.00), "claude-opus-4-6": (5.00, 25.00),
        "claude-opus-4-7": (5.00, 25.00), "claude-opus-4-8": (5.00, 25.00),
        "claude-sonnet-5": (2.00, 10.00), "claude-sonnet-5-5": (2.00, 10.00), "claude-sonnet-4": (3.00, 15.00),
        "claude-haiku-5-5": (0.10, 0.50), "claude-haiku-4": (1.00, 5.00),
    },
    # developers.openai.com/api/docs/pricing (Standard tier; the short-context price where there are two)
    "openai": {
        "gpt-6.3-astra": (8.00, 40.00), "gpt-6.2-astra": (8.00, 40.00), "gpt-6-astra": (10.00, 50.00),
        "gpt-6.2-sol": (2.00, 10.00), "gpt-6.1-sol": (2.00, 10.00), "gpt-6-sol": (2.00, 10.00),
        "gpt-6.1-terra": (1.00, 5.00), "gpt-6-luna": (0.10, 0.50),
        "gpt-5.6-sol": (5.00, 30.00), "gpt-5.6-terra": (2.00, 12.00), "gpt-5.6-luna": (0.20, 1.20),
        "gpt-5.5": (5.00, 30.00), "gpt-5.5-pro": (30.00, 180.00), "gpt-5.4": (2.50, 15.00),
        "gpt-5.4-pro": (30.00, 180.00), "gpt-5.4-mini": (0.75, 4.50), "gpt-5.4-nano": (0.20, 1.25),
        "gpt-5.3-codex": (1.75, 14.00), "gpt-5.2": (1.75, 14.00), "gpt-5.2-pro": (21.00, 168.00),
        "gpt-5.1": (1.25, 10.00), "gpt-5-search-api": (1.25, 10.00), "chat-latest": (5.00, 30.00),
        "gpt-4.1": (2.00, 8.00), "gpt-4.1-mini": (0.40, 1.60), "gpt-4o": (2.50, 10.00), "gpt-4o-mini": (0.15, 0.60),
    },
    # ai.google.dev/gemini-api/docs/pricing (paid tier, prompts up to 200k tokens)
    "gemini": {
        "gemini-4-carbon": (4.00, 20.00), "gemini-4-neon": (3.00, 15.00), "gemini-4-hydrogen": (1.50, 7.50),
        "gemini-3.8-flash": (0.75, 3.75), "gemini-3.6-flash": (0.75, 3.75), "gemini-3.5-flash-lite": (0.30, 2.50),
        "gemini-3.1-pro": (2.00, 12.00), "gemini-3.1-flash-lite": (0.25, 1.50), "gemini-3-flash": (0.50, 3.00),
        "gemini-omni-1.2-flash": (1.50, 9.00), "gemini-2.5-flash-lite": (0.10, 0.40),
    },
    # console.groq.com/docs/models
    "groq": {
        "openai/gpt-oss-120b": (0.33, 0.71), "openai/gpt-oss-20b": (0.17, 0.36),
        "openai/gpt-oss-safeguard-20b": (0.17, 0.36), "qwen/qwen3.8-27b": (0.80, 4.00),
    },
    # docs.mistral.ai/inference/pricing (Standard)
    "mistral": {
        "mistral-large": (0.70, 2.10), "mistral-small": (0.15, 0.60), "ministral-14b": (0.20, 0.20),
        "ministral-8b": (0.15, 0.15), "ministral-3b": (0.10, 0.10), "open-mistral-7b": (0.25, 0.25),
        "magistral-medium": (2.00, 5.00), "magistral-small": (0.50, 1.50),
    },
    # docs.grok.com/docs/models (prompts under 200k tokens)
    "xai": {
        "grok-4.7": (2.00, 6.00), "grok-4.6": (2.00, 6.00), "grok-4.5": (2.00, 6.00), "grok-4.3": (1.25, 2.50),
        "grok-4.20": (1.25, 2.50),
    },
    # api-docs.deepseek.com/quick_start/pricing: the peak price (off-peak is half; the time of day isn't kept)
    "deepseek": {
        "deepseek-flash": (0.30, 1.20), "deepseek-v4-flash": (0.30, 1.20), "deepseek-v4-pro": (1.32, 3.96),
    },
    # together.ai/pricing names its models but not their API names, so none are matched here: its models
    # are priced from OLDER or TYPICAL (marked as estimates), or the owner's own price.
    "together": {},
}

# Last list prices of models the pricing pages no longer show: used, but marked as estimates.
OLDER: Dict[str, Dict[str, Price]] = {
    "anthropic": {
        "claude-3-7-sonnet": (3.00, 15.00), "claude-3-5-sonnet": (3.00, 15.00), "claude-3-5-haiku": (0.80, 4.00),
        "claude-3-haiku": (0.25, 1.25), "claude-3-opus": (15.00, 75.00),
    },
    "openai": {
        "gpt-5": (1.25, 10.00), "gpt-5-mini": (0.25, 2.00), "gpt-5-nano": (0.05, 0.40), "gpt-5-pro": (15.00, 120.00),
        "gpt-4.1-nano": (0.10, 0.40), "gpt-4-turbo": (10.00, 30.00), "gpt-4": (30.00, 60.00),
        "gpt-3.5-turbo": (0.50, 1.50), "o1": (15.00, 60.00), "o1-mini": (1.10, 4.40), "o3": (2.00, 8.00),
        "o3-mini": (1.10, 4.40), "o3-pro": (20.00, 80.00), "o4-mini": (1.10, 4.40),
        "gpt-oss-120b": (0.15, 0.60), "gpt-oss-20b": (0.05, 0.20),
    },
    "gemini": {
        "gemini-3-pro": (2.00, 12.00), "gemini-2.5-pro": (1.25, 10.00), "gemini-2.5-flash": (0.30, 2.50),
        "gemini-2.0-flash": (0.10, 0.40), "gemini-2.0-flash-lite": (0.075, 0.30),
        "gemini-1.5-pro": (1.25, 5.00), "gemini-1.5-flash": (0.075, 0.30), "gemma": (0.0, 0.0),
    },
    "groq": {                                 # Llama on Groq is "contact sales" now
        "llama-3.3-70b": (0.59, 0.79), "llama-3.1-8b": (0.05, 0.08), "meta-llama/llama-4-scout": (0.11, 0.34),
        "meta-llama/llama-4-maverick": (0.20, 0.60), "qwen/qwen3-32b": (0.29, 0.59),
        "moonshotai/kimi-k2": (1.00, 3.00), "deepseek-r1-distill-llama-70b": (0.75, 0.99), "gemma2-9b": (0.20, 0.20),
    },
    "mistral": {
        "mistral-large-24": (2.00, 6.00), "mistral-small-24": (0.10, 0.30), "mistral-small-25": (0.10, 0.30),
        "mistral-medium": (0.40, 2.00), "codestral": (0.30, 0.90), "open-mistral-nemo": (0.15, 0.15),
        "pixtral-large": (2.00, 6.00), "devstral-small": (0.10, 0.30), "devstral-medium": (0.40, 2.00),
    },
    "xai": {
        "grok-4": (3.00, 15.00), "grok-4-fast": (0.20, 0.50), "grok-4-1-fast": (0.20, 0.50), "grok-3": (3.00, 15.00),
        "grok-3-mini": (0.30, 0.50), "grok-code-fast": (0.20, 1.50), "grok-2": (2.00, 10.00),
    },
    "deepseek": {"deepseek-chat": (0.28, 0.42), "deepseek-reasoner": (0.28, 0.42)},
    "together": {
        "meta-llama/llama-3.3-70b": (0.88, 0.88), "meta-llama/meta-llama-3.1-8b": (0.18, 0.18),
        "meta-llama/llama-4-maverick": (0.27, 0.85), "meta-llama/llama-4-scout": (0.18, 0.59),
        "deepseek-ai/deepseek-v3": (1.25, 1.25), "deepseek-ai/deepseek-r1": (3.00, 7.00),
        "qwen/qwen2.5-72b": (1.20, 1.20), "qwen/qwen3": (0.20, 0.60), "openai/gpt-oss-120b": (0.15, 0.60),
        "openai/gpt-oss-20b": (0.05, 0.20),
    },
}

# Prices the pages say will change on a date: (provider, prefix) -> (from, new price).
CHANGES: Dict[Tuple[str, str], Tuple[date, Price]] = {
    ("gemini", "gemini-3.8-flash"): (date(2027, 1, 1), (1.50, 7.50)),
    ("gemini", "gemini-3.6-flash"): (date(2027, 1, 1), (1.50, 7.50)),
}

# Long prompts cost more on some models: (provider, prefix) -> (prompt tokens over which, price).
LONG: Dict[Tuple[str, str], Tuple[int, Price]] = {
    ("anthropic", "claude-haiku-5-5"): (100_000, (0.50, 2.50)),
    ("xai", "grok-4.7"): (200_000, (4.00, 12.00)), ("xai", "grok-4.6"): (200_000, (4.00, 12.00)),
    ("xai", "grok-4.5"): (200_000, (4.00, 12.00)), ("xai", "grok-4.3"): (200_000, (2.50, 5.00)),
    ("xai", "grok-4.20"): (200_000, (2.50, 5.00)),
}

# A provider's typical price, for one of its models not in the tables (marked as an estimate).
TYPICAL: Dict[str, Price] = {
    "anthropic": (3.00, 15.00), "openai": (2.50, 10.00), "gemini": (0.75, 3.75), "groq": (0.59, 0.79),
    "mistral": (0.70, 2.10), "xai": (3.00, 15.00), "deepseek": (0.30, 1.20), "together": (0.88, 0.88),
}
# OpenRouter names models "vendor/model"; the vendor's own price is the estimate.
_OPENROUTER_VENDORS = {"anthropic": "anthropic", "openai": "openai", "google": "gemini", "x-ai": "xai",
                       "mistralai": "mistral", "deepseek": "deepseek", "meta-llama": "together", "qwen": "together"}
_GUESS = (("claude", "anthropic"), ("gpt-", "openai"), ("o1", "openai"), ("o3", "openai"), ("o4", "openai"),
          ("chat-latest", "openai"), ("gemini", "gemini"), ("grok", "xai"), ("mistral", "mistral"),
          ("ministral", "mistral"), ("codestral", "mistral"), ("magistral", "mistral"), ("devstral", "mistral"),
          ("open-mistral", "mistral"), ("deepseek", "deepseek"))


def _today() -> date:
    return date.today()


def prices_age_days(today: Optional[date] = None) -> int:
    """How many days ago the table was checked against the providers' pages."""
    return ((today or _today()) - PRICES_CHECKED).days


def guess_provider(model: str) -> str:
    """Which provider a model name belongs to, for rows written before the provider was recorded."""
    name = (model or "").lower().split("/")[-1]
    for start, provider in _GUESS:
        if name.startswith(start):
            return provider
    return ""


def _normal(model: str) -> str:
    name = (model or "").strip().lower()
    if name.startswith("models/"):
        name = name[len("models/"):]
    return name


def _lookup(provider: str, model: str) -> Optional[Tuple[Price, str, bool]]:
    """(price, prefix, checked) for the longest matching prefix in TABLE or OLDER; None when none matches."""
    name = _normal(model)
    if provider == "anthropic":
        name = name.replace(".", "-")
    best: Optional[Tuple[Price, str, bool]] = None
    for table, checked in ((TABLE, True), (OLDER, False)):
        for prefix, price in (table.get(provider) or {}).items():
            if name.startswith(prefix) and (best is None or len(prefix) > len(best[1])):
                best = (price, prefix, checked)
    if best is not None:
        change = CHANGES.get((provider, best[1]))
        if change is not None and _today() >= change[0]:
            best = (change[1], best[1], best[2])
    return best


def price_for(provider: str, model: str,
              overrides: Optional[Mapping[str, Any]] = None) -> Tuple[Optional[Price], str]:
    """(USD per million in, out) and where it came from: free, yours, published, estimated or unknown."""
    price, basis, _ = _price(provider, model, overrides)
    return price, basis


def _price(provider: str, model: str,
           overrides: Optional[Mapping[str, Any]] = None) -> Tuple[Optional[Price], str, Optional[Tuple[str, str]]]:
    provider = (provider or "").lower()
    if provider in LOCAL or provider == "claude_login":     # the owner's Claude plan, through Claude Code: not per use
        return (0.0, 0.0), "free", None
    for key in (model or "", _normal(model)):
        mine = (overrides or {}).get(key)
        if isinstance(mine, Mapping):
            try:
                return (max(0.0, float(mine.get("in", 0))), max(0.0, float(mine.get("out", 0)))), "yours", None
            except (TypeError, ValueError):
                pass
    if provider in ("cloud", ""):
        provider = guess_provider(model)
    if provider == "openrouter":
        name = _normal(model)
        if name.endswith(":free"):
            return (0.0, 0.0), "published", None
        vendor, _, rest = name.partition("/")
        target = _OPENROUTER_VENDORS.get(vendor)
        if not target:
            return None, "unknown", None
        found = _lookup(target, rest if target != "together" else name)
        if found is not None:
            return found[0], "estimated", None   # OpenRouter's price is close to the maker's, not the same
        return (TYPICAL[target], "estimated", None) if target in TYPICAL else (None, "unknown", None)
    found = _lookup(provider, model)
    if found is not None:
        price, prefix, checked = found
        basis = "free" if price == (0.0, 0.0) else ("published" if checked else "estimated")
        return price, basis, (provider, prefix)
    if provider in TYPICAL:
        return TYPICAL[provider], "estimated", None
    return None, "unknown", None


def cost(provider: str, model: str, tokens_in: int, tokens_out: int,
         overrides: Optional[Mapping[str, Any]] = None) -> Tuple[float, str]:
    """What one reply cost in USD, and how sure that is (see price_for). A long prompt on a model that
    charges more for one is priced at that rate."""
    price, basis, key = _price(provider, model, overrides)
    if price is None:
        return 0.0, basis
    tokens_in, tokens_out = max(0, int(tokens_in)), max(0, int(tokens_out))
    long = LONG.get(key) if key is not None else None
    if long is not None and tokens_in > long[0]:
        price = long[1]
    return tokens_in / 1e6 * price[0] + tokens_out / 1e6 * price[1], basis
