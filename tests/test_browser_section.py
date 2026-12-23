"""2.0 spec section 5, the browser: Chrome and Edge together, bookmarks,
history, downloads, fake-site warnings and form filling."""
from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from backend.ai.tools import build_registry
from backend.ai.tools import browser_data_tools
from backend.ai.tools.browser_tools import browser_said
from backend.integrations.browser_extension import BrowserExtension, kind_of
from backend.integrations.own_browser import field_kind, plan_fill
from backend.services import site_check
from backend.services.browser_watch import BrowserWatch


class _Asked:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def request(self, tool, summary, detail=None, risk="medium", conversation_id=None, task_id=None,
                      timeout=0, always=False, source=""):
        self.asked.append({"tool": tool, "summary": summary, "detail": detail or {}, "always": always})
        return self.answer


class _Socket:
    """A browser on the other end: answers each question with what `answers` says for its op."""

    def __init__(self, answers=None):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent = []
        self.answers = answers or {}
        self.closed = False

    async def send_text(self, text):
        message = json.loads(text)
        self.sent.append(message)
        if "op" in message:
            data = self.answers.get(message["op"], {})
            if isinstance(data, Exception):
                await self.inbox.put(json.dumps({"id": message["id"], "ok": False, "error": str(data)}))
            elif data is not None:
                await self.inbox.put(json.dumps({"id": message["id"], "ok": True, "data": data}))

    async def receive_text(self):
        text = await self.inbox.get()
        if text is None:
            raise ConnectionError("gone")
        return text

    async def close(self):
        self.closed = True
        await self.inbox.put(None)


async def _connect(extension, socket, label, pairing):
    task = asyncio.ensure_future(extension.serve(socket, label, pairing))
    await asyncio.sleep(0)
    return task


# -- pairing Chrome and Edge ------------------------------------------------------------------------

def test_a_one_browser_pairing_from_before_still_works(tmp_path):
    token = "old-token"
    (tmp_path / "extension.json").write_text(json.dumps({
        "token_sha256": hashlib.sha256(token.encode()).hexdigest(), "origin": "chrome-extension://abc",
        "name": "Chrome", "paired_at": "2026-11-01T10:00:00"}), encoding="utf-8")
    extension = BrowserExtension(tmp_path)
    assert extension.paired() and extension.check(token, "chrome-extension://abc")
    assert extension.status()["browsers"][0]["name"] == "Chrome"


def test_chrome_and_edge_pair_with_keys_of_their_own(tmp_path):
    extension = BrowserExtension(tmp_path)
    chrome = extension.ask_to_pair("chrome-extension://abc", "Chrome")
    extension.decide(chrome["request_id"], True)
    chrome_key = extension.collect(chrome["request_id"], "chrome-extension://abc")["token"]
    # Both browsers can load the unpacked extension under the same id.
    edge = extension.ask_to_pair("chrome-extension://abc", "Edge")
    assert edge["new"] and edge["name"] == "Edge"
    extension.decide(edge["request_id"], True)
    edge_key = extension.collect(edge["request_id"], "chrome-extension://abc")["token"]
    assert extension.which(chrome_key, "chrome-extension://abc")["name"] == "Chrome"
    assert extension.which(edge_key, "chrome-extension://abc")["name"] == "Edge"
    # Chrome pairing again replaces Chrome's key, and leaves Edge's alone.
    code = extension.start_pairing()
    new_chrome = extension.pair(code, "chrome-extension://abc", "Chrome")
    assert not extension.check(chrome_key, "chrome-extension://abc")
    assert extension.check(new_chrome, "chrome-extension://abc") and extension.check(edge_key, "chrome-extension://abc")
    assert sorted(b["name"] for b in extension.status()["browsers"]) == ["Chrome", "Edge"]
    stored = (tmp_path / "extension.json").read_text(encoding="utf-8")
    assert new_chrome not in stored and edge_key not in stored, "only hashes are kept"


def test_which_browser_a_label_is():
    assert kind_of("Edg/131.0.2903.70") == "edge" and kind_of("Edge") == "edge"
    assert kind_of("Chrome/131.0.6778.86") == "chrome" and kind_of("") == "chrome"


