"""JARVIS's own browser: a separate Chromium with a profile of its own.

Not the owner's Chrome -- no shared cookies, logins, history or extensions.
Its window is visible, so the owner can watch it work and, if a site needs
an account, sign in there themselves; that sign-in stays in this browser's
own profile (in JARVIS's data folder) and never touches their real browser.

"Open bbc.co.uk in your browser", "what does the page say?", "click Sign up
on the page", "type Denver in the search box on the page", "search for
flights to Denver in your browser", "close your browser".

JARVIS never types into a password field, and pressing anything that
submits, buys, sends, posts or confirms asks the owner first.
"""
from __future__ import annotations

import asyncio
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus

from ..core.util import truncate

logger = logging.getLogger("jarvis.own_browser")

_DOMAIN = re.compile(r"^(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?::\d+)?(?:/\S*)?$", re.I)
_SECRET_FIELDS = re.compile(r"password|passcode|card\s*number|cc-?num|cvv|cvc|security\s*code|ssn|"
                            r"social\s+security|iban|routing|account\s*number|one.time|otp", re.I)


def address_of(text: str) -> Optional[str]:
    """'bbc.co.uk', 'https://example.com/x' -> a URL; anything else -> None."""
    text = (text or "").strip().strip("<>\"'")
    if re.match(r"^(?:localhost|127\.0\.0\.1)(?::\d+)?(?:/\S*)?$", text, re.I):
        return "http://" + text
    if not _DOMAIN.match(text):
        return None
    return text if re.match(r"^https?://", text, re.I) else "https://" + text


def search_url(words: str) -> str:
    # kp=1: DuckDuckGo's strict safe search.
    return "https://duckduckgo.com/?kp=1&q=" + quote_plus(words)


def _refuse_blocked(route) -> None:
    """JARVIS's content filter, in its own browser: adult and 'nudify' sites don't load,
    whether opened, clicked, or redirected to."""
    from ..services.web_safety import blocked_url

    if blocked_url(route.request.url):
        logger.info("web filter: the browser refused a blocked site")
        route.abort("blockedbyclient")
    else:
        route.continue_()


