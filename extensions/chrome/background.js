// JARVIS extension (Chrome and Edge): keeps a connection to your own JARVIS on
// this PC and answers its questions -- the current tab, the selection, open
// tabs, bookmarks, history, downloads -- and opens tabs or adds bookmarks it
// asks for. It only talks to the address you paired it with.
//
// On its own it tells JARVIS just three things: that you switched to this
// browser (so JARVIS asks the one you're using), that a big download finished,
// and the address (never the content) of each page you open, so JARVIS can
// warn you about look-alike and phishing sites. A warning shows on the page.

const BROWSER = /Edg\//.test(navigator.userAgent) ? "Edge" : "Chrome";
const VERSION = (navigator.userAgent.match(/Edg\/[\d.]+/) || navigator.userAgent.match(/Chrome\/[\d.]+/) || [BROWSER])[0];
const BIG_BYTES = 100 * 1024 * 1024;     // a download this big, or one that took
const SLOW_SECONDS = 120;                // this long, gets a note when it finishes

let socket = null;
let retry = 2000;
const outbox = [];                       // said while disconnected; sent on connect

async function settings() {
  const got = await chrome.storage.local.get(["address", "token"]);
  return { address: got.address || "http://127.0.0.1:8000", token: got.token || "" };
}

function send(message) {
  if (socket && socket.readyState === 1) socket.send(JSON.stringify(message));
  else if (message.type === "download_done") { outbox.push(message); outbox.splice(0, outbox.length - 5); connect(); }
}

// Not paired yet: ask JARVIS to let us connect. JARVIS shows the owner a
// confirmation; on their yes we collect a key once. No code to type.
let asking = false;
async function askToPair(force = false) {
  if (asking) return;
  const { refusedAt } = await chrome.storage.local.get(["refusedAt"]);
  // Said no: don't ask again by ourselves for a day (the popup can still ask).
  if (!force && refusedAt && Date.now() - refusedAt < 24 * 3600 * 1000) return;
  asking = true;
  try {
    const { address } = await settings();
    const response = await fetch(address + "/api/extension/request", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: BROWSER }),
    });
    if (!response.ok) return;
    const { request_id } = await response.json();
    await chrome.storage.local.set({ asking: true });
    for (let i = 0; i < 150; i += 1) {                 // up to five minutes
      await new Promise((r) => setTimeout(r, 2000));
      const check = await fetch(address + "/api/extension/request/" + encodeURIComponent(request_id), { method: "POST" });
      const answer = await check.json().catch(() => ({}));
      if (answer.status === "approved" && answer.token) {
        await chrome.storage.local.set({ token: answer.token, asking: false, lastClose: 0 });
        connect();
        return;
      }
      if (answer.status === "denied") { await chrome.storage.local.set({ refusedAt: Date.now() }); break; }
      if (answer.status !== "waiting") break;
    }
  } catch (error) {
    /* JARVIS isn't reachable yet; tried again on the next alarm */
  } finally {
    asking = false;
    await chrome.storage.local.set({ asking: false });
  }
}

async function connect() {
  const { address, token } = await settings();
  if (!token) { askToPair(); return; }
  if (socket && socket.readyState <= 1) return;
  const url = address.replace(/^http/, "ws") + "/api/extension/ws?token=" + encodeURIComponent(token)
    + "&browser=" + encodeURIComponent(VERSION);
  socket = new WebSocket(url);
  socket.onopen = async () => {
    retry = 2000;
    chrome.storage.local.set({ connected: true });
    while (outbox.length) socket.send(JSON.stringify(outbox.shift()));
    const focused = await chrome.windows.getLastFocused().catch(() => null);
    if (focused && focused.focused) send({ type: "focus" });
  };
  socket.onclose = (event) => {
    chrome.storage.local.set({ connected: false, lastClose: event.code });
    socket = null;
    if (event.code === 4401) {
      // JARVIS doesn't know this key any more (it was forgotten there): stop, and don't ask by
      // ourselves for a day. The popup says so and can ask again.
      chrome.storage.local.remove(["token"]).then(() => chrome.storage.local.set({ refusedAt: Date.now() }));
      return;
    }
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 60000);
  };
  socket.onmessage = (event) => {
    let message;
    try { message = JSON.parse(event.data); } catch (error) { return; }
    if (message.type === "site") { siteAnswer(message); return; }
    if (message.type === "pong") return;
    answer(message);
  };
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab) throw new Error("No tab is open.");
  return tab;
}

