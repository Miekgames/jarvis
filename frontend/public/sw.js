/* JARVIS's service worker: notifications on the phone, and a quick start.
 *
 * - push: JARVIS's notifications (reminders, "Rest's up", "JARVIS answered")
 *   arrive even with the app closed. Turned on from the Notifications panel.
 * - Opening the app: always the page JARVIS serves now, so an update is used
 *   at once. The last page is kept only for when the PC can't be reached.
 *   (It used to show the kept page first and fetch a new one for next time,
 *   which a phone often stopped before it was saved: the phone then ran an
 *   old version for days, asking for screen files an update had removed.)
 *   The built files (named by their contents) are kept once fetched.
 *   Nothing from /api is ever cached: it's always live.
 * - Share to JARVIS (3.0): on Android, JARVIS on the home screen is in the share menu. What's shared is kept
 *   here on the phone (sent nowhere) and the page asks what to do with it (components/ShareCard.tsx).
 */
const CACHE = 'jarvis-v2';
const WAIT_MS = 6000;   // how long to wait for the PC before showing the kept page

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) if (name !== CACHE) await caches.delete(name);
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'POST' || url.origin !== self.location.origin || url.pathname !== '/share-target') return;
  event.respondWith((async () => {
    try {
      const form = await event.request.formData();
      const cache = await caches.open(CACHE);
      const item = { title: String(form.get('title') || ''), text: String(form.get('text') || ''),
                     url: String(form.get('url') || ''), at: Date.now() };
      await cache.put('/shared/item', new Response(JSON.stringify(item), { headers: { 'Content-Type': 'application/json' } }));
      const photo = form.get('photo');
      if (photo && typeof photo !== 'string' && String(photo.type).startsWith('image/')) {
        await cache.put('/shared/photo', new Response(photo, { headers: { 'Content-Type': photo.type } }));
      } else {
        await cache.delete('/shared/photo');
      }
      return Response.redirect('/?open=share', 303);
    } catch (error) {
      return Response.redirect('/?open=share&missed=1', 303);
    }
  })());
});

self.addEventListener('fetch', (event) => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin || url.pathname.startsWith('/api/')) return;

  if (url.pathname.startsWith('/assets/')) {
    // Content-named: a cached copy is always the right one.
    event.respondWith(caches.open(CACHE).then(async (cache) => {
      const hit = await cache.match(request);
      if (hit) return hit;
      const fresh = await fetch(request);
      if (fresh.ok) cache.put(request, fresh.clone());
      return fresh;
    }));
    return;
  }
  if (request.mode === 'navigate') {
    // The page as it is now; the kept one only if the PC doesn't answer.
    const fresh = fetch(request);
    event.waitUntil(fresh.then(async (response) => {
      if (response.ok) await (await caches.open(CACHE)).put('/', response.clone());
    }).catch(() => undefined));
    event.respondWith((async () => {
      const late = new Promise((resolve) => setTimeout(() => resolve(null), WAIT_MS));
      try {
        const answer = await Promise.race([fresh, late]);
        if (answer) return answer.clone();
      } catch (e) { /* offline */ }
      const kept = await (await caches.open(CACHE)).match('/');
      return kept || fresh;
    })());
  }
});

self.addEventListener('push', (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = { body: event.data ? event.data.text() : '' }; }
  event.waitUntil(self.registration.showNotification(data.title || 'JARVIS', {
    body: data.body || '',
    icon: '/icon-192.png',
    badge: '/icon-192.png',
    // A tap opens what it's about: "/?open=reminders" (3.0).
    data: { url: typeof data.url === 'string' && data.url.startsWith('/') ? data.url : '/' },
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/';
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    for (const client of windows) {
      if ('focus' in client) {
        // The open window opens the panel itself (lib/notificationOpen.ts) rather than reloading.
        if (url !== '/') client.postMessage({ type: 'jarvis:open', url });
        return client.focus();
      }
    }
    return self.clients.openWindow(url);
  })());
});