async def test_jarvis_asks_the_browser_you_used_last_and_searches_both(tmp_path):
    extension = BrowserExtension(tmp_path)
    chrome = _Socket({"tabs": {"tabs": [{"id": 1, "title": "Chrome tab"}]}})
    edge = _Socket({"tabs": {"tabs": [{"id": 7, "title": "Edge tab"}]}})
    tasks = [await _connect(extension, chrome, "Chrome/131", "p-c"), await _connect(extension, edge, "Edg/131", "p-e")]
    assert (await extension.ask("tabs"))["via"] == "Edge", "the one that connected last"
    await chrome.inbox.put(json.dumps({"type": "focus"}))
    await asyncio.sleep(0.01)
    assert (await extension.ask("tabs"))["via"] == "Chrome", "switched to Chrome"
    assert (await extension.ask("tabs", browser="edge"))["via"] == "Edge", "named outright"
    both = await extension.ask_all("tabs")
    assert [a["browser"] for a in both] == ["Chrome", "Edge"]
    assert extension.status()["browser"] == "Chrome"
    for task in tasks:
        task.cancel()


async def test_one_browser_closing_doesnt_fail_the_other(tmp_path):
    extension = BrowserExtension(tmp_path)
    chrome = _Socket({"tabs": None})              # never answers
    edge = _Socket({"tabs": {"tabs": []}})
    tasks = [await _connect(extension, chrome, "Chrome/131", "p-c"), await _connect(extension, edge, "Edg/131", "p-e")]
    waiting = asyncio.ensure_future(extension.ask("tabs", browser="chrome"))
    await asyncio.sleep(0.01)
    await chrome.close()
    with pytest.raises(ConnectionError, match="Chrome disconnected"):
        await waiting
    assert (await extension.ask("tabs"))["via"] == "Edge"
    for task in tasks:
        task.cancel()


async def test_forgetting_one_browser_closes_only_it(tmp_path):
    extension = BrowserExtension(tmp_path)
    keys = {}
    for name in ("Chrome", "Edge"):
        asked = extension.ask_to_pair("chrome-extension://abc", name)
        extension.decide(asked["request_id"], True)
        keys[name] = extension.collect(asked["request_id"], "chrome-extension://abc")["token"]
    ids = {b["name"]: b["id"] for b in extension.status()["browsers"]}
    chrome, edge = _Socket(), _Socket()
    tasks = [await _connect(extension, chrome, "Chrome/131", ids["Chrome"]),
             await _connect(extension, edge, "Edg/131", ids["Edge"])]
    assert extension.unpair(ids["Chrome"]) == 1
    await asyncio.sleep(0.01)
    assert chrome.closed and not edge.closed
    assert not extension.check(keys["Chrome"], "chrome-extension://abc")
    assert extension.check(keys["Edge"], "chrome-extension://abc")
    for task in tasks:
        task.cancel()


def test_not_connected_says_what_to_do(tmp_path):
    extension = BrowserExtension(tmp_path)
    with pytest.raises(ConnectionError, match="Chrome or Edge"):
        asyncio.run(extension.ask("tabs"))          # no get_event_loop(): newer Pythons have no loop to get


# -- what the extension says by itself ----------------------------------------------------------------

class _Notes:
    def __init__(self):
        self.made = []

    async def create(self, title, body="", priority="normal", source="jarvis", action=None, say=""):
        self.made.append({"title": title, "body": body, "priority": priority, "source": source})
        return {}


async def test_a_page_address_is_checked_and_answered(tmp_path):
    extension = BrowserExtension(tmp_path)
    notes = _Notes()
    BrowserWatch({"notifications": notes}).wire(extension)
    socket = _Socket()
    task = await _connect(extension, socket, "Chrome/131", "p-c")
    await socket.inbox.put(json.dumps({"type": "site", "id": "s1", "url": "https://paypa1.com", "password": True}))
    await socket.inbox.put(json.dumps({"type": "site", "id": "s2", "url": "https://paypa1.com", "password": True}))
    await socket.inbox.put(json.dumps({"type": "site", "id": "s3", "url": "https://www.bbc.co.uk"}))
    await asyncio.sleep(0.05)
    verdicts = {m["id"]: m for m in socket.sent if m.get("type") == "site"}
    assert verdicts["s1"]["level"] == "danger" and verdicts["s3"]["level"] == "ok"
    assert len(notes.made) == 1, "warned once, not every time the page loads"
    assert notes.made[0]["title"] == "Possible fake site: paypa1.com" and notes.made[0]["priority"] == "high"
    task.cancel()


