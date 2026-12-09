const $ = (id) => document.getElementById(id);

async function show() {
  const got = await chrome.storage.local.get(["address", "token", "connected", "lastClose", "asking"]);
  if (got.address) $("address").value = got.address;
  const paired = !!got.token;
  $("pairing").hidden = paired;
  $("unpair").hidden = !paired;
  $("ask").hidden = paired;
  if (!paired && got.asking) {
    $("state").innerHTML = '<span class="ok">Asked JARVIS to connect.</span> Allow it on the JARVIS screen.';
  } else if (!paired && got.lastClose === 4401) {
    $("state").innerHTML = '<span class="bad">JARVIS forgot this browser.</span> Press “Ask JARVIS to connect”, or use a code, to pair it again.';
  } else if (!paired) {
    $("state").innerHTML = '<span class="bad">Not connected.</span> Press “Ask JARVIS to connect”, or use a code.';
  } else if (got.connected) {
    $("state").innerHTML = '<span class="ok">Connected to JARVIS.</span>';
  } else {
    $("state").innerHTML = '<span class="bad">Paired, but JARVIS isn\'t reachable.</span> Is it running?';
  }
}

$("pair").addEventListener("click", async () => {
  const address = $("address").value.trim().replace(/\/+$/, "");
  const code = $("code").value.trim();
  $("state").textContent = "Pairing…";
  try {
    const response = await fetch(address + "/api/extension/pair", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code, name: /Edg\//.test(navigator.userAgent) ? "Edge" : "Chrome" }),
    });
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || "Pairing failed.");
    await chrome.storage.local.set({ address, token: body.token, connected: false, lastClose: 0 });
    chrome.runtime.sendMessage("reconnect");
    setTimeout(show, 1200);
  } catch (error) {
    $("state").innerHTML = '<span class="bad"></span>';
    $("state").firstChild.textContent = String(error.message || error);
  }
});

$("ask").addEventListener("click", () => {
  chrome.runtime.sendMessage("ask");
  setTimeout(show, 800);
});

$("unpair").addEventListener("click", async () => {
  await chrome.storage.local.remove(["token", "connected"]);
  await chrome.storage.local.set({ refusedAt: Date.now() });   // forgotten on purpose: don't ask again by itself
  chrome.runtime.sendMessage("reconnect");
  show();
});

show();
setInterval(show, 2000);   // the state changes while the popup is open (asking, then connected)