async function inPage(tab, fn) {
  if (!/^https?:|^file:/.test(tab.url || "")) throw new Error(BROWSER + " doesn't let extensions read this kind of page.");
  const [result] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: fn });
  return result ? result.result : null;
}

// -- bookmarks -------------------------------------------------------------------
async function folderTitles(ids) {
  const unique = [...new Set(ids.filter(Boolean))];
  if (!unique.length) return {};
  const folders = await chrome.bookmarks.get(unique).catch(() => []);
  return Object.fromEntries(folders.map((f) => [f.id, f.title]));
}

async function folderNamed(name) {
  const wanted = String(name || "").trim().toLowerCase();
  if (!wanted) return null;
  const folders = (await chrome.bookmarks.search(name)).filter((b) => !b.url);
  return folders.find((f) => f.title.toLowerCase() === wanted)
    || folders.find((f) => f.title.toLowerCase().includes(wanted)) || null;
}

async function allFolders() {
  const out = [];
  const walk = (node, path) => {
    for (const child of node.children || []) {
      if (child.url) continue;
      const here = path ? path + " › " + child.title : child.title;
      out.push({ id: child.id, title: child.title, path: here, count: (child.children || []).filter((c) => c.url).length });
      walk(child, here);
    }
  };
  const [root] = await chrome.bookmarks.getTree();
  walk(root, "");
  return out;
}

function bookmarkRow(b, titles) {
  return { id: b.id, title: b.title, url: b.url, folder: titles[b.parentId] || "", added: b.dateAdded || 0 };
}