async def test_a_big_download_finishing_is_a_note(tmp_path):
    extension = BrowserExtension(tmp_path)
    notes = _Notes()
    BrowserWatch({"notifications": notes}).wire(extension)
    socket = _Socket()
    task = await _connect(extension, socket, "Edg/131", "p-e")
    await socket.inbox.put(json.dumps({"type": "download_done", "name": "ubuntu\x07.iso", "size": 6 * 1024 ** 3,
                                       "seconds": 300, "danger": "safe"}))
    await asyncio.sleep(0.02)
    assert notes.made[0]["title"] == "Download finished"
    assert notes.made[0]["body"].startswith("ubuntu .iso, 6") and notes.made[0]["body"].endswith("in Edge.")
    task.cancel()


# -- fake-site checks ------------------------------------------------------------------------------------

@pytest.mark.parametrize("url, password, first, level", [
    ("https://paypa1.com/login", False, False, "danger"),            # a digit for a letter
    ("https://g00gle.com", False, False, "danger"),
    ("https://rnicrosoft.com", False, False, "danger"),              # rn for m
    ("https://xn--pple-43d.com", False, False, "danger"),           # a Cyrillic a
    ("https://paypal.com-verify.net", False, False, "danger"),
    ("https://paypal.xyz", False, False, "danger"),
    ("https://netflix-billing.com", False, False, "caution"),
    ("https://netflix-billing.com", True, False, "danger"),
    ("https://amazom.com", False, False, "caution"),
    ("http://example.org/login", True, False, "danger"),            # a password over http
    ("https://login-portal.xyz", True, True, "danger"),             # first visit, odd ending, a password
    ("https://login-portal.xyz", True, False, "caution"),
    ("https://user@evil.example", False, False, "danger"),
    ("https://www.paypal.com/signin", True, False, "ok"),
    ("https://accounts.google.com", True, True, "ok"),
    ("https://www.amazon.co.uk", True, False, "ok"),
    ("https://apple-recipes.com", False, False, "ok"),              # an ordinary word, no password
    ("https://finance.com", False, False, "ok"),                    # a real word one letter off Binance
    ("https://youtu.be/x", False, False, "ok"),
    ("http://192.168.1.1", True, True, "ok"),                       # the router at home
    ("https://github.com", True, True, "ok"),
])
def test_fake_sites(url, password, first, level):
    assert site_check.check(url, password=password, first_visit=first)["level"] == level


def test_the_warning_says_why():
    said = site_check.said(site_check.check("https://paypa1.com"))
    assert said.startswith("⚠️ This might be a fake site") and "PayPal" in said
    assert site_check.said(site_check.check("https://github.com")) == ""


# -- phrases ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("said, tool, arguments", [
    ("bookmark this", "bookmark_page", {}),
    ("bookmark this page in Recipes", "bookmark_page", {"folder": "Recipes"}),
    ("find my bookmark about tax forms", "bookmarks", {"query": "tax forms"}),
    ("what bookmarks are in my Recipes folder", "bookmarks", {"folder": "Recipes"}),
    ("delete my bookmark for old blog", "remove_bookmark", {"match": "old blog"}),
    ("what was that site about standing desks I looked at yesterday?", "browser_history",
     {"query": "standing desks", "when": "yesterday"}),
    ("what did I just download?", "browser_downloads", {}),
    ("open my last download", "open_download", {}),
    ("show my last download in its folder", "open_download", {"show": True}),
    ("is paypa1.com legit?", "check_site", {"address": "paypa1.com"}),
    ("is this site safe?", "check_site", {}),
    ("fill in the form on the page", "browser_fill_form", {}),
    ("submit the form", "browser_submit_form", {}),
    ("open bbc.co.uk in Edge", "chrome_open", {"address": "bbc.co.uk", "browser": "edge"}),
    ("pair the browser extension", "pair_chrome_extension", {}),
])
def test_said_plainly(said, tool, arguments):
    assert browser_said(said) == (tool, arguments)


