"""Siri and the share sheet (3.0, ideas 13-14): asking ORION from outside the app.

* A key, made at the PC only and shown once, lets a Shortcut on the phone ask ORION (POST /api/phone/ask with the
  header X-Orion-Device). It's a device like a paired phone: only its hash is kept, it has its own switches in
  Devices (no remote control), it expires unless used, and Disconnect turns it off at once.
* "Ask ORION": Siri takes what's said, ORION answers, Siri says the answer.
* "Share to ORION" (iPhone): the share sheet sends a link or some text with what to do with it. On Android, ORION
  on the home screen is in the share menu by itself (the manifest's share_target; photos too) -- no key needed.
* A home screen widget (idea 15): a widget key -- it can only read a short summary (GET /api/phone/widget), never
  ask ORION things -- and a script for Scriptable (a free iPhone app, no account) that draws it as a widget.
  A widget inside the ORION iPhone app itself would need WidgetKit, built on a Mac: not done.
Nothing here is signed or installed for the owner: the steps say how to build the two shortcuts in Shortcuts.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Dict, List

KIND = "shortcut"
WIDGET_KIND = "widget"
WIDGET_LINES = 5
MAX_SHARED = 4000
SHARED_LEAD = "Shared from my phone:"


def shared_text(shared: Any) -> str:
    """What the share sheet sent, as text: a link, some text, or a title, link and text from Android."""
    if isinstance(shared, dict):
        parts = []
        for key in ("title", "url", "text"):
            value = str(shared.get(key) or "").strip()
            if value and not any(value in seen for seen in parts):
                parts.append(value)
        shared = "\n".join(parts)
    elif isinstance(shared, (list, tuple)):
        shared = "\n".join(str(x).strip() for x in shared if str(x).strip())
    return str(shared or "").strip()[:MAX_SHARED]


def compose(text: str, shared: Any = None) -> str:
    """The message ORION gets: what was asked, then what was shared under it."""
    asked = (text or "").strip()
    sent = shared_text(shared)
    if not sent:
        return asked[:MAX_SHARED]
    return f"{asked or 'What is this? Tell me briefly.'}\n\n{SHARED_LEAD}\n{sent}"


def speakable(text: str) -> str:
    """Markdown and links out, so Siri reads it like speech."""
    text = re.sub(r"\bORION\b", "Orion", text or "")        # not spelled out letter by letter
    text = re.sub(r"\[([^\]]+)\]\(<?https?://[^)>]+>?\)", r"\1", text or "")
    text = re.sub(r"<?https?://\S+>?", "", text)
    text = re.sub(r"[*_`#>|~]+", "", text)
    text = re.sub(r"^\s*[-•]\s+", "", text, flags=re.M)
    return " ".join(text.split())[:2000]


def steps(address: str = "") -> Dict[str, Any]:
    """How to build the two shortcuts. The key itself isn't in here: the screen shows it once, next to these."""
    url = f"{address.rstrip('/')}/api/phone/ask" if address else ""
    where = url or "your ORION address with /api/phone/ask on the end (the address your phone opens ORION at)"
    return {
        "url": url,
        "siri": [
            "On the iPhone, open Shortcuts, press +, and name the shortcut “Ask ORION”.",
            "Add the action “Dictate Text”.",
            f"Add “Get Contents of URL”. Address: {where}. Method: POST.",
            "Under Headers, add X-Orion-Device, with the key ORION showed you as its value.",
            "Under Request Body choose JSON and add text, set to Dictated Text.",
            "Add “Get Dictionary Value”: the value for said in Contents of URL.",
            "Add “Speak Text” with the Dictionary Value.",
            "Done: say “Hey Siri, Ask ORION”.",
        ],
        "share": [
            "Make a second shortcut named “Share to ORION”; in its details turn on “Show in Share Sheet” (text and URLs).",
            "Add “Ask for Input” with the question “What should ORION do with it?”.",
            f"Add “Get Contents of URL” the same way ({where}, POST, the same header), with JSON text set to "
            "Provided Input and shared set to Shortcut Input.",
            "Add “Get Dictionary Value” for said, then “Show Result”.",
            "Share a link or some text, and pick Share to ORION.",
        ],
        "android": "On Android there's nothing to build: put ORION on the home screen and it's in the share menu "
                   "(links, text and photos).",
    }