// -- answering JARVIS ------------------------------------------------------------
async function answer(request) {
  if (!request || !request.id) return;
  const reply = (data) => socket && socket.send(JSON.stringify({ id: request.id, ok: true, data }));
  const failed = (error) => socket && socket.send(JSON.stringify({ id: request.id, ok: false, error: String(error && error.message || error) }));
  const needs = (api, what) => { if (!api) throw new Error(`Reload the JARVIS extension in ${BROWSER} and allow ${what}.`); };
  try {
    const op = request.op;
    if (op === "page_text") {
      const tab = await activeTab();
      const text = await inPage(tab, () => (document.body ? document.body.innerText : "").slice(0, 60000));
      reply({ url: tab.url, title: tab.title, text });
    } else if (op === "selection") {
      const tab = await activeTab();
      const text = await inPage(tab, () => String(window.getSelection() || "").slice(0, 20000));
      reply({ url: tab.url, title: tab.title, text });
    } else if (op === "tab_check") {
      const tab = await activeTab();
      let password = false;
      try { password = !!(await inPage(tab, () => !!document.querySelector("input[type=password]"))); } catch (error) { /* not readable */ }
      reply({ url: tab.url, title: tab.title, password });
    } else if (op === "tabs") {
      const tabs = await chrome.tabs.query({});
      reply({ tabs: tabs.map((t) => ({ id: t.id, window: t.windowId, title: t.title, url: t.url, active: t.active })) });
    } else if (op === "switch") {
      const tab = await chrome.tabs.update(Number(request.tab), { active: true });
      await chrome.windows.update(tab.windowId, { focused: true });
      reply({ id: tab.id, title: tab.title });
    } else if (op === "close") {
      const ids = (request.tabs || []).map(Number).filter((n) => Number.isFinite(n));
      if (!ids.length) throw new Error("No tabs to close.");
      await chrome.tabs.remove(ids);
      reply({ closed: ids.length });
    } else if (op === "reopen") {
      // 3.0 (86): "reopen what I closed" -- the browser's own recently-closed list, newest first.
      needs(chrome.sessions, "sessions");
      const count = Math.max(1, Math.min(Number(request.count) || 1, 10));
      const tabs = [];
      for (let i = 0; i < count; i += 1) {
        let session = null;
        try { session = await chrome.sessions.restore(); } catch (error) { session = null; }
        if (!session) break;
        const tab = session.tab || (session.window && session.window.tabs && session.window.tabs[0]) || {};
        tabs.push({ title: tab.title || "", url: tab.url || "", window: !!session.window });
      }
      reply({ reopened: tabs.length, tabs });
    } else if (op === "open") {
      if (!/^https?:\/\//.test(request.url || "")) throw new Error("Only web addresses can be opened.");
      const tab = await chrome.tabs.create({ url: request.url });
      reply({ id: tab.id });
    } else if (op === "bookmarks_search") {
      needs(chrome.bookmarks, "bookmarks");
      const found = (await chrome.bookmarks.search(String(request.query || ""))).filter((b) => b.url).slice(0, Number(request.max) || 30);
      const titles = await folderTitles(found.map((b) => b.parentId));
      reply({ bookmarks: found.map((b) => bookmarkRow(b, titles)) });
    } else if (op === "bookmarks_folder") {
      needs(chrome.bookmarks, "bookmarks");
      const folder = await folderNamed(request.name);
      if (!folder) {
        reply({ folder: "", folders: (await allFolders()).map((f) => f.title).slice(0, 40), items: [] });
      } else {
        const children = await chrome.bookmarks.getChildren(folder.id);
        reply({ folder: folder.title, items: children.slice(0, 80).map((c) => ({ id: c.id, title: c.title, url: c.url || "", folder: !c.url })) });
      }
    } else if (op === "bookmarks_folders") {
      needs(chrome.bookmarks, "bookmarks");
      reply({ folders: (await allFolders()).slice(0, 80) });
    } else if (op === "bookmark_add") {
      needs(chrome.bookmarks, "bookmarks");
      let url = request.url || "";
      let title = request.title || "";
      if (!url) { const tab = await activeTab(); url = tab.url || ""; title = title || tab.title || ""; }
      if (!/^https?:|^file:/.test(url)) throw new Error("Only web pages can be bookmarked.");
      let parentId;
      if (request.folder) {
        const folder = (await folderNamed(request.folder)) || (await chrome.bookmarks.create({ title: String(request.folder).slice(0, 80) }));
        parentId = folder.id;
      }
      const already = (await chrome.bookmarks.search({ url })).find((b) => !parentId || b.parentId === parentId);
      const made = already || (await chrome.bookmarks.create({ parentId, title: (title || url).slice(0, 200), url }));
      const titles = await folderTitles([made.parentId]);
      reply({ ...bookmarkRow(made, titles), already: !!already });
    } else if (op === "bookmark_remove") {
      needs(chrome.bookmarks, "bookmarks");
      const [node] = await chrome.bookmarks.get(String(request.bookmark));
      if (!node || !node.url) throw new Error("That isn't a bookmark (folders aren't removed this way).");
      await chrome.bookmarks.remove(node.id);
      reply({ title: node.title, url: node.url });
    } else if (op === "history_search") {
      needs(chrome.history, "history");
      const items = await chrome.history.search({
        text: String(request.query || ""), startTime: Number(request.start) || 0,
        endTime: Number(request.end) || Date.now(), maxResults: Math.min(Number(request.max) || 40, 200),
      });
      reply({ history: items.map((h) => ({ title: h.title, url: h.url, last: h.lastVisitTime || 0, visits: h.visitCount || 0 })) });
    } else if (op === "downloads_recent") {
      needs(chrome.downloads, "downloads");
      const query = { orderBy: ["-startTime"], limit: Math.min(Number(request.max) || 10, 50) };
      if (request.query) query.query = [String(request.query)];
      const items = await chrome.downloads.search(query);
      reply({
        downloads: items.map((d) => ({
          id: d.id, path: d.filename, name: (d.filename || "").split(/[\\/]/).pop(), url: d.finalUrl || d.url,
          size: d.fileSize || d.totalBytes || 0, received: d.bytesReceived || 0, state: d.state, exists: d.exists,
          danger: d.danger, mime: d.mime, started: d.startTime, ended: d.endTime || "",
        })),
      });
    } else {
      failed("Unknown request.");
    }
  } catch (error) {
    failed(error);
  }
}

// -- telling JARVIS which browser you're in ---------------------------------------
chrome.windows.onFocusChanged.addListener((windowId) => {
  if (windowId !== chrome.windows.WINDOW_ID_NONE) send({ type: "focus" });
});

// -- a note when a big download finishes -----------------------------------------
if (chrome.downloads) {
  chrome.downloads.onChanged.addListener(async (delta) => {
    if (!delta.state || delta.state.current !== "complete") return;
    const [item] = await chrome.downloads.search({ id: delta.id });
    if (!item) return;
    const size = item.fileSize || item.totalBytes || 0;
    const seconds = Math.max(0, (Date.parse(item.endTime || "") - Date.parse(item.startTime || "")) / 1000) || 0;
    if (size < BIG_BYTES && seconds < SLOW_SECONDS) return;
    send({ type: "download_done", name: (item.filename || "").split(/[\\/]/).pop(), size, seconds: Math.round(seconds), danger: item.danger || "" });
  });
}

// -- look-alike and phishing warnings ----------------------------------------------
const verdicts = new Map();       // host|password|first -> {at, verdict}
const dismissed = new Set();      // hosts you dismissed a warning for, until the browser restarts
const waitingSite = new Map();
let siteCount = 0;

function siteAnswer(message) {
  const done = waitingSite.get(message.id);
  if (done) { waitingSite.delete(message.id); done(message); }
}

function askSite(address, password, firstVisit) {
  if (!socket || socket.readyState !== 1) return Promise.resolve(null);
  const id = "s" + (siteCount += 1);
  return new Promise((resolve) => {
    waitingSite.set(id, resolve);
    setTimeout(() => { if (waitingSite.delete(id)) resolve(null); }, 5000);
    socket.send(JSON.stringify({ type: "site", id, url: address, password, first_visit: firstVisit }));
  });
}

async function firstVisit(host) {
  if (!chrome.history) return false;
  const items = await chrome.history.search({ text: host, startTime: 0, maxResults: 100 }).catch(() => []);
  let visits = 0;
  for (const item of items) {
    try { if (new URL(item.url).hostname === host) visits += item.visitCount || 0; } catch (error) { /* skip */ }
  }
  return visits <= 1;
}

async function checkTab(tab) {
  let url;
  try { url = new URL(tab.url || ""); } catch (error) { return; }
  if (!/^https?:$/.test(url.protocol) || dismissed.has(url.hostname)) return;
  if (!socket || socket.readyState !== 1) return;
  let password = false;
  try {
    password = !!(await inPage(tab, () => !!document.querySelector("input[type=password]")));
  } catch (error) { /* a page extensions can't read */ }
  const first = await firstVisit(url.hostname);
  // Only the site's address goes to JARVIS: never the path, the page or what you typed.
  const address = url.protocol + "//" + (url.username ? "user@" : "") + url.host;
  const key = address + "|" + password + "|" + first;
  const kept = verdicts.get(key);
  const verdict = kept && Date.now() - kept.at < 10 * 60 * 1000 ? kept.verdict : await askSite(address, password, first);
  if (!verdict) return;
  verdicts.set(key, { at: Date.now(), verdict });
  if (verdict.level === "danger" || verdict.level === "caution") showWarning(tab.id, verdict);
}

async function showWarning(tabId, verdict) {
  await chrome.scripting.executeScript({
    target: { tabId },
    args: [verdict.level, (verdict.reasons || []).map(String)],
    func: (level, reasons) => {
      if (document.getElementById("jarvis-site-warning")) return;
      const holder = document.createElement("div");
      holder.id = "jarvis-site-warning";
      holder.style.cssText = "all:initial;position:fixed;top:0;left:0;right:0;z-index:2147483647";
      const root = holder.attachShadow({ mode: "closed" });
      const bar = document.createElement("div");
      bar.style.cssText = "font:14px/1.45 system-ui,sans-serif;padding:10px 14px;color:#fff;display:flex;gap:12px;"
        + "align-items:flex-start;box-shadow:0 2px 10px rgba(0,0,0,.45);background:" + (level === "danger" ? "#b3261e" : "#7a5200");
      const text = document.createElement("div");
      text.style.flex = "1";
      const head = document.createElement("strong");
      head.textContent = level === "danger" ? "JARVIS: this might be a fake site. " : "JARVIS: worth a second look. ";
      text.append(head, document.createTextNode(reasons.join("; ") + ". Don't type a password or card details unless you're sure."));
      const close = document.createElement("button");
      close.textContent = "Dismiss";
      close.style.cssText = "font:inherit;padding:3px 10px;border-radius:6px;border:1px solid #fff;background:transparent;color:#fff;cursor:pointer";
      close.addEventListener("click", (event) => {
        if (!event.isTrusted) return;                    // only your own click, not the page's
        holder.remove();
        chrome.runtime.sendMessage({ dismiss: location.hostname });
      });
      bar.append(text, close);
      root.append(bar);
      document.documentElement.append(holder);
    },
  }).catch(() => { /* the tab went away */ });
}

chrome.tabs.onUpdated.addListener((tabId, info, tab) => {
  if (info.status === "complete") checkTab(tab);
});

// Stay connected: the browser may put the worker to sleep; an alarm wakes it.
chrome.alarms.create("jarvis-keepalive", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => {
  if (socket && socket.readyState === 1) socket.send(JSON.stringify({ type: "ping" }));
  else connect();
});
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.runtime.onMessage.addListener((message, sender) => {
  if (message === "reconnect") { if (socket) socket.close(); socket = null; connect(); }
  if (message === "ask") { chrome.storage.local.remove(["refusedAt"]).then(() => askToPair(true)); }
  if (message && typeof message === "object" && message.dismiss && sender.id === chrome.runtime.id) {
    dismissed.add(String(message.dismiss));
  }
});
connect();