def test_a_folder_on_disk_isnt_taken_for_bookmarks():
    assert browser_said("what's in my Downloads folder") is None


def test_when_reads_naturally():
    from datetime import datetime

    now = datetime(2026, 12, 5, 16, 0)
    start, end, said = browser_data_tools._when("yesterday", now)
    assert datetime.fromtimestamp(start / 1000) == datetime(2026, 12, 4) and datetime.fromtimestamp(end / 1000) == datetime(2026, 12, 5)
    start, end, _ = browser_data_tools._when("last week", now)
    assert datetime.fromtimestamp(start / 1000) == datetime(2026, 11, 23)
    assert browser_data_tools._when("", now) == (0, 0, "")


# -- the tools, against pretend browsers -------------------------------------------------------------------

class _Browsers:
    """Chrome and Edge, as BrowserExtension.ask/ask_all see them."""

    def __init__(self, answers):
        self.answers = answers               # {"Chrome": {op: data}, "Edge": {...}}
        self.asked = []
        self.online = True

    async def ask(self, op, browser="", **args):
        name = {"p-e": "Edge", "edge": "Edge"}.get(browser, "Chrome")
        self.asked.append((name, op, args))
        data = self.answers[name].get(op, {})
        return {**data, "via": name, "via_id": "p-" + name[0].lower()}

    async def ask_all(self, op, **args):
        return [{"browser": name, "id": "p-" + name[0].lower(), "data": await self.ask(op, browser="p-" + name[0].lower(), **args)}
                for name in self.answers]


async def test_bookmarks_are_searched_in_both_browsers():
    browsers = _Browsers({
        "Chrome": {"bookmarks_search": {"bookmarks": [{"id": "1", "title": "IRS forms", "url": "https://irs.gov/forms", "folder": "Taxes"}]}},
        "Edge": {"bookmarks_search": {"bookmarks": [{"id": "9", "title": "State tax forms", "url": "https://tax.example/forms", "folder": ""}]}},
    })
    result = await build_registry({"browser_extension": browsers}).dispatch("bookmarks", {"query": "tax forms"})
    assert result.ok and "2 bookmarks match" in result.message
    assert "IRS forms (irs.gov) in Taxes, Chrome" in result.message and "Edge" in result.message


async def test_deleting_a_bookmark_asks_first():
    browsers = _Browsers({"Chrome": {"bookmarks_search": {"bookmarks": [{"id": "5", "title": "Old blog", "url": "https://old.example"}]},
                                     "bookmark_remove": {"title": "Old blog", "url": "https://old.example"}}})
    asked = _Asked(False)
    registry = build_registry({"browser_extension": browsers, "confirmations": asked})
    result = await registry.dispatch("remove_bookmark", {"match": "old blog"})
    assert not result.ok and "Delete the bookmark “Old blog”" in asked.asked[0]["summary"] and asked.asked[0]["always"]
    assert not any(op == "bookmark_remove" for _, op, _ in browsers.asked)
    asked.answer = True
    result = await registry.dispatch("remove_bookmark", {"match": "old blog"})
    assert result.ok and ("Chrome", "bookmark_remove", {"bookmark": "5"}) in browsers.asked


async def test_history_is_listed_newest_first():
    browsers = _Browsers({
        "Chrome": {"history_search": {"history": [{"title": "Desk A", "url": "https://desks.example/a", "last": 1000, "visits": 1}]}},
        "Edge": {"history_search": {"history": [{"title": "Desk B", "url": "https://desks.example/b", "last": 5000, "visits": 2}]}},
    })
    result = await build_registry({"browser_extension": browsers}).dispatch(
        "browser_history", {"query": "standing desks", "when": "yesterday"})
    assert result.ok and result.message.index("Desk B") < result.message.index("Desk A")
    start = [args for _, op, args in browsers.asked if op == "history_search"][0]["start"]
    assert start > 0, "yesterday became a time range"