class OwnBrowser:
    """Playwright's sync API on one thread of its own (it must stay on the thread that made it)."""

    def __init__(self, data_dir: Path, audit=None):
        self.profile = Path(data_dir) / "browser-profile"
        self.audit = audit
        self._pool: Optional[ThreadPoolExecutor] = None
        self._pw = None
        self._context = None
        self._page = None

    def available(self) -> Dict[str, Any]:
        try:
            import playwright.sync_api  # noqa: F401
        except ImportError:
            return {"ok": False, "reason": "Playwright isn't installed (pip install playwright, then "
                                           "`python -m playwright install chromium`)."}
        return {"ok": True}

    @property
    def is_open(self) -> bool:
        return self._context is not None

    async def _run(self, fn, *args):
        if self._pool is None:
            self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="own-browser")
        return await asyncio.get_event_loop().run_in_executor(self._pool, fn, *args)

    # -- runs on the browser's thread ----------------------------------------
    def _ensure(self):
        if self._context is not None:
            try:
                if self._page is None or self._page.is_closed():
                    pages = [p for p in self._context.pages if not p.is_closed()]
                    self._page = pages[-1] if pages else self._context.new_page()
                return self._page
            except Exception:
                self._shutdown()
        from playwright.sync_api import sync_playwright

        self.profile.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        self._context = self._pw.chromium.launch_persistent_context(
            str(self.profile), headless=False, no_viewport=True, accept_downloads=False,
            args=["--start-maximized", "--no-first-run", "--no-default-browser-check"])
        from ..services.web_safety import HOST_PATTERN

        self._context.route(HOST_PATTERN, _refuse_blocked)
        pages = self._context.pages
        self._page = pages[0] if pages else self._context.new_page()
        return self._page

    def _shutdown(self) -> None:
        for thing in (self._context, self._pw):
            try:
                if thing is self._context and thing is not None:
                    thing.close()
                elif thing is not None:
                    thing.stop()
            except Exception:
                pass
        self._context = self._pw = self._page = None

    def _view(self, page) -> Dict[str, Any]:
        """What's on the page now: its text, links, fields and buttons."""
        page.wait_for_load_state("domcontentloaded", timeout=15000)
        try:
            page.wait_for_load_state("networkidle", timeout=4000)
        except Exception:
            pass
        found = page.evaluate("""() => {
            const visible = el => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el);
                return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
            const label = el => (el.getAttribute('aria-label') || (el.labels && el.labels[0] && el.labels[0].innerText)
                || el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '').trim();
            const fields = [...document.querySelectorAll('input, textarea, select')].filter(visible)
                .filter(el => !['hidden','submit','button','image','reset'].includes((el.type||'').toLowerCase()))
                .slice(0, 25).map(el => ({label: label(el), type: (el.type || el.tagName).toLowerCase(),
                    value: (el.type || '').toLowerCase() === 'password' ? '' : (el.value || '').slice(0, 120)}));
            const buttons = [...document.querySelectorAll('button, [role=button], input[type=submit], input[type=button]')]
                .filter(visible).map(el => (el.innerText || el.value || el.getAttribute('aria-label') || '').replace(/\s+/g, ' ').trim())
                .filter(t => t && !/shift\s*\+/i.test(t)).slice(0, 40)
                .filter(Boolean);
            const links = [...document.querySelectorAll('a[href]')].filter(visible).slice(0, 150)
                .map(a => ({text: (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0, 80), href: a.href}))
                .filter(l => l.text);
            return {fields, buttons, links, text: (document.body ? document.body.innerText : '').slice(0, 20000)};
        }""")
        return {"url": page.url, "title": page.title(), **found}

    def _open(self, url: str) -> Dict[str, Any]:
        page = self._ensure()
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        return self._view(page)

    def _read(self) -> Dict[str, Any]:
        if self._context is None:
            raise RuntimeError("My browser isn't open. Say “open <a website> in your browser”.")
        return self._view(self._ensure())

    def _find_clickable(self, target: str):
        page = self._ensure()
        name = re.compile(re.escape(target.strip()), re.I)
        value = re.sub(r"[^\w '&-]", "", target.strip())
        for locator in (page.get_by_role("button", name=name), page.get_by_role("link", name=name),
                        page.get_by_role("tab", name=name), page.get_by_role("menuitem", name=name),
                        page.get_by_role("checkbox", name=name),
                        page.locator(f"input[type=submit][value*='{value}' i], input[type=button][value*='{value}' i]"),
                        page.get_by_text(name)):
            try:
                # Shops keep hidden copies of their buttons (one per layout): the visible one counts.
                for index in range(min(locator.count(), 8)):
                    element = locator.nth(index)
                    if element.is_visible():
                        return element
            except Exception:
                continue
        return None

    def _describe_target(self, target: str) -> Dict[str, Any]:
        """Before pressing: what it is, and whether it submits a form with secrets in it."""
        element = self._find_clickable(target)
        if element is None:
            return {"found": False}
        info = element.evaluate("""el => {
            const form = el.closest('form');
            const kind = (el.getAttribute('type') || '').toLowerCase();
            const secret = form ? [...form.querySelectorAll('input')].some(i => /password|cc-|card|cvc|cvv/i.test(
                (i.type||'') + ' ' + (i.name||'') + ' ' + (i.autocomplete||''))) : false;
            return {text: (el.innerText || el.value || el.getAttribute('aria-label') || '').trim().slice(0, 80),
                    submits: !!form && (kind === 'submit' || el.tagName === 'BUTTON' && kind !== 'button'),
                    secret};
        }""")
        return {"found": True, **info}

    def _click(self, target: str) -> Dict[str, Any]:
        element = self._find_clickable(target)
        if element is None:
            raise LookupError(f"There's nothing called “{target}” on the page.")
        element.click(timeout=10000)
        page = self._ensure()
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:
            pass
        return self._view(page)

    def _field(self, target: str):
        page = self._ensure()
        name = re.compile(re.escape(target.strip()), re.I) if target else None
        candidates = []
        if name is not None:
            candidates = [page.get_by_label(name), page.get_by_placeholder(name), page.get_by_role("textbox", name=name),
                          page.get_by_role("searchbox", name=name), page.get_by_role("combobox", name=name),
                          page.locator(f"input[name*='{target.strip()}' i], textarea[name*='{target.strip()}' i]")]
        else:
            candidates = [page.get_by_role("searchbox"), page.get_by_role("textbox"), page.locator("input:not([type=hidden])")]
        typeable = """el => (el.isContentEditable || el.tagName === 'TEXTAREA' || (el.tagName === 'INPUT' &&
                    !['hidden', 'submit', 'button', 'image', 'reset', 'checkbox', 'radio', 'file'].includes(
                        (el.type || '').toLowerCase())))"""
        for locator in candidates:
            try:
                # A label can name a form or a button too; only a real text field will do.
                for index in range(min(locator.count(), 6)):
                    element = locator.nth(index)
                    if element.is_visible() and element.evaluate(typeable):
                        return element
            except Exception:
                continue
        return None

    def _type(self, target: str, text: str, submit: bool) -> Dict[str, Any]:
        field = self._field(target)
        if field is None:
            raise LookupError(f"There's no “{target}” field on the page." if target else "There's no text box on the page.")
        kind = (field.get_attribute("type") or "").lower()
        hints = " ".join(filter(None, [kind, field.get_attribute("name"), field.get_attribute("autocomplete"),
                                       field.get_attribute("aria-label"), target]))
        if kind == "password" or _SECRET_FIELDS.search(hints):
            raise PermissionError("That's a password or payment field. JARVIS never types those; you can "
                                  "type it yourself in the browser window.")
        field.fill(text, timeout=10000)
        if submit:
            field.press("Enter")
        page = self._ensure()
        try:
            page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:
            pass
        return self._view(page)

    def _back(self) -> Dict[str, Any]:
        page = self._ensure()
        page.go_back(timeout=15000)
        return self._view(page)

    def _screenshot(self, path: str) -> str:
        page = self._ensure()
        page.screenshot(path=path, full_page=False)
        return path

    def _close(self) -> None:
        self._shutdown()

    # -- the async face ------------------------------------------------------
    async def open(self, url: str) -> Dict[str, Any]:
        view = await self._run(self._open, url)
        await self._record("browser.open", view["url"])
        return view

    async def read(self) -> Dict[str, Any]:
        return await self._run(self._read)

    async def describe_target(self, target: str) -> Dict[str, Any]:
        if self._context is None:
            raise RuntimeError("My browser isn't open. Say “open <a website> in your browser”.")
        return await self._run(self._describe_target, target)

    async def click(self, target: str) -> Dict[str, Any]:
        view = await self._run(self._click, target)
        await self._record("browser.click", target)
        return view

    async def type_text(self, target: str, text: str, submit: bool = False) -> Dict[str, Any]:
        if self._context is None:
            raise RuntimeError("My browser isn't open. Say “open <a website> in your browser”.")
        view = await self._run(self._type, target, text, submit)
        await self._record("browser.type", target or "text box", {"submitted": submit})
        return view

    async def back(self) -> Dict[str, Any]:
        return await self._run(self._back)

    async def screenshot(self, path: Path) -> str:
        return await self._run(self._screenshot, str(path))

    async def close(self) -> None:
        if self._pool is not None:
            await self._run(self._close)

    async def _record(self, event: str, subject: str, detail: Optional[Dict[str, Any]] = None) -> None:
        if self.audit is not None:
            try:
                await self.audit.record(event, subject=truncate(subject, 200), detail=detail or {})
            except Exception:
                pass


def page_summary(view: Dict[str, Any], text_chars: int = 2500) -> str:
    lines = [f"**{view.get('title') or 'Untitled'}** ({view.get('url')})"]
    text = " ".join((view.get("text") or "").split())
    if text:
        lines.append(truncate(text, text_chars))
    if view.get("fields"):
        lines.append("Fields: " + "; ".join(f"{f['label'] or f['type']}" + (f" = “{f['value']}”" if f["value"] else "")
                                            for f in view["fields"][:10]))
    if view.get("buttons"):
        lines.append("Buttons: " + ", ".join(b[:40] for b in view["buttons"][:15]))
    # The longer link texts are the ones that name something (a product, an article).
    named = [l["text"] for l in view.get("links") or [] if len(l.get("text") or "") >= 25]
    if named:
        lines.append("Links: " + " | ".join(t[:90] for t in named[:12]))
    return "\n".join(lines)
