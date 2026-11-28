// JARVIS extension: keeps a connection to your own JARVIS on this PC and
// answers its questions -- the current tab, the selection, open tabs -- and
// opens tabs it asks for. It never sends anything JARVIS didn't ask for, and
// it only talks to the address you paired it with.

let socket = null;
let retry = 2000;

async function settings() {
  const got = await chrome.storage.local.get(["address", "token"]);
  return { address: got.address || "http://127.0.0.1:8000", token: got.token || "" };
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
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: "Chrome" }),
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
    + "&browser=" + encodeURIComponent(navigator.userAgent.match(/(Chrome|Edg)\/[\d.]+/)?.[0] || "Chrome");
  socket = new WebSocket(url);
  socket.onopen = () => { retry = 2000; chrome.storage.local.set({ connected: true }); };
  socket.onclose = (event) => {
    chrome.storage.local.set({ connected: false, lastClose: event.code });
    socket = null;
    if (event.code === 4401) {                // JARVIS doesn't know this key any more: ask again
      chrome.storage.local.remove(["token"]).then(() => askToPair());
      return;
    }
    setTimeout(connect, retry);
    retry = Math.min(retry * 2, 60000);
  };
  socket.onmessage = (event) => answer(JSON.parse(event.data));
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  if (!tab) throw new Error("No tab is open.");
  return tab;
}

async function inPage(tab, fn) {
  if (!/^https?:|^file:/.test(tab.url || "")) throw new Error("Chrome doesn't let extensions read this kind of page.");
  const [result] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: fn });
  return result ? result.result : null;
}

async function answer(request) {
  if (!request || !request.id) return;
  const reply = (data) => socket && socket.send(JSON.stringify({ id: request.id, ok: true, data }));
  const failed = (error) => socket && socket.send(JSON.stringify({ id: request.id, ok: false, error: String(error && error.message || error) }));
  try {
    if (request.op === "page_text") {
      const tab = await activeTab();
      const text = await inPage(tab, () => (document.body ? document.body.innerText : "").slice(0, 60000));
      reply({ url: tab.url, title: tab.title, text });
    } else if (request.op === "selection") {
      const tab = await activeTab();
      const text = await inPage(tab, () => String(window.getSelection() || "").slice(0, 20000));
      reply({ url: tab.url, title: tab.title, text });
    } else if (request.op === "tabs") {
      const tabs = await chrome.tabs.query({});
      reply({ tabs: tabs.map((t) => ({ title: t.title, url: t.url, active: t.active })) });
    } else if (request.op === "open") {
      if (!/^https?:\/\//.test(request.url || "")) throw new Error("Only web addresses can be opened.");
      const tab = await chrome.tabs.create({ url: request.url });
      reply({ id: tab.id });
    } else {
      failed("Unknown request.");
    }
  } catch (error) {
    failed(error);
  }
}

// Stay connected: Chrome may put the worker to sleep; an alarm wakes it.
chrome.alarms.create("jarvis-keepalive", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener(() => {
  if (socket && socket.readyState === 1) socket.send(JSON.stringify({ type: "ping" }));
  else connect();
});
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
chrome.runtime.onMessage.addListener((message) => {
  if (message === "reconnect") { if (socket) socket.close(); socket = null; connect(); }
  if (message === "ask") { chrome.storage.local.remove(["refusedAt"]).then(() => askToPair(true)); }
});
connect();