async def test_a_downloaded_program_is_only_shown_never_run(tmp_path, monkeypatch):
    program = tmp_path / "setup.exe"
    program.write_bytes(b"MZ")
    opened = []
    monkeypatch.setattr(browser_data_tools, "_open_file", lambda path, show: opened.append((path, show)))
    browsers = _Browsers({"Chrome": {"downloads_recent": {"downloads": [
        {"id": 1, "name": "setup.exe", "path": str(program), "url": "https://example.org/setup.exe", "size": 2,
         "state": "complete", "exists": True, "danger": "safe", "started": "2026-12-05T10:00:00Z"}]}}})
    result = await build_registry({"browser_extension": browsers}).dispatch("open_download", {})
    assert result.ok and opened == [(str(program), True)] and "I don't run it" in result.message


async def test_a_download_the_browser_flagged_isnt_opened(tmp_path, monkeypatch):
    sheet = tmp_path / "invoice.pdf"
    sheet.write_bytes(b"%PDF")
    opened = []
    monkeypatch.setattr(browser_data_tools, "_open_file", lambda path, show: opened.append((path, show)))
    row = {"id": 2, "name": "invoice.pdf", "path": str(sheet), "url": "https://x.example/i.pdf", "size": 4,
           "state": "complete", "exists": True, "danger": "dangerous_url", "started": "2026-12-05T10:00:00Z"}
    browsers = _Browsers({"Chrome": {"downloads_recent": {"downloads": [row]}}})
    result = await build_registry({"browser_extension": browsers}).dispatch("open_download", {})
    assert not result.ok and "flagged" in result.message and opened == []
    row["danger"] = "safe"
    result = await build_registry({"browser_extension": browsers}).dispatch("open_download", {})
    assert result.ok and opened == [(str(sheet), False)]


async def test_tabs_close_in_whichever_browser_they_are_in():
    browsers = _Browsers({
        "Chrome": {"tabs": {"tabs": [{"id": 1, "title": "YouTube a", "url": "https://youtube.com"}]}, "close": {"closed": 1}},
        "Edge": {"tabs": {"tabs": [{"id": 2, "title": "YouTube b", "url": "https://youtube.com"},
                                   {"id": 3, "title": "Docs", "url": "https://docs.example"}]}, "close": {"closed": 1}},
    })
    result = await build_registry({"browser_extension": browsers}).dispatch("chrome_close_tabs", {"match": "youtube"})
    assert result.ok
    closes = [(name, args["tabs"]) for name, op, args in browsers.asked if op == "close"]
    assert sorted(closes) == [("Chrome", [1]), ("Edge", [2])]


async def test_opening_a_look_alike_asks_first():
    browsers = _Browsers({"Chrome": {"open": {"id": 4}}, "Edge": {"open": {"id": 5}}})
    asked = _Asked(False)
    registry = build_registry({"browser_extension": browsers, "confirmations": asked})
    result = await registry.dispatch("chrome_open", {"address": "paypa1.com"})
    assert not result.ok and "PayPal" in asked.asked[0]["summary"] and not browsers.asked
    result = await registry.dispatch("chrome_open", {"address": "github.com", "browser": "edge"})
    assert result.ok and browsers.asked[-1][:2] == ("Edge", "open") and "Edge tab" in result.message


# -- forms in JARVIS's own browser ---------------------------------------------------------------------------

FIELDS = [
    {"n": 0, "type": "text", "name": "fname", "label": "First name"},
    {"n": 1, "type": "text", "name": "lname", "label": "Last name"},
    {"n": 2, "type": "email", "name": "email", "label": "Email"},
    {"n": 3, "type": "password", "name": "pw", "label": "Password"},
    {"n": 4, "type": "text", "autocomplete": "cc-number", "label": "Card number"},
    {"n": 5, "type": "text", "label": "Passport number"},
    {"n": 6, "type": "tel", "label": "Phone"},
    {"n": 7, "type": "text", "autocomplete": "shipping address-line1", "label": "Street"},
    {"n": 8, "type": "select", "label": "Country", "options": ["Canada", "United States"]},
    {"n": 9, "type": "text", "label": "Company name"},
    {"n": 10, "type": "text", "label": "Username"},
]
DETAILS = {"name": "Alex Example", "email": "alex@example.org", "phone": "555 0100", "address": "1 Main St",
           "country": "united states"}