def widget_summary(card: Dict[str, Any], now: datetime) -> Dict[str, Any]:
    """The widget's few lines: the morning brief's lines (weather, calendar, today's reminders, your plate), short."""
    lines: List[Dict[str, str]] = []
    for line in card.get("lines", [])[:WIDGET_LINES]:
        text = re.sub(r":\s*\n- ", ": ", str(line.get("text") or "")).replace("\n- ", "; ").replace("\n", " ")
        text = " ".join(text.split())
        if text:
            lines.append({"icon": str(line.get("icon") or "•"), "text": text if len(text) <= 90 else text[:89] + "…"})
    clock = now.strftime("%I:%M %p").lstrip("0")
    return {"title": "ORION", "lines": lines or [{"icon": "✓", "text": "Nothing coming up."}],
            "updated": now.isoformat(timespec="seconds"), "updated_label": f"Updated {clock}"}


def widget_script(address: str, key: str) -> str:
    """The Scriptable script, with this phone's address and widget key in it (shown once, at the PC)."""
    where = address.rstrip("/") if address else "http://YOUR-ORION-ADDRESS:8000"
    return f"""// ORION on the home screen (Scriptable). Made by ORION; the key can only read this summary.
const ADDRESS = {json.dumps(where)};
const KEY = {json.dumps(key)};
let data;
try {{
  const request = new Request(ADDRESS + "/api/phone/widget");
  request.headers = {{ "X-Orion-Device": KEY }};
  data = await request.loadJSON();
}} catch (error) {{
  data = {{ title: "ORION", lines: [{{ icon: "⚠️", text: "Couldn't reach ORION. Is Tailscale on?" }}] }};
}}
if (data.detail) data = {{ title: "ORION", lines: [{{ icon: "⚠️", text: String(data.detail) }}] }};
const widget = new ListWidget();
widget.backgroundColor = new Color("#04070d");
widget.url = ADDRESS;
const title = widget.addText(data.title || "ORION");
title.font = Font.boldSystemFont(14);
title.textColor = new Color("#5ac8fa");
widget.addSpacer(6);
const room = config.widgetFamily === "small" ? 3 : {WIDGET_LINES};
for (const line of (data.lines || []).slice(0, room)) {{
  const row = widget.addText((line.icon || "•") + " " + line.text);
  row.font = Font.systemFont(12);
  row.textColor = Color.white();
  row.lineLimit = 2;
}}
widget.addSpacer();
const when = widget.addText(data.updated_label || "");
when.font = Font.systemFont(9);
when.textColor = new Color("#8fb3c7");
widget.refreshAfterDate = new Date(Date.now() + 15 * 60 * 1000);
if (config.runsInWidget) Script.setWidget(widget);
else await widget.presentMedium();
Script.complete();
"""


def widget_steps(address: str = "") -> List[str]:
    out = [
        "On the iPhone, install Scriptable from the App Store (free, no account).",
        "In Scriptable press +, paste the script, and name it “ORION”.",
        "On the home screen, hold an empty spot, press +, pick Scriptable, and add a small or medium widget.",
        "Hold the widget, choose Edit Widget, and set Script to ORION. A tap on it opens ORION.",
    ]
    if not address:
        out.insert(2, "In the script, change YOUR-ORION-ADDRESS to the address your phone opens ORION at.")
    return out


__all__ = ["KIND", "SHARED_LEAD", "WIDGET_KIND", "compose", "shared_text", "speakable", "steps", "widget_script",
           "widget_steps", "widget_summary"]