def test_never_passwords_cards_or_id_numbers():
    assert [field_kind(f) for f in FIELDS[3:6]] == ["secret"] * 3
    plan = plan_fill(FIELDS, DETAILS)
    filled = {p["label"]: p["value"] for p in plan["fill"]}
    assert filled == {"First name": "Alex", "Last name": "Example", "Email": "alex@example.org", "Phone": "555 0100",
                      "Street": "1 Main St", "Country": "United States"}
    assert plan["secret"] == ["Password", "Card number", "Passport number", "Username"]
    assert plan["unknown"] == ["Company name"]


class _OwnBrowser:
    def __init__(self, fields):
        self.fields, self.is_open, self.url = fields, True, "https://shop.example/checkout"
        self.last_fill, self.filled, self.sent = None, [], []

    async def form_fields(self):
        return self.fields

    async def fill(self, plan):
        self.filled = plan
        self.last_fill = {"url": self.url, "form": 0, "filled": [(p["label"], p["value"]) for p in plan]}
        return {"url": self.url}

    async def read(self):
        return {"url": self.url, "title": "Checkout", "text": ""}

    async def submit_form(self, form):
        self.sent.append(form)
        return {"url": self.url + "/done", "title": "Thanks", "text": "Thanks"}


class _Store:
    def __init__(self, values):
        self.values = values

    async def get(self, key, default=None):
        return self.values.get(key, default)


async def test_filling_shows_what_went_where_and_sending_asks():
    browser = _OwnBrowser(FIELDS)
    asked = _Asked(False)
    registry = build_registry({"own_browser": browser, "confirmations": asked,
                               "settings_store": _Store({"form_details": DETAILS})})
    result = await registry.dispatch("browser_fill_form", {})
    assert result.ok and "- Email: alex@example.org" in result.message
    assert "Password, Card number, Passport number" in result.message and "Nothing is sent yet" in result.message
    assert not asked.asked, "filling alone doesn't send anything"
    result = await registry.dispatch("browser_submit_form", {})
    assert not result.ok and browser.sent == [] and "Email: alex@example.org" in asked.asked[0]["summary"]
    asked.answer = True
    result = await registry.dispatch("browser_submit_form", {})
    assert result.ok and browser.sent == [0]


async def test_a_changed_page_isnt_sent():
    browser = _OwnBrowser(FIELDS)
    registry = build_registry({"own_browser": browser, "confirmations": _Asked(True),
                               "settings_store": _Store({"form_details": DETAILS})})
    await registry.dispatch("browser_fill_form", {})
    browser.url = "https://elsewhere.example"
    result = await registry.dispatch("browser_submit_form", {})
    assert not result.ok and "changed" in result.message and browser.sent == []


async def test_no_saved_details_says_where_to_add_them():
    registry = build_registry({"own_browser": _OwnBrowser(FIELDS), "settings_store": _Store({})})
    result = await registry.dispatch("browser_fill_form", {})
    assert not result.ok and "Your details for forms" in result.message


async def test_an_email_told_to_jarvis_is_used():
    class Memory:
        async def search(self, query, limit=8, category=None):
            return [{"value": "The owner's email address is alex@example.org"}] if "email" in query else []

    browser = _OwnBrowser(FIELDS[:3])
    registry = build_registry({"own_browser": browser, "settings_store": _Store({}), "memory": Memory()})
    result = await registry.dispatch("browser_fill_form", {})
    assert result.ok and [p["value"] for p in browser.filled] == ["alex@example.org"]


async def test_an_older_extension_is_told_to_reload(tmp_path):
    extension = BrowserExtension(tmp_path)
    socket = _Socket({"bookmarks_search": RuntimeError("Unknown request.")})
    task = await _connect(extension, socket, "Edg/131", "p-e")
    with pytest.raises(RuntimeError, match="older version. Reload it in edge://extensions"):
        await extension.ask("bookmarks_search", query="tax")
    task.cancel()
